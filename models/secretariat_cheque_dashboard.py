# -*- coding: utf-8 -*-
"""Données du tableau de bord « Remise des chèques ».

Tout est lu avec les droits de l'utilisateur : la règle d'enregistrement
limite d'elle-même une secrétaire aux chèques de SES destinations. Le
Responsable du secrétariat voit toutes les destinations et peut filtrer.
"""

from datetime import timedelta

from odoo import _, api, fields, models
from odoo.tools import format_amount, format_date

#: Nombre de lignes des listes du tableau de bord.
LIST_LIMIT = 15


class SecretariatChequeDashboard(models.AbstractModel):
    _name = 'secretariat.cheque.dashboard'
    _description = "Tableau de bord — remise des chèques"

    @api.model
    def get_dashboard_data(self, destination_id=None):
        Delivery = self.env['secretariat.cheque.delivery']
        Destination = self.env['secretariat.cheque.destination']
        user = self.env.user
        is_manager = user.has_group('ivorycocoa_secretariat.group_secretariat_manager')
        today = fields.Date.context_today(self)

        # Destinations visibles : celles de la secrétaire ; toutes pour le
        # responsable ou un comptable.
        visible = Destination.browse([
            destination.id for (destination,) in Delivery._read_group(
                [], ['destination_id'])])
        own = Destination.search([('user_ids', 'in', user.ids)])
        if is_manager or user.has_group('payment_request_validation.group_payment_user'):
            destinations = Destination.search([])
        else:
            destinations = own | visible
        scope = [('destination_id', 'in', destinations.ids)]
        selected = Destination.browse(int(destination_id)) if destination_id else Destination
        if selected and selected in destinations:
            scope = [('destination_id', '=', selected.id)]
        else:
            selected = Destination

        pending = Delivery.search(scope + [('state', '=', 'to_deliver')],
                                  order='emission_date asc, id asc')
        alert = pending.filtered(lambda d: d.alert_level == 'alert')
        critical = pending.filtered(lambda d: d.alert_level == 'critical')
        not_received = pending.filtered(lambda d: not d.received_date)
        month_start = today.replace(day=1)
        delivered_month = Delivery.search(scope + [
            ('state', '=', 'delivered'), ('delivered_date', '>=', month_start)])
        last_90 = Delivery.search(scope + [
            ('state', '=', 'delivered'),
            ('delivered_date', '>=', today - timedelta(days=90))])
        without_discharge = Delivery.search_count(scope + [
            ('state', '=', 'delivered'), ('has_discharge', '=', False)])
        anomalies = Delivery.search(scope + [('cancelled_after_delivery', '=', True)])
        recent = Delivery.search(scope + [('state', '=', 'delivered')],
                                 order='delivered_date desc, id desc', limit=8)

        currency = self.env.company.currency_id

        def money(amount, cur=None):
            return format_amount(self.env, amount, cur or currency)

        def row(delivery):
            return {
                'id': delivery.id,
                'number': delivery.check_number or "—",
                'beneficiary': delivery.beneficiary or "",
                'partner_id': delivery.partner_id.id,
                'amount': money(delivery.amount, delivery.currency_id),
                'bank': delivery.bank_id.bank_acronym or delivery.bank_id.name or "",
                'emission_date': format_date(self.env, delivery.emission_date),
                'age': delivery.age_days,
                'level': delivery.alert_level,
                'destination': delivery.destination_id.name,
                'received': bool(delivery.received_date),
                'delivered_date': format_date(self.env, delivery.delivered_date),
                'recipient': delivery.recipient_name or "",
                'has_discharge': delivery.has_discharge,
                'request': delivery.payment_request_ref or "",
            }

        # Regroupement par bénéficiaire : une décharge peut couvrir tous les
        # chèques remis à la même personne.
        groups = {}
        for delivery in pending:
            key = delivery.partner_id.id or delivery.beneficiary
            group = groups.setdefault(key, {
                'partner_id': delivery.partner_id.id,
                'beneficiary': delivery.beneficiary,
                'ids': [], 'amount': 0.0, 'oldest': 0,
            })
            group['ids'].append(delivery.id)
            group['amount'] += delivery.amount
            group['oldest'] = max(group['oldest'], delivery.age_days)
        by_beneficiary = []
        for group in sorted(groups.values(), key=lambda g: (-g['oldest'], -len(g['ids']))):
            if len(group['ids']) < 2:
                continue
            by_beneficiary.append({
                'beneficiary': group['beneficiary'],
                'ids': group['ids'],
                'count': len(group['ids']),
                'amount': money(group['amount']),
                'oldest': group['oldest'],
            })
            if len(by_beneficiary) >= 8:
                break

        per_destination = []
        for destination in (selected or destinations):
            dest_pending = pending.filtered(
                lambda d, dest=destination: d.destination_id == dest)
            per_destination.append({
                'id': destination.id,
                'name': destination.name,
                'tracking_required': destination.tracking_required,
                'alert_days': destination.alert_days,
                'critical_days': destination.critical_days,
                'pending': len(dest_pending),
                'overdue': len(dest_pending.filtered(
                    lambda d: d.alert_level in ('alert', 'critical'))),
            })

        delays = last_90.mapped('delay_days')
        sees_all = is_manager or user.has_group(
            'payment_request_validation.group_payment_user')
        # Destinations dont personne ne remet les chèques : à signaler à ceux
        # qui voient tout (Responsable, comptables), tant qu'il en reste.
        unstaffed = []
        for destination in (destinations if sees_all else Destination):
            if destination.has_secretary:
                continue
            waiting = Delivery.search_count([
                ('destination_id', '=', destination.id), ('state', '=', 'to_deliver')])
            if waiting:
                unstaffed.append({'id': destination.id, 'name': destination.name,
                                  'pending': waiting})
        return {
            'user': {
                'name': user.name,
                'is_manager': is_manager,
                'has_destination': bool(own) or is_manager,
            },
            'destinations': [{'id': d.id, 'name': d.name} for d in destinations],
            'alert_only': [] if destinations else Destination._alert_only_names_for(user),
            'unstaffed': unstaffed,
            'selected_destination_id': selected.id or False,
            'per_destination': per_destination,
            'kpi': {
                'pending_count': len(pending),
                'pending_amount': money(sum(pending.mapped('amount'))),
                'alert_count': len(alert),
                'critical_count': len(critical),
                'not_received_count': len(not_received),
                'delivered_month_count': len(delivered_month),
                'delivered_month_amount': money(sum(delivered_month.mapped('amount'))),
                'average_delay': round(sum(delays) / len(delays), 1) if delays else None,
                'without_discharge_count': without_discharge,
                'anomaly_count': len(anomalies),
            },
            'overdue': [row(d) for d in (critical | alert).sorted(
                lambda d: (-d.age_days, d.id))[:LIST_LIMIT]],
            'pending': [row(d) for d in pending[:LIST_LIMIT]],
            'by_beneficiary': by_beneficiary,
            'recent': [row(d) for d in recent],
            'today': format_date(self.env, today),
        }


class SecretariatDashboardChequeSection(models.AbstractModel):
    """Bandeau « Chèques à remettre » du tableau de bord principal."""
    _name = 'secretariat.dashboard.cheque'
    _description = "Tableau de bord du secrétariat — chèques à remettre"

    @api.model
    def get_section_data(self, start, end, previous_start, previous_end):
        Delivery = self.env['secretariat.cheque.delivery']
        pending = Delivery.search([('state', '=', 'to_deliver')])
        return {
            'pending_count': len(pending),
            'overdue_count': len(pending.filtered(
                lambda d: d.alert_level in ('alert', 'critical'))),
            'critical_count': len(pending.filtered(
                lambda d: d.alert_level == 'critical')),
        }
