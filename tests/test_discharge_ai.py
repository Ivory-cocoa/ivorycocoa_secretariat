# -*- coding: utf-8 -*-
"""Contrôle de la décharge par l'IA (17.0.4.2.0).

La lecture par le modèle est simulée (``read_discharge``) : ces tests
verrouillent la comparaison déterministe et la règle de décision, pas le
modèle. Un appel réel se teste à part, sur une vraie photo.
"""
import io
from unittest.mock import patch

from PIL import Image

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from ..models import discharge_reader as reader
from .test_cheque_delivery import ChequeDeliveryCommon

def _jpeg():
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), 'white').save(buffer, format='JPEG')
    return buffer.getvalue()


JPEG = _jpeg()
READ = 'odoo.addons.ivorycocoa_secretariat.models.discharge_reader.read_discharge'


def transcription(number='7100001', amount='1 250 000', payee='COOPERATIVE SAN PEDRO TEST',
                  kind='discharge_with_cheque_copy', signature=True, legibility='good',
                  copies=None, photocopy=True, id_number='CI0012345', **extra):
    """Lecture simulée. ``id_number`` : numéro de la pièce d'identité
    photocopiée sur la décharge ; None = pas de photocopie de pièce."""
    if copies is None:
        copies = [{'cheque_number': number, 'micr_line': '', 'amount_figures': amount,
                   'amount_words': '', 'currency': 'F CFA', 'payee': payee, 'bank': 'BRT',
                   'cheque_date': '', 'place': 'San Pedro', 'is_photocopy': photocopy,
                   'legibility': legibility}]
    return reader.normalize_result({
        'document_kind': kind, 'cheque_copies': copies, 'form_references': [],
        'recipient_signature_present': signature, 'recipient_name_written': 'Jean KOUASSI',
        'recipient_id_number_written': '', 'date_written': '', 'photo_issues': [],
        'id_document': {
            'present': id_number is not None, 'kind': 'cni' if id_number is not None else 'none',
            'number': id_number or '', 'surname': 'KOUASSI', 'given_names': 'Jean',
            'expiry_date': '12/05/2030', 'legibility': 'good'},
        'overall_legibility': legibility, 'comments': '', **extra,
    })


META = {'model': 'claude-opus-5-5', 'input_tokens': 1500, 'output_tokens': 300,
        'duration_s': 4.2, 'request_id': 'req_test'}


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestDischargeComparison(TransactionCase):
    """Fonctions pures : lecture des montants, des numéros, des noms."""

    def test_montants(self):
        for text, value in [('1 250 000', 1250000), ('1.250.000 F CFA', 1250000),
                            ('#1,250,000.00#', 1250000), ('*1250000*', 1250000),
                            ("1'250'000", 1250000), ('250 000,50', 250000.5),
                            ('', None), ('néant', None)]:
            self.assertEqual(reader.parse_amount(text), value, text)

    def test_numeros(self):
        copy = {'cheque_number': '07100001', 'micr_line': ''}
        self.assertEqual(reader.compare_number('7100001', copy), 'match',
                         "Les zéros de tête ne comptent pas.")
        self.assertEqual(reader.compare_number('7100001', {
            'cheque_number': '', 'micr_line': '7100001 0123 45678901234 56'}), 'match',
            "Le numéro se retrouve dans la ligne magnétique.")
        self.assertEqual(reader.compare_number('7100001', {'cheque_number': '7100007'}),
                         'near')
        self.assertEqual(reader.compare_number('7100001', {'cheque_number': '5523410'}),
                         'mismatch')
        self.assertEqual(reader.compare_number('7100001', {'cheque_number': ''}), 'unread')

    def test_pieces_d_identite(self):
        cmp = reader.compare_id_number
        self.assertEqual(cmp('CNI CI0012345', 'CI 0012-345'), 'match')
        self.assertEqual(cmp('CNI CI0012345', 'CNI n° CI0012345'), 'match',
                         "Le type de pièce et la ponctuation ne comptent pas.")
        self.assertEqual(cmp('CI0012345', '0012345'), 'match',
                         "Préfixe de série écrit d'un seul côté.")
        self.assertEqual(cmp('CNI C0012345', 'CO012345'), 'match',
                         "O et 0, I et 1 se confondent à la main.")
        self.assertEqual(cmp('CNI CI0012345', 'CI0012845'), 'near')
        self.assertEqual(cmp('CNI CI0012345', 'CI9988776'), 'mismatch')
        self.assertEqual(cmp('CNI CI0012345', ''), 'unread')
        self.assertEqual(cmp('CNI CI0012345', 'CNI'), 'unread',
                         "Le type seul, sans numéro, n'est pas une pièce.")

    def test_lecture_de_la_piece_photocopiee(self):
        result = transcription()
        self.assertEqual(reader.id_document_reading(result), ('CI0012345', 'KOUASSI Jean', True))
        self.assertTrue(reader.SCHEMA['properties']['id_document']['properties']['number'])
        self.assertIn("PIÈCE D'IDENTITÉ", reader.SYSTEM_PROMPT)
        self.assertIn("TITULAIRE", reader.SYSTEM_PROMPT,
                      "La signature imprimée sur la pièce ne compte pas.")
        # Sans photocopie de pièce : repli sur un numéro écrit à la main.
        written = transcription(id_number=None, recipient_id_number_written='CI0012345')
        self.assertEqual(reader.id_document_reading(written), ('CI0012345', '', False))
        # Ancienne lecture, sans le bloc : rien de vu, rien de cassé.
        old = reader.normalize_result({'document_kind': 'other'})
        self.assertFalse(old['id_document']['present'])

    def test_noms(self):
        self.assertGreaterEqual(reader.name_similarity(
            'COOPERATIVE SAN PEDRO TEST', 'Coopérative San-Pédro Test'), 0.95)
        self.assertGreaterEqual(reader.name_similarity(
            'ETS KONAN & FILS SARL', 'KONAN ET FILS'), 0.8,
            "Formes juridiques et mots vides ignorés.")
        self.assertLess(reader.name_similarity('KONAN ET FILS', 'TRAORE MOUSSA'), 0.5)

    def test_verdicts(self):
        expected = {'number': '7100001', 'amount': 1250000.0, 'rounding': 1.0,
                    'payee': 'COOPERATIVE SAN PEDRO TEST'}
        cases = [
            (transcription(), 'match'),
            (transcription(number='5523410'), 'mismatch'),
            (transcription(amount='1 520 000'), 'mismatch'),
            (transcription(number='7100001', payee='TRAORE MOUSSA'), 'uncertain'),
            (transcription(number=''), 'uncertain'),
            (transcription(number='', legibility='poor'), 'poor_photo'),
            (transcription(copies=[]), 'no_cheque_copy'),
            (transcription(copies=[], legibility='poor'), 'poor_photo'),
            (transcription(kind='other'), 'not_discharge'),
            (transcription(kind='cheque_only', signature=False), 'not_discharge'),
            (transcription(signature=False), 'uncertain'),
            (transcription(photocopy=False), 'uncertain'),
        ]
        for result, verdict in cases:
            self.assertEqual(reader.compare(result, expected)['verdict'], verdict,
                             result['cheque_copies'][:1] or result['document_kind'])

    def test_photocopie_signee(self):
        """La pratique : la photocopie du chèque, signée à la main par le
        bénéficiaire, est la décharge. La signature du tireur, reproduite par
        la photocopie, ne vaut pas signature de remise."""
        expected = {'number': '7100001', 'amount': 1250000.0, 'rounding': 1.0,
                    'payee': 'COOPERATIVE SAN PEDRO TEST'}
        signed = dict(drawer_signature_seen=True, recipient_signature_ink='handwritten_on_sheet',
                      recipient_signature_location='near_cheque_copy',
                      receipt_mention_written='reçu le 05/12/2026')
        cases = [
            # Photocopie signée, classée décharge ou « chèque seul » : acceptée.
            (transcription(**signed), 'match', 'handwritten'),
            (transcription(kind='cheque_only', **signed), 'match', 'handwritten'),
            # Seule la signature du tireur est vue : pas signée.
            (transcription(kind='cheque_only', signature=False, drawer_signature_seen=True,
                           recipient_signature_ink='none'), 'not_discharge', 'none'),
            (transcription(signature=False, drawer_signature_seen=True,
                           recipient_signature_ink='none'), 'uncertain', 'none'),
            # Signature photocopiée (décharge signée puis recopiée) : ne compte pas.
            (transcription(recipient_signature_ink='reproduced_by_copy'), 'uncertain', 'copied'),
            (transcription(kind='cheque_only', recipient_signature_ink='reproduced_by_copy'),
             'not_discharge', 'copied'),
            # Signature douteuse : un humain regarde.
            (transcription(recipient_signature_ink='unclear'), 'uncertain', 'unclear'),
            (transcription(kind='cheque_only', recipient_signature_ink='unclear'),
             'uncertain', 'unclear'),
            # Le chèque original photographié, même signé : à justifier.
            (transcription(photocopy=False, **signed), 'uncertain', 'handwritten'),
            # Signée mais autre chèque : refusée.
            (transcription(number='5523410', **signed), 'mismatch', 'handwritten'),
        ]
        for result, verdict, state in cases:
            outcome = reader.compare(result, expected)
            self.assertEqual((outcome['verdict'], outcome['signature_state']),
                             (verdict, state), (result['document_kind'],
                                                result['recipient_signature_ink']))
        outcome = reader.compare(transcription(
            signature=False, drawer_signature_seen=True, recipient_signature_ink='none'), expected)
        self.assertIn("signature du tireur", outcome['reasons'][-1])
        outcome = reader.compare(transcription(recipient_signature_ink='reproduced_by_copy'),
                                 expected)
        self.assertIn("fait partie de la photocopie", outcome['reasons'][-1])

    def test_lecture_ancienne_sans_encre(self):
        """Une lecture d'avant 4.2.1 (sans « recipient_signature_ink ») garde
        son sens : signature vue = signature à la main."""
        old = reader.normalize_result({'document_kind': 'discharge_with_cheque_copy',
                                       'recipient_signature_present': True})
        self.assertEqual(old['signature_state'], 'handwritten')
        self.assertTrue(old['recipient_signature_present'])
        odd = reader.normalize_result({'recipient_signature_present': True,
                                       'recipient_signature_ink': 'n_importe_quoi',
                                       'recipient_signature_location': 'ailleurs'})
        self.assertEqual(odd['signature_state'], 'handwritten')
        self.assertEqual(odd['recipient_signature_location'], 'none')
        none = reader.normalize_result({'recipient_signature_present': False,
                                        'recipient_signature_ink': 'handwritten_on_sheet'})
        self.assertEqual(none['signature_state'], 'none')

    def test_schema_et_consigne(self):
        """Le schéma exige les nouveaux champs ; la consigne parle de la
        photocopie signée et des deux signatures."""
        for field in ('drawer_signature_seen', 'recipient_signature_ink',
                      'recipient_signature_location', 'receipt_mention_written'):
            self.assertIn(field, reader.SCHEMA['required'])
        self.assertIn('PHOTOCOPIE DU CHÈQUE', reader.SYSTEM_PROMPT)
        self.assertIn('TIREUR', reader.SYSTEM_PROMPT)

    def test_plusieurs_photocopies(self):
        """La décharge d'un bénéficiaire porte ses deux chèques : chacun
        retrouve la sienne."""
        copies = [dict(transcription(number=n, amount=a)['cheque_copies'][0])
                  for n, a in (('7100001', '1 250 000'), ('7100002', '300 000'))]
        result = transcription(copies=copies)
        second = {'number': '7100002', 'amount': 300000.0, 'rounding': 1.0,
                  'payee': 'COOPERATIVE SAN PEDRO TEST'}
        outcome = reader.compare(result, second)
        self.assertEqual(outcome['verdict'], 'match')
        self.assertEqual(outcome['copy_index'], 1)
        self.assertEqual(reader.worst(['match', 'uncertain', 'mismatch']), 'mismatch')


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestDischargeCheck(ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(reader.PARAM_API_KEY, 'sk-test')

    def _delivery(self, **kw):
        delivery = self._print(self._check(**kw))
        self.assertEqual(delivery.state, 'to_deliver')
        return delivery

    def _run(self, deliveries, result, user=None):
        user = user or self.sec_sp
        with patch(READ, return_value=(result, META)) as read:
            check = self.env['secretariat.cheque.discharge.check'].with_user(user)._create_and_run(
                deliveries.with_user(user), [('decharge.jpg', JPEG, 'image/jpeg')],
                channel='mobile')
        return check, read

    def _expected(self, delivery, **kw):
        values = {'number': delivery.check_number, 'amount': '{:,.0f}'.format(
            delivery.amount).replace(',', ' '), 'payee': delivery.beneficiary}
        values.update(kw)
        return transcription(**values)

    def _confirm_with(self, check, deliveries, user=None, **kw):
        user = user or self.sec_sp
        return check.with_user(user)._confirm(
            deliveries.with_user(user), deliveries[:1].emission_date,
            'Jean KOUASSI', 'CI0012345', '0707070707', **kw)

    # ------------------------------------------------------------------
    def test_conforme_confirme_la_remise(self):
        delivery = self._delivery()
        check, read = self._run(delivery, self._expected(delivery))
        read.assert_called_once()
        self.assertEqual(check.verdict, 'match')
        self.assertEqual(check._decision(delivery)['action'], 'confirm')
        self.assertEqual(check.signature_state, 'handwritten')
        self.assertEqual(check._to_api()['signature_state'], 'handwritten')
        result = self._confirm_with(check, delivery)
        self.assertEqual(result['state'], 'ok')
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.discharge_ai_state, 'ok')
        self.assertEqual(delivery.confirm_channel, 'mobile')
        self.assertEqual(delivery.discharge_check_id, check)
        self.assertTrue(delivery.has_discharge, "La photo devient la décharge.")
        self.assertTrue(check.used)
        with self.assertRaises(UserError, msg="Une photo ne sert qu'une fois."):
            self._confirm_with(check, self._delivery())

    def test_photocopie_signee_seulement_par_le_tireur(self):
        """Photocopie sans signature du bénéficiaire (seule celle du tireur) :
        la secrétaire doit justifier, le Responsable est averti."""
        delivery = self._delivery()
        check, _read = self._run(delivery, self._expected(
            delivery, kind='cheque_only', signature=False, drawer_signature_seen=True,
            recipient_signature_ink='none'))
        self.assertEqual(check.signature_state, 'none')
        self.assertFalse(check.signature_present)
        self.assertNotEqual(check._decision(delivery)['action'], 'confirm')
        check, _read = self._run(delivery, self._expected(
            delivery, kind='cheque_only', drawer_signature_seen=True,
            recipient_signature_ink='handwritten_on_sheet',
            receipt_mention_written='reçu le 05/12/2026'))
        self.assertEqual(check._decision(delivery)['action'], 'confirm')
        self.assertEqual(check.receipt_mention_read, 'reçu le 05/12/2026')

    def test_autre_cheque_refuse_sauf_responsable(self):
        delivery = self._delivery()
        check, _read = self._run(delivery, self._expected(delivery, number='5523410'))
        self.assertEqual(check.verdict, 'mismatch')
        self.assertEqual(check._decision(delivery)['action'], 'blocked')
        with self.assertRaises(UserError):
            self._confirm_with(check, delivery, reason="Je suis sûre que c'est le bon")
        self.assertEqual(delivery.state, 'to_deliver')
        # Le Responsable peut passer outre, justification à l'appui.
        self.assertEqual(check.with_user(self.sec_manager)._decision(delivery)['action'],
                         'reason')
        with self.assertRaises(UserError):
            self._confirm_with(check, delivery, user=self.sec_manager, reason="court")
        self._confirm_with(check, delivery, user=self.sec_manager,
                           reason="Photocopie vérifiée à l'œil, chiffre mal imprimé")
        self.assertEqual(delivery.discharge_ai_state, 'review')
        self.assertIn("mal imprimé", delivery.discharge_ai_reason)
        self.assertTrue(delivery.activity_ids.filtered(
            lambda a: a.activity_type_id == self.env.ref(
                'ivorycocoa_secretariat.mail_activity_discharge_review')),
            "Le Responsable est averti.")
        delivery.with_user(self.sec_manager).action_mark_discharge_reviewed()
        self.assertEqual(delivery.discharge_ai_state, 'reviewed')
        with self.assertRaises(AccessError):
            delivery.with_user(self.sec_sp).action_mark_discharge_reviewed()

    def test_incertain_exige_une_justification(self):
        delivery = self._delivery()
        check, _read = self._run(delivery, self._expected(delivery, number=''))
        self.assertEqual(check._decision(delivery)['action'], 'reason')
        with self.assertRaises(UserError):
            self._confirm_with(check, delivery)
        self._confirm_with(check, delivery, reason="Numéro masqué par l'agrafe, montant juste")
        self.assertEqual(delivery.discharge_ai_state, 'review')

    def test_photo_illisible_a_reprendre_puis_justifiable(self):
        delivery = self._delivery()
        bad = self._expected(delivery, number='', legibility='poor')
        for attempt in range(3):
            check, _read = self._run(delivery, bad)
            expected = 'retake' if attempt < 2 else 'reason'
            self.assertEqual(check._decision(delivery)['action'], expected, attempt)
        self._confirm_with(check, delivery, reason="Trois photos floues, téléphone abîmé")
        self.assertEqual(delivery.discharge_ai_state, 'review')

    def test_mode_avertissement(self):
        delivery = self._delivery()
        self.dest_sp.discharge_ai_mode = 'warn'
        check, _read = self._run(delivery, self._expected(delivery, number='5523410'))
        self.assertEqual(check._decision(delivery)['action'], 'reason')

    def test_mode_desactive_ou_sans_cle(self):
        delivery = self._delivery()
        self.dest_sp.discharge_ai_mode = 'off'
        check, read = self._run(delivery, self._expected(delivery))
        read.assert_not_called()
        self.assertEqual(check._decision(delivery)['action'], 'skip')
        self._confirm_with(check, delivery)
        self.assertEqual(delivery.discharge_ai_state, 'none')

        other = self._delivery()
        self.dest_sp.discharge_ai_mode = 'block'
        self.env['ir.config_parameter'].sudo().set_param(reader.PARAM_API_KEY, False)
        with patch.dict('os.environ', {'ANTHROPIC_API_KEY': ''}):
            check, read = self._run(other, self._expected(other))
            read.assert_not_called()
            self.assertEqual(check._decision(other)['action'], 'skip')

    def test_ia_indisponible_puis_controle_differe(self):
        delivery = self._delivery()
        error = reader.DischargeReadError("API injoignable", retryable=True)
        with patch(READ, side_effect=error):
            check = self.env['secretariat.cheque.discharge.check'].with_user(
                self.sec_sp)._create_and_run(
                    delivery.with_user(self.sec_sp), [('d.jpg', JPEG, 'image/jpeg')])
        self.assertEqual(check.verdict, 'unavailable')
        self.assertEqual(check._decision(delivery)['action'], 'confirm',
                         "Une panne de l'IA ne bloque pas le guichet.")
        self._confirm_with(check, delivery)
        self.assertEqual(delivery.discharge_ai_state, 'pending')

        Delivery = self.env['secretariat.cheque.delivery']
        with patch(READ, side_effect=error):
            Delivery._cron_verify_pending_discharges()
        self.assertEqual(delivery.discharge_ai_state, 'pending')
        self.assertEqual(delivery.discharge_ai_retries, 1)
        with patch(READ, return_value=(self._expected(delivery, number='5523410'), META)):
            Delivery._cron_verify_pending_discharges()
        self.assertEqual(delivery.discharge_ai_state, 'alert',
                         "Le contrôle différé signale une décharge non conforme.")
        self.assertEqual(delivery.discharge_check_id.channel, 'deferred')

    def test_controle_differe_sans_piece_sur_la_decharge(self):
        delivery = self._delivery()
        error = reader.DischargeReadError("API injoignable", retryable=True)
        with patch(READ, side_effect=error):
            check = self.env['secretariat.cheque.discharge.check'].with_user(
                self.sec_sp)._create_and_run(
                    delivery.with_user(self.sec_sp), [('d.jpg', JPEG, 'image/jpeg')])
        self._confirm_with(check, delivery)
        with patch(READ, return_value=(self._expected(delivery, id_number=None), META)):
            self.env['secretariat.cheque.delivery']._cron_verify_pending_discharges()
        self.assertEqual(delivery.discharge_ai_state, 'review',
                         "Chèque conforme mais pièce absente : à vérifier.")
        self.assertIn("pièce d'identité", delivery.discharge_check_id.reasons)

    def test_aucune_suggestion_si_la_destination_ne_propose_pas(self):
        """17.0.4.10.0 — autres chèques non proposés : la photo n'est
        confrontée qu'au chèque choisi."""
        first, second = self._delivery(), self._delivery(amount=300000.0)
        first.destination_id.sudo().propose_same_beneficiary = False
        copies = [self._expected(first)['cheque_copies'][0],
                  self._expected(second)['cheque_copies'][0]]
        check, _read = self._run(first, transcription(copies=copies))
        self.assertEqual(check.line_ids.delivery_id, first)
        self.assertEqual(check.verdict, 'match')
        self.assertFalse(check._suggested_deliveries(first))
        self.assertFalse(check._to_api(first)['suggested_delivery_ids'])
        self._confirm_with(check, first)
        self.assertEqual(first.state, 'delivered')
        self.assertEqual(second.state, 'to_deliver')

    def test_suggestion_des_autres_cheques_du_beneficiaire(self):
        first, second = self._delivery(), self._delivery(amount=300000.0)
        copies = [self._expected(first)['cheque_copies'][0],
                  self._expected(second)['cheque_copies'][0]]
        check, _read = self._run(first, transcription(copies=copies))
        self.assertEqual(check._suggested_deliveries(first), second)
        self.assertEqual(check._to_api(first)['suggested_delivery_ids'], second.ids)
        self._confirm_with(check, first | second)
        self.assertEqual((first | second).mapped('state'), ['delivered', 'delivered'])
        self.assertEqual((first | second).mapped('discharge_ai_state'), ['ok', 'ok'])

    def test_secretaire_d_une_autre_destination(self):
        delivery = self._delivery()
        with self.assertRaises(AccessError):
            self._run(delivery, self._expected(delivery), user=self.sec_abj)

    def test_envoi_repete_meme_controle(self):
        delivery = self._delivery()
        Check = self.env['secretariat.cheque.discharge.check'].with_user(self.sec_sp)
        with patch(READ, return_value=(self._expected(delivery), META)) as read:
            one = Check._create_and_run(delivery.with_user(self.sec_sp),
                                        [('d.jpg', JPEG, 'image/jpeg')], client_uuid='abc-1')
            two = Check._create_and_run(delivery.with_user(self.sec_sp),
                                        [('d.jpg', JPEG, 'image/jpeg')], client_uuid='abc-1')
        self.assertEqual(one, two)
        self.assertEqual(read.call_count, 1)

    def test_assistant_odoo_meme_regle(self):
        delivery = self._delivery()
        with patch(READ, return_value=(self._expected(delivery, number='5523410'), META)):
            action = self._confirm(delivery, self.sec_sp)
        self.assertEqual(action['res_model'], 'secretariat.cheque.delivery.confirm.wizard',
                         "L'assistant reste ouvert avec le refus.")
        wizard = self.env[action['res_model']].browse(action['res_id'])
        self.assertEqual(wizard.ai_decision, 'blocked')
        self.assertEqual(delivery.state, 'to_deliver')

        with patch(READ, return_value=(self._expected(delivery), META)):
            self._confirm(delivery, self.sec_sp)
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.discharge_ai_state, 'ok')
        self.assertEqual(delivery.confirm_channel, 'web')

    def test_annuler_la_remise_efface_le_controle(self):
        delivery = self._delivery()
        check, _read = self._run(delivery, self._expected(delivery))
        self._confirm_with(check, delivery)
        delivery.with_user(self.sec_manager)._reset_to_deliver("Erreur de bénéficiaire")
        self.assertEqual(delivery.discharge_ai_state, 'none')
        self.assertFalse(delivery.discharge_check_id)
        self.assertEqual(delivery.discharge_check_count, 1, "L'historique reste.")
