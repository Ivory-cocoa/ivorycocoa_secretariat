# -*- coding: utf-8 -*-
"""Assistants de la remise des chèques.

* ``secretariat.cheque.destination.wizard`` — le comptable choisit (ou
  corrige) la destination d'un ou plusieurs chèques, y compris après la
  validation de la demande. Sert aussi à la mise en service : une
  destination propose ses fournisseurs aux chèques qui n'en ont pas.
* ``secretariat.cheque.delivery.confirm.wizard`` — la secrétaire confirme la
  remise, décharge signée à l'appui.
* ``secretariat.cheque.delivery.reset.wizard`` — le Responsable annule une
  remise saisie par erreur, motif obligatoire.
"""

from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount, format_date

#: Chèques au plus dans un même passage de l'assistant « Destination ».
MAX_CHECKS = 500


class SecretariatChequeDestinationWizard(models.TransientModel):
    _name = 'secretariat.cheque.destination.wizard'
    _description = "Destination des chèques — assistant"

    line_ids = fields.One2many(
        'secretariat.cheque.destination.wizard.line', 'wizard_id',
        string="Chèques")
    apply_all_id = fields.Many2one(
        'secretariat.cheque.destination',
        string="Même destination pour tous",
        help="Remplit toutes les lignes modifiables d'un coup.")
    origin_destination_id = fields.Many2one(
        'secretariat.cheque.destination', readonly=True)
    intro = fields.Char(readonly=True)
    # 17.0.4.6.0 : depuis une demande (tous ses chèques), le comptable coche
    # les lignes qui partent au même secrétariat. Depuis la liste des
    # chèques, la sélection est déjà faite : pas de cases.
    pick_lines = fields.Boolean(readonly=True)

    @api.onchange('apply_all_id')
    def _onchange_apply_all(self):
        if self.apply_all_id:
            for line in self._lines_for_apply_all():
                line.destination_id = self.apply_all_id

    def _lines_for_apply_all(self):
        """Lignes modifiables cochées ; aucune cochée : toutes."""
        lines = self.line_ids.filtered(lambda l: not l.locked)
        picked = lines.filtered('selected') if self.pick_lines else lines
        return picked or lines

    @api.model
    def _line_vals(self, check, destination=None):
        delivery = check.secretariat_delivery_ids[:1]
        return {
            'check_id': check.id,
            'current_destination_id': check.secretariat_destination_id.id,
            'destination_id': (destination or check.secretariat_destination_id).id,
            'check_number': check.check_number or _("(sans numéro)"),
            'beneficiary': check.beneficiary,
            'partner_name': check.partner_id.display_name,
            'amount_display': format_amount(self.env, check.amount, check.currency_id),
            'request_ref': check.payment_request_id.reference,
            'check_state_label': dict(check._fields['state']._description_selection(
                self.env)).get(check.state, check.state),
            'locked': delivery.state == 'delivered',
        }

    def _open(self, title):
        return {
            'type': 'ir.actions.act_window',
            'name': title,
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    @api.model
    def _open_for_checks(self, checks, pick_lines=False):
        checks = checks.sudo().filtered(lambda c: c.state != 'cancelled')
        if not checks:
            raise UserError(_("Aucun chèque actif sélectionné."))
        if len(checks) > MAX_CHECKS:
            raise UserError(_(
                "%(count)s chèques sélectionnés : c'est trop pour un seul "
                "passage (%(max)s au plus). Filtrez la liste (destination, "
                "demande, date) puis recommencez.",
                count=len(checks), max=MAX_CHECKS))
        if pick_lines and len(checks) > 1:
            intro = _("Cochez les chèques qui partent au même secrétariat, puis "
                      "choisissez-le dans « Même destination pour tous » : seules "
                      "les lignes cochées sont remplies (toutes si aucune n'est "
                      "cochée). Recommencez pour un autre secrétariat, puis "
                      "Appliquer.")
        elif len(checks) > 1:
            intro = _("%s chèques sélectionnés : choisissez leur secrétariat dans "
                      "« Même destination pour tous », vérifiez les lignes, puis "
                      "Appliquer.", len(checks))
        else:
            intro = _("Choisissez le secrétariat qui remettra ce chèque à son "
                      "bénéficiaire. Une destination vide : le chèque n'est pas "
                      "suivi par un secrétariat.")
        wizard = self.create({
            'line_ids': [(0, 0, self._line_vals(check)) for check in checks],
            'pick_lines': bool(pick_lines and len(checks) > 1),
            'intro': intro,
        })
        return wizard._open(_("Destination des chèques"))

    @api.model
    def _open_for_destination(self, destination, days=60):
        """Chèques des fournisseurs de ``destination`` sans destination :
        non annulés, et pas encore émis ou émis depuis moins de ``days`` jours."""
        if not destination.partner_ids:
            raise UserError(_(
                "Rattachez d'abord des fournisseurs à « %s ».", destination.name))
        since = fields.Date.context_today(self) - timedelta(days=days)
        partners = self.env['res.partner'].sudo().search([
            ('commercial_partner_id', 'in',
             destination.partner_ids.commercial_partner_id.ids)])
        partners |= destination.partner_ids
        checks = self.env['payment.request.check'].sudo().search([
            ('company_id', '=', destination.company_id.id),
            ('secretariat_destination_id', '=', False),
            ('partner_id', 'in', partners.ids),
            ('state', '!=', 'cancelled'),
            '|', ('state', 'in', ('draft', 'ready')),
                 ('issue_date', '>=', since),
        ], order='issue_date desc, id desc', limit=500)
        if not checks:
            raise UserError(_(
                "Aucun chèque sans destination pour les fournisseurs de « %(name)s » "
                "(chèques à émettre, ou émis depuis le %(since)s).",
                name=destination.name, since=format_date(self.env, since)))
        wizard = self.create({
            'origin_destination_id': destination.id,
            'line_ids': [(0, 0, self._line_vals(check, destination)) for check in checks],
            'intro': _("%(count)d chèque(s) des fournisseurs de « %(name)s » n'ont pas "
                       "de destination (à émettre, ou émis depuis le %(since)s). "
                       "Vérifiez puis appliquez ; videz la destination d'une ligne "
                       "pour la laisser telle quelle.",
                       count=len(checks), name=destination.name,
                       since=format_date(self.env, since)),
        })
        return wizard._open(_("Rattacher les chèques existants"))

    def action_apply(self):
        self.ensure_one()
        changed = 0
        for line in self.line_ids.filtered(lambda l: not l.locked):
            if line.destination_id == line.current_destination_id:
                continue
            # Droits contrôlés dans _secretariat_assign_destination, sur
            # l'utilisateur réel (le sudo sert seulement à lire le chèque).
            line.check_id.sudo()._secretariat_assign_destination(line.destination_id)
            changed += 1
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'message': (_("%d chèque(s) mis à jour.", changed) if changed
                            else _("Aucun changement.")),
                'type': 'success' if changed else 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class SecretariatChequeDestinationWizardLine(models.TransientModel):
    _name = 'secretariat.cheque.destination.wizard.line'
    _description = "Destination des chèques — ligne"
    _order = 'id'

    wizard_id = fields.Many2one(
        'secretariat.cheque.destination.wizard', required=True, ondelete='cascade')
    # Jamais affiché : la ligne recopie ce qu'il faut du chèque, pour que le
    # Responsable du secrétariat (sans droits Paiements) puisse s'en servir.
    check_id = fields.Many2one('payment.request.check', required=True,
                               ondelete='cascade')
    current_destination_id = fields.Many2one(
        'secretariat.cheque.destination', string="Actuelle", readonly=True)
    destination_id = fields.Many2one(
        'secretariat.cheque.destination', string="Destination")
    check_number = fields.Char(string="N° chèque", readonly=True)
    beneficiary = fields.Char(string="Bénéficiaire", readonly=True)
    partner_name = fields.Char(string="Fournisseur", readonly=True)
    amount_display = fields.Char(string="Montant", readonly=True)
    request_ref = fields.Char(string="Demande", readonly=True)
    check_state_label = fields.Char(string="État", readonly=True)
    locked = fields.Boolean(string="Déjà remis", readonly=True)
    selected = fields.Boolean(
        string="Cocher",
        help="Coché : « Même destination pour tous » remplit cette ligne.")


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
