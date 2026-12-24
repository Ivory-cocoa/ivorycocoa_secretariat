# -*- coding: utf-8 -*-
"""Assistants de la remise des chèques.

* ``secretariat.cheque.delivery.confirm.wizard`` — la secrétaire confirme la
  remise, décharge signée à l'appui.
* ``secretariat.cheque.delivery.reset.wizard`` — le Responsable annule une
  remise saisie par erreur, motif obligatoire.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount


class SecretariatChequeDeliveryConfirmWizard(models.TransientModel):
    _name = 'secretariat.cheque.delivery.confirm.wizard'
    _description = "Confirmer la remise de chèques"

    delivery_ids = fields.Many2many(
        'secretariat.cheque.delivery',
        'secretariat_cheque_confirm_wizard_delivery_rel',
        'wizard_id', 'delivery_id',
        string="Chèques remis", readonly=True)
    delivery_count = fields.Integer(compute='_compute_summary')
    total_display = fields.Char(string="Montant total", compute='_compute_summary')
    several_beneficiaries = fields.Boolean(compute='_compute_summary')
    discharge_required = fields.Boolean(compute='_compute_summary')

    delivered_date = fields.Date(
        string="Remis le", required=True,
        default=fields.Date.context_today)
    recipient_name = fields.Char(
        string="Remis à",
        help="La personne qui retire le chèque et signe la décharge : le "
             "plus souvent le coursier du fournisseur, parfois le "
             "fournisseur lui-même.")
    supplier_stamp = fields.Boolean(
        string="Cachet du fournisseur sur la décharge",
        help="Cochez si la décharge porte le cachet du fournisseur, apposé "
             "lors de la remise. Il tient lieu de pièce d'identité (sauf si "
             "la destination exige la pièce à chaque remise). La case est "
             "cochée d'office quand l'IA lit sur la décharge le cachet du "
             "bénéficiaire.")
    id_required_with_stamp = fields.Boolean(compute='_compute_summary')
    id_required = fields.Boolean(compute='_compute_id_required')
    stamp_message = fields.Text(
        readonly=True,
        help="Ce que l'IA a lu du cachet sur la décharge.")
    recipient_id_number = fields.Char(
        string="Pièce d'identité",
        help="Numéro de la CNI, du passeport ou de la carte professionnelle "
             "de la personne qui reçoit le chèque. Exigé si la décharge ne "
             "porte pas le cachet du fournisseur (sa photocopie y figure "
             "alors) : laissé vide, il est lu sur la décharge jointe, puis "
             "proposé.")
    recipient_phone = fields.Char(string="Téléphone")
    supplier_id = fields.Many2one(
        'res.partner', compute='_compute_summary',
        help="Le fournisseur des chèques, s'il n'y en a qu'un.")
    courier_id = fields.Many2one(
        'secretariat.courier', string="Coursier habituel",
        domain="[('partner_id', '=', supplier_id), ('state', '!=', 'blocked')]",
        help="Choisissez le coursier s'il est déjà venu pour ce fournisseur : "
             "son nom et son téléphone sont repris.")
    courier_message = fields.Text(compute='_compute_courier_message')
    courier_blocked = fields.Boolean(compute='_compute_courier_message')
    default_recipient_name = fields.Char(readonly=True)
    identity_message = fields.Text(
        readonly=True,
        help="Ce que l'IA a lu de la pièce d'identité sur la décharge.")
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'secretariat_cheque_confirm_wizard_attachment_rel',
        'wizard_id', 'attachment_id',
        string="Décharge signée",
        help="Scan (PDF) ou photo de la décharge signée par la personne qui a "
             "reçu le chèque. Une seule décharge peut couvrir plusieurs chèques.")
    note = fields.Text(string="Observations")

    # --- Contrôle de la décharge par l'IA --------------------------------
    check_id = fields.Many2one(
        'secretariat.cheque.discharge.check', string="Contrôle", readonly=True)
    check_key = fields.Char(readonly=True,
                            help="Fichiers contrôlés : un changement relance le contrôle.")
    ai_decision = fields.Selection(
        [('confirm', "Conforme"), ('reason', "Justification exigée"),
         ('retake', "Photo à reprendre"), ('blocked', "Refusée"),
         ('skip', "Sans contrôle")], readonly=True)
    ai_verdict = fields.Selection(related='check_id.verdict')
    ai_message = fields.Text(readonly=True)
    override_reason = fields.Text(
        string="Justification",
        help="Pourquoi vous confirmez la remise alors que le contrôle n'a pas "
             "reconnu la décharge. Le Responsable du secrétariat en sera averti.")

    @api.depends('delivery_ids')
    def _compute_summary(self):
        for wizard in self:
            deliveries = wizard.delivery_ids
            wizard.delivery_count = len(deliveries)
            wizard.several_beneficiaries = len(deliveries.mapped('partner_id')) > 1
            wizard.discharge_required = any(deliveries.mapped('tracking_required'))
            wizard.id_required_with_stamp = deliveries._id_required(True)
            suppliers = deliveries.sudo().mapped('partner_id.commercial_partner_id')
            wizard.supplier_id = suppliers if len(suppliers) == 1 else False
            totals = []
            for currency in deliveries.mapped('currency_id'):
                amount = sum(deliveries.filtered(
                    lambda d: d.currency_id == currency).mapped('amount'))
                totals.append(format_amount(self.env, amount, currency))
            wizard.total_display = " + ".join(totals)

    @api.onchange('courier_id')
    def _onchange_courier_id(self):
        if self.courier_id:
            courier = self.courier_id.sudo()
            self.recipient_name = courier.name
            if courier.phone:
                self.recipient_phone = courier.phone

    @api.depends('recipient_name', 'recipient_phone', 'recipient_id_number',
                 'supplier_stamp', 'courier_id', 'delivery_ids')
    def _compute_courier_message(self):
        Courier = self.env['secretariat.courier']
        for wizard in self:
            messages, blocked = [], False
            if (wizard.recipient_name or '').strip():
                for supplier, group in wizard.delivery_ids._by_supplier().items():
                    status = Courier._status(
                        supplier, wizard.recipient_name, wizard.recipient_phone or '',
                        wizard.recipient_id_number or '', wizard.supplier_stamp,
                        expected_names=[n for d in group
                                        for n in d._stamp_expected_names(agents=False)],
                        courier_id=wizard.courier_id.id or None)
                    blocked = blocked or status['blocked']
                    if status['message']:
                        messages.append(status['message'])
            wizard.courier_message = "\n".join(dict.fromkeys(messages)) or False
            wizard.courier_blocked = blocked

    @api.depends('supplier_stamp', 'delivery_ids')
    def _compute_id_required(self):
        for wizard in self:
            wizard.id_required = wizard.delivery_ids._id_required(wizard.supplier_stamp)

    @api.model
    def _open_for(self, deliveries):
        pending = deliveries.filtered(lambda d: d.state == 'to_deliver')
        if not pending:
            raise UserError(_("Aucun des chèques choisis n'est « à remettre »."))
        if len(pending) != len(deliveries):
            raise UserError(_(
                "Choisissez seulement des chèques « à remettre » : %s ne le sont "
                "pas.", ", ".join((deliveries - pending).mapped('name'))))
        beneficiaries = set(pending.mapped('beneficiary'))
        name = beneficiaries.pop() if len(beneficiaries) == 1 else False
        # Le nom n'est pas prérempli : le chèque est le plus souvent retiré
        # par un coursier du fournisseur. Il est lu sur la décharge, ou saisi.
        wizard = self.create({
            'delivery_ids': [(6, 0, pending.ids)],
            'default_recipient_name': name,
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _("Confirmer la remise"),
            'res_model': self._name,
            'res_id': wizard.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def _uploads(self):
        """Fichiers déposés dans l'assistant, lus avec sudo : le widget les
        crée sans enregistrement de rattachement (``res_id`` vide), lisibles
        par leur seul déposant. Seuls ceux du déposant courant sont pris."""
        files = self.attachment_ids.sudo().filtered(
            lambda a: a.create_uid == self.env.user or self.env.su)
        if len(files) != len(self.attachment_ids):
            raise UserError(_("Joignez vos propres fichiers à la décharge."))
        return files, [(a.name, a.datas, a.mimetype) for a in files]

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _("Confirmer la remise"),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def _prefill_identity(self):
        """Reprend l'identité lue sur la décharge dans les cases laissées
        vides (ou à leur valeur par défaut). Renvoie True si une case a été
        remplie : l'assistant est alors rouvert, pour que la secrétaire
        compare avec la pièce présentée avant de confirmer."""
        self.ensure_one()
        check = self.check_id
        if not check or check.verdict == 'unavailable':
            self.identity_message = False
            return False
        read = check._identity_read(self.delivered_date)
        filled = False
        stamp = check._stamp_read(self.delivery_ids)
        if stamp['proves'] and not self.supplier_stamp:
            self.supplier_stamp = True
            filled = True
        if stamp['seen']:
            self.stamp_message = _(
                "Cachet lu sur la décharge : %(name)s (%(state)s).",
                name=("« %s »" % stamp['name']) if stamp['name'] else _("nom illisible"),
                state=stamp['state_label'].lower())
            if stamp.get('courier_needed'):
                self.stamp_message += " " + _(
                    "Il porte un autre nom que le bénéficiaire : accepté pour cette "
                    "destination si la personne est un coursier confirmé du "
                    "fournisseur.")
            elif stamp.get('name_waived'):
                self.stamp_message += " " + _(
                    "Il porte un autre nom que le bénéficiaire : accepté pour cette "
                    "destination.")
        elif stamp['state'] == 'drawer':
            self.stamp_message = _("Seul le cachet d'ICP (sur le chèque) a été vu : "
                                   "pas de cachet du fournisseur.")
        else:
            self.stamp_message = _("Aucun cachet du fournisseur n'a été vu sur la décharge.")
        name_empty = not (self.recipient_name or '').strip()
        if not (self.recipient_id_number or '').strip() and read['usable']:
            self.recipient_id_number = read['number_display']
            filled = True
        name = (self.recipient_name or '').strip()
        if read['name'] and read['name_source'] == 'id' \
                and name in ('', (self.default_recipient_name or '').strip()) \
                and name != read['name']:
            self.recipient_name = read['name']
            filled = True
        elif name_empty and read['name']:
            # Nom écrit à la main par la personne (coursier) sur la décharge.
            self.recipient_name = read['name']
            filled = True
        parts = []
        if read['usable'] or read['name']:
            parts.append(_(
                "Lu sur la décharge : %(piece)s%(name)s%(expiry)s.",
                piece=read['number_display'] or _("numéro illisible"),
                name=(" — " + read['name']) if read['name'] else "",
                expiry=_(" (valable jusqu'au %s)", read['expiry']) if read['expiry'] else ""))
        if read['expired']:
            parts.append(_("Attention : cette pièce est expirée."))
        if read['legibility'] == 'poor':
            parts.append(_("La photocopie de la pièce est peu lisible : relisez chaque caractère."))
        if not (self.recipient_name or '').strip():
            parts.append(_("Indiquez le nom de la personne qui reçoit le chèque (le "
                           "coursier, ou le fournisseur lui-même) : demandez-le-lui, "
                           "ou choisissez-le parmi les coursiers habituels."))
        if filled:
            parts.append(_("Comparez avec la pièce présentée, corrigez au besoin, "
                           "puis confirmez."))
        self.identity_message = "\n".join(parts) or False
        return filled

    def action_confirm(self):
        self.ensure_one()
        files, uploads = self._uploads()
        Check = self.env['secretariat.cheque.discharge.check']
        deliveries = self.delivery_ids
        from ..models.secretariat_cheque_delivery import ID_NUMBER_MIN_CHARS
        from ..models.discharge_reader import id_number_key
        if uploads and Check._ai_active(deliveries):
            # Même règle que l'application mobile : la photo est d'abord lue
            # et confrontée aux chèques ; l'identité lue est proposée.
            key = ",".join(str(i) for i in sorted(files.ids))
            if not self.check_id or self.check_key != key:
                self.check_id = Check._create_and_run(
                    deliveries, [(a.name, a.raw, a.mimetype) for a in files],
                    channel='web')
                self.check_key = key
                if self._prefill_identity():
                    self.ai_decision = False
                    return self._reopen()
            if not (self.recipient_name or '').strip():
                # Nom ni saisi ni lu sur la décharge (pas d'erreur : elle
                # annulerait le contrôle déjà fait).
                self.ai_decision = False
                self.identity_message = "\n".join(filter(None, [
                    self.identity_message,
                    _("Indiquez le nom de la personne qui reçoit le chèque (le "
                      "coursier, ou le fournisseur lui-même : demandez-le-lui, ou "
                      "choisissez-le parmi les coursiers habituels), puis confirmez.")]))
                return self._reopen()
            if deliveries._id_required(self.supplier_stamp) \
                    and len(id_number_key(self.recipient_id_number)) < ID_NUMBER_MIN_CHARS:
                # Pas d'erreur ici : elle annulerait le contrôle déjà fait.
                self.ai_decision = False
                self.identity_message = _(
                    "Le numéro de la pièce d'identité n'a pas pu être lu sur la "
                    "décharge : saisissez-le (CNI, passeport…), puis confirmez.") \
                    if not self.supplier_stamp else _(
                    "La destination exige la pièce d'identité même avec le cachet "
                    "du fournisseur : saisissez son numéro, puis confirmez.")
                if not self.supplier_stamp:
                    self.identity_message += "\n" + _(
                        "Si la décharge porte le cachet du fournisseur, cochez plutôt "
                        "« Cachet du fournisseur sur la décharge ».")
                return self._reopen()
            decision = self.check_id._decision(
                deliveries, id_number=self.recipient_id_number or '',
                stamp=self.supplier_stamp, courier={
                    'name': self.recipient_name, 'phone': self.recipient_phone,
                    'id_number': self.recipient_id_number,
                    'courier_id': self.courier_id.id or None})
            self.ai_decision = decision['action']
            self.ai_message = decision['message']
            ready = decision['action'] == 'confirm' or (
                decision['action'] == 'reason'
                and len((self.override_reason or '').strip()) >= 10)
            if not ready:
                return self._reopen()
            self.check_id._confirm(
                deliveries, self.delivered_date, self.recipient_name,
                self.recipient_id_number, self.recipient_phone,
                reason=self.override_reason, note=self.note,
                supplier_stamp=self.supplier_stamp, courier_id=self.courier_id.id or None)
        else:
            deliveries._confirm_delivery(
                self.delivered_date, self.recipient_name, self.recipient_id_number,
                self.recipient_phone, uploads, note=self.note,
                identity={'source': 'manual'}, supplier_stamp=self.supplier_stamp,
                courier_id=self.courier_id.id or None)
        # Les copies sont rattachées aux remises : les dépôts temporaires
        # de l'assistant n'ont plus d'usage.
        files.unlink()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'message': _("Remise enregistrée : %d chèque(s).", len(self.delivery_ids)),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class SecretariatChequeDeliveryResetWizard(models.TransientModel):
    _name = 'secretariat.cheque.delivery.reset.wizard'
    _description = "Annuler une remise de chèque"

    delivery_id = fields.Many2one(
        'secretariat.cheque.delivery', required=True, readonly=True)
    reason = fields.Text(string="Motif", required=True)

    def action_reset(self):
        self.ensure_one()
        self.delivery_id._reset_to_deliver(self.reason)
        return {'type': 'ir.actions.act_window_close'}
