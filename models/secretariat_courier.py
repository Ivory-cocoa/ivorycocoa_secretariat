# -*- coding: utf-8 -*-
"""Coursiers des fournisseurs : qui vient retirer les chèques.

Au secrétariat, le chèque est le plus souvent retiré par le coursier du
fournisseur. Son nom ne figure pas sur la décharge : la secrétaire le lui
demande. Chaque remise confirmée enrichit ce registre (nom, téléphone,
pièce d'identité) ; la remise suivante propose les coursiers habituels du
fournisseur, et la vigilance porte sur les autres :

* coursier inconnu (ou pas encore confirmé) qui vient SANS le cachet du
  fournisseur → la secrétaire est prévenue avant de confirmer, et les
  Responsables reçoivent l'activité « Coursier à confirmer » : un appel au
  fournisseur, puis « Confirmé » ou « Écarté » ;
* venu avec le cachet du fournisseur, le coursier est confirmé d'office :
  le cachet prouve que le fournisseur l'a envoyé ;
* coursier écarté par le Responsable → la remise lui est refusée, même si
  son nom est saisi autrement (même pièce ou même téléphone).

Un coursier appartient à UN fournisseur (sa société : ``commercial_partner_id``).
"""

import re

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date

from . import discharge_reader

MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'
#: Deux noms désignent la même personne à partir de cette ressemblance.
SAME_NAME = 0.9
#: Avec le même téléphone, une ressemblance moindre suffit (faute de frappe).
SAME_NAME_WITH_PHONE = 0.7
#: Un numéro de pièce n'identifie qu'à partir de cette longueur.
ID_KEY_MIN = 5
#: Un téléphone n'identifie qu'à partir de 8 chiffres.
PHONE_KEY_MIN = 8

COURIER_STATES = [
    ('to_confirm', "À confirmer"),
    ('confirmed', "Confirmé"),
    ('blocked', "Écarté"),
]
CONFIRMED_HOW = [
    ('stamp', "Venu avec le cachet du fournisseur"),
    ('manager', "Confirmé par le Responsable"),
    ('history', "Repris de l'historique des remises"),
    ('supplier', "Le fournisseur lui-même"),
]


def phone_key(value):
    """Téléphone comparable : chiffres seuls, sans l'indicatif de la Côte
    d'Ivoire (225 / 00225), les 10 derniers chiffres."""
    digits = re.sub(r'\D', '', value or '')
    for prefix in ('00225', '225'):
        if digits.startswith(prefix) and len(digits) - len(prefix) >= PHONE_KEY_MIN:
            digits = digits[len(prefix):]
            break
    return digits[-10:] if len(digits) >= PHONE_KEY_MIN else ''


def id_key(value):
    key = discharge_reader.id_number_key(value)
    return key if len(key) >= ID_KEY_MIN else ''


def name_key(value):
    """Nom comparable, mots triés ; « N’Guessan » = « NGuessan »."""
    value = re.sub(r"[’'`]", '', value or '')
    return ' '.join(sorted(discharge_reader.normalize_name(value)))


class SecretariatCourier(models.Model):
    _name = 'secretariat.courier'
    _description = "Coursier d'un fournisseur"
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'last_delivery_date desc, id desc'

    name = fields.Char(string="Nom et prénoms", required=True, tracking=True)
    partner_id = fields.Many2one(
        'res.partner', string="Fournisseur", required=True, index=True,
        ondelete='restrict', tracking=True,
        help="Le fournisseur (sa société) pour le compte duquel il retire "
             "les chèques.")
    phone = fields.Char(string="Téléphone", tracking=True)
    id_kind = fields.Selection(
        lambda self: list(discharge_reader.ID_KIND_LABELS.items()),
        string="Type de pièce", tracking=True)
    id_number = fields.Char(string="Pièce d'identité", tracking=True)
    state = fields.Selection(
        COURIER_STATES, string="Statut", default='to_confirm', required=True,
        index=True, tracking=True,
        help="« À confirmer » : venu sans le cachet du fournisseur, et pas "
             "encore confirmé par le Responsable (un appel au fournisseur). "
             "« Écarté » : la remise lui est refusée.")
    confirmed_how = fields.Selection(
        CONFIRMED_HOW, string="Confirmé par", readonly=True, tracking=True)
    is_supplier_self = fields.Boolean(
        string="Le fournisseur lui-même", readonly=True,
        help="Son nom est celui du fournisseur : il vient en personne.")
    blocked_reason = fields.Text(string="Motif de l'écart", readonly=True, tracking=True)
    blocked_by_id = fields.Many2one('res.users', string="Écarté par", readonly=True)
    blocked_on = fields.Date(string="Écarté le", readonly=True)
    delivery_ids = fields.One2many(
        'secretariat.cheque.delivery', 'courier_id', string="Chèques retirés")
    delivery_count = fields.Integer(string="Chèques", compute='_compute_delivery_count')
    first_delivery_date = fields.Date(string="Premier retrait", readonly=True)
    last_delivery_date = fields.Date(string="Dernier retrait", readonly=True, index=True)
    note = fields.Text(string="Observations")
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company', default=lambda self: self.env.company, index=True)
    # Clés de rapprochement (nom sans accents ni mots vides, chiffres du
    # téléphone, numéro de pièce sans type ni ponctuation).
    name_key = fields.Char(compute='_compute_keys', store=True, index=True)
    phone_key = fields.Char(compute='_compute_keys', store=True, index=True)
    id_key = fields.Char(compute='_compute_keys', store=True, index=True)

    @api.depends('name', 'phone', 'id_number')
    def _compute_keys(self):
        for courier in self:
            courier.name_key = name_key(courier.name)
            courier.phone_key = phone_key(courier.phone)
            courier.id_key = id_key(courier.id_number)

    def _compute_delivery_count(self):
        groups = self.env['secretariat.cheque.delivery'].sudo()._read_group(
            [('courier_id', 'in', self.ids)], ['courier_id'], ['__count'])
        counts = {courier.id: count for courier, count in groups}
        for courier in self:
            courier.delivery_count = counts.get(courier.id, 0)

    @api.depends('name', 'partner_id')
    def _compute_display_name(self):
        for courier in self:
            courier.display_name = "%s (%s)" % (courier.name, courier.partner_id.name) \
                if courier.partner_id else courier.name

    # ------------------------------------------------------------------
    # Rapprochement
    # ------------------------------------------------------------------
    @api.model
    def _supplier(self, partner):
        return partner.commercial_partner_id if partner else partner

    @api.model
    def _candidates(self, partner):
        """Coursiers d'un fournisseur (écartés compris)."""
        supplier = self._supplier(partner)
        if not supplier:
            return self.browse()
        return self.sudo().search([('partner_id', '=', supplier.id)])

    @api.model
    def _same_person(self, couriers, name, phone, id_number):
        """Le coursier de ``couriers`` qui est cette personne : même pièce,
        sinon même téléphone et nom proche, sinon même nom."""
        keys = id_key(id_number), phone_key(phone), name_key(name)
        if keys[0]:
            found = couriers.filtered(lambda c: c.id_key == keys[0])
            if found:
                return found[:1]
        if keys[1]:
            found = couriers.filtered(
                lambda c: c.phone_key == keys[1]
                and discharge_reader.name_similarity(c.name, name) >= SAME_NAME_WITH_PHONE)
            if found:
                return found[:1]
        if keys[2]:
            found = couriers.filtered(lambda c: c.name_key == keys[2])
            if not found:
                found = couriers.filtered(
                    lambda c: discharge_reader.name_similarity(c.name, name) >= SAME_NAME
                    and discharge_reader.name_similarity(name, c.name) >= SAME_NAME)
            if found:
                return found[:1]
        return self.browse()

    @api.model
    def _blocked_for(self, partner, name, phone, id_number):
        """Coursier écarté qui ressemble à cette personne : même pièce, même
        téléphone, ou même nom — un nom saisi autrement ne suffit pas à
        passer."""
        blocked = self._candidates(partner).filtered(lambda c: c.state == 'blocked')
        if not blocked:
            return blocked
        keys = id_key(id_number), phone_key(phone), name_key(name)
        return blocked.filtered(
            lambda c: (keys[0] and c.id_key == keys[0])
            or (keys[1] and c.phone_key == keys[1])
            or (keys[2] and (c.name_key == keys[2] or discharge_reader.name_similarity(
                c.name, name) >= SAME_NAME)))

    @api.model
    def _is_supplier_name(self, partner, name, expected_names):
        names = list(expected_names or [])
        if partner:
            names.append(self._supplier(partner).name)
        return discharge_reader.holder_name_result(
            [n for n in names if n], name) == 'match'

    @api.model
    def _status(self, partner, name, phone='', id_number='', stamp=False,
                expected_names=None, courier_id=None):
        """Ce que le registre dit de cette personne, pour ce fournisseur,
        AVANT la remise : connu ? confirmé ? écarté ? vigilance ?"""
        supplier = self._supplier(partner)
        result = {'courier_id': False, 'known': False, 'state': False,
                  'blocked': False, 'vigilance': False, 'supplier_self': False,
                  'message': ''}
        if not supplier or not (name or '').strip():
            return result
        blocked = self._blocked_for(supplier, name, phone, id_number)
        if blocked:
            courier = blocked[:1]
            result.update(courier_id=courier.id, known=True, state='blocked',
                          blocked=True, message=courier._blocked_message())
            return result
        couriers = self._candidates(supplier).filtered(lambda c: c.state != 'blocked')
        courier = couriers.filtered(lambda c: c.id == courier_id) if courier_id else couriers.browse()
        if courier and discharge_reader.name_similarity(courier.name, name) < SAME_NAME_WITH_PHONE:
            courier = couriers.browse()  # la secrétaire a changé de personne
        courier = courier or self._same_person(couriers, name, phone, id_number)
        supplier_self = self._is_supplier_name(supplier, name, expected_names)
        result.update(courier_id=courier.id or False, known=bool(courier),
                      state=courier.state or False, supplier_self=supplier_self)
        if not stamp and not supplier_self and courier.state != 'confirmed':
            result['vigilance'] = True
            result['message'] = (_(
                "%(name)s n'est pas encore confirmé comme coursier de %(supplier)s, "
                "et la décharge ne porte pas le cachet du fournisseur : vérifiez "
                "bien sa pièce d'identité. En cas de doute, appelez le fournisseur. "
                "Le Responsable du secrétariat sera averti.",
                name=courier.name, supplier=supplier.name) if courier else _(
                "Premier passage de %(name)s pour %(supplier)s, sans le cachet du "
                "fournisseur : vérifiez bien sa pièce d'identité. En cas de doute, "
                "appelez le fournisseur. Le Responsable du secrétariat sera averti.",
                name=name.strip(), supplier=supplier.name))
        return result

    def _blocked_message(self):
        self.ensure_one()
        message = _("%(name)s a été écarté par le Responsable du secrétariat pour "
                    "%(supplier)s%(date)s : ne lui remettez pas le chèque.",
                    name=self.name, supplier=self.partner_id.name,
                    date=(_(" le %s", format_date(self.env, self.blocked_on))
                          if self.blocked_on else ''))
        if self.blocked_reason:
            message += " " + _("Motif : %s", self.blocked_reason)
        return message + " " + _("Appelez le fournisseur ou le Responsable.")

    @api.model
    def _record_visit(self, partner, name, phone, id_number, id_kind, stamp, delivered_date,
                  expected_names=None, courier_id=None, history=False,
                  stamp_confirms=None):
        """Enregistre le passage de cette personne pour ce fournisseur et
        rend ``(coursier, vigilance)``. Écarté → UserError.

        ``stamp_confirms`` : le cachet confirme-t-il le coursier ? Par défaut
        oui s'il y a un cachet ; non pour un cachet à un autre nom que le
        fournisseur (accepté par le réglage de la destination, il ne prouve
        pas que CE fournisseur a envoyé cette personne)."""
        if stamp_confirms is None:
            stamp_confirms = stamp
        supplier = self._supplier(partner)
        name = (name or '').strip()
        if not supplier or not name:
            return self.browse(), False
        status = self._status(supplier, name, phone, id_number, stamp,
                              expected_names, courier_id)
        if status['blocked'] and not history:
            raise UserError(status['message'])
        Courier = self.sudo()
        courier = Courier.browse(status['courier_id']) if status['courier_id'] else Courier
        phone = (phone or '').strip()
        id_number = (id_number or '').strip()
        if not courier:
            courier = Courier.create({
                'name': name,
                'partner_id': supplier.id,
                'phone': phone or False,
                'id_number': id_number or False,
                'id_kind': id_kind or False,
                'is_supplier_self': status['supplier_self'],
                'first_delivery_date': delivered_date,
                'last_delivery_date': delivered_date,
                'company_id': self.env.company.id,
            })
        else:
            values = {}
            if phone and phone_key(phone) != courier.phone_key:
                values['phone'] = phone
            if id_number and id_key(id_number) != courier.id_key:
                values.update(id_number=id_number, id_kind=id_kind or False)
            if not courier.last_delivery_date or delivered_date > courier.last_delivery_date:
                values['last_delivery_date'] = delivered_date
            if not courier.first_delivery_date or delivered_date < courier.first_delivery_date:
                values['first_delivery_date'] = delivered_date
            if values:
                courier.write(values)
        if courier.state == 'to_confirm':
            how = 'history' if history else 'stamp' if stamp_confirms else \
                'supplier' if status['supplier_self'] else False
            if how:
                courier.write({'state': 'confirmed', 'confirmed_how': how})
                courier._close_confirm_activities(_("Confirmé : %s", dict(CONFIRMED_HOW)[how]))
        vigilance = bool(status['vigilance']) and not history
        return courier.with_env(self.env), vigilance

    # ------------------------------------------------------------------
    # Vigilance : les Responsables confirment ou écartent
    # ------------------------------------------------------------------
    def _activity_type(self):
        return self.env.ref('ivorycocoa_secretariat.mail_activity_courier_to_confirm',
                            raise_if_not_found=False)

    def _ask_confirmation(self, deliveries):
        """Activité « Coursier à confirmer » pour les Responsables (une seule
        par coursier tant qu'elle est ouverte)."""
        activity_type = self._activity_type()
        root = self.env.ref('base.user_root')
        managers = self.env.ref(MANAGER_GROUP).sudo().users.filtered(
            lambda u: not u.share and u.active and u != root)
        for courier in self.sudo():
            open_ = courier.activity_ids.filtered(
                lambda a: activity_type and a.activity_type_id == activity_type)
            note = Markup("<p>%s</p>") % _(
                "%(name)s a retiré %(cheques)s pour %(supplier)s, sans le cachet du "
                "fournisseur. Appelez le fournisseur pour confirmer que c'est bien "
                "son coursier, puis « Confirmer » ou « Écarter » sur la fiche du coursier.",
                name=courier.name, supplier=courier.partner_id.name,
                cheques=", ".join(deliveries.mapped('name')) or _("un chèque"))
            if courier.phone or courier.id_number:
                note += Markup("<p>%s</p>") % " · ".join(filter(None, [
                    _("Tél. %s", courier.phone) if courier.phone else '',
                    _("Pièce n° %s", courier.id_number) if courier.id_number else '']))
            courier.message_post(body=note, subtype_xmlid='mail.mt_note')
            if open_:
                continue
            for user in managers[:5]:
                courier.activity_schedule(
                    activity_type_id=activity_type.id if activity_type else False,
                    summary=_("Coursier à confirmer auprès du fournisseur"),
                    note=note, user_id=user.id)

    def _close_confirm_activities(self, feedback):
        activity_type = self._activity_type()
        if not activity_type:
            return
        self.env['mail.activity'].sudo().search([
            ('res_model', '=', self._name), ('res_id', 'in', self.ids),
            ('activity_type_id', '=', activity_type.id)]).action_feedback(feedback=feedback)

    def _check_manager(self):
        if not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Seul le Responsable du secrétariat confirme ou "
                                "écarte un coursier."))

    def action_confirm_courier(self):
        self._check_manager()
        todo = self.filtered(lambda c: c.state != 'confirmed')
        todo.write({'state': 'confirmed', 'confirmed_how': 'manager',
                    'blocked_reason': False, 'blocked_by_id': False, 'blocked_on': False})
        todo._close_confirm_activities(_("Coursier confirmé par %s.", self.env.user.name))
        return True

    def action_open_block_wizard(self):
        self._check_manager()
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Écarter ce coursier"),
            'res_model': 'secretariat.courier.block.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_courier_id': self.id},
        }

    def _block(self, reason):
        self._check_manager()
        reason = (reason or '').strip()
        if len(reason) < 5:
            raise UserError(_("Dites en une phrase pourquoi ce coursier est écarté."))
        self.write({'state': 'blocked', 'blocked_reason': reason,
                    'blocked_by_id': self.env.user.id,
                    'blocked_on': fields.Date.context_today(self)})
        self._close_confirm_activities(_("Coursier écarté par %s.", self.env.user.name))
        return True

    def action_view_deliveries(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Chèques retirés par %s", self.name),
            'res_model': 'secretariat.cheque.delivery',
            'view_mode': 'tree,form',
            'views': [(False, 'tree'), (False, 'form')],
            'domain': [('courier_id', '=', self.id)],
        }

    # ------------------------------------------------------------------
    # Pour le guichet, l'assistant et l'application
    # ------------------------------------------------------------------
    def _to_api(self):
        self.ensure_one()
        id_shown = discharge_reader.id_number_key(self.id_number)
        return {
            'id': self.id,
            'name': self.name,
            'phone': self.phone or '',
            'id_kind': self.id_kind or '',
            # Seule la fin du numéro : la pièce présentée fait foi.
            'id_hint': ("…" + id_shown[-4:]) if len(id_shown) > 4 else '',
            'state': self.state,
            'state_label': dict(COURIER_STATES).get(self.state, ''),
            'supplier_self': self.is_supplier_self,
            'last_date': fields.Date.to_string(self.last_delivery_date) if self.last_delivery_date else '',
            'last_date_display': format_date(self.env, self.last_delivery_date) if self.last_delivery_date else '',
            'count': self.delivery_count,
            'blocked_message': self._blocked_message() if self.state == 'blocked' else '',
        }

    @api.model
    def _for_deliveries(self, deliveries, limit=12):
        """Coursiers des fournisseurs de ces chèques : les plus récents
        d'abord, les écartés à la fin (pour que la secrétaire les voie)."""
        suppliers = deliveries.sudo().mapped('partner_id.commercial_partner_id')
        if len(suppliers) != 1:
            return []
        couriers = self.sudo().search([('partner_id', '=', suppliers.id)],
                                      order='last_delivery_date desc, id desc')
        usual = couriers.filtered(lambda c: c.state != 'blocked')[:limit]
        blocked = couriers.filtered(lambda c: c.state == 'blocked')
        return [c._to_api() for c in usual | blocked]

    # ------------------------------------------------------------------
    # Reprise de l'historique (mise à jour 17.0.4.13.0)
    # ------------------------------------------------------------------
    @api.model
    def _backfill_from_history(self):
        """Les remises déjà confirmées alimentent le registre : leurs
        coursiers sont « confirmés » (historique), sans activité."""
        Delivery = self.env['secretariat.cheque.delivery'].sudo()
        deliveries = Delivery.search([
            ('state', '=', 'delivered'), ('courier_id', '=', False),
            ('partner_id', '!=', False), ('recipient_name', '!=', False)],
            order='delivered_date asc, id asc')
        count = 0
        for delivery in deliveries:
            courier, _vigilance = self.sudo()._record_visit(
                delivery.partner_id, delivery.recipient_name, delivery.recipient_phone,
                delivery.recipient_id_number, delivery.recipient_id_kind,
                delivery.discharge_stamp, delivery.delivered_date or fields.Date.today(),
                expected_names=delivery._stamp_expected_names(agents=False), history=True)
            if courier:
                delivery._trusted().write({'courier_id': courier.id})
                count += 1
        return count


class SecretariatCourierBlockWizard(models.TransientModel):
    _name = 'secretariat.courier.block.wizard'
    _description = "Écarter un coursier"

    courier_id = fields.Many2one('secretariat.courier', required=True, readonly=True)
    reason = fields.Text(string="Motif", required=True,
                         help="Par exemple : « le fournisseur ne le connaît pas », "
                              "« ne travaille plus pour le fournisseur ».")

    def action_block(self):
        self.ensure_one()
        self.courier_id._block(self.reason)
        return {'type': 'ir.actions.act_window_close'}
