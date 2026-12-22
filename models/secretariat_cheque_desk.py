# -*- coding: utf-8 -*-
"""Guichet de remise des chèques : l'écran guidé de la secrétaire dans Odoo.

Le guichet (action cliente ``secretariat_cheque_desk``) conduit la remise
pas à pas : trouver le chèque, dire qui le reçoit, joindre la décharge
signée (la photocopie du chèque signée par le bénéficiaire), la faire
contrôler par l'IA, confirmer.

Ce modèle ne stocke rien : il expose au guichet les MÊMES règles que
l'application mobile et l'assistant de confirmation (droits de la
destination, contrôle de la décharge, décision selon le mode de la
destination, justification, Responsable averti). Tout passe par
``secretariat.cheque.delivery`` et ``secretariat.cheque.discharge.check`` ;
rien n'est contourné ici.
"""

import base64
import binascii
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_amount, format_date

from . import discharge_reader
from .secretariat_discharge_check import (
    REASON_MIN_LENGTH, VERDICT_SELECTION, CRITERION_SELECTION)

CHEQUE_GROUP = 'ivorycocoa_secretariat.group_secretariat_cheque'
MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'
#: Un fichier de décharge (scan ou photo) : 12 Mo au plus, comme l'application.
MAX_FILE_BYTES = 12 * 1024 * 1024
#: Contrôles par l'IA d'une même personne en une heure (garde-fou du coût).
MAX_CHECKS_PER_HOUR = 30
#: Chèques listés à la fois.
PAGE_SIZE = 80
FILTERS = ('all', 'overdue', 'critical', 'not_received', 'today')


class SecretariatChequeDesk(models.AbstractModel):
    _name = 'secretariat.cheque.desk'
    _description = "Guichet de remise des chèques"

    # ------------------------------------------------------------------
    # Outils
    # ------------------------------------------------------------------
    @api.model
    def _check_desk_access(self):
        user = self.env.user
        if not (user.has_group(CHEQUE_GROUP) or user.has_group(MANAGER_GROUP)):
            raise AccessError(_("Le guichet est réservé aux secrétaires chargées "
                                "de la remise des chèques."))

    @api.model
    def _destinations(self):
        Destination = self.env['secretariat.cheque.destination']
        if self.env.user.has_group(MANAGER_GROUP):
            return Destination.search([])
        return Destination.search([('user_ids', 'in', self.env.user.ids)])

    @api.model
    def _deliveries(self, ids):
        ids = [int(i) for i in (ids or []) if str(i).isdigit()]
        deliveries = self.env['secretariat.cheque.delivery'].browse(ids).exists()
        if not deliveries or len(deliveries) != len(set(ids)):
            raise UserError(_("Chèque introuvable : la liste a peut-être changé, "
                              "actualisez le guichet."))
        deliveries.check_access_rights('read')
        deliveries.check_access_rule('read')
        return deliveries

    @api.model
    def _item(self, delivery):
        data = delivery._to_api()
        data.update({
            'amount_display': format_amount(self.env, delivery.amount, delivery.currency_id),
            'emission_display': format_date(self.env, delivery.emission_date) if delivery.emission_date else '',
            'check_date_display': format_date(self.env, delivery.check_date) if delivery.check_date else '',
            'received': bool(delivery.received_date),
        })
        return data

    @api.model
    def _total(self, deliveries):
        parts = []
        for currency in deliveries.mapped('currency_id'):
            amount = sum(deliveries.filtered(lambda d: d.currency_id == currency).mapped('amount'))
            parts.append(format_amount(self.env, amount, currency))
        return " + ".join(parts)

    # ------------------------------------------------------------------
    # Accueil et recherche
    # ------------------------------------------------------------------
    @api.model
    def desk_overview(self):
        """En-tête du guichet : destinations, compteurs, règles."""
        self._check_desk_access()
        Delivery = self.env['secretariat.cheque.delivery']
        destinations = self._destinations()
        today = fields.Date.context_today(self)
        result = []
        for destination in destinations:
            base = [('destination_id', '=', destination.id), ('state', '=', 'to_deliver')]
            result.append({
                'id': destination.id,
                'name': destination.name,
                'tracking_required': destination.tracking_required,
                'ai_mode': destination.discharge_ai_mode,
                'to_deliver': Delivery.search_count(base),
                'overdue': Delivery.search_count(base + [('alert_level', 'in', ('alert', 'critical'))]),
                'critical': Delivery.search_count(base + [('alert_level', '=', 'critical')]),
                'not_received': Delivery.search_count(base + [('received_date', '=', False)]),
            })
        delivered_today = Delivery.search_count([
            ('state', '=', 'delivered'), ('delivered_date', '=', today),
            ('destination_id', 'in', destinations.ids)])
        return {
            'user': {'name': self.env.user.name,
                     'is_manager': self.env.user.has_group(MANAGER_GROUP)},
            'today': fields.Date.to_string(today),
            'today_display': format_date(self.env, today, date_format='EEEE d MMMM y'),
            'destinations': result,
            # Rangé(e) dans « Relances aussi à » sans être secrétaire : le
            # guichet le dit, au lieu d'un « aucune destination » trompeur.
            'alert_only': ([] if destinations else self.env[
                'secretariat.cheque.destination']._alert_only_names_for(self.env.user)),
            'delivered_today': delivered_today,
            'ai_configured': bool(discharge_reader.get_config(self.env)[0]),
            'id_kinds': [{'key': key, 'label': label}
                         for key, label in discharge_reader.ID_KIND_LABELS.items()],
            'limits': {
                'max_files': discharge_reader.MAX_FILES,
                'max_file_mb': MAX_FILE_BYTES // (1024 * 1024),
                'reason_min': REASON_MIN_LENGTH,
            },
        }

    @api.model
    def desk_search(self, destination_id=False, query='', filter_key='all', limit=PAGE_SIZE):
        """Chèques à remettre, les plus anciens d'abord (les plus urgents)."""
        self._check_desk_access()
        Delivery = self.env['secretariat.cheque.delivery']
        today = fields.Date.context_today(self)
        if filter_key == 'today':
            domain = [('state', '=', 'delivered'), ('delivered_date', '=', today)]
            order = 'delivery_recorded_on desc, id desc'
        else:
            domain = [('state', '=', 'to_deliver')]
            order = 'emission_date asc, id asc'
            if filter_key == 'overdue':
                domain.append(('alert_level', 'in', ('alert', 'critical')))
            elif filter_key == 'critical':
                domain.append(('alert_level', '=', 'critical'))
            elif filter_key == 'not_received':
                domain.append(('received_date', '=', False))
        if destination_id:
            domain.append(('destination_id', '=', int(destination_id)))
        query = (query or '').strip()[:80]
        if query:
            digits = ''.join(c for c in query if c.isdigit())
            terms = [('check_number', 'ilike', query), ('beneficiary', 'ilike', query),
                     ('partner_id.name', 'ilike', query),
                     ('payment_request_ref', 'ilike', query), ('memo', 'ilike', query),
                     ('recipient_name', 'ilike', query)]
            if digits and digits != query:
                terms.append(('check_number', 'ilike', digits))
            # Douchette ou saisie « 0012345 » : les zéros de tête ne comptent pas.
            if digits and digits.lstrip('0') and digits.lstrip('0') != digits:
                terms.append(('check_number', 'ilike', digits.lstrip('0')))
            domain += ['|'] * (len(terms) - 1) + terms
        limit = max(1, min(int(limit or PAGE_SIZE), 200))
        records = Delivery.search(domain, order=order, limit=limit)
        return {
            'total': Delivery.search_count(domain),
            'items': [self._item(d) for d in records],
        }

    @api.model
    def desk_delivery(self, delivery_id, also_ids=None):
        """Le chèque choisi, ses frères (autres chèques à remettre du même
        bénéficiaire) et ce que la remise exigera.

        Quand la destination ne propose pas les autres chèques du
        bénéficiaire, seuls restent les frères que la secrétaire a demandés
        elle-même (``also_ids`` : « Tout remettre » du tableau de bord)."""
        self._check_desk_access()
        delivery = self._deliveries([delivery_id])
        Check = self.env['secretariat.cheque.discharge.check']
        proposes = delivery.destination_id.sudo().propose_same_beneficiary
        siblings = Check._candidates(delivery, force=True) - delivery
        if not proposes:
            asked = {int(i) for i in (also_ids or []) if str(i).isdigit()}
            siblings = siblings.filtered(lambda d: d.id in asked)
        return {
            'delivery': self._item(delivery),
            # Coursiers habituels du fournisseur (et ceux qui sont écartés).
            'couriers': self.env['secretariat.courier']._for_deliveries(delivery),
            'siblings': [self._item(d) for d in siblings],
            'proposes_siblings': proposes,
            'ai_active': bool(Check._ai_active(delivery)),
            'can_act': self._can_act(delivery),
        }

    @api.model
    def _can_act(self, deliveries):
        try:
            deliveries._check_user_can_act()
        except AccessError:
            return False
        return True

    @api.model
    def desk_rules(self, delivery_ids):
        """Ce qu'exige la remise de ces chèques ensemble."""
        self._check_desk_access()
        deliveries = self._deliveries(delivery_ids)
        Check = self.env['secretariat.cheque.discharge.check']
        emitted = [d.emission_date for d in deliveries if d.emission_date]
        return {
            'ai_active': bool(Check._ai_active(deliveries)),
            'discharge_required': any(deliveries.mapped('tracking_required')),
            'total_display': self._total(deliveries),
            'count': len(deliveries),
            # La remise ne peut précéder l'émission d'aucun des chèques.
            'min_date': fields.Date.to_string(max(emitted)) if emitted else False,
            # Avec le cachet du fournisseur, la pièce d'identité n'est
            # exigée que si une destination la veut à chaque remise.
            'id_required_with_stamp': deliveries._id_required(True),
            # Tout cachet apposé suffit, quel que soit son nom (avec un
            # coursier confirmé si la destination l'exige).
            'stamp_any_name': deliveries._stamp_any_name(),
            'stamp_any_needs_courier': any(
                d._stamp_any_rule() == 'confirmed' for d in deliveries),
        }

    @api.model
    def desk_courier_status(self, delivery_ids, name='', phone='', id_number='',
                            stamp=False, courier_id=None):
        """Ce que le registre des coursiers dit de la personne saisie, avant
        la confirmation : écartée (la remise sera refusée), à confirmer et
        sans cachet (vigilance), ou connue."""
        self._check_desk_access()
        deliveries = self._deliveries(delivery_ids)
        Courier = self.env['secretariat.courier']
        status = {'blocked': False, 'vigilance': False, 'known': False, 'message': '',
                  'couriers': Courier._for_deliveries(deliveries)}
        messages = []
        for supplier, group in deliveries._by_supplier().items():
            one = Courier._status(
                supplier, name, phone, id_number, bool(stamp),
                expected_names=[n for d in group for n in d._stamp_expected_names(agents=False)],
                courier_id=int(courier_id) if courier_id else None)
            status['blocked'] = status['blocked'] or one['blocked']
            status['vigilance'] = status['vigilance'] or one['vigilance']
            status['known'] = status['known'] or one['known']
            if one['message']:
                messages.append(one['message'])
        status['message'] = "\n".join(dict.fromkeys(messages))
        return status

    @api.model
    def desk_acknowledge(self, delivery_ids):
        """Accuser réception au secrétariat (chèque arrivé de la comptabilité)."""
        self._check_desk_access()
        deliveries = self._deliveries(delivery_ids)
        todo = deliveries.filtered(lambda d: d.state == 'to_deliver' and not d.received_date)
        if todo:
            todo.action_acknowledge_receipt()
        return {'count': len(todo), 'items': [self._item(d) for d in deliveries]}

    # ------------------------------------------------------------------
    # Contrôle de la décharge
    # ------------------------------------------------------------------
    @api.model
    def _decode_files(self, files):
        """Fichiers envoyés par le guichet : ``[{name, mimetype, data}]``,
        ``data`` en base64. Contrôles de format, de nombre et de taille."""
        files = files or []
        if len(files) > discharge_reader.MAX_FILES:
            raise UserError(_("%d fichiers au plus par décharge.", discharge_reader.MAX_FILES))
        decoded = []
        for item in files:
            name = (item.get('name') or 'decharge').strip()[:120]
            mimetype = (item.get('mimetype') or '').strip().lower()
            if not (mimetype.startswith('image/') or mimetype == 'application/pdf'):
                raise UserError(_("« %s » n'est ni une photo ni un PDF : joignez le scan "
                                  "ou la photo de la décharge signée.", name))
            try:
                raw = base64.b64decode(item.get('data') or '', validate=True)
            except (binascii.Error, ValueError):
                raise UserError(_("Le fichier « %s » est illisible : joignez-le de nouveau.", name))
            if not raw:
                raise UserError(_("Le fichier « %s » est vide.", name))
            if len(raw) > MAX_FILE_BYTES:
                raise UserError(_("« %(name)s » dépasse %(max)d Mo : scannez en 200 ou 300 ppp, "
                                  "ou en JPEG.", name=name, max=MAX_FILE_BYTES // (1024 * 1024)))
            if mimetype == 'application/pdf' and not discharge_reader.is_pdf(raw):
                raise UserError(_("« %s » n'est pas un vrai PDF.", name))
            decoded.append((name, raw, mimetype))
        return decoded

    @api.model
    def _check_payload(self, check, deliveries, id_number=None, stamp=None, courier=None):
        data = check._to_api(deliveries, id_number, stamp, courier)
        verdicts = dict(VERDICT_SELECTION)
        criteria = dict(CRITERION_SELECTION)
        by_id = {line.delivery_id.id: line for line in check.line_ids}
        rows = []
        # Chèques choisis d'abord, puis ceux que la photo a aussi reconnus.
        for delivery in deliveries | check.line_ids.delivery_id:
            line = by_id.get(delivery.id)
            rows.append({
                'delivery_id': delivery.id,
                'chosen': delivery in deliveries,
                'to_deliver': delivery.state == 'to_deliver',
                'expected': {
                    'number': delivery.check_number or '',
                    'amount': format_amount(self.env, delivery.amount, delivery.currency_id),
                    'payee': delivery.beneficiary or '',
                },
                'read': {
                    'number': line.number_read if line else '',
                    'amount': line.amount_read if line else '',
                    'payee': line.payee_read if line else '',
                },
                'result': {
                    'number': (line.number_result or 'unread') if line else 'unread',
                    'amount': (line.amount_result or 'unread') if line else 'unread',
                    'payee': (line.payee_result or 'unread') if line else 'unread',
                },
                'result_labels': {
                    key: criteria.get((getattr(line, key + '_result') or 'unread') if line else 'unread', '')
                    for key in ('number', 'amount', 'payee')},
                'verdict': line.verdict if line else 'unavailable',
                'verdict_label': verdicts.get(line.verdict, '') if line else '',
                'reasons': line.reasons if line else '',
            })
        data.update({
            'rows': rows,
            'suggested': [self._item(d) for d in check._suggested_deliveries(deliveries)],
            'reason_min': REASON_MIN_LENGTH,
            'total_display': self._total(deliveries),
        })
        return data

    @api.model
    def desk_check(self, delivery_ids, files, id_number=None):
        """Lit la décharge par l'IA et la confronte aux chèques choisis.

        La réponse porte ``identity_read`` : l'identité de la personne qui
        reçoit le chèque, lue sur la photocopie de sa pièce — le guichet en
        préremplit l'étape « Qui le reçoit ». ``id_number`` (facultatif) :
        pièce déjà saisie, confrontée à celle lue."""
        self._check_desk_access()
        deliveries = self._deliveries(delivery_ids)
        decoded = self._decode_files(files)
        if not decoded:
            raise UserError(_("Joignez le scan ou la photo de la décharge signée."))
        Check = self.env['secretariat.cheque.discharge.check']
        if not Check._ai_active(deliveries):
            raise UserError(_("Le contrôle par l'IA n'est pas actif pour ces chèques : "
                              "confirmez directement la remise."))
        since = fields.Datetime.now() - timedelta(hours=1)
        if Check.sudo().search_count([('user_id', '=', self.env.uid),
                                      ('create_date', '>=', since)]) >= MAX_CHECKS_PER_HOUR:
            raise UserError(_("Trop de contrôles en une heure : patientez un peu, ou "
                              "voyez le Responsable du secrétariat."))
        check = Check._create_and_run(deliveries, decoded, channel='web')
        return self._check_payload(check, deliveries, id_number)

    @api.model
    def desk_check_decision(self, check_id, delivery_ids, id_number=None, stamp=None,
                            name=None, phone=None, courier_id=None):
        """Décision recalculée quand la secrétaire ajoute un chèque reconnu
        sur la même décharge, ou valide « qui le reçoit » (cachet du
        fournisseur annoncé, pièce d'identité saisie, personne : nom,
        téléphone, coursier choisi)."""
        self._check_desk_access()
        check = self._own_check(check_id)
        deliveries = self._deliveries(delivery_ids)
        courier = {'name': name, 'phone': phone, 'id_number': id_number,
                   'courier_id': courier_id} if (name or courier_id) else None
        return self._check_payload(check, deliveries, id_number,
                                   None if stamp is None else bool(stamp), courier)

    @api.model
    def _own_check(self, check_id):
        check = self.env['secretariat.cheque.discharge.check'].browse(int(check_id or 0)).exists()
        if not check:
            raise UserError(_("Contrôle introuvable : reprenez la décharge."))
        if check.sudo().user_id != self.env.user and not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Ce contrôle a été fait par une autre personne."))
        return check

    # ------------------------------------------------------------------
    # Confirmation
    # ------------------------------------------------------------------
    @api.model
    def desk_confirm(self, values):
        """Confirme la remise. ``values`` : ``delivery_ids``, ``delivered_date``,
        ``recipient_name``, ``recipient_id_number``, ``recipient_phone``,
        ``supplier_stamp`` (la décharge porte le cachet du fournisseur),
        ``courier_id`` (coursier choisi parmi les coursiers habituels),
        ``note``, puis soit ``check_id`` (décharge contrôlée par l'IA, avec
        ``reason`` si la règle l'exige), soit ``files`` (contrôle inactif)."""
        self._check_desk_access()
        values = values or {}
        deliveries = self._deliveries(values.get('delivery_ids'))
        try:
            delivered_date = fields.Date.to_date(values.get('delivered_date')) \
                or fields.Date.context_today(self)
        except ValueError:
            raise UserError(_("Date de remise invalide."))
        recipient_name = (values.get('recipient_name') or '').strip()
        id_number = (values.get('recipient_id_number') or '').strip() or False
        id_kind = (values.get('recipient_id_kind') or '').strip() or False
        phone = (values.get('recipient_phone') or '').strip() or False
        stamp = bool(values.get('supplier_stamp'))
        courier_id = values.get('courier_id')
        courier_id = int(courier_id) if str(courier_id or '').isdigit() else None
        note = (values.get('note') or '').strip() or False
        Check = self.env['secretariat.cheque.discharge.check']
        result = {'state': 'none', 'verdict': False}
        if values.get('check_id'):
            check = self._own_check(values['check_id'])
            result = check._confirm(
                deliveries, delivered_date, recipient_name,
                recipient_id_number=id_number, recipient_phone=phone,
                reason=values.get('reason') or False, note=note,
                recipient_id_kind=id_kind, supplier_stamp=stamp, courier_id=courier_id)
        else:
            uploads = [(name, base64.b64encode(raw), mimetype)
                       for name, raw, mimetype in self._decode_files(values.get('files'))]
            if uploads and Check._ai_active(deliveries):
                # Même règle que l'assistant : une décharge jointe passe
                # d'abord par le contrôle.
                raise UserError(_("Faites d'abord contrôler la décharge (étape « Contrôle »)."))
            deliveries._confirm_delivery(
                delivered_date, recipient_name, id_number, phone, uploads, note=note,
                identity={'kind': id_kind, 'source': 'manual'}, supplier_stamp=stamp,
                courier_id=courier_id)
        deliveries.invalidate_recordset()
        return {
            **result,
            'items': [self._item(d) for d in deliveries],
            'total_display': self._total(deliveries),
            'delivered_date_display': format_date(self.env, delivered_date),
        }
