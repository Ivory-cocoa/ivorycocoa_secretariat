# -*- coding: utf-8 -*-
"""Contrôle de la décharge signée par l'IA, avant de confirmer une remise.

Une **tentative** = une ou plusieurs photos de la décharge, lues par le
modèle (``discharge_reader``), puis confrontées à chaque chèque concerné :
le chèque photographié pour, et les autres chèques « à remettre » du même
bénéficiaire (une décharge imprimée couvre tous ses chèques). Toutes les
tentatives sont gardées, réussies ou non : c'est la trace de ce qui a été
photographié, par qui et quand.

Règle (``_decision``), selon le mode de la destination :

==================  ===========================  ==========================
Verdict             Mode « bloquant »            Mode « avertissement »
==================  ===========================  ==========================
conforme            remise confirmée             remise confirmée
incertain           justification exigée         justification exigée
photo illisible     reprendre la photo (après    justification exigée
                    3 essais : justification)
pas une décharge,   refusé (seul le Responsable  justification exigée
pas de photocopie,  peut passer outre, motif à
autre chèque        l'appui)
IA indisponible     remise confirmée, contrôle   idem
                    refait plus tard (tâche)
==================  ===========================  ==========================

Toute remise confirmée sans verdict « conforme » est signalée « à
vérifier » au Responsable du secrétariat (activité).

Preuve de la personne (``_proof``) : la décharge porte le CACHET du
fournisseur ou, à défaut, la photocopie de la PIÈCE D'IDENTITÉ de la
personne venue retirer le chèque (son coursier le plus souvent). La
secrétaire dit si le cachet y est (case préremplie par la lecture) ; un
cachet annoncé que l'IA ne voit pas, photocopié, ou au nom d'un autre, et
une pièce absente ou différente quand elle est exigée, demandent une
justification — jamais un blocage.
"""

import base64
import json
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from . import discharge_reader

_logger = logging.getLogger(__name__)

MANAGER = 'ivorycocoa_secretariat.group_secretariat_manager'

VERDICT_SELECTION = [
    ('match', "Conforme"),
    ('uncertain', "Incertain"),
    ('poor_photo', "Photo illisible"),
    ('no_cheque_copy', "Pas de photocopie du chèque"),
    ('not_discharge', "Pas une décharge"),
    ('mismatch', "Autre chèque"),
    ('unavailable', "IA indisponible"),
]
CRITERION_SELECTION = [
    ('match', "Conforme"),
    ('near', "Approchant"),
    ('mismatch', "Différent"),
    ('unread', "Illisible"),
]
#: Verdicts qui ferment la porte en mode bloquant (Responsable excepté).
HARD_BLOCK = ('no_cheque_copy', 'not_discharge', 'mismatch')
#: Photos illisibles tolérées avant d'accepter une justification.
RETAKE_ATTEMPTS = 3
#: Une tentative sert à confirmer dans ce délai ; au-delà, reprendre la photo.
CHECK_VALIDITY = timedelta(hours=12)
#: Longueur minimale d'une justification.
REASON_MIN_LENGTH = 10
#: Tentatives du contrôle différé (IA indisponible au moment de la remise).
MAX_DEFERRED_RETRIES = 6


class SecretariatDischargeCheck(models.Model):
    _name = 'secretariat.cheque.discharge.check'
    _description = "Contrôle d'une décharge par l'IA"
    _order = 'id desc'
    _rec_name = 'name'

    name = fields.Char(compute='_compute_name')
    company_id = fields.Many2one(
        'res.company', related='delivery_id.company_id', store=True)
    delivery_id = fields.Many2one(
        'secretariat.cheque.delivery', string="Chèque photographié",
        required=True, index=True, ondelete='cascade')
    destination_id = fields.Many2one(
        related='delivery_id.destination_id', store=True)
    user_id = fields.Many2one(
        'res.users', string="Par", required=True, index=True,
        default=lambda self: self.env.user, ondelete='restrict')
    channel = fields.Selection(
        [('mobile', "Application mobile"), ('web', "Odoo"),
         ('deferred', "Contrôle différé")],
        string="Canal", required=True, default='web')
    client_uuid = fields.Char(
        string="Identifiant de l'envoi", index=True, copy=False,
        help="Fourni par l'application : un même envoi répété (réseau "
             "coupé) ne crée pas deux contrôles.")
    attachment_ids = fields.Many2many(
        'ir.attachment', 'secretariat_discharge_check_attachment_rel',
        'check_id', 'attachment_id', string="Photos")
    verdict = fields.Selection(VERDICT_SELECTION, string="Verdict",
                               required=True, default='unavailable')
    reasons = fields.Text(string="Constats")
    error_message = fields.Char(string="Erreur")
    line_ids = fields.One2many(
        'secretariat.cheque.discharge.check.line', 'check_id',
        string="Chèques confrontés")
    document_kind = fields.Char(string="Document lu")
    signature_present = fields.Boolean(
        string="Signature vue",
        help="Signature du bénéficiaire ajoutée à la main sur la décharge "
             "(la signature du tireur, reproduite par la photocopie, ne "
             "compte pas).")
    signature_state = fields.Selection([
        ('handwritten', "Ajoutée à la main"),
        ('unclear', "Douteuse"),
        ('copied', "Photocopiée"),
        ('none', "Absente"),
    ], string="Signature du bénéficiaire")
    stamp_state = fields.Selection([
        ('applied', "Apposé sur la décharge"),
        ('unclear', "Douteux"),
        ('copied', "Photocopié"),
        ('drawer', "Celui d'ICP seulement"),
        ('none', "Absent"),
    ], string="Cachet du fournisseur",
        help="Cachet du fournisseur lu sur la décharge. Seul un cachet "
             "apposé à l'encre sur la feuille compte ; celui d'ICP, "
             "reproduit avec le chèque, jamais.")
    stamp_name_read = fields.Char(string="Nom sur le cachet")
    stamp_details_read = fields.Char(string="Autres mentions du cachet")
    stamp_legibility = fields.Char(string="Lisibilité du cachet")
    receipt_mention_read = fields.Char(string="Mention de réception")
    recipient_name_read = fields.Char(string="Nom écrit")
    id_document_seen = fields.Boolean(
        string="Pièce photocopiée",
        help="La photocopie de la pièce d'identité figure sur la décharge.")
    id_document_kind = fields.Char(string="Type de pièce lu")
    recipient_id_read = fields.Char(
        string="N° de pièce lu",
        help="Numéro lu sur la photocopie de la pièce d'identité (à défaut, "
             "écrit à la main sur la décharge).")
    id_document_name = fields.Char(string="Nom sur la pièce")
    id_document_expiry = fields.Char(string="Pièce valable jusqu'au")
    id_document_legibility = fields.Char(string="Lisibilité de la pièce")
    result_json = fields.Text(string="Lecture brute")
    model_name = fields.Char(string="Modèle")
    input_tokens = fields.Integer()
    output_tokens = fields.Integer()
    duration_s = fields.Float(string="Durée (s)", digits=(6, 1))
    used = fields.Boolean(
        string="Ayant servi", readonly=True,
        help="La remise a été confirmée avec ce contrôle.")

    _sql_constraints = [
        ('client_uuid_uniq', 'UNIQUE(client_uuid)',
         "Cet envoi a déjà été contrôlé."),
    ]

    @api.depends('delivery_id', 'create_date')
    def _compute_name(self):
        for check in self:
            check.name = _("Contrôle n° %(id)s — %(cheque)s",
                           id=check.id or '…', cheque=check.delivery_id.name or '')

    # ------------------------------------------------------------------
    # Création d'un contrôle
    # ------------------------------------------------------------------
    @api.model
    def _candidates(self, deliveries, force=False):
        """Chèques auxquels confronter la photo : ceux choisis, plus les
        autres chèques « à remettre » du même bénéficiaire que l'utilisateur
        voit (une décharge imprimée les regroupe).

        Une destination peut ne pas proposer ces autres chèques
        (``propose_same_beneficiary`` décoché) : la remise s'en tient alors
        aux chèques choisis — ni liste, ni suggestion de l'IA. ``force``
        ignore ce réglage (chèques que la secrétaire a elle-même demandés
        ensemble : « Tout remettre »)."""
        Delivery = self.env['secretariat.cheque.delivery']
        others = Delivery.browse()
        for delivery in deliveries:
            if not force and not delivery.destination_id.sudo().propose_same_beneficiary:
                continue
            domain = [('state', '=', 'to_deliver'),
                      ('destination_id', '=', delivery.destination_id.id),
                      ('id', 'not in', deliveries.ids)]
            if delivery.partner_id:
                domain.append(('partner_id', '=', delivery.partner_id.id))
            else:
                domain.append(('beneficiary', '=ilike', delivery.beneficiary or ''))
            others |= Delivery.search(domain, limit=20)
        return deliveries | others

    @api.model
    def _create_and_run(self, deliveries, files, channel='web', client_uuid=None):
        """Enregistre les photos et lance la lecture.

        ``deliveries`` : chèques choisis par la secrétaire (le premier est
        « le chèque photographié »). ``files`` : liste de
        ``(nom, contenu binaire, type MIME)``. Contrôle des droits : ceux
        d'une remise (la secrétaire de la destination, ou le Responsable).
        """
        if not deliveries:
            raise UserError(_("Aucun chèque à contrôler."))
        deliveries._check_user_can_act()
        if client_uuid:
            existing = self.sudo().search([('client_uuid', '=', client_uuid)], limit=1)
            if existing:
                if existing.user_id != self.env.user:
                    raise AccessError(_("Cet envoi appartient à une autre personne."))
                return existing.with_env(self.env)
        not_pending = deliveries.filtered(lambda d: d.state != 'to_deliver')
        if not_pending:
            raise UserError(_("Ces chèques ne sont plus « à remettre » : %s",
                              ", ".join(not_pending.mapped('name'))))
        if not files:
            raise UserError(_("Photographiez la décharge signée."))
        if len(files) > discharge_reader.MAX_FILES:
            raise UserError(_("Quatre photos au plus par décharge."))
        for name, _raw, mimetype in files:
            if not (mimetype or '').startswith(('image/', 'application/pdf')):
                raise UserError(_("« %s » n'est ni une photo ni un PDF.", name))

        main = deliveries[0]
        check = self.sudo().create({
            'delivery_id': main.id,
            'user_id': self.env.user.id,
            'channel': channel,
            'client_uuid': client_uuid or False,
        })
        Attachment = self.env['ir.attachment'].sudo()
        attachments = Attachment.browse()
        for index, (name, raw, mimetype) in enumerate(files, start=1):
            attachments |= Attachment.create({
                'name': name or _("Décharge %s.jpg", index),
                'raw': raw,
                'mimetype': mimetype,
                'res_model': self._name,
                'res_id': check.id,
            })
        check.attachment_ids = [(6, 0, attachments.ids)]
        check._run(self._candidates(deliveries))
        return check.with_env(self.env)

    def _files(self):
        self.ensure_one()
        return [a.raw for a in self.attachment_ids.sudo() if a.raw]

    @api.model
    def _ai_active(self, deliveries):
        """Le contrôle s'applique : une clé d'API est configurée et une des
        destinations ne l'a pas désactivé."""
        if not discharge_reader.get_config(self.env)[0]:
            return False
        return any(mode != 'off' for mode in
                   deliveries.mapped('destination_id.discharge_ai_mode'))

    def _run(self, candidates):
        """Lecture par l'IA puis confrontation à ``candidates``. Ne lève
        pas : une panne donne le verdict « IA indisponible »."""
        self.ensure_one()
        check = self.sudo()
        if not self._ai_active(candidates):
            check.write({'verdict': 'unavailable',
                         'error_message': _("Contrôle par l'IA désactivé ou non configuré."),
                         'reasons': False})
            check.line_ids = [(5, 0, 0)] + [
                (0, 0, {'delivery_id': d.id, 'verdict': 'unavailable'})
                for d in candidates]
            return
        try:
            result, meta = discharge_reader.read_discharge(self.env, check._files())
        except discharge_reader.DischargeReadError as exc:
            _logger.warning("Contrôle de décharge %s : %s", check.id, exc)
            check.write({'verdict': 'unavailable', 'error_message': str(exc)[:250],
                         'reasons': str(exc)})
            check.line_ids = [(5, 0, 0)] + [
                (0, 0, {'delivery_id': d.id, 'verdict': 'unavailable'})
                for d in candidates]
            return
        check._apply_result(result, meta, candidates)

    def _apply_result(self, result, meta, candidates):
        """Enregistre la lecture et le verdict de chaque chèque."""
        self.ensure_one()
        lines = [(5, 0, 0)]
        main = self.delivery_id
        main_outcome = None
        for delivery in candidates:
            outcome = discharge_reader.compare(result, delivery._discharge_expected())
            if delivery == main:
                main_outcome = outcome
            lines.append((0, 0, {
                'delivery_id': delivery.id,
                'verdict': outcome['verdict'],
                'number_result': outcome['number'],
                'amount_result': outcome['amount'],
                'payee_result': outcome['payee'],
                'number_read': outcome['number_read'][:64],
                'amount_read': outcome['amount_read'][:64],
                'payee_read': outcome['payee_read'][:128],
                'reasons': "\n".join(outcome['reasons']),
            }))
        main_outcome = main_outcome or discharge_reader.compare(
            result, main._discharge_expected())
        id_number, id_name, id_seen = discharge_reader.id_document_reading(result)
        id_doc = result.get('id_document') or {}
        stamp = discharge_reader.stamp_check(
            result, main._stamp_expected_names(), main._drawer_names())
        self.write({
            'stamp_state': stamp['state'],
            'stamp_name_read': stamp['name'][:128] or False,
            'stamp_details_read': stamp['details'][:250] or False,
            'stamp_legibility': stamp['legibility'][:16] or False,
            'verdict': main_outcome['verdict'],
            'reasons': "\n".join(main_outcome['reasons']),
            'error_message': False,
            'line_ids': lines,
            'document_kind': result.get('document_kind'),
            'signature_present': result.get('recipient_signature_present'),
            'signature_state': result.get('signature_state') or 'none',
            'receipt_mention_read': (result.get('receipt_mention_written') or '')[:128],
            'recipient_name_read': (result.get('recipient_name_written') or '')[:128],
            'recipient_id_read': id_number[:64],
            'id_document_name': id_name[:128],
            'id_document_seen': id_seen,
            'id_document_kind': (id_doc.get('kind') or '')[:32] if id_seen else False,
            'id_document_expiry': (id_doc.get('expiry_date') or '')[:32] if id_seen else False,
            'id_document_legibility': (id_doc.get('legibility') or '')[:16] if id_seen else False,
            'result_json': json.dumps(result, ensure_ascii=False, indent=1),
            'model_name': meta.get('model'),
            'input_tokens': meta.get('input_tokens') or 0,
            'output_tokens': meta.get('output_tokens') or 0,
            'duration_s': meta.get('duration_s') or 0.0,
        })

    # ------------------------------------------------------------------
    # Décision
    # ------------------------------------------------------------------
    def _lines_for(self, deliveries):
        self.ensure_one()
        lines = self.line_ids.filtered(lambda l: l.delivery_id in deliveries)
        missing = deliveries - lines.delivery_id
        if missing:
            raise UserError(_(
                "Cette photo n'a pas été confrontée à : %s. Reprenez la photo "
                "en choisissant ces chèques.", ", ".join(missing.mapped('name'))))
        return lines

    def _identity_read(self, on_date=None):
        """Identité de la personne qui reçoit le chèque, LUE sur la décharge :
        de quoi préremplir la remise (application, guichet, assistant). La
        secrétaire la compare à la pièce présentée et la corrige au besoin.
        ``on_date`` : date de remise, pour dire si la pièce est expirée."""
        self.ensure_one()
        try:
            result = json.loads(self.result_json or '{}')
        except ValueError:
            result = {}
        proposal = discharge_reader.identity_proposal(result if isinstance(result, dict) else {})
        # Les champs enregistrés font foi (lectures d'avant ce champ JSON).
        number = self.recipient_id_read or proposal['number']
        kind = proposal['kind'] or (
            self.id_document_kind if self.id_document_kind in discharge_reader.ID_KIND_LABELS else '')
        expiry_text = self.id_document_expiry or proposal['expiry']
        expiry = discharge_reader.parse_date(expiry_text)
        on_date = on_date or fields.Date.context_today(self)
        usable = len(discharge_reader.id_number_key(number)) >= 5
        return {
            'seen': bool(self.id_document_seen),
            'kind': kind,
            'kind_label': discharge_reader.ID_KIND_LABELS.get(kind, ''),
            'number': number,
            'number_source': proposal['number_source'] or ('id' if self.id_document_seen and number else ''),
            'number_display': discharge_reader.id_number_display(kind, number),
            # Un numéro trop court n'est pas proposé : il serait refusé.
            'usable': usable,
            'name': self.id_document_name or proposal['name'],
            'name_source': 'id' if self.id_document_name else proposal['name_source'],
            'name_written': self.recipient_name_read or proposal['name_written'],
            'expiry': expiry_text or '',
            'expiry_date': fields.Date.to_string(expiry) if expiry else '',
            'expired': bool(expiry and expiry < on_date),
            'legibility': self.id_document_legibility or proposal['legibility'] or '',
        }

    def _identity_for_delivery(self, id_number, id_kind=None, on_date=None):
        """Ce que la fiche de remise retient de la pièce : type, date
        d'expiration, et d'où vient le numéro enregistré."""
        self.ensure_one()
        read = self._identity_read(on_date)
        outcome = discharge_reader.compare_id_number(id_number, read['number']) \
            if read['usable'] else 'unread'
        if outcome == 'match':
            source = 'scan'
        elif outcome in ('near', 'mismatch'):
            source = 'scan_edited'
        else:
            source = 'manual'
        same_document = outcome in ('match', 'near')
        kind = id_kind if id_kind in discharge_reader.ID_KIND_LABELS else (
            discharge_reader.id_kind_from_text(id_number)
            or (read['kind'] if same_document else ''))
        return {
            'kind': kind or False,
            'expiry': fields.Date.to_date(read['expiry_date']) if same_document and read['expiry_date'] else False,
            'source': source,
        }

    def _result(self):
        self.ensure_one()
        try:
            result = json.loads(self.result_json or '{}')
        except ValueError:
            result = {}
        return result if isinstance(result, dict) else {}

    def _stamp_read(self, deliveries=None, courier=None):
        """Cachet du fournisseur lu sur la décharge, confronté au
        bénéficiaire de chacun des ``deliveries`` (par défaut, le chèque
        photographié) : dict de ``discharge_reader.stamp_check`` (le moins
        bon des chèques ; ``proves`` seulement s'il vaut pour tous) plus
        ``seen``, ``state_label`` et ``expected`` (le nom attendu).

        Cachet à un autre nom que le bénéficiaire, accepté par le réglage
        de la destination : ``name_waived``. Si la destination exige alors
        un coursier confirmé, ``courier`` (dict ``name``, ``phone``,
        ``id_number``, ``courier_id`` ; ``None`` : pas encore saisi) est
        consulté : ``courier_needed`` (accepté sous réserve du coursier),
        ``courier_unconfirmed`` (refusé : coursier pas confirmé)."""
        self.ensure_one()
        deliveries = deliveries or self.delivery_id
        result = self._result()
        order = ('match', 'near', 'unread', 'mismatch')
        readings = []
        for delivery in deliveries:
            names = delivery._stamp_expected_names()
            if 'supplier_stamp' in result:
                one = discharge_reader.stamp_check(result, names, delivery._drawer_names())
            else:
                # Lecture enregistrée sans le JSON du cachet : les champs.
                state = self.stamp_state or 'none'
                seen = state in ('applied', 'unclear', 'copied')
                name = (self.stamp_name_read or '') if seen else ''
                name_result = discharge_reader.holder_name_result(names, name) if seen else 'unread'
                one = {'state': state, 'name': name,
                       'details': (self.stamp_details_read or '') if seen else '',
                       'legibility': (self.stamp_legibility or '') if seen else '',
                       'name_result': name_result,
                       'proves': state == 'applied' and name_result in ('match', 'near')}
            # Destination qui accepte un cachet à un autre nom : un cachet
            # apposé suffit (le cachet d'ICP et la photocopie, jamais),
            # avec un coursier confirmé si elle l'exige.
            one.update(name_waived=False, courier_needed=False, courier_unconfirmed=False)
            rule = one['state'] == 'applied' and one['name_result'] == 'mismatch' \
                and delivery._stamp_any_rule()
            if rule == 'confirmed':
                confirmed = delivery._courier_confirmed(courier)
                one['courier_needed'] = confirmed is None
                one['courier_unconfirmed'] = confirmed is False
                rule = rule if confirmed is not False else False
            if rule:
                one.update(name_waived=True, proves=True)
            readings.append((delivery, one))
        delivery, worst = max(readings, key=lambda item: (
            not item[1]['proves'], order.index(item[1]['name_result'])))
        # ``name_waived`` (nom différent accepté par le réglage) est celui
        # du chèque le moins bien couvert : un chèque d'une destination
        # stricte n'est jamais couvert par le réglage d'une autre.
        reading = dict(worst)
        reading.update({
            'proves': all(one['proves'] for _d, one in readings),
            'seen': reading['state'] in ('applied', 'unclear', 'copied'),
            'state_label': dict(self._fields['stamp_state'].selection).get(reading['state'], ''),
            'expected': delivery.beneficiary or delivery.partner_id.name or '',
        })
        return reading

    def _identity(self, id_number, required=True):
        """Pièce saisie / pièce écrite sur la décharge : dict ``result``
        ('match' | 'near' | 'mismatch' | 'unread'), ``read``, ``message``
        (vide si rien à signaler). ``required`` : la pièce doit figurer sur
        la décharge (pas de cachet du fournisseur, ou destination qui
        l'exige toujours) ; sinon seule une pièce saisie ET différente de
        celle lue est signalée."""
        self.ensure_one()
        read = self.recipient_id_read or ''
        result = discharge_reader.compare_id_number(id_number, read)
        message = ''
        if result == 'unread' and not required:
            message = ''
        elif result == 'unread' and not self.id_document_seen:
            message = _("La photocopie de la pièce d'identité n'apparaît pas sur la "
                        "décharge.")
        elif result == 'unread':
            message = _("Le numéro de la pièce d'identité est illisible sur la "
                        "photocopie : comparez-le de vos yeux.")
        elif result == 'mismatch':
            message = _("Le numéro de la pièce photocopiée sur la décharge "
                        "(%(read)s) ne correspond pas à celui saisi (%(typed)s).",
                        read=read, typed=(id_number or '').strip())
        return {'result': result, 'read': read, 'message': message}

    def _stamp_message(self, deliveries, stamp, courier=None):
        """Le cachet annoncé par la secrétaire (``stamp`` vrai) confronté à
        la lecture : message à justifier, ou ''. Un cachet douteux ou au nom
        illisible n'est pas signalé : la secrétaire l'a vu et l'a coché."""
        if not stamp:
            return ''
        read = self._stamp_read(deliveries, courier)
        if read['state'] == 'none':
            return _("Vous indiquez que la décharge porte le cachet du fournisseur, "
                     "mais aucun cachet n'y a été vu.")
        if read['state'] == 'drawer':
            return _("Le seul cachet vu sur la décharge est celui d'ICP (sur le "
                     "chèque) : ce n'est pas le cachet du fournisseur.")
        if read['state'] == 'copied':
            return _("Le cachet vu fait partie de la photocopie : il n'a pas été "
                     "apposé sur la décharge lors de la remise.")
        if read['name_result'] == 'mismatch' and not read.get('name_waived'):
            message = _("Le cachet porte « %(read)s », pas le nom du bénéficiaire "
                        "(%(expected)s).", read=read['name'], expected=read['expected'])
            if read.get('courier_unconfirmed'):
                message += " " + _(
                    "La destination n'accepte un cachet à un autre nom qu'avec un "
                    "coursier confirmé de ce fournisseur, et cette personne ne l'est "
                    "pas encore : saisissez sa pièce d'identité (répondez « Non » "
                    "au cachet), ou justifiez.")
            return message
        return ''

    def _proof(self, deliveries, id_number=None, stamp=None, courier=None):
        """Messages à justifier sur la preuve de la personne : cachet du
        fournisseur, sinon pièce d'identité. ``None`` = pas encore saisi
        (rien n'est confronté)."""
        messages = []
        if stamp is not None:
            messages.append(self._stamp_message(deliveries, stamp, courier))
        if id_number is not None:
            required = deliveries._id_required(bool(stamp))
            messages.append(self._identity(id_number, required=required)['message'])
        return [m for m in messages if m]

    def _decision(self, deliveries, user=None, id_number=None, stamp=None, courier=None):
        """Ce que la règle permet pour confirmer ``deliveries`` avec ce
        contrôle : dict ``action`` ('confirm' | 'reason' | 'retake' |
        'blocked' | 'skip'), ``verdict``, ``message``.

        ``stamp`` : la secrétaire dit que la décharge porte le cachet du
        fournisseur ; ``id_number`` : pièce d'identité saisie. Un écart
        (voir ``_proof``) laisse la remise possible mais exige une
        justification (la lecture peut se tromper). ``None`` = pas encore
        saisi, pas confronté. ``courier`` : la personne qui retire le chèque
        (voir ``_stamp_read``)."""
        decision = self._base_decision(deliveries, user=user)
        if (id_number is None and stamp is None) or decision['verdict'] == 'unavailable' \
                or decision['action'] not in ('confirm', 'reason'):
            return decision
        messages = self._proof(deliveries, id_number=id_number, stamp=stamp, courier=courier)
        if messages:
            decision = dict(decision, action='reason', message="\n".join(
                filter(None, [decision['message']] + messages)))
        return decision

    def _base_decision(self, deliveries, user=None):
        self.ensure_one()
        user = user or self.env.user
        modes = set(deliveries.mapped('destination_id.discharge_ai_mode'))
        if modes <= {'off'} or not self._ai_active(deliveries):
            return {'action': 'skip', 'verdict': self.verdict, 'message': ''}
        mode = 'block' if 'block' in modes else 'warn'
        lines = self._lines_for(deliveries)
        verdict = discharge_reader.worst(lines.mapped('verdict')) \
            if 'unavailable' not in lines.mapped('verdict') else 'unavailable'
        reasons = "\n".join(filter(None, set(lines.mapped('reasons')))) or self.reasons or ''
        if verdict == 'match':
            return {'action': 'confirm', 'verdict': verdict, 'message': reasons}
        if verdict == 'unavailable':
            return {'action': 'confirm', 'verdict': verdict, 'message': _(
                "Contrôle par l'IA indisponible (%s). La remise peut être "
                "confirmée : la décharge sera contrôlée automatiquement plus "
                "tard.", self.error_message or _("panne passagère"))}
        if mode == 'warn' or verdict == 'uncertain':
            return {'action': 'reason', 'verdict': verdict, 'message': reasons}
        if verdict == 'poor_photo':
            attempts = self.sudo().search_count([
                ('delivery_id', 'in', deliveries.ids),
                ('verdict', '=', 'poor_photo')])
            if attempts >= RETAKE_ATTEMPTS:
                return {'action': 'reason', 'verdict': verdict, 'message': reasons}
            return {'action': 'retake', 'verdict': verdict, 'message': reasons}
        if user.has_group(MANAGER):
            return {'action': 'reason', 'verdict': verdict, 'message': reasons}
        return {'action': 'blocked', 'verdict': verdict, 'message': reasons}

    def _suggested_deliveries(self, chosen):
        """Autres chèques du même bénéficiaire reconnus sur la photo."""
        self.ensure_one()
        return self.line_ids.filtered(
            lambda l: l.verdict == 'match' and l.delivery_id not in chosen
            and l.delivery_id.state == 'to_deliver').delivery_id

    def _confirm(self, deliveries, delivered_date, recipient_name,
                 recipient_id_number=False, recipient_phone=False,
                 reason=False, note=False, recipient_id_kind=False,
                 supplier_stamp=None, courier_id=None):
        """Confirme la remise de ``deliveries`` avec la décharge de ce
        contrôle, si la règle le permet. ``supplier_stamp`` : la décharge
        porte le cachet du fournisseur (dit par la secrétaire) ; ``None``
        (application d'avant le cachet) vaut « non » : la pièce est exigée."""
        self.ensure_one()
        deliveries._check_user_can_act()
        if self.user_id != self.env.user and not self.env.user.has_group(MANAGER):
            raise AccessError(_("Ce contrôle a été fait par une autre personne."))
        if self.used:
            raise UserError(_("Cette photo a déjà servi à confirmer une remise."))
        if fields.Datetime.now() - self.create_date > CHECK_VALIDITY:
            raise UserError(_(
                "La photo date de plus de 12 heures : reprenez-la pour confirmer."))
        stamp = bool(supplier_stamp)
        deliveries._check_recipient_id_number(recipient_id_number, stamp=stamp)
        courier = {'name': recipient_name, 'phone': recipient_phone,
                   'id_number': recipient_id_number, 'courier_id': courier_id}
        decision = self._decision(deliveries, id_number=recipient_id_number or '',
                                  stamp=stamp, courier=courier)
        action = decision['action']
        if action == 'retake':
            raise UserError(_("Photo à reprendre : %s", decision['message']))
        if action == 'blocked':
            raise UserError(_(
                "La décharge ne correspond pas au chèque : %s\n\nReprenez la "
                "photo de la bonne décharge, ou demandez au Responsable du "
                "secrétariat.", decision['message']))
        reason = (reason or '').strip()
        if action == 'reason' and len(reason) < REASON_MIN_LENGTH:
            raise UserError(_(
                "Le contrôle n'a pas confirmé la décharge (%s). Expliquez en "
                "une phrase pourquoi vous confirmez quand même.",
                decision['message'] or dict(VERDICT_SELECTION)[decision['verdict']]))
        uploads = [(a.name, a.datas, a.mimetype) for a in self.attachment_ids.sudo()]
        read = decision['verdict'] != 'unavailable' and action != 'skip'
        identity = self._identity_for_delivery(
            recipient_id_number or '', recipient_id_kind, delivered_date) \
            if read and recipient_id_number else None
        stamp_read = self._stamp_read(deliveries, courier) if read and stamp else {}
        deliveries._confirm_delivery(
            delivered_date, recipient_name, recipient_id_number,
            recipient_phone, uploads, note=note, identity=identity,
            supplier_stamp=stamp,
            stamp_name=stamp_read.get('name') if stamp_read.get('seen') else False,
            courier_id=courier_id,
            stamp_name_waived=bool(stamp_read.get('name_waived')))
        state = {'confirm': 'ok', 'reason': 'review', 'skip': 'none'}[action]
        if action == 'confirm' and decision['verdict'] == 'unavailable':
            state = 'pending'
        self.sudo().used = True
        deliveries._set_discharge_ai(self, state, reason if action == 'reason' else False)
        return {'state': state, 'verdict': decision['verdict']}

    # ------------------------------------------------------------------
    # Pour l'application et l'assistant
    # ------------------------------------------------------------------
    def _to_api(self, chosen=None, id_number=None, stamp=None, courier=None):
        """``stamp`` / ``id_number`` : cachet annoncé et pièce saisie par la
        secrétaire, confrontés à la lecture (``None`` : pas encore saisis) ;
        ``courier`` : la personne qui le retire (voir ``_stamp_read``)."""
        self.ensure_one()
        chosen = chosen or self.delivery_id
        decision = self._decision(chosen, id_number=id_number, stamp=stamp,
                                  courier=courier) if chosen else {}
        identity = self._identity(
            id_number, required=chosen._id_required(bool(stamp))) \
            if id_number is not None else {}
        stamp_read = self._stamp_read(chosen, courier)
        return {
            'id': self.id,
            'verdict': self.verdict,
            'verdict_label': dict(VERDICT_SELECTION).get(self.verdict, ''),
            'decision': decision.get('action'),
            'decision_verdict': decision.get('verdict'),
            'message': decision.get('message') or self.reasons or '',
            'signature_present': self.signature_present,
            'signature_state': self.signature_state or (
                'handwritten' if self.signature_present else 'none'),
            'receipt_mention_read': self.receipt_mention_read or '',
            'recipient_name_read': self.recipient_name_read or '',
            'recipient_id_read': self.recipient_id_read or '',
            'id_document_seen': self.id_document_seen,
            'id_document_name': self.id_document_name or '',
            'id_document_expiry': self.id_document_expiry or '',
            'id_result': identity.get('result') or '',
            'id_document_legibility': self.id_document_legibility or '',
            # Identité lue sur la décharge, pour préremplir la remise.
            'identity_read': self._identity_read(),
            # Cachet du fournisseur lu : ``proves`` préremplit la case
            # « la décharge porte le cachet du fournisseur ».
            'stamp_read': stamp_read,
            'stamp_state': stamp_read['state'],
            # Pièce d'identité exigée : sans cachet, ou toujours selon la
            # destination (``id_required_with_stamp``).
            'id_required_with_stamp': chosen._id_required(True),
            'error': self.error_message or '',
            'duration_s': self.duration_s,
            'created_at': fields.Datetime.to_string(self.create_date) + 'Z',
            'lines': [line._to_api() for line in self.line_ids],
            'suggested_delivery_ids': self._suggested_deliveries(chosen).ids,
        }


class SecretariatDischargeCheckLine(models.Model):
    _name = 'secretariat.cheque.discharge.check.line'
    _description = "Chèque confronté à une décharge"
    _order = 'id'

    check_id = fields.Many2one('secretariat.cheque.discharge.check',
                               required=True, ondelete='cascade', index=True)
    delivery_id = fields.Many2one('secretariat.cheque.delivery', string="Chèque",
                                  required=True, ondelete='cascade', index=True)
    verdict = fields.Selection(VERDICT_SELECTION, required=True)
    number_result = fields.Selection(CRITERION_SELECTION, string="Numéro")
    amount_result = fields.Selection(CRITERION_SELECTION, string="Montant")
    payee_result = fields.Selection(CRITERION_SELECTION, string="Bénéficiaire")
    number_read = fields.Char(string="Numéro lu")
    amount_read = fields.Char(string="Montant lu")
    payee_read = fields.Char(string="Bénéficiaire lu")
    reasons = fields.Text(string="Constats")

    def _to_api(self):
        self.ensure_one()
        delivery = self.delivery_id
        return {
            'delivery_id': delivery.id,
            'check_number': delivery.check_number or '',
            'amount': delivery.amount,
            'verdict': self.verdict,
            'number': self.number_result or 'unread',
            'amount_result': self.amount_result or 'unread',
            'payee': self.payee_result or 'unread',
            'number_read': self.number_read or '',
            'amount_read': self.amount_read or '',
            'payee_read': self.payee_read or '',
            'reasons': self.reasons or '',
        }
