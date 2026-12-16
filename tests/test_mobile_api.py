# -*- coding: utf-8 -*-
"""API de l'application mobile « Remise des chèques » (17.0.4.2.0).

Parcours complet par HTTP : code e-mail → jeton → chèques de SA destination
→ photo de la décharge (lecture simulée) → confirmation, rejouable sans
doublon. Et les refus : jeton absent ou faux, autre destination, compte sans
la fonctionnalité.
"""
import hashlib
import io
import json
from datetime import timedelta
from unittest.mock import patch

from PIL import Image

from odoo import fields
from odoo.tests.common import HttpCase, tagged

from ..hooks import MOBILE_APP_CODE, ensure_mobile_app_entry
from ..models import discharge_reader as reader
from ..models.secretariat_mobile_auth import SecretariatMobileOtp
from .test_cheque_delivery import ChequeDeliveryCommon
from .test_discharge_ai import META, READ, transcription

PREFIX = '/api/secretariat/v1'


def jpeg():
    buffer = io.BytesIO()
    Image.new('RGB', (40, 30), 'white').save(buffer, format='JPEG')
    return buffer.getvalue()


@tagged('post_install', '-at_install', 'secretariat_cheque', 'secretariat_mobile')
class TestMobileApi(HttpCase, ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(reader.PARAM_API_KEY, 'sk-test')

    def _post(self, path, payload=None, token=None):
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer %s' % token
        return self.url_open(PREFIX + path, data=json.dumps(payload or {}), headers=headers)

    def _get(self, path, token=None):
        headers = {'Authorization': 'Bearer %s' % token} if token else {}
        return self.url_open(PREFIX + path, headers=headers)

    def _login(self, user):
        codes = []
        with patch.object(SecretariatMobileOtp, '_send_email',
                          lambda self, code: codes.append(code)):
            response = self._post('/auth/request-otp', {'login': user.login})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(codes), 1)
        response = self._post('/auth/verify-otp', {
            'login': user.login, 'otp': codes[0], 'install_id': 'inst-%s' % user.id,
            'app_version': '1.0.0'})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['data']['token']

    # ------------------------------------------------------------------
    def test_parcours_complet(self):
        delivery = self._print(self._check())
        other_dest = self._print(self._check(
            self.supplier_other, secretariat_destination_id=self.dest_abj.id))
        self.assertEqual(other_dest.destination_id, self.dest_abj)
        token = self._login(self.sec_sp)

        me = self._get('/me', token).json()['data']
        self.assertEqual([d['id'] for d in me['destinations']], self.dest_sp.ids)
        self.assertTrue(me['ai_configured'])

        items = self._get('/deliveries?scope=to_deliver', token).json()['data']['items']
        ids = [item['id'] for item in items]
        self.assertIn(delivery.id, ids)
        self.assertNotIn(other_dest.id, ids, "Seulement les chèques de SA destination.")
        found = self._get('/deliveries?q=%s' % delivery.check_number, token).json()['data']
        self.assertEqual([i['id'] for i in found['items']], delivery.ids)
        self.assertEqual(self._get('/deliveries/%d' % other_dest.id, token).status_code, 403)

        response = self._post('/deliveries/receive', {'delivery_ids': delivery.ids}, token)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(delivery.received_date)

        result = transcription(number=delivery.check_number, amount='1 250 000',
                               payee=delivery.beneficiary)
        with patch(READ, return_value=(result, META)) as read:
            response = self.url_open(
                PREFIX + '/discharge-checks',
                data={'delivery_ids': str(delivery.id), 'client_uuid': 'uuid-1'},
                files={'photos': ('decharge.jpg', jpeg(), 'image/jpeg')},
                headers={'Authorization': 'Bearer %s' % token})
            self.assertEqual(response.status_code, 200, response.text)
            again = self.url_open(
                PREFIX + '/discharge-checks',
                data={'delivery_ids': str(delivery.id), 'client_uuid': 'uuid-1'},
                files={'photos': ('decharge.jpg', jpeg(), 'image/jpeg')},
                headers={'Authorization': 'Bearer %s' % token})
        self.assertEqual(read.call_count, 1, "Un envoi répété n'est pas relu.")
        check = response.json()['data']
        self.assertEqual(again.json()['data']['id'], check['id'])
        self.assertEqual(check['verdict'], 'match')
        self.assertEqual(check['decision'], 'confirm')

        payload = {'check_id': check['id'], 'delivery_ids': delivery.ids,
                   'recipient_name': 'Jean KOUASSI', 'recipient_id_number': 'CI0012345',
                   'recipient_phone': '0707070707'}
        response = self._post('/deliveries/confirm', payload, token)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(delivery.state, 'delivered')
        self.assertEqual(delivery.discharge_ai_state, 'ok')
        self.assertEqual(delivery.confirm_channel, 'mobile')
        repeat = self._post('/deliveries/confirm', payload, token)
        self.assertEqual(repeat.status_code, 200, "Confirmation rejouée sans erreur.")
        self.assertTrue(repeat.json()['data']['repeated'])

        attachment = delivery.discharge_attachment_ids[:1]
        response = self._get('/attachments/%d' % attachment.id, token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Content-Type'], 'image/jpeg')
        abj_token = self._login(self.sec_abj)
        self.assertEqual(self._get('/attachments/%d' % attachment.id, abj_token).status_code, 403)

        self._post('/auth/logout', token=token)
        self.assertEqual(self._get('/me', token).status_code, 401)

    def test_autres_cheques_du_beneficiaire_au_choix(self):
        """17.0.4.10.0 — ``same_beneficiary`` suit le réglage de la
        destination : vide quand elle ne propose pas les autres chèques."""
        first = self._print(self._check())
        second = self._print(self._check())
        token = self._login(self.sec_sp)
        data = self._get('/deliveries/%d' % first.id, token).json()['data']
        self.assertEqual([d['id'] for d in data['same_beneficiary']], second.ids)
        self.dest_sp.sudo().propose_same_beneficiary = False
        data = self._get('/deliveries/%d' % first.id, token).json()['data']
        self.assertEqual(data['same_beneficiary'], [])
        self.assertEqual(data['id'], first.id)

    def test_refus_metier_explicite(self):
        delivery = self._print(self._check())
        token = self._login(self.sec_sp)
        with patch(READ, return_value=(transcription(number='5523410'), META)):
            check = self.url_open(
                PREFIX + '/discharge-checks', data={'delivery_ids': str(delivery.id)},
                files={'photos': ('d.jpg', jpeg(), 'image/jpeg')},
                headers={'Authorization': 'Bearer %s' % token}).json()['data']
        self.assertEqual(check['decision'], 'blocked')
        response = self._post('/deliveries/confirm', {
            'check_id': check['id'], 'delivery_ids': delivery.ids,
            'recipient_name': 'X', 'reason': 'Je confirme quand même'}, token)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['error']['code'], 'BUSINESS')
        self.assertEqual(delivery.state, 'to_deliver')

    def _codes_sent_for(self, login):
        """Comptes qui reçoivent un code pour une demande avec ``login``."""
        sent = []
        self.env['secretariat.mobile.otp'].sudo().search([]).unlink()
        self.env['secretariat.mobile.rate.limit'].sudo().search([]).unlink()
        with patch.object(SecretariatMobileOtp, '_send_email',
                          lambda otp, code: sent.append(otp.user_id.login)):
            response = self._post('/auth/request-otp', {'login': login})
        self.assertEqual(response.status_code, 200, response.text)
        return sent

    def test_identifiant_exact_sans_jokers(self):
        """« % » et « _ » ne sont pas des jokers : seul le compte exact reçoit
        un code (sinon on désigne un autre compte, et chaque variante échappe
        à la limite par identifiant)."""
        for joker in ('sec%', 'sec_san_pedr_', '%', '%@test.ci', 'sec\\_san\\_pedro'):
            self.assertEqual(self._codes_sent_for(joker), [], joker)
        # Les vrais identifiants (avec « _ ») et e-mails marchent, sans casse.
        self.assertEqual(self._codes_sent_for('SEC_SAN_PEDRO'), ['sec_san_pedro'])
        self.assertEqual(self._codes_sent_for('Sec_San_Pedro@Test.ci'), ['sec_san_pedro'])
        # Un e-mail partagé par deux comptes ne désigne personne.
        self.sec_abj.email = self.sec_sp.email
        self.assertEqual(self._codes_sent_for(self.sec_sp.email), [])
        self.assertEqual(self._codes_sent_for('sec_san_pedro'), ['sec_san_pedro'])

    # ------------------------------------------------------------------
    # Banderole de mise à jour (catalogue « Applications mobiles »)
    # ------------------------------------------------------------------
    def test_mise_a_jour_sans_catalogue(self):
        if 'mobile.app' in self.env:
            self.skipTest("Catalogue des applications mobiles installé.")
        self.assertFalse(ensure_mobile_app_entry(self.env))
        me = self._get('/me', self._login(self.sec_sp)).json()['data']
        self.assertIsNone(me['update'])

    def test_mise_a_jour_proposee(self):
        if 'mobile.app' not in self.env:
            self.skipTest("Catalogue des applications mobiles absent.")
        app = ensure_mobile_app_entry(self.env)
        self.assertEqual(app.code, MOBILE_APP_CODE)
        self.assertEqual(app.package_name, 'ci.ivorycocoa.remise_cheques')
        self.assertTrue(app.group_ids)
        # Idempotent, et ne touche pas une fiche existante.
        app.name = 'Remise (renommée)'
        self.assertEqual(ensure_mobile_app_entry(self.env), app)
        self.assertEqual(app.name, 'Remise (renommée)')
        self.assertEqual(self.env['mobile.app'].sudo().search_count(
            [('code', '=', MOBILE_APP_CODE)]), 1)

        token = self._login(self.sec_sp)
        # Rien de publié : pas de banderole.
        self.assertIsNone(self._get('/me', token).json()['data']['update'])

        apk = b'PK\x03\x04' + b'apk-de-test' * 100
        attachment = self.env['ir.attachment'].create({
            'name': 'remise_cheques-v9.9.9.apk', 'raw': apk,
            'mimetype': 'application/vnd.android.package-archive'})
        Version = self.env['mobile.app.version']
        # Un faux APK : le contrôle du manifeste est propre au catalogue.
        with patch.object(type(Version), '_check_apk', lambda self: None):
            Version.sudo().create({
                'app_id': app.id, 'version': '9.9.9', 'version_code': 999,
                'apk_attachment_id': attachment.id,
                'release_notes': '<p>Banderole de mise à jour.</p>'})
        update = self._get('/me', token).json()['data']['update']
        self.assertEqual(update['version'], '9.9.9')
        self.assertEqual(update['version_code'], 999)
        self.assertEqual(update['sha256'], hashlib.sha256(apk).hexdigest())
        self.assertEqual(update['file_size'], len(apk))
        self.assertEqual(update['release_notes'], 'Banderole de mise à jour.')
        self.assertIn('/m/%s/' % MOBILE_APP_CODE, update['url'])
        # Le lien signé donne exactement le fichier publié.
        path = update['url'][update['url'].index('/m/'):]
        download = self.url_open(path)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.content, apk)
        # Réservée aux groupes de la fiche, quand elle en a.
        app.group_ids = self.env.ref('base.group_system')
        self.assertIsNone(self._get('/me', token).json()['data']['update'])

    def test_authentification(self):
        self.assertEqual(self._get('/me').status_code, 401)
        self.assertEqual(self._get('/me', 'jeton-invente').status_code, 401)
        # Compte sans la remise des chèques : même réponse, aucun code envoyé.
        sent = []
        with patch.object(SecretariatMobileOtp, '_send_email',
                          lambda self, code: sent.append(code)):
            response = self._post('/auth/request-otp', {'login': self.payment_user.login})
            unknown = self._post('/auth/request-otp', {'login': 'personne@nulle.part'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], unknown.json()['message'])
        self.assertFalse(sent)
        bad = self._post('/auth/verify-otp', {'login': self.sec_sp.login, 'otp': '000000'})
        self.assertEqual(bad.status_code, 401)
        # Fonctionnalité retirée après connexion : jeton refusé.
        token = self._login(self.sec_sp)
        self.dest_sp.user_ids = [(5, 0, 0)]
        self.sec_sp.groups_id = [(3, self.env.ref(
            'ivorycocoa_secretariat.group_secretariat_cheque').id)]
        self.assertEqual(self._get('/me', token).status_code, 403)

    def test_relances_seulement_et_avant_le_suivi(self):
        """17.0.4.9.0 : /me dit « relances seulement » ; un chèque émis avant
        la date de début du suivi n'apparaît pas sur le téléphone."""
        old = self._print(self._check(), days_ago=10)
        recent = self._print(self._check())
        self.dest_sp.with_user(self.sec_manager).write(
            {'tracking_start_date': fields.Date.today() - timedelta(days=5)})
        token = self._login(self.sec_sp)
        me = self._get('/me', token).json()['data']
        self.assertEqual(me['alert_only'], [])
        self.assertEqual(me['destinations'][0]['to_deliver'], 1)
        for scope in ('to_deliver', 'all'):
            items = self._get('/deliveries?scope=%s' % scope, token).json()['data']['items']
            self.assertEqual([i['id'] for i in items], recent.ids, scope)
        self.assertEqual(old.state, 'untracked')
        # Retirée des secrétaires, laissée en relance.
        self.dest_sp.write({'user_ids': [(5, 0, 0)],
                            'alert_user_ids': [(6, 0, self.sec_sp.ids)]})
        me = self._get('/me', token).json()['data']
        self.assertEqual(me['destinations'], [])
        self.assertEqual(me['alert_only'], [self.dest_sp.name])
