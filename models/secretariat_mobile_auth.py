# -*- coding: utf-8 -*-
"""Connexion de l'application mobile « Remise des chèques ».

Même parcours que les autres applications ICP : la secrétaire saisit son
identifiant, reçoit un code à 6 chiffres par e-mail, et l'échange contre un
jeton d'API. Seuls les HACHÉS du code et du jeton sont stockés.

Ces modèles sont propres au secrétariat (pas de dépendance au module du
scanner de factures) : un jeton de cette application n'ouvre aucune autre
API, et inversement.
"""

import hashlib
import json
import logging
import secrets
import string
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

APP_LABEL = "Remise des chèques"
TOKEN_DAYS = 30


def hash_secret(value):
    return hashlib.sha256((value or '').encode()).hexdigest()


class SecretariatMobileToken(models.Model):
    _name = 'secretariat.mobile.token'
    _description = "Jeton de l'application mobile du secrétariat"
    _order = 'id desc'
    _rec_name = 'user_id'

    user_id = fields.Many2one('res.users', string="Utilisateur", required=True,
                              ondelete='cascade', index=True)
    token_hash = fields.Char(required=True, index=True)
    expires_at = fields.Datetime(string="Expire le", required=True, index=True)
    active = fields.Boolean(default=True)
    last_used = fields.Datetime(string="Dernière utilisation")
    device_info = fields.Char(string="Appareil")
    install_id = fields.Char(string="Installation", index=True,
                             help="Identifiant de l'installation de l'application.")
    app_version = fields.Char(string="Version de l'application")
    ip_address = fields.Char(string="Adresse IP")

    _sql_constraints = [
        ('token_hash_uniq', 'UNIQUE(token_hash)', "Jeton déjà utilisé."),
    ]

    @api.model
    def _ensure_mobile_app_entry(self):
        """Appelée par data/secretariat_mobile_app_data.xml à chaque
        installation ou mise à jour du module (voir hooks)."""
        from ..hooks import ensure_mobile_app_entry
        ensure_mobile_app_entry(self.env)

    @api.model
    def _issue(self, user, device_info='', install_id='', app_version='', ip=''):
        """Crée un jeton et renvoie ``(jeton en clair, enregistrement)``.
        Une même installation ne garde qu'un jeton actif."""
        if install_id:
            self.search([('user_id', '=', user.id), ('install_id', '=', install_id)]
                        ).write({'active': False})
        token = secrets.token_urlsafe(48)
        record = self.create({
            'user_id': user.id,
            'token_hash': hash_secret(token),
            'expires_at': fields.Datetime.now() + timedelta(days=TOKEN_DAYS),
            'device_info': (device_info or '')[:200],
            'install_id': (install_id or '')[:64] or False,
            'app_version': (app_version or '')[:32] or False,
            'ip_address': (ip or '')[:64] or False,
        })
        return token, record

    @api.model
    def _authenticate(self, token):
        """Utilisateur du jeton, ou ``False``."""
        if not token or len(token) > 200:
            return False
        record = self.search([
            ('token_hash', '=', hash_secret(token)),
            ('expires_at', '>', fields.Datetime.now()),
        ], limit=1)
        if not record or not record.user_id.active:
            return False
        now = fields.Datetime.now()
        if not record.last_used or (now - record.last_used).total_seconds() >= 60:
            try:
                with self.env.cr.savepoint():
                    record.last_used = now
            except Exception:  # noqa: BLE001 — écriture concurrente : sans gravité
                _logger.debug("last_used non mis à jour (jeton %s)", record.id)
        return record.user_id

    @api.model
    def _revoke(self, token):
        self.search([('token_hash', '=', hash_secret(token))]).write({'active': False})

    @api.model
    def _cron_cleanup(self):
        cutoff = fields.Datetime.now() - timedelta(days=7)
        self.with_context(active_test=False).search(
            ['|', ('expires_at', '<', cutoff),
             '&', ('active', '=', False), ('write_date', '<', cutoff)]).unlink()
        self.env['secretariat.mobile.otp'].search(
            [('last_sent', '<', cutoff)]).unlink()
        self.env['secretariat.mobile.rate.limit'].search(
            [('last_seen', '<', cutoff)]).unlink()


class SecretariatMobileOtp(models.Model):
    _name = 'secretariat.mobile.otp'
    _description = "Code de connexion de l'application du secrétariat"
    _rec_name = 'user_id'

    TTL_MINUTES = 10
    MAX_ATTEMPTS = 5
    RESEND_SECONDS = 60

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True)
    otp_hash = fields.Char()
    expires_at = fields.Datetime()
    attempts = fields.Integer(default=0)
    last_sent = fields.Datetime()

    _sql_constraints = [
        ('user_uniq', 'UNIQUE(user_id)', "Un seul code en cours par utilisateur."),
    ]

    @api.model
    def _for_user(self, user):
        return self.search([('user_id', '=', user.id)], limit=1) or self.create(
            {'user_id': user.id})

    def _can_resend(self):
        self.ensure_one()
        return not self.last_sent or (
            fields.Datetime.now() - self.last_sent
        ).total_seconds() >= self.RESEND_SECONDS

    def _send(self):
        """Génère, enregistre (haché) et envoie le code. Lève si l'e-mail ne
        part pas : la secrétaire ne doit pas attendre un code fantôme."""
        self.ensure_one()
        code = ''.join(secrets.choice(string.digits) for _i in range(6))
        self.write({
            'otp_hash': hash_secret(code),
            'expires_at': fields.Datetime.now() + timedelta(minutes=self.TTL_MINUTES),
            'attempts': 0,
            'last_sent': fields.Datetime.now(),
        })
        try:
            self._send_email(code)
        except Exception:
            self.write({'otp_hash': False, 'expires_at': False, 'last_sent': False})
            raise
        return code

    def _email_from(self):
        params = self.env['ir.config_parameter'].sudo()
        sender = (params.get_param('mail.default.from')
                  or self.user_id.company_id.email_formatted
                  or params.get_param('mail.force.smtp.from'))
        if not sender:
            raise UserError(_(
                "Aucune adresse d'expéditeur : renseignez l'e-mail de la société "
                "ou le paramètre « mail.default.from »."))
        return sender

    def _send_email(self, code):
        user = self.user_id
        body = Markup(
            "<p>Bonjour %s,</p><p>Votre code de connexion à l'application "
            "« %s » est :</p><p style=\"font-size:28px;font-weight:bold;"
            "letter-spacing:4px\">%s</p><p>Il expire dans %d minutes. Si vous "
            "n'avez rien demandé, ignorez ce message et prévenez votre "
            "responsable.</p>") % (user.name or '', APP_LABEL, code, self.TTL_MINUTES)
        mail = self.env['mail.mail'].sudo().with_context(
            icp_notification_category='transactional').create({
                'subject': "Votre code de connexion — %s" % APP_LABEL,
                'email_from': self._email_from(),
                'email_to': user.email or user.login,
                'body_html': body,
                'auto_delete': True,
            })
        mail.send(raise_exception=True)
        if mail.exists() and mail.state not in ('sent', 'outgoing'):
            raise UserError(_("Le code n'a pas pu être envoyé (%s).",
                              mail.failure_reason or mail.state))

    def _verify(self, code):
        """True et code consommé si juste ; sinon compte la tentative."""
        self.ensure_one()
        if not self.otp_hash or not self.expires_at:
            return False
        if fields.Datetime.now() > self.expires_at or self.attempts >= self.MAX_ATTEMPTS:
            return False
        if not secrets.compare_digest(hash_secret((code or '').strip()), self.otp_hash):
            self.attempts += 1
            return False
        self.write({'otp_hash': False, 'expires_at': False, 'attempts': 0})
        return True


class SecretariatMobileRateLimit(models.Model):
    """Compteur par clé (IP, identifiant) dans PostgreSQL : verrou de ligne,
    donc juste même avec plusieurs processus Odoo."""
    _name = 'secretariat.mobile.rate.limit'
    _description = "Limitation des tentatives de l'application du secrétariat"
    _rec_name = 'key'

    key = fields.Char(required=True, index=True)
    events_json = fields.Text(default='[]')
    blocked_until = fields.Datetime()
    last_seen = fields.Datetime(index=True)

    _sql_constraints = [('key_uniq', 'UNIQUE(key)', "Clé unique.")]

    @api.model
    def _hit(self, key, max_hits, window_s, block_s):
        """Compte un appel ; True si la limite est dépassée."""
        cr = self.env.cr
        now = fields.Datetime.now()
        cr.execute("""
            INSERT INTO secretariat_mobile_rate_limit
                (key, events_json, last_seen, create_uid, write_uid, create_date, write_date)
            VALUES (%s, '[]', %s, 1, 1, %s, %s) ON CONFLICT (key) DO NOTHING
        """, (key, now, now, now))
        cr.execute("SELECT id, events_json, blocked_until FROM secretariat_mobile_rate_limit "
                   "WHERE key = %s FOR UPDATE", (key,))
        row_id, events_json, blocked_until = cr.fetchone()
        if blocked_until and blocked_until > now:
            return True
        try:
            events = [e for e in json.loads(events_json or '[]')
                      if isinstance(e, (int, float))]
        except ValueError:
            events = []
        stamp = now.timestamp()
        events = [e for e in events if stamp - e < window_s] + [stamp]
        blocked = len(events) > max_hits
        cr.execute("""
            UPDATE secretariat_mobile_rate_limit
               SET events_json = %s, last_seen = %s, blocked_until = %s
             WHERE id = %s
        """, (json.dumps(events[-(max_hits + 1):]), now,
              now + timedelta(seconds=block_s) if blocked else None, row_id))
        self.invalidate_model(['events_json', 'blocked_until', 'last_seen'])
        return blocked
