# -*- coding: utf-8 -*-
"""Remise des chèques à leurs bénéficiaires par le secrétariat.

Une **remise** naît, une seule par chèque, quand un chèque qui a une
destination est émis — convention ICP : « imprimé = émis », ou déclaré émis
hors Odoo. Elle n'est jamais créée ni supprimée à la main : elle suit le
chèque (``payment.request.check._secretariat_sync_deliveries``).

    À remettre ──(décharge signée)──▶ Remis
        │                               │
        └──(chèque annulé, remis au     └──(Responsable : annuler la
            brouillon, destination          remise, avec motif) ──▶ À remettre
            retirée)──▶ Sans objet

Les champs du chèque sont recopiés (champs liés stockés) : la secrétaire
n'a besoin d'aucun droit sur les demandes de paiement pour faire son travail.
"""

from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.osv import expression
from odoo.tools import format_amount, format_date

#: Contexte posé par le code de confiance (avec sudo) pour écrire les champs
#: protégés d'une remise. Un ``with_context`` venu d'un appel RPC ne suffit
#: pas : l'écriture exige aussi ``env.su``.
SYNC_CONTEXT = 'secretariat_cheque_delivery_sync'
MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'
# Même cachet à un autre nom accepté N fois : proposer de le reconnaître.
STAMP_LEARN_HINT = 2

#: Champs qu'aucune saisie directe ne peut modifier : ils ne changent que par
#: les boutons (accuser réception, confirmer la remise, annuler la remise) ou
#: par la synchronisation avec le chèque.
PROTECTED_FIELDS = {
    'check_id', 'destination_id', 'state', 'auto_cancelled', 'cancel_reason',
    'tracking_forced',
    'received_date', 'received_by_id', 'delivered_date', 'delivered_by_id',
    'delivery_recorded_on', 'recipient_name', 'recipient_id_number',
    'recipient_id_kind', 'recipient_id_expiry', 'recipient_id_source',
    'recipient_phone', 'discharge_attachment_ids', 'reset_count',
    'discharge_stamp', 'discharge_stamp_name', 'stamp_name_waived', 'stamp_agent_id',
    'courier_id', 'courier_vigilance',
    'anomaly_notified', 'discharge_check_id', 'discharge_ai_state',
    'discharge_ai_reason', 'discharge_ai_retries', 'discharge_reviewed_by_id',
    'discharge_reviewed_on', 'confirm_channel',
}

DISCHARGE_AI_STATES = [
    ('none', "Non contrôlée"),
    ('ok', "Conforme"),
    ('pending', "Contrôle en attente"),
    ('review', "À vérifier"),
    ('alert', "Non conforme"),
    ('reviewed', "Vérifiée"),
]

ALERT_LEVELS = [
    ('none', "Sans relance"),
    ('ok', "Dans les délais"),
    ('alert', "En retard"),
    ('critical', "Critique"),
]

#: D'où vient l'identité de la personne qui a reçu le chèque.
ID_SOURCES = [
    ('scan', "Lue sur la décharge"),
    ('scan_edited', "Lue sur la décharge, puis corrigée"),
    ('manual', "Saisie à la main"),
]

#: Formats acceptés pour une décharge : un scan (PDF) ou une photo.
DISCHARGE_MIMETYPES = ('application/pdf', 'image/')
#: Caractères (lettres ou chiffres) au moins dans un numéro de pièce.
ID_NUMBER_MIN_CHARS = 5


def _api_dt(value):
    """Date-heure UTC au format ISO (suffixe Z) pour l'application et le guichet."""
    return fields.Datetime.to_string(value) + 'Z' if value else None


def _api_d(value):
    return fields.Date.to_string(value) if value else None


class SecretariatChequeDelivery(models.Model):
    _name = 'secretariat.cheque.delivery'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = "Remise de chèque"
    _order = 'emission_date desc, id desc'
    _rec_name = 'name'
    _check_company_auto = True

    name = fields.Char(string="Remise", compute='_compute_name', store=True)
    check_id = fields.Many2one(
        'payment.request.check',
        string="Chèque",
        required=True,
        readonly=True,
        index=True,
        ondelete='restrict',
    )
    destination_id = fields.Many2one(
        'secretariat.cheque.destination',
        string="Destination",
        required=True,
        readonly=True,
        index=True,
        tracking=True,
        ondelete='restrict',
    )
    company_id = fields.Many2one(
        'res.company', related='check_id.company_id', store=True, index=True)

    # --- Le chèque, recopié ---------------------------------------------
    check_number = fields.Char(
        string="N° de chèque", related='check_id.check_number', store=True,
        index=True)
    beneficiary = fields.Char(
        string="Bénéficiaire", related='check_id.beneficiary', store=True)
    partner_id = fields.Many2one(
        'res.partner', string="Fournisseur", related='check_id.partner_id',
        store=True, index=True)
    amount = fields.Monetary(
        string="Montant", related='check_id.amount', store=True,
        currency_field='currency_id')
    currency_id = fields.Many2one(
        'res.currency', related='check_id.currency_id', store=True)
    bank_id = fields.Many2one(
        'res.bank', string="Banque", related='check_id.parent_bank_id',
        store=True)
    check_date = fields.Date(
        string="Date du chèque", related='check_id.check_date', store=True)
    memo = fields.Char(string="Mémo", related='check_id.memo', store=True)
    payment_request_ref = fields.Char(
        string="Demande de paiement",
        related='check_id.payment_request_id.reference', store=True,
        index=True)
    check_state = fields.Selection(
        related='check_id.state', string="État du chèque", store=True)
    emission_date = fields.Date(
        string="Émis le",
        compute='_compute_emission_date',
        store=True,
        index=True,
        help="Première impression du chèque, ou date déclarée s'il a été émis "
             "hors Odoo. Les délais de remise se comptent depuis cette date.",
    )

    # --- La remise -------------------------------------------------------
    state = fields.Selection(
        [
            ('to_deliver', "À remettre"),
            ('delivered', "Remis"),
            ('untracked', "Avant le suivi"),
            ('cancelled', "Sans objet"),
        ],
        string="Statut",
        default='to_deliver',
        required=True,
        readonly=True,
        index=True,
        tracking=True,
    )
    tracking_required = fields.Boolean(
        related='destination_id.tracking_required',
        string="Suivi obligatoire")
    auto_cancelled = fields.Boolean(
        readonly=True,
        help="Mise « sans objet » par le système (chèque annulé, remis au "
             "brouillon, destination retirée) : elle revient d'elle-même "
             "« à remettre » si le chèque est de nouveau émis.")
    cancel_reason = fields.Char(string="Motif", readonly=True)
    tracking_forced = fields.Boolean(
        string="Suivi malgré la date de début",
        readonly=True,
        copy=False,
        help="Chèque émis avant la date de début du suivi de sa destination, "
             "mais repris dans le suivi par le Responsable (ou déjà passé par "
             "une remise) : la date de début ne le concerne plus.")

    received_date = fields.Datetime(
        string="Reçu au secrétariat le", readonly=True, tracking=True,
        help="La secrétaire a accusé réception du chèque (facultatif).")
    received_by_id = fields.Many2one(
        'res.users', string="Reçu par", readonly=True)

    delivered_date = fields.Date(
        string="Remis le", readonly=True, tracking=True, index=True)
    delivered_by_id = fields.Many2one(
        'res.users', string="Remise confirmée par", readonly=True,
        tracking=True)
    delivery_recorded_on = fields.Datetime(
        string="Confirmation saisie le", readonly=True)
    recipient_name = fields.Char(
        string="Remis à", readonly=True, tracking=True,
        help="Personne qui a retiré le chèque et signé la décharge : le "
             "plus souvent le coursier du fournisseur, parfois le "
             "fournisseur lui-même.")
    discharge_stamp = fields.Boolean(
        string="Cachet du fournisseur", readonly=True, copy=False,
        help="La décharge porte le cachet du fournisseur (dit par la "
             "secrétaire, d'après la lecture de la décharge). Il tient lieu "
             "de pièce d'identité, sauf si la destination exige la pièce à "
             "chaque remise.")
    discharge_stamp_name = fields.Char(
        string="Nom lu sur le cachet", readonly=True, copy=False)
    stamp_name_unknown = fields.Boolean(
        string="Cachet à un nom inconnu", compute='_compute_stamp_name_unknown',
        help="Le nom lu sur le cachet n'est ni celui du fournisseur, ni un des "
             "noms de cachet de sa fiche : le Responsable peut l'y ajouter.")
    courier_id = fields.Many2one(
        'secretariat.courier', string="Coursier", readonly=True, copy=False,
        index=True, ondelete='set null',
        help="La personne qui a retiré le chèque, dans le registre des "
             "coursiers du fournisseur.")
    stamp_agent_id = fields.Many2one(
        'secretariat.stamp.agent', string="Cachet du mandataire", readonly=True,
        copy=False, index=True,
        help="La décharge porte le cachet de ce mandataire (courtier…), "
             "habilité à retirer les chèques de ce fournisseur.")
    stamp_name_waived = fields.Boolean(
        string="Cachet à un autre nom accepté", readonly=True, copy=False, index=True,
        help="Le cachet porte un autre nom que le bénéficiaire ; le réglage de la "
             "destination l'a accepté sans pièce d'identité ni justification.")
    courier_vigilance = fields.Boolean(
        string="Coursier à confirmer", readonly=True, copy=False, index=True,
        help="Coursier pas encore confirmé (premier passage, par exemple), venu "
             "sans le cachet du fournisseur : le Responsable a été averti.")
    recipient_id_number = fields.Char(
        string="Pièce d'identité", readonly=True,
        help="Numéro de la pièce d'identité de la personne qui a retiré le "
             "chèque : exigé quand la décharge ne porte pas le cachet du "
             "fournisseur.")
    recipient_id_kind = fields.Selection(
        lambda self: self._id_kind_selection(),
        string="Type de pièce", readonly=True)
    recipient_id_expiry = fields.Date(
        string="Pièce valable jusqu'au", readonly=True,
        help="Date d'expiration lue sur la photocopie de la pièce d'identité.")
    recipient_id_expired = fields.Boolean(
        string="Pièce expirée à la remise",
        compute='_compute_recipient_id_expired')
    recipient_id_source = fields.Selection(
        ID_SOURCES, string="Identité", readonly=True,
        help="« Lue sur la décharge » : le numéro enregistré est celui que "
             "l'IA a lu sur la photocopie de la pièce d'identité, validé par "
             "la secrétaire. « Corrigée » : la secrétaire l'a modifié. "
             "« Saisie à la main » : sans lecture de la décharge.")
    recipient_phone = fields.Char(string="Téléphone", readonly=True)
    discharge_attachment_ids = fields.Many2many(
        'ir.attachment',
        'secretariat_cheque_delivery_discharge_rel',
        'delivery_id', 'attachment_id',
        string="Décharge signée",
        readonly=True,
        copy=False,
    )
    discharge_count = fields.Integer(
        string="Pièces", compute='_compute_discharge', store=True)
    has_discharge = fields.Boolean(
        string="Décharge jointe", compute='_compute_discharge', store=True)
    delay_days = fields.Integer(
        string="Délai de remise (j)",
        compute='_compute_delay_days',
        store=True,
        group_operator='avg',
        help="Jours entre l'émission et la remise.",
    )
    reset_count = fields.Integer(readonly=True, copy=False)
    anomaly_notified = fields.Boolean(readonly=True, copy=False)
    cancelled_after_delivery = fields.Boolean(
        string="Chèque annulé après remise",
        compute='_compute_cancelled_after_delivery',
        search='_search_cancelled_after_delivery',
    )
    note = fields.Text(string="Observations")

    # --- Contrôle de la décharge par l'IA ---------------------------------
    confirm_channel = fields.Selection(
        [('web', "Odoo"), ('mobile', "Application mobile")],
        string="Confirmée depuis", readonly=True, copy=False)
    discharge_check_ids = fields.One2many(
        'secretariat.cheque.discharge.check', 'delivery_id',
        string="Contrôles de la décharge")
    discharge_check_count = fields.Integer(
        string="Contrôles", compute='_compute_discharge_check_count')
    discharge_check_id = fields.Many2one(
        'secretariat.cheque.discharge.check', string="Contrôle retenu",
        readonly=True, copy=False, ondelete='set null')
    discharge_ai_state = fields.Selection(
        DISCHARGE_AI_STATES, string="Contrôle IA", default='none',
        readonly=True, copy=False, index=True, tracking=True,
        help="Résultat du contrôle de la décharge par l'IA : la photocopie "
             "du chèque figure-t-elle sur la décharge signée ?")
    discharge_ai_summary = fields.Text(
        string="Constats de l'IA", related='discharge_check_id.reasons')
    discharge_ai_reason = fields.Text(
        string="Justification", readonly=True, copy=False,
        help="Pourquoi la remise a été confirmée malgré un contrôle non "
             "conforme ou incertain.")
    discharge_ai_retries = fields.Integer(readonly=True, copy=False)
    discharge_reviewed_by_id = fields.Many2one(
        'res.users', string="Vérifiée par", readonly=True, copy=False)
    discharge_reviewed_on = fields.Datetime(
        string="Vérifiée le", readonly=True, copy=False)

    # --- Relances (calculées au jour le jour) ----------------------------
    age_days = fields.Integer(
        string="Jours", compute='_compute_alert',
        help="Jours écoulés depuis l'émission (jusqu'à la remise si le chèque "
             "est remis).")
    alert_level = fields.Selection(
        ALERT_LEVELS, string="Alerte", compute='_compute_alert',
        search='_search_alert_level')

    _sql_constraints = [
        ('check_unique', 'UNIQUE(check_id)',
         "Ce chèque a déjà sa fiche de remise."),
    ]

    # ------------------------------------------------------------------
    # Calculs
    # ------------------------------------------------------------------
    @api.depends('check_number', 'beneficiary')
    def _compute_name(self):
        for record in self:
            number = record.check_number or _("sans numéro")
            record.name = _("Chèque %(number)s — %(beneficiary)s",
                            number=number,
                            beneficiary=record.beneficiary or "")

    @api.depends('check_id.issue_date', 'check_id.check_date')
    def _compute_emission_date(self):
        for record in self:
            record.emission_date = (
                record.check_id.issue_date
                or (record.create_date and record.create_date.date())
                or record.check_id.check_date
                or fields.Date.context_today(record))

    @api.depends('discharge_attachment_ids')
    def _compute_discharge(self):
        for record in self:
            record.discharge_count = len(record.discharge_attachment_ids)
            record.has_discharge = bool(record.discharge_attachment_ids)

    @api.depends('state', 'delivered_date', 'emission_date')
    def _compute_delay_days(self):
        for record in self:
            if record.state == 'delivered' and record.delivered_date and record.emission_date:
                record.delay_days = max(
                    (record.delivered_date - record.emission_date).days, 0)
            else:
                record.delay_days = 0

    @api.depends('state', 'check_state')
    def _compute_cancelled_after_delivery(self):
        for record in self:
            record.cancelled_after_delivery = (
                record.state == 'delivered' and record.check_state == 'cancelled')

    def _search_cancelled_after_delivery(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(_("Recherche non prise en charge."))
        domain = [('state', '=', 'delivered'), ('check_state', '=', 'cancelled')]
        positive = (operator == '=') == value
        return domain if positive else ['!', '&'] + domain

    @api.depends('state', 'emission_date', 'delivered_date',
                 'destination_id.tracking_required',
                 'destination_id.alert_days', 'destination_id.critical_days')
    @api.depends_context('date')
    def _compute_alert(self):
        today = fields.Date.context_today(self)
        for record in self:
            end = record.delivered_date if record.state == 'delivered' else today
            age = (end - record.emission_date).days if record.emission_date else 0
            record.age_days = max(age, 0)
            record.alert_level = record._alert_level_for(age)

    def _alert_level_for(self, age):
        self.ensure_one()
        destination = self.destination_id
        if self.state != 'to_deliver' or not destination.tracking_required:
            return 'none'
        if age >= destination.critical_days:
            return 'critical'
        if age >= destination.alert_days:
            return 'alert'
        return 'ok'

    @api.model
    def _search_alert_level(self, operator, value):
        """Traduit le niveau d'alerte en conditions sur la date d'émission,
        destination par destination (chacune a ses propres délais)."""
        if operator == '=':
            levels = {value}
        elif operator == 'in':
            levels = set(value)
        elif operator == '!=':
            levels = {key for key, _label in ALERT_LEVELS} - {value}
        elif operator == 'not in':
            levels = {key for key, _label in ALERT_LEVELS} - set(value)
        else:
            raise UserError(_("Recherche non prise en charge sur l'alerte."))
        today = fields.Date.context_today(self)
        destinations = self.env['secretariat.cheque.destination'].sudo().with_context(
            active_test=False).search([])
        tracked = destinations.filtered('tracking_required')
        clauses = []
        if 'none' in levels:
            clauses.append(['|', ('state', '!=', 'to_deliver'),
                            ('destination_id', 'not in', tracked.ids)])
        for destination in tracked:
            alert_from = today - timedelta(days=destination.alert_days)
            critical_from = today - timedelta(days=destination.critical_days)
            base = [('state', '=', 'to_deliver'),
                    ('destination_id', '=', destination.id)]
            if 'critical' in levels:
                clauses.append(base + [('emission_date', '<=', critical_from)])
            if 'alert' in levels:
                clauses.append(base + [('emission_date', '<=', alert_from),
                                       ('emission_date', '>', critical_from)])
            if 'ok' in levels:
                clauses.append(base + [('emission_date', '>', alert_from)])
        if not clauses:
            return [('id', '=', 0)]
        return expression.OR(clauses)

    # ------------------------------------------------------------------
    # Écriture protégée
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.su and self.env.context.get(SYNC_CONTEXT)):
            raise UserError(_(
                "Une fiche de remise naît toute seule quand un chèque qui a une "
                "destination est émis : elle ne se crée pas à la main."))
        return super().create(vals_list)

    def write(self, vals):
        protected = PROTECTED_FIELDS & set(vals)
        if protected and not (self.env.su and self.env.context.get(SYNC_CONTEXT)):
            raise UserError(_(
                "Ces informations ne se modifient que par les boutons de la "
                "remise (accuser réception, confirmer la remise…) : %s",
                ", ".join(sorted(protected))))
        return super().write(vals)

    def unlink(self):
        if not (self.env.su and self.env.context.get(SYNC_CONTEXT)):
            raise UserError(_(
                "Une fiche de remise ne se supprime pas : elle est la trace de "
                "ce que le secrétariat a reçu et remis."))
        if self.filtered(lambda d: d.state == 'delivered'):
            raise UserError(_(
                "Un chèque remis garde sa fiche de remise et sa décharge."))
        return super().unlink()

    def _trusted(self):
        """Environnement d'écriture des champs protégés, APRÈS contrôle des
        droits de l'utilisateur sur les fiches concernées."""
        return self.sudo().with_context(**{SYNC_CONTEXT: True})

    def _check_user_can_act(self):
        """La secrétaire de la destination (ou le responsable) : mêmes règles
        que pour voir la fiche, plus le droit d'écrire."""
        self.check_access_rights('write')
        self.check_access_rule('write')

    # ------------------------------------------------------------------
    # Actions de la secrétaire
    # ------------------------------------------------------------------
    def action_acknowledge_receipt(self):
        """Accuser réception : le chèque est arrivé au secrétariat."""
        self._check_user_can_act()
        todo = self.filtered(lambda d: d.state == 'to_deliver' and not d.received_date)
        if not todo:
            raise UserError(_(
                "Aucun des chèques choisis n'attend d'accusé de réception "
                "(déjà reçus, remis ou sans objet)."))
        todo._trusted().write({
            'received_date': fields.Datetime.now(),
            'received_by_id': self.env.user.id,
        })
        return self._notify_done(_("%d chèque(s) reçu(s) au secrétariat.", len(todo)))

    def action_open_confirm_wizard(self):
        """Confirmer la remise (un chèque ou plusieurs d'un même bénéficiaire)."""
        self._check_user_can_act()
        return self.env['secretariat.cheque.delivery.confirm.wizard']._open_for(self)

    def action_open_desk(self):
        """Ouvre le guichet de remise sur ce chèque."""
        self.ensure_one()
        self._check_user_can_act()
        if self.state != 'to_deliver':
            raise UserError(_("Ce chèque n'est plus « à remettre »."))
        return {
            'type': 'ir.actions.client',
            'tag': 'secretariat_cheque_desk',
            'name': _("Guichet de remise"),
            'params': {'delivery_id': self.id},
        }

    def action_open_reset_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Annuler la remise"),
            'res_model': 'secretariat.cheque.delivery.reset.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_delivery_id': self.id},
        }

    def action_view_discharge(self):
        """Afficher la décharge dans la visionneuse (pas le formulaire
        technique de la pièce jointe)."""
        attachments = self.discharge_attachment_ids
        if not attachments:
            raise UserError(_("Aucune décharge n'est jointe à ce chèque."))
        if len(self) == 1 and len(attachments) == 1:
            return {
                'type': 'ir.actions.act_url',
                'url': '/web/content/%d?download=false' % attachments.id,
                'target': 'new',
            }
        return attachments._action_preview_documents(_("Décharges signées"))

    def action_print_discharge_form(self):
        """Décharge pré-remplie, à faire signer par le bénéficiaire."""
        return self.env.ref(
            'ivorycocoa_secretariat.action_report_cheque_discharge'
        ).report_action(self)

    def action_view_check(self):
        """Le chèque dans le module Paiements (comptables uniquement)."""
        self.ensure_one()
        if not self.env.user.has_group('payment_request_validation.group_payment_user'):
            raise AccessError(_("Le détail du chèque est réservé aux comptables."))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'payment.request.check',
            'res_id': self.check_id.id,
            'view_mode': 'form',
            'views': [(self.env.ref(
                'payment_request_validation.payment_request_check_detailed_form_view').id,
                'form')],
        }

    def _notify_done(self, message):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'message': message,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    @api.model
    def _id_kind_selection(self):
        from .discharge_reader import ID_KIND_LABELS
        return list(ID_KIND_LABELS.items())

    @api.depends('recipient_id_expiry', 'delivered_date')
    def _compute_recipient_id_expired(self):
        for delivery in self:
            delivery.recipient_id_expired = bool(
                delivery.recipient_id_expiry and delivery.delivered_date
                and delivery.recipient_id_expiry < delivery.delivered_date)

    # ------------------------------------------------------------------
    # Confirmation de la remise (appelée par l'assistant)
    # ------------------------------------------------------------------
    def _id_required(self, stamp=False):
        """La pièce d'identité de la personne qui retire le chèque est
        exigée : la décharge ne porte pas le cachet du fournisseur, ou une
        des destinations l'exige à chaque remise."""
        if not stamp:
            return True
        return 'always' in self.sudo().mapped('destination_id.discharge_id_policy')

    def _stamp_any_rule(self):
        """Pour UN chèque : ce que sa destination permet pour un cachet à un
        autre nom que le bénéficiaire (False, 'stamp' ou 'confirmed', voir
        ``secretariat.cheque.destination._stamp_any_rule``)."""
        self.ensure_one()
        destination = self.sudo().destination_id
        return destination._stamp_any_rule(self.sudo().partner_id) if destination else False

    def _stamp_any_name(self):
        """Un cachet à un autre nom peut tenir lieu de pièce : seulement si
        TOUS ces chèques le permettent (destination et fournisseur)."""
        return bool(self) and all(delivery._stamp_any_rule() for delivery in self)

    def _courier_confirmed(self, courier):
        """Pour UN chèque : la personne décrite par ``courier`` (dict ``name``,
        ``phone``, ``id_number``, ``courier_id``) est-elle un coursier
        confirmé de son fournisseur (ou le fournisseur lui-même) ? ``None`` :
        pas encore saisie."""
        self.ensure_one()
        if not courier or not ((courier.get('name') or '').strip() or courier.get('courier_id')):
            return None
        supplier = self.sudo().partner_id.commercial_partner_id
        if not supplier:
            return False
        courier_id = courier.get('courier_id')
        name = (courier.get('name') or '').strip()
        if not name and courier_id:
            # Coursier choisi dans la liste, nom pas encore recopié.
            name = self.env['secretariat.courier'].sudo().browse(int(courier_id)).exists().name or ''
        status = self.env['secretariat.courier']._status(
            supplier, name, courier.get('phone') or '',
            courier.get('id_number') or '', True,
            expected_names=self._stamp_expected_names(agents=False),
            courier_id=int(courier_id) if courier_id else None)
        if status['blocked']:
            return False
        return status['state'] == 'confirmed' or status['supplier_self']

    def _check_recipient_id_number(self, recipient_id_number, stamp=False):
        """Sans cachet du fournisseur (ou si la destination l'exige
        toujours), le numéro de la pièce d'identité de la personne qui
        reçoit le chèque est exigé ; facultatif sinon, mais complet s'il est
        saisi."""
        from .discharge_reader import id_number_key
        key = id_number_key(recipient_id_number)
        if not self._id_required(stamp) and not key:
            return
        if len(key) < ID_NUMBER_MIN_CHARS:
            if not self._id_required(stamp):
                raise UserError(_(
                    "Numéro de pièce d'identité incomplet : complétez-le ou "
                    "laissez-le vide (la décharge porte le cachet du fournisseur)."))
            if stamp:
                raise UserError(_(
                    "Indiquez le numéro de la pièce d'identité de la personne qui "
                    "reçoit le chèque (CNI, passeport…) : la destination l'exige "
                    "même avec le cachet du fournisseur."))
            raise UserError(_(
                "Sans cachet du fournisseur sur la décharge, indiquez le numéro "
                "de la pièce d'identité de la personne qui reçoit le chèque "
                "(CNI, passeport…) : sa photocopie figure sur la décharge."))

    def _stamp_expected_names(self, agents=True):
        """Noms qu'un cachet valable peut porter : le bénéficiaire du
        chèque, le nom du contact et celui de sa société, les noms de cachet
        de leur fiche et, si ``agents``, les cachets des mandataires
        habilités pour ce fournisseur (mandat en cours)."""
        self.ensure_one()
        partner = self.sudo().partner_id
        names = [self.beneficiary, partner.name, partner.commercial_company_name,
                 partner.parent_id.name,
                 *partner._secretariat_stamp_names(),
                 *partner.commercial_partner_id._secretariat_stamp_names()]
        if agents and partner:
            for agent in self.env['secretariat.stamp.agent']._for_supplier(partner):
                names.extend(agent._names())
        return [n for n in dict.fromkeys(filter(None, names))]

    @api.depends('discharge_stamp_name', 'partner_id', 'beneficiary')
    def _compute_stamp_name_unknown(self):
        from .discharge_reader import holder_name_result
        for delivery in self:
            delivery.stamp_name_unknown = bool(
                delivery.discharge_stamp_name and delivery.partner_id
                and holder_name_result(delivery._stamp_expected_names(),
                                       delivery.discharge_stamp_name) == 'mismatch')

    def action_learn_stamp_name(self):
        """Le Responsable a vérifié : ce cachet est bien celui du
        fournisseur. Son nom rejoint la fiche du fournisseur et les
        prochaines décharges le reconnaîtront."""
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Seul le Responsable du secrétariat ajoute un nom "
                                "de cachet à un fournisseur."))
        for delivery in self:
            if not (delivery.discharge_stamp_name and delivery.partner_id):
                raise UserError(_("Aucun nom de cachet à retenir sur %s.", delivery.name))
            supplier = delivery.sudo().partner_id.commercial_partner_id
            agent = self.env['secretariat.stamp.agent']._by_name(delivery.discharge_stamp_name)
            if agent:
                # Cachet d'un mandataire déjà déclaré : ce fournisseur rejoint
                # ses fournisseurs habilités (le nom n'habilite pas un seul
                # fournisseur).
                agent._add_supplier(supplier)
                delivery.message_post(
                    body=_("Cachet « %(stamp)s » reconnu comme celui du mandataire "
                           "%(agent)s, habilité pour %(supplier)s, par %(user)s.",
                           stamp=delivery.discharge_stamp_name, agent=agent.name,
                           supplier=supplier.name, user=self.env.user.name),
                    subtype_xmlid='mail.mt_note')
                self.invalidate_model(['stamp_name_unknown'])
                self._close_stamp_learning_activities(supplier)
                continue
            supplier._secretariat_add_stamp_name(delivery.discharge_stamp_name)
            self.invalidate_model(['stamp_name_unknown'])
            self._close_stamp_learning_activities(supplier)
            delivery.message_post(
                body=_("Cachet « %(stamp)s » reconnu comme celui de %(supplier)s par %(user)s.",
                       stamp=delivery.discharge_stamp_name, supplier=supplier.name,
                       user=self.env.user.name),
                subtype_xmlid='mail.mt_note')
        return self._notify_done(_("Nom de cachet ajouté à la fiche du fournisseur."))

    def _drawer_names(self):
        """L'émetteur des chèques : son cachet ne vaut jamais celui du
        fournisseur."""
        from .discharge_reader import DRAWER_NAMES
        return list(dict.fromkeys(filter(None, [self.sudo().company_id.name, *DRAWER_NAMES])))

    @api.model
    def _clean_identity(self, identity, recipient_id_number):
        """Type, expiration et origine de la pièce, sous une forme sûre.
        ``identity`` : dict ``kind``, ``expiry`` (date), ``source`` — fourni
        par le contrôle de la décharge ; absent = saisie à la main."""
        from .discharge_reader import ID_KIND_LABELS, id_kind_from_text
        identity = identity or {}
        kind = identity.get('kind')
        if kind not in ID_KIND_LABELS:
            kind = id_kind_from_text(recipient_id_number) or False
        source = identity.get('source')
        if source not in dict(ID_SOURCES):
            source = 'manual'
        expiry = identity.get('expiry') or False
        return {
            'recipient_id_kind': kind,
            'recipient_id_expiry': expiry if source != 'manual' else False,
            'recipient_id_source': source,
        }

    def _confirm_delivery(self, delivered_date, recipient_name, recipient_id_number,
                          recipient_phone, uploads, note=False, identity=None,
                          supplier_stamp=False, stamp_name=False, courier_id=None,
                          stamp_name_waived=False):
        """Marque ``self`` comme remis.

        ``identity`` : ce que le contrôle de la décharge sait de la pièce
        d'identité (voir ``_clean_identity``). ``supplier_stamp`` : la
        décharge porte le cachet du fournisseur (la pièce n'est alors exigée
        que si la destination le veut) ; ``stamp_name`` : nom lu sur le
        cachet. ``courier_id`` : coursier choisi dans la liste des coursiers
        habituels (rapproché par le nom, le téléphone et la pièce sinon).
        ``stamp_name_waived`` : cachet à un autre nom accepté par le réglage
        de la destination.

        ``uploads`` : liste de ``(nom, données base64, type MIME)``. Chaque
        fiche reçoit SA copie de la décharge (le fichier lui-même n'est stocké
        qu'une fois : Odoo dédoublonne par empreinte), et la demande de
        paiement du chèque en reçoit une aussi, pour les comptables.
        """
        self._check_user_can_act()
        if not self:
            raise UserError(_("Aucun chèque à confirmer."))
        not_pending = self.filtered(lambda d: d.state != 'to_deliver')
        if not_pending:
            raise UserError(_(
                "Ces chèques ne sont plus « à remettre » : %s",
                ", ".join(not_pending.mapped('name'))))
        today = fields.Date.context_today(self)
        if not delivered_date:
            raise UserError(_("Indiquez la date de remise."))
        if delivered_date > today:
            raise UserError(_("La date de remise ne peut pas être dans le futur."))
        too_early = self.filtered(
            lambda d: d.emission_date and delivered_date < d.emission_date)
        if too_early:
            raise UserError(_(
                "Date de remise antérieure à l'émission du chèque : %s",
                ", ".join("%s (émis le %s)" % (d.name, format_date(self.env, d.emission_date))
                          for d in too_early)))
        recipient_name = (recipient_name or "").strip()
        if not recipient_name:
            raise UserError(_("Indiquez à qui le chèque a été remis."))
        supplier_stamp = bool(supplier_stamp)
        self._check_recipient_id_number(recipient_id_number, stamp=supplier_stamp)
        for name, _data, mimetype in uploads:
            if not (mimetype or '').startswith(DISCHARGE_MIMETYPES):
                raise UserError(_(
                    "« %s » n'est ni un PDF ni une image : joignez le scan ou la "
                    "photo de la décharge signée.", name))
        required = self.filtered('tracking_required')
        if required and not uploads:
            raise UserError(_(
                "La décharge signée est obligatoire pour la destination %s : "
                "joignez son scan ou sa photo.",
                ", ".join(required.mapped('destination_id.name'))))

        # Registre des coursiers : un coursier écarté par le Responsable ne
        # reçoit pas le chèque (refus AVANT toute écriture).
        couriers = {}
        Courier = self.env['secretariat.courier']
        id_kind = self._clean_identity(identity, recipient_id_number)['recipient_id_kind']
        from .discharge_reader import holder_name_result
        for supplier, group in self._by_supplier().items():
            expected = [n for d in group for n in d._stamp_expected_names()]
            couriers[supplier] = Courier._record_visit(
                supplier, recipient_name, recipient_phone, recipient_id_number, id_kind,
                supplier_stamp, delivered_date,
                # Le fournisseur lui-même : pas ses mandataires.
                expected_names=[n for d in group for n in d._stamp_expected_names(agents=False)],
                courier_id=courier_id,
                # Un cachet à un autre nom ne confirme pas le coursier.
                stamp_confirms=bool(supplier_stamp) and not (
                    supplier_stamp and (stamp_name or '').strip()
                    and holder_name_result(expected, stamp_name) == 'mismatch'))

        identity_values = self._clean_identity(identity, recipient_id_number)
        if not (recipient_id_number or '').strip():
            identity_values = dict.fromkeys(identity_values, False)
        stamp_name = ((stamp_name or '').strip()[:128] or False) if supplier_stamp else False
        expiry = identity_values['recipient_id_expiry']
        source_label = dict(ID_SOURCES).get(identity_values['recipient_id_source'], '')
        trusted = self._trusted()
        Attachment = self.env['ir.attachment'].sudo()
        stamp = fields.Datetime.now()
        for delivery in trusted:
            attachments = Attachment.browse()
            for index, (name, data, mimetype) in enumerate(uploads, start=1):
                attachments |= Attachment.create({
                    'name': delivery._discharge_file_name(name, index, len(uploads)),
                    'datas': data,
                    'mimetype': mimetype,
                    'res_model': delivery._name,
                    'res_id': delivery.id,
                    'description': _("Décharge signée — %s", delivery.name),
                })
            courier, vigilance = couriers.get(
                delivery.sudo().partner_id.commercial_partner_id, (Courier, False))
            agent = self.env['secretariat.stamp.agent']._match(
                delivery.sudo().partner_id, stamp_name, delivered_date) \
                if stamp_name else self.env['secretariat.stamp.agent']
            delivery.write({
                'courier_id': courier.id or False,
                'courier_vigilance': vigilance,
                'state': 'delivered',
                'delivered_date': delivered_date,
                'delivered_by_id': self.env.user.id,
                'delivery_recorded_on': stamp,
                'confirm_channel': 'web',
                'recipient_name': recipient_name,
                'discharge_stamp': supplier_stamp,
                'discharge_stamp_name': stamp_name,
                'stamp_name_waived': bool(supplier_stamp and stamp_name and stamp_name_waived),
                'stamp_agent_id': agent.id or False,
                'recipient_id_number': (recipient_id_number or "").strip() or False,
                **identity_values,
                'recipient_phone': (recipient_phone or "").strip() or False,
                'discharge_attachment_ids': [(6, 0, attachments.ids)],
                'received_date': delivery.received_date or stamp,
                'received_by_id': delivery.received_by_id.id or self.env.user.id,
            })
            if note:
                delivery.note = "\n".join(filter(None, [delivery.note, note]))
            proofs = []
            if supplier_stamp and agent:
                proofs.append(_("cachet du mandataire « %s »", agent.name))
            elif supplier_stamp:
                proofs.append(_("cachet du fournisseur « %s »", stamp_name) if stamp_name
                              else _("cachet du fournisseur"))
            if recipient_id_number:
                proofs.append(_("pièce n° %(number)s — %(origin)s",
                                number=recipient_id_number, origin=source_label.lower()))
            body = _(
                "Chèque remis le %(date)s à %(recipient)s%(id)s.",
                date=format_date(self.env, delivered_date),
                recipient=recipient_name,
                id=(" (%s)" % " ; ".join(proofs)) if proofs else "")
            if expiry and expiry < delivered_date:
                body += " " + _("Pièce d'identité expirée depuis le %s.",
                                format_date(self.env, expiry))
            if vigilance:
                body += " " + _("Coursier pas encore confirmé, venu sans le cachet du "
                                "fournisseur : le Responsable du secrétariat est averti.")
            if stamp_name and delivery.stamp_name_unknown:
                body += " " + (_("Cachet à un autre nom que le bénéficiaire, accepté par "
                                 "le réglage de la destination.")
                               if delivery.stamp_name_waived else
                               _("Cachet à un autre nom que le bénéficiaire."))
            delivery.message_post(
                body=body, attachment_ids=attachments.ids,
                subtype_xmlid='mail.mt_note')
            delivery._post_on_payment_request(body, attachments)
            delivery._clear_alert_activities()
        for supplier, (courier, vigilance) in couriers.items():
            if courier and vigilance:
                courier._ask_confirmation(trusted.filtered(
                    lambda d: d.sudo().partner_id.commercial_partner_id == supplier))
        trusted.filtered('stamp_name_waived')._suggest_learning_stamp()
        return True

    def _suggest_learning_stamp(self):
        """Le même cachet à un autre nom revient pour un fournisseur
        (``STAMP_LEARN_HINT`` remises) : une activité propose au Responsable
        de le reconnaître (« Reconnaître ce cachet »), pour que les
        décharges suivantes le reconnaissent sans le réglage."""
        from .discharge_reader import normalize_name
        activity_type = self.env.ref(
            'ivorycocoa_secretariat.mail_activity_stamp_to_learn', raise_if_not_found=False)
        root = self.env.ref('base.user_root')
        managers = self.env.ref(MANAGER_GROUP).sudo().users.filtered(
            lambda u: not u.share and u.active and u != root)
        Delivery = self.sudo()
        for delivery in Delivery.browse(self.ids):
            if not delivery.stamp_name_unknown:
                continue
            supplier = delivery.partner_id.commercial_partner_id
            key = normalize_name(delivery.discharge_stamp_name)
            same = Delivery.search([
                ('partner_id', 'child_of', supplier.id),
                ('state', '=', 'delivered'),
                ('discharge_stamp_name', '!=', False),
            ]).filtered(lambda d: normalize_name(d.discharge_stamp_name) == key)
            if len(same) < STAMP_LEARN_HINT:
                continue
            if activity_type and self.env['mail.activity'].sudo().search_count([
                    ('res_model', '=', delivery._name), ('res_id', 'in', same.ids),
                    ('activity_type_id', '=', activity_type.id)]):
                continue
            note = Markup("<p>%s</p>") % _(
                "Le cachet « %(stamp)s » a été accepté %(count)s fois pour %(supplier)s "
                "grâce au réglage de la destination. Si c'est bien le cachet de ce "
                "fournisseur, « Reconnaître ce cachet » l'ajoute à sa fiche : les "
                "décharges suivantes le reconnaîtront.",
                stamp=delivery.discharge_stamp_name, count=len(same), supplier=supplier.name)
            for user in managers[:5]:
                delivery.activity_schedule(
                    activity_type_id=activity_type.id if activity_type else False,
                    summary=_("Cachet à reconnaître : %s", delivery.discharge_stamp_name),
                    note=note, user_id=user.id)

    def _close_stamp_learning_activities(self, supplier):
        """Le cachet est reconnu : les propositions devenues sans objet
        pour ce fournisseur sont closes."""
        activity_type = self.env.ref(
            'ivorycocoa_secretariat.mail_activity_stamp_to_learn', raise_if_not_found=False)
        if not activity_type:
            return
        activities = self.env['mail.activity'].sudo().search([
            ('res_model', '=', self._name), ('activity_type_id', '=', activity_type.id)])
        deliveries = self.sudo().browse(activities.mapped('res_id')).exists().filtered(
            lambda d: d.partner_id.commercial_partner_id == supplier and not d.stamp_name_unknown)
        activities.filtered(lambda a: a.res_id in deliveries.ids).action_feedback(
            feedback=_("Cachet reconnu."))

    def _by_supplier(self):
        """Chèques groupés par fournisseur (sa société) ; ceux sans
        fournisseur sont laissés de côté (pas de registre des coursiers)."""
        groups = {}
        for delivery in self:
            supplier = delivery.sudo().partner_id.commercial_partner_id
            if supplier:
                groups.setdefault(supplier, self.browse())
                groups[supplier] |= delivery
        return groups

    def _to_api(self):
        """Le chèque tel que le voient l'application mobile et le guichet."""
        self.ensure_one()
        delivery = self
        labels = dict(delivery._fields['discharge_ai_state'].selection)
        alert_labels = dict(delivery._fields['alert_level'].selection)
        state_labels = dict(delivery._fields['state'].selection)
        currency = delivery.currency_id
        return {
            'id': delivery.id,
            'name': delivery.name,
            'check_number': delivery.check_number or '',
            'beneficiary': delivery.beneficiary or '',
            'partner_id': delivery.partner_id.id or None,
            'partner_name': delivery.partner_id.display_name or '',
            'amount': delivery.amount,
            'currency': currency.name or '',
            'currency_symbol': currency.symbol or currency.name or '',
            'currency_digits': currency.decimal_places,
            'bank': delivery.bank_id.bank_acronym or delivery.bank_id.name or '',
            'check_date': _api_d(delivery.check_date),
            'emission_date': _api_d(delivery.emission_date),
            'memo': delivery.memo or '',
            'payment_request_ref': delivery.payment_request_ref or '',
            'destination_id': delivery.destination_id.id,
            'destination_name': delivery.destination_id.name,
            'tracking_required': delivery.tracking_required,
            'ai_mode': delivery.destination_id.discharge_ai_mode,
            'state': delivery.state,
            'state_label': state_labels.get(delivery.state, ''),
            'alert_level': delivery.alert_level,
            'alert_label': alert_labels.get(delivery.alert_level, ''),
            'age_days': delivery.age_days,
            'received_date': _api_dt(delivery.received_date),
            'received_by': delivery.received_by_id.name or '',
            'delivered_date': _api_d(delivery.delivered_date),
            'delivered_by': delivery.delivered_by_id.name or '',
            'recipient_name': delivery.recipient_name or '',
            'discharge_stamp': delivery.discharge_stamp,
            'discharge_stamp_name': delivery.discharge_stamp_name or '',
            'courier_id': delivery.courier_id.id or None,
            'courier_state': delivery.sudo().courier_id.state or '',
            'courier_vigilance': delivery.courier_vigilance,
            'stamp_name_waived': delivery.stamp_name_waived,
            'stamp_agent_name': delivery.sudo().stamp_agent_id.name or '',
            # Pièce d'identité exigée même avec le cachet du fournisseur ?
            'id_policy': delivery.destination_id.sudo().discharge_id_policy or 'no_stamp',
            # Règle effective pour CE fournisseur : « any » = un cachet à un
            # autre nom que le bénéficiaire suffit (``stamp_any_courier`` :
            # « confirmed » = avec un coursier confirmé).
            'stamp_name_policy': 'any' if delivery._stamp_any_rule() else 'beneficiary',
            'stamp_any_courier': delivery._stamp_any_rule() or '',
            'recipient_id_number': delivery.recipient_id_number or '',
            'recipient_id_kind': delivery.recipient_id_kind or '',
            'recipient_id_expiry': _api_d(delivery.recipient_id_expiry),
            'recipient_id_expired': delivery.recipient_id_expired,
            'recipient_id_source': delivery.recipient_id_source or '',
            'recipient_id_source_label': dict(ID_SOURCES).get(
                delivery.recipient_id_source, ''),
            'recipient_phone': delivery.recipient_phone or '',
            'has_discharge': delivery.has_discharge,
            'discharge_ids': delivery.discharge_attachment_ids.ids,
            'discharge_ai_state': delivery.discharge_ai_state,
            'discharge_ai_label': labels.get(delivery.discharge_ai_state, ''),
            'discharge_ai_summary': delivery.sudo().discharge_ai_summary or '',
            'discharge_ai_reason': delivery.discharge_ai_reason or '',
            'confirm_channel': delivery.confirm_channel or '',
            'note': delivery.note or '',
        }

    def _discharge_file_name(self, original, index, total):
        """« Décharge chèque 1234567 - BENEFICIAIRE - 2026-12-07.pdf » : on
        retrouve la décharge en cherchant le numéro du chèque."""
        self.ensure_one()
        extension = ''
        if original and '.' in original:
            extension = '.' + original.rsplit('.', 1)[1].lower()[:5]
        suffix = (" (%d)" % index) if total > 1 else ""
        return "Décharge chèque %s - %s - %s%s%s" % (
            self.check_number or self.id,
            (self.beneficiary or "").strip()[:60],
            fields.Date.to_string(fields.Date.context_today(self)),
            suffix, extension)

    def _post_on_payment_request(self, body, attachments):
        """La décharge rejoint aussi la demande de paiement : le comptable la
        retrouve sans passer par le secrétariat."""
        self.ensure_one()
        request = self.check_id.payment_request_id.sudo()
        if not request:
            return
        copies = self.env['ir.attachment'].sudo().browse()
        for attachment in attachments:
            copies |= attachment.copy({
                'res_model': request._name, 'res_id': request.id})
        request.message_post(
            body=_("📨 Secrétariat %(destination)s — %(name)s : %(body)s",
                   destination=self.destination_id.name, name=self.name,
                   body=body),
            attachment_ids=copies.ids,
            subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------
    # Annulation d'une remise (Responsable du secrétariat)
    # ------------------------------------------------------------------
    def _reset_to_deliver(self, reason):
        self.ensure_one()
        if not self.env.user.has_group('ivorycocoa_secretariat.group_secretariat_manager'):
            raise AccessError(_(
                "Seul le Responsable du secrétariat peut annuler une remise."))
        reason = (reason or "").strip()
        if len(reason) < 5:
            raise UserError(_("Expliquez en quelques mots pourquoi la remise est annulée."))
        if self.state != 'delivered':
            raise UserError(_("Ce chèque n'est pas marqué remis."))
        trusted = self._trusted()
        old = _("remis le %(date)s à %(recipient)s",
                date=format_date(self.env, self.delivered_date),
                recipient=self.recipient_name or "?")
        start = self.destination_id.tracking_start_date
        trusted.write({
            'state': 'to_deliver',
            # Déjà passé par une remise : il reste suivi, même émis avant la
            # date de début de sa destination.
            'tracking_forced': self.tracking_forced or bool(
                start and self.emission_date and self.emission_date < start),
            'delivered_date': False,
            'delivered_by_id': False,
            'delivery_recorded_on': False,
            'recipient_name': False,
            'discharge_stamp': False,
            'discharge_stamp_name': False,
            'courier_id': False,
            'courier_vigilance': False,
            'stamp_name_waived': False,
            'stamp_agent_id': False,
            'recipient_id_number': False,
            'recipient_id_kind': False,
            'recipient_id_expiry': False,
            'recipient_id_source': False,
            'recipient_phone': False,
            # La décharge reste dans l'historique (chatter), plus sur la fiche.
            'discharge_attachment_ids': [(5, 0, 0)],
            'reset_count': self.reset_count + 1,
            'discharge_check_id': False,
            'discharge_ai_state': 'none',
            'discharge_ai_reason': False,
            'discharge_ai_retries': 0,
            'discharge_reviewed_by_id': False,
            'discharge_reviewed_on': False,
            'confirm_channel': False,
        })
        trusted.message_post(
            body=_("↩️ Remise annulée (%(old)s). Motif : %(reason)s",
                   old=old, reason=reason),
            subtype_xmlid='mail.mt_note')
        return True

    # ------------------------------------------------------------------
    # Synchronisation avec le chèque (appelée par payment.request.check)
    # ------------------------------------------------------------------
    @api.model
    def _sync_checks(self, checks):
        """Crée, réactive, déplace ou met « sans objet » les fiches de remise
        de ``checks`` d'après leur état et leur destination."""
        if not checks:
            return
        Delivery = self.sudo().with_context(**{SYNC_CONTEXT: True})
        checks = checks.sudo().exists()
        existing = Delivery.search([('check_id', 'in', checks.ids)])
        by_check = {delivery.check_id.id: delivery for delivery in existing}
        to_create = []
        for check in checks:
            delivery = by_check.get(check.id)
            destination = check.secretariat_destination_id
            emitted = check.state in ('printed', 'issued')
            if destination and emitted:
                if not delivery:
                    to_create.append({'check_id': check.id,
                                      'destination_id': destination.id})
                    continue
                if delivery.state == 'cancelled' and delivery.auto_cancelled:
                    delivery.write({'state': 'to_deliver', 'auto_cancelled': False,
                                    'cancel_reason': False})
                    delivery.message_post(
                        body=_("Chèque de nouveau émis : il est à remettre."),
                        subtype_xmlid='mail.mt_note')
                if delivery.destination_id != destination and delivery.state != 'delivered':
                    previous = delivery.destination_id
                    delivery.write({'destination_id': destination.id})
                    delivery._clear_alert_activities()
                    delivery.message_post(
                        body=_("Chèque réadressé : %(old)s → %(new)s.",
                               old=previous.name, new=destination.name),
                        subtype_xmlid='mail.mt_note')
                continue
            if not delivery:
                continue
            if delivery.state in ('to_deliver', 'untracked'):
                if check.state == 'cancelled':
                    reason = _("Chèque annulé")
                elif not destination:
                    reason = _("Destination retirée par la comptabilité")
                else:
                    reason = _("Chèque revenu à l'état « %s »",
                               dict(check._fields['state']._description_selection(
                                   self.env)).get(check.state, check.state))
                delivery.write({'state': 'cancelled', 'auto_cancelled': True,
                                'cancel_reason': reason})
                delivery._clear_alert_activities()
                delivery.message_post(body=_("Sans objet : %s.", reason),
                                      subtype_xmlid='mail.mt_note')
            elif (delivery.state == 'delivered' and check.state == 'cancelled'
                  and not delivery.anomaly_notified):
                delivery.write({'anomaly_notified': True})
                delivery._schedule_anomaly_activity()
        created = Delivery
        if to_create:
            created = Delivery.create(to_create)
            for delivery in created:
                delivery.message_post(
                    body=_("Chèque transmis au %(destination)s pour remise à "
                           "%(beneficiary)s (%(amount)s).",
                           destination=delivery.destination_id.name,
                           beneficiary=delivery.beneficiary,
                           amount=format_amount(self.env, delivery.amount,
                                                delivery.currency_id)),
                    subtype_xmlid='mail.mt_note')
        # Création, retour « à remettre », changement de destination ou de
        # date d'émission : la date de début du suivi s'applique à nouveau.
        (existing | created)._apply_tracking_start()

    # ------------------------------------------------------------------
    # Date de début du suivi de la destination
    # ------------------------------------------------------------------
    def _before_tracking_start(self):
        """Émis avant la date de début du suivi de sa destination, et non
        repris à la main par le Responsable."""
        self.ensure_one()
        start = self.destination_id.tracking_start_date
        return bool(start and self.emission_date and self.emission_date < start
                    and not self.tracking_forced)

    def _apply_tracking_start(self):
        """Range « avant le suivi » les chèques à remettre émis avant la date
        de début de leur destination, et ramène « à remettre » ceux qui n'ont
        plus de raison d'y être (date reculée ou effacée, chèque réadressé).

        Ne touche jamais un chèque remis ou sans objet. Sans effet si rien ne
        change : peut être rejouée à volonté."""
        trusted = self._trusted()
        aside = trusted.filtered(
            lambda d: d.state == 'to_deliver' and d._before_tracking_start())
        back = trusted.filtered(
            lambda d: d.state == 'untracked' and not d._before_tracking_start())
        if aside:
            aside.write({'state': 'untracked'})
            aside._clear_alert_activities()
            for delivery in aside:
                delivery.message_post(
                    body=_("Chèque émis le %(date)s, avant le début du suivi de "
                           "%(destination)s (%(start)s) : il n'est pas à remettre "
                           "dans Odoo.",
                           date=format_date(self.env, delivery.emission_date),
                           destination=delivery.destination_id.name,
                           start=format_date(
                               self.env, delivery.destination_id.tracking_start_date)),
                    subtype_xmlid='mail.mt_note')
        if back:
            back.write({'state': 'to_deliver'})
            for delivery in back:
                delivery.message_post(
                    body=_("Chèque repris dans le suivi : il est à remettre."),
                    subtype_xmlid='mail.mt_note')
        return aside, back

    def action_force_tracking(self):
        """Le Responsable reprend dans le suivi un chèque émis avant la date
        de début (bénéficiaire qui se présente enfin, par exemple)."""
        if not (self.env.su or self.env.user.has_group(MANAGER_GROUP)
                or self.env.user.has_group('base.group_system')):
            raise AccessError(_(
                "Seul le Responsable du secrétariat reprend dans le suivi un "
                "chèque émis avant la date de début."))
        self.check_access_rule('read')
        todo = self._trusted().filtered(lambda d: d.state == 'untracked')
        if not todo:
            raise UserError(_("Ce chèque n'est pas « avant le suivi »."))
        todo.write({'tracking_forced': True})
        todo._apply_tracking_start()
        return True

    # ------------------------------------------------------------------
    # Contrôle de la décharge par l'IA
    # ------------------------------------------------------------------
    def _compute_discharge_check_count(self):
        data = self.env['secretariat.cheque.discharge.check'].sudo()._read_group(
            [('delivery_id', 'in', self.ids)], ['delivery_id'], ['__count'])
        counts = {delivery.id: count for delivery, count in data}
        for delivery in self:
            delivery.discharge_check_count = counts.get(delivery.id, 0)

    def _discharge_expected(self):
        """Ce que la photocopie doit porter (pour ``discharge_reader.compare``)."""
        self.ensure_one()
        return {
            'number': self.check_number or '',
            'amount': self.amount,
            'rounding': self.currency_id.rounding or 1.0,
            'payee': self.beneficiary or self.partner_id.name or '',
        }

    def _set_discharge_ai(self, check, state, reason=False):
        """Résultat du contrôle sur les remises qu'il a servi à confirmer."""
        channel = 'mobile' if check.channel == 'mobile' else 'web'
        self._trusted().write({
            'discharge_check_id': check.id,
            'discharge_ai_state': state,
            'discharge_ai_reason': reason or False,
            'discharge_ai_retries': 0,
            'confirm_channel': channel,
        })
        if state == 'review':
            self._schedule_discharge_review(reason)

    def _schedule_discharge_review(self, reason=False, alert=False):
        """Activité « Décharge à vérifier » pour les Responsables."""
        activity_type = self._activity_type('mail_activity_discharge_review')
        root = self.env.ref('base.user_root')
        managers = self.env.ref(MANAGER_GROUP).users.filtered(
            lambda u: not u.share and u.active and u != root)
        for delivery in self.sudo():
            check = delivery.discharge_check_id
            summary = (_("Décharge NON CONFORME : à vérifier") if alert
                       else _("Décharge à vérifier"))
            note = Markup("<p>%s</p>") % _(
                "%(name)s, remis le %(date)s à %(recipient)s.",
                name=delivery.name,
                date=format_date(self.env, delivery.delivered_date),
                recipient=delivery.recipient_name or "?")
            if check.reasons:
                note += Markup("<p><b>%s</b> %s</p>") % (_("Constats :"), check.reasons)
            if reason:
                note += Markup("<p><b>%s</b> %s</p>") % (_("Justification :"), reason)
            for user in (managers[:5] or delivery.destination_id.alert_user_ids[:1]):
                delivery.activity_schedule(
                    activity_type_id=activity_type.id if activity_type else False,
                    summary=summary, note=note, user_id=user.id)
            delivery.message_post(body=note, subject=summary,
                                  subtype_xmlid='mail.mt_note')

    def action_mark_discharge_reviewed(self):
        """Le Responsable a regardé la décharge et l'accepte."""
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Seul le Responsable du secrétariat valide une "
                                "décharge signalée."))
        todo = self.filtered(lambda d: d.state == 'delivered'
                             and d.discharge_ai_state in ('review', 'alert', 'pending'))
        if not todo:
            raise UserError(_("Aucune de ces décharges n'attend de vérification."))
        todo._trusted().write({
            'discharge_ai_state': 'reviewed',
            'discharge_reviewed_by_id': self.env.user.id,
            'discharge_reviewed_on': fields.Datetime.now(),
        })
        activity_type = self._activity_type('mail_activity_discharge_review')
        if activity_type:
            self.env['mail.activity'].sudo().search([
                ('res_model', '=', self._name), ('res_id', 'in', todo.ids),
                ('activity_type_id', '=', activity_type.id)]).action_feedback(
                    feedback=_("Décharge vérifiée par %s.", self.env.user.name))
        for delivery in todo:
            delivery.message_post(body=_("✅ Décharge vérifiée par %s.", self.env.user.name),
                                  subtype_xmlid='mail.mt_note')
        return self._notify_done(_("%d décharge(s) vérifiée(s).", len(todo)))

    def action_view_discharge_checks(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Contrôles de la décharge"),
            'res_model': 'secretariat.cheque.discharge.check',
            'view_mode': 'tree,form',
            'views': [(False, 'tree'), (False, 'form')],
            'domain': [('delivery_id', '=', self.id)],
        }

    @api.model
    def _cron_verify_pending_discharges(self, limit=20):
        """Refait le contrôle des décharges confirmées pendant une panne de
        l'IA. Après ``MAX_DEFERRED_RETRIES`` échecs : « à vérifier »."""
        from .secretariat_discharge_check import MAX_DEFERRED_RETRIES
        pending = self.sudo().search([
            ('state', '=', 'delivered'), ('discharge_ai_state', '=', 'pending'),
        ], order='delivered_date asc, id asc', limit=limit)
        Check = self.env['secretariat.cheque.discharge.check'].sudo()
        for delivery in pending:
            files = [a for a in delivery.discharge_attachment_ids
                     if (a.mimetype or '').startswith(('image/', 'application/pdf'))]
            trusted = delivery._trusted()
            if not files:
                trusted.write({'discharge_ai_state': 'review'})
                delivery._schedule_discharge_review(_("Décharge sans photo ni PDF à contrôler."))
                continue
            check = Check.create({
                'delivery_id': delivery.id,
                'user_id': delivery.delivered_by_id.id or self.env.user.id,
                'channel': 'deferred',
                'attachment_ids': [(6, 0, [a.id for a in files])],
            })
            check._run(delivery)
            if check.verdict == 'unavailable':
                retries = delivery.discharge_ai_retries + 1
                if retries >= MAX_DEFERRED_RETRIES:
                    trusted.write({'discharge_ai_state': 'review',
                                   'discharge_ai_retries': retries})
                    delivery._schedule_discharge_review(
                        _("Le contrôle par l'IA a échoué %d fois.", retries))
                else:
                    trusted.write({'discharge_ai_retries': retries})
                continue
            state = {'match': 'ok', 'uncertain': 'review',
                     'poor_photo': 'review'}.get(check.verdict, 'alert')
            proof = check._proof(delivery, id_number=delivery.recipient_id_number or '',
                                 stamp=delivery.discharge_stamp)
            if proof:
                check.reasons = "\n".join(filter(None, [check.reasons] + proof))
                if state == 'ok':
                    state = 'review'
            trusted.write({'discharge_check_id': check.id,
                           'discharge_ai_state': state,
                           'discharge_ai_retries': 0})
            check.used = True
            if state != 'ok':
                delivery._schedule_discharge_review(alert=state == 'alert')
        return True

    # ------------------------------------------------------------------
    # Activités et relances
    # ------------------------------------------------------------------
    def _activity_type(self, xmlid):
        return self.env.ref('ivorycocoa_secretariat.%s' % xmlid, raise_if_not_found=False)

    def _clear_alert_activities(self):
        activity_type = self._activity_type('mail_activity_cheque_to_deliver')
        if not activity_type:
            return
        self.env['mail.activity'].sudo().search([
            ('res_model', '=', self._name),
            ('res_id', 'in', self.ids),
            ('activity_type_id', '=', activity_type.id),
        ]).unlink()

    def _schedule_anomaly_activity(self):
        """Chèque annulé alors qu'il a déjà été remis : le bénéficiaire a un
        chèque sans valeur entre les mains. Le responsable doit le récupérer."""
        activity_type = self._activity_type('mail_activity_cheque_anomaly')
        managers = self.env.ref(
            'ivorycocoa_secretariat.group_secretariat_manager').users.filtered(
                lambda u: not u.share and u.active and u.id != self.env.ref('base.user_root').id)
        for delivery in self.sudo():
            users = (delivery.destination_id.user_ids | managers)[:5] or self.env.user
            for user in users:
                delivery.activity_schedule(
                    activity_type_id=activity_type.id if activity_type else False,
                    summary=_("Chèque annulé après sa remise : le récupérer"),
                    note=_("Le chèque %(name)s a été annulé par la comptabilité "
                           "alors qu'il a été remis le %(date)s à %(recipient)s.",
                           name=delivery.name,
                           date=format_date(self.env, delivery.delivered_date),
                           recipient=delivery.recipient_name or "?"),
                    user_id=user.id)

    @api.model
    def _cron_send_alerts(self):
        """Relances quotidiennes des chèques qui tardent à être remis.

        * Critique : une activité « Chèque à remettre » par secrétaire, une
          seule fois par chèque (elle disparaît à la remise).
        * Récapitulatif : un message par destination et par jour, seulement
          s'il y a des chèques en retard.
        """
        today = fields.Date.context_today(self)
        activity_type = self._activity_type('mail_activity_cheque_to_deliver')
        Activity = self.env['mail.activity'].sudo()
        destinations = self.env['secretariat.cheque.destination'].sudo().search(
            [('tracking_required', '=', True)])
        for destination in destinations:
            overdue = self.sudo().search([
                ('destination_id', '=', destination.id),
                ('state', '=', 'to_deliver'),
                ('alert_level', 'in', ('alert', 'critical')),
            ], order='emission_date asc, id asc')
            if not overdue:
                continue
            secretaries = destination.user_ids.filtered(lambda u: u.active)
            critical = overdue.filtered(lambda d: d.alert_level == 'critical')
            if activity_type and secretaries:
                existing = Activity.search([
                    ('res_model', '=', self._name),
                    ('res_id', 'in', critical.ids),
                    ('activity_type_id', '=', activity_type.id),
                ])
                flagged = {(a.res_id, a.user_id.id) for a in existing}
                for delivery in critical:
                    for user in secretaries:
                        if (delivery.id, user.id) in flagged:
                            continue
                        delivery.activity_schedule(
                            activity_type_id=activity_type.id,
                            date_deadline=today,
                            summary=_("Chèque à remettre depuis %d jours",
                                      delivery.age_days),
                            note=_("%(name)s — %(amount)s, émis le %(date)s.",
                                   name=delivery.name,
                                   amount=format_amount(self.env, delivery.amount,
                                                        delivery.currency_id),
                                   date=format_date(self.env, delivery.emission_date)),
                            user_id=user.id)
            if destination.notify_daily and destination.last_alert_date != today:
                recipients = secretaries | destination.alert_user_ids
                if not secretaries:
                    # Personne pour remettre ces chèques : les Responsables
                    # doivent le savoir, même hors de « Relances aussi à ».
                    recipients |= self.env.ref(
                        'ivorycocoa_secretariat.group_secretariat_manager'
                    ).sudo().users.filtered(lambda u: not u.share)
                recipients = recipients.filtered(lambda u: u.active).partner_id
                if recipients:
                    destination.message_post(
                        body=destination._alert_digest_html(overdue),
                        subject=_("%(count)d chèque(s) en attente de remise — %(name)s",
                                  count=len(overdue), name=destination.name),
                        partner_ids=recipients.ids,
                        subtype_xmlid='mail.mt_comment',
                        message_type='comment')
                destination.last_alert_date = today
        return True
