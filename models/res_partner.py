# -*- coding: utf-8 -*-
"""Fiche du fournisseur : les noms que porte son cachet.

Le cachet d'un fournisseur ne reprend pas toujours le nom enregistré dans
Odoo (nom commercial, ancien nom, sigle très différent). Les noms saisis ici
sont acceptés au même titre que le nom du fournisseur quand la décharge est
lue. Le Responsable du secrétariat les ajoute aussi d'un clic depuis une
remise (« Reconnaître ce cachet »).
"""

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'
PAYMENT_MANAGER_GROUP = 'payment_request_validation.group_payment_manager'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    secretariat_stamp_names = fields.Text(
        string="Noms portés par le cachet",
        help="Un nom par ligne : nom commercial, ancien nom ou sigle que porte "
             "le cachet du fournisseur, quand il diffère de son nom dans Odoo. "
             "Les décharges qui portent ce cachet sont alors reconnues.")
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
