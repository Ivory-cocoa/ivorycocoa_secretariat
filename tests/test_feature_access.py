# -*- coding: utf-8 -*-
"""Accès aux fonctionnalités, secrétaire par secrétaire (17.0.4.1.0).

* « Secrétaire » seul n'ouvre aucune fonctionnalité ;
* une fonctionnalité non accordée est absente des menus ET refusée par le
  serveur (pas seulement masquée) ;
* la secrétaire d'une destination reçoit d'office la remise des chèques ;
* l'écran « Accès des secrétaires » : réservé au Responsable, la facturation
  emporte le carburant, pas de destination sans accès aux chèques, plus
  aucune case = plus d'accès à l'application ;
* la migration conserve à chaque secrétaire existante ce qu'elle avait ;
* le tableau de bord ne calcule que les sections accordées.
"""
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ivorycocoa_secretariat.hooks import align_feature_groups

X = 'ivorycocoa_secretariat.'


@tagged('post_install', '-at_install', 'secretariat_access')
class TestFeatureAccess(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.g = {k: cls.env.ref(X + 'group_secretariat_' + k)
                 for k in ('user', 'manager', 'fuel', 'billing', 'cheque')}

        def user(login, *keys):
            return cls.env['res.users'].create({
                'name': login, 'login': login, 'email': '%s@test.ci' % login,
                'groups_id': [(6, 0, [cls.env.ref('base.group_user').id]
                               + [cls.g[k].id for k in keys])],
            })

        cls.abidjan = user('sec_acces_abidjan')
        cls.fuel_user = user('sec_acces_carburant', 'fuel')
        cls.manager = user('resp_acces', 'manager')
        cls.outsider = user('autre_acces')
        cls.destination = cls.env['secretariat.cheque.destination'].create({
            'name': 'Secrétariat Abidjan (accès)',
            'user_ids': [(6, 0, cls.abidjan.ids)],
        })

    def _menus(self, user):
        return self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()

    def _menu(self, xmlid):
        return self.env.ref(X + xmlid).id

    # ------------------------------------------------------------------
    def test_secretaire_de_destination_n_a_que_les_cheques(self):
        user = self.abidjan
        self.assertTrue(user.has_group(X + 'group_secretariat_cheque'),
                        "Accordé d'office par la destination.")
        self.assertTrue(user.has_group(X + 'group_secretariat_user'))
        self.assertFalse(user.has_group(X + 'group_secretariat_fuel'))
        menus = self._menus(user)
        self.assertIn(self._menu('menu_secretariat_cheque'), menus)
        self.assertNotIn(self._menu('menu_secretariat_fuel'), menus)
        self.assertNotIn(self._menu('menu_secretariat_billing'), menus)
        self.assertNotIn(self._menu('menu_secretariat_dashboard'), menus)
        # Refusé par le serveur, pas seulement masqué.
        with self.assertRaises(AccessError):
            self.env['secretariat.fuel.voucher'].with_user(user).search([])
        with self.assertRaises(AccessError):
            self.env['secretariat.fuel.invoice'].with_user(user).search([])
        data = self.env['secretariat.dashboard'].with_user(user).get_dashboard_data()
        self.assertEqual(data['sections'], ['cheques'])

    def test_carburant_sans_cheques(self):
        user = self.fuel_user
        menus = self._menus(user)
        self.assertIn(self._menu('menu_secretariat_fuel'), menus)
        self.assertNotIn(self._menu('menu_secretariat_cheque'), menus)
        self.assertNotIn(self._menu('menu_secretariat_billing'), menus)
        self.env['secretariat.fuel.voucher'].with_user(user).search([])
        with self.assertRaises(AccessError):
            self.env['secretariat.cheque.delivery'].with_user(user).search([])
        data = self.env['secretariat.dashboard'].with_user(user).get_dashboard_data()
        self.assertEqual(data['sections'], ['fuel'])

    def test_secretaire_seule_ne_voit_rien(self):
        user = self.outsider
        user.groups_id = [(4, self.g['user'].id)]
        menus = self._menus(user)
        for xmlid in ('menu_secretariat_fuel', 'menu_secretariat_cheque',
                      'menu_secretariat_billing', 'menu_secretariat_dashboard'):
            self.assertNotIn(self._menu(xmlid), menus)

    def test_responsable_a_tout(self):
        for key in ('fuel', 'billing', 'cheque'):
            self.assertTrue(self.manager.has_group(X + 'group_secretariat_' + key))

    # ------------------------------------------------------------------
    def _wizard(self, user=None):
        action = self.env['secretariat.access.wizard'].with_user(
            user or self.manager).action_open()
        return self.env['secretariat.access.wizard'].with_user(
            user or self.manager).browse(action['res_id'])

    def test_ecran_reserve_au_responsable(self):
        with self.assertRaises(AccessError):
            self.env['secretariat.access.wizard'].with_user(self.abidjan).action_open()

    def test_accorder_et_retirer(self):
        wizard = self._wizard()
        line = wizard.line_ids.filtered(lambda l: l.user_id == self.abidjan)
        self.assertTrue(line.cheque)
        self.assertIn('Secrétariat Abidjan (accès)', line.destination_names)
        line.billing = True        # la facturation emporte le carburant
        wizard.action_apply()
        self.assertTrue(self.abidjan.has_group(X + 'group_secretariat_billing'))
        self.assertTrue(self.abidjan.has_group(X + 'group_secretariat_fuel'))

        wizard = self._wizard()
        line = wizard.line_ids.filtered(lambda l: l.user_id == self.fuel_user)
        line.fuel = False
        wizard.action_apply()
        self.assertFalse(self.fuel_user.has_group(X + 'group_secretariat_fuel'))
        self.assertFalse(self.fuel_user.has_group(X + 'group_secretariat_user'),
                         "Plus aucune fonctionnalité : plus d'accès à l'application.")

    def test_pas_de_destination_sans_cheques(self):
        wizard = self._wizard()
        wizard.line_ids.filtered(lambda l: l.user_id == self.abidjan).cheque = False
        with self.assertRaisesRegex(UserError, 'destination'):
            wizard.action_apply()

    def test_ajouter_une_personne(self):
        wizard = self._wizard()
        wizard.add_user_ids = [(6, 0, self.outsider.ids)]
        wizard._onchange_add_users()
        line = wizard.line_ids.filtered(lambda l: l.user_id == self.outsider)
        self.assertTrue(line)
        line.cheque = True
        wizard.action_apply()
        self.assertTrue(self.outsider.has_group(X + 'group_secretariat_cheque'))
        self.assertFalse(self.outsider.has_group(X + 'group_secretariat_fuel'))

    def test_responsable_non_modifiable(self):
        wizard = self._wizard()
        line = wizard.line_ids.filtered(lambda l: l.user_id == self.manager)
        self.assertTrue(line.is_manager)
        line.fuel = False
        wizard.action_apply()
        self.assertTrue(self.manager.has_group(X + 'group_secretariat_fuel'))

    # ------------------------------------------------------------------
    def test_migration_conserve_l_existant(self):
        legacy = self.outsider
        legacy.groups_id = [(4, self.g['user'].id)]
        align_feature_groups(self.env, legacy=True)
        self.assertTrue(legacy.has_group(X + 'group_secretariat_fuel'))
        self.assertTrue(legacy.has_group(X + 'group_secretariat_billing'))
        self.assertFalse(legacy.has_group(X + 'group_secretariat_cheque'))
        # Une secrétaire déjà réglée n'est pas touchée ; rejouable sans effet.
        self.assertFalse(self.abidjan.has_group(X + 'group_secretariat_fuel'))
        align_feature_groups(self.env, legacy=True)
        self.assertFalse(self.abidjan.has_group(X + 'group_secretariat_fuel'))
