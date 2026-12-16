# -*- coding: utf-8 -*-
"""Guide d'utilisation de la remise des chèques, consultable dans Odoo.

Le guide (``guide/index.html`` et ses captures ``guide/img/``) n'est PAS dans
``static/`` : les fichiers statiques d'Odoo sont servis sans connexion. Ici,
seul un utilisateur interne connecté le lit (une secrétaire, un comptable, le
Responsable…) ; un visiteur est renvoyé à la page de connexion.
"""

import os
import re

from odoo import http
from odoo.http import Response, request
from odoo.tools import file_open
from werkzeug.exceptions import Forbidden, NotFound

GUIDE_DIR = 'ivorycocoa_secretariat/guide'
#: Seuls les noms simples d'images sont servis (pas de « ../ », pas de dossier).
IMAGE_NAME = re.compile(r'^[a-z0-9][a-z0-9_\-]*\.(png|jpg|jpeg|svg|webp)$')
MIMETYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
             'svg': 'image/svg+xml', 'webp': 'image/webp'}


class SecretariatGuide(http.Controller):

    @staticmethod
    def _check_internal():
        if not request.env.user.has_group('base.group_user'):
            raise Forbidden()

    @http.route(['/secretariat/guide', '/secretariat/guide/'],
                type='http', auth='user', methods=['GET'], sitemap=False)
    def guide(self, **kw):
        self._check_internal()
        with file_open(os.path.join(GUIDE_DIR, 'index.html'), 'rb') as handle:
            html = handle.read()
        return Response(html, headers=[
            ('Content-Type', 'text/html; charset=utf-8'),
            # Revalidé à chaque visite : une mise à jour du module se voit aussitôt.
            ('Cache-Control', 'private, no-cache'),
            ('X-Content-Type-Options', 'nosniff'),
        ])

    @http.route('/secretariat/guide/img/<string:name>',
                type='http', auth='user', methods=['GET'], sitemap=False)
    def guide_image(self, name, **kw):
        self._check_internal()
        if not IMAGE_NAME.match(name or ''):
            raise NotFound()
        try:
            with file_open(os.path.join(GUIDE_DIR, 'img', name), 'rb') as handle:
                raw = handle.read()
        except (FileNotFoundError, ValueError):
            raise NotFound()
        return Response(raw, headers=[
            ('Content-Type', MIMETYPES[name.rsplit('.', 1)[1]]),
            ('Cache-Control', 'private, max-age=86400'),
            ('X-Content-Type-Options', 'nosniff'),
        ])
