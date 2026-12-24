# -*- coding: utf-8 -*-
"""Destination des chèques émis depuis les demandes de paiement.

* À la saisie, la destination est remplie d'après le fournisseur : son
  rattachement, ses derniers chèques, sinon la destination par défaut ; le
  comptable peut la changer.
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
from odoo.tools import format_date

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
             "décharge. Remplie d'après le fournisseur ou ses derniers "
             "chèques ; modifiable jusqu'à "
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

    secretariat_suggestion_id = fields.Many2one(
        'secretariat.cheque.destination', string="Destination proposée",
        compute='_compute_secretariat_suggestion')
    secretariat_suggestion_reason = fields.Char(
        string="Pourquoi", compute='_compute_secretariat_suggestion')
    secretariat_destination_reason = fields.Char(
        string="Pourquoi cette destination",
        compute='_compute_secretariat_destination_reason')
    #: Le temps de la saisie seulement : ce que l'écran a rempli lui-même, pour
    #: ne jamais écraser une destination choisie à la main.
    secretariat_prefilled_id = fields.Many2one(
        'secretariat.cheque.destination', string="Destination remplie d'office",
        store=False)

    @api.depends('partner_id', 'secretariat_destination_id', 'state')
    def _compute_secretariat_suggestion(self):
        """Pour les seuls chèques sans destination."""
        open_checks = self.filtered(
            lambda c: not c.secretariat_destination_id and c.state != 'cancelled')
        suggestions = self.env['secretariat.cheque.routing']._suggest(open_checks._origin)
        for check in self:
            found = suggestions.get(check._origin.id) if check in open_checks else None
            check.secretariat_suggestion_id = found['destination'].id if found else False
            check.secretariat_suggestion_reason = found['reason'] if found else False

    @api.depends('partner_id', 'secretariat_destination_id', 'payment_request_id.state')
    def _compute_secretariat_destination_reason(self):
        """Pendant la saisie : d'où vient la destination inscrite. Vide quand
        le comptable en a choisi une autre."""
        for check in self:
            reason = False
            if (check.secretariat_destination_id and check.partner_id
                    and check.payment_request_id.state in (False, 'draft')):
                found = check._secretariat_prefill(check.partner_id)
                if found and found['destination'].id == \
                        check.secretariat_destination_id._origin.id:
                    reason = found['reason']
            check.secretariat_destination_reason = reason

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
    def _secretariat_prefill(self, partner):
        """``{'destination', 'reason'}`` à inscrire à la saisie, ou ``{}``."""
        self.ensure_one()
        company = self.payment_request_id.company_id or self.company_id or self.env.company
        partner, company = partner._origin, company._origin
        return self.env['secretariat.cheque.routing']._prefill(
            [(partner, company)], exclude_id=self._origin.id,
        ).get((partner.id, company.id), {})

    @api.onchange('partner_id')
    def _onchange_partner_secretariat_destination(self):
        """La destination suit le fournisseur, sauf si le comptable l'a
        choisie lui-même. Sans destination connue pour le nouveau fournisseur,
        celle de l'ancien est retirée : elle enverrait le chèque ailleurs."""
        if not self.partner_id or self.secretariat_delivery_state == 'delivered':
            return
        current = self.secretariat_destination_id._origin
        automatic = self.secretariat_prefilled_id._origin
        if not automatic and current and self._origin.partner_id:
            # Chèque déjà enregistré : était-ce la destination de l'ancien
            # fournisseur ?
            automatic = self._secretariat_prefill(
                self._origin.partner_id).get('destination')
        if current and (not automatic or current.id != automatic.id):
            return
        found = self._secretariat_prefill(self.partner_id).get('destination')
        self.secretariat_destination_id = found.id if found else False
        self.secretariat_prefilled_id = found.id if found else False

    @api.model_create_multi
    def create(self, vals_list):
        """Chèque créé sans parler de destination (assistant, import, autre
        module) : même règle qu'à l'écran. Une destination transmise, même
        vide, est le choix du comptable."""
        todo = []
        for vals in vals_list:
            vals.pop('secretariat_prefilled_id', None)
            if DESTINATION_FIELD in vals or not vals.get('partner_id'):
                continue
            request = self.env['payment.request'].browse(vals.get('payment_request_id'))
            todo.append((vals, self.env['res.partner'].browse(vals['partner_id']),
                         request.company_id or self.env.company))
        if todo:
            found = self.env['secretariat.cheque.routing']._prefill(
                [(partner, company) for _vals, partner, company in todo])
            for vals, partner, company in todo:
                if (partner.id, company.id) in found:
                    vals[DESTINATION_FIELD] = found[
                        (partner.id, company.id)]['destination'].id
        checks = super().create(vals_list)
        checks._secretariat_sync_deliveries()
        return checks

    # ------------------------------------------------------------------
    # Écriture
    # ------------------------------------------------------------------
    def write(self, vals):
        if 'secretariat_prefilled_id' in vals:
            vals = {k: v for k, v in vals.items() if k != 'secretariat_prefilled_id'}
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
    # Fiche du chèque (module Paiements) : contrôles et parcours
    # ------------------------------------------------------------------
    @api.model
    def _form_panel_depends(self):
        return super()._form_panel_depends() + [
            'secretariat_destination_id', 'secretariat_delivery_state',
            'secretariat_delivered_date']

    def _form_checklist(self):
        items = super()._form_checklist()
        if items:
            destination = self.secretariat_destination_id
            # Facultative : un chèque sans destination s'imprime quand même.
            items.append(('ok', _("Destination"), destination.name) if destination
                         else ('info', _("Destination non choisie"),
                               _("aucun secrétariat ne suivra ce chèque")))
        return items

    def _form_journey(self):
        steps = super()._form_journey()
        destination = self.secretariat_destination_id
        if self.secretariat_delivery_state == 'delivered':
            steps.append((True, _("Remis à %s", self.secretariat_recipient_name or "—"),
                          _("le %(date)s par %(destination)s",
                            date=format_date(self.env, self.secretariat_delivered_date),
                            destination=destination.name)))
        elif destination and self.state != 'cancelled' \
                and self.secretariat_delivery_state != 'untracked':
            steps.append((False, _("Remise au bénéficiaire"), destination.name))
        return steps

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_secretariat_set_destination(self):
        """Écran d'affectation : un chèque (bouton de ligne) ou plusieurs
        (chèques cochés dans la liste)."""
        checks = self or self.browse(self.env.context.get('active_ids', []))
        return self.env['secretariat.cheque.routing']._open_for_checks(checks)

    def action_secretariat_accept_suggestion(self):
        """Liste « À affecter » : accepter d'un clic la destination proposée."""
        self.check_access_rule('read')
        suggestions = self.env['secretariat.cheque.routing']._suggest(self)
        for check in self:
            if check.id not in suggestions:
                raise UserError(_("Aucune destination n'est proposée pour ce chèque."))
            check._secretariat_assign_destination(suggestions[check.id]['destination'])
        return True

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
        return self.env['secretariat.cheque.routing']._open_for_checks(
            checks, title=_("Destinations — %s", self.reference))
