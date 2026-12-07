# -*- coding: utf-8 -*-
"""Lecture de la décharge signée (photo ou scan) par Claude, puis contrôle.

La décharge d'un chèque porte la PHOTOCOPIE du chèque remis et la signature
de la personne qui l'a reçu. La photo prise par la secrétaire est confiée à
un modèle de vision (API Anthropic) qui TRANSCRIT ce qu'il voit, dans un JSON
contraint par un schéma : type de document, chaque photocopie de chèque
(numéro, montant, bénéficiaire, ligne magnétique), signature, qualité.

Le modèle ne reçoit volontairement AUCUNE information sur le chèque attendu :
il lirait ce qu'il s'attend à voir, et le contrôle perdrait son sens. La
comparaison avec la fiche de remise (numéro, montant, bénéficiaire) est faite
ensuite par ce module, de façon déterministe (``compare``).

Paramètres système (écran « Contrôle des décharges ») :
  - ``ivorycocoa_secretariat.discharge_ai_api_key`` (sinon la clé de la
    lecture des tickets de labo, sinon ``ANTHROPIC_API_KEY``) ;
  - ``ivorycocoa_secretariat.discharge_ai_model`` (défaut : claude-opus-5-5) ;
  - ``ivorycocoa_secretariat.discharge_ai_effort`` (défaut : high).
"""

import base64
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
    'recipient_signature_present': {'type': 'boolean'},
    'recipient_name_written': _STR,
    'recipient_id_number_written': _STR,
    'date_written': _STR,
    'photo_issues': {'type': 'array', 'items': _enum(PHOTO_ISSUES)},
    'overall_legibility': _enum(LEGIBILITY),
    'comments': _STR,
})

SYSTEM_PROMPT = """\
Tu examines la photo (ou le scan) d'une DÉCHARGE DE REMISE DE CHÈQUE, chez \
IVORY COCOA PRODUCTS (Côte d'Ivoire). Le secrétariat remet un chèque à son \
bénéficiaire ; celui-ci signe une décharge qui doit porter la PHOTOCOPIE du \
chèque remis. Ta transcription sert à vérifier que la décharge correspond \
bien au chèque : transcris fidèlement ce qui est visible, sans rien deviner \
ni corriger. Une valeur illisible ou absente vaut "" (chaîne vide).

Le document attendu :
- Souvent un formulaire imprimé « DÉCHARGE DE REMISE DE CHÈQUE(S) » : texte \
« Je soussigné(e) … reconnais avoir reçu … », un tableau des chèques, des \
lignes manuscrites (nom, pièce d'identité, téléphone, « Fait à … le … »), des \
signatures, et un ou plusieurs cadres où figure la photocopie du chèque. \
Parfois une simple feuille : photocopie du chèque avec la mention « reçu » \
ou « bon pour décharge », un nom, une date et une signature.
- La photocopie d'un chèque ivoirien porte : le nom de la banque, « Payez \
contre ce chèque » suivi du montant en lettres, le montant en chiffres dans \
un cadre (souvent entre # ou *), « à l'ordre de » / bénéficiaire, le lieu et \
la date, la signature du tireur, et en bas la ligne magnétique (CMC7 : \
groupes de chiffres séparés par des symboles). Le numéro du chèque (souvent \
7 chiffres) est imprimé en haut du chèque ET au début de la ligne CMC7.

Indique dans « document_kind » :
- « discharge_with_cheque_copy » : une décharge (texte de reçu ou signature \
de réception) qui montre au moins une photocopie de chèque ;
- « discharge_without_cheque_copy » : une décharge sans photocopie de chèque \
visible (le tableau imprimé des chèques ne compte pas comme une photocopie) ;
- « cheque_only » : seulement un chèque (original ou copie), sans décharge ;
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
- « is_photocopy » : true si c'est une photocopie (grise, plate), false si \
c'est vraisemblablement le chèque original photographié ;
- « legibility » : lisibilité de CE chèque.
Les lignes du tableau imprimé du formulaire ne sont PAS des photocopies : \
ne les mets pas dans « cheque_copies ».

Autres champs :
- « form_references » : références imprimées par le formulaire (ex. \
« Remise n° 123 », « Chèque 1234567 ») ;
- « recipient_signature_present » : true si la zone de signature du \
bénéficiaire (ou de son mandataire) porte une signature manuscrite ;
- « recipient_name_written », « recipient_id_number_written », \
« date_written » : ce que la personne a écrit à la main ;
- « photo_issues » : défauts de la photo qui gênent la lecture ;
- « overall_legibility » : lisibilité de l'ensemble ;
- « comments » : une ou deux phrases sur ce qui gêne ou étonne (ratures, \
montant en chiffres et en lettres discordants, plusieurs chèques…), sinon "".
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
    return {
        'document_kind': kind if kind in DOCUMENT_KINDS else 'other',
        'cheque_copies': copies,
        'form_references': [text(r) for r in result.get('form_references') or [] if text(r)],
        'recipient_signature_present': bool(result.get('recipient_signature_present')),
        'recipient_name_written': text(result.get('recipient_name_written')),
        'recipient_id_number_written': text(result.get('recipient_id_number_written')),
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
        'signature': bool(result.get('recipient_signature_present')),
    }
    kind = result.get('document_kind')
    poor = result.get('overall_legibility') == 'poor'

    if kind in ('other', 'cheque_only') and not (
            kind == 'cheque_only' and outcome['signature']):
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
        reasons.append("Aucune signature du bénéficiaire n'a été vue sur la décharge.")
    if not copy.get('is_photocopy', True):
        if outcome['verdict'] == 'match':
            outcome['verdict'] = 'uncertain'
        reasons.append("Le chèque semble être l'original, pas une photocopie.")
    return outcome


def worst(verdicts):
    """Le pire verdict d'un ensemble (ordre de ``VERDICTS``)."""
    ranked = [v for v in verdicts if v in VERDICTS]
    return max(ranked, key=VERDICTS.index) if ranked else 'match'
