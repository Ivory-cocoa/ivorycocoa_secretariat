# -*- coding: utf-8 -*-
"""Lecture de la décharge signée (photo ou scan) par Claude, puis contrôle.

Pratique des secrétariats : la décharge d'un chèque est la PHOTOCOPIE du
chèque remis, qui porte le CACHET du fournisseur (apposé à l'encre sur la
feuille) et la SIGNATURE de la personne venue retirer le chèque — le plus
souvent un coursier du fournisseur. Quand le coursier n'a pas de cachet, la
photocopie de SA PIÈCE D'IDENTITÉ est mise sur la décharge à la place. Le
formulaire imprimé par Odoo reste possible.

Sur une photocopie, la signature du TIREUR et le cachet d'ICP (reproduits
avec le chèque) ne doivent passer ni pour la signature du coursier, ni pour
le cachet du fournisseur : le modèle dit si ce qu'il voit a été ajouté à la
main sur la feuille ou fait partie de la copie. La photo prise par la
secrétaire est confiée à un modèle de vision (API Anthropic) qui TRANSCRIT
ce qu'il voit, dans un JSON contraint par un schéma : type de document,
chaque photocopie de chèque (numéro, montant, bénéficiaire, ligne
magnétique), cachet, signature, pièce d'identité, qualité.

Le modèle ne reçoit volontairement AUCUNE information sur le chèque attendu :
il lirait ce qu'il s'attend à voir, et le contrôle perdrait son sens. La
comparaison avec la fiche de remise (numéro, montant, bénéficiaire, nom du
cachet) est faite ensuite par ce module, de façon déterministe
(``compare``, ``stamp_check``).

Paramètres système (écran « Contrôle des décharges ») :
  - ``ivorycocoa_secretariat.discharge_ai_api_key`` (sinon la clé de la
    lecture des tickets de labo, sinon ``ANTHROPIC_API_KEY``) ;
  - ``ivorycocoa_secretariat.discharge_ai_model`` (défaut : claude-opus-5-5) ;
  - ``ivorycocoa_secretariat.discharge_ai_effort`` (défaut : high).
"""

import base64
import datetime
import difflib
import json
import logging
import os
import re
import time
import unicodedata

_logger = logging.getLogger(__name__)

PARAM_API_KEY = 'ivorycocoa_secretariat.discharge_ai_api_key'
PARAM_MODEL = 'ivorycocoa_secretariat.discharge_ai_model'
PARAM_EFFORT = 'ivorycocoa_secretariat.discharge_ai_effort'
#: Clé déjà saisie pour la lecture des tickets de labo : reprise à défaut.
FALLBACK_API_KEY_PARAM = 'cocoa_bean_management.lab_ticket_api_key'
DEFAULT_MODEL = 'claude-opus-5-5'
DEFAULT_EFFORT = 'high'
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')

#: Côté le plus long envoyé au modèle : une page A4 photographiée garde des
#: chiffres de 15 à 20 pixels, assez pour le numéro et la ligne magnétique.
IMAGE_MAX_SIDE = 2000
#: Au-delà, la requête dépasserait ce qu'une secrétaire attend au guichet.
MAX_FILES = 4
#: L'appel est fait pendant que la secrétaire attend : délai borné. En cas
#: d'échec, la remise reste possible et le contrôle est refait plus tard.
API_TIMEOUT = 120.0

DOCUMENT_KINDS = ('discharge_with_cheque_copy', 'discharge_without_cheque_copy',
                  'cheque_only', 'other')
LEGIBILITY = ('good', 'fair', 'poor')
#: Signature du bénéficiaire : ajoutée au stylo sur la feuille (seule
#: valable), reproduite par la photocopie, douteuse, ou absente.
SIGNATURE_INKS = ('handwritten_on_sheet', 'reproduced_by_copy', 'unclear', 'none')
SIGNATURE_LOCATIONS = ('form_signature_zone', 'near_cheque_copy',
                       'over_cheque_copy', 'none')
#: État retenu par le serveur (``signature_state``).
SIGNATURE_STATES = ('handwritten', 'unclear', 'copied', 'none')
#: Pièce d'identité photocopiée sur la décharge.
ID_DOCUMENT_KINDS = ('cni', 'passport', 'consular_card', 'residence_card',
                     'driving_licence', 'professional_card', 'other', 'none')
#: Libellés des types de pièce, tels que la secrétaire les lit et les choisit.
ID_KIND_LABELS = {
    'cni': "CNI",
    'passport': "Passeport",
    'consular_card': "Carte consulaire",
    'residence_card': "Carte de séjour",
    'driving_licence': "Permis de conduire",
    'professional_card': "Carte professionnelle",
    'other': "Autre pièce",
}
#: Cachet du fournisseur : apposé à l'encre sur la feuille (seul valable),
#: reproduit par la photocopie, douteux, ou absent.
STAMP_INKS = ('applied_on_sheet', 'reproduced_by_copy', 'unclear', 'none')
#: État retenu par le serveur (``stamp_state``) : « drawer » = le seul
#: cachet vu est celui de l'émetteur du chèque (ICP), qui ne compte pas.
STAMP_STATES = ('applied', 'unclear', 'copied', 'drawer', 'none')
#: L'émetteur des chèques : son cachet, reproduit avec le chèque, n'est
#: jamais celui du fournisseur.
DRAWER_NAMES = ('IVORY COCOA PRODUCTS',)
PHOTO_ISSUES = ('blurry', 'too_dark', 'glare', 'cropped', 'skewed', 'too_far',
                'shadow', 'low_contrast')


class DischargeReadError(Exception):
    """Lecture impossible. ``retryable`` : panne passagère (réseau, quota,
    serveur) — le contrôle sera refait plus tard."""

    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def _obj(properties):
    return {
        'type': 'object',
        'properties': properties,
        'required': list(properties),
        'additionalProperties': False,
    }


def _enum(values):
    return {'type': 'string', 'enum': list(values)}


_STR = {'type': 'string'}

# Aucun champ « nullable » : une case illisible vaut "" (chaîne vide). Le
# schéma reste ainsi loin des limites de la sortie structurée.
SCHEMA = _obj({
    'document_kind': _enum(DOCUMENT_KINDS),
    'cheque_copies': {'type': 'array', 'items': _obj({
        'cheque_number': _STR,
        'micr_line': _STR,
        'amount_figures': _STR,
        'amount_words': _STR,
        'currency': _STR,
        'payee': _STR,
        'bank': _STR,
        'cheque_date': _STR,
        'place': _STR,
        'is_photocopy': {'type': 'boolean'},
        'legibility': _enum(LEGIBILITY),
    })},
    'form_references': {'type': 'array', 'items': _STR},
    'drawer_signature_seen': {'type': 'boolean'},
    'recipient_signature_present': {'type': 'boolean'},
    'recipient_signature_ink': _enum(SIGNATURE_INKS),
    'recipient_signature_location': _enum(SIGNATURE_LOCATIONS),
    'receipt_mention_written': _STR,
    'recipient_name_written': _STR,
    'recipient_id_number_written': _STR,
    'id_document': _obj({
        'present': {'type': 'boolean'},
        'kind': _enum(ID_DOCUMENT_KINDS),
        'number': _STR,
        'surname': _STR,
        'given_names': _STR,
        'expiry_date': _STR,
        'legibility': _enum(LEGIBILITY),
    }),
    'supplier_stamp': _obj({
        'present': {'type': 'boolean'},
        'ink': _enum(STAMP_INKS),
        'holder_name': _STR,
        'details': _STR,
        'legibility': _enum(LEGIBILITY),
    }),
    'date_written': _STR,
    'photo_issues': {'type': 'array', 'items': _enum(PHOTO_ISSUES)},
    'overall_legibility': _enum(LEGIBILITY),
    'comments': _STR,
})

SYSTEM_PROMPT = """\
Tu examines la photo (ou le scan) d'une DÉCHARGE DE REMISE DE CHÈQUE, chez \
IVORY COCOA PRODUCTS (ICP, Côte d'Ivoire). Le secrétariat remet un chèque \
émis par ICP à son bénéficiaire (un fournisseur, souvent une entreprise ou \
une coopérative). Le chèque est le plus souvent retiré par un COURSIER du \
fournisseur. La décharge porte alors : la PHOTOCOPIE du chèque remis, le \
CACHET DU FOURNISSEUR apposé à l'encre sur la feuille, et la SIGNATURE du \
coursier. Quand le coursier n'a pas de cachet, on met sur la décharge la \
PHOTOCOPIE DE SA PIÈCE D'IDENTITÉ (CNI, passeport…) à la place du cachet. \
Ta transcription sert à vérifier que la décharge correspond bien au chèque, \
qu'elle porte le cachet du fournisseur ou la pièce de la personne, et que \
celle-ci l'a signée : transcris fidèlement ce qui est visible, sans rien \
deviner ni corriger. Une valeur illisible ou absente vaut "" (chaîne vide).

Les formes de décharge :
1. LA PLUS COURANTE : la PHOTOCOPIE DU CHÈQUE, sur laquelle (à côté, en \
dessous ou par-dessus l'image du chèque) ont été ajoutés le CACHET du \
fournisseur et la SIGNATURE manuscrite du coursier, souvent avec son nom, \
la date, un numéro de téléphone et une mention (« reçu », « reçu le … », \
« bon pour décharge », « pour acquit »). Une telle feuille EST une \
décharge : « discharge_with_cheque_copy ».
2. La même chose SANS cachet, avec sur la même feuille la PHOTOCOPIE DE LA \
PIÈCE D'IDENTITÉ de la personne (recto, parfois verso) : c'est aussi \
« discharge_with_cheque_copy ».
3. Un formulaire imprimé « DÉCHARGE DE REMISE DE CHÈQUE(S) » : texte « Je \
soussigné(e) … reconnais avoir reçu … », un tableau des chèques, des lignes \
manuscrites (nom, pièce d'identité, téléphone, « Fait à … le … »), un cadre \
pour le cachet du fournisseur, des signatures, et un ou plusieurs cadres où \
figure la photocopie du chèque.

La photocopie d'un chèque ivoirien porte : le nom de la banque, « Payez \
contre ce chèque » suivi du montant en lettres, le montant en chiffres dans \
un cadre (souvent entre # ou *), « à l'ordre de » / bénéficiaire, le lieu et \
la date, la SIGNATURE DU TIREUR (l'émetteur du chèque, ICP, en bas à droite \
du chèque, souvent avec le CACHET D'ICP), et en bas la ligne magnétique \
(CMC7 : groupes de chiffres séparés par des symboles). Le numéro du chèque \
(souvent 7 chiffres) est imprimé en haut du chèque ET au début de la ligne \
CMC7.

CE QUI NE PROUVE PAS LA REMISE — c'est le point le plus important :
- la signature du TIREUR et le CACHET D'ICP (« IVORY COCOA PRODUCTS ») font \
partie du chèque : sur une photocopie, ils sont reproduits comme le reste \
(même gris ou même noir que l'impression, plats, à l'emplacement de la \
signature du chèque). Ni l'un ni l'autre ne prouve la remise, et le cachet \
d'ICP n'est JAMAIS le cachet du fournisseur ;
- la signature du TITULAIRE imprimée sur la pièce d'identité (la CNI \
ivoirienne et le passeport en portent une) est elle aussi reproduite par la \
photocopie : elle ne prouve PAS la remise.

CE QUI PROUVE LA REMISE, ajouté APRÈS la photocopie, directement sur la \
feuille :
- la SIGNATURE de la personne qui retire le chèque (le coursier, ou le \
fournisseur lui-même) : tracée au stylo, encre souvent bleue (ou noire plus \
franche que la copie), trait vivant, parfois par-dessus le cachet ou en \
surimpression du chèque ;
- le CACHET DU FOURNISSEUR : tampon encreur (souvent bleu, violet ou \
rouge, parfois noir), rond ou rectangulaire, au nom de l'entreprise ou de \
la coopérative bénéficiaire, avec parfois sa ville, son téléphone, son \
NCC ou son RCCM. Il a la couleur et le relief de l'encre, déborde parfois \
sur l'image du chèque, est souvent un peu de travers ou incomplet.
Si les seules signatures visibles sont celles du tireur sur l'image du \
chèque ou du titulaire sur l'image de la pièce, personne n'a signé la \
décharge : « recipient_signature_present » = false. Si le seul cachet \
visible est celui d'ICP, il n'y a pas de cachet du fournisseur.

Indique dans « document_kind » :
- « discharge_with_cheque_copy » : une décharge qui montre au moins une \
photocopie de chèque — formulaire avec photocopie, OU photocopie de chèque \
portant une signature, un cachet ou une mention de réception ajoutés à la \
main ;
- « discharge_without_cheque_copy » : une décharge sans photocopie de chèque \
visible (le tableau imprimé des chèques ne compte pas comme une photocopie) ;
- « cheque_only » : un chèque (original ou photocopie) sur lequel RIEN n'a \
été ajouté à la main pour en accuser réception ;
- « other » : autre chose.

Pour CHAQUE chèque visible en photocopie (ou en original), une entrée de \
« cheque_copies » :
- « cheque_number » : le numéro du chèque tel qu'imprimé (chiffres seuls) ;
- « micr_line » : la ligne CMC7 recopiée chiffre par chiffre, groupes séparés \
par une espace (sans les symboles) ;
- « amount_figures » : le montant en chiffres tel qu'écrit (garde les \
séparateurs : « 1 250 000 », « 1.250.000 ») ;
- « amount_words » : le montant en lettres ;
- « currency » : la monnaie si elle est écrite (« F CFA », « XOF »…) ;
- « payee » : le bénéficiaire (« à l'ordre de ») ;
- « bank » ; « cheque_date » (jj/mm/aaaa si possible) ; « place » ;
- « is_photocopy » : true si c'est une photocopie (papier ordinaire, image \
grise ou plate, sans le fond de sécurité coloré du chèque), false si c'est \
vraisemblablement le chèque original photographié (papier de chèque \
coloré, talon ou perforation, fond de sécurité) ;
- « legibility » : lisibilité de CE chèque.
Les lignes du tableau imprimé du formulaire ne sont PAS des photocopies : \
ne les mets pas dans « cheque_copies ». Les écritures manuscrites et le \
cachet ajoutés sur la feuille ne changent pas ce qu'imprime le chèque : ne \
les confonds pas avec le bénéficiaire ou la date du chèque, même s'ils \
recouvrent en partie son image.

Autres champs :
- « form_references » : références imprimées par le formulaire (ex. \
« Remise n° 123 », « Chèque 1234567 ») ; [] pour une simple photocopie ;
- « drawer_signature_seen » : true si la signature du tireur est visible sur \
l'image du chèque ;
- « recipient_signature_present » : true si la personne qui retire le \
chèque (coursier, mandataire ou fournisseur) a signé : signature manuscrite \
dans la zone de signature du formulaire, ou ajoutée à la main sur la \
photocopie (y compris par-dessus le cachet). Jamais pour la seule signature \
du tireur ;
- « recipient_signature_ink » : « handwritten_on_sheet » si cette signature \
a manifestement été tracée au stylo sur la feuille photographiée (couleur ou \
noirceur différente de la copie, trait d'encre) ; « reproduced_by_copy » si \
elle a le même aspect que l'image photocopiée (elle a été photocopiée avec \
le chèque, ce n'est donc pas une signature apposée à la remise) ; \
« unclear » si tu ne peux pas trancher ; « none » si aucune signature ;
- « recipient_signature_location » : « form_signature_zone » (zone prévue \
d'un formulaire), « near_cheque_copy » (à côté ou sous l'image du chèque), \
« over_cheque_copy » (sur l'image du chèque, hors de la place de la \
signature du tireur), « none » ;
- « receipt_mention_written » : la mention de réception manuscrite telle \
qu'écrite (« reçu le 05/12/2026 », « bon pour décharge »…), sinon "" ;
- « recipient_name_written », « date_written » : ce que la personne a \
écrit à la main (son nom, la date) ;
- « recipient_id_number_written » : un numéro de pièce d'identité ÉCRIT À \
LA MAIN sur la feuille, s'il y en a un, sinon "" (celui de la photocopie \
de la pièce va dans « id_document ») ;
- « supplier_stamp » : le CACHET DU FOURNISSEUR (tout cachet autre que \
celui d'ICP). « present » : true si un tel cachet est visible ; « ink » : \
« applied_on_sheet » s'il a manifestement été apposé à l'encre sur la \
feuille photographiée (couleur d'encre, netteté ou relief différents de la \
copie), « reproduced_by_copy » s'il a le même aspect que l'image \
photocopiée (il a été photocopié, il n'a donc pas été apposé à la \
remise), « unclear » si tu ne peux pas trancher, « none » si aucun ; \
« holder_name » : le nom de l'entreprise ou de la coopérative lu sur le \
cachet, recopié tel quel (sigle compris) ; « details » : le reste du texte \
lisible du cachet (ville, téléphone, NCC, RCCM, mention « la direction »…) ; \
« legibility » : lisibilité du cachet. Mets "" pour un texte que tu ne \
peux pas lire sans deviner ;
- « id_document » : la PHOTOCOPIE DE LA PIÈCE D'IDENTITÉ portée sur la \
décharge. « present » : true si une telle photocopie est visible ; \
« kind » : « cni » (carte nationale d'identité), « passport », \
« consular_card », « residence_card » (carte de séjour/résident), \
« driving_licence », « professional_card », « other », « none » si aucune ; \
« number » : le numéro de la pièce (sur la CNI ivoirienne, le numéro de la \
carte, par exemple « CI001234567 », pas le NNI) recopié caractère par \
caractère ; « surname », « given_names » : nom et prénoms imprimés ; \
« expiry_date » : date d'expiration (jj/mm/aaaa si possible) ; \
« legibility » : lisibilité de la pièce. La ligne magnétique, le numéro du \
chèque et le cachet ne sont pas une pièce d'identité. Le numéro, le nom et \
les prénoms de la pièce sont REPRIS TELS QUELS sur la fiche de remise : \
recopie exactement ce qui est imprimé (ne complète pas un caractère masqué \
ou flou, ne corrige pas une orthographe), mets "" pour une valeur que tu ne \
peux pas lire, et « legibility » = « poor » dès qu'un caractère du numéro \
ou du nom est incertain ;
- « photo_issues » : défauts de la photo qui gênent la lecture ;
- « overall_legibility » : lisibilité de l'ensemble ;
- « comments » : une ou deux phrases sur ce qui gêne ou étonne (ratures, \
montant en chiffres et en lettres discordants, plusieurs chèques, cachet \
d'un autre nom que le bénéficiaire, signature ou cachet dont l'origine est \
douteuse…), sinon "".
"""

USER_INSTRUCTION = (
    "Transcris cette décharge selon le schéma. Plusieurs photos peuvent "
    "montrer le même document (pages, gros plan) : combine-les.")


# ---------------------------------------------------------------------------
# Appel du modèle
# ---------------------------------------------------------------------------
def get_config(env):
    params = env['ir.config_parameter'].sudo()
    api_key = ((params.get_param(PARAM_API_KEY) or '').strip()
               or (params.get_param(FALLBACK_API_KEY_PARAM) or '').strip()
               or os.environ.get('ANTHROPIC_API_KEY', '').strip())
    model = (params.get_param(PARAM_MODEL) or '').strip() or DEFAULT_MODEL
    effort = (params.get_param(PARAM_EFFORT) or '').strip() or DEFAULT_EFFORT
    if effort not in EFFORTS:
        effort = DEFAULT_EFFORT
    return api_key, model, effort


def is_pdf(raw):
    return bytes(raw[:5]) == b'%PDF-'


def content_block(raw):
    """Fichier → bloc de la requête : un PDF (scan) tel quel, une image
    redressée (EXIF), redimensionnée et convertie en JPEG."""
    if is_pdf(raw):
        return {'type': 'document', 'source': {
            'type': 'base64', 'media_type': 'application/pdf',
            'data': base64.standard_b64encode(raw).decode('ascii')}}
    from odoo.tools.image import image_process
    data = image_process(raw, size=(IMAGE_MAX_SIDE, IMAGE_MAX_SIDE),
                         quality=90, output_format='JPEG')
    return {'type': 'image', 'source': {
        'type': 'base64', 'media_type': 'image/jpeg',
        'data': base64.standard_b64encode(data).decode('ascii')}}


def read_discharge(env, files):
    """Transcrit la décharge. ``files`` : contenus binaires (photos, PDF).

    Renvoie ``(transcription dict, métadonnées dict)`` ; lève
    ``DischargeReadError`` (``retryable`` pour une panne passagère).
    """
    try:
        import anthropic
    except ImportError as exc:
        raise DischargeReadError(
            "Le paquet Python « anthropic » n'est pas installé sur le "
            "serveur (pip install anthropic).") from exc
    api_key, model, effort = get_config(env)
    if not api_key:
        raise DischargeReadError(
            "Clé de l'API Anthropic absente : Secrétariat ▸ Configuration ▸ "
            "Contrôle des décharges.")
    if not files:
        raise DischargeReadError("Aucune photo de la décharge.")
    if len(files) > MAX_FILES:
        raise DischargeReadError(
            "Trop de photos (%d au plus)." % MAX_FILES)
    try:
        blocks = [content_block(raw) for raw in files]
    except Exception as exc:  # image corrompue ou format inconnu
        raise DischargeReadError(
            "Photo illisible (formats acceptés : JPEG, PNG, PDF) : %s" % exc
        ) from exc
    blocks.append({'type': 'text', 'text': USER_INSTRUCTION})

    client = anthropic.Anthropic(api_key=api_key, timeout=API_TIMEOUT,
                                 max_retries=1)
    started = time.monotonic()
    try:
        # Repli automatique côté serveur si le modèle décline la requête.
        response = client.beta.messages.create(
            model=model,
            max_tokens=8000,
            betas=['server-side-fallback-2026-07-01'],
            fallbacks='default',
            system=SYSTEM_PROMPT,
            output_config={
                'effort': effort,
                'format': {'type': 'json_schema', 'schema': SCHEMA},
            },
            messages=[{'role': 'user', 'content': blocks}],
        )
    except anthropic.AuthenticationError as exc:
        raise DischargeReadError("Clé de l'API Anthropic refusée.") from exc
    except anthropic.PermissionDeniedError as exc:
        raise DischargeReadError(
            "La clé de l'API Anthropic n'a pas accès à ce modèle.") from exc
    except anthropic.BadRequestError as exc:
        raise DischargeReadError(
            "Requête refusée par l'API : %s" % exc.message) from exc
    except anthropic.RateLimitError as exc:
        raise DischargeReadError(
            "Quota de l'API atteint.", retryable=True) from exc
    except anthropic.APIStatusError as exc:
        raise DischargeReadError(
            "Erreur de l'API (%s)." % exc.status_code,
            retryable=exc.status_code >= 500) from exc
    except anthropic.APIConnectionError as exc:
        # Délai dépassé compris (APITimeoutError en hérite).
        raise DischargeReadError(
            "API injoignable ou trop lente.", retryable=True) from exc

    meta = {
        'model': response.model,
        'input_tokens': response.usage.input_tokens or 0,
        'output_tokens': response.usage.output_tokens or 0,
        'duration_s': round(time.monotonic() - started, 1),
        'request_id': getattr(response, '_request_id', '') or '',
    }
    if response.stop_reason == 'refusal':
        raise DischargeReadError("Le modèle a refusé de lire cette photo.")
    if response.stop_reason == 'max_tokens':
        raise DischargeReadError("Réponse du modèle tronquée.", retryable=True)
    text = next((b.text for b in response.content if b.type == 'text'), '')
    try:
        result = json.loads(text)
    except ValueError as exc:
        raise DischargeReadError("Réponse du modèle illisible.",
                                 retryable=True) from exc
    if not isinstance(result, dict) or 'document_kind' not in result:
        raise DischargeReadError("Réponse du modèle incomplète.",
                                 retryable=True)
    _logger.info("Décharge lue par %s en %ss (%s + %s jetons)",
                 meta['model'], meta['duration_s'], meta['input_tokens'],
                 meta['output_tokens'])
    return normalize_result(result), meta


def signature_state(result):
    """(état, encre) de la signature du bénéficiaire.

    Seule une signature tracée à la main sur la feuille prouve la remise :
    une signature « photocopiée » (celle du tireur, ou une décharge signée
    puis recopiée) ne compte pas, une signature douteuse est à vérifier.
    Une lecture sans ``recipient_signature_ink`` (ancienne lecture, test)
    garde le sens d'avant : signature vue = signature manuscrite.
    """
    present = bool(result.get('recipient_signature_present'))
    ink = result.get('recipient_signature_ink')
    if ink not in SIGNATURE_INKS:
        ink = 'handwritten_on_sheet' if present else 'none'
    if not present or ink == 'none':
        return 'none', 'none'
    return {'handwritten_on_sheet': 'handwritten', 'reproduced_by_copy': 'copied',
            'unclear': 'unclear'}[ink], ink


def normalize_result(result):
    """Transcription → forme sûre (types garantis, même si le modèle ou un
    test renvoie un champ manquant)."""
    def text(value):
        return value.strip() if isinstance(value, str) else ''

    copies = []
    for item in result.get('cheque_copies') or []:
        if not isinstance(item, dict):
            continue
        copies.append({
            'cheque_number': text(item.get('cheque_number')),
            'micr_line': text(item.get('micr_line')),
            'amount_figures': text(item.get('amount_figures')),
            'amount_words': text(item.get('amount_words')),
            'currency': text(item.get('currency')),
            'payee': text(item.get('payee')),
            'bank': text(item.get('bank')),
            'cheque_date': text(item.get('cheque_date')),
            'place': text(item.get('place')),
            'is_photocopy': bool(item.get('is_photocopy', True)),
            'legibility': item.get('legibility') if item.get('legibility') in LEGIBILITY else 'fair',
        })
    kind = result.get('document_kind')
    legibility = result.get('overall_legibility')
    state, ink = signature_state(result)
    location = result.get('recipient_signature_location')
    location = location if location in SIGNATURE_LOCATIONS else 'none'
    id_doc = result.get('id_document') if isinstance(result.get('id_document'), dict) else {}
    stamp = result.get('supplier_stamp') if isinstance(result.get('supplier_stamp'), dict) else {}
    stamp_ink = stamp.get('ink') if stamp.get('ink') in STAMP_INKS else (
        'unclear' if stamp.get('present') else 'none')
    stamp_present = bool(stamp.get('present')) and stamp_ink != 'none'
    id_kind = id_doc.get('kind') if id_doc.get('kind') in ID_DOCUMENT_KINDS else (
        'other' if id_doc.get('present') else 'none')
    return {
        'document_kind': kind if kind in DOCUMENT_KINDS else 'other',
        'cheque_copies': copies,
        'form_references': [text(r) for r in result.get('form_references') or [] if text(r)],
        'drawer_signature_seen': bool(result.get('drawer_signature_seen')),
        'recipient_signature_present': state == 'handwritten',
        'signature_state': state,
        'recipient_signature_ink': ink,
        'recipient_signature_location': location,
        'receipt_mention_written': text(result.get('receipt_mention_written')),
        'recipient_name_written': text(result.get('recipient_name_written')),
        'recipient_id_number_written': text(result.get('recipient_id_number_written')),
        'id_document': {
            'present': bool(id_doc.get('present')) and id_kind != 'none',
            'kind': id_kind,
            'number': text(id_doc.get('number')),
            'surname': text(id_doc.get('surname')),
            'given_names': text(id_doc.get('given_names')),
            'expiry_date': text(id_doc.get('expiry_date')),
            'legibility': id_doc.get('legibility') if id_doc.get('legibility') in LEGIBILITY else 'fair',
        },
        'supplier_stamp': {
            'present': stamp_present,
            'ink': stamp_ink if stamp_present else 'none',
            'holder_name': text(stamp.get('holder_name')) if stamp_present else '',
            'details': text(stamp.get('details')) if stamp_present else '',
            'legibility': (stamp.get('legibility') if stamp.get('legibility') in LEGIBILITY
                           else 'fair') if stamp_present else 'fair',
        },
        'date_written': text(result.get('date_written')),
        'photo_issues': [i for i in result.get('photo_issues') or [] if i in PHOTO_ISSUES],
        'overall_legibility': legibility if legibility in LEGIBILITY else 'fair',
        'comments': text(result.get('comments')),
    }


# ---------------------------------------------------------------------------
# Comparaison avec le chèque attendu (déterministe)
# ---------------------------------------------------------------------------
#: Mots qui ne distinguent pas deux bénéficiaires.
_NAME_NOISE = {
    'SARL', 'SA', 'SAS', 'SASU', 'SARLU', 'STE', 'STES', 'SOCIETE', 'ETS',
    'ETABLISSEMENT', 'ETABLISSEMENTS', 'ENTREPRISE', 'COOP', 'COOPCA',
    'SCOOPS', 'SCOOP', 'CA', 'LA', 'LE', 'LES', 'DE', 'DU', 'DES', 'ET', 'ME',
    'MR', 'MME', 'MLLE', 'M', 'MONSIEUR', 'MADAME', 'ORDRE', 'A', 'L', 'D',
}


def digits(value):
    return re.sub(r'\D', '', value or '')


def number_key(value):
    """Numéro de chèque comparable : chiffres seuls, sans zéros de tête."""
    return digits(value).lstrip('0')


def parse_amount(text):
    """« 1 250 000 », « 1.250.000 F », « #1,250,000.00# » → 1250000.0.

    Un séparateur suivi d'exactement deux chiffres en fin de nombre est lu
    comme des décimales ; tout autre séparateur (espace, point, virgule,
    apostrophe) comme un séparateur de milliers. None si rien de lisible.
    """
    if not text:
        return None
    cleaned = re.sub(r'[^\d.,\s\']', ' ', text).strip()
    match = re.search(r'\d[\d.,\s\']*', cleaned)
    if not match:
        return None
    raw = match.group(0).strip().rstrip('.,\' ')
    decimals = ''
    tail = re.search(r'[.,](\d{2})$', raw)
    if tail and len(re.sub(r'\D', '', raw)) > 2:
        decimals = tail.group(1)
        raw = raw[:tail.start()]
    whole = re.sub(r'\D', '', raw)
    if not whole:
        return None
    return float(whole + ('.' + decimals if decimals else ''))


def normalize_name(value):
    value = unicodedata.normalize('NFKD', value or '')
    value = ''.join(c for c in value if not unicodedata.combining(c)).upper()
    words = re.findall(r'[A-Z0-9]+', value)
    return [w for w in words if w not in _NAME_NOISE]


def name_similarity(expected, read):
    """0 à 1. Mots communs (ordre indifférent), tolérant aux fautes de
    lecture : chaque mot attendu prend son meilleur appariement."""
    a, b = normalize_name(expected), normalize_name(read)
    if not a or not b:
        return 0.0
    total = 0.0
    for word in a:
        total += max(difflib.SequenceMatcher(None, word, other).ratio()
                     for other in b)
    forward = total / len(a)
    joined = difflib.SequenceMatcher(None, ''.join(sorted(a)), ''.join(sorted(b))).ratio()
    return round(max(forward, joined), 2)



# ---------------------------------------------------------------------------
# Cachet du fournisseur
# ---------------------------------------------------------------------------
#: Mots de liaison absents d'un sigle (« Société Coopérative DE … »).
_ACRONYM_SKIP = {'DE', 'DU', 'DES', 'D', 'LA', 'LE', 'LES', 'L', 'ET', 'A', 'AU', 'AUX'}


def _acronym(value):
    """Sigle d'un nom : initiales de ses mots, mots de liaison exceptés
    (« Société Coopérative Agricole de Kavokiva » → « SCAK »)."""
    value = unicodedata.normalize('NFKD', value or '')
    value = ''.join(c for c in value if not unicodedata.combining(c)).upper()
    words = [w for w in re.findall(r'[A-Z0-9]+', value) if w not in _ACRONYM_SKIP]
    return ''.join(w[0] for w in words) if len(words) >= 3 else ''


def holder_name_result(expected_names, read):
    """Nom lu sur le cachet / bénéficiaire du chèque : 'match' | 'near' |
    'mismatch' | 'unread'. ``expected_names`` : les noms acceptables (nom
    sur le chèque, nom du contact). Un sigle (« SCAKA ») qui reprend les
    initiales du nom complet est jugé approchant."""
    got = normalize_name(read)
    names = [n for n in expected_names or [] if normalize_name(n)]
    if not got or not names:
        return 'unread'
    best = max(name_similarity(name, read) for name in names)
    if best >= 0.8:
        return 'match'
    for name in names:
        # Sigle d'un côté, nom développé de l'autre.
        if any(len(w) >= 3 and w == _acronym(read) for w in normalize_name(name)) or \
                any(len(w) >= 3 and w == _acronym(name) for w in got):
            return 'near'
    if best >= 0.5:
        return 'near'
    return 'mismatch'


def is_drawer_stamp(holder_name, drawer_names=DRAWER_NAMES):
    """Le cachet lu est celui de l'émetteur du chèque (ICP) ?"""
    if not normalize_name(holder_name):
        return False
    return any(name_similarity(name, holder_name) >= 0.8 for name in drawer_names if name)


def stamp_state(result, drawer_names=DRAWER_NAMES):
    """État du cachet du fournisseur : 'applied' (apposé à l'encre sur la
    feuille, seul valable), 'unclear' (douteux), 'copied' (reproduit par la
    photocopie), 'drawer' (le seul cachet lu est celui d'ICP), 'none'.
    Une lecture sans ``supplier_stamp`` (antérieure à ce champ) vaut 'none'."""
    stamp = (result or {}).get('supplier_stamp') or {}
    if not stamp.get('present'):
        return 'none'
    if is_drawer_stamp(stamp.get('holder_name'), drawer_names):
        return 'drawer'
    return {'applied_on_sheet': 'applied', 'reproduced_by_copy': 'copied',
            'unclear': 'unclear'}.get(stamp.get('ink'), 'unclear')


def stamp_check(result, expected_names, drawer_names=DRAWER_NAMES):
    """Ce que la décharge dit du cachet du fournisseur, confronté au
    bénéficiaire : dict ``state`` (voir ``stamp_state``), ``name``,
    ``details``, ``legibility``, ``name_result`` ('match' | 'near' |
    'mismatch' | 'unread'), ``proves`` (cachet apposé au nom du
    bénéficiaire : il tient lieu de pièce d'identité)."""
    stamp = (result or {}).get('supplier_stamp') or {}
    state = stamp_state(result, drawer_names)
    seen = state in ('applied', 'unclear', 'copied')
    name = (stamp.get('holder_name') or '').strip() if seen else ''
    name_result = holder_name_result(expected_names, name) if seen else 'unread'
    return {
        'state': state,
        'name': name,
        'details': (stamp.get('details') or '').strip() if seen else '',
        'legibility': (stamp.get('legibility') or '') if seen else '',
        'name_result': name_result,
        'proves': state == 'applied' and name_result in ('match', 'near'),
    }


#: Mots qui désignent le type de pièce, pas son numéro.
_ID_TYPE_WORDS = {
    'CNI', 'CARTE', 'NATIONALE', 'IDENTITE', 'PASSEPORT', 'PASSPORT', 'PASS',
    'CONSULAIRE', 'PROFESSIONNELLE', 'PRO', 'PERMIS', 'CONDUIRE', 'DE', 'D',
    'ATTESTATION', 'ID', 'N', 'NO', 'NUM', 'NUMERO', 'PIECE', 'CC', 'CP',
}
#: Caractères qu'une écriture à la main fait souvent confondre.
_ID_LOOKALIKES = str.maketrans('OQDILSBZG', '000115826')


def id_number_key(value):
    """Numéro de pièce comparable : majuscules sans accents, type de pièce
    et ponctuation retirés (« CNI n° CI 0012-345 » → « CI0012345 »)."""
    value = unicodedata.normalize('NFKD', value or '')
    value = ''.join(c for c in value if not unicodedata.combining(c)).upper()
    words = re.findall(r'[A-Z0-9]+', value)
    # Les mots du type ne sont retirés qu'en tête : un numéro peut
    # contenir « CI », « PRO »…
    while words and words[0] in _ID_TYPE_WORDS:
        words.pop(0)
    return ''.join(words)


#: Premier mot d'un numéro saisi « CNI CI0012345 » → type de pièce.
_ID_KIND_BY_WORD = {
    'CNI': 'cni', 'PASSEPORT': 'passport', 'PASSPORT': 'passport',
    'CONSULAIRE': 'consular_card', 'SEJOUR': 'residence_card',
    'RESIDENT': 'residence_card', 'PERMIS': 'driving_licence',
    'PROFESSIONNELLE': 'professional_card',
}


def id_kind_from_text(value):
    """Type de pièce annoncé en tête d'un numéro saisi (« Passeport 20AB1234 »,
    « Carte consulaire 123 »), ou '' si rien ne le dit."""
    value = unicodedata.normalize('NFKD', value or '')
    value = ''.join(c for c in value if not unicodedata.combining(c)).upper()
    for word in re.findall(r'[A-Z]+', value)[:3]:
        if word in _ID_KIND_BY_WORD:
            return _ID_KIND_BY_WORD[word]
    return ''


def id_number_display(kind, number):
    """« CNI CI0012345 » : le numéro précédé du type, comme on l'écrit."""
    number = (number or '').strip()
    if not number:
        return ''
    if id_kind_from_text(number):
        return number
    label = ID_KIND_LABELS.get(kind)
    return "%s %s" % (label, number) if label and kind != 'other' else number


def parse_date(text):
    """« 12/05/2030 », « 12.05.2030 », « 2030-05-12 », « 12 05 30 » →
    ``datetime.date`` ; None si la date n'est pas lisible sans deviner."""
    text = (text or '').strip()
    match = re.search(r'(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', text)
    if match:
        year, month, day = (int(g) for g in match.groups())
    else:
        match = re.search(r'(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{4}|\d{2})(?!\d)', text)
        if not match:
            return None
        day, month, year = (int(g) for g in match.groups())
        if year < 100:
            year += 2000
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def identity_proposal(result):
    """Identité de la personne qui reçoit le chèque, telle que la décharge
    la porte : la photocopie de sa pièce d'abord (type, numéro, nom, date
    d'expiration), à défaut ce qu'elle a écrit à la main. Sert à PRÉREMPLIR
    la remise ; la secrétaire compare à la pièce présentée et corrige."""
    result = result or {}
    doc = result.get('id_document') or {}
    seen = bool(doc.get('present'))
    number, id_name, _seen = id_document_reading(result)
    written = (result.get('recipient_name_written') or '').strip()
    kind = doc.get('kind') if seen and doc.get('kind') in ID_KIND_LABELS else ''
    return {
        'seen': seen,
        'kind': kind,
        'number': (number or '').strip(),
        # Le numéro vient-il de la photocopie de la pièce, ou de la main ?
        'number_source': ('id' if seen and (doc.get('number') or '').strip()
                          else 'written' if (number or '').strip() else ''),
        'name': id_name.strip() or written,
        'name_source': 'id' if id_name.strip() else ('written' if written else ''),
        'name_written': written,
        'expiry': (doc.get('expiry_date') or '').strip() if seen else '',
        'legibility': doc.get('legibility') if seen and doc.get('legibility') in LEGIBILITY else '',
    }


def id_document_reading(result):
    """(numéro lu, nom lu, photocopie vue) de la pièce d'identité : celle
    photocopiée sur la décharge d'abord, sinon un numéro écrit à la main."""
    doc = (result or {}).get('id_document') or {}
    if not doc.get('present'):
        return (result or {}).get('recipient_id_number_written') or '', '', False
    name = " ".join(filter(None, [doc.get('surname'), doc.get('given_names')]))
    number = doc.get('number') or (result or {}).get('recipient_id_number_written') or ''
    return number, name, True


def compare_id_number(expected, read):
    """Numéro de pièce saisi par la secrétaire / écrit sur la décharge :
    'match' | 'near' (un ou deux caractères mal lus) | 'mismatch' | 'unread'
    (rien d'écrit, ou rien de saisi)."""
    want, got = id_number_key(expected), id_number_key(read)
    if not want or not got:
        return 'unread'
    if want == got:
        return 'match'
    loose_want = want.translate(_ID_LOOKALIKES)
    loose_got = got.translate(_ID_LOOKALIKES)
    if loose_want == loose_got:
        return 'match'
    # Préfixe de série écrit d'un côté seulement (« CI0012345 » / « 0012345 »).
    shorter, longer = sorted((loose_want, loose_got), key=len)
    if len(shorter) >= 6 and longer.endswith(shorter) and len(longer) - len(shorter) <= 3:
        return 'match'
    if len(shorter) >= 5 and difflib.SequenceMatcher(None, loose_want, loose_got).ratio() >= 0.85:
        return 'near'
    return 'mismatch'

def compare_number(expected, copy):
    """'match' | 'near' (un chiffre d'écart) | 'mismatch' | 'unread'."""
    want = number_key(expected)
    if not want:
        return 'unread'
    read = number_key(copy.get('cheque_number'))
    micr = digits(copy.get('micr_line'))
    if read == want or (micr and len(want) >= 5 and want in micr):
        return 'match'
    if not read:
        return 'unread'
    if len(read) == len(want):
        differences = sum(1 for x, y in zip(read, want) if x != y)
        if differences == 1:
            return 'near'
    elif abs(len(read) - len(want)) == 1 and difflib.SequenceMatcher(
            None, read, want).ratio() >= 0.9:
        return 'near'
    return 'mismatch'


def compare_amount(expected, copy, rounding=1.0):
    """'match' | 'mismatch' | 'unread'. ``rounding`` : plus petite unité
    de la monnaie (1 pour le franc CFA)."""
    read = parse_amount(copy.get('amount_figures'))
    if read is None:
        return 'unread'
    tolerance = max(rounding, 0.01) / 2
    return 'match' if abs(read - (expected or 0.0)) <= tolerance else 'mismatch'


def compare_payee(expected, copy):
    """'match' | 'near' | 'mismatch' | 'unread'."""
    if not normalize_name(copy.get('payee')):
        return 'unread'
    if not normalize_name(expected):
        return 'unread'
    score = name_similarity(expected, copy.get('payee'))
    if score >= 0.8:
        return 'match'
    if score >= 0.5:
        return 'near'
    return 'mismatch'


def _copy_score(cmp):
    weights = {'match': 3, 'near': 1, 'unread': 0, 'mismatch': -3}
    return (weights[cmp['number']] * 3 + weights[cmp['amount']] * 2
            + weights[cmp['payee']])


#: Verdicts, du meilleur au pire. Un groupe de chèques prend le pire.
VERDICTS = ('match', 'uncertain', 'poor_photo', 'no_cheque_copy',
            'not_discharge', 'mismatch')


def compare(result, expected):
    """Confronte la transcription au chèque attendu.

    ``expected`` : dict ``number``, ``amount``, ``rounding``, ``payee``.
    Renvoie un dict : ``verdict`` (voir ``VERDICTS``), ``reasons`` (phrases
    en français, pour la secrétaire), ``copy_index`` (photocopie retenue ou
    None), ``number`` / ``amount`` / ``payee`` (résultat de chaque critère)
    et ce qui a été lu sur la photocopie retenue.
    """
    copies = result.get('cheque_copies') or []
    outcome = {
        'verdict': 'match', 'reasons': [], 'copy_index': None,
        'number': 'unread', 'amount': 'unread', 'payee': 'unread',
        'number_read': '', 'amount_read': '', 'payee_read': '',
        'signature': False,
        'signature_state': 'none',
    }
    state = result.get('signature_state')
    if state not in SIGNATURE_STATES:
        state = signature_state(result)[0]
    outcome['signature_state'] = state
    outcome['signature'] = state == 'handwritten'
    # Une photocopie portant une signature ou un cachet (même douteux) est
    # une décharge à examiner, pas « un chèque seul ».
    signed = state in ('handwritten', 'unclear') or \
        stamp_state(result) in ('applied', 'unclear')
    kind = result.get('document_kind')
    poor = result.get('overall_legibility') == 'poor'

    if kind in ('other', 'cheque_only') and not (kind == 'cheque_only' and signed):
        outcome['verdict'] = 'poor_photo' if poor else 'not_discharge'
        outcome['reasons'].append(
            "La photo est trop floue pour reconnaître une décharge." if poor else
            ("La photo montre un chèque, pas une décharge signée." if kind == 'cheque_only'
             else "La photo ne montre pas une décharge de remise de chèque."))
        return outcome
    if not copies:
        outcome['verdict'] = 'poor_photo' if poor else 'no_cheque_copy'
        outcome['reasons'].append(
            "Photo trop peu lisible : la photocopie du chèque n'a pas été trouvée."
            if poor else
            "La décharge ne porte pas la photocopie du chèque.")
        return outcome

    best, best_cmp = None, None
    for index, copy in enumerate(copies):
        cmp = {
            'number': compare_number(expected.get('number'), copy),
            'amount': compare_amount(expected.get('amount'), copy,
                                     expected.get('rounding') or 1.0),
            'payee': compare_payee(expected.get('payee'), copy),
        }
        if best_cmp is None or _copy_score(cmp) > _copy_score(best_cmp):
            best, best_cmp = index, cmp
    copy = copies[best]
    outcome.update(best_cmp)
    outcome.update({
        'copy_index': best,
        'number_read': copy.get('cheque_number') or digits(copy.get('micr_line'))[:12],
        'amount_read': copy.get('amount_figures', ''),
        'payee_read': copy.get('payee', ''),
    })

    number, amount, payee = best_cmp['number'], best_cmp['amount'], best_cmp['payee']
    reasons = outcome['reasons']
    # Un critère lu et contraire suffit à écarter la photocopie : c'est un
    # autre chèque. Le numéro prime : un numéro identique avec un montant
    # différent est tout aussi suspect.
    if number == 'mismatch' or amount == 'mismatch' or (
            payee == 'mismatch' and number != 'match'):
        outcome['verdict'] = 'mismatch'
        if number == 'mismatch':
            reasons.append("Le numéro lu sur la photocopie (%s) n'est pas celui du "
                           "chèque." % (outcome['number_read'] or '?'))
        if amount == 'mismatch':
            reasons.append("Le montant lu (%s) n'est pas celui du chèque."
                           % (outcome['amount_read'] or '?'))
        if payee == 'mismatch':
            reasons.append("Le bénéficiaire lu (%s) n'est pas celui du chèque."
                           % (outcome['payee_read'] or '?'))
        return outcome

    if number == 'match' and amount == 'match':
        if payee == 'near':
            reasons.append("Bénéficiaire lu approximativement (%s)."
                           % outcome['payee_read'])
        elif payee == 'mismatch':
            # Bon numéro, bon montant, autre bénéficiaire : chèque altéré ou
            # erreur de lecture — un humain doit regarder.
            outcome['verdict'] = 'uncertain'
            reasons.append("Le bénéficiaire lu (%s) diffère de celui du chèque."
                           % (outcome['payee_read'] or '?'))
    else:
        outcome['verdict'] = 'uncertain'
        if number == 'near':
            reasons.append("Numéro lu à un chiffre près (%s) : vérifiez la photo."
                           % outcome['number_read'])
        elif number == 'unread':
            reasons.append("Numéro du chèque illisible sur la photocopie.")
        if amount == 'unread':
            reasons.append("Montant illisible sur la photocopie.")
        if payee in ('unread', 'near') and number != 'match':
            reasons.append("Bénéficiaire illisible ou approximatif.")
        if poor or copy.get('legibility') == 'poor':
            outcome['verdict'] = 'poor_photo'
            reasons.insert(0, "Photo trop peu lisible pour confirmer le chèque.")
    if not outcome['signature']:
        if outcome['verdict'] == 'match':
            outcome['verdict'] = 'uncertain'
        if state == 'unclear':
            reasons.append("Une signature est visible, mais rien ne montre qu'elle a "
                           "été ajoutée à la main lors de la remise : vérifiez la photo.")
        elif state == 'copied':
            reasons.append("La signature vue fait partie de la photocopie : elle n'a "
                           "pas été ajoutée à la main lors de la remise.")
        elif result.get('drawer_signature_seen'):
            reasons.append("Seule la signature du tireur (sur le chèque) a été vue : "
                           "la personne qui a reçu le chèque n'a pas signé la photocopie.")
        else:
            reasons.append("Aucune signature de la personne qui a reçu le chèque n'a été "
                           "vue sur la décharge.")
    if not copy.get('is_photocopy', True):
        if outcome['verdict'] == 'match':
            outcome['verdict'] = 'uncertain'
        reasons.append("Le chèque semble être l'original, pas une photocopie.")
    return outcome


def worst(verdicts):
    """Le pire verdict d'un ensemble (ordre de ``VERDICTS``)."""
    ranked = [v for v in verdicts if v in VERDICTS]
    return max(ranked, key=VERDICTS.index) if ranked else 'match'
