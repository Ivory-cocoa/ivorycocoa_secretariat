# -*- coding: utf-8 -*-
"""Identité de la personne qui reçoit le chèque, lue sur la décharge
(17.0.4.8.0) : la photo vient d'abord, la pièce d'identité photocopiée
préremplit la remise, la secrétaire valide ou corrige."""
import base64
import datetime
import json
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import HttpCase, TransactionCase, tagged

from ..controllers.mobile_api import PREFIX
from ..models import discharge_reader as reader
from ..models.secretariat_mobile_auth import SecretariatMobileOtp
from .test_cheque_delivery import ChequeDeliveryCommon, PDF
from .test_discharge_ai import JPEG, META, READ, transcription

B64_JPEG = base64.b64encode(JPEG).decode()


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestIdentityReading(TransactionCase):
    """Fonctions pures."""

    def test_dates(self):
        day = datetime.date(2030, 5, 12)
        for text in ('12/05/2030', '12.05.2030', '12-05-2030', '2030-05-12',
                     '12 05 2030', 'Expire le 12/05/2030', '12/05/30'):
            self.assertEqual(reader.parse_date(text), day, text)
        for text in ('', 'mai 2030', '32/05/2030', '12/13/2030', '2030'):
            self.assertIsNone(reader.parse_date(text), text)

    def test_type_de_piece(self):
        kind = reader.id_kind_from_text
        self.assertEqual(kind('CNI CI0012345'), 'cni')
        self.assertEqual(kind('Passeport 20AB12345'), 'passport')
        self.assertEqual(kind('carte consulaire 123456'), 'consular_card')
        self.assertEqual(kind('Carte de séjour 9988'), 'residence_card')
        self.assertEqual(kind('Permis de conduire AB-123'), 'driving_licence')
        self.assertEqual(kind('CI0012345'), '')
        self.assertEqual(kind(''), '')

    def test_numero_affiche(self):
        show = reader.id_number_display
        self.assertEqual(show('cni', 'CI0012345'), 'CNI CI0012345')
        self.assertEqual(show('passport', ' 20AB12345 '), 'Passeport 20AB12345')
        self.assertEqual(show('other', 'X123456'), 'X123456')
        self.assertEqual(show('', 'X123456'), 'X123456')
        self.assertEqual(show('cni', 'CNI CI0012345'), 'CNI CI0012345', "pas de doublon")
        self.assertEqual(show('cni', ''), '')
        # Ce qui est affiché se compare toujours au numéro lu.
        self.assertEqual(reader.compare_id_number(show('cni', 'CI0012345'), 'CI0012345'), 'match')

    def test_proposition(self):
        proposal = reader.identity_proposal(transcription())
        self.assertEqual(
            (proposal['seen'], proposal['kind'], proposal['number'], proposal['name'],
             proposal['name_source'], proposal['expiry'], proposal['legibility']),
            (True, 'cni', 'CI0012345', 'KOUASSI Jean', 'id', '12/05/2030', 'good'))
        # Pas de photocopie de pièce : ce que la personne a écrit à la main.
        written = reader.identity_proposal(transcription(
            id_number=None, recipient_id_number_written='CI0012345'))
        self.assertEqual(
            (written['seen'], written['kind'], written['number'], written['number_source'],
             written['name'], written['name_source'], written['expiry']),
            (False, '', 'CI0012345', 'written', 'Jean KOUASSI', 'written', ''))
        empty = reader.identity_proposal({})
        self.assertEqual((empty['seen'], empty['number'], empty['name']), (False, '', ''))

    def test_consigne(self):
        self.assertIn("REPRIS TELS QUELS", reader.SYSTEM_PROMPT)
        # Le schéma n'a pas grandi : aucune nouvelle limite de sortie structurée.
        self.assertEqual(
            sorted(reader.SCHEMA['properties']['id_document']['properties']),
            ['expiry_date', 'given_names', 'kind', 'legibility', 'number', 'present', 'surname'])


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestIdentityFromScan(ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(reader.PARAM_API_KEY, 'sk-test')

    def _desk(self, user=None):
        return self.env['secretariat.cheque.desk'].with_user(user or self.sec_sp)

    def _delivery(self, **kw):
        delivery = self._print(self._check(**kw))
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

    def _scan(self, delivery, **kw):
        with patch(READ, return_value=(self._read_as(delivery, **kw), META)):
            return self._desk().desk_check(delivery.ids, self._photo())

    def _values(self, deliveries, **kw):
        values = {'delivery_ids': deliveries.ids, 'recipient_name': 'KOUASSI Jean',
                  'recipient_phone': '0707070707',
                  'delivered_date': fields.Date.to_string(fields.Date.today())}
        values.update(kw)
        return values

    # ------------------------------------------------------------------
    def test_la_photo_d_abord_puis_l_identite_proposee(self):
        delivery = self._delivery()
        check = self._scan(delivery)
        read = check['identity_read']
        self.assertEqual(
            (read['seen'], read['kind'], read['kind_label'], read['number'],
             read['number_display'], read['name'], read['name_source'],
             read['expiry_date'], read['expired'], read['usable'], read['legibility']),
            (True, 'cni', 'CNI', 'CI0012345', 'CNI CI0012345', 'KOUASSI Jean', 'id',
             '2030-05-12', False, True, 'good'))
        # Sans pièce saisie, la décision ne dépend que du chèque et de la signature.
        self.assertEqual(check['decision'], 'confirm')
        self.assertEqual(check['id_result'], '')
        # La secrétaire valide l'identité proposée.
        decided = self._desk().desk_check_decision(
            check['id'], delivery.ids, read['number_display'])
        self.assertEqual((decided['id_result'], decided['decision']), ('match', 'confirm'))
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_name=read['name'],
            recipient_id_number=read['number_display'], recipient_id_kind=read['kind']))
        self.assertEqual(done['state'], 'ok')
        self.assertEqual(delivery.recipient_name, 'KOUASSI Jean')
        self.assertEqual(delivery.recipient_id_number, 'CNI CI0012345')
        self.assertEqual(delivery.recipient_id_kind, 'cni')
        self.assertEqual(delivery.recipient_id_source, 'scan')
        self.assertEqual(delivery.recipient_id_expiry, datetime.date(2030, 5, 12))
        self.assertFalse(delivery.recipient_id_expired)
        item = done['items'][0]
        self.assertEqual(item['recipient_id_source'], 'scan')
        self.assertEqual(item['recipient_id_expiry'], '2030-05-12')
        self.assertIn("lue sur la décharge", delivery.message_ids[0].body)

    def test_un_caractere_corrige(self):
        """L'IA a mal lu un chiffre : la secrétaire corrige, sans justification."""
        delivery = self._delivery()
        check = self._scan(delivery, id_number='CI0012845')
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_id_number='CNI CI0012345'))
        self.assertEqual(done['state'], 'ok')
        self.assertEqual(delivery.recipient_id_source, 'scan_edited')
        self.assertEqual(delivery.recipient_id_kind, 'cni')
        self.assertEqual(delivery.recipient_id_expiry, datetime.date(2030, 5, 12),
                         "même pièce : sa date d'expiration reste valable")

    def test_numero_remplace_justification_exigee(self):
        delivery = self._delivery()
        check = self._scan(delivery, id_number='CI9988776')
        values = self._values(delivery, check_id=check['id'],
                              recipient_id_number='Passeport 20AB12345')
        with self.assertRaises(UserError):
            self._desk().desk_confirm(values)
        done = self._desk().desk_confirm(dict(
            values, reason="La personne a présenté son passeport, pas la CNI photocopiée."))
        self.assertEqual(done['state'], 'review')
        self.assertEqual(delivery.recipient_id_source, 'scan_edited')
        self.assertEqual(delivery.recipient_id_kind, 'passport',
                         "le type suit ce qui est saisi, pas la pièce lue")
        self.assertFalse(delivery.recipient_id_expiry, "autre pièce : pas la date de celle lue")

    def test_piece_absente_saisie_a_la_main(self):
        delivery = self._delivery()
        check = self._scan(delivery, id_number=None)
        read = check['identity_read']
        self.assertEqual((read['seen'], read['usable'], read['number_display']),
                         (False, False, ''))
        self.assertEqual(read['name'], 'Jean KOUASSI', "à défaut, le nom écrit à la main")
        self.assertEqual(read['name_source'], 'written')
        decided = self._desk().desk_check_decision(check['id'], delivery.ids, 'CNI CI0012345')
        self.assertEqual(decided['decision'], 'reason')
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_id_number='CNI CI0012345',
            reason="Photocopie de la pièce oubliée, pièce vue au guichet."))
        self.assertEqual(done['state'], 'review')
        self.assertEqual(delivery.recipient_id_source, 'manual')
        self.assertEqual(delivery.recipient_id_kind, 'cni')
        self.assertFalse(delivery.recipient_id_expiry)

    def test_numero_trop_court_non_propose(self):
        delivery = self._delivery()
        read = self._scan(delivery, id_number='C12')['identity_read']
        self.assertFalse(read['usable'], "un numéro que le serveur refuserait n'est pas proposé")

    def test_piece_expiree_signalee_sans_bloquer(self):
        delivery = self._delivery()
        result = self._read_as(delivery)
        result['id_document']['expiry_date'] = '01/02/2020'
        with patch(READ, return_value=(result, META)):
            check = self._desk().desk_check(delivery.ids, self._photo())
        self.assertTrue(check['identity_read']['expired'])
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_id_number='CNI CI0012345'))
        self.assertEqual(done['state'], 'ok', "une pièce expirée ne bloque pas la remise")
        self.assertTrue(delivery.recipient_id_expired)
        self.assertTrue(done['items'][0]['recipient_id_expired'])
        self.assertIn("expirée", delivery.message_ids[0].body)

    def test_date_d_expiration_illisible(self):
        delivery = self._delivery()
        result = self._read_as(delivery)
        result['id_document']['expiry_date'] = 'mai 2030'
        with patch(READ, return_value=(result, META)):
            check = self._desk().desk_check(delivery.ids, self._photo())
        read = check['identity_read']
        self.assertEqual((read['expiry'], read['expiry_date'], read['expired']),
                         ('mai 2030', '', False))
        self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_id_number='CNI CI0012345'))
        self.assertFalse(delivery.recipient_id_expiry)

    def test_sans_controle_saisie_a_la_main(self):
        self.dest_sp.sudo().discharge_ai_mode = 'off'
        delivery = self._delivery()
        self._desk().desk_confirm(self._values(
            delivery, recipient_id_number='Passeport 20AB12345',
            files=[{'name': 'scan.pdf', 'mimetype': 'application/pdf',
                    'data': base64.b64encode(b'%PDF-1.4\n%test\n').decode()}]))
        self.assertEqual(delivery.recipient_id_source, 'manual')
        self.assertEqual(delivery.recipient_id_kind, 'passport')

    def test_ia_indisponible_saisie_a_la_main(self):
        delivery = self._delivery()
        error = reader.DischargeReadError("API injoignable", retryable=True)
        with patch(READ, side_effect=error):
            check = self._desk().desk_check(delivery.ids, self._photo())
        self.assertFalse(check['identity_read']['usable'])
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_id_number='CNI CI0012345'))
        self.assertEqual(done['state'], 'pending')
        self.assertEqual(delivery.recipient_id_source, 'manual')

    def test_annulation_efface_l_identite(self):
        delivery = self._delivery()
        check = self._scan(delivery)
        self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_id_number='CNI CI0012345'))
        delivery.with_user(self.sec_manager)._reset_to_deliver("Erreur de bénéficiaire")
        self.assertFalse(delivery.recipient_id_kind)
        self.assertFalse(delivery.recipient_id_source)
        self.assertFalse(delivery.recipient_id_expiry)

    def test_champs_proteges(self):
        delivery = self._delivery()
        for field, value in (('recipient_id_source', 'scan'), ('recipient_id_kind', 'cni'),
                             ('recipient_id_expiry', '2030-01-01')):
            with self.assertRaises(Exception, msg=field):
                with self.cr.savepoint():
                    delivery.with_user(self.sec_manager).write({field: value})

    def test_types_proposes_au_guichet(self):
        kinds = self._desk().desk_overview()['id_kinds']
        self.assertEqual(kinds[0], {'key': 'cni', 'label': 'CNI'})
        self.assertEqual({k['key'] for k in kinds}, set(reader.ID_KIND_LABELS))

    # ------------------------------------------------------------------
    # Assistant « Confirmer la remise »
    # ------------------------------------------------------------------
    def _wizard(self, delivery, **vals):
        action = delivery.with_user(self.sec_sp).action_open_confirm_wizard()
        wizard = self.env[action['res_model']].with_user(self.sec_sp).browse(action['res_id'])
        attachment = self.env['ir.attachment'].with_user(self.sec_sp).create({
            'name': 'decharge.pdf', 'datas': PDF,
            'res_model': wizard._name, 'res_id': wizard.id})
        wizard.write(dict(vals, attachment_ids=[(6, 0, attachment.ids)]))
        return wizard

    def test_assistant_propose_l_identite(self):
        delivery = self._delivery()
        wizard = self._wizard(delivery)
        # Le nom du fournisseur n'est pas proposé : un coursier retire le
        # plus souvent le chèque (17.0.4.12.0).
        self.assertFalse(wizard.recipient_name)
        self.assertEqual(wizard.default_recipient_name, delivery.beneficiary)
        self.assertFalse(wizard.recipient_id_number)
        with patch(READ, return_value=(self._read_as(delivery), META)) as read:
            action = wizard.action_confirm()
            self.assertEqual(action.get('res_id'), wizard.id, "rouvert pour validation")
            self.assertEqual(delivery.state, 'to_deliver')
            self.assertEqual(wizard.recipient_id_number, 'CNI CI0012345')
            self.assertEqual(wizard.recipient_name, 'KOUASSI Jean')
            self.assertIn('CNI CI0012345', wizard.identity_message)
            self.assertIn('12/05/2030', wizard.identity_message)
            wizard.action_confirm()
        self.assertEqual(read.call_count, 1, "la décharge n'est lue qu'une fois")
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.recipient_id_source, 'scan')
        self.assertEqual(delivery.recipient_id_kind, 'cni')
        self.assertEqual(delivery.recipient_name, 'KOUASSI Jean')

    def test_assistant_garde_ce_qui_est_saisi(self):
        delivery = self._delivery()
        wizard = self._wizard(delivery, recipient_name='Awa TRAORE (mandataire)',
                              recipient_id_number='CNI CI0012345')
        with patch(READ, return_value=(self._read_as(delivery), META)):
            wizard.action_confirm()
        self.assertEqual(delivery.state, 'delivered', "rien à proposer : confirmé d'un coup")
        self.assertEqual(delivery.recipient_name, 'Awa TRAORE (mandataire)')
        self.assertEqual(delivery.recipient_id_source, 'scan')

    def test_assistant_numero_illisible(self):
        delivery = self._delivery()
        wizard = self._wizard(delivery, recipient_name='Jean KOUASSI')
        with patch(READ, return_value=(self._read_as(delivery, id_number=''), META)) as read:
            action = wizard.action_confirm()
            self.assertEqual(action.get('res_id'), wizard.id)
            self.assertIn("saisissez-le", wizard.identity_message)
            self.assertEqual(delivery.state, 'to_deliver')
            wizard.recipient_id_number = 'CNI CI0012345'
            wizard.action_confirm()
            self.assertEqual(wizard.ai_decision, 'reason', "numéro non lu : à justifier")
            wizard.override_reason = "Numéro relu sur la pièce présentée."
            wizard.action_confirm()
        self.assertEqual(read.call_count, 1)
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.recipient_id_source, 'manual')


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestIdentityMobileApi(HttpCase, ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(reader.PARAM_API_KEY, 'sk-test')

    def _login(self, user):
        codes = []
        headers = {'Content-Type': 'application/json'}
        with patch.object(SecretariatMobileOtp, '_send_email',
                          lambda self, code: codes.append(code)):
            self.url_open(PREFIX + '/auth/request-otp',
                          data=json.dumps({'login': user.login}), headers=headers)
        response = self.url_open(PREFIX + '/auth/verify-otp', data=json.dumps({
            'login': user.login, 'otp': codes[0], 'install_id': 'inst-id-%s' % user.id,
            'app_version': '1.1.0'}), headers=headers)
        return response.json()['data']['token']

    def test_application_photo_puis_identite(self):
        delivery = self._print(self._check())
        token = self._login(self.sec_sp)
        auth = {'Authorization': 'Bearer %s' % token}
        result = transcription(number=delivery.check_number, amount='1 250 000',
                               payee=delivery.beneficiary)
        with patch(READ, return_value=(result, META)):
            response = self.url_open(
                PREFIX + '/discharge-checks',
                data={'delivery_ids': str(delivery.id), 'client_uuid': 'uuid-identite'},
                files={'photos': ('decharge.jpg', JPEG, 'image/jpeg')}, headers=auth)
        self.assertEqual(response.status_code, 200, response.text)
        check = response.json()['data']
        read = check['identity_read']
        self.assertEqual((read['number_display'], read['name'], read['kind']),
                         ('CNI CI0012345', 'KOUASSI Jean', 'cni'))
        self.assertEqual(check['decision'], 'confirm')
        # L'identité validée est confrontée avant la confirmation.
        response = self.url_open(
            PREFIX + '/discharge-checks/%d?delivery_ids=%d&recipient_id_number=%s' % (
                check['id'], delivery.id, 'CNI%20CI0012345'), headers=auth)
        self.assertEqual(response.json()['data']['id_result'], 'match')
        response = self.url_open(PREFIX + '/deliveries/confirm', data=json.dumps({
            'check_id': check['id'], 'delivery_ids': delivery.ids,
            'recipient_name': read['name'], 'recipient_id_number': read['number_display'],
            'recipient_id_kind': read['kind'], 'recipient_phone': ''}),
            headers=dict(auth, **{'Content-Type': 'application/json'}))
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()['data']['items'][0]
        self.assertEqual(item['recipient_id_source'], 'scan')
        self.assertEqual(item['recipient_id_source_label'], "Lue sur la décharge")
        self.assertEqual(item['recipient_id_kind'], 'cni')
        self.assertEqual(delivery.recipient_id_expiry, datetime.date(2030, 5, 12))
