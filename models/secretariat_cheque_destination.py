# -*- coding: utf-8 -*-
"""Destinations des chèques (secrétariats de San Pedro, d'Abidjan…).

Le comptable choisit, chèque par chèque, le secrétariat qui le remettra à son
bénéficiaire. Chaque destination porte :

* ses **secrétaires** : elles seules voient les chèques qui lui sont adressés
  (règle d'enregistrement sur ``secretariat.cheque.delivery``) ;
* ses **fournisseurs rattachés** : un chèque émis pour l'un d'eux est adressé
  à cette destination par défaut (modifiable à l'émission) ;
* le caractère **obligatoire du suivi** : décharge signée exigée à la remise,
  relances quand le chèque tarde à être remis. Sans suivi obligatoire, les
  chèques restent visibles et la remise peut être confirmée sans décharge ;
* ses **délais d'alerte**, comptés depuis l'émission (première impression).
"""

from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.tools import format_amount, format_date
from odoo.exceptions import AccessError, UserError, ValidationError

#: « Chèques existants » : à émettre, ou émis depuis moins de tant de jours.
EXISTING_DAYS = 60


class SecretariatChequeDestination(models.Model):
    _name = 'secretariat.cheque.destination'
    _inherit = ['mail.thread']
    _description = "Destination des chèques"
    _order = 'sequence, name, id'

    name = fields.Char(
        string="Destination",
        required=True,
        tracking=True,
        help="Secrétariat qui remet les chèques, ex. « Secrétariat San Pedro ».",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one(
        'res.company',
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    color = fields.Integer(string="Couleur")

    user_ids = fields.Many2many(
        'res.users',
        'secretariat_cheque_destination_user_rel',
        'destination_id', 'user_id',
        string="Secrétaires",
        domain=[('share', '=', False)],
        tracking=True,
        help="Personnes qui voient les chèques adressés à cette destination, "
             "confirment leur remise et reçoivent les relances.",
    )
    alert_user_ids = fields.Many2many(
        'res.users',
        'secretariat_cheque_destination_alert_user_rel',
        'destination_id', 'user_id',
        string="Relances aussi à",
        domain=[('share', '=', False)],
        tracking=True,
        help="Personnes informées en plus des secrétaires quand des chèques "
             "tardent à être remis (ex. chef comptable). Elles ne voient pas "
             "les chèques pour autant, sauf si leurs droits le permettent.",
    )
    # Garde-fous de l'écran : une destination sans secrétaire, ou une personne
    # rangée par erreur dans « Relances aussi à », se voient tout de suite.
    has_secretary = fields.Boolean(
        string="A une secrétaire", compute='_compute_secretary_hints')
    alert_only_user_ids = fields.Many2many(
        'res.users', string="Relancés sans accès aux chèques",
        compute='_compute_secretary_hints',
        help="Personnes de « Relances aussi à » qui ne sont ni secrétaires de "
             "cette destination ni Responsables du secrétariat : elles "
             "reçoivent les relances mais ne remettent pas les chèques.")
    alert_only_names = fields.Char(compute='_compute_secretary_hints')
    partner_ids = fields.Many2many(
        'res.partner',
        'secretariat_cheque_destination_partner_rel',
        'destination_id', 'partner_id',
        string="Fournisseurs rattachés",
        help="Un chèque émis pour l'un de ces fournisseurs (ou l'un de ses "
             "contacts) est adressé à cette destination par défaut. Le "
             "comptable peut toujours la changer à l'émission.",
    )
    is_default = fields.Boolean(
        string="Destination par défaut",
        tracking=True,
        help="Proposée pour les chèques des fournisseurs rattachés à aucune "
             "destination. Une seule par société.",
    )
    tracking_required = fields.Boolean(
        string="Suivi de remise obligatoire",
        default=True,
        tracking=True,
        help="Coché : la remise d'un chèque ne peut être confirmée qu'avec la "
             "décharge signée du bénéficiaire, et les chèques qui tardent à "
             "être remis sont relancés.\n"
             "Décoché : les chèques restent visibles, la remise peut être "
             "confirmée sans décharge et aucune relance n'est envoyée.",
    )
    tracking_start_date = fields.Date(
        string="Suivre les chèques émis à partir du",
        tracking=True,
        copy=False,
        help="Les chèques de cette destination émis AVANT cette date sont "
             "rangés « avant le suivi » : ils ne figurent ni au guichet, ni "
             "dans les compteurs, ni dans les relances, et la secrétaire n'a "
             "pas à les remettre dans Odoo (ils ont été remis à l'ancienne "
             "manière). Vide : tous les chèques sont suivis.\n"
             "Seul le Responsable du secrétariat ou un administrateur système "
             "fixe cette date. Elle peut être changée : les chèques concernés "
             "reviennent « à remettre » ou passent « avant le suivi ».",
    )
    untracked_count = fields.Integer(
        string="Avant le suivi", compute='_compute_counts')
    propose_same_beneficiary = fields.Boolean(
        string="Proposer les autres chèques du bénéficiaire",
        default=True,
        tracking=True,
        help="Coché : quand la secrétaire ouvre un chèque pour le remettre "
             "(guichet ou application mobile), les autres chèques « à "
             "remettre » du même bénéficiaire lui sont proposés, à cocher "
             "pour les remettre ensemble avec une seule décharge ; le "
             "contrôle par l'IA signale aussi ceux qu'il reconnaît sur la "
             "décharge.\n"
             "Décoché : la remise ne présente que le chèque ouvert, sans "
             "liste ni suggestion. Les chèques restent visibles dans la "
             "liste du guichet et au tableau de bord, et « Tout remettre » "
             "(tableau de bord) regroupe toujours les chèques que la "
             "secrétaire a elle-même choisis.",
    )
    alert_days = fields.Integer(
        string="Alerte après (jours)",
        default=3,
        tracking=True,
        help="Un chèque non remis passe « en retard » après ce nombre de "
             "jours depuis son émission.",
    )
    critical_days = fields.Integer(
        string="Critique après (jours)",
        default=7,
        tracking=True,
        help="Un chèque non remis passe « critique » après ce nombre de jours "
             "depuis son émission : une activité est créée pour chaque "
             "secrétaire.",
    )
    discharge_ai_mode = fields.Selection(
        [
            ('block', "Bloquant"),
            ('warn', "Avertissement"),
            ('off', "Désactivé"),
        ],
        string="Contrôle de la décharge par l'IA",
        default='block',
        required=True,
        tracking=True,
        help="Avant de confirmer une remise, l'IA lit la photo de la décharge "
             "et vérifie qu'elle porte la photocopie du chèque (numéro, "
             "montant, bénéficiaire) et une signature.\n"
             "Bloquant : une décharge sans photocopie, ou celle d'un autre "
             "chèque, est refusée (le Responsable peut passer outre, motif à "
             "l'appui) ; un doute exige une justification.\n"
             "Avertissement : tout écart exige seulement une justification.\n"
             "Toute remise confirmée sans décharge conforme est signalée au "
             "Responsable.",
    )
    stamp_name_policy = fields.Selection(
        [
            ('beneficiary', "Au nom du bénéficiaire du chèque"),
            ('any', "Quel que soit le nom du cachet"),
        ],
        string="Nom porté par le cachet",
        default='beneficiary',
        required=True,
        tracking=True,
        help="Au nom du bénéficiaire : le cachet ne tient lieu de pièce "
             "d'identité que s'il porte le nom du bénéficiaire du chèque (ou "
             "un des « noms portés par le cachet » de la fiche du "
             "fournisseur). Un cachet à un autre nom demande la pièce "
             "d'identité du coursier, ou une justification.\n"
             "Quel que soit le nom : tout cachet apposé sur la décharge lors "
             "de la remise tient lieu de pièce d'identité, même si son nom "
             "diffère de celui du chèque (chèque au nom du gérant, cachet de "
             "la coopérative…). Le nom lu reste noté sur la remise. Le cachet "
             "d'ICP et un cachet seulement photocopié ne comptent jamais.",
    )
    stamp_any_scope = fields.Selection(
        [
            ('all', "Tous les fournisseurs de la destination"),
            ('only', "Seulement les fournisseurs choisis"),
            ('except', "Tous, sauf les fournisseurs choisis"),
        ],
        string="Pour quels fournisseurs",
        default='all',
        required=True,
        tracking=True,
        help="À qui s'applique « Quel que soit le nom du cachet » : à tous les "
             "fournisseurs des chèques de cette destination (par défaut), "
             "seulement à ceux choisis, ou à tous sauf ceux choisis. Pour les "
             "autres, le cachet doit porter le nom du bénéficiaire.",
    )
    stamp_any_partner_ids = fields.Many2many(
        'res.partner',
        'secretariat_destination_stamp_any_partner_rel',
        'destination_id', 'partner_id',
        string="Fournisseurs choisis",
        help="Fournisseurs (leur société) visés par « Seulement » ou « Sauf ».",
    )
    stamp_any_courier = fields.Selection(
        [
            ('stamp', "Le cachet suffit"),
            ('confirmed', "Coursier confirmé exigé"),
        ],
        string="Coursier avec un cachet à un autre nom",
        default='stamp',
        required=True,
        tracking=True,
        help="Le cachet suffit (par défaut) : un cachet à un autre nom tient "
             "lieu de pièce, quel que soit le coursier.\n"
             "Coursier confirmé exigé : seulement si la personne est déjà un "
             "coursier confirmé de ce fournisseur (registre des coursiers) ; "
             "sinon, sa pièce d'identité ou une justification est demandée.",
    )
    discharge_id_policy = fields.Selection(
        [
            ('no_stamp', "Seulement sans cachet du fournisseur"),
            ('always', "À chaque remise"),
        ],
        string="Pièce d'identité du coursier",
        default='no_stamp',
        required=True,
        tracking=True,
        help="La décharge porte la photocopie du chèque, le CACHET du "
             "fournisseur et la signature de la personne venue retirer le "
             "chèque (le plus souvent son coursier).\n"
             "Seulement sans cachet : la photocopie de la pièce d'identité "
             "du coursier (et son numéro) n'est exigée que si la décharge "
             "ne porte pas le cachet du fournisseur.\n"
             "À chaque remise : la pièce d'identité est exigée même avec "
             "le cachet.",
    )
    notify_daily = fields.Boolean(
        string="Récapitulatif quotidien",
        default=True,
        help="Chaque matin, un message liste aux secrétaires (et aux personnes "
             "« Relances aussi à ») les chèques en retard — seulement s'il y en a.",
    )
    last_alert_date = fields.Date(
        string="Dernier récapitulatif",
        readonly=True,
        copy=False,
    )
    note = fields.Text(string="Consignes")

    delivery_ids = fields.One2many(
        'secretariat.cheque.delivery', 'destination_id', string="Remises")
    pending_count = fields.Integer(
        string="À remettre", compute='_compute_counts')
    overdue_count = fields.Integer(
        string="En retard", compute='_compute_counts')
    partner_count = fields.Integer(
        string="Fournisseurs", compute='_compute_partner_count')

    _sql_constraints = [
        ('alert_days_positive', 'CHECK(alert_days >= 0)',
         "Le délai d'alerte ne peut pas être négatif."),
        ('critical_days_positive', 'CHECK(critical_days >= 0)',
         "Le délai critique ne peut pas être négatif."),
    ]

    # ------------------------------------------------------------------
    # Calculs
    # ------------------------------------------------------------------
    @api.depends('user_ids', 'user_ids.active', 'alert_user_ids')
    def _compute_secretary_hints(self):
        managers = self.env.ref(
            'ivorycocoa_secretariat.group_secretariat_manager').sudo().users
        for record in self:
            record.has_secretary = bool(record.user_ids.filtered('active'))
            alert_only = (record.alert_user_ids - record.user_ids).filtered(
                lambda u: u.active and u not in managers)
            record.alert_only_user_ids = alert_only
            record.alert_only_names = ", ".join(alert_only.sudo().mapped('name'))

    @api.model
    def _alert_only_names_for(self, user):
        """Destinations dont ``user`` reçoit les relances sans en être
        secrétaire. Sert à lui dire pourquoi il ne voit pas les chèques, au
        lieu d'un « aucune destination » qui le laisse chercher.

        En sudo : la question porte sur lui-même et ne renvoie que des noms
        de destinations."""
        destinations = self.sudo().search([
            ('alert_user_ids', 'in', user.ids),
            ('user_ids', 'not in', user.ids),
        ])
        return destinations.mapped('name')

    def _compute_counts(self):
        Delivery = self.env['secretariat.cheque.delivery']
        pending = dict(Delivery._read_group(
            [('destination_id', 'in', self.ids), ('state', '=', 'to_deliver')],
            ['destination_id'], ['__count']))
        overdue = dict(Delivery._read_group(
            [('destination_id', 'in', self.ids), ('state', '=', 'to_deliver'),
             ('alert_level', 'in', ('alert', 'critical'))],
            ['destination_id'], ['__count']))
        untracked = dict(Delivery._read_group(
            [('destination_id', 'in', self.ids), ('state', '=', 'untracked')],
            ['destination_id'], ['__count']))
        for record in self:
            record.pending_count = pending.get(record, 0)
            record.overdue_count = overdue.get(record, 0)
            record.untracked_count = untracked.get(record, 0)

    @api.depends('partner_ids')
    def _compute_partner_count(self):
        for record in self:
            record.partner_count = len(record.partner_ids)

    # ------------------------------------------------------------------
    # Contraintes
    # ------------------------------------------------------------------
    @api.constrains('stamp_name_policy', 'stamp_any_scope', 'stamp_any_partner_ids')
    def _check_stamp_any_partners(self):
        for record in self:
            if record.stamp_name_policy == 'any' and record.stamp_any_scope != 'all' \
                    and not record.stamp_any_partner_ids:
                raise ValidationError(_(
                    "« %s » : choisissez au moins un fournisseur pour « Seulement » ou "
                    "« Sauf », ou appliquez le réglage à tous les fournisseurs.",
                    record.name))

    def _stamp_any_rule(self, partner):
        """Ce que la destination permet pour un cachet à un autre nom que
        le bénéficiaire, chez ce fournisseur : False (le nom doit
        correspondre), 'stamp' (le cachet suffit) ou 'confirmed' (avec un
        coursier confirmé de ce fournisseur)."""
        self.ensure_one()
        destination = self.sudo()
        if destination.stamp_name_policy != 'any':
            return False
        supplier = partner.sudo().commercial_partner_id
        if destination.stamp_any_scope != 'all':
            chosen = destination.stamp_any_partner_ids.commercial_partner_id
            inside = bool(supplier) and supplier in chosen
            if inside != (destination.stamp_any_scope == 'only'):
                return False
        return destination.stamp_any_courier or 'stamp'

    @api.constrains('alert_days', 'critical_days')
    def _check_delays(self):
        for record in self:
            if record.critical_days < record.alert_days:
                raise ValidationError(_(
                    "« %(name)s » : le délai critique (%(critical)d j) doit être "
                    "supérieur ou égal au délai d'alerte (%(alert)d j).",
                    name=record.name, critical=record.critical_days,
                    alert=record.alert_days))

    @api.constrains('is_default', 'company_id', 'active')
    def _check_single_default(self):
        for record in self.filtered(lambda r: r.is_default and r.active):
            other = self.search([
                ('id', '!=', record.id),
                ('company_id', '=', record.company_id.id),
                ('is_default', '=', True),
            ], limit=1)
            if other:
                raise ValidationError(_(
                    "« %(other)s » est déjà la destination par défaut de "
                    "%(company)s. Décochez-la d'abord.",
                    other=other.name, company=record.company_id.name))

    @api.constrains('partner_ids', 'company_id', 'active')
    def _check_partner_single_destination(self):
        """Un fournisseur n'a qu'une destination par défaut par société :
        sinon, le choix proposé au comptable dépendrait du hasard."""
        for record in self.filtered('active'):
            if not record.partner_ids:
                continue
            others = self.search([
                ('id', '!=', record.id),
                ('company_id', '=', record.company_id.id),
                ('partner_ids', 'in', record.partner_ids.ids),
            ])
            for other in others:
                shared = record.partner_ids & other.partner_ids
                raise ValidationError(_(
                    "%(partners)s : déjà rattaché(s) à la destination "
                    "« %(other)s ». Un fournisseur ne peut avoir qu'une "
                    "destination par défaut.",
                    partners=", ".join(shared[:5].mapped('display_name')),
                    other=other.name))

    # ------------------------------------------------------------------
    # Accès des secrétaires
    # ------------------------------------------------------------------
    @api.constrains('user_ids')
    def _check_internal_secretaries(self):
        for record in self:
            portal = record.user_ids.filtered('share')
            if portal:
                raise ValidationError(_(
                    "%s : seul un utilisateur interne peut être secrétaire d'une "
                    "destination.", ", ".join(portal.mapped('name'))))

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get('tracking_start_date') for vals in vals_list):
            self._check_can_set_tracking_start()
        records = super().create(vals_list)
        records._grant_cheque_feature()
        return records

    def write(self, vals):
        start_changed = self.browse()
        if 'tracking_start_date' in vals:
            new_start = fields.Date.to_date(vals['tracking_start_date'])
            start_changed = self.filtered(
                lambda d: d.tracking_start_date != (new_start or False))
            if start_changed:
                self._check_can_set_tracking_start()
        result = super().write(vals)
        if 'user_ids' in vals:
            self._grant_cheque_feature()
        if start_changed:
            start_changed._apply_tracking_start()
        return result

    # ------------------------------------------------------------------
    # Date de début du suivi
    # ------------------------------------------------------------------
    @api.model
    def _check_can_set_tracking_start(self):
        user = self.env.user
        if not (self.env.su
                or user.has_group('ivorycocoa_secretariat.group_secretariat_manager')
                or user.has_group('base.group_system')):
            raise AccessError(_(
                "Seul le Responsable du secrétariat ou un administrateur système "
                "fixe la date à partir de laquelle les chèques sont suivis."))

    def _apply_tracking_start(self):
        """Applique la date de début aux chèques de ces destinations, et
        l'écrit dans l'historique. Le droit a été contrôlé à l'écriture."""
        Delivery = self.env['secretariat.cheque.delivery'].sudo()
        for destination in self:
            aside, back = Delivery.search([
                ('destination_id', '=', destination.id),
                ('state', 'in', ('to_deliver', 'untracked')),
            ])._apply_tracking_start()
            start = destination.tracking_start_date
            if start:
                head = _("Suivi des chèques émis à partir du %s.",
                         format_date(self.env, start))
            else:
                head = _("Date de début du suivi effacée : tous les chèques sont suivis.")
            destination.message_post(
                body=_("%(head)s %(aside)d chèque(s) rangé(s) « avant le suivi », "
                       "%(back)d repris « à remettre ».",
                       head=head, aside=len(aside), back=len(back)),
                subtype_xmlid='mail.mt_note')

    def action_view_untracked(self):
        self.ensure_one()
        return self._deliveries_action(
            _("Avant le suivi — %s", self.name),
            [('destination_id', '=', self.id), ('state', '=', 'untracked')])

    def _grant_cheque_feature(self):
        """Une secrétaire ajoutée à une destination reçoit « Remise des
        chèques » (et l'accès à l'application) : sinon elle ne verrait pas les
        chèques qui lui sont adressés. Les autres fonctionnalités ne sont
        jamais accordées ici.

        Le sudo suit une écriture déjà autorisée sur la destination
        (Responsable du secrétariat ou administrateur Paiements) et n'accorde
        que ce groupe-là."""
        group = self.env.ref('ivorycocoa_secretariat.group_secretariat_cheque').sudo()
        missing = self.user_ids.filtered(lambda u: not u.share) - group.users
        if missing:
            group.write({'users': [(4, user.id) for user in missing]})

    def action_manage_access(self):
        """Accès des secrétaires de cette destination (Responsable)."""
        self.ensure_one()
        return self.env['secretariat.access.wizard']._open(self.user_ids)

    # ------------------------------------------------------------------
    # Destination proposée pour un fournisseur
    # ------------------------------------------------------------------
    @api.model
    def _for_partner(self, partner, company=None):
        """Destination proposée pour un chèque émis à ``partner``.

        Ordre : le contact lui-même, puis son entreprise (un chèque est
        souvent émis à un contact de la société rattachée), puis la
        destination par défaut de la société. Vide si rien ne s'applique.
        """
        company = company or self.env.company
        Destination = self.sudo()
        base = [('company_id', '=', company.id)]
        if partner:
            for candidate in (partner, partner.commercial_partner_id):
                if not candidate:
                    continue
                found = Destination.search(
                    base + [('partner_ids', 'in', candidate.ids)], limit=1)
                if found:
                    return self.browse(found.id)
        default = Destination.search(base + [('is_default', '=', True)], limit=1)
        return self.browse(default.id)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _deliveries_action(self, name, domain, context=None):
        action = self.env['ir.actions.act_window']._for_xml_id(
            'ivorycocoa_secretariat.action_secretariat_cheque_delivery')
        action.update({
            'name': name,
            'domain': domain,
            'context': context or {},
        })
        return action

    def action_view_pending(self):
        self.ensure_one()
        return self._deliveries_action(
            _("À remettre — %s", self.name),
            [('destination_id', '=', self.id), ('state', '=', 'to_deliver')])

    def action_view_partners(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Fournisseurs rattachés — %s", self.name),
            'res_model': 'res.partner',
            'view_mode': 'tree,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': [('id', 'in', self.partner_ids.ids)],
            'context': {'create': False},
        }

    def action_find_existing_cheques(self):
        """Proposer cette destination aux chèques déjà saisis de ses
        fournisseurs qui n'en ont pas encore (mise en service, nouveau
        fournisseur rattaché). Rien n'est modifié sans validation."""
        self.ensure_one()
        if not self.partner_ids:
            raise UserError(_("Rattachez d'abord des fournisseurs à « %s ».", self.name))
        since = fields.Date.context_today(self) - timedelta(days=EXISTING_DAYS)
        checks = self.env['payment.request.check'].sudo().search([
            ('company_id', '=', self.company_id.id),
            ('secretariat_destination_id', '=', False),
            '|', ('partner_id', 'in', self.partner_ids.ids),
                 ('partner_id.commercial_partner_id', 'in',
                  self.partner_ids.commercial_partner_id.ids),
            ('state', '!=', 'cancelled'),
            '|', ('state', 'in', ('draft', 'ready')),
                 ('issue_date', '>=', since),
        ], order='issue_date desc, id desc', limit=500)
        if not checks:
            raise UserError(_(
                "Aucun chèque sans destination pour les fournisseurs de « %(name)s » "
                "(chèques à émettre, ou émis depuis le %(since)s).",
                name=self.name, since=format_date(self.env, since)))
        return self.env['secretariat.cheque.routing']._open_for_checks(
            checks, origin=self, title=_("Rattacher les chèques existants à %s", self.name))

    def _alert_digest_html(self, overdue):
        """Tableau des chèques en retard, du plus ancien au plus récent.

        Tout passe par ``Markup % valeurs`` : les valeurs (noms de
        bénéficiaires…) sont échappées, la structure HTML ne l'est pas."""
        self.ensure_one()
        cell = "padding:3px 8px;border-bottom:1px solid #e5e7eb"
        row = Markup(
            "<tr><td style='%(c)s'>%(number)s</td><td style='%(c)s'>%(beneficiary)s</td>"
            "<td style='%(c)s;text-align:right'>%(amount)s</td>"
            "<td style='%(c)s'>%(date)s</td>"
            "<td style='%(c)s;color:%(colour)s;font-weight:bold'>%(age)s j</td></tr>")
        rows = Markup("").join(
            row % {
                'c': cell,
                'number': delivery.check_number or "—",
                'beneficiary': delivery.beneficiary or "",
                'amount': format_amount(self.env, delivery.amount, delivery.currency_id),
                'date': format_date(self.env, delivery.emission_date),
                'colour': '#dc2626' if delivery.alert_level == 'critical' else '#b45309',
                'age': delivery.age_days,
            }
            for delivery in overdue[:50])
        more = Markup("")
        if len(overdue) > 50:
            more = Markup("<p>%s</p>") % _("… et %d autre(s).", len(overdue) - 50)
        head = Markup("<th style='padding:3px 8px;text-align:%s'>%s</th>")
        orphan = Markup("")
        if not self.user_ids.filtered('active'):
            orphan = Markup(
                "<p style='color:#b91c1c;font-weight:bold'>%s</p>") % _(
                "Cette destination n'a aucune secrétaire : personne, hors "
                "Responsables du secrétariat, ne voit ni ne remet ses chèques. "
                "Ajoutez une secrétaire dans Secrétariat › Configuration › "
                "Destinations des chèques.")
        return orphan + Markup(
            "<p>%(intro)s</p><table style='border-collapse:collapse'>"
            "<thead><tr>%(heads)s</tr></thead><tbody>%(rows)s</tbody></table>"
            "%(more)s<p>%(outro)s</p>") % {
                'intro': _("Ces chèques attendent toujours d'être remis à leur "
                           "bénéficiaire (alerte après %(alert)d j, critique après "
                           "%(critical)d j) :", alert=self.alert_days,
                           critical=self.critical_days),
                'heads': Markup("").join(head % (align, label) for align, label in (
                    ('left', _("N°")), ('left', _("Bénéficiaire")),
                    ('right', _("Montant")), ('left', _("Émis le")),
                    ('left', _("Attente")))),
                'rows': rows,
                'more': more,
                'outro': _("Secrétariat › Chèques › À remettre, pour confirmer "
                           "les remises."),
            }
