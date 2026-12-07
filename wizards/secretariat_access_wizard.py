# -*- coding: utf-8 -*-
"""« Accès des secrétaires » : qui peut utiliser quelle fonctionnalité.

Le Responsable du secrétariat coche, pour chaque secrétaire, les
fonctionnalités qu'elle peut utiliser : carburant, facturation des stations,
remise des chèques. Une case décochée retire le menu ET le droit (contrôlé
par le serveur, pas seulement masqué). Sans aucune case, la personne n'a
plus accès à l'application.

Les droits s'écrivent avec sudo, APRÈS contrôle que l'auteur est Responsable
du secrétariat (ou administrateur) : modifier les groupes d'un utilisateur
exige sinon les droits d'administration d'Odoo.
"""

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

FUEL = 'ivorycocoa_secretariat.group_secretariat_fuel'
BILLING = 'ivorycocoa_secretariat.group_secretariat_billing'
CHEQUE = 'ivorycocoa_secretariat.group_secretariat_cheque'
USER = 'ivorycocoa_secretariat.group_secretariat_user'
MANAGER = 'ivorycocoa_secretariat.group_secretariat_manager'


class SecretariatAccessWizard(models.TransientModel):
    _name = 'secretariat.access.wizard'
    _description = "Accès des secrétaires aux fonctionnalités"

    line_ids = fields.One2many(
        'secretariat.access.wizard.line', 'wizard_id', string="Secrétaires")
    add_user_ids = fields.Many2many(
        'res.users', 'secretariat_access_wizard_add_user_rel',
        'wizard_id', 'user_id',
        string="Ajouter des personnes",
        domain=[('share', '=', False)],
        help="Personnes à qui ouvrir le secrétariat : elles apparaissent dans "
             "la liste, à vous de cocher leurs fonctionnalités.")

    @api.model
    def _check_actor(self):
        user = self.env.user
        if not (user._is_superuser() or user.has_group(MANAGER)
                or user.has_group('base.group_system')):
            raise AccessError(_(
                "Seul le Responsable du secrétariat accorde les fonctionnalités."))

    @api.model
    def _line_vals(self, user):
        destinations = self.env['secretariat.cheque.destination'].sudo().search(
            [('user_ids', 'in', user.ids)])
        return {
            'user_id': user.id,
            'is_manager': user.has_group(MANAGER),
            'fuel': user.has_group(FUEL),
            'billing': user.has_group(BILLING),
            'cheque': user.has_group(CHEQUE),
            'destination_names': ", ".join(destinations.mapped('name')),
        }

    @api.model
    def _secretaries(self):
        """Toute personne qui a l'application ou une destination."""
        users = self.env.ref(USER).sudo().users
        users |= self.env['secretariat.cheque.destination'].sudo().search([]).user_ids
        root = self.env.ref('base.user_root')
        return users.filtered(lambda u: not u.share and u.active and u != root).sorted('name')

    @api.model
    def _open(self, users=None):
        self._check_actor()
        users = users if users else self._secretaries()
        wizard = self.create({
            'line_ids': [(0, 0, self._line_vals(user)) for user in users.sudo()],
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _("Accès des secrétaires"),
            'res_model': self._name,
            'res_id': wizard.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    @api.model
    def action_open(self):
        """Point d'entrée du menu (action serveur)."""
        return self._open()

    @api.onchange('add_user_ids')
    def _onchange_add_users(self):
        present = self.line_ids.mapped('user_id')
        for user in self.add_user_ids - present:
            self.line_ids = [(0, 0, self._line_vals(user._origin))]
        self.add_user_ids = [(5, 0, 0)]

    def action_apply(self):
        self.ensure_one()
        self._check_actor()
        ref = self.env.ref
        fuel, billing, cheque, base = (ref(x).sudo() for x in (FUEL, BILLING, CHEQUE, USER))
        Destination = self.env['secretariat.cheque.destination'].sudo()
        changed = []
        for line in self.line_ids.filtered(lambda l: not l.is_manager):
            user = line.user_id.sudo()
            wanted = {
                fuel: line.fuel or line.billing,   # la facturation inclut le carburant
                billing: line.billing,
                cheque: line.cheque,
            }
            if not line.cheque:
                destinations = Destination.search([('user_ids', 'in', user.ids)])
                if destinations:
                    raise UserError(_(
                        "%(user)s est secrétaire de %(dest)s : retirez-la d'abord "
                        "de cette destination (Configuration › Destinations des "
                        "chèques), sinon les chèques qui lui sont adressés "
                        "resteraient sans personne pour les voir.",
                        user=user.name, dest=", ".join(destinations.mapped('name'))))
            commands = []
            for group, keep in wanted.items():
                has = group in user.groups_id
                if keep and not has:
                    commands.append((4, group.id))
                elif not keep and has:
                    commands.append((3, group.id))
            if not any(wanted.values()) and base in user.groups_id:
                commands.append((3, base.id))
            if commands:
                user.write({'groups_id': commands})
                changed.append(user.name)
        message = (_("Accès mis à jour : %s.", ", ".join(changed)) if changed
                   else _("Aucun changement."))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'message': message,
                'type': 'success' if changed else 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }


class SecretariatAccessWizardLine(models.TransientModel):
    _name = 'secretariat.access.wizard.line'
    _description = "Accès d'une secrétaire"
    _order = 'id'

    wizard_id = fields.Many2one(
        'secretariat.access.wizard', required=True, ondelete='cascade')
    user_id = fields.Many2one('res.users', string="Personne", required=True,
                              readonly=True)
    is_manager = fields.Boolean(string="Responsable", readonly=True,
                                help="Le Responsable a toutes les fonctionnalités.")
    fuel = fields.Boolean(string="Carburant")
    billing = fields.Boolean(string="Facturation des stations")
    cheque = fields.Boolean(string="Remise des chèques")
    destination_names = fields.Char(string="Destinations", readonly=True)

    @api.onchange('billing')
    def _onchange_billing(self):
        if self.billing:
            self.fuel = True

    @api.onchange('fuel')
    def _onchange_fuel(self):
        if not self.fuel:
            self.billing = False
