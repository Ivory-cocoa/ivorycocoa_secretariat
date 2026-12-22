# -*- coding: utf-8 -*-
"""Envoi, par e-mail, de l'adresse de l'application web (iPhone).

Sur l'iPhone, l'utilisatrice ouvre l'e-mail et touche le lien : Safari
ouvre l'application, qu'elle ajoute à l'écran d'accueil. Le QR code de
l'assistant sert quand elle est présente : elle le scanne avec l'appareil
photo.
"""

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

CHEQUE_GROUP = 'ivorycocoa_secretariat.group_secretariat_cheque'
MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'


class SecretariatPwaInviteWizard(models.TransientModel):
    _name = 'secretariat.pwa.invite.wizard'
    _description = "Envoyer le lien de l'application web"

    release_id = fields.Many2one('secretariat.pwa.release', required=True,
                                 readonly=True, ondelete='cascade')
    app_url = fields.Char(related='release_id.app_url')
    app_qr = fields.Binary(related='release_id.app_qr')
    user_ids = fields.Many2many(
        'res.users', string="Destinataires",
        domain=lambda self: self._recipient_domain(),
        help="Utilisateurs qui ont accès à l'application (Remise des chèques "
             "ou Responsable du secrétariat).")

    @api.model
    def _recipient_domain(self):
        groups = self.env['res.groups']
        for xmlid in (CHEQUE_GROUP, MANAGER_GROUP):
            groups |= self.env.ref(xmlid, raise_if_not_found=False) or self.env['res.groups']
        return [('share', '=', False), ('groups_id', 'in', groups.ids)]

    def _email_from(self):
        params = self.env['ir.config_parameter'].sudo()
        sender = (params.get_param('mail.default.from')
                  or self.env.company.email_formatted
                  or params.get_param('mail.force.smtp.from'))
        if not sender:
            raise UserError(_(
                "Aucune adresse d'expéditeur : renseignez l'e-mail de la société "
                "ou le paramètre « mail.default.from »."))
        return sender

    def _body(self, user):
        url = escape(self.app_url)
        return Markup(
            "<p>Bonjour %(name)s,</p>"
            "<p>L'application « Remise des chèques » est disponible sur iPhone. "
            "<b>Ouvrez ce message sur votre iPhone</b>, puis :</p>"
            "<ol>"
            "<li>touchez ce lien : <a href=\"%(url)s\">%(url)s</a> "
            "(il s'ouvre dans Safari) ;</li>"
            "<li>dans Safari, touchez <b>Partager</b> (le carré avec une flèche), "
            "puis <b>Sur l'écran d'accueil</b> et <b>Ajouter</b> ;</li>"
            "<li>ouvrez désormais l'application par son icône <b>Chèques ICP</b> ;</li>"
            "<li>connectez-vous avec votre identifiant Odoo (%(login)s) : un code "
            "vous est envoyé par e-mail.</li>"
            "</ol>"
            "<p>Quand une nouvelle version est publiée, l'application affiche "
            "« Nouvelle version disponible » : touchez <b>Mettre à jour</b>.</p>"
        ) % {'name': user.name or '', 'url': url, 'login': user.login or ''}

    def action_send(self):
        self.ensure_one()
        release = self.release_id
        if release.state != 'published':
            raise UserError(_("Cette version n'est plus publiée : rouvrez la "
                              "version publiée pour envoyer le lien."))
        if not self.user_ids:
            raise UserError(_("Choisissez au moins un destinataire."))
        allowed = self.user_ids.filtered_domain(self._recipient_domain())
        refused = self.user_ids - allowed
        if refused:
            raise UserError(_(
                "Sans accès à l'application : %s. Donnez-leur d'abord la "
                "remise des chèques (Configuration › Accès des secrétaires).",
                ", ".join(refused.mapped('name'))))
        no_email = allowed.filtered(lambda u: not u.email)
        if no_email:
            raise UserError(_("Sans adresse e-mail : %s.",
                              ", ".join(no_email.mapped('name'))))
        sender = self._email_from()
        sent = self.env['res.users']
        failed = []
        for user in allowed:
            mail = self.env['mail.mail'].sudo().create({
                'subject': "Remise des chèques sur iPhone : votre lien",
                'email_from': sender,
                'email_to': user.email_formatted or user.email,
                'body_html': self._body(user),
                'auto_delete': True,
            })
            mail.send(raise_exception=False)
            if mail.exists() and mail.state not in ('sent', 'outgoing'):
                failed.append("%s (%s)" % (user.name, mail.failure_reason or mail.state))
            else:
                sent |= user
        # Pas d'erreur levée après un envoi : elle annulerait la trace d'e-mails
        # déjà partis. Un échec, même partiel, est signalé par un avertissement.
        messages = []
        if sent:
            release.message_post(
                body=_("Lien de l'application envoyé par e-mail à %s.",
                       ", ".join(sent.mapped('name'))),
                subtype_xmlid='mail.mt_note')
            messages.append(_("Lien envoyé à %s.", ", ".join(sent.mapped('name'))))
        if failed:
            messages.append(_("E-mail non envoyé : %s.", ", ".join(failed)))
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'warning' if failed else 'success',
                           'sticky': bool(failed),
                           'message': " ".join(messages),
                           'next': {'type': 'ir.actions.act_window_close'}}}
