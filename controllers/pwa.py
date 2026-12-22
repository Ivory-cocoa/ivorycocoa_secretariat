# -*- coding: utf-8 -*-
"""Sert la version web (PWA) publiée de « Remise des chèques » à
/secretariat/app/ : même origine que l'API, donc ni CORS ni second serveur.

Tous les fichiers sont servis avec ``Cache-Control: no-cache`` et une ETag
(empreinte de la version + nom) : le navigateur revalide à chaque
ouverture (réponse 304 sans contenu si rien n'a changé), si bien qu'une
nouvelle version est prise au premier rechargement. Hors ligne, le service
worker de l'application (sw.js) sert sa dernière copie.
"""

import logging
import mimetypes
import os

from markupsafe import Markup, escape

from odoo import http
from odoo.exceptions import UserError
from odoo.http import Stream, request

from ..models.secretariat_pwa_release import BASE_HREF

_logger = logging.getLogger(__name__)

MIMETYPES = {
    # werkzeug ajoute lui-même « charset=utf-8 » aux types text/*.
    '.html': 'text/html',
    '.js': 'text/javascript',
    '.mjs': 'text/javascript',
    '.json': 'application/json; charset=utf-8',
    '.wasm': 'application/wasm',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
    '.svg': 'image/svg+xml',
    '.ttf': 'font/ttf',
    '.otf': 'font/otf',
    '.woff2': 'font/woff2',
}


def _mimetype(path):
    ext = os.path.splitext(path)[1].lower()
    return MIMETYPES.get(ext) or mimetypes.guess_type(path)[0] or 'application/octet-stream'


class SecretariatPwaController(http.Controller):

    @http.route([BASE_HREF, BASE_HREF + '<path:path>'], type='http', auth='public',
                methods=['GET', 'HEAD'], csrf=False, sitemap=False)
    def pwa_file(self, path='', **kw):
        release = request.env['secretariat.pwa.release'].sudo()._published()
        if not release:
            return self._not_published()
        path = path or 'index.html'
        try:
            full = release._file_path(path)
        except UserError as error:
            # Zip perdu ou altéré : 503, le service worker sert alors sa copie.
            _logger.error("Application web %s : %s", release.name, error)
            return self._page(str(error), status=503)
        if not full:
            return request.make_response(
                "Fichier introuvable.", status=404,
                headers=[('Content-Type', 'text/plain; charset=utf-8'),
                         ('Cache-Control', 'no-store')])
        stream = Stream(
            type='path', path=full, mimetype=_mimetype(path),
            etag='%s-%s' % (release.sha256[:20], path.replace('/', '_')),
            size=os.path.getsize(full), max_age=0, conditional=True)
        response = stream.get_response(content_security_policy=None)
        response.headers['Cache-Control'] = 'no-cache'
        response.headers.pop('Content-Disposition', None)
        if path == 'sw.js':
            response.headers['Service-Worker-Allowed'] = BASE_HREF
        return response

    def _not_published(self):
        return self._page(
            "L'application web n'est pas encore publiée. Demandez au Responsable "
            "du secrétariat de la publier (Configuration › Application web).", status=404)

    def _page(self, message, status):
        body = Markup(
            "<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Remise des chèques</title></head>"
            "<body style='font-family:-apple-system,system-ui,sans-serif;padding:2em'>"
            "<h1>Remise des chèques</h1><p>%s</p></body></html>") % escape(message)
        return request.make_response(
            str(body), status=status,
            headers=[('Content-Type', 'text/html; charset=utf-8'),
                     ('Cache-Control', 'no-store')])
