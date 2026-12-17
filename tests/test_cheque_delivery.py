# -*- coding: utf-8 -*-
"""Remise des chèques par les secrétariats (17.0.4.0.0).

Ce que ces tests verrouillent :

* la destination proposée d'après le fournisseur (ou son entreprise, ou la
  destination par défaut), modifiable ;
* la fiche de remise naît à l'émission (impression), suit le chèque (annulé,
  remis au brouillon, réémis, réadressé) et ne se crée/modifie/supprime
  jamais à la main ;
* chaque secrétaire ne voit et ne remet que les chèques de SES destinations ;
* la décharge est exigée quand le suivi est obligatoire, facultative sinon ;
  elle rejoint aussi la demande de paiement ;
* le comptable change la destination après validation, pas un simple
  utilisateur ; plus personne une fois le chèque remis ;
* niveaux d'alerte, recherche, relances quotidiennes, chèque annulé après
  remise, annulation d'une remise par le responsable ;
* tableau de bord et décharge PDF.
"""
import base64
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.ivorycocoa_secretariat.wizards import secretariat_cheque_wizards as cheque_wizards

PDF = base64.b64encode(b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n")


class ChequeDeliveryCommon(TransactionCase):
    """Mise en place partagée (sans test) : destinations, secrétaires,
    chèques. Reprise par les tests de l'application mobile et de l'IA."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.workflow = env.ref('payment_request_validation.default_payment_workflow')
        cls.bank = env['res.bank'].create({
            'name': 'Banque Remise Test', 'bank_acronym': 'BRT',
            'auto_numbering_enabled': False, 'numbering_policy': 'sequential',
            'min_check_number': 1, 'max_check_number': 999999,
            'check_number_length': 7,
        })

        def user(login, *groups):
            return env['res.users'].create({
                'name': login.replace('_', ' ').title(), 'login': login,
                'email': '%s@test.ci' % login,
                'groups_id': [(6, 0, [env.ref(g).id for g in groups])],
            })

        cls.sec_sp = user('sec_san_pedro', 'ivorycocoa_secretariat.group_secretariat_user')
        cls.sec_abj = user('sec_abidjan', 'ivorycocoa_secretariat.group_secretariat_user')
        cls.sec_manager = user('resp_secretariat',
                               'ivorycocoa_secretariat.group_secretariat_manager')
        cls.accountant = user('comptable_remise',
                              'payment_request_validation.group_payment_requestor')
        cls.payment_user = user('simple_paiement',
                                'payment_request_validation.group_payment_user')

        cls.supplier_sp = env['res.partner'].create(
            {'name': 'COOPERATIVE SAN PEDRO TEST', 'is_company': True})
        cls.supplier_sp_contact = env['res.partner'].create(
            {'name': 'Gérant coopérative', 'parent_id': cls.supplier_sp.id})
        cls.supplier_other = env['res.partner'].create({'name': 'FOURNISSEUR LIBRE TEST'})

        Destination = env['secretariat.cheque.destination']
        # Les destinations d'une base existante ne doivent pas interférer.
        Destination.search([]).write({'is_default': False})
        cls.dest_sp = Destination.create({
            'name': 'Secrétariat San Pedro (test)',
            'user_ids': [(6, 0, cls.sec_sp.ids)],
            'partner_ids': [(6, 0, cls.supplier_sp.ids)],
            'alert_days': 3, 'critical_days': 7,
        })
        cls.dest_abj = Destination.create({
            'name': 'Secrétariat Abidjan (test)',
            'user_ids': [(6, 0, cls.sec_abj.ids)],
            'tracking_required': False,
        })
        cls.next_number = 7100000

    # ------------------------------------------------------------------
    # Outils
    # ------------------------------------------------------------------
    def _check(self, partner=None, validated=True, **extra):
        request = self.env['payment.request'].sudo().create({
            'subject': 'Remise test', 'bank_id': self.bank.id,
            'workflow_id': self.workflow.id, 'requestor_id': self.env.user.id,
        })
        type(self).next_number += 1
        vals = {
            'payment_request_id': request.id,
            'beneficiary': (partner or self.supplier_sp).name,
            'partner_id': (partner or self.supplier_sp).id,
            'amount': 1_250_000.0,
            'number_generation_method': 'manual',
            'check_number': '%07d' % self.next_number,
        }
        vals.update(extra)
        check = self.env['payment.request.check'].sudo().create(vals)
        if validated:
            request.write({'state': 'validated'})
        return check

    def _print(self, check, days_ago=0):
        check.sudo().write({
            'state': 'printed',
            'printed_date': fields.Datetime.now() - timedelta(days=days_ago),
        })
        return check.secretariat_delivery_ids

    def _confirm(self, deliveries, user, with_file=True, **kw):
        wizard_action = deliveries.with_user(user).action_open_confirm_wizard()
        wizard = self.env[wizard_action['res_model']].with_user(user).browse(
            wizard_action['res_id'])
        vals = {'recipient_name': kw.get('recipient', 'Jean KOUASSI'),
                'recipient_id_number': 'CI0012345'}
        if 'date' in kw:
            vals['delivered_date'] = kw['date']
        if with_file:
            attachment = self.env['ir.attachment'].with_user(user).create({
                'name': 'decharge.pdf', 'datas': PDF,
                'res_model': wizard._name, 'res_id': wizard.id,
            })
            vals['attachment_ids'] = [(6, 0, attachment.ids)]
        wizard.write(vals)
        return wizard.action_confirm()



@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestChequeDelivery(ChequeDeliveryCommon):

    # ------------------------------------------------------------------
    # Destination proposée
    # ------------------------------------------------------------------
    def test_destination_proposee_par_fournisseur(self):
        self.assertEqual(self._check(validated=False).secretariat_destination_id,
                         self.dest_sp)
        contact = self._check(self.supplier_sp_contact, validated=False)
        self.assertEqual(contact.secretariat_destination_id, self.dest_sp,
                         "Un contact hérite de la destination de son entreprise.")
        self.assertFalse(self._check(self.supplier_other, validated=False)
                         .secretariat_destination_id)
        self.dest_abj.is_default = True
        self.assertEqual(self._check(self.supplier_other, validated=False)
                         .secretariat_destination_id, self.dest_abj)
        forced = self._check(validated=False,
                             secretariat_destination_id=self.dest_abj.id)
        self.assertEqual(forced.secretariat_destination_id, self.dest_abj,
                         "Le choix du comptable prime sur la proposition.")

    def test_contraintes_destination(self):
        with self.assertRaises(ValidationError):
            self.dest_abj.partner_ids = [(4, self.supplier_sp.id)]
        self.dest_sp.is_default = True
        with self.assertRaises(ValidationError):
            self.dest_abj.is_default = True
        with self.assertRaises(ValidationError):
            self.dest_sp.write({'alert_days': 10, 'critical_days': 5})

    # ------------------------------------------------------------------
    # Naissance et vie de la fiche de remise
    # ------------------------------------------------------------------
    def test_fiche_creee_a_l_impression(self):
        check = self._check()
        self.assertFalse(check.secretariat_delivery_ids, "Pas avant l'émission.")
        delivery = self._print(check)
        self.assertEqual(len(delivery), 1)
        self.assertEqual(delivery.state, 'to_deliver')
        self.assertEqual(delivery.destination_id, self.dest_sp)
        self.assertEqual(delivery.check_number, check.check_number)
        self.assertEqual(delivery.emission_date, check.issue_date)
        self.assertEqual(check.secretariat_delivery_state, 'to_deliver')
        # Réimpression : toujours une seule fiche.
        self._print(check)
        self.assertEqual(len(check.secretariat_delivery_ids), 1)

    def test_sans_destination_pas_de_fiche(self):
        check = self._check(self.supplier_other)
        self._print(check)
        self.assertFalse(check.secretariat_delivery_ids)
        self.assertEqual(check.secretariat_delivery_state, 'none')

    def test_annulation_puis_reemission(self):
        check = self._check()
        delivery = self._print(check)
        check.sudo().write({'state': 'draft'})
        self.assertEqual(delivery.state, 'cancelled')
        self.assertTrue(delivery.auto_cancelled)
        self._print(check)
        self.assertEqual(delivery.state, 'to_deliver',
                         "Réémis : la même fiche redevient à remettre.")
        check.sudo().write({'state': 'cancelled'})
        self.assertEqual(delivery.state, 'cancelled')
        self.assertIn('annulé', delivery.cancel_reason)

    def test_fiche_jamais_a_la_main(self):
        delivery = self._print(self._check())
        Delivery = self.env['secretariat.cheque.delivery']
        with self.assertRaises(UserError):
            Delivery.with_user(self.sec_manager).create({
                'check_id': delivery.check_id.id, 'destination_id': self.dest_sp.id})
        with self.assertRaises(UserError):
            delivery.with_user(self.sec_sp).write({'state': 'delivered'})
        with self.assertRaises(UserError):
            delivery.sudo().unlink()
        delivery.with_user(self.sec_sp).write({'note': 'Bénéficiaire prévenu'})
        self.assertEqual(delivery.note, 'Bénéficiaire prévenu')

    # ------------------------------------------------------------------
    # Qui voit quoi
    # ------------------------------------------------------------------
    def test_visibilite_par_destination(self):
        d_sp = self._print(self._check())
        d_abj = self._print(self._check(secretariat_destination_id=self.dest_abj.id))
        Delivery = self.env['secretariat.cheque.delivery']
        ids = (d_sp | d_abj).ids
        self.assertEqual(Delivery.with_user(self.sec_sp).search([('id', 'in', ids)]), d_sp)
        self.assertEqual(Delivery.with_user(self.sec_abj).search([('id', 'in', ids)]), d_abj)
        self.assertEqual(Delivery.with_user(self.sec_manager).search([('id', 'in', ids)]),
                         d_sp | d_abj)
        self.assertEqual(Delivery.with_user(self.accountant).search([('id', 'in', ids)]),
                         d_sp | d_abj)
        with self.assertRaises(AccessError):
            d_abj.with_user(self.sec_sp).read(['amount'])
        with self.assertRaises(AccessError):
            d_sp.with_user(self.accountant).write({'note': 'x'})

    def test_secretaire_ne_remet_pas_un_cheque_d_une_autre_destination(self):
        delivery = self._print(self._check())
        with self.assertRaises(AccessError):
            delivery.with_user(self.sec_abj).action_acknowledge_receipt()

    # ------------------------------------------------------------------
    # Changement de destination
    # ------------------------------------------------------------------
    def test_comptable_readresse_apres_validation(self):
        check = self._check()
        delivery = self._print(check)
        check.with_user(self.accountant).write(
            {'secretariat_destination_id': self.dest_abj.id})
        self.assertEqual(check.secretariat_destination_id, self.dest_abj)
        self.assertEqual(delivery.destination_id, self.dest_abj)
        with self.assertRaises(AccessError):
            check.with_user(self.payment_user).write(
                {'secretariat_destination_id': self.dest_sp.id})
        # Les autres champs restent verrouillés par le module Paiements.
        with self.assertRaises(UserError):
            check.with_user(self.accountant).write({'amount': 1.0})
        # Destination retirée : la fiche devient sans objet.
        check.with_user(self.accountant).write({'secretariat_destination_id': False})
        self.assertEqual(delivery.state, 'cancelled')

    def test_assistant_destination(self):
        check = self._check(self.supplier_other)
        action = check.with_user(self.accountant).action_secretariat_set_destination()
        wizard = self.env[action['res_model']].with_user(self.accountant).browse(
            action['res_id'])
        wizard.apply_all_id = self.dest_abj
        wizard._onchange_apply_all()
        wizard.action_apply()
        self.assertEqual(check.secretariat_destination_id, self.dest_abj)

    # ------------------------------------------------------------------
    # Chèques cochés (17.0.4.6.0)
    # ------------------------------------------------------------------
    def _wizard(self, action, user):
        return self.env[action['res_model']].with_user(user).browse(action['res_id'])

    def test_cocher_dans_la_liste_puis_affecter(self):
        """Liste « Chèques à affecter » : les chèques cochés (bouton d'en-tête)
        reçoivent la même destination, demande validée ou non."""
        first = self._check(self.supplier_other)
        second = self._check(self.supplier_other, validated=False)
        self._print(first)
        checks = (first | second).with_user(self.accountant)
        wizard = self._wizard(checks.action_secretariat_set_destination(), self.accountant)
        self.assertEqual(wizard.line_ids.check_id, first | second)
        self.assertFalse(wizard.pick_lines, "Sélection faite dans la liste : pas de cases")
        wizard.apply_all_id = self.dest_abj
        wizard._onchange_apply_all()
        wizard.action_apply()
        self.assertEqual((first | second).secretariat_destination_id, self.dest_abj)
        self.assertEqual(first.secretariat_delivery_ids.state, 'to_deliver')

    def test_ecran_cheques_a_affecter(self):
        """Menu, liste et bouton d'en-tête visibles du comptable."""
        menu = self.env.ref('ivorycocoa_secretariat.menu_payment_check_assign_destination')
        self.assertIn(self.env.ref('payment_request_validation.group_payment_requestor'),
                      menu.groups_id)
        action = self.env.ref('ivorycocoa_secretariat.action_payment_check_assign_destination')
        view = self.env.ref('ivorycocoa_secretariat.payment_request_check_tree_assign_destination')
        Check = self.env['payment.request.check'].with_user(self.accountant)
        arch = Check.get_views([(view.id, 'list')])['views']['list']['arch']
        self.assertIn('action_secretariat_set_destination', arch)
        self.assertIn('secretariat_without_destination', action.context)
        # Liste générale des chèques : le même bouton d'en-tête.
        arch = Check.get_views([(False, 'list')])['views']['list']['arch']
        self.assertIn('Affecter à une destination', arch)
        # Sans rôle comptable : ni menu, ni bouton.
        arch = Check.with_user(self.payment_user).get_views(
            [(False, 'list')])['views']['list']['arch']
        self.assertNotIn('Affecter à une destination', arch)

    def test_cocher_les_lignes_d_une_demande(self):
        """Assistant d'une demande : « Même destination pour tous » ne
        remplit que les lignes cochées ; aucune cochée : toutes."""
        check_a = self._check(self.supplier_other, validated=False)
        request = check_a.payment_request_id
        Check = self.env['payment.request.check'].sudo()
        check_b, check_c = [Check.create({
            'payment_request_id': request.id,
            'beneficiary': self.supplier_other.name,
            'partner_id': self.supplier_other.id,
            'amount': 500_000.0,
            'number_generation_method': 'manual',
            'check_number': '%07d' % (self.next_number + 500 + i),
        }) for i in (1, 2)]
        request.write({'state': 'validated'})
        wizard = self._wizard(
            request.with_user(self.accountant).action_secretariat_cheque_destinations(),
            self.accountant)
        self.assertTrue(wizard.pick_lines)
        line = {l.check_id: l for l in wizard.line_ids}
        line[check_a].selected = True
        line[check_b].selected = True
        wizard.apply_all_id = self.dest_sp
        wizard._onchange_apply_all()
        self.assertFalse(line[check_c].destination_id)
        (line[check_a] | line[check_b]).selected = False
        line[check_c].selected = True
        wizard.apply_all_id = self.dest_abj
        wizard._onchange_apply_all()
        wizard.action_apply()
        self.assertEqual(check_a.secretariat_destination_id, self.dest_sp)
        self.assertEqual(check_b.secretariat_destination_id, self.dest_sp)
        self.assertEqual(check_c.secretariat_destination_id, self.dest_abj)

        # Aucune case cochée : toutes les lignes modifiables.
        wizard = self._wizard(
            request.with_user(self.accountant).action_secretariat_cheque_destinations(),
            self.accountant)
        wizard.apply_all_id = self.dest_abj
        wizard._onchange_apply_all()
        self.assertEqual(wizard.line_ids.destination_id, self.dest_abj)

    def test_cheque_remis_non_modifiable_meme_coche(self):
        check = self._check()
        self._confirm(self._print(check), self.sec_sp)
        other = self._check(self.supplier_other)
        wizard = self._wizard(
            (check | other).with_user(self.accountant).action_secretariat_set_destination(),
            self.accountant)
        wizard.apply_all_id = self.dest_abj
        wizard._onchange_apply_all()
        wizard.action_apply()
        self.assertEqual(check.secretariat_destination_id, self.dest_sp)
        self.assertEqual(other.secretariat_destination_id, self.dest_abj)

    def test_trop_de_cheques_coches(self):
        checks = self._check(self.supplier_other) | self._check(self.supplier_other)
        with patch.object(cheque_wizards, 'MAX_CHECKS', 1), \
                self.assertRaisesRegex(UserError, 'trop'):
            checks.with_user(self.accountant).action_secretariat_set_destination()

    def test_rattacher_les_cheques_existants(self):
        check = self._check(self.supplier_other)
        self._print(check)
        self.dest_abj.partner_ids = [(4, self.supplier_other.id)]
        action = self.dest_abj.with_user(self.sec_manager).action_find_existing_cheques()
        wizard = self.env[action['res_model']].with_user(self.sec_manager).browse(
            action['res_id'])
        self.assertIn(check, wizard.line_ids.check_id)
        wizard.action_apply()
        self.assertEqual(check.secretariat_destination_id, self.dest_abj)
        self.assertEqual(check.secretariat_delivery_ids.state, 'to_deliver')

    # ------------------------------------------------------------------
    # Remise
    # ------------------------------------------------------------------
    def test_decharge_obligatoire(self):
        delivery = self._print(self._check())
        with self.assertRaisesRegex(UserError, 'obligatoire'):
            self._confirm(delivery, self.sec_sp, with_file=False)
        self.assertEqual(delivery.state, 'to_deliver')

    def test_remise_avec_decharge(self):
        check = self._check()
        delivery = self._print(check)
        delivery.with_user(self.sec_sp).action_acknowledge_receipt()
        self.assertTrue(delivery.received_date)
        self._confirm(delivery, self.sec_sp)
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.delivered_by_id, self.sec_sp)
        self.assertEqual(delivery.recipient_name, 'Jean KOUASSI')
        self.assertEqual(delivery.discharge_count, 1)
        self.assertIn(check.check_number, delivery.discharge_attachment_ids.name)
        self.assertEqual(check.secretariat_delivery_state, 'delivered')
        self.assertTrue(check.secretariat_has_discharge)
        request_files = self.env['ir.attachment'].search([
            ('res_model', '=', 'payment.request'),
            ('res_id', '=', check.payment_request_id.id)])
        self.assertTrue(request_files, "La décharge rejoint la demande de paiement.")
        # La secrétaire peut la consulter.
        action = delivery.with_user(self.sec_sp).action_view_discharge()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        # Plus de changement de destination une fois remis.
        with self.assertRaises(UserError):
            check.with_user(self.accountant).write(
                {'secretariat_destination_id': self.dest_abj.id})
        with self.assertRaises(UserError):
            self._confirm(delivery, self.sec_sp)

    def test_une_decharge_pour_plusieurs_cheques(self):
        deliveries = self._print(self._check()) | self._print(self._check())
        self._confirm(deliveries, self.sec_sp)
        self.assertEqual(set(deliveries.mapped('state')), {'delivered'})
        self.assertEqual(len(deliveries.discharge_attachment_ids), 2,
                         "Chaque fiche a sa copie de la décharge.")

    def test_dates_de_remise_controlees(self):
        delivery = self._print(self._check())
        with self.assertRaisesRegex(UserError, 'futur'):
            self._confirm(delivery, self.sec_sp,
                          date=fields.Date.today() + timedelta(days=1))
        with self.assertRaisesRegex(UserError, 'antérieure'):
            self._confirm(delivery, self.sec_sp,
                          date=fields.Date.today() - timedelta(days=5))

    def test_suivi_facultatif(self):
        delivery = self._print(self._check(secretariat_destination_id=self.dest_abj.id),
                               days_ago=30)
        self.assertEqual(delivery.alert_level, 'none', "Aucune relance.")
        self._confirm(delivery, self.sec_abj, with_file=False)
        self.assertEqual(delivery.state, 'delivered')
        self.assertFalse(delivery.has_discharge)

    def test_annuler_une_remise(self):
        delivery = self._print(self._check())
        self._confirm(delivery, self.sec_sp)
        with self.assertRaises(AccessError):
            delivery.with_user(self.sec_sp)._reset_to_deliver('Erreur de saisie')
        with self.assertRaises(UserError):
            delivery.with_user(self.sec_manager)._reset_to_deliver('?')
        delivery.with_user(self.sec_manager)._reset_to_deliver('Erreur de chèque')
        self.assertEqual(delivery.state, 'to_deliver')
        self.assertFalse(delivery.discharge_attachment_ids)
        self.assertEqual(delivery.reset_count, 1)

    def test_cheque_annule_apres_remise(self):
        check = self._check()
        delivery = self._print(check)
        self._confirm(delivery, self.sec_sp)
        check.sudo().write({'state': 'cancelled'})
        self.assertEqual(delivery.state, 'delivered', "La remise reste un fait.")
        self.assertTrue(delivery.cancelled_after_delivery)
        self.assertIn(delivery, self.env['secretariat.cheque.delivery'].search(
            [('cancelled_after_delivery', '=', True)]))
        anomaly = self.env.ref('ivorycocoa_secretariat.mail_activity_cheque_anomaly')
        self.assertTrue(delivery.activity_ids.filtered(
            lambda a: a.activity_type_id == anomaly))
        with self.assertRaises(UserError):
            check.sudo().unlink()

    # ------------------------------------------------------------------
    # Alertes et relances
    # ------------------------------------------------------------------
    def test_niveaux_d_alerte_et_recherche(self):
        fresh = self._print(self._check())
        late = self._print(self._check(), days_ago=4)
        critical = self._print(self._check(), days_ago=10)
        self.assertEqual((fresh.alert_level, late.alert_level, critical.alert_level),
                         ('ok', 'alert', 'critical'))
        self.assertEqual(critical.age_days, 10)
        Delivery = self.env['secretariat.cheque.delivery']
        mine = (fresh | late | critical).ids
        self.assertEqual(Delivery.search([('id', 'in', mine),
                                          ('alert_level', '=', 'critical')]), critical)
        self.assertEqual(Delivery.search([('id', 'in', mine),
                                          ('alert_level', 'in', ('alert', 'critical'))]),
                         late | critical)
        self.assertEqual(Delivery.search([('id', 'in', mine),
                                          ('alert_level', '=', 'ok')]), fresh)

    def test_relance_quotidienne(self):
        critical = self._print(self._check(), days_ago=10)
        activity_type = self.env.ref('ivorycocoa_secretariat.mail_activity_cheque_to_deliver')
        messages_before = len(self.dest_sp.message_ids)
        Delivery = self.env['secretariat.cheque.delivery']
        Delivery._cron_send_alerts()
        activities = critical.activity_ids.filtered(lambda a: a.activity_type_id == activity_type)
        self.assertEqual(activities.user_id, self.sec_sp)
        self.assertEqual(len(self.dest_sp.message_ids), messages_before + 1)
        self.assertIn(critical.check_number, self.dest_sp.message_ids[0].body)
        # Rejoué le même jour : ni doublon d'activité, ni second message.
        Delivery._cron_send_alerts()
        self.assertEqual(len(critical.activity_ids.filtered(
            lambda a: a.activity_type_id == activity_type)), 1)
        self.assertEqual(len(self.dest_sp.message_ids), messages_before + 1)
        # Remis : l'activité disparaît.
        self._confirm(critical, self.sec_sp)
        self.assertFalse(critical.activity_ids.filtered(
            lambda a: a.activity_type_id == activity_type))

    # ------------------------------------------------------------------
    # Tableau de bord et décharge PDF
    # ------------------------------------------------------------------
    def test_tableau_de_bord_secretaire(self):
        self._print(self._check(), days_ago=10)
        self._print(self._check())
        self._print(self._check(secretariat_destination_id=self.dest_abj.id))
        data = self.env['secretariat.cheque.dashboard'].with_user(
            self.sec_sp).get_dashboard_data()
        self.assertEqual([d['id'] for d in data['destinations']], self.dest_sp.ids)
        self.assertEqual(data['kpi']['pending_count'], 2)
        self.assertEqual(data['kpi']['critical_count'], 1)
        self.assertEqual(len(data['overdue']), 1)
        self.assertEqual(data['by_beneficiary'][0]['count'], 2)
        # Une secrétaire ne peut pas viser une autre destination.
        other = self.env['secretariat.cheque.dashboard'].with_user(
            self.sec_sp).get_dashboard_data(self.dest_abj.id)
        self.assertEqual(other['kpi']['pending_count'], 2)
        section = self.env['secretariat.dashboard.cheque'].with_user(
            self.sec_sp).get_section_data(None, None, None, None)
        self.assertEqual(section['pending_count'], 2)

    def test_decharge_pdf(self):
        deliveries = self._print(self._check()) | self._print(self._check())
        html, _type = self.env['ir.actions.report'].with_user(self.sec_sp)._render_qweb_html(
            'ivorycocoa_secretariat.report_cheque_discharge', deliveries.ids)
        html = html.decode()
        self.assertIn('DÉCHARGE DE REMISE DE CHÈQUES', html)
        for delivery in deliveries:
            self.assertIn(delivery.check_number, html)
