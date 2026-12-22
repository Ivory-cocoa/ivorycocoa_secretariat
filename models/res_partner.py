# -*- coding: utf-8 -*-
"""Fiche du fournisseur : les noms que porte son cachet.

Le cachet d'un fournisseur ne reprend pas toujours le nom enregistré dans
Odoo (nom commercial, ancien nom, sigle très différent). Les noms saisis ici
sont acceptés au même titre que le nom du fournisseur quand la décharge est
lue. Le Responsable du secrétariat les ajoute aussi d'un clic depuis une
remise (« Reconnaître ce cachet »).
"""

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'
PAYMENT_MANAGER_GROUP = 'payment_request_validation.group_payment_manager'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    secretariat_stamp_names = fields.Text(
        string="Noms portés par le cachet",
        help="Un nom par ligne : nom commercial, ancien nom ou sigle que porte "
             "le cachet du fournisseur, quand il diffère de son nom dans Odoo. "
             "Les décharges qui portent ce cachet sont alors reconnues. Un nom "
             "n'habilite qu'un seul fournisseur : ni le cachet d'un autre "
             "fournisseur, ni le nom d'un autre fournisseur, ni celui d'ICP.")
    secretariat_stamp_agent_ids = fields.Many2many(
        'secretariat.stamp.agent', 'secretariat_stamp_agent_supplier_rel',
        'partner_id', 'agent_id', string="Mandataires habilités",
        help="Mandataires (courtiers…) dont le cachet peut retirer les chèques "
             "de ce fournisseur, en plus du sien.")
    secretariat_courier_ids = fields.One2many(
        'secretariat.courier', 'partner_id', string="Coursiers")
    secretariat_courier_count = fields.Integer(
        string="Coursiers", compute='_compute_secretariat_courier_count')

    def _compute_secretariat_courier_count(self):
        groups = self.env['secretariat.courier'].sudo()._read_group(
            [('partner_id', 'in', self.ids)], ['partner_id'], ['__count'])
        counts = {partner.id: count for partner, count in groups}
        for partner in self:
            partner.secretariat_courier_count = counts.get(partner.id, 0)

    @api.constrains('secretariat_stamp_names')
    def _check_secretariat_stamp_names(self):
        """Un nom de cachet n'habilite qu'UN fournisseur : refusé s'il est
        déjà un nom de cachet d'un autre fournisseur, le nom d'un autre
        fournisseur du secrétariat, ou celui d'ICP (l'émetteur des chèques).
        Sinon, le cachet de l'un ferait reconnaître les décharges de
        l'autre."""
        from .secretariat_courier import name_key
        from .discharge_reader import DRAWER_NAMES
        partners = self.sudo().filtered('secretariat_stamp_names')
        if not partners:
            return
        Partner = self.env['res.partner'].sudo().with_context(active_test=False)
        drawer = {name_key(n) for n in self.env['res.company'].sudo().search([]).mapped('name')
                  + list(DRAWER_NAMES)} - {''}
        # Autres fournisseurs : ceux qui ont des noms de cachet, et ceux
        # dont le secrétariat a reçu des chèques.
        holders = Partner.search([('secretariat_stamp_names', '!=', False)])
        agents = {}
        for agent in self.env['secretariat.stamp.agent'].sudo().with_context(
                active_test=False).search([]):
            for agent_name in agent._names():
                agents.setdefault(name_key(agent_name), agent)
        groups = self.env['secretariat.cheque.delivery'].sudo().with_context(
            active_test=False)._read_group([('partner_id', '!=', False)], ['partner_id'])
        suppliers = Partner.browse([p.id for (p,) in groups]).commercial_partner_id
        for partner in partners:
            own = partner.commercial_partner_id
            seen = {}
            for line in partner._secretariat_stamp_names():
                key = name_key(line)
                if not key:
                    continue
                if key in drawer:
                    raise ValidationError(_(
                        "« %s » est le nom d'ICP, l'émetteur des chèques : son cachet ne "
                        "peut pas tenir lieu de celui d'un fournisseur.", line))
                if key in seen:
                    continue
                seen[key] = line
                if key in agents:
                    raise ValidationError(_(
                        "« %(name)s » est le cachet du mandataire « %(agent)s » : "
                        "ajoutez plutôt %(supplier)s à ses fournisseurs habilités "
                        "(Chèques › Mandataires).",
                        name=line, agent=agents[key].name, supplier=own.display_name))
                for other in holders:
                    if other.commercial_partner_id == own:
                        continue
                    if key in {name_key(n) for n in other._secretariat_stamp_names()}:
                        raise ValidationError(_(
                            "Le nom de cachet « %(name)s » est déjà celui de %(other)s : un "
                            "cachet de fournisseur n'habilite que ce fournisseur. Si c'est le "
                            "cachet d'un mandataire qui retire les chèques de plusieurs "
                            "fournisseurs (un courtier, par exemple), retirez-le de la fiche "
                            "de %(other)s et déclarez-le dans Chèques › Mandataires. Sinon, "
                            "retirez-le d'abord de la fiche de %(other)s si c'est bien le "
                            "cachet de %(supplier)s.",
                            name=line, other=other.commercial_partner_id.display_name,
                            supplier=own.display_name))
                for other in suppliers:
                    if other != own and name_key(other.name) == key:
                        raise ValidationError(_(
                            "« %(name)s » est le nom d'un autre fournisseur (%(other)s) : un "
                            "cachet à ce nom ne peut pas habiliter %(supplier)s.",
                            name=line, other=other.display_name, supplier=own.display_name))

    def _secretariat_stamp_names(self):
        if not self:
            return []
        self.ensure_one()
        lines = (self.sudo().secretariat_stamp_names or '').splitlines()
        return [line.strip() for line in lines if line.strip()]

    def _secretariat_add_stamp_name(self, name):
        """Ajoute un nom de cachet (sans doublon). Réservé au Responsable du
        secrétariat et au gestionnaire des paiements ; écrit en sudo, car
        ils n'ont pas toujours le droit de modifier les contacts."""
        user = self.env.user
        if not (user.has_group(MANAGER_GROUP) or user.has_group(PAYMENT_MANAGER_GROUP)
                or self.env.su):
            raise AccessError(_("Seul le Responsable du secrétariat ajoute un nom "
                                "de cachet à un fournisseur."))
        from .discharge_reader import normalize_name
        name = ' '.join((name or '').split())[:128]
        for partner in self.sudo():
            names = partner._secretariat_stamp_names()
            if name and normalize_name(name) not in [normalize_name(n) for n in names]:
                partner.secretariat_stamp_names = "\n".join(names + [name])
                partner.message_post(
                    body=_("Nom de cachet ajouté pour le secrétariat : « %s ».", name),
                    subtype_xmlid='mail.mt_note')
        return True

    def action_view_secretariat_couriers(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Coursiers de %s", self.commercial_partner_id.name),
            'res_model': 'secretariat.courier',
            'view_mode': 'tree,form',
            'views': [(False, 'tree'), (False, 'form')],
            'domain': [('partner_id', '=', self.commercial_partner_id.id)],
            'context': {'default_partner_id': self.commercial_partner_id.id},
        }
