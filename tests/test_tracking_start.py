# -*- coding: utf-8 -*-
"""Date de début du suivi d'une destination (17.0.4.9.0).

Le Responsable dit à partir de quelle date d'émission la secrétaire suit les
chèques dans Odoo. Les chèques émis avant sont rangés « avant le suivi » :
hors du guichet, des compteurs et des relances, sans être perdus.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from .test_cheque_delivery import ChequeDeliveryCommon


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestTrackingStart(ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.dest_sp)
        cls.Desk = cls.env['secretariat.cheque.desk']
        cls.payment_manager = cls.env['res.users'].with_context(
            no_reset_password=True).create({
                'name': 'Admin paiements', 'login': 'admin_paiements_suivi',
                'groups_id': [(6, 0, [
                    cls.env.ref('base.group_user').id,
                    cls.env.ref('payment_request_validation.group_payment_manager').id])],
            })

    def _start(self, days_ago, user=None, destination=None):
        destination = destination or self.dest_sp
        value = self.today - timedelta(days=days_ago) if days_ago is not None else False
        destination.with_user(user or self.sec_manager).write(
            {'tracking_start_date': value})

    def _overview(self):
        return self.Desk.with_user(self.sec_sp).desk_overview()['destinations'][0]

    # ------------------------------------------------------------------
    def test_les_anciens_sortent_du_suivi(self):
        old = self._print(self._check(), days_ago=10)
        recent = self._print(self._check(), days_ago=2)
        same_day = self._print(self._check(), days_ago=5)
        self.assertEqual(self._overview()['to_deliver'], 3)
        self._start(5)
        self.assertEqual(old.state, 'untracked')
        self.assertEqual(recent.state, 'to_deliver')
        self.assertEqual(same_day.state, 'to_deliver', "La date elle-même est suivie.")
        self.assertEqual(old.alert_level, 'none')
        self.assertEqual(old.check_id.secretariat_delivery_state, 'untracked')
        # Guichet, compteurs, tableau de bord : seuls les chèques suivis.
        overview = self._overview()
        self.assertEqual((overview['to_deliver'], overview['critical']), (2, 0))
        found = self.Desk.with_user(self.sec_sp).desk_search()
        self.assertEqual({i['id'] for i in found['items']}, set((recent | same_day).ids))
        board = self.env['secretariat.cheque.dashboard'].with_user(
            self.sec_sp).get_dashboard_data()
        self.assertEqual(board['kpi']['pending_count'], 2)
        self.assertEqual(self.dest_sp.untracked_count, 1)
        self.assertEqual(self.dest_sp.pending_count, 2)
        # La secrétaire ne peut pas le remettre.
        with self.assertRaises(UserError):
            self._confirm(old, self.sec_sp)

    def test_pas_de_relance_pour_les_anciens(self):
        old = self._print(self._check(), days_ago=10)
        self._start(5)
        before = len(self.dest_sp.message_ids)
        self.env['secretariat.cheque.delivery']._cron_send_alerts()
        self.assertFalse(old.activity_ids)
        self.assertEqual(len(self.dest_sp.message_ids), before,
                         "Aucun récapitulatif : plus rien n'est en retard.")

    def test_date_reculee_ou_effacee(self):
        old = self._print(self._check(), days_ago=10)
        self._start(5)
        self.assertEqual(old.state, 'untracked')
        self._start(12)
        self.assertEqual(old.state, 'to_deliver')
        self._start(5)
        self.assertEqual(old.state, 'untracked')
        self._start(None)
        self.assertEqual(old.state, 'to_deliver')
        self.assertEqual(self.dest_sp.untracked_count, 0)

    def test_remis_et_sans_objet_jamais_touches(self):
        delivered = self._print(self._check(), days_ago=10)
        self._confirm(delivered, self.sec_sp)
        cancelled = self._print(self._check(), days_ago=10)
        cancelled.check_id.sudo().write({'state': 'cancelled'})
        self.assertEqual(cancelled.state, 'cancelled')
        self._start(5)
        self.assertEqual(delivered.state, 'delivered')
        self.assertEqual(cancelled.state, 'cancelled')
        self._start(None)
        self.assertEqual(cancelled.state, 'cancelled')

    def test_cheque_ancien_emis_apres_la_date_fixee(self):
        """La date est déjà fixée quand la fiche naît ou change de destination."""
        self._start(5)
        late = self._print(self._check(), days_ago=10)
        self.assertEqual(late.state, 'untracked')
        fresh = self._print(self._check())
        self.assertEqual(fresh.state, 'to_deliver')
        # Réadressé vers une destination sans date : il redevient à remettre.
        late.check_id.with_user(self.accountant).write(
            {'secretariat_destination_id': self.dest_abj.id})
        self.assertEqual(late.destination_id, self.dest_abj)
        self.assertEqual(late.state, 'to_deliver')
        # Et inversement.
        late.check_id.with_user(self.accountant).write(
            {'secretariat_destination_id': self.dest_sp.id})
        self.assertEqual(late.state, 'untracked')
        # Annulé pendant qu'il est « avant le suivi » : sans objet.
        late.check_id.sudo().write({'state': 'cancelled'})
        self.assertEqual(late.state, 'cancelled')

    def test_qui_fixe_la_date(self):
        for user in (self.sec_sp, self.payment_manager):
            with self.assertRaises(AccessError):
                self.dest_sp.with_user(user).write(
                    {'tracking_start_date': self.today})
        self.assertFalse(self.dest_sp.tracking_start_date)
        # L'administrateur des paiements garde ses autres réglages.
        self.dest_sp.with_user(self.payment_manager).write({'alert_days': 4})
        self._start(5)
        # Réécrire la même date n'est pas la changer.
        self.dest_sp.with_user(self.payment_manager).write(
            {'tracking_start_date': self.today - timedelta(days=5), 'alert_days': 3})
        system = self.env.ref('base.user_admin')
        self.dest_sp.with_user(system).write({'tracking_start_date': False})
        self.assertFalse(self.dest_sp.tracking_start_date)

    def test_le_responsable_reprend_un_cheque(self):
        old = self._print(self._check(), days_ago=10)
        self._start(5)
        with self.assertRaises(AccessError):
            old.with_user(self.sec_sp).action_force_tracking()
        old.with_user(self.sec_manager).action_force_tracking()
        self.assertEqual(old.state, 'to_deliver')
        self.assertTrue(old.tracking_forced)
        # La date ne le concerne plus, même réappliquée.
        self._start(3)
        self.assertEqual(old.state, 'to_deliver')
        self._confirm(old, self.sec_sp)
        self.assertEqual(old.state, 'delivered')
        with self.assertRaises(UserError):
            old.with_user(self.sec_manager).action_force_tracking()

    def test_remise_annulee_reste_suivie(self):
        delivery = self._print(self._check(), days_ago=10)
        self._confirm(delivery, self.sec_sp)
        self._start(5)
        delivery.with_user(self.sec_manager)._reset_to_deliver('Erreur de chèque')
        self.assertEqual(delivery.state, 'to_deliver')
        self._start(4)
        self.assertEqual(delivery.state, 'to_deliver',
                         "Déjà passé par une remise : il reste à remettre.")

    def test_historique_de_la_destination(self):
        self._print(self._check(), days_ago=10)
        self._start(5)
        note = self.dest_sp.message_ids[0].body
        self.assertIn("1 chèque(s) rangé(s)", note)
        self._start(None)
        self.assertIn("1 repris", self.dest_sp.message_ids[0].body)

    def test_liste_tous_les_cheques_sans_les_anciens(self):
        """« Tous les chèques » n'affiche d'abord que les chèques suivis ; le
        lien de la destination montre bien les anciens."""
        old = self._print(self._check(), days_ago=10)
        recent = self._print(self._check())
        self._start(5)
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ivorycocoa_secretariat.action_secretariat_cheque_delivery')
        self.assertIn("'search_default_tracked': 1", action['context'])
        Delivery = self.env['secretariat.cheque.delivery'].with_user(self.sec_sp)
        mine = [('id', 'in', (old | recent).ids)]
        self.assertEqual(Delivery.search(mine + [('state', '!=', 'untracked')]), recent)
        # Elle peut encore retrouver l'ancien (bénéficiaire qui se présente tard).
        self.assertEqual(Delivery.search(mine + [('state', '=', 'untracked')]), old)
        untracked = self.dest_sp.with_user(self.sec_manager).action_view_untracked()
        self.assertFalse(untracked['context'], "Pas de filtre par défaut qui les cacherait.")
        self.assertEqual(self.env['secretariat.cheque.delivery'].search(
            untracked['domain']), old)
