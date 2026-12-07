# -*- coding: utf-8 -*-
"""Décharge pré-remplie : une page par bénéficiaire, tous ses chèques."""

from odoo import api, models


class ReportChequeDischarge(models.AbstractModel):
    _name = 'report.ivorycocoa_secretariat.report_cheque_discharge'
    _description = "Décharge de remise de chèques"

    @api.model
    def _get_report_values(self, docids, data=None):
        deliveries = self.env['secretariat.cheque.delivery'].browse(docids).exists()
        deliveries.check_access_rights('read')
        deliveries.check_access_rule('read')
        groups = {}
        for delivery in deliveries.sorted(lambda d: (d.beneficiary or '', d.check_number or '')):
            key = (delivery.partner_id.id, (delivery.beneficiary or '').strip().upper())
            groups.setdefault(key, self.env['secretariat.cheque.delivery'])
            groups[key] |= delivery
        pages = []
        for group in groups.values():
            totals = {}
            for delivery in group:
                totals.setdefault(delivery.currency_id, 0.0)
                totals[delivery.currency_id] += delivery.amount
            pages.append({
                'deliveries': group,
                'first': group[0],
                'totals': list(totals.items()),
                'company': group[0].company_id or self.env.company,
            })
        return {
            'doc_ids': deliveries.ids,
            'doc_model': 'secretariat.cheque.delivery',
            'docs': deliveries,
            'pages': pages,
        }
