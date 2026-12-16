# -*- coding: utf-8 -*-
"""Guichet de remise des chèques (17.0.4.3.0) : les règles du serveur.

L'écran (Owl) ne fait que guider ; ces tests verrouillent ce que le guichet
peut faire et ce qu'il ne peut pas contourner. La lecture par l'IA est
simulée, comme dans ``test_discharge_ai``.
"""
import base64
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged

from ..models import discharge_reader as reader
from .test_cheque_delivery import ChequeDeliveryCommon
from .test_discharge_ai import JPEG, META, READ, transcription

B64_JPEG = base64.b64encode(JPEG).decode()
B64_PDF = base64.b64encode(b'%PDF-1.4\n%test\n').decode()


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestChequeDesk(ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(reader.PARAM_API_KEY, 'sk-test')

    def _desk(self, user=None):
        return self.env['secretariat.cheque.desk'].with_user(user or self.sec_sp)

    def _delivery(self, days_ago=0, **kw):
        delivery = self._print(self._check(**kw), days_ago=days_ago)
        self.assertEqual(delivery.state, 'to_deliver')
        return delivery

    def _photo(self):
        return [{'name': 'decharge.jpg', 'mimetype': 'image/jpeg', 'data': B64_JPEG}]

    def _read_as(self, delivery, **kw):
        values = {'number': delivery.check_number,
                  'amount': '{:,.0f}'.format(delivery.amount).replace(',', ' '),
                  'payee': delivery.beneficiary}
        values.update(kw)
        return transcription(**values)

    def _values(self, deliveries, **kw):
        values = {'delivery_ids': deliveries.ids, 'recipient_name': 'Jean KOUASSI',
                  'recipient_id_number': 'CNI CI0012345', 'recipient_phone': '0707070707',
                  'delivered_date': fields.Date.to_string(fields.Date.today())}
        values.update(kw)
        return values

    # ------------------------------------------------------------------
    def test_acces_reserve(self):
        with self.assertRaises(AccessError):
            self._desk(self.accountant).desk_overview()
        overview = self._desk().desk_overview()
        self.assertEqual([d['id'] for d in overview['destinations']], self.dest_sp.ids,
                         "La secrétaire ne voit que ses destinations.")
        self.assertTrue(overview['ai_configured'])
        self.assertEqual(overview['limits']['max_files'], reader.MAX_FILES)

    def test_recherche_et_filtres(self):
        old = self._delivery(days_ago=10)
        new = self._delivery()
        other = self._print(self._check(partner=self.supplier_other,
                                        secretariat_destination_id=self.dest_abj.id))
        self.assertEqual(other.destination_id, self.dest_abj)
        desk = self._desk()
        items = desk.desk_search()['items']
        ids = [i['id'] for i in items]
        self.assertNotIn(other.id, ids, "Chèque d'une autre destination invisible.")
        self.assertLess(ids.index(old.id), ids.index(new.id), "Les plus anciens d'abord.")
        self.assertEqual([i['id'] for i in desk.desk_search(False, '', 'critical')['items']], old.ids)
        # Douchette : numéro avec ou sans zéros de tête.
        found = desk.desk_search(False, '0' + new.check_number)['items']
        self.assertEqual([i['id'] for i in found], new.ids)
        self.assertTrue(found[0]['amount_display'])
        self.assertFalse(desk.desk_search(False, 'zzz-introuvable')['items'])

    def test_freres_regles_et_reception(self):
        first = self._delivery(days_ago=2)
        second = self._delivery()
        data = self._desk().desk_delivery(first.id)
        self.assertEqual([s['id'] for s in data['siblings']], second.ids)
        self.assertTrue(data['ai_active'])
        self.assertTrue(data['can_act'])
        rules = self._desk().desk_rules((first | second).ids)
        self.assertTrue(rules['discharge_required'])
        self.assertEqual(rules['min_date'], fields.Date.to_string(second.emission_date),
                         "La remise ne peut précéder l'émission d'aucun chèque.")
        result = self._desk().desk_acknowledge(first.ids)
        self.assertEqual(result['count'], 1)
        self.assertTrue(first.received_date)

    def test_autres_cheques_non_proposes(self):
        """17.0.4.10.0 — destination qui ne propose pas les autres chèques
        du bénéficiaire : ni liste, ni suggestion de l'IA ; « Tout
        remettre » (chèques demandés par la secrétaire) reste possible."""
        self.assertTrue(self.dest_sp.propose_same_beneficiary, "Proposés par défaut.")
        first = self._delivery(days_ago=2)
        second = self._delivery()
        third = self._delivery()
        foreign = self._print(self._check(partner=self.supplier_other,
                                          secretariat_destination_id=self.dest_abj.id))
        self.dest_sp.with_user(self.sec_manager).propose_same_beneficiary = False
        data = self._desk().desk_delivery(first.id)
        self.assertFalse(data['siblings'])
        self.assertFalse(data['proposes_siblings'])
        # « Tout remettre » : seuls les frères demandés, jamais un chèque
        # d'un autre bénéficiaire ou d'une autre destination.
        data = self._desk().desk_delivery(
            first.id, [first.id, second.id, foreign.id, 'x', 999999999])
        self.assertEqual([s['id'] for s in data['siblings']], second.ids)
        # La photo porte les trois chèques : rien n'est suggéré.
        copies = [dict(self._read_as(d)['cheque_copies'][0]) for d in (first, second, third)]
        with patch(READ, return_value=(transcription(copies=copies), META)):
            check = self._desk().desk_check(first.ids, self._photo())
        self.assertEqual(check['decision'], 'confirm')
        self.assertFalse(check['suggested'])
        self.assertEqual([r['delivery_id'] for r in check['rows']], first.ids)
        # Deux chèques demandés ensemble : contrôlés et remis ensemble.
        with patch(READ, return_value=(transcription(copies=copies), META)):
            check = self._desk().desk_check((first | second).ids, self._photo())
        self.assertFalse(check['suggested'])
        done = self._desk().desk_confirm(self._values(first | second, check_id=check['id']))
        self.assertEqual(done['state'], 'ok')
        self.assertEqual((first | second).mapped('state'), ['delivered', 'delivered'])
        self.assertEqual(third.state, 'to_deliver')
        # Réglage rétabli : la liste revient.
        self.dest_sp.with_user(self.sec_manager).propose_same_beneficiary = True
        fourth = self._delivery()
        data = self._desk().desk_delivery(third.id)
        self.assertEqual([s['id'] for s in data['siblings']], fourth.ids)
        self.assertTrue(data['proposes_siblings'])

    def test_autres_cheques_reglage_par_destination(self):
        """Le réglage d'une destination ne touche pas l'autre, et la
        secrétaire ne peut pas le changer."""
        self.dest_abj.sudo().propose_same_beneficiary = False
        first = self._delivery()
        second = self._delivery()
        data = self._desk().desk_delivery(first.id)
        self.assertEqual([s['id'] for s in data['siblings']], second.ids)
        with self.assertRaises(AccessError):
            self.dest_sp.with_user(self.sec_sp).propose_same_beneficiary = False

    def test_parcours_conforme(self):
        delivery = self._delivery()
        with patch(READ, return_value=(self._read_as(delivery), META)):
            check = self._desk().desk_check(delivery.ids, self._photo())
        self.assertEqual(check['decision'], 'confirm')
        row = check['rows'][0]
        self.assertEqual(row['expected']['number'], delivery.check_number)
        self.assertEqual(row['result']['number'], 'match')
        self.assertEqual(check['signature_state'], 'handwritten')
        done = self._desk().desk_confirm(self._values(delivery, check_id=check['id']))
        self.assertEqual(done['state'], 'ok')
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.recipient_id_number, 'CNI CI0012345')
        self.assertEqual(delivery.confirm_channel, 'web')
        self.assertTrue(delivery.has_discharge)
        with self.assertRaises(UserError, msg="Une décharge ne sert qu'une fois."):
            self._desk().desk_confirm(self._values(self._delivery(), check_id=check['id']))

    def test_justification_exigee(self):
        delivery = self._delivery()
        result = self._read_as(delivery, recipient_signature_ink='unclear')
        with patch(READ, return_value=(result, META)):
            check = self._desk().desk_check(delivery.ids, self._photo())
        self.assertEqual(check['decision'], 'reason')
        with self.assertRaises(UserError):
            self._desk().desk_confirm(self._values(delivery, check_id=check['id'], reason='court'))
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], reason='Signature vérifiée sur la feuille originale.'))
        self.assertEqual(done['state'], 'review')
        self.assertEqual(delivery.discharge_ai_state, 'review')

    def test_autre_cheque_refuse(self):
        delivery = self._delivery()
        with patch(READ, return_value=(self._read_as(delivery, number='5523410',
                                                     amount='9 999'), META)):
            check = self._desk().desk_check(delivery.ids, self._photo())
        self.assertEqual(check['decision'], 'blocked')
        with self.assertRaises(UserError):
            self._desk().desk_confirm(self._values(delivery, check_id=check['id'],
                                                   reason='Je confirme quand même.'))
        self.assertEqual(delivery.state, 'to_deliver')

    def test_decharge_de_deux_cheques(self):
        """La photo porte les deux chèques : le second est proposé, puis
        ajouté sans nouvelle lecture."""
        first = self._delivery()
        second = self._delivery()
        copies = [dict(self._read_as(d)['cheque_copies'][0]) for d in (first, second)]
        with patch(READ, return_value=(transcription(copies=copies), META)) as read:
            check = self._desk().desk_check(first.ids, self._photo())
            self.assertEqual([s['id'] for s in check['suggested']], second.ids)
            both = self._desk().desk_check_decision(check['id'], (first | second).ids)
            read.assert_called_once()
        self.assertEqual(both['decision'], 'confirm')
        self._desk().desk_confirm(self._values(first | second, check_id=check['id']))
        self.assertEqual((first | second).mapped('state'), ['delivered', 'delivered'])

    def test_pas_de_contournement_du_controle(self):
        """Contrôle actif : une décharge jointe directement est refusée."""
        delivery = self._delivery()
        with self.assertRaises(UserError):
            self._desk().desk_confirm(self._values(delivery, files=self._photo()))
        self.assertEqual(delivery.state, 'to_deliver')
        with self.assertRaises(UserError, msg="Suivi obligatoire : décharge exigée."):
            self._desk().desk_confirm(self._values(delivery))

    def test_controle_inactif(self):
        self.dest_sp.sudo().discharge_ai_mode = 'off'
        delivery = self._delivery()
        self.assertFalse(self._desk().desk_delivery(delivery.id)['ai_active'])
        with self.assertRaises(UserError):
            self._desk().desk_check(delivery.ids, self._photo())
        done = self._desk().desk_confirm(self._values(delivery, files=[
            {'name': 'scan.pdf', 'mimetype': 'application/pdf', 'data': B64_PDF}]))
        self.assertEqual(done['state'], 'none')
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.discharge_attachment_ids.mimetype, 'application/pdf')

    def test_fichiers_controles(self):
        delivery = self._delivery()
        desk = self._desk()
        bad = [
            [{'name': 'note.txt', 'mimetype': 'text/plain', 'data': B64_JPEG}],
            [{'name': 'faux.pdf', 'mimetype': 'application/pdf', 'data': B64_JPEG}],
            [{'name': 'vide.jpg', 'mimetype': 'image/jpeg', 'data': ''}],
            [{'name': 'casse.jpg', 'mimetype': 'image/jpeg', 'data': '@@pas du base64@@'}],
            self._photo() * (reader.MAX_FILES + 1),
        ]
        for files in bad:
            with self.assertRaises(UserError, msg=files[0]['name']):
                desk.desk_check(delivery.ids, files)
        with self.assertRaises(UserError):
            desk.desk_check(delivery.ids, [])

    def test_autre_destination(self):
        delivery = self._delivery()
        with self.assertRaises(AccessError):
            self._desk(self.sec_abj).desk_delivery(delivery.id)
        with patch(READ, return_value=(self._read_as(delivery), META)):
            check = self._desk().desk_check(delivery.ids, self._photo())
        with self.assertRaises(AccessError):
            self._desk(self.sec_abj).desk_check_decision(check['id'], delivery.ids)

    def test_piece_d_identite_exigee(self):
        """Elle figure toujours sur la décharge : exigée à chaque remise, même
        sans contrôle par l'IA et même pour le bénéficiaire en personne."""
        self.dest_sp.sudo().discharge_ai_mode = 'off'
        delivery = self._delivery()
        files = [{'name': 'scan.pdf', 'mimetype': 'application/pdf', 'data': B64_PDF}]
        for id_number in ('', 'CNI', 'CNI 12'):
            with self.assertRaises(UserError, msg=repr(id_number)):
                self._desk().desk_confirm(self._values(
                    delivery, files=files, recipient_id_number=id_number))
        self.assertEqual(delivery.state, 'to_deliver')

    def test_piece_confrontee_a_la_decharge(self):
        delivery = self._delivery()
        other_id = self._read_as(delivery, id_number='CI9988776')
        with patch(READ, return_value=(other_id, META)):
            check = self._desk().desk_check(delivery.ids, self._photo(), 'CNI CI0012345')
        self.assertEqual(check['id_result'], 'mismatch')
        self.assertEqual(check['recipient_id_read'], 'CI9988776')
        self.assertEqual(check['id_document_name'], 'KOUASSI Jean')
        self.assertEqual(check['decision'], 'reason',
                         "Pièce différente : remise possible, mais justifiée.")
        self.assertIn('CI9988776', check['message'])
        # La secrétaire corrige la pièce saisie : la décision suit.
        fixed = self._desk().desk_check_decision(check['id'], delivery.ids, 'CNI CI9988776')
        self.assertEqual(fixed['decision'], 'confirm')
        # Le serveur décide avec la pièce envoyée à la confirmation.
        with self.assertRaises(UserError):
            self._desk().desk_confirm(self._values(delivery, check_id=check['id']))
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], reason="Pièce vérifiée : numéro mal recopié."))
        self.assertEqual(done['state'], 'review')

    def test_piece_absente_de_la_decharge(self):
        delivery = self._delivery()
        with patch(READ, return_value=(self._read_as(delivery, id_number=None), META)):
            check = self._desk().desk_check(delivery.ids, self._photo(), 'CNI CI0012345')
        self.assertEqual(check['id_result'], 'unread')
        self.assertFalse(check['id_document_seen'])
        self.assertFalse(check['id_document_expiry'], "Rien d'une pièce non vue.")
        self.assertEqual(check['decision'], 'reason')
        self.assertIn("photocopie de la pièce", check['message'])
        # Pièce photocopiée mais numéro illisible : à comparer de ses yeux.
        with patch(READ, return_value=(self._read_as(delivery, id_number=''), META)):
            blurred = self._desk().desk_check(delivery.ids, self._photo(), 'CNI CI0012345')
        self.assertEqual(blurred['decision'], 'reason')
        self.assertIn("illisible", blurred['message'])
        # Écriture approchante (un chiffre mal lu) : acceptée.
        with patch(READ, return_value=(self._read_as(delivery, id_number='CI0012845'), META)):
            near = self._desk().desk_check(delivery.ids, self._photo(), 'CNI CI0012345')
        self.assertEqual((near['id_result'], near['decision']), ('near', 'confirm'))

    def test_ouvrir_le_guichet_depuis_la_fiche(self):
        delivery = self._delivery()
        action = delivery.with_user(self.sec_sp).action_open_desk()
        self.assertEqual(action['tag'], 'secretariat_cheque_desk')
        self.assertEqual(action['params']['delivery_id'], delivery.id)

    # ------------------------------------------------------------------
    # Secrétaire rangée par erreur dans « Relances aussi à » (17.0.4.8.1)
    # ------------------------------------------------------------------
    def _relance_seulement(self):
        """La secrétaire d'Abidjan retirée des secrétaires, laissée en relance."""
        self.dest_abj.write({'user_ids': [(5, 0, 0)],
                             'alert_user_ids': [(6, 0, self.sec_abj.ids)]})
        # Ce que fait l'écran « Accès des secrétaires » : la fonctionnalité
        # sans la destination.
        self.sec_abj.groups_id = [(4, self.env.ref(
            'ivorycocoa_secretariat.group_secretariat_cheque').id)]

    def test_relance_seulement_le_guichet_l_explique(self):
        self._relance_seulement()
        overview = self._desk(self.sec_abj).desk_overview()
        self.assertFalse(overview['destinations'],
                         "« Relances aussi à » ne donne pas accès aux chèques.")
        self.assertEqual(overview['alert_only'], [self.dest_abj.name])
        board = self.env['secretariat.cheque.dashboard'].with_user(
            self.sec_abj).get_dashboard_data()
        self.assertEqual(board['alert_only'], [self.dest_abj.name])
        # Inscrite parmi les secrétaires : elle voit sa destination, et
        # l'explication disparaît.
        self.dest_abj.with_user(self.sec_manager).write(
            {'user_ids': [(4, self.sec_abj.id)]})
        overview = self._desk(self.sec_abj).desk_overview()
        self.assertEqual([d['id'] for d in overview['destinations']], self.dest_abj.ids)
        self.assertEqual(overview['alert_only'], [])
        # Secrétaire d'une destination : rien à expliquer pour une autre où
        # elle n'est qu'en relance.
        self.dest_sp.alert_user_ids = [(4, self.sec_abj.id)]
        self.assertEqual(self._desk(self.sec_abj).desk_overview()['alert_only'], [])
        # Sans rien du tout : le message d'origine (liste vide).
        self.assertEqual(self._desk(self.sec_manager).desk_overview()['alert_only'], [])

    def test_destination_sans_secretaire_signalee(self):
        self._relance_seulement()
        dest = self.dest_abj
        self.assertFalse(dest.has_secretary)
        self.assertEqual(dest.alert_only_user_ids, self.sec_abj)
        self.assertEqual(dest.alert_only_names, self.sec_abj.name)
        # Un Responsable en relance voit déjà tout : il n'est pas signalé.
        dest.alert_user_ids = [(4, self.sec_manager.id)]
        self.assertEqual(dest.alert_only_user_ids, self.sec_abj)
        # Tableau de bord : signalée au Responsable tant qu'il reste des chèques.
        Board = self.env['secretariat.cheque.dashboard'].with_user(self.sec_manager)
        self.assertFalse(Board.get_dashboard_data()['unstaffed'])
        self._print(self._check(secretariat_destination_id=dest.id))
        unstaffed = Board.get_dashboard_data()['unstaffed']
        self.assertEqual([(u['id'], u['pending']) for u in unstaffed], [(dest.id, 1)])
        # Un compte archivé ne compte pas comme secrétaire.
        dest.user_ids = [(4, self.sec_abj.id)]
        self.assertTrue(dest.has_secretary)
        self.assertFalse(dest.alert_only_user_ids)
        self.assertFalse(Board.get_dashboard_data()['unstaffed'])
        self.sec_abj.active = False
        dest.invalidate_recordset()
        self.assertFalse(dest.has_secretary)

    def test_changement_de_secretaires_trace(self):
        # Une fiche créée dans la même transaction n'est pas suivie : on
        # solde d'abord la création (comme entre deux requêtes).
        self.cr.flush()
        self.dest_sp.with_user(self.sec_manager).write(
            {'user_ids': [(4, self.sec_abj.id)]})
        self.cr.flush()   # crée les valeurs de suivi
        tracked = self.env['mail.tracking.value'].sudo().search([
            ('mail_message_id.model', '=', self.dest_sp._name),
            ('mail_message_id.res_id', '=', self.dest_sp.id),
            ('field_id.name', '=', 'user_ids')])
        self.assertTrue(tracked, "L'ajout d'une secrétaire laisse une trace.")
        self.assertIn(self.sec_abj.name, tracked[0].new_value_char)

    def test_recapitulatif_sans_secretaire_previent_les_responsables(self):
        dest = self.dest_sp
        dest.write({'user_ids': [(5, 0, 0)], 'alert_user_ids': [(5, 0, 0)]})
        self._delivery(days_ago=5)
        self.env['secretariat.cheque.delivery']._cron_send_alerts()
        message = dest.message_ids.sudo().filtered(
            lambda m: m.message_type == 'comment')[:1]
        self.assertTrue(message, "Sans secrétaire, le récapitulatif part quand même.")
        self.assertIn("aucune secrétaire", message.body)
        self.assertIn(self.sec_manager.partner_id, message.partner_ids)
