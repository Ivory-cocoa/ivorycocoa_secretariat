# -*- coding: utf-8 -*-
"""Affectation des chèques à une destination (17.0.4.18.0).

Remplace l'assistant ``secretariat.cheque.destination.wizard`` : le comptable
coche des chèques, l'écran (action cliente ``secretariat_cheque_routing``)
propose une destination pour chacun, en disant POURQUOI, et il confirme.

D'où vient une suggestion, dans l'ordre :

1. le fournisseur est rattaché à une destination — sûre ;
2. les derniers chèques du fournisseur — sûre s'ils sont au moins deux et
   tous partis au même endroit, probable à partir de 80 % ;
3. les autres chèques de la même demande partent tous au même endroit —
   probable ;
4. la destination par défaut de la société — probable.

Dès la saisie d'un chèque (17.0.4.19.0), une suggestion sûre — ou, à défaut,
la destination par défaut — est inscrite d'office : voir ``_prefill``.

Seule une suggestion sûre préremplit l'écran ; une probable se propose, un
clic l'accepte. Rien n'est écrit avant « Appliquer », et toute écriture passe
par ``payment.request.check._secretariat_assign_destination`` : droits,
chèque remis ou annulé, société.
"""

from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import format_amount, format_date

#: Chèques au plus dans un même passage.
MAX_CHECKS = 500
#: Derniers chèques du fournisseur pris en compte : un fournisseur qui change
#: de secrétariat est suivi sans attendre que la moyenne bascule.
HISTORY_SIZE = 10
LIKELY_SHARE = 0.8
PAYMENT_GROUP = 'payment_request_validation.group_payment_user'
MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'


class SecretariatChequeRouting(models.AbstractModel):
    _name = 'secretariat.cheque.routing'
    _description = "Affectation des chèques à une destination"

    # ------------------------------------------------------------------
    # Suggestions
    # ------------------------------------------------------------------
    @api.model
    def _suggest(self, checks):
        """``{check.id: {'destination': record, 'level': 'sure'|'likely',
        'reason': str}}``. Un chèque absent du résultat n'a pas de suggestion.

        Lu en sudo : la suggestion ne révèle qu'un nom de destination, que le
        comptable lit déjà. Le nombre de requêtes ne dépend pas du nombre de
        chèques."""
        checks = checks.sudo().filtered(lambda c: c.partner_id and c.id)
        if not checks:
            return {}
        sources = self._sources(checks.company_id or self.env.company, checks.partner_id)
        siblings = self._request_destinations(checks, sources['destinations'])

        result = {}
        for check in checks:
            company = check.company_id or self.env.company
            found = self._from_supplier(sources, check.partner_id, company, check.id)
            if found:
                result[check.id] = found
                continue
            others = [dest for check_id, dest in siblings.get(check.payment_request_id.id, [])
                      if check_id != check.id]
            if others and len(set(others)) == 1:
                result[check.id] = {
                    'destination': others[0], 'level': 'likely',
                    'reason': _("Comme les autres chèques de la demande")}
            elif company.id in sources['default']:
                result[check.id] = {
                    'destination': sources['default'][company.id], 'level': 'likely',
                    'reason': _("Destination par défaut")}
        return result

    @api.model
    def _prefill(self, pairs, exclude_id=False):
        """Destination à inscrire dès la saisie, pour des couples
        ``(fournisseur, société)`` : ``{(fournisseur.id, société.id):
        {'destination', 'reason'}}``.

        Plus prudent que ``_suggest`` : le comptable n'a encore rien vu. Seule
        une suggestion sûre est inscrite ; à défaut, la destination par défaut
        que la société a elle-même réglée. Le reste demeure une proposition."""
        pairs = [(partner.sudo(), company.sudo()) for partner, company in pairs if partner]
        if not pairs:
            return {}
        partners = self.env['res.partner'].sudo().union(*(p for p, _c in pairs))
        companies = self.env['res.company'].sudo().union(*(c for _p, c in pairs))
        sources = self._sources(companies, partners)
        result = {}
        for partner, company in pairs:
            found = self._from_supplier(sources, partner, company, exclude_id)
            if not found or found['level'] != 'sure':
                default = sources['default'].get(company.id)
                found = default and {
                    'destination': default, 'reason': _("Destination par défaut")}
            if found:
                result[(partner.id, company.id)] = {
                    'destination': found['destination'], 'reason': found['reason']}
        return result

    @api.model
    def _sources(self, companies, partners):
        """Ce qu'il faut pour suggérer, lu une fois pour tous les chèques."""
        destinations = self.env['secretariat.cheque.destination'].sudo().search(
            [('company_id', 'in', companies.ids)])
        attached, default = {}, {}
        for destination in destinations:
            for partner in destination.partner_ids:
                attached[(destination.company_id.id, partner.id)] = destination
            if destination.is_default:
                default[destination.company_id.id] = destination
        return {'destinations': destinations, 'attached': attached, 'default': default,
                'history': self._history(partners, destinations)}

    @api.model
    def _from_supplier(self, sources, partner, company, check_id=False):
        """Rattachement (le contact, puis son entreprise), sinon historique."""
        supplier = partner.commercial_partner_id
        found = (sources['attached'].get((company.id, partner.id))
                 or sources['attached'].get((company.id, supplier.id)))
        if found:
            return {'destination': found, 'level': 'sure',
                    'reason': _("Fournisseur rattaché à cette destination")}
        return self._from_history(
            [dest for past_id, dest in sources['history'].get((company.id, supplier.id), [])
             if past_id != check_id][:HISTORY_SIZE])

    @api.model
    def _from_history(self, past):
        """Suggestion tirée des dernières destinations d'un fournisseur."""
        if not past:
            return None
        counts = defaultdict(int)
        for destination in past:
            counts[destination] += 1
        best = max(counts, key=counts.get)
        count, total = counts[best], len(past)
        if count == total:
            if total == 1:
                return {'destination': best, 'level': 'likely',
                        'reason': _("Comme son dernier chèque")}
            return {'destination': best, 'level': 'sure',
                    'reason': _("Comme ses %d derniers chèques", total)}
        if count / total >= LIKELY_SHARE:
            return {'destination': best, 'level': 'likely',
                    'reason': _("%(count)d de ses %(total)d derniers chèques",
                                count=count, total=total)}
        return None

    @api.model
    def _history(self, partners, destinations):
        """``{(société, fournisseur): [(chèque, destination), …]}``, du plus
        récent au plus ancien. Un de plus que nécessaire : le chèque évalué
        ne compte pas dans son propre historique."""
        suppliers = partners.commercial_partner_id
        if not destinations or not suppliers:
            return {}
        self.env['payment.request.check'].flush_model(
            ['partner_id', 'company_id', 'secretariat_destination_id', 'state'])
        self.env['res.partner'].flush_model(['commercial_partner_id'])
        self.env.cr.execute("""
            SELECT company_id, supplier_id, id, destination_id
              FROM (SELECT c.company_id, p.commercial_partner_id AS supplier_id, c.id,
                           c.secretariat_destination_id AS destination_id,
                           row_number() OVER (
                               PARTITION BY c.company_id, p.commercial_partner_id
                               ORDER BY c.create_date DESC, c.id DESC) AS rank
                      FROM payment_request_check c
                      JOIN res_partner p ON p.id = c.partner_id
                     WHERE p.commercial_partner_id IN %s
                       AND c.secretariat_destination_id IN %s
                       AND c.state != 'cancelled') recent
             WHERE rank <= %s
             ORDER BY rank
        """, [tuple(suppliers.ids),
              tuple(destinations.ids), HISTORY_SIZE + 1])
        history = defaultdict(list)
        for company, supplier, check_id, destination_id in self.env.cr.fetchall():
            history[(company, supplier)].append(
                (check_id, destinations.browse(destination_id)))
        return history

    @api.model
    def _request_destinations(self, checks, destinations):
        found = self.env['payment.request.check'].sudo().search([
            ('payment_request_id', 'in', checks.payment_request_id.ids),
            ('secretariat_destination_id', 'in', destinations.ids),
            ('state', '!=', 'cancelled')])
        result = defaultdict(list)
        for check in found:
            result[check.payment_request_id.id].append(
                (check.id, check.secretariat_destination_id))
        return result

    # ------------------------------------------------------------------
    # Ouverture
    # ------------------------------------------------------------------
    @api.model
    def _open_for_checks(self, checks, origin=None, title=None):
        checks = checks.sudo().filtered(lambda c: c.state != 'cancelled')
        if not checks:
            raise UserError(_("Aucun chèque actif sélectionné."))
        if len(checks) > MAX_CHECKS:
            raise UserError(_(
                "%(count)s chèques sélectionnés : c'est trop pour un seul "
                "passage (%(max)s au plus). Filtrez la liste (destination, "
                "demande, date) puis recommencez.",
                count=len(checks), max=MAX_CHECKS))
        return {
            'type': 'ir.actions.client',
            'tag': 'secretariat_cheque_routing',
            'name': title or _("Destination des chèques"),
            'target': 'new',
            'params': {'check_ids': checks.ids,
                       'origin_id': origin.id if origin else False},
            'context': {'dialog_size': 'extra-large'},
        }

    # ------------------------------------------------------------------
    # Appels de l'écran
    # ------------------------------------------------------------------
    @api.model
    def _accessible_checks(self, ids):
        """Chèques que l'utilisateur a le droit de voir, rendus en sudo.

        Un utilisateur Paiements passe par ses propres droits ; le
        Responsable du secrétariat n'a pas de droits sur les chèques : il est
        limité à ses sociétés."""
        user = self.env.user
        ids = [int(i) for i in ids or []]
        checks = self.env['payment.request.check'].browse(ids).exists()
        if self.env.su:
            return checks.sudo()
        if user.has_group(PAYMENT_GROUP):
            checks.check_access_rights('read')
            checks.check_access_rule('read')
            return checks.sudo()
        if user.has_group(MANAGER_GROUP):
            return checks.sudo().filtered(
                lambda c: (c.company_id or self.env.company) in self.env.companies)
        raise AccessError(_("L'affectation des chèques est réservée aux comptables "
                            "et au Responsable du secrétariat."))

    @api.model
    def _can_remember(self):
        return self.env['secretariat.cheque.destination'].check_access_rights(
            'write', raise_exception=False)

    @api.model
    def load(self, check_ids, origin_id=False):
        """Tout ce qu'affiche l'écran, en un appel."""
        checks = self._accessible_checks(check_ids).filtered(
            lambda c: c.state != 'cancelled')[:MAX_CHECKS]
        Destination = self.env['secretariat.cheque.destination'].sudo()
        companies = checks.company_id or self.env.company
        destinations = Destination.search([('company_id', 'in', companies.ids)])
        suggestions = self._suggest(checks)
        editor = self.env['payment.request.check']._secretariat_can_edit_destination()
        states = dict(checks._fields['state']._description_selection(self.env))
        attached = {}
        for destination in destinations:
            for partner in destination.partner_ids:
                attached[(destination.company_id.id, partner.id)] = destination.id
        rows = []
        for check in checks:
            suggestion = suggestions.get(check.id)
            supplier = check.partner_id.commercial_partner_id
            company = check.company_id or self.env.company
            current = check.secretariat_destination_id
            lock = False
            if check.secretariat_delivery_state == 'delivered':
                lock = _("Déjà remis au bénéficiaire")
            elif not editor and check.payment_request_id.state != 'draft':
                lock = _("Réservé aux comptables après la saisie de la demande")
            rows.append({
                'id': check.id,
                'number': check.check_number or '',
                'beneficiary': check.beneficiary or '',
                'supplier_id': supplier.id,
                'supplier': supplier.name or check.beneficiary or '',
                'amount': check.amount,
                'currency_id': check.currency_id.id,
                'amount_display': format_amount(self.env, check.amount, check.currency_id),
                'request_id': check.payment_request_id.id,
                'request': check.payment_request_id.reference or '',
                'bank': check.parent_bank_id.bank_acronym or check.parent_bank_id.name or '',
                'state': check.state,
                'state_label': states.get(check.state, check.state),
                'date_display': format_date(self.env, check.issue_date or check.check_date),
                'company_id': company.id,
                'current_id': current.id,
                # Une destination archivée reste affichée sous son nom.
                'current_name': current.name or '',
                'attached_id': attached.get((company.id, supplier.id), False),
                'lock': lock,
                'suggestion': {
                    'id': suggestion['destination'].id,
                    'level': suggestion['level'],
                    'reason': suggestion['reason'],
                } if suggestion else False,
            })
        currencies = {
            currency.id: {'symbol': currency.symbol, 'position': currency.position,
                          'digits': currency.decimal_places}
            for currency in checks.currency_id}
        return {
            'destinations': [{
                'id': destination.id, 'name': destination.name,
                'company_id': destination.company_id.id,
                'secretaries': ", ".join(
                    destination.user_ids.filtered('active').mapped('name')),
                'pending': destination.pending_count,
                'tracked': destination.tracking_required,
            } for destination in destinations],
            'rows': rows,
            'currencies': currencies,
            'origin_id': origin_id if origin_id in destinations.ids else False,
            'can_remember': self._can_remember(),
        }

    @api.model
    def apply(self, assignments, remember=False):
        """Applique ``[{'id', 'from', 'to'}, …]``.

        ``from`` est la destination vue à l'écran : si quelqu'un l'a changée
        entre-temps, ce chèque est laissé tel quel et signalé. Un chèque
        refusé n'empêche pas les autres."""
        wanted = {int(a['id']): (int(a.get('from') or 0), int(a.get('to') or 0))
                  for a in assignments or []}
        if len(wanted) > MAX_CHECKS:
            raise UserError(_("Trop de chèques pour un seul passage (%s au plus).", MAX_CHECKS))
        checks = self._accessible_checks(list(wanted))
        Destination = self.env['secretariat.cheque.destination'].sudo()
        skipped, groups = [], defaultdict(lambda: self.env['payment.request.check'])

        def skip(check, reason):
            skipped.append({'id': check.id, 'reason': reason,
                            'label': check.check_number or check.beneficiary or ''})

        for check in checks:
            seen, target = wanted[check.id]
            if check.secretariat_destination_id.id == target or (
                    not target and not check.secretariat_destination_id):
                continue
            if (check.secretariat_destination_id.id or 0) != seen:
                skip(check, _("destination changée entre-temps par quelqu'un d'autre"))
                continue
            groups[target] |= check

        done = self.env['payment.request.check']
        for target, group in groups.items():
            destination = Destination.browse(target).exists()
            if target and not destination.active:
                for check in group:
                    skip(check, _("cette destination n'existe plus"))
                continue
            try:
                with self.env.cr.savepoint():
                    group._secretariat_assign_destination(destination)
                done |= group
            except (UserError, AccessError, ValidationError):
                # Un refus dans le lot : chèque par chèque, pour ne laisser de
                # côté que celui qui pose problème.
                for check in group:
                    try:
                        with self.env.cr.savepoint():
                            check._secretariat_assign_destination(destination)
                        done |= check
                    except (UserError, AccessError, ValidationError) as error:
                        skip(check, error.args[0] if error.args else str(error))
        return {
            'done': len(done),
            'done_ids': done.ids,
            'skipped': skipped,
            'undo': [{'id': check.id, 'from': wanted[check.id][1],
                      'to': wanted[check.id][0]} for check in done],
            'remembered': self._remember(done) if remember else [],
        }

    @api.model
    def _remember(self, checks):
        """Rattache les fournisseurs à la destination qu'on vient de choisir :
        leurs prochains chèques la recevront dès la saisie. Un fournisseur
        réparti sur plusieurs destinations n'est pas rattaché."""
        if not self._can_remember():
            raise AccessError(_("Vous ne pouvez pas rattacher de fournisseurs "
                                "à une destination."))
        chosen = defaultdict(lambda: self.env['secretariat.cheque.destination'].sudo())
        for check in checks:
            key = (check.company_id or self.env.company, check.partner_id.commercial_partner_id)
            chosen[key] |= check.secretariat_destination_id
        # Droits de l'utilisateur, et non sudo : l'historique dit qui l'a fait.
        Destination = self.env['secretariat.cheque.destination']
        names = []
        for (company, supplier), destination in chosen.items():
            if not supplier or len(destination) != 1 or supplier in destination.partner_ids:
                continue
            for other in Destination.search([('company_id', '=', company.id),
                                             ('partner_ids', 'in', supplier.ids)]):
                other.write({'partner_ids': [fields.Command.unlink(supplier.id)]})
            Destination.browse(destination.id).write(
                {'partner_ids': [fields.Command.link(supplier.id)]})
            names.append(supplier.name)
        return names
