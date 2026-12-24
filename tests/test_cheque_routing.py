# -*- coding: utf-8 -*-
"""Affectation des chèques à une destination (17.0.4.18.0).

Ce que ces tests verrouillent :

* l'ordre et la force des suggestions (rattachement, historique, même
  demande, défaut) ; un chèque ne se suggère pas lui-même ;
* rien n'est préaffecté en base à l'ouverture ;
* un chèque changé entre-temps, remis ou d'une destination archivée est
  laissé de côté avec sa raison, les autres passent ;
* l'annulation rétablit l'état précédent ;
* « retenir pour ce fournisseur » : droits, déplacement, cas partagé ;
* remplissage dès la saisie : seules les suggestions sûres, le choix du
  comptable (même vide) prime, la destination suit le fournisseur ;
* accès : simple utilisateur, secrétaire, Responsable, autre société.
"""
from odoo.exceptions import AccessError
from odoo.tests.common import Form, tagged

from .test_cheque_delivery import ChequeDeliveryCommon


@tagged('post_install', '-at_install', 'secretariat_cheque', 'secretariat_routing')
class TestChequeRouting(ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.supplier_new = cls.env['res.partner'].create({'name': 'FOURNISSEUR NEUF TEST'})

    def _routing(self, user=None):
        return self.env['secretariat.cheque.routing'].with_user(user or self.accountant)

    def _row(self, check, user=None):
        return self._routing(user).load(check.ids)['rows'][0]

    def _apply(self, check, target, user=None, seen=None, **kw):
        seen = check.secretariat_destination_id.id if seen is None else seen
        return self._routing(user).apply(
            [{'id': check.id, 'from': seen, 'to': target.id if target else False}], **kw)

    # ------------------------------------------------------------------
    # Suggestions
    # ------------------------------------------------------------------
    def test_fournisseur_rattache(self):
        check = self._check(secretariat_destination_id=False)
        row = self._row(check)
        self.assertEqual(row['suggestion']['id'], self.dest_sp.id)
        self.assertEqual(row['suggestion']['level'], 'sure')
        self.assertFalse(check.secretariat_destination_id, "Ouvrir n'écrit rien.")

    def test_historique(self):
        check = self._check(self.supplier_new)
        self.assertFalse(self._row(check)['suggestion'])
        self._check(self.supplier_new, secretariat_destination_id=self.dest_abj.id)
        self.assertEqual(self._row(check)['suggestion']['level'], 'likely')
        self._check(self.supplier_new, secretariat_destination_id=self.dest_abj.id)
        suggestion = self._row(check)['suggestion']
        self.assertEqual((suggestion['id'], suggestion['level']), (self.dest_abj.id, 'sure'))
        # Partagé entre deux secrétariats : on ne devine pas.
        self._check(self.supplier_new, secretariat_destination_id=self.dest_sp.id)
        self.assertFalse(self._row(check)['suggestion'])

    def test_historique_suit_le_changement(self):
        """Seuls les derniers chèques comptent."""
        for _i in range(5):
            self._check(self.supplier_new, secretariat_destination_id=self.dest_sp.id)
        for _i in range(10):
            self._check(self.supplier_new, secretariat_destination_id=self.dest_abj.id)
        suggestion = self._row(self._check(self.supplier_new))['suggestion']
        self.assertEqual((suggestion['id'], suggestion['level']), (self.dest_abj.id, 'sure'))

    def test_un_cheque_ne_se_suggere_pas_lui_meme(self):
        check = self._check(self.supplier_new, secretariat_destination_id=self.dest_abj.id)
        self.assertFalse(self._row(check)['suggestion'])

    def test_cheque_annule_ne_compte_pas(self):
        past = self._check(self.supplier_new, secretariat_destination_id=self.dest_abj.id)
        past.write({'state': 'cancelled'})
        self.assertFalse(self._row(self._check(self.supplier_new))['suggestion'])

    def test_meme_demande_puis_defaut(self):
        check = self._check(self.supplier_new, validated=False)
        self.dest_abj.is_default = True
        self.assertEqual(self._row(check)['suggestion']['id'], self.dest_abj.id)
        self.env['payment.request.check'].sudo().create({
            'payment_request_id': check.payment_request_id.id,
            'beneficiary': 'AUTRE', 'partner_id': self.supplier_other.id, 'amount': 5000.0,
            'number_generation_method': 'manual', 'check_number': '7199999',
            'secretariat_destination_id': self.dest_sp.id})
        suggestion = self._row(check)['suggestion']
        self.assertEqual((suggestion['id'], suggestion['level']), (self.dest_sp.id, 'likely'))

    def test_destination_archivee_non_suggeree(self):
        for _i in range(2):
            self._check(self.supplier_new, secretariat_destination_id=self.dest_abj.id)
        self.dest_abj.active = False
        self.assertFalse(self._row(self._check(self.supplier_new))['suggestion'])

    def test_nombre_de_requetes_constant(self):
        def count(checks):
            self.env.flush_all()
            self.env.invalidate_all()
            before = self.env.cr.sql_log_count
            self._routing()._suggest(checks)
            return self.env.cr.sql_log_count - before
        checks = self.env['payment.request.check']
        for _i in range(12):
            checks |= self._check(self.supplier_new)
        self.assertLessEqual(count(checks), count(checks[:2]) + 2)

    def test_accepter_depuis_la_liste(self):
        for _i in range(2):
            self._check(self.supplier_new, secretariat_destination_id=self.dest_abj.id)
        check = self._check(self.supplier_new, secretariat_destination_id=False).with_user(self.accountant)
        self.assertEqual(check.secretariat_suggestion_id, self.dest_abj)
        self.assertTrue(check.secretariat_suggestion_reason)
        check.action_secretariat_accept_suggestion()
        self.assertEqual(check.secretariat_destination_id, self.dest_abj)
        self.assertFalse(check.secretariat_suggestion_id)

    # ------------------------------------------------------------------
    # Application
    # ------------------------------------------------------------------
    def test_ouvrir_appliquer_annuler(self):
        first, second = self._check(self.supplier_other), self._check(self.supplier_other)
        delivery = self._print(second)
        action = (first | second).with_user(self.accountant).action_secretariat_set_destination()
        self.assertEqual(action['tag'], 'secretariat_cheque_routing')
        self.assertEqual(set(action['params']['check_ids']), set((first | second).ids))
        result = self._routing().apply(
            [{'id': c.id, 'from': False, 'to': self.dest_abj.id} for c in first | second])
        self.assertEqual((result['done'], result['skipped']), (2, []))
        self.assertEqual((first | second).secretariat_destination_id, self.dest_abj)
        self.assertEqual(second.secretariat_delivery_ids.state, 'to_deliver')
        self.assertFalse(delivery)
        undone = self._routing().apply(result['undo'])
        self.assertEqual(undone['done'], 2)
        self.assertFalse((first | second).secretariat_destination_id)

    def test_change_entre_temps(self):
        check, other = self._check(self.supplier_other), self._check(self.supplier_other)
        check.write({'secretariat_destination_id': self.dest_sp.id})
        result = self._routing().apply([
            {'id': check.id, 'from': False, 'to': self.dest_abj.id},
            {'id': other.id, 'from': False, 'to': self.dest_abj.id}])
        self.assertEqual(result['done_ids'], other.ids)
        self.assertEqual([s['id'] for s in result['skipped']], check.ids)
        self.assertEqual(check.secretariat_destination_id, self.dest_sp)

    def test_cheque_remis(self):
        check, other = self._check(), self._check()
        self._confirm(self._print(check), self.sec_sp)
        self.assertTrue(self._row(check)['lock'])
        result = self._routing().apply([
            {'id': c.id, 'from': self.dest_sp.id, 'to': self.dest_abj.id}
            for c in check | other])
        self.assertEqual(result['done_ids'], other.ids)
        self.assertIn('remis', result['skipped'][0]['reason'])
        self.assertEqual(check.secretariat_destination_id, self.dest_sp)

    def test_destination_archivee_refusee(self):
        check = self._check(self.supplier_other)
        self.dest_abj.active = False
        result = self._apply(check, self.dest_abj)
        self.assertEqual((result['done'], len(result['skipped'])), (0, 1))

    # ------------------------------------------------------------------
    # Retenir pour le fournisseur
    # ------------------------------------------------------------------
    def test_retenir_deplace_le_fournisseur(self):
        check = self._check()
        result = self._apply(check, self.dest_abj, user=self.sec_manager, remember=True)
        self.assertEqual(result['remembered'], [self.supplier_sp.name])
        self.assertIn(self.supplier_sp, self.dest_abj.partner_ids)
        self.assertNotIn(self.supplier_sp, self.dest_sp.partner_ids)
        self.assertEqual(self._check().secretariat_destination_id, self.dest_abj)

    def test_retenir_fournisseur_partage(self):
        first, second = self._check(self.supplier_new), self._check(self.supplier_new)
        result = self._routing(self.sec_manager).apply([
            {'id': first.id, 'from': False, 'to': self.dest_abj.id},
            {'id': second.id, 'from': False, 'to': self.dest_sp.id}], remember=True)
        self.assertEqual((result['done'], result['remembered']), (2, []))

    def test_retenir_reserve(self):
        self.assertFalse(self._routing().load([])['can_remember'])
        self.assertTrue(self._routing(self.sec_manager).load([])['can_remember'])
        with self.assertRaises(AccessError):
            self._apply(self._check(self.supplier_new), self.dest_abj, remember=True)

    # ------------------------------------------------------------------
    # Accès
    # ------------------------------------------------------------------
    def test_simple_utilisateur(self):
        check = self._check(self.supplier_other)
        self.assertTrue(self._row(check, self.payment_user)['lock'])
        result = self._apply(check, self.dest_abj, user=self.payment_user)
        self.assertEqual((result['done'], len(result['skipped'])), (0, 1))
        self.assertFalse(check.secretariat_destination_id)

    def test_secretaire_refusee(self):
        check = self._check()
        with self.assertRaises(AccessError):
            self._routing(self.sec_sp).load(check.ids)
        with self.assertRaises(AccessError):
            self._apply(check, self.dest_abj, user=self.sec_sp)

    def test_responsable_limite_a_ses_societes(self):
        company = self.env['res.company'].create({'name': 'Autre société (test)'})
        check = self._check(self.supplier_other)
        self.env.flush_all()
        self.env.cr.execute("UPDATE payment_request_check SET company_id=%s WHERE id=%s",
                            [company.id, check.id])
        check.invalidate_recordset()
        self.assertFalse(self._routing(self.sec_manager).load(check.ids)['rows'])

    # ------------------------------------------------------------------
    # Destination remplie dès la saisie (17.0.4.19.0)
    # ------------------------------------------------------------------
    def _past(self, supplier, *destinations):
        for destination in destinations:
            self._check(supplier, secretariat_destination_id=destination.id)

    def _entry(self, check=None):
        """La fiche du chèque telle que le comptable la saisit."""
        view = 'payment_request_validation.payment_request_check_detailed_form_view'
        if check:
            return Form(check.with_user(self.accountant), view=view)
        request = self._check(self.supplier_other, validated=False).payment_request_id
        request.requestor_id = self.accountant
        return Form(self.env['payment.request.check'].with_user(self.accountant)
                    .with_context(default_payment_request_id=request.id), view=view)

    def test_saisie_remplie_par_historique(self):
        self._past(self.supplier_new, self.dest_abj)
        self.assertFalse(
            self._check(self.supplier_new, validated=False,
                        ).secretariat_destination_id,
            "Un seul chèque passé ne suffit pas à remplir d'office.")
        self._past(self.supplier_new, self.dest_abj)
        check = self._check(self.supplier_new, validated=False)
        self.assertEqual(check.secretariat_destination_id, self.dest_abj)
        self.assertIn('derniers chèques', check.secretariat_destination_reason)
        # Partagé entre deux secrétariats : rien n'est deviné.
        self._past(self.supplier_new, self.dest_sp)
        self.assertFalse(self._check(self.supplier_new, validated=False)
                         .secretariat_destination_id)

    def test_saisie_contact_suit_son_entreprise(self):
        company = self.env['res.partner'].create({'name': 'SOCIETE TEST', 'is_company': True})
        contact = self.env['res.partner'].create({'name': 'Gérant', 'parent_id': company.id})
        self._past(company, self.dest_abj, self.dest_abj)
        self.assertEqual(self._check(contact, validated=False).secretariat_destination_id,
                         self.dest_abj)

    def test_saisie_rattachement_puis_historique_puis_defaut(self):
        self._past(self.supplier_sp, self.dest_abj, self.dest_abj)
        self.assertEqual(self._check(validated=False).secretariat_destination_id,
                         self.dest_sp, "Le rattachement prime sur l'historique.")
        self._past(self.supplier_new, self.dest_abj, self.dest_abj)
        self.dest_sp.is_default = True
        self.assertEqual(self._check(self.supplier_new, validated=False)
                         .secretariat_destination_id, self.dest_abj)
        self.assertEqual(self._check(self.supplier_other, validated=False)
                         .secretariat_destination_id, self.dest_sp)

    def test_saisie_vide_volontaire_respectee(self):
        check = self._check(validated=False, secretariat_destination_id=False)
        self.assertFalse(check.secretariat_destination_id)
        self.assertFalse(check.secretariat_destination_reason)

    def test_saisie_creation_groupee(self):
        self._past(self.supplier_new, self.dest_abj, self.dest_abj)
        request = self._check(validated=False).payment_request_id
        checks = self.env['payment.request.check'].sudo().create([{
            'payment_request_id': request.id, 'beneficiary': partner.name,
            'partner_id': partner.id, 'amount': 1000.0, 'check_number': number,
        } for partner, number in ((self.supplier_new, '7299001'),
                                  (self.supplier_sp, '7299002'),
                                  (self.supplier_other, '7299003'))])
        self.assertEqual([c.secretariat_destination_id.id for c in checks],
                         [self.dest_abj.id, self.dest_sp.id, False])

    def test_ecran_la_destination_suit_le_fournisseur(self):
        self._past(self.supplier_new, self.dest_abj, self.dest_abj)
        form = self._entry()
        form.partner_id = self.supplier_new
        self.assertEqual(form.secretariat_destination_id, self.dest_abj)
        self.assertIn('derniers chèques', form.secretariat_destination_reason)
        form.partner_id = self.supplier_sp
        self.assertEqual(form.secretariat_destination_id, self.dest_sp)
        form.partner_id = self.supplier_other
        self.assertFalse(form.secretariat_destination_id,
                         "La destination de l'ancien fournisseur ne reste pas.")

    def test_ecran_choix_du_comptable_conserve(self):
        form = self._entry()
        form.partner_id = self.supplier_sp
        form.secretariat_destination_id = self.dest_abj
        self.assertFalse(form.secretariat_destination_reason)
        form.partner_id = self.supplier_other
        self.assertEqual(form.secretariat_destination_id, self.dest_abj)

    def test_ecran_cheque_deja_enregistre(self):
        check = self._check(validated=False)
        check.payment_request_id.requestor_id = self.accountant
        form = self._entry(check)
        form.partner_id = self.supplier_other
        self.assertFalse(form.secretariat_destination_id)
        form.save()
        self.assertFalse(check.secretariat_destination_id)
        # Choisie à la main avant l'enregistrement : conservée.
        check.write({'partner_id': self.supplier_sp.id,
                     'secretariat_destination_id': self.dest_abj.id})
        form = self._entry(check)
        form.partner_id = self.supplier_other
        self.assertEqual(form.secretariat_destination_id, self.dest_abj)

    def test_ecran_ligne_de_la_demande(self):
        self._past(self.supplier_new, self.dest_abj, self.dest_abj)
        request = self._check(validated=False).payment_request_id
        request.requestor_id = self.accountant
        with Form(request.with_user(self.accountant)) as form:
            with form.check_ids.new() as line:
                line.partner_id = self.supplier_new
                self.assertEqual(line.secretariat_destination_id, self.dest_abj)
                line.beneficiary = 'NEUF'
                line.amount = 5000
                line.check_number = '7299100'
            with form.check_ids.new() as line:
                line.partner_id = self.supplier_new
                line.secretariat_destination_id = self.env['secretariat.cheque.destination']
                line.beneficiary = 'NEUF BIS'
                line.amount = 6000
                line.check_number = '7299101'
        new = request.check_ids.filtered(lambda c: c.partner_id == self.supplier_new)
        self.assertEqual({c.beneficiary: c.secretariat_destination_id.id for c in new},
                         {'NEUF': self.dest_abj.id, 'NEUF BIS': False},
                         "Une destination vidée par le comptable reste vide.")

    # ------------------------------------------------------------------
    # Fiche du chèque
    # ------------------------------------------------------------------
    def test_fiche_du_cheque(self):
        check = self._check(validated=False)
        self.assertIn(self.dest_sp.name, check.form_checklist_html)
        check.payment_request_id.write({'state': 'validated'})
        self._confirm(self._print(check), self.sec_sp)
        self.assertIn('Jean KOUASSI', check.form_journey_html)
        for xmlid in ('detailed', 'quick'):
            view = self.env.ref(
                'payment_request_validation.payment_request_check_%s_form_view' % xmlid)
            arch = check.with_user(self.accountant).get_views(
                [(view.id, 'form')])['views']['form']['arch']
            self.assertEqual(arch.count('name="secretariat_destination_id"'), 1)
