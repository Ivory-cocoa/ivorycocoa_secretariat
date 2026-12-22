# -*- coding: utf-8 -*-
"""Mandataires : un cachet habilité à retirer les chèques de PLUSIEURS
fournisseurs.

Exemple : le courtier KANASSUR retire, avec son propre cachet, les chèques
d'ATLANTA CÔTE D'IVOIRE NON VIE et de GGA. Un nom de cachet saisi sur la
fiche d'un fournisseur n'habilite que ce fournisseur (voir
``res.partner._check_secretariat_stamp_names``). Le cachet d'un mandataire
est déclaré UNE fois, avec la liste des fournisseurs pour lesquels il
vaut, et, au besoin, les dates du mandat.
"""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .secretariat_courier import name_key


class SecretariatStampAgent(models.Model):
    _name = 'secretariat.stamp.agent'
    _description = "Mandataire (cachet habilité pour plusieurs fournisseurs)"
    _inherit = ['mail.thread']
    _order = 'name'

    name = fields.Char(
        string="Nom porté par le cachet", required=True, tracking=True,
        help="Tel qu'il figure sur le cachet du mandataire (ex. KANASSUR).")
    other_names = fields.Text(
        string="Autres noms du cachet",
        help="Un nom par ligne : autre libellé du même cachet (sigle, nom "
             "complet…).")
    partner_id = fields.Many2one(
        'res.partner', string="Contact du mandataire", tracking=True,
        help="Facultatif : la fiche du mandataire dans Odoo.")
    supplier_ids = fields.Many2many(
        'res.partner', 'secretariat_stamp_agent_supplier_rel',
        'agent_id', 'partner_id', string="Fournisseurs habilités", required=True,
        tracking=True,
        help="Fournisseurs dont ce cachet peut retirer les chèques (leur "
             "société : leurs contacts sont compris).")
    date_start = fields.Date(string="Mandat du", tracking=True)
    date_end = fields.Date(
        string="Mandat jusqu'au", tracking=True,
        help="Vide : sans limite. Après cette date, le cachet n'est plus "
             "reconnu pour ces fournisseurs.")
    note = fields.Text(string="Notes")
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one(
        'res.company', string="Société", default=lambda self: self.env.company)
    delivery_ids = fields.One2many(
        'secretariat.cheque.delivery', 'stamp_agent_id', string="Remises")
    delivery_count = fields.Integer(compute='_compute_delivery_count', string="Remises")

    def _compute_delivery_count(self):
        groups = self.env['secretariat.cheque.delivery'].sudo()._read_group(
            [('stamp_agent_id', 'in', self.ids)], ['stamp_agent_id'], ['__count'])
        counts = {agent.id: count for agent, count in groups}
        for agent in self:
            agent.delivery_count = counts.get(agent.id, 0)

    # ------------------------------------------------------------------
    def _names(self):
        self.ensure_one()
        lines = [self.name, *(self.other_names or '').splitlines()]
        return list(dict.fromkeys(' '.join(n.split()) for n in lines if n and n.strip()))

    def _valid_on(self, day):
        self.ensure_one()
        return self.active and (not self.date_start or self.date_start <= day) \
            and (not self.date_end or day <= self.date_end)

    @api.model
    def _for_supplier(self, partner, day=None):
        """Mandataires dont le cachet vaut pour ce fournisseur ce jour-là."""
        supplier = partner.sudo().commercial_partner_id
        if not supplier:
            return self.browse()
        day = day or fields.Date.context_today(self)
        agents = self.sudo().search([('supplier_ids', 'in', supplier.ids)])
        return agents.filtered(lambda a: a._valid_on(day))

    @api.model
    def _match(self, partner, stamp_name, day=None):
        """Le mandataire de ce fournisseur dont le cachet porte ce nom."""
        from .discharge_reader import holder_name_result
        if not (stamp_name or '').strip():
            return self.browse()
        for agent in self._for_supplier(partner, day):
            if holder_name_result(agent._names(), stamp_name) in ('match', 'near'):
                return agent
        return self.browse()

    @api.model
    def _by_name(self, stamp_name):
        """Le mandataire (actif) déclaré pour ce nom de cachet, quels que
        soient ses fournisseurs."""
        key = name_key(stamp_name)
        if not key:
            return self.browse()
        for agent in self.sudo().search([]):
            if key in {name_key(n) for n in agent._names()}:
                return agent
        return self.browse()

    def _add_supplier(self, partner):
        supplier = partner.sudo().commercial_partner_id
        for agent in self.sudo():
            if supplier not in agent.supplier_ids:
                agent.supplier_ids = [(4, supplier.id)]
                agent.message_post(
                    body=_("Fournisseur habilité ajouté : %s.", supplier.display_name),
                    subtype_xmlid='mail.mt_note')

    # ------------------------------------------------------------------
    @api.constrains('name', 'other_names', 'active', 'date_start', 'date_end',
                    'supplier_ids', 'partner_id')
    def _check_agent(self):
        from .discharge_reader import DRAWER_NAMES
        Partner = self.env['res.partner'].sudo().with_context(active_test=False)
        drawer = {name_key(n) for n in self.env['res.company'].sudo().search([]).mapped('name')
                  + list(DRAWER_NAMES)} - {''}
        holders = Partner.search([('secretariat_stamp_names', '!=', False)])
        others = self.sudo().with_context(active_test=False).search([('id', 'not in', self.ids)])
        for agent in self.sudo():
            if agent.date_start and agent.date_end and agent.date_end < agent.date_start:
                raise ValidationError(_("« %s » : la fin du mandat précède son début.",
                                        agent.name))
            if not agent.supplier_ids:
                raise ValidationError(_("« %s » : indiquez au moins un fournisseur "
                                        "habilité.", agent.name))
            keys = {name_key(n) for n in agent._names()} - {''}
            if keys & drawer:
                raise ValidationError(_(
                    "« %s » est le nom d'ICP, l'émetteur des chèques : ce ne peut "
                    "pas être le cachet d'un mandataire.", agent.name))
            for other in others:
                if keys & {name_key(n) for n in other._names()}:
                    raise ValidationError(_(
                        "Le cachet « %(name)s » est déjà déclaré pour le mandataire "
                        "« %(other)s » : ajoutez-y plutôt les fournisseurs.",
                        name=agent.name, other=other.name))
            for holder in holders:
                if keys & {name_key(n) for n in holder._secretariat_stamp_names()}:
                    raise ValidationError(_(
                        "« %(name)s » est un nom de cachet de la fiche de %(supplier)s. "
                        "Retirez-le d'abord de cette fiche (onglet Secrétariat), puis "
                        "déclarez le mandataire avec %(supplier)s parmi ses fournisseurs.",
                        name=agent.name,
                        supplier=holder.commercial_partner_id.display_name))

    def action_view_deliveries(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Remises avec le cachet de %s", self.name),
            'res_model': 'secretariat.cheque.delivery',
            'view_mode': 'tree,form',
            'domain': [('stamp_agent_id', '=', self.id)],
        }
