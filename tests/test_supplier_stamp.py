# -*- coding: utf-8 -*-
"""Cachet du fournisseur, à défaut pièce d'identité (17.0.4.12.0).

Pratique du secrétariat d'Abidjan : la décharge est la photocopie du chèque,
portant le CACHET du fournisseur et la signature du coursier venu le
retirer. Ce n'est que si le coursier n'a pas de cachet qu'on lui demande la
photocopie de sa pièce d'identité, mise sur la décharge."""
import base64
import json
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import HttpCase, TransactionCase, tagged

from ..controllers.mobile_api import PREFIX
from ..models import discharge_reader as reader
from ..models.secretariat_mobile_auth import SecretariatMobileOtp
from .test_cheque_delivery import ChequeDeliveryCommon, PDF
from .test_discharge_ai import JPEG, META, READ, transcription

B64_JPEG = base64.b64encode(JPEG).decode()
BENEFICIARY = 'COOPERATIVE SAN PEDRO TEST'


def stamp(name=BENEFICIARY, ink='applied_on_sheet', present=True, details='San Pedro'):
    return {'present': present, 'ink': ink, 'holder_name': name, 'details': details,
            'legibility': 'good'}


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestStampReading(TransactionCase):
    """Fonctions pures."""

    def test_etat_du_cachet(self):
        state = reader.stamp_state
        self.assertEqual(state(transcription(supplier_stamp=stamp())), 'applied')
        self.assertEqual(state(transcription(supplier_stamp=stamp(ink='reproduced_by_copy'))), 'copied')
        self.assertEqual(state(transcription(supplier_stamp=stamp(ink='unclear'))), 'unclear')
        self.assertEqual(state(transcription(supplier_stamp=stamp(present=False))), 'none')
        self.assertEqual(state(transcription(supplier_stamp=stamp(ink='none'))), 'none',
                         "présent mais « none » : pas de cachet")
        self.assertEqual(state(transcription(supplier_stamp=stamp('IVORY COCOA PRODUCTS SA'))),
                         'drawer', "le cachet d'ICP n'est jamais celui du fournisseur")
        self.assertEqual(state(transcription()), 'none', "lecture d'avant le cachet")
        self.assertEqual(state({}), 'none')

    def test_nom_du_cachet(self):
        result = reader.holder_name_result
        self.assertEqual(result([BENEFICIARY], 'Coopérative San-Pedro Test'), 'match')
        self.assertEqual(result(['ETS KOUAME ET FILS'], 'KOUAME & FILS SARL'), 'match')
        self.assertEqual(result(['SOCIETE COOPERATIVE AGRICOLE KAVOKIVA'], 'SCAK'), 'near',
                         "sigle des mots significatifs")
        self.assertEqual(result(['SCAK'], 'Société Coopérative Agricole de Kavokiva'), 'near')
        self.assertEqual(result(['SCAK'], 'SCAK'), 'match')
        self.assertEqual(result([BENEFICIARY], 'TRANSPORTS YAO'), 'mismatch')
        self.assertEqual(result([BENEFICIARY], ''), 'unread')
        self.assertEqual(result([], 'TRANSPORTS YAO'), 'unread')
        self.assertEqual(result(['AUTRE NOM', BENEFICIARY], BENEFICIARY), 'match',
                         "le nom du contact vaut aussi")

    def test_lecture_normalisee(self):
        read = transcription(supplier_stamp=stamp())['supplier_stamp']
        self.assertEqual((read['present'], read['ink'], read['holder_name'], read['details']),
                         (True, 'applied_on_sheet', BENEFICIARY, 'San Pedro'))
        absent = transcription(supplier_stamp=stamp(present=False))['supplier_stamp']
        self.assertEqual((absent['present'], absent['holder_name']), (False, ''))
        self.assertFalse(transcription()['supplier_stamp']['present'])

        check = reader.stamp_check(transcription(supplier_stamp=stamp()), [BENEFICIARY])
        self.assertTrue(check['proves'])
        for value in (stamp(ink='unclear'), stamp(ink='reproduced_by_copy'), stamp('TRANSPORTS YAO'),
                      stamp(''), stamp('IVORY COCOA PRODUCTS')):
            self.assertFalse(reader.stamp_check(
                transcription(supplier_stamp=value), [BENEFICIARY])['proves'], value)

    def test_consigne_et_schema(self):
        prompt = reader.SYSTEM_PROMPT
        for words in ("CACHET DU FOURNISSEUR", "COURSIER", "CACHET D'ICP", "« supplier_stamp »"):
            self.assertIn(words, prompt)
        self.assertEqual(
            sorted(reader.SCHEMA['properties']['supplier_stamp']['properties']),
            ['details', 'holder_name', 'ink', 'legibility', 'present'])
        self.assertIn('supplier_stamp', reader.SCHEMA['required'])


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestSupplierStamp(ChequeDeliveryCommon):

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

    def _read_as(self, delivery, id_number=None, **kw):
        """Par défaut : photocopie du chèque + cachet du fournisseur + signature,
        SANS pièce d'identité (la pratique d'Abidjan)."""
        kw.setdefault('supplier_stamp', stamp(delivery.beneficiary))
        return transcription(
            number=delivery.check_number,
            amount='{:,.0f}'.format(delivery.amount).replace(',', ' '),
            payee=delivery.beneficiary, id_number=id_number, **kw)

    def _scan(self, delivery, **kw):
        with patch(READ, return_value=(self._read_as(delivery, **kw), META)):
            return self._desk().desk_check(delivery.ids, self._photo())

    def _values(self, deliveries, **kw):
        values = {'delivery_ids': deliveries.ids, 'recipient_name': 'YAO Koffi (coursier)',
                  'recipient_phone': '0707070707',
                  'delivered_date': fields.Date.to_string(fields.Date.today())}
        values.update(kw)
        return values

    # ------------------------------------------------------------------
    def test_cachet_sans_piece_d_identite(self):
        delivery = self._delivery()
        check = self._scan(delivery)
        read = check['stamp_read']
        self.assertEqual((read['state'], read['name'], read['name_result'], read['proves'], read['seen']),
                         ('applied', delivery.beneficiary, 'match', True, True))
        self.assertEqual(check['decision'], 'confirm')
        self.assertFalse(check['id_required_with_stamp'])
        self.assertFalse(check['identity_read']['usable'], "pas de pièce sur la décharge")
        decided = self._desk().desk_check_decision(check['id'], delivery.ids, '', True)
        self.assertEqual(decided['decision'], 'confirm', "le cachet tient lieu de pièce")
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], supplier_stamp=True))
        self.assertEqual(done['state'], 'ok')
        self.assertTrue(delivery.discharge_stamp)
        self.assertEqual(delivery.discharge_stamp_name, delivery.beneficiary)
        self.assertFalse(delivery.recipient_id_number)
        self.assertFalse(delivery.recipient_id_source)
        self.assertEqual(delivery.recipient_name, 'YAO Koffi (coursier)')
        self.assertIn("cachet du fournisseur", delivery.message_ids[0].body)
        self.assertTrue(done['items'][0]['discharge_stamp'])

    def test_sans_cachet_la_piece_reste_exigee(self):
        delivery = self._delivery()
        check = self._scan(delivery, supplier_stamp=stamp(present=False), id_number='CI0012345')
        self.assertFalse(check['stamp_read']['proves'])
        with self.assertRaisesRegex(UserError, "Sans cachet du fournisseur"):
            self._desk().desk_confirm(self._values(delivery, check_id=check['id']))
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], recipient_id_number='CNI CI0012345'))
        self.assertEqual(done['state'], 'ok', "pièce photocopiée et conforme")
        self.assertFalse(delivery.discharge_stamp)
        self.assertEqual(delivery.recipient_id_source, 'scan')

    def test_cachet_annonce_mais_absent(self):
        delivery = self._delivery()
        check = self._scan(delivery, supplier_stamp=stamp(present=False))
        decided = self._desk().desk_check_decision(check['id'], delivery.ids, '', True)
        self.assertEqual(decided['decision'], 'reason')
        self.assertIn("aucun cachet", decided['message'])
        values = self._values(delivery, check_id=check['id'], supplier_stamp=True)
        with self.assertRaises(UserError):
            self._desk().desk_confirm(values)
        done = self._desk().desk_confirm(dict(
            values, reason="Cachet apposé au verso de la photocopie, vu au guichet."))
        self.assertEqual(done['state'], 'review', "le Responsable est averti")

    def test_cachet_d_un_autre_ou_d_icp_ou_photocopie(self):
        for value, words in ((stamp('TRANSPORTS YAO'), "TRANSPORTS YAO"),
                             (stamp('IVORY COCOA PRODUCTS'), "celui d'ICP"),
                             (stamp(ink='reproduced_by_copy'), "fait partie de la photocopie")):
            delivery = self._delivery()
            check = self._scan(delivery, supplier_stamp=value)
            self.assertFalse(check['stamp_read']['proves'], value)
            decided = self._desk().desk_check_decision(check['id'], delivery.ids, '', True)
            self.assertEqual(decided['decision'], 'reason', value)
            self.assertIn(words, decided['message'])

    def test_cachet_douteux_coche_par_la_secretaire(self):
        """Un cachet douteux ou au nom illisible n'est pas proposé d'office ;
        cochée par la secrétaire, la case suffit (pas de justification)."""
        delivery = self._delivery()
        check = self._scan(delivery, supplier_stamp=stamp(name=''))
        read = check['stamp_read']
        self.assertEqual((read['state'], read['name_result'], read['proves']),
                         ('applied', 'unread', False))
        decided = self._desk().desk_check_decision(check['id'], delivery.ids, '', True)
        self.assertEqual(decided['decision'], 'confirm')

    def test_cachet_a_un_autre_nom_accepte_par_la_destination(self):
        """Réglage « Quel que soit le nom du cachet » : un cachet apposé à un
        autre nom tient lieu de pièce, sans justification ; le cachet d'ICP
        et la photocopie ne comptent toujours pas."""
        self.dest_sp.sudo().stamp_name_policy = 'any'
        delivery = self._delivery()
        self.assertTrue(delivery._stamp_any_name())
        self.assertTrue(self._desk().desk_rules(delivery.ids)['stamp_any_name'])
        check = self._scan(delivery, supplier_stamp=stamp('TRANSPORTS YAO'))
        read = check['stamp_read']
        self.assertEqual((read['name_result'], read['proves'], read['name_waived']),
                         ('mismatch', True, True))
        decided = self._desk().desk_check_decision(check['id'], delivery.ids, '', True)
        self.assertEqual(decided['decision'], 'confirm', decided['message'])
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], supplier_stamp=True))
        self.assertEqual(done['state'], 'ok', "ni pièce ni justification")
        self.assertFalse(delivery.recipient_id_number)
        self.assertEqual(delivery.discharge_stamp_name, 'TRANSPORTS YAO')
        self.assertTrue(delivery.stamp_name_unknown, "« Reconnaître ce cachet » reste proposé")
        self.assertIn("accepté par le réglage de la destination", delivery.message_ids[0].body)
        self.assertEqual(delivery.courier_id.state, 'to_confirm',
                         "un cachet à un autre nom ne confirme pas le coursier d'office")
        for value, words in ((stamp('IVORY COCOA PRODUCTS'), "celui d'ICP"),
                             (stamp(ink='reproduced_by_copy'), "fait partie de la photocopie"),
                             (stamp(present=False), "aucun cachet")):
            other = self._delivery()
            check = self._scan(other, supplier_stamp=value)
            self.assertFalse(check['stamp_read']['proves'], value)
            decided = self._desk().desk_check_decision(check['id'], other.ids, '', True)
            self.assertEqual(decided['decision'], 'reason', value)
            self.assertIn(words, decided['message'])

    def test_cachet_au_bon_nom_avec_le_reglage(self):
        self.dest_sp.sudo().stamp_name_policy = 'any'
        delivery = self._delivery()
        check = self._scan(delivery)
        self.assertEqual((check['stamp_read']['proves'], check['stamp_read']['name_waived']),
                         (True, False))
        self.assertEqual(self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], supplier_stamp=True))['state'], 'ok')
        self.assertEqual(delivery.courier_id.state, 'confirmed', "confirmé d'office par le cachet")
        self.assertNotIn("autre nom", delivery.message_ids[0].body)

    def test_reglage_seulement_si_toutes_les_destinations(self):
        Delivery = self.env['secretariat.cheque.delivery'].sudo()
        self.dest_sp.sudo().stamp_name_policy = 'any'
        both = Delivery.new({'destination_id': self.dest_sp.id}) | \
            Delivery.new({'destination_id': self.dest_abj.id})
        self.assertFalse(both._stamp_any_name(), "l'autre destination reste stricte")
        self.dest_abj.sudo().stamp_name_policy = 'any'
        self.assertTrue(both._stamp_any_name())
        self.assertFalse(Delivery.new({})._stamp_any_name(), "sans destination : strict")

    def test_reglage_par_defaut_strict(self):
        self.assertEqual(self.dest_sp.stamp_name_policy, 'beneficiary')
        delivery = self._delivery()
        self.assertEqual(delivery._to_api()['stamp_name_policy'], 'beneficiary')
        check = self._scan(delivery, supplier_stamp=stamp('TRANSPORTS YAO'))
        self.assertFalse(check['stamp_read']['name_waived'])

    def test_reglage_restreint_a_certains_fournisseurs(self):
        dest = self.dest_sp.sudo()
        dest.write({'stamp_name_policy': 'any', 'stamp_any_scope': 'only',
                    'stamp_any_partner_ids': [(6, 0, self.supplier_other.ids)]})
        delivery = self._delivery()
        self.assertFalse(delivery._stamp_any_rule(), "fournisseur hors de la liste")
        check = self._scan(delivery, supplier_stamp=stamp('TRANSPORTS YAO'))
        self.assertFalse(check['stamp_read']['proves'])
        self.assertEqual(delivery._to_api()['stamp_name_policy'], 'beneficiary')
        dest.stamp_any_partner_ids = [(6, 0, self.supplier_sp.ids)]
        self.assertEqual(delivery._stamp_any_rule(), 'stamp')
        self.assertEqual(delivery._to_api()['stamp_name_policy'], 'any')
        dest.stamp_any_scope = 'except'
        self.assertFalse(delivery._stamp_any_rule(), "fournisseur exclu")
        dest.stamp_any_partner_ids = [(6, 0, self.supplier_other.ids)]
        self.assertEqual(delivery._stamp_any_rule(), 'stamp', "seul un autre est exclu")
        with self.assertRaisesRegex(ValidationError, "au moins un fournisseur"):
            dest.stamp_any_partner_ids = [(5, 0, 0)]

    def _confirmed_courier(self, name='YAO Koffi (coursier)'):
        return self.env['secretariat.courier'].sudo().create({
            'name': name, 'partner_id': self.supplier_sp.id, 'phone': '0707070707',
            'state': 'confirmed', 'confirmed_how': 'manager'})

    def test_cachet_a_un_autre_nom_avec_coursier_confirme_exige(self):
        self.dest_sp.sudo().write({'stamp_name_policy': 'any',
                                   'stamp_any_courier': 'confirmed'})
        delivery = self._delivery()
        self.assertTrue(self._desk().desk_rules(delivery.ids)['stamp_any_needs_courier'])
        self.assertEqual(delivery._to_api()['stamp_any_courier'], 'confirmed')
        check = self._scan(delivery, supplier_stamp=stamp('TRANSPORTS YAO'))
        read = check['stamp_read']
        self.assertEqual((read['proves'], read['courier_needed']), (True, True),
                         "case préremplie, sous réserve du coursier")
        # Personne inconnue : justification (ou pièce d'identité).
        decided = self._desk().desk_check_decision(
            check['id'], delivery.ids, '', True, 'KONE Issa', '0101010101', None)
        self.assertEqual(decided['decision'], 'reason')
        self.assertIn("coursier confirmé", decided['message'])
        self.assertTrue(decided['stamp_read']['courier_unconfirmed'])
        with self.assertRaisesRegex(UserError, "coursier confirmé"):
            self._desk().desk_confirm(self._values(
                delivery, check_id=check['id'], supplier_stamp=True,
                recipient_name='KONE Issa', recipient_phone='0101010101'))
        # Coursier confirmé : le cachet suffit.
        courier = self._confirmed_courier()
        decided = self._desk().desk_check_decision(
            check['id'], delivery.ids, '', True, '', '', courier.id)
        self.assertEqual(decided['decision'], 'confirm', decided['message'])
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], supplier_stamp=True, courier_id=courier.id))
        self.assertEqual(done['state'], 'ok')
        self.assertTrue(delivery.stamp_name_waived)
        self.assertEqual(delivery.courier_id, courier)

    def test_coursier_inconnu_justifie(self):
        self.dest_sp.sudo().write({'stamp_name_policy': 'any',
                                   'stamp_any_courier': 'confirmed'})
        delivery = self._delivery()
        check = self._scan(delivery, supplier_stamp=stamp('TRANSPORTS YAO'))
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], supplier_stamp=True,
            reason="Le fournisseur a confirmé par téléphone."))
        self.assertEqual(done['state'], 'review', "le Responsable est averti")
        self.assertFalse(delivery.stamp_name_waived)
        self.assertEqual(delivery.courier_id.state, 'to_confirm')

    def test_meme_cachet_accepte_deux_fois_a_reconnaitre(self):
        self.dest_sp.sudo().stamp_name_policy = 'any'
        activity_type = self.env.ref('ivorycocoa_secretariat.mail_activity_stamp_to_learn')
        Activity = self.env['mail.activity'].sudo()
        deliveries = self.env['secretariat.cheque.delivery']
        for _i in range(2):
            delivery = self._delivery()
            check = self._scan(delivery, supplier_stamp=stamp('TRANSPORTS YAO'))
            self._desk().desk_confirm(self._values(
                delivery, check_id=check['id'], supplier_stamp=True))
            self.assertTrue(delivery.stamp_name_waived)
            deliveries |= delivery
        domain = [('res_model', '=', deliveries._name), ('res_id', 'in', deliveries.ids),
                  ('activity_type_id', '=', activity_type.id)]
        activities = Activity.search(domain)
        self.assertTrue(activities, "proposé au Responsable au 2e passage")
        self.assertEqual(set(activities.mapped('res_id')), {deliveries[-1].id})
        self.assertIn(self.sec_manager, activities.user_id)
        # Un 3e passage ne double pas la proposition.
        third = self._delivery()
        check = self._scan(third, supplier_stamp=stamp('TRANSPORTS YAO'))
        self._desk().desk_confirm(self._values(third, check_id=check['id'], supplier_stamp=True))
        self.assertFalse(Activity.search_count([
            ('res_model', '=', third._name), ('res_id', '=', third.id),
            ('activity_type_id', '=', activity_type.id)]))
        deliveries[-1].with_user(self.sec_manager).action_learn_stamp_name()
        self.assertFalse(Activity.search(domain), "cachet reconnu : proposition close")
        self.assertFalse(third.stamp_name_unknown)

    def test_destination_qui_exige_toujours_la_piece(self):
        self.dest_sp.sudo().discharge_id_policy = 'always'
        delivery = self._delivery()
        check = self._scan(delivery)
        self.assertTrue(check['id_required_with_stamp'])
        self.assertTrue(self._desk().desk_rules(delivery.ids)['id_required_with_stamp'])
        with self.assertRaisesRegex(UserError, "même avec le cachet"):
            self._desk().desk_confirm(self._values(
                delivery, check_id=check['id'], supplier_stamp=True))
        decided = self._desk().desk_check_decision(check['id'], delivery.ids, 'CNI CI0012345', True)
        self.assertEqual(decided['decision'], 'reason', "pièce exigée mais absente de la décharge")

    def test_piece_facultative_avec_le_cachet(self):
        delivery = self._delivery()
        check = self._scan(delivery)
        with self.assertRaisesRegex(UserError, "incomplet"):
            self._desk().desk_confirm(self._values(
                delivery, check_id=check['id'], supplier_stamp=True, recipient_id_number='C12'))
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], supplier_stamp=True,
            recipient_id_number='CNI CI0012345'))
        self.assertEqual(done['state'], 'ok', "pièce saisie en plus : pas un écart")
        self.assertEqual(delivery.recipient_id_number, 'CNI CI0012345')

    def test_sans_controle_par_l_ia(self):
        self.dest_sp.sudo().discharge_ai_mode = 'off'
        delivery = self._delivery()
        files = [{'name': 'scan.pdf', 'mimetype': 'application/pdf',
                  'data': base64.b64encode(b'%PDF-1.4\n%test\n').decode()}]
        with self.assertRaises(UserError):
            self._desk().desk_confirm(self._values(delivery, files=files))
        self._desk().desk_confirm(self._values(delivery, files=files, supplier_stamp=True))
        self.assertTrue(delivery.discharge_stamp)
        self.assertFalse(delivery.discharge_stamp_name, "rien de lu")
        self.assertFalse(delivery.recipient_id_number)

    def test_controle_differe_cachet_non_vu(self):
        delivery = self._delivery()
        error = reader.DischargeReadError("API injoignable", retryable=True)
        with patch(READ, side_effect=error):
            check = self._desk().desk_check(delivery.ids, self._photo())
        done = self._desk().desk_confirm(self._values(
            delivery, check_id=check['id'], supplier_stamp=True))
        self.assertEqual(done['state'], 'pending')
        self.assertTrue(delivery.discharge_stamp)
        with patch(READ, return_value=(self._read_as(delivery, supplier_stamp=stamp(present=False)), META)):
            self.env['secretariat.cheque.delivery']._cron_verify_pending_discharges()
        self.assertEqual(delivery.discharge_ai_state, 'review')
        self.assertIn("aucun cachet", delivery.discharge_check_id.reasons)

    def test_controle_differe_cachet_conforme(self):
        delivery = self._delivery()
        error = reader.DischargeReadError("API injoignable", retryable=True)
        with patch(READ, side_effect=error):
            check = self._desk().desk_check(delivery.ids, self._photo())
        self._desk().desk_confirm(self._values(delivery, check_id=check['id'], supplier_stamp=True))
        with patch(READ, return_value=(self._read_as(delivery), META)):
            self.env['secretariat.cheque.delivery']._cron_verify_pending_discharges()
        self.assertEqual(delivery.discharge_ai_state, 'ok',
                         "cachet vu, pas de pièce : rien à signaler")

    def test_lecture_d_avant_le_cachet(self):
        """Une lecture enregistrée sans le cachet (avant 17.0.4.12.0) ne
        casse rien : pas de cachet lu."""
        delivery = self._delivery()
        result = self._read_as(delivery, id_number='CI0012345')
        result.pop('supplier_stamp')
        with patch(READ, return_value=(result, META)):
            check = self._desk().desk_check(delivery.ids, self._photo())
        self.assertEqual(check['stamp_read']['state'], 'none')
        record = self.env['secretariat.cheque.discharge.check'].browse(check['id'])
        record.sudo().write({'result_json': json.dumps({'document_kind': 'discharge_with_cheque_copy'}),
                             'stamp_state': False})
        self.assertEqual(record._stamp_read(delivery)['state'], 'none')

    def test_annulation_et_champs_proteges(self):
        delivery = self._delivery()
        check = self._scan(delivery)
        self._desk().desk_confirm(self._values(delivery, check_id=check['id'], supplier_stamp=True))
        for field, value in (('discharge_stamp', False), ('discharge_stamp_name', 'X')):
            with self.assertRaises(Exception, msg=field):
                with self.cr.savepoint():
                    delivery.with_user(self.sec_manager).write({field: value})
        delivery.with_user(self.sec_manager)._reset_to_deliver("Erreur de bénéficiaire")
        self.assertFalse(delivery.discharge_stamp)
        self.assertFalse(delivery.discharge_stamp_name)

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

    def test_assistant_coche_le_cachet_lu(self):
        delivery = self._delivery()
        wizard = self._wizard(delivery, recipient_name='YAO Koffi')
        self.assertTrue(wizard.id_required, "case non cochée : pièce exigée")
        with patch(READ, return_value=(self._read_as(delivery), META)) as read:
            action = wizard.action_confirm()
            self.assertEqual(action.get('res_id'), wizard.id, "rouvert pour validation")
            self.assertTrue(wizard.supplier_stamp)
            self.assertFalse(wizard.id_required)
            self.assertIn(delivery.beneficiary, wizard.stamp_message)
            wizard.action_confirm()
        self.assertEqual(read.call_count, 1)
        self.assertEqual(delivery.state, 'delivered')
        self.assertTrue(delivery.discharge_stamp)
        self.assertEqual(delivery.discharge_ai_state, 'ok')

    def test_assistant_nom_lu_sur_la_decharge(self):
        """Nom laissé vide : celui que le coursier a écrit est proposé."""
        delivery = self._delivery()
        wizard = self._wizard(delivery)
        with patch(READ, return_value=(self._read_as(delivery), META)):
            wizard.action_confirm()
            self.assertEqual(wizard.recipient_name, 'Jean KOUASSI')
            self.assertEqual(delivery.state, 'to_deliver')

    def test_assistant_sans_nom_ni_lecture(self):
        delivery = self._delivery()
        wizard = self._wizard(delivery)
        result = self._read_as(delivery, recipient_name_written='')
        with patch(READ, return_value=(result, META)):
            wizard.action_confirm()
            self.assertEqual(delivery.state, 'to_deliver')
            self.assertIn("Indiquez le nom", wizard.identity_message)


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestStampMobileApi(HttpCase, ChequeDeliveryCommon):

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
            'app_version': '1.2.0'}), headers=headers)
        return response.json()['data']['token']

    def test_application_cachet_sans_piece(self):
        delivery = self._print(self._check())
        auth = {'Authorization': 'Bearer %s' % self._login(self.sec_sp)}
        result = transcription(number=delivery.check_number, amount='1 250 000',
                               payee=delivery.beneficiary, id_number=None,
                               supplier_stamp=stamp(delivery.beneficiary))
        with patch(READ, return_value=(result, META)):
            response = self.url_open(
                PREFIX + '/discharge-checks',
                data={'delivery_ids': str(delivery.id), 'client_uuid': 'uuid-cachet'},
                files={'photos': ('decharge.jpg', JPEG, 'image/jpeg')}, headers=auth)
        self.assertEqual(response.status_code, 200, response.text)
        check = response.json()['data']
        self.assertTrue(check['stamp_read']['proves'])
        response = self.url_open(
            PREFIX + '/discharge-checks/%d?delivery_ids=%d&supplier_stamp=1' % (
                check['id'], delivery.id), headers=auth)
        self.assertEqual(response.json()['data']['decision'], 'confirm')
        json_headers = dict(auth, **{'Content-Type': 'application/json'})
        body = {'check_id': check['id'], 'delivery_ids': delivery.ids,
                'recipient_name': 'YAO Koffi', 'recipient_phone': ''}
        # Application d'avant le cachet (pas de « supplier_stamp ») : la
        # pièce reste exigée.
        response = self.url_open(PREFIX + '/deliveries/confirm', data=json.dumps(body),
                                 headers=json_headers)
        self.assertEqual(response.status_code, 409, response.text)
        response = self.url_open(PREFIX + '/deliveries/confirm',
                                 data=json.dumps(dict(body, supplier_stamp=True)),
                                 headers=json_headers)
        self.assertEqual(response.status_code, 200, response.text)
        item = response.json()['data']['items'][0]
        self.assertTrue(item['discharge_stamp'])
        self.assertEqual(item['id_policy'], 'no_stamp')
        self.assertEqual(item['discharge_stamp_name'], delivery.beneficiary)

    def test_application_coursier_confirme_exige(self):
        self.dest_sp.sudo().write({'stamp_name_policy': 'any',
                                   'stamp_any_courier': 'confirmed'})
        courier = self.env['secretariat.courier'].sudo().create({
            'name': 'YAO Koffi', 'partner_id': self.supplier_sp.id,
            'state': 'confirmed', 'confirmed_how': 'manager'})
        delivery = self._print(self._check())
        auth = {'Authorization': 'Bearer %s' % self._login(self.sec_sp)}
        result = transcription(number=delivery.check_number, amount='1 250 000',
                               payee=delivery.beneficiary, id_number=None,
                               supplier_stamp=stamp('TRANSPORTS YAO'))
        with patch(READ, return_value=(result, META)):
            response = self.url_open(
                PREFIX + '/discharge-checks',
                data={'delivery_ids': str(delivery.id), 'client_uuid': 'uuid-autre-nom'},
                files={'photos': ('decharge.jpg', JPEG, 'image/jpeg')}, headers=auth)
        check = response.json()['data']
        self.assertTrue(check['stamp_read']['courier_needed'])
        url = PREFIX + '/discharge-checks/%d?delivery_ids=%d&supplier_stamp=1' % (
            check['id'], delivery.id)
        data = self.url_open(url + '&recipient_name=KONE+Issa', headers=auth).json()['data']
        self.assertEqual(data['decision'], 'reason')
        data = self.url_open(url + '&recipient_name=YAO+Koffi&courier_id=%d' % courier.id,
                             headers=auth).json()['data']
        self.assertEqual(data['decision'], 'confirm', data['message'])
        json_headers = dict(auth, **{'Content-Type': 'application/json'})
        response = self.url_open(PREFIX + '/deliveries/confirm', data=json.dumps({
            'check_id': check['id'], 'delivery_ids': delivery.ids, 'supplier_stamp': True,
            'recipient_name': 'YAO Koffi', 'recipient_phone': '', 'courier_id': courier.id}),
            headers=json_headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['data']['items'][0]['stamp_name_waived'])
