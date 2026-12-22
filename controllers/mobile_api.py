# -*- coding: utf-8 -*-
"""API REST de l'application mobile « Remise des chèques ».

Préfixe ``/api/secretariat/v1``. Authentification : ``Authorization: Bearer
<jeton>`` (obtenu par code e-mail). Après authentification, tout se fait
AVEC LES DROITS de la secrétaire (``request.update_env``) : les règles
d'accès d'Odoo limitent d'elles-mêmes ce qu'elle voit à ses destinations, et
les contrôles métier sont ceux de l'écran Odoo (mêmes méthodes).

Réponses : ``{"ok": true, "data": …}`` ou ``{"ok": false, "error":
{"code", "message"}}``. Codes d'erreur stables, pour l'application :
AUTH_REQUIRED, AUTH_INVALID, AUTH_FAILED, ACCESS_DENIED, NOT_FOUND,
VALIDATION, BUSINESS, TOO_MANY, OTP_TOO_SOON, OTP_SEND_FAILED, INTERNAL.
"""

import base64
import json
import logging
from functools import wraps

from odoo import _, fields, http
from odoo.tools import html2plaintext
from odoo.exceptions import AccessDenied, AccessError, MissingError, UserError, ValidationError
from odoo.tools import config
from odoo.http import Response, request

from ..hooks import MOBILE_APP_CODE
from ..models import discharge_reader

_logger = logging.getLogger(__name__)

PREFIX = '/api/secretariat/v1'
API_VERSION = '1.0'
CHEQUE_GROUP = 'ivorycocoa_secretariat.group_secretariat_cheque'
MANAGER_GROUP = 'ivorycocoa_secretariat.group_secretariat_manager'
PARAM_MIN_VERSION = 'ivorycocoa_secretariat.mobile_min_version'

# (appels, fenêtre s, blocage s)
RL_OTP_REQUEST_IP = (30, 3600, 600)
RL_OTP_REQUEST_LOGIN = (5, 300, 300)
RL_OTP_VERIFY_IP = (60, 300, 300)
RL_OTP_VERIFY_LOGIN = (10, 300, 300)
RL_CHECK_USER = (30, 3600, 900)       # lectures par l'IA (coût) par heure

MAX_PHOTO_BYTES = 12 * 1024 * 1024
PAGE_MAX = 100


# ---------------------------------------------------------------------------
# Réponses
# ---------------------------------------------------------------------------
def _json(payload, status=200):
    return Response(json.dumps(payload, default=str, ensure_ascii=False),
                    status=status,
                    headers={'Content-Type': 'application/json; charset=utf-8',
                             'Cache-Control': 'no-store'})


def ok(data=None, message=None):
    payload = {'ok': True, 'api_version': API_VERSION, 'data': data}
    if message:
        payload['message'] = message
    return _json(payload)


def fail(code, message, status=400, data=None):
    payload = {'ok': False, 'api_version': API_VERSION,
               'error': {'code': code, 'message': message}}
    if data is not None:
        payload['data'] = data
    return _json(payload, status)


def _client_ip():
    """Adresse IP du client, pour les limites de tentatives et les journaux.

    `X-Forwarded-For` n'est lu que derrière le proxy (`proxy_mode`), et seule sa
    DERNIÈRE entrée compte : c'est celle qu'ajoute le proxy. Les précédentes
    viennent du client, qui peut les inventer pour échapper aux limites.
    """
    httprequest = request.httprequest
    if config.get('proxy_mode'):
        hops = [h.strip() for h in (httprequest.headers.get('X-Forwarded-For') or '').split(',')]
        if hops[-1]:
            return hops[-1]
    return httprequest.remote_addr or ''


def _body():
    try:
        raw = request.httprequest.get_data(as_text=True)
        data = json.loads(raw) if raw else {}
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _limited(key, quota):
    return request.env['secretariat.mobile.rate.limit'].sudo()._hit(key, *quota)


def endpoint(auth=True):
    """Gestion commune : préflight CORS, authentification, erreurs."""
    def decorator(func):
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            if request.httprequest.method == 'OPTIONS':
                return Response(status=200)
            try:
                if auth:
                    header = request.httprequest.headers.get('Authorization', '')
                    if not header.startswith('Bearer '):
                        return fail('AUTH_REQUIRED', _("Connexion requise."), 401)
                    user = request.env['secretariat.mobile.token'].sudo()._authenticate(
                        header[7:].strip())
                    if not user:
                        return fail('AUTH_INVALID', _("Session expirée : reconnectez-vous."), 401)
                    if not _can_use_app(user):
                        return fail('ACCESS_DENIED', _(
                            "La remise des chèques ne vous est pas ouverte. "
                            "Voyez le Responsable du secrétariat."), 403)
                    request.update_env(user=user.id)
                    kwargs['user'] = request.env.user
                return func(self, *args, **kwargs)
            except (AccessError, AccessDenied) as exc:
                request.env.cr.rollback()
                _logger.info("API secrétariat, accès refusé : %s", exc)
                return fail('ACCESS_DENIED', _("Accès refusé."), 403)
            except MissingError:
                request.env.cr.rollback()
                return fail('NOT_FOUND', _("Introuvable (supprimé ?)."), 404)
            except (UserError, ValidationError) as exc:
                request.env.cr.rollback()
                return fail('BUSINESS', str(exc.args[0] if exc.args else exc), 409)
            except Exception:  # noqa: BLE001
                request.env.cr.rollback()
                _logger.exception("API secrétariat : erreur interne")
                return fail('INTERNAL', _("Erreur interne du serveur."), 500)
        return wrapper
    return decorator


def _escape_like(value):
    """Valeur cherchée telle quelle avec ``=ilike`` (jokers neutralisés)."""
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _can_use_app(user):
    return user.has_group(CHEQUE_GROUP) or user.has_group(MANAGER_GROUP)


def _route(path, methods):
    return http.route(PREFIX + path, type='http', auth='none', methods=methods + ['OPTIONS'],
                      csrf=False, cors='*', save_session=False)


def _dt(value):
    return fields.Datetime.to_string(value) + 'Z' if value else None


def _d(value):
    return fields.Date.to_string(value) if value else None


def _ids(value):
    if isinstance(value, list):
        items = value
    else:
        items = str(value or '').split(',')
    result = []
    for item in items:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result


def _stamp_flag(value):
    """« La décharge porte le cachet du fournisseur » : True / False, ou
    None si l'application ne l'a pas dit (versions d'avant 1.2.0, ou pas
    encore saisi)."""
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'oui', 'on')


# ---------------------------------------------------------------------------
# Sérialisation
# ---------------------------------------------------------------------------
def delivery_to_api(delivery):
    """Un chèque pour l'application (même forme que le guichet d'Odoo)."""
    return delivery._to_api()


class SecretariatMobileApi(http.Controller):

    # ------------------------------------------------------------------
    # Connexion
    # ------------------------------------------------------------------
    @staticmethod
    def _find_user(login):
        login = (login or '').strip()
        if not login or len(login) > 128:
            return False
        Users = request.env['res.users'].sudo()
        # Égalité sans casse, jamais un motif : « % » et « _ » sont des jokers
        # pour ILIKE (« secret% » désignait la secrétaire, « % » le premier
        # compte venu, et chaque variante échappait à la limite par identifiant).
        pattern = _escape_like(login)
        user = Users.search([('login', '=ilike', pattern)], limit=1)
        if not user:
            # Par l'e-mail, seulement s'il désigne un seul compte.
            users = Users.search([('email', '=ilike', pattern)], limit=2)
            user = users if len(users) == 1 else Users
        if not user or not user.active or user.share or not _can_use_app(user):
            return False
        if not (user.email or '@' in (user.login or '')):
            return False
        return user

    @_route('/auth/request-otp', ['POST'])
    @endpoint(auth=False)
    def request_otp(self, **kw):
        """Envoie un code par e-mail. Réponse identique que le compte existe
        ou non (pas d'énumération des identifiants)."""
        login = (_body().get('login') or '').strip()
        if not login:
            return fail('VALIDATION', _("Saisissez votre identifiant ou votre e-mail."))
        ip = _client_ip()
        if _limited('otpreq:ip:%s' % ip, RL_OTP_REQUEST_IP) or _limited(
                'otpreq:login:%s' % login.lower(), RL_OTP_REQUEST_LOGIN):
            return fail('TOO_MANY', _("Trop de demandes : réessayez dans quelques minutes."), 429)
        generic = ok({'resend_after': request.env['secretariat.mobile.otp'].RESEND_SECONDS},
                     message=_("Si ce compte a accès à l'application, un code vient "
                               "d'être envoyé par e-mail."))
        user = self._find_user(login)
        if not user:
            _logger.info("Code demandé pour un compte inconnu ou sans accès (%s)", login)
            return generic
        otp = request.env['secretariat.mobile.otp'].sudo()._for_user(user)
        if not otp._can_resend():
            return fail('OTP_TOO_SOON', _("Un code vient d'être envoyé : patientez un instant."), 429)
        try:
            otp._send()
        except Exception as exc:  # noqa: BLE001
            _logger.warning("Code de connexion non envoyé à %s : %s", user.login, exc)
            return fail('OTP_SEND_FAILED', _("L'e-mail n'a pas pu partir : réessayez."), 502)
        return generic

    @_route('/auth/verify-otp', ['POST'])
    @endpoint(auth=False)
    def verify_otp(self, **kw):
        data = _body()
        login = (data.get('login') or '').strip()
        code = (data.get('otp') or '').strip()
        if not login or not code:
            return fail('VALIDATION', _("Identifiant et code requis."))
        ip = _client_ip()
        if _limited('otpver:ip:%s' % ip, RL_OTP_VERIFY_IP) or _limited(
                'otpver:login:%s' % login.lower(), RL_OTP_VERIFY_LOGIN):
            return fail('TOO_MANY', _("Trop de tentatives : réessayez dans quelques minutes."), 429)
        user = self._find_user(login)
        otp = user and request.env['secretariat.mobile.otp'].sudo().search(
            [('user_id', '=', user.id)], limit=1)
        if not otp or not otp._verify(code):
            return fail('AUTH_FAILED', _("Code invalide ou expiré."), 401)
        token, record = request.env['secretariat.mobile.token'].sudo()._issue(
            user,
            device_info=request.httprequest.headers.get('User-Agent', ''),
            install_id=data.get('install_id') or '',
            app_version=data.get('app_version') or '',
            ip=ip)
        return ok({
            'token': token,
            'expires_at': _dt(record.expires_at),
            'user': self._user_info(user),
        })

    @_route('/auth/logout', ['POST'])
    @endpoint(auth=False)
    def logout(self, **kw):
        header = request.httprequest.headers.get('Authorization', '')
        if header.startswith('Bearer '):
            request.env['secretariat.mobile.token'].sudo()._revoke(header[7:].strip())
        return ok()

    # ------------------------------------------------------------------
    # Profil et tableau de bord
    # ------------------------------------------------------------------
    @staticmethod
    def _user_info(user):
        return {
            'id': user.id,
            'name': user.name,
            'login': user.login,
            'email': user.email or '',
            'is_manager': user.has_group(MANAGER_GROUP),
        }

    @_route('/me', ['GET'])
    @endpoint()
    def me(self, user=None, **kw):
        env = request.env
        Delivery = env['secretariat.cheque.delivery']
        Destination = env['secretariat.cheque.destination']
        if user.has_group(MANAGER_GROUP):
            destinations = Destination.search([])
        else:
            destinations = Destination.search([('user_ids', 'in', user.ids)])
        result = []
        for destination in destinations:
            base = [('destination_id', '=', destination.id), ('state', '=', 'to_deliver')]
            result.append({
                'id': destination.id,
                'name': destination.name,
                'tracking_required': destination.tracking_required,
                'ai_mode': destination.discharge_ai_mode,
                'alert_days': destination.alert_days,
                'critical_days': destination.critical_days,
                'note': destination.note or '',
                'to_deliver': Delivery.search_count(base),
                'not_received': Delivery.search_count(base + [('received_date', '=', False)]),
                'overdue': Delivery.search_count(base + [('alert_level', 'in', ('alert', 'critical'))]),
                'critical': Delivery.search_count(base + [('alert_level', '=', 'critical')]),
            })
        today = fields.Date.context_today(Delivery)
        delivered_today = Delivery.search_count([
            ('state', '=', 'delivered'), ('delivered_date', '=', today),
            ('destination_id', 'in', destinations.ids)])
        to_review = Delivery.search_count([
            ('state', '=', 'delivered'), ('destination_id', 'in', destinations.ids),
            ('discharge_ai_state', 'in', ('review', 'alert'))])
        params = env['ir.config_parameter'].sudo()
        return ok({
            'user': self._user_info(user),
            'company': user.company_id.name,
            'destinations': result,
            # En « Relances aussi à » sans être secrétaire : l'application
            # (1.1.1 et suivantes) le dit au lieu de « aucune destination ».
            'alert_only': ([] if destinations
                           else Destination._alert_only_names_for(user)),
            'delivered_today': delivered_today,
            'to_review': to_review,
            'ai_configured': bool(discharge_reader.get_config(env)[0]),
            'min_app_version': params.get_param(PARAM_MIN_VERSION) or '',
            'update': self._update_info(user),
            'server_time': _dt(fields.Datetime.now()),
        })

    @staticmethod
    def _update_info(user):
        """Dernière version publiée de l'application dans le catalogue
        « Applications mobiles » (module mobile_app_distribution, facultatif),
        pour la banderole de mise à jour : l'application la propose quand
        ``version_code`` dépasse le sien. Lien de téléchargement signé, propre
        à la secrétaire et valable 24 h (renouvelé à chaque lecture de /me).
        ``None`` s'il n'y a rien à proposer."""
        env = request.env
        if 'mobile.app' not in env:
            return None
        app = env['mobile.app'].sudo().search(
            [('code', '=', MOBILE_APP_CODE), ('active', '=', True)], limit=1)
        version = app.latest_version_id
        if not version or not version.apk_attachment_id:
            return None
        if app.group_ids and not (app.group_ids & user.sudo().groups_id):
            return None
        return {
            'version': version.version or '',
            'version_code': version.version_code or 0,
            'url': app._build_download_url(user),
            # Empreinte : l'application vérifie l'APK téléchargé avant de
            # l'installer.
            'sha256': version.sha256 or '',
            'release_notes': html2plaintext(version.release_notes or '').strip(),
            'file_size': version.file_size or 0,
        }

    # ------------------------------------------------------------------
    # Chèques
    # ------------------------------------------------------------------
    @_route('/deliveries', ['GET'])
    @endpoint()
    def deliveries(self, user=None, scope='to_deliver', q='', destination_id=None,
                   limit=50, offset=0, **kw):
        domain = []
        if scope == 'to_deliver':
            domain.append(('state', '=', 'to_deliver'))
            order = 'emission_date asc, id asc'
        elif scope == 'delivered':
            domain.append(('state', '=', 'delivered'))
            order = 'delivered_date desc, delivery_recorded_on desc, id desc'
        elif scope == 'to_review':
            domain += [('state', '=', 'delivered'),
                       ('discharge_ai_state', 'in', ('review', 'alert', 'pending'))]
            order = 'delivered_date desc, id desc'
        else:
            domain.append(('state', 'in', ('to_deliver', 'delivered')))
            order = 'emission_date desc, id desc'
        if destination_id and str(destination_id).isdigit():
            domain.append(('destination_id', '=', int(destination_id)))
        q = (q or '').strip()[:80]
        if q:
            digits = ''.join(c for c in q if c.isdigit())
            terms = [('check_number', 'ilike', q), ('beneficiary', 'ilike', q),
                     ('partner_id.name', 'ilike', q), ('recipient_name', 'ilike', q),
                     ('payment_request_ref', 'ilike', q), ('memo', 'ilike', q)]
            if digits and digits != q:
                terms.append(('check_number', 'ilike', digits))
            domain += ['|'] * (len(terms) - 1) + terms
        try:
            limit = max(1, min(int(limit), PAGE_MAX))
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            return fail('VALIDATION', _("Pagination invalide."))
        Delivery = request.env['secretariat.cheque.delivery']
        records = Delivery.search(domain, order=order, limit=limit, offset=offset)
        return ok({
            'total': Delivery.search_count(domain),
            'items': [delivery_to_api(d) for d in records],
        })

    def _delivery(self, delivery_id):
        delivery = request.env['secretariat.cheque.delivery'].browse(int(delivery_id)).exists()
        if not delivery:
            raise MissingError(_("Chèque introuvable."))
        delivery.check_access_rights('read')
        delivery.check_access_rule('read')
        return delivery

    @_route('/deliveries/<int:delivery_id>', ['GET'])
    @endpoint()
    def delivery(self, delivery_id, user=None, **kw):
        delivery = self._delivery(delivery_id)
        data = delivery_to_api(delivery)
        # Coursiers habituels du fournisseur (et ceux qui sont écartés).
        data['couriers'] = request.env['secretariat.courier']._for_deliveries(delivery)
        data['same_beneficiary'] = [
            delivery_to_api(d) for d in request.env['secretariat.cheque.discharge.check']
            ._candidates(delivery) if d != delivery]
        return ok(data)

    @_route('/deliveries/receive', ['POST'])
    @endpoint()
    def receive(self, user=None, **kw):
        """Accuser réception d'un ou plusieurs chèques au secrétariat."""
        ids = _ids(_body().get('delivery_ids'))
        deliveries = request.env['secretariat.cheque.delivery'].browse(ids).exists()
        if not deliveries:
            return fail('VALIDATION', _("Aucun chèque choisi."))
        todo = deliveries.filtered(lambda d: d.state == 'to_deliver' and not d.received_date)
        if todo:
            todo.action_acknowledge_receipt()
        return ok({'items': [delivery_to_api(d) for d in deliveries]})

    # ------------------------------------------------------------------
    # Contrôle de la décharge et confirmation
    # ------------------------------------------------------------------
    @_route('/discharge-checks', ['POST'])
    @endpoint()
    def create_check(self, user=None, **kw):
        """Photos de la décharge (multipart : ``photos``), chèques choisis
        (``delivery_ids``) et identifiant d'envoi (``client_uuid``)."""
        form = request.httprequest.form
        ids = _ids(form.get('delivery_ids'))
        client_uuid = (form.get('client_uuid') or '').strip()[:64] or None
        # Depuis l'application 1.1.0, la photo vient d'abord : la réponse
        # porte ``identity_read`` (pièce lue sur la décharge) et l'identité
        # est validée ensuite. Les versions 1.0.3 à 1.0.5 envoient encore la
        # pièce saisie avant la photo : elle est confrontée dès la réponse.
        id_number = form.get('recipient_id_number')
        stamp = _stamp_flag(form.get('supplier_stamp'))
        deliveries = request.env['secretariat.cheque.delivery'].browse(ids).exists()
        if not deliveries or len(deliveries) != len(set(ids)):
            return fail('VALIDATION', _("Chèque introuvable."), 404)
        Check = request.env['secretariat.cheque.discharge.check']
        if client_uuid:
            existing = Check.sudo().search([('client_uuid', '=', client_uuid)], limit=1)
            if existing and existing.user_id == user:
                return ok(existing.with_env(request.env)._to_api(deliveries, id_number, stamp))
        files = []
        for storage in request.httprequest.files.getlist('photos'):
            raw = storage.read(MAX_PHOTO_BYTES + 1)
            if len(raw) > MAX_PHOTO_BYTES:
                return fail('VALIDATION', _("Photo trop lourde (12 Mo au plus)."), 413)
            if raw:
                files.append((storage.filename or 'decharge.jpg', raw,
                              storage.mimetype or 'image/jpeg'))
        if not files:
            return fail('VALIDATION', _("Photographiez la décharge signée."))
        if _limited('check:user:%s' % user.id, RL_CHECK_USER):
            return fail('TOO_MANY', _("Trop de contrôles en une heure : patientez un peu."), 429)
        check = Check._create_and_run(deliveries, files, channel='mobile',
                                      client_uuid=client_uuid)
        return ok(check._to_api(deliveries, id_number, stamp))

    def _check(self, check_id, user):
        check = request.env['secretariat.cheque.discharge.check'].browse(int(check_id)).exists()
        if not check:
            raise MissingError(_("Contrôle introuvable."))
        if check.sudo().user_id != user and not user.has_group(MANAGER_GROUP):
            raise AccessError(_("Contrôle d'une autre personne."))
        return check

    @_route('/discharge-checks/<int:check_id>', ['GET'])
    @endpoint()
    def get_check(self, check_id, user=None, delivery_ids='', recipient_id_number=None,
                  supplier_stamp=None, recipient_name=None, recipient_phone=None,
                  courier_id=None, **kw):
        check = self._check(check_id, user)
        chosen = request.env['secretariat.cheque.delivery'].browse(_ids(delivery_ids)).exists()
        # La personne (app 1.3.2+) : pour une destination qui n'accepte un
        # cachet à un autre nom qu'avec un coursier confirmé.
        try:
            courier_id = int(courier_id) if courier_id else None
        except (TypeError, ValueError):
            courier_id = None
        courier = {'name': recipient_name, 'phone': recipient_phone,
                   'id_number': recipient_id_number, 'courier_id': courier_id} \
            if ((recipient_name or '').strip() or courier_id) else None
        return ok(check._to_api(chosen or check.delivery_id, recipient_id_number,
                                _stamp_flag(supplier_stamp), courier))

    @_route('/deliveries/confirm', ['POST'])
    @endpoint()
    def confirm(self, user=None, **kw):
        data = _body()
        check = self._check(data.get('check_id') or 0, user)
        ids = _ids(data.get('delivery_ids')) or [check.delivery_id.id]
        deliveries = request.env['secretariat.cheque.delivery'].browse(ids).exists()
        if not deliveries:
            return fail('VALIDATION', _("Aucun chèque choisi."))
        # Envoi répété (réseau coupé après la confirmation) : même réponse.
        if check.sudo().used and all(
                d.state == 'delivered' and d.discharge_check_id == check.sudo()
                for d in deliveries):
            return ok({'items': [delivery_to_api(d) for d in deliveries],
                       'repeated': True})
        try:
            delivered_date = fields.Date.to_date(data.get('delivered_date')) \
                or fields.Date.context_today(deliveries)
        except ValueError:
            return fail('VALIDATION', _("Date de remise invalide."))
        result = check._confirm(
            deliveries, delivered_date,
            data.get('recipient_name') or '',
            recipient_id_number=data.get('recipient_id_number') or False,
            recipient_id_kind=(data.get('recipient_id_kind') or '').strip() or False,
            recipient_phone=data.get('recipient_phone') or False,
            # Absent (application d'avant 1.2.0) : pas de cachet, pièce exigée.
            supplier_stamp=bool(_stamp_flag(data.get('supplier_stamp'))),
            reason=data.get('reason') or False,
            note=(data.get('note') or '').strip() or False,
            courier_id=_ids(data.get('courier_id'))[0] if _ids(data.get('courier_id')) else None)
        return ok({'items': [delivery_to_api(d) for d in deliveries], **result})

    @_route('/attachments/<int:attachment_id>', ['GET'])
    @endpoint()
    def attachment(self, attachment_id, user=None, **kw):
        """Décharge d'un chèque, ou photo d'un contrôle de l'utilisateur."""
        attachment = request.env['ir.attachment'].sudo().browse(attachment_id).exists()
        if not attachment:
            return fail('NOT_FOUND', _("Fichier introuvable."), 404)
        Delivery = request.env['secretariat.cheque.delivery']
        allowed = Delivery.search_count(
            [('discharge_attachment_ids', 'in', attachment.ids)]) > 0
        if not allowed and attachment.res_model == 'secretariat.cheque.discharge.check':
            allowed = bool(self._check(attachment.res_id, user))
        if not allowed:
            return fail('ACCESS_DENIED', _("Accès refusé."), 403)
        return Response(attachment.raw or b'', status=200, headers={
            'Content-Type': attachment.mimetype or 'application/octet-stream',
            'Cache-Control': 'private, max-age=3600',
        })
