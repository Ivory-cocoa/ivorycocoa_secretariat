# -*- coding: utf-8 -*-
"""Destination des chèques émis depuis les demandes de paiement.

* À la saisie, la destination est proposée d'après le fournisseur (ou la
  destination par défaut) ; le comptable peut la changer.
* Elle reste modifiable APRÈS validation de la demande, jusqu'à la remise :
  c'est au moment d'émettre le chèque que le comptable sait où il part. Le
  verrou du module Paiements (aucun champ du chèque modifiable après
  validation) est franchi pour ce seul champ, et seulement par un comptable,
  un administrateur Paiements ou le Responsable du secrétariat.
* Chaque changement d'état ou de destination met à jour la fiche de remise
  (``secretariat.cheque.delivery._sync_checks``).
"""

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

DESTINATION_FIELD = 'secretariat_destination_id'
#: Contexte interne : la destination a déjà été contrôlée et routée.
ROUTED = 'secretariat_destination_routed'
#: Champs du chèque dont un changement peut créer, réactiver ou mettre
#: « sans objet » sa fiche de remise.
SYNC_TRIGGERS = {'state', 'issued_outside', 'issued_date', 'printed_date'}

DESTINATION_EDITORS = (
    'payment_request_validation.group_payment_requestor',
    'payment_request_validation.group_payment_manager',
    'ivorycocoa_secretariat.group_secretariat_manager',
)


class PaymentRequestCheck(models.Model):
    _inherit = 'payment.request.check'

    secretariat_destination_id = fields.Many2one(
        'secretariat.cheque.destination',
        string="Destination",
        index=True,
        tracking=True,
        ondelete='restrict',
        domain="[('company_id', '=', company_id)]",
        help="Secrétariat qui remettra le chèque à son bénéficiaire, contre "
             "décharge. Proposée d'après le fournisseur ; modifiable jusqu'à "
             "la remise. Vide : le chèque n'est pas suivi par un secrétariat.",
    )
    secretariat_delivery_ids = fields.One2many(
        'secretariat.cheque.delivery', 'check_id', string="Remise")
    secretariat_delivery_state = fields.Selection(
        [
            ('none', "—"),
            ('to_deliver', "À remettre"),
            ('delivered', "Remis"),
            ('untracked', "Avant le suivi"),
            ('cancelled', "Sans objet"),
        ],
        string="Remise",
        compute='_compute_secretariat_delivery',
        store=True,
        index=True,
        help="Où en est la remise du chèque à son bénéficiaire par le "
             "secrétariat de destination.",
    )
    secretariat_delivered_date = fields.Date(
        string="Remis le", compute='_compute_secretariat_delivery', store=True)
    secretariat_recipient_name = fields.Char(
        string="Remis à", compute='_compute_secretariat_delivery')
    secretariat_has_discharge = fields.Boolean(
        string="Décharge", compute='_compute_secretariat_delivery')

    @api.depends('secretariat_delivery_ids.state',
                 'secretariat_delivery_ids.delivered_date',
                 'secretariat_delivery_ids.recipient_name',
                 'secretariat_delivery_ids.has_discharge')
    def _compute_secretariat_delivery(self):
        for check in self:
            delivery = check.sudo().secretariat_delivery_ids[:1]
            check.secretariat_delivery_state = delivery.state or 'none'
            check.secretariat_delivered_date = delivery.delivered_date
            check.secretariat_recipient_name = delivery.recipient_name
            check.secretariat_has_discharge = delivery.has_discharge

    # ------------------------------------------------------------------
    # Destination proposée
    # ------------------------------------------------------------------
    @api.onchange('partner_id')
    def _onchange_partner_secretariat_destination(self):
        if not self.partner_id or self.secretariat_delivery_state == 'delivered':
            return
        company = self.payment_request_id.company_id or self.env.company
        destination = self.env['secretariat.cheque.destination']._for_partner(
            self.partner_id, company)
        if destination:
            self.secretariat_destination_id = destination

    @api.model_create_multi
    def create(self, vals_list):
        Destination = self.env['secretariat.cheque.destination']
        for vals in vals_list:
            if DESTINATION_FIELD in vals or not vals.get('partner_id'):
                continue
            request = self.env['payment.request'].browse(vals.get('payment_request_id'))
            partner = self.env['res.partner'].browse(vals['partner_id'])
            destination = Destination._for_partner(
                partner, request.company_id or self.env.company)
            if destination:
                vals[DESTINATION_FIELD] = destination.id
        checks = super().create(vals_list)
        checks._secretariat_sync_deliveries()
        return checks

    # ------------------------------------------------------------------
    # Écriture
    # ------------------------------------------------------------------
    def write(self, vals):
        if DESTINATION_FIELD in vals and not self.env.context.get(ROUTED):
            vals = dict(vals)
            destination = self.env['secretariat.cheque.destination'].browse(
                vals.pop(DESTINATION_FIELD) or [])
            self._secretariat_assign_destination(destination)
            if not vals:
                return True
        result = super().write(vals)
        if SYNC_TRIGGERS & set(vals):
            self._secretariat_sync_deliveries()
        return result

    def unlink(self):
        """Une fiche de remise jamais remise ne doit pas empêcher la
        suppression d'un chèque ; une fiche remise, si (la décharge fait foi)."""
        deliveries = self.env['secretariat.cheque.delivery'].sudo().search(
            [('check_id', 'in', self.ids)])
        delivered = deliveries.filtered(lambda d: d.state == 'delivered')
        if delivered:
            raise UserError(_(
                "Ces chèques ont déjà été remis contre décharge par le "
                "secrétariat : ils ne peuvent pas être supprimés.\n%s",
                "\n".join(delivered.mapped('name'))))
        if deliveries:
            deliveries.with_context(secretariat_cheque_delivery_sync=True).unlink()
        return super().unlink()

    def _secretariat_can_edit_destination(self):
        """Rôle de l'utilisateur RÉEL (même appelé en sudo par un assistant)."""
        user = self.env.user
        return user._is_superuser() or any(
            user.has_group(xmlid) for xmlid in DESTINATION_EDITORS)

    def _secretariat_assign_destination(self, destination):
        """Change la destination de ``self``, demande validée ou non.

        Demande au brouillon et droit d'écriture sur le chèque : écriture
        ordinaire. Sinon (demande soumise, validée, signée ; ou Responsable du
        secrétariat sans droits Paiements) : réservé aux rôles autorisés, et
        seul ce champ franchit le verrou du module Paiements.
        """
        destination = destination.exists() if destination else destination
        user = self.env.user
        editor = self._secretariat_can_edit_destination()
        for check in self.sudo():
            if check.secretariat_destination_id == destination:
                continue
            delivery = check.secretariat_delivery_ids[:1]
            if delivery.state == 'delivered':
                raise UserError(_(
                    "Le chèque %(name)s a déjà été remis par le %(destination)s : "
                    "sa destination ne peut plus changer.",
                    name=delivery.name, destination=delivery.destination_id.name))
            if check.state == 'cancelled':
                raise UserError(_(
                    "Le chèque %s est annulé : il n'a plus de destination à "
                    "recevoir.", check.check_number or check.beneficiary))
            if destination and destination.company_id != (
                    check.company_id or self.env.company):
                raise UserError(_(
                    "La destination « %(dest)s » appartient à une autre société "
                    "que le chèque %(check)s.",
                    dest=destination.name, check=check.check_number or check.beneficiary))
            own = check.with_user(user)
            locked = check.payment_request_id.state != 'draft'
            if locked or not own.check_access_rights('write', raise_exception=False):
                if not editor:
                    raise AccessError(_(
                        "Seuls les comptables, l'administrateur Paiements et le "
                        "Responsable du secrétariat peuvent changer la "
                        "destination d'un chèque après la saisie de la demande."))
                writer = check.with_context(force_check_update=True, **{ROUTED: True})
            else:
                writer = own.with_context(**{ROUTED: True})
            writer.write({DESTINATION_FIELD: destination.id or False})
        self._secretariat_sync_deliveries()

    def _secretariat_sync_deliveries(self):
        self.env['secretariat.cheque.delivery']._sync_checks(self)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_secretariat_set_destination(self):
        """Assistant « Destination » : un chèque (bouton de ligne) ou
        plusieurs (liste des chèques, action groupée)."""
        checks = self or self.browse(self.env.context.get('active_ids', []))
        return self.env['secretariat.cheque.destination.wizard']._open_for_checks(checks)

    def action_secretariat_view_delivery(self):
        self.ensure_one()
        delivery = self.secretariat_delivery_ids[:1]
        if not delivery:
            raise UserError(_("Ce chèque n'a pas de fiche de remise."))
        return {
            'type': 'ir.actions.act_window',
            'res_model': delivery._name,
            'res_id': delivery.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }


class PaymentRequest(models.Model):
    _inherit = 'payment.request'

    def action_secretariat_cheque_destinations(self):
        """« 📍 Destinations » : tous les chèques non annulés de la demande."""
        self.ensure_one()
        checks = self.check_ids.filtered(lambda c: c.state != 'cancelled')
        if not checks:
            raise UserError(_("Cette demande n'a aucun chèque actif."))
        return self.env['secretariat.cheque.destination.wizard']._open_for_checks(
            checks, pick_lines=True)
