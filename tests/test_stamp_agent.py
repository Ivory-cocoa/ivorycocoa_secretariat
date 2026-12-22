# -*- coding: utf-8 -*-
"""Mandataires : un cachet (KANASSUR) habilité pour plusieurs fournisseurs."""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import tagged

from .test_couriers import CourierCommon


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestStampAgent(CourierCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dest_sp.sudo().partner_ids = [(4, cls.supplier_other.id)]
        cls.Agent = cls.env['secretariat.stamp.agent']

    def _agent(self, **kw):
        values = {'name': 'KANASSUR',
                  'supplier_ids': [(6, 0, (self.supplier_sp | self.supplier_other).ids)]}
        values.update(kw)
        return self.Agent.with_user(self.sec_manager).create(values)

    def _confirm_with(self, delivery, stamp_name, **kw):
        check = self._scan(delivery, stamp_name=stamp_name)
        values = {'delivery_ids': delivery.ids, 'recipient_name': 'KOUASSI Marc',
                  'recipient_phone': '0505050505', 'check_id': check['id'],
                  'supplier_stamp': True,
                  'delivered_date': fields.Date.to_string(fields.Date.today())}
        values.update(kw)
        return check, self._desk().desk_confirm(values)

    # ------------------------------------------------------------------
    def test_cachet_du_mandataire_pour_deux_fournisseurs(self):
        agent = self._agent()
        for partner in (self.supplier_sp, self.supplier_other):
            delivery = self._delivery(partner=partner)
            check, done = self._confirm_with(delivery, 'KANASSUR')
            self.assertTrue(check['stamp_read']['proves'], partner.name)
            self.assertEqual(done['state'], 'ok', "ni pièce ni justification")
            self.assertEqual(delivery.stamp_agent_id, agent)
            self.assertFalse(delivery.stamp_name_unknown)
            self.assertIn("cachet du mandataire « KANASSUR »", delivery.message_ids[0].body)
            # Le coursier n'est pas pris pour le fournisseur lui-même.
            self.assertFalse(delivery.courier_id.is_supplier_self)
        self.assertEqual(agent.delivery_count, 2)
        self.assertIn(agent, self.supplier_sp.secretariat_stamp_agent_ids)

    def test_fournisseur_non_habilite(self):
        self._agent(supplier_ids=[(6, 0, self.supplier_other.ids)])
        delivery = self._delivery()
        check = self._scan(delivery, stamp_name='KANASSUR')
        self.assertFalse(check['stamp_read']['proves'], "pas habilité pour ce fournisseur")
        decided = self._desk().desk_check_decision(check['id'], delivery.ids, '', True)
        self.assertEqual(decided['decision'], 'reason')

    def test_mandat_hors_dates_ou_archive(self):
        today = fields.Date.today()
        agent = self._agent(date_end=today - timedelta(days=1))
        delivery = self._delivery()
        self.assertFalse(self._scan(delivery, stamp_name='KANASSUR')['stamp_read']['proves'],
                         "mandat échu")
        agent.write({'date_end': False, 'date_start': today + timedelta(days=1)})
        self.assertFalse(self._scan(delivery, stamp_name='KANASSUR')['stamp_read']['proves'],
                         "mandat pas encore commencé")
        agent.write({'date_start': today})
        self.assertTrue(self._scan(delivery, stamp_name='KANASSUR')['stamp_read']['proves'])
        agent.active = False
        self.assertFalse(self._scan(delivery, stamp_name='KANASSUR')['stamp_read']['proves'],
                         "mandataire archivé")

    def test_reconnaitre_ajoute_le_fournisseur_au_mandataire(self):
        agent = self._agent(supplier_ids=[(6, 0, self.supplier_other.ids)])
        delivery = self._delivery()
        self._confirm_with(delivery, 'KANASSUR', reason="Courtier habituel, vérifié au téléphone.")
        self.assertTrue(delivery.stamp_name_unknown)
        delivery.with_user(self.sec_manager).action_learn_stamp_name()
        self.assertIn(self.supplier_sp, agent.supplier_ids)
        self.assertFalse(self.supplier_sp.secretariat_stamp_names,
                         "pas sur la fiche : le cachet n'habiliterait que ce fournisseur")
        delivery.invalidate_recordset(['stamp_name_unknown'])
        self.assertFalse(delivery.stamp_name_unknown)

    def test_nom_de_cachet_d_un_mandataire_refuse_sur_une_fiche(self):
        self._agent()
        with self.assertRaisesRegex(ValidationError, "cachet du mandataire"):
            self.supplier_sp.sudo().secretariat_stamp_names = "Kanassur"

    def test_mandataire_deja_sur_une_fiche_refuse(self):
        self.supplier_sp.sudo().secretariat_stamp_names = "KANASSUR"
        with self.assertRaisesRegex(ValidationError, "Retirez-le d'abord"):
            self._agent()

    def test_mandataire_en_double_refuse(self):
        self._agent()
        with self.assertRaisesRegex(ValidationError, "déjà déclaré"):
            self._agent(name='Kanassur', supplier_ids=[(6, 0, self.supplier_other.ids)])

    def test_mandataire_controles(self):
        with self.assertRaisesRegex(ValidationError, "nom d'ICP"):
            self._agent(name='IVORY COCOA PRODUCTS')

    def test_mandat_dates_incoherentes(self):
        with self.assertRaisesRegex(ValidationError, "précède"):
            self._agent(date_start=fields.Date.today(),
                        date_end=fields.Date.today() - timedelta(days=1))

    def test_droits(self):
        agent = self._agent()
        self.assertEqual(agent.with_user(self.sec_sp).name, 'KANASSUR', "lu par la secrétaire")
        with self.assertRaises(AccessError):
            agent.with_user(self.sec_sp).write({'name': 'AUTRE'})
