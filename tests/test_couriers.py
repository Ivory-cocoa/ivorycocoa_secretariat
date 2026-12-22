# -*- coding: utf-8 -*-
"""Coursiers des fournisseurs et noms du cachet (17.0.4.13.0).

Le nom du coursier ne figure pas sur la décharge : la secrétaire le lui
demande, ou le choisit parmi les coursiers habituels du fournisseur. Un
coursier pas encore confirmé qui vient sans le cachet du fournisseur
déclenche la vigilance ; un coursier écarté ne reçoit pas le chèque. Le
cachet d'un fournisseur peut porter un autre nom que sa fiche."""
import json
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import HttpCase, tagged

from ..controllers.mobile_api import PREFIX
from ..models import discharge_reader as reader
from ..models import secretariat_courier as registry
from ..models.secretariat_mobile_auth import SecretariatMobileOtp
from .test_cheque_delivery import ChequeDeliveryCommon
from .test_discharge_ai import JPEG, META, READ, transcription
from .test_supplier_stamp import B64_JPEG, stamp


class CourierCommon(ChequeDeliveryCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param(reader.PARAM_API_KEY, 'sk-test')
        cls.Courier = cls.env['secretariat.courier']
        cls.activity_type = cls.env.ref(
            'ivorycocoa_secretariat.mail_activity_courier_to_confirm')

    def _desk(self, user=None):
        return self.env['secretariat.cheque.desk'].with_user(user or self.sec_sp)

    def _delivery(self, **kw):
        delivery = self._print(self._check(**kw))
        self.assertEqual(delivery.state, 'to_deliver')
        return delivery

    def _scan(self, delivery, with_stamp=True, id_number=None, stamp_name=None):
        read = transcription(
            number=delivery.check_number,
            amount='{:,.0f}'.format(delivery.amount).replace(',', ' '),
            payee=delivery.beneficiary, id_number=id_number,
            supplier_stamp=stamp(stamp_name or delivery.beneficiary) if with_stamp
            else stamp(present=False))
        with patch(READ, return_value=(read, META)):
            return self._desk().desk_check(
                delivery.ids, [{'name': 'decharge.jpg', 'mimetype': 'image/jpeg',
                                'data': B64_JPEG}])

    def _deliver(self, delivery, name='YAO Koffi', phone='07 07 07 07 07', with_stamp=True,
                 id_number='CI0012345', **kw):
        """Remise complète par le guichet : avec le cachet, ou sans cachet
        avec la photocopie de la pièce."""
        check = self._scan(delivery, with_stamp=with_stamp,
                           id_number=None if with_stamp else id_number)
        values = {'delivery_ids': delivery.ids, 'recipient_name': name,
                  'recipient_phone': phone, 'check_id': check['id'],
                  'supplier_stamp': with_stamp,
                  'delivered_date': fields.Date.to_string(fields.Date.today())}
        if not with_stamp:
            values['recipient_id_number'] = 'CNI %s' % id_number
        values.update(kw)
        return self._desk().desk_confirm(values)

    def _activities(self, courier):
        return courier.activity_ids.filtered(lambda a: a.activity_type_id == self.activity_type)


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestCourierKeys(CourierCommon):

    def test_cles_de_rapprochement(self):
        self.assertEqual(registry.phone_key('+225 07 07 07 07 07'), '0707070707')
        self.assertEqual(registry.phone_key('00225 0707070707'), '0707070707')
        self.assertEqual(registry.phone_key('07.07.07.07.07'), '0707070707')
        self.assertEqual(registry.phone_key('0707'), '', "trop court pour identifier")
        self.assertEqual(registry.id_key('CNI n° CI 0012-345'), 'CI0012345')
        self.assertEqual(registry.id_key('123'), '')
        self.assertEqual(registry.name_key('Koffi YAO'), registry.name_key('YAO  Koffi'))
        self.assertEqual(registry.name_key("Éloi N'GUESSAN"), registry.name_key('nguessan eloi'))

    def test_meme_personne(self):
        courier = self.Courier.create({'name': 'YAO Koffi', 'partner_id': self.supplier_sp.id,
                                       'phone': '0707070707', 'id_number': 'CI0012345'})
        same = self.Courier._same_person
        couriers = self.Courier.search([('partner_id', '=', self.supplier_sp.id)])
        self.assertEqual(same(couriers, 'Koffi Yao', '', ''), courier, "ordre des mots")
        self.assertEqual(same(couriers, 'YAO Kofi', '+225 07 07 07 07 07', ''), courier,
                         "faute de frappe, même téléphone")
        self.assertEqual(same(couriers, 'Autre Nom', '', 'CNI CI 0012345'), courier,
                         "même pièce")
        self.assertFalse(same(couriers, 'YAO Kouamé', '', ''), "autre personne")
        self.assertFalse(same(couriers, 'KONE Ali', '0707070707', ''),
                         "même téléphone (bureau partagé) mais autre nom")


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestCouriers(CourierCommon):

    def test_premier_passage_avec_cachet(self):
        delivery = self._delivery()
        self._deliver(delivery)
        courier = delivery.courier_id
        self.assertTrue(courier)
        self.assertEqual((courier.name, courier.partner_id, courier.state, courier.confirmed_how),
                         ('YAO Koffi', self.supplier_sp, 'confirmed', 'stamp'),
                         "le cachet prouve que le fournisseur l'a envoyé")
        self.assertEqual(courier.phone, '07 07 07 07 07')
        self.assertFalse(delivery.courier_vigilance)
        self.assertFalse(self._activities(courier))
        self.assertEqual(courier.delivery_count, 1)
        self.assertEqual(courier.last_delivery_date, fields.Date.today())

    def test_contact_du_fournisseur_meme_registre(self):
        """Chèque libellé au contact (gérant) : le coursier est rangé sous la
        société du fournisseur."""
        self.dest_sp.sudo().write({'partner_ids': [(4, self.supplier_sp_contact.id)]})
        delivery = self._delivery(partner=self.supplier_sp_contact)
        self._deliver(delivery)
        self.assertEqual(delivery.courier_id.partner_id, self.supplier_sp)

    def test_premier_passage_sans_cachet_vigilance(self):
        delivery = self._delivery()
        status = self._desk().desk_courier_status(
            delivery.ids, 'YAO Koffi', '0707070707', 'CNI CI0012345', False)
        self.assertTrue(status['vigilance'])
        self.assertIn("Premier passage", status['message'])
        self.assertFalse(status['blocked'])
        done = self._deliver(delivery, with_stamp=False)
        self.assertEqual(done['state'], 'ok')
        courier = delivery.courier_id
        self.assertEqual(courier.state, 'to_confirm')
        self.assertEqual(courier.id_number, 'CNI CI0012345')
        self.assertTrue(delivery.courier_vigilance)
        self.assertIn("Coursier pas encore confirmé", delivery.message_ids[0].body)
        activities = self._activities(courier)
        self.assertTrue(activities)
        self.assertIn(self.sec_manager, activities.user_id)

        # Deuxième passage sans cachet : même coursier, une seule activité.
        second = self._delivery()
        self._deliver(second, name='Koffi YAO', with_stamp=False)
        self.assertEqual(second.courier_id, courier)
        self.assertTrue(second.courier_vigilance, "toujours pas confirmé")
        self.assertEqual(len(self._activities(courier)), len(activities))

        # Troisième passage AVEC le cachet : confirmé, activités closes.
        third = self._delivery()
        self._deliver(third, name='YAO Koffi')
        self.assertEqual(third.courier_id, courier)
        self.assertEqual((courier.state, courier.confirmed_how), ('confirmed', 'stamp'))
        self.assertFalse(self._activities(courier))
        self.assertFalse(third.courier_vigilance)

    def test_confirme_par_le_responsable(self):
        delivery = self._delivery()
        self._deliver(delivery, with_stamp=False)
        courier = delivery.courier_id
        with self.assertRaises(AccessError):
            courier.with_user(self.sec_sp).action_confirm_courier()
        courier.with_user(self.sec_manager).action_confirm_courier()
        self.assertEqual((courier.state, courier.confirmed_how), ('confirmed', 'manager'))
        self.assertFalse(self._activities(courier))
        second = self._delivery()
        status = self._desk().desk_courier_status(
            second.ids, 'YAO Koffi', '0707070707', 'CNI CI0012345', False)
        self.assertFalse(status['vigilance'], "confirmé : plus de vigilance")
        self._deliver(second, with_stamp=False)
        self.assertFalse(second.courier_vigilance)

    def test_fournisseur_en_personne(self):
        delivery = self._delivery()
        self._deliver(delivery, name='Coopérative San Pedro Test', with_stamp=False)
        courier = delivery.courier_id
        self.assertTrue(courier.is_supplier_self)
        self.assertEqual((courier.state, courier.confirmed_how), ('confirmed', 'supplier'))
        self.assertFalse(delivery.courier_vigilance)

    def test_coursiers_habituels_proposes(self):
        first = self._delivery()
        self._deliver(first)
        delivery = self._delivery()
        data = self._desk().desk_delivery(delivery.id)
        self.assertEqual([c['name'] for c in data['couriers']], ['YAO Koffi'])
        courier = data['couriers'][0]
        self.assertEqual(courier['phone'], '07 07 07 07 07')
        self.assertEqual((courier['state'], courier['count']), ('confirmed', 1))
        # Un autre fournisseur ne voit pas ce coursier.
        self.dest_sp.sudo().write({'partner_ids': [(4, self.supplier_other.id)]})
        other = self._delivery(partner=self.supplier_other)
        self.assertFalse(self._desk().desk_delivery(other.id)['couriers'])
        # Choisi dans la liste : rattaché à la même fiche, téléphone mis à jour.
        self._deliver(delivery, name='YAO Koffi', phone='0505050505',
                      courier_id=courier['id'])
        self.assertEqual(delivery.courier_id.id, courier['id'])
        self.assertEqual(delivery.courier_id.phone, '0505050505')
        delivery.courier_id.invalidate_recordset(['delivery_count'])
        self.assertEqual(delivery.courier_id.delivery_count, 2)

    def test_coursier_choisi_puis_autre_nom(self):
        """La secrétaire choisit un coursier puis saisit une autre personne :
        c'est la personne saisie qui compte."""
        first = self._delivery()
        self._deliver(first)
        yao = first.courier_id
        delivery = self._delivery()
        self._deliver(delivery, name='KONE Ali', phone='0101010101', courier_id=yao.id)
        self.assertNotEqual(delivery.courier_id, yao)
        self.assertEqual(delivery.courier_id.name, 'KONE Ali')

    def test_coursier_ecarte(self):
        first = self._delivery()
        self._deliver(first)
        courier = first.courier_id
        with self.assertRaises(AccessError):
            courier.with_user(self.sec_sp)._block("Inconnu du fournisseur")
        wizard = self.env['secretariat.courier.block.wizard'].with_user(self.sec_manager).create(
            {'courier_id': courier.id, 'reason': "Ne travaille plus pour le fournisseur"})
        wizard.action_block()
        self.assertEqual(courier.state, 'blocked')
        delivery = self._delivery()
        data = self._desk().desk_delivery(delivery.id)
        self.assertEqual(data['couriers'][0]['state'], 'blocked')
        self.assertIn("Ne travaille plus", data['couriers'][0]['blocked_message'])
        status = self._desk().desk_courier_status(delivery.ids, 'YAO Koffi', '', '', True)
        self.assertTrue(status['blocked'])
        # Même téléphone, nom saisi autrement : toujours refusé.
        for name, phone in (('YAO Koffi', ''), ('Koffi Y.', '+225 07 07 07 07 07')):
            with self.assertRaisesRegex(UserError, "écarté"):
                self._deliver(delivery, name=name, phone=phone)
            self.assertEqual(delivery.state, 'to_deliver')
        # Une autre personne reçoit le chèque.
        self._deliver(delivery, name='KONE Ali', phone='0101010101')
        self.assertEqual(delivery.state, 'delivered')
        # Le Responsable lève l'écart.
        courier.with_user(self.sec_manager).action_confirm_courier()
        self.assertEqual(courier.state, 'confirmed')
        self.assertFalse(courier.blocked_reason)

    def test_annulation_de_la_remise(self):
        delivery = self._delivery()
        self._deliver(delivery, with_stamp=False)
        courier = delivery.courier_id
        delivery.with_user(self.sec_manager)._reset_to_deliver("Erreur de chèque")
        self.assertFalse(delivery.courier_id)
        self.assertFalse(delivery.courier_vigilance)
        self.assertTrue(courier.exists(), "le coursier reste au registre")
        with self.assertRaises(UserError):
            delivery.with_user(self.sec_sp).write({'courier_id': courier.id})

    def test_reprise_de_l_historique(self):
        delivery = self._delivery()
        self._deliver(delivery, with_stamp=False)
        # Comme avant la mise à jour : pas de registre.
        delivery._trusted().write({'courier_id': False, 'courier_vigilance': False})
        self.Courier.sudo().search([]).mapped('activity_ids').unlink()
        self.Courier.sudo().search([]).unlink()
        self.assertEqual(self.Courier._backfill_from_history(), 1)
        courier = delivery.courier_id
        self.assertEqual((courier.name, courier.state, courier.confirmed_how),
                         ('YAO Koffi', 'confirmed', 'history'))
        self.assertFalse(self._activities(courier), "pas d'activité pour l'historique")
        self.assertEqual(self.Courier._backfill_from_history(), 0, "rejouable")

    def test_secretaire_lit_le_registre_sans_le_modifier(self):
        delivery = self._delivery()
        self._deliver(delivery)
        courier = delivery.courier_id.with_user(self.sec_sp)
        self.assertEqual(courier.name, 'YAO Koffi')
        with self.assertRaises(AccessError):
            courier.write({'state': 'confirmed'})
        with self.assertRaises(AccessError):
            self.Courier.with_user(self.sec_sp).create(
                {'name': 'X', 'partner_id': self.supplier_sp.id})


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestStampNames(CourierCommon):

    def test_nom_de_cachet_sur_la_fiche(self):
        delivery = self._delivery()
        check = self._scan(delivery, stamp_name='TRANSPORTS ET NEGOCE DU BANDAMA')
        self.assertFalse(check['stamp_read']['proves'], "cachet à un autre nom")
        self.supplier_sp.with_user(self.sec_manager)._secretariat_add_stamp_name(
            'Transports et Négoce du Bandama')
        self.assertIn('Bandama', self.supplier_sp.secretariat_stamp_names)
        check = self._scan(delivery, stamp_name='TRANSPORTS ET NEGOCE DU BANDAMA')
        self.assertTrue(check['stamp_read']['proves'], "nom de cachet de la fiche")
        # Pas de doublon.
        self.supplier_sp.with_user(self.sec_manager)._secretariat_add_stamp_name(
            'TRANSPORTS ET NEGOCE DU BANDAMA')
        self.assertEqual(len(self.supplier_sp._secretariat_stamp_names()), 1)
        with self.assertRaises(AccessError):
            self.supplier_sp.with_user(self.sec_sp)._secretariat_add_stamp_name('AUTRE')

    def test_reconnaitre_le_cachet_depuis_la_remise(self):
        delivery = self._delivery()
        self._deliver(delivery, reason="Cachet commercial du fournisseur, vérifié au téléphone")
        # Le cachet portait le bénéficiaire : rien à reconnaître.
        self.assertFalse(delivery.stamp_name_unknown)

        other = self._delivery()
        check = self._scan(other, stamp_name='TRANSPORTS ET NEGOCE DU BANDAMA')
        decided = self._desk().desk_check_decision(check['id'], other.ids, '', True)
        self.assertEqual(decided['decision'], 'reason', "cachet d'un autre nom : à justifier")
        self._desk().desk_confirm({
            'delivery_ids': other.ids, 'recipient_name': 'YAO Koffi', 'check_id': check['id'],
            'supplier_stamp': True, 'reason': "Cachet commercial, vérifié au téléphone",
            'delivered_date': fields.Date.to_string(fields.Date.today())})
        self.assertEqual(other.discharge_stamp_name, 'TRANSPORTS ET NEGOCE DU BANDAMA')
        self.assertTrue(other.stamp_name_unknown)
        with self.assertRaises(AccessError):
            other.with_user(self.sec_sp).action_learn_stamp_name()
        other.with_user(self.sec_manager).action_learn_stamp_name()
        other.invalidate_recordset(['stamp_name_unknown'])
        self.assertFalse(other.stamp_name_unknown)
        self.assertIn('BANDAMA', self.supplier_sp.secretariat_stamp_names)
        nxt = self._delivery()
        self.assertTrue(self._scan(nxt, stamp_name='TRANSPORTS ET NEGOCE DU BANDAMA')
                        ['stamp_read']['proves'])

    def test_nom_de_cachet_en_double_refuse(self):
        """Un nom de cachet n'habilite qu'un seul fournisseur (les contacts
        du même fournisseur peuvent le porter aussi)."""
        self.supplier_sp.sudo().secretariat_stamp_names = "Bandama Négoce"
        contact = self.env['res.partner'].sudo().create({
            'name': 'Agence de Soubré', 'parent_id': self.supplier_sp.id,
            'secretariat_stamp_names': "BANDAMA NEGOCE"})
        self.assertTrue(contact.secretariat_stamp_names)
        with self.assertRaisesRegex(ValidationError, "déjà celui de"):
            # Mêmes mots, dans un autre ordre.
            self.supplier_other.sudo().secretariat_stamp_names = "NEGOCE BANDAMA"

    def test_reconnaitre_un_cachet_d_un_autre_fournisseur_refuse(self):
        self.supplier_sp.sudo().secretariat_stamp_names = "Bandama Négoce"
        with self.assertRaisesRegex(ValidationError, "déjà celui de"):
            self.supplier_other.with_user(self.sec_manager)._secretariat_add_stamp_name(
                "Bandama Negoce")

    def test_nom_de_cachet_transfere_d_un_fournisseur_a_l_autre(self):
        self.supplier_sp.sudo().secretariat_stamp_names = "Bandama Négoce"
        self.supplier_sp.sudo().secretariat_stamp_names = False
        self.supplier_other.sudo().secretariat_stamp_names = "Bandama Négoce"
        self.assertEqual(self.supplier_other._secretariat_stamp_names(), ["Bandama Négoce"])

    def test_nom_de_cachet_d_icp_refuse(self):
        partner = self.supplier_sp.sudo()
        with self.assertRaisesRegex(ValidationError, "nom d'ICP"):
            partner.secretariat_stamp_names = "Sigle\nIvory Cocoa Products"
        with self.assertRaisesRegex(ValidationError, "nom d'ICP"):
            partner.secretariat_stamp_names = self.env.company.name

    def test_nom_d_un_autre_fournisseur_refuse(self):
        self.dest_abj.sudo().partner_ids = [(4, self.supplier_other.id)]
        self.assertTrue(self._print(self._check(self.supplier_other)),
                        "fournisseur connu du secrétariat")
        with self.assertRaisesRegex(ValidationError, "nom d'un autre fournisseur"):
            self.supplier_sp.sudo().secretariat_stamp_names = self.supplier_other.name.lower()

    def test_doublon_sur_sa_propre_fiche_tolere(self):
        partner = self.supplier_sp.sudo()
        partner.secretariat_stamp_names = "SIGLE SP\n\n  sigle sp  "
        self.assertEqual(len(partner._secretariat_stamp_names()), 2)

@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestCourierWizard(CourierCommon):

    def test_assistant_coursier_habituel(self):
        first = self._delivery()
        self._deliver(first, with_stamp=False)
        courier = first.courier_id
        delivery = self._delivery()
        action = delivery.with_user(self.sec_sp).action_open_confirm_wizard()
        wizard = self.env[action['res_model']].with_user(self.sec_sp).browse(action['res_id'])
        self.assertEqual(wizard.supplier_id, self.supplier_sp)
        wizard.courier_id = courier
        wizard._onchange_courier_id()
        self.assertEqual((wizard.recipient_name, wizard.recipient_phone),
                         ('YAO Koffi', '07 07 07 07 07'))
        self.assertIn("pas encore confirmé", wizard.courier_message or '')
        self.assertFalse(wizard.courier_blocked)
        wizard.supplier_stamp = True
        self.assertFalse(wizard.courier_message, "avec le cachet : pas de vigilance")


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestCourierMobileApi(HttpCase, CourierCommon):

    def _login(self, user):
        codes = []
        headers = {'Content-Type': 'application/json'}
        with patch.object(SecretariatMobileOtp, '_send_email',
                          lambda self, code: codes.append(code)):
            self.url_open(PREFIX + '/auth/request-otp',
                          data=json.dumps({'login': user.login}), headers=headers)
        response = self.url_open(PREFIX + '/auth/verify-otp', data=json.dumps({
            'login': user.login, 'otp': codes[0], 'install_id': 'inst-id-%s' % user.id,
            'app_version': '1.3.0'}), headers=headers)
        return response.json()['data']['token']

    def test_application_coursiers(self):
        first = self._delivery()
        self._deliver(first)
        courier = first.courier_id
        delivery = self._delivery()
        auth = {'Authorization': 'Bearer %s' % self._login(self.sec_sp)}
        response = self.url_open(PREFIX + '/deliveries/%d' % delivery.id, headers=auth)
        self.assertEqual(response.status_code, 200, response.text)
        couriers = response.json()['data']['couriers']
        self.assertEqual([(c['id'], c['name'], c['state']) for c in couriers],
                         [(courier.id, 'YAO Koffi', 'confirmed')])
        result = transcription(number=delivery.check_number, amount='1 250 000',
                               payee=delivery.beneficiary, id_number=None,
                               supplier_stamp=stamp(delivery.beneficiary))
        with patch(READ, return_value=(result, META)):
            response = self.url_open(
                PREFIX + '/discharge-checks',
                data={'delivery_ids': str(delivery.id), 'client_uuid': 'uuid-coursier'},
                files={'photos': ('decharge.jpg', JPEG, 'image/jpeg')}, headers=auth)
        check = response.json()['data']
        json_headers = dict(auth, **{'Content-Type': 'application/json'})
        response = self.url_open(PREFIX + '/deliveries/confirm', data=json.dumps({
            'check_id': check['id'], 'delivery_ids': delivery.ids, 'supplier_stamp': True,
            'recipient_name': 'YAO Koffi', 'recipient_phone': '0707070707',
            'courier_id': courier.id}), headers=json_headers)
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()['data']['items'][0]
        self.assertEqual(item['courier_id'], courier.id)
        self.assertEqual(item['courier_state'], 'confirmed')
        self.assertFalse(item['courier_vigilance'])

        # Coursier écarté : refus (409) avec le motif.
        courier.with_user(self.sec_manager)._block("Inconnu du fournisseur")
        other = self._delivery()
        with patch(READ, return_value=(transcription(
                number=other.check_number, amount='1 250 000', payee=other.beneficiary,
                supplier_stamp=stamp(other.beneficiary)), META)):
            check = self.url_open(
                PREFIX + '/discharge-checks',
                data={'delivery_ids': str(other.id), 'client_uuid': 'uuid-ecarte'},
                files={'photos': ('decharge.jpg', JPEG, 'image/jpeg')}, headers=auth).json()['data']
        response = self.url_open(PREFIX + '/deliveries/confirm', data=json.dumps({
            'check_id': check['id'], 'delivery_ids': other.ids, 'supplier_stamp': True,
            'recipient_name': 'YAO Koffi'}), headers=json_headers)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("Inconnu du fournisseur", response.text)
