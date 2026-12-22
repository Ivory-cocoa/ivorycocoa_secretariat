# -*- coding: utf-8 -*-
"""Version web (PWA) de l'application « Remise des chèques », pour iPhone.

Le zip produit par ``mobile_app/remise_cheques/build_pwa.sh`` est déposé
ici puis publié : Odoo le sert à ``/secretariat/app/`` (même origine que
l'API, donc ni CORS ni second serveur). Une seule version est publiée à la
fois ; une ancienne peut être republiée (retour arrière).

Le zip reste une pièce jointe (sauvegardée avec la base) ; ses fichiers
sont extraits une fois dans le dossier de données d'Odoo, par empreinte, et
servis de là (réextraits s'ils manquent, après une restauration par
exemple).
"""

import base64
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import shutil
import tempfile
import zipfile

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import config

_logger = logging.getLogger(__name__)

BASE_HREF = '/secretariat/app/'
PACKAGE_NAME = 'remise_cheques'
REQUIRED_FILES = ('index.html', 'flutter_bootstrap.js', 'main.dart.js', 'sw.js',
                  'manifest.json', 'version.json')
MAX_ZIP_SIZE = 64 * 1024 * 1024
MAX_UNCOMPRESSED = 256 * 1024 * 1024
MAX_FILES = 2000


def _clean_member(name):
    """Nom de fichier du zip, sûr (ni chemin absolu, ni « .. ») ; None sinon."""
    if not name or '\\' in name or name.startswith('/') or '\x00' in name:
        return None
    norm = posixpath.normpath(name)
    if norm in ('.', '') or norm.startswith('../') or norm == '..' \
            or any(part == '..' for part in norm.split('/')):
        return None
    return norm


def inspect_zip(data):
    """Vérifie le zip d'une version web et rend ``{version, build_number,
    file_count, size}``. UserError, en français, sinon."""
    if not data:
        raise UserError(_("Choisissez le zip de l'application web."))
    if len(data) > MAX_ZIP_SIZE:
        raise UserError(_("Zip trop gros (%(size)d Mo, %(max)d Mo au plus).",
                          size=len(data) // 1048576, max=MAX_ZIP_SIZE // 1048576))
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UserError(_("Ce fichier n'est pas un zip valide."))
    with archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > MAX_FILES:
            raise UserError(_("Trop de fichiers dans le zip (%d).", len(infos)))
        names = {}
        total = 0
        for info in infos:
            name = _clean_member(info.filename)
            if not name:
                raise UserError(_("Nom de fichier refusé dans le zip : %s", info.filename))
            names[name] = info
            total += info.file_size
        if total > MAX_UNCOMPRESSED:
            raise UserError(_("Zip trop volumineux une fois décompressé."))
        missing = [f for f in REQUIRED_FILES if f not in names]
        if missing:
            raise UserError(_(
                "Ce zip n'est pas celui de l'application web (fichiers absents à sa "
                "racine : %s). Construisez-le avec build_pwa.sh.", ", ".join(missing)))
        try:
            info = json.loads(archive.read(names['version.json']).decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise UserError(_("version.json illisible dans le zip."))
        if info.get('package_name') != PACKAGE_NAME:
            raise UserError(_(
                "Ce zip est celui d'une autre application (%s), pas de « Remise des "
                "chèques ».", info.get('package_name') or '?'))
        version = str(info.get('version') or '').strip()
        try:
            build = int(info.get('build_number'))
        except (TypeError, ValueError):
            build = 0
        if not re.fullmatch(r'\d+\.\d+\.\d+', version) or build <= 0:
            raise UserError(_("version.json ne donne pas de version valide."))
        index = archive.read(names['index.html']).decode('utf-8', 'replace')
        if '<base href="%s">' % BASE_HREF not in index:
            raise UserError(_(
                "Le zip n'a pas été construit pour %s (base href) : utilisez "
                "build_pwa.sh.", BASE_HREF))
    return {'version': version, 'build_number': build,
            'file_count': len(infos), 'size': len(data)}


class SecretariatPwaRelease(models.Model):
    _name = 'secretariat.pwa.release'
    _description = "Version web (iPhone) de Remise des chèques"
    _inherit = ['mail.thread']
    _order = 'build_number desc, id desc'

    name = fields.Char(compute='_compute_name', store=True, string="Version")
    version = fields.Char(readonly=True)
    build_number = fields.Integer(string="Build", readonly=True)
    zip_file = fields.Binary(string="Zip de l'application web", attachment=True,
                             required=True)
    zip_filename = fields.Char(string="Nom du fichier")
    sha256 = fields.Char(string="SHA-256", readonly=True, index=True)
    size = fields.Integer(string="Taille (octets)", readonly=True)
    file_count = fields.Integer(string="Fichiers", readonly=True)
    state = fields.Selection(
        [('draft', "À publier"), ('published', "Publiée"), ('archived', "Retirée")],
        string="État", default='draft', required=True, readonly=True, tracking=True)
    published_on = fields.Datetime(string="Publiée le", readonly=True)
    published_by_id = fields.Many2one('res.users', string="Publiée par", readonly=True)
    note = fields.Text(string="Notes")
    app_url = fields.Char(string="Adresse de l'application", compute='_compute_app_url')
    app_qr = fields.Binary(string="QR code de l'adresse", compute='_compute_app_qr')

    @api.depends('version', 'build_number')
    def _compute_name(self):
        for release in self:
            release.name = "%s+%s" % (release.version, release.build_number) \
                if release.version else _("Nouvelle version")

    def _compute_app_url(self):
        base = (self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')
        for release in self:
            release.app_url = base + BASE_HREF

    def _compute_app_qr(self):
        for release in self:
            release.app_qr = self._qr_png_b64(release.app_url)

    @api.model
    def _qr_png_b64(self, url):
        """QR code (PNG, base64) d'une adresse, par le générateur d'Odoo
        (aucune librairie de plus). False s'il échoue : le lien reste."""
        if not url:
            return False
        try:
            png = self.env['ir.actions.report'].barcode(
                'QR', url, width=320, height=320, quiet=1)
        except Exception:  # noqa: BLE001 — le QR est un confort, pas un prérequis
            _logger.warning("QR code de %s non généré.", url, exc_info=True)
            return False
        return base64.b64encode(png)

    # ------------------------------------------------------------------
    @api.model
    def _zip_values(self, data_b64):
        data = base64.b64decode(data_b64 or b'')
        info = inspect_zip(data)
        info['sha256'] = hashlib.sha256(data).hexdigest()
        return info

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('zip_file'):
                vals.update(self._zip_values(vals['zip_file']))
            vals['state'] = 'draft'
        return super().create(vals_list)

    def write(self, vals):
        if 'zip_file' in vals:
            if self.filtered(lambda r: r.state != 'draft'):
                raise UserError(_("Le zip d'une version publiée ne se change pas : "
                                  "déposez une nouvelle version."))
            vals.update(self._zip_values(vals['zip_file']))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda r: r.state == 'published'):
            raise UserError(_("Retirez d'abord la version publiée."))
        return super().unlink()

    # ------------------------------------------------------------------
    def action_publish(self):
        self.ensure_one()
        self._extracted_dir()  # zip lisible et extrait AVANT la publication
        others = self.search([('state', '=', 'published'), ('id', '!=', self.id)])
        others.write({'state': 'archived'})
        self.write({'state': 'published', 'published_on': fields.Datetime.now(),
                    'published_by_id': self.env.user.id})
        self.message_post(body=_("Version %(name)s publiée à %(url)s.",
                                 name=self.name, url=self.app_url),
                          subtype_xmlid='mail.mt_note')
        self._clean_extracted()
        return True

    def action_send_link(self):
        """Assistant : envoyer l'adresse de l'application par e-mail."""
        self.ensure_one()
        if self.state != 'published':
            raise UserError(_("Publiez d'abord cette version : le lien ne mène "
                              "à rien tant qu'aucune version n'est publiée."))
        return {
            'type': 'ir.actions.act_window',
            'name': _("Envoyer le lien de l'application"),
            'res_model': 'secretariat.pwa.invite.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_release_id': self.id},
        }

    def action_unpublish(self):
        self.filtered(lambda r: r.state == 'published').write({'state': 'archived'})
        return True

    @api.model
    def _published(self):
        return self.sudo().search([('state', '=', 'published')], limit=1)

    # ------------------------------------------------------------------
    # Fichiers servis
    # ------------------------------------------------------------------
    @api.model
    def _root_dir(self):
        return os.path.join(config['data_dir'], 'secretariat_pwa', self.env.cr.dbname)

    def _zip_bytes(self):
        self.ensure_one()
        attachment = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', self._name), ('res_id', '=', self.id),
            ('res_field', '=', 'zip_file')], limit=1)
        if attachment.store_fname:
            path = attachment._full_path(attachment.store_fname)
            if os.path.isfile(path):
                with open(path, 'rb') as handle:
                    return handle.read()
        elif attachment.db_datas:
            return attachment.db_datas
        return b''

    def _extracted_dir(self):
        """Dossier des fichiers de cette version, extraits au besoin (une
        fois, de façon atomique : un dossier n'existe que complet)."""
        self.ensure_one()
        release = self.sudo()
        if not release.sha256:
            raise UserError(_("Version sans zip."))
        root = self._root_dir()
        target = os.path.join(root, release.sha256)
        if os.path.isfile(os.path.join(target, '.complete')):
            return target
        data = release._zip_bytes()
        if not data:
            raise UserError(_(
                "Le zip de la version %s est introuvable sur le serveur (dossier de "
                "données restauré sans lui ?) : déposez-le de nouveau.", release.name))
        if hashlib.sha256(data).hexdigest() != release.sha256:
            raise UserError(_("Le zip enregistré est altéré : déposez-le de nouveau."))
        inspect_zip(data)
        os.makedirs(root, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix='.extract-', dir=root)
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for info in archive.infolist():
                    name = _clean_member(info.filename)
                    if info.is_dir() or not name:
                        continue
                    dest = os.path.join(tmp, *name.split('/'))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    with archive.open(info) as src, open(dest, 'wb') as out:
                        shutil.copyfileobj(src, out)
            with open(os.path.join(tmp, '.complete'), 'w') as marker:
                marker.write(release.sha256)
            try:
                os.rename(tmp, target)
            except OSError:
                # Un autre processus l'a extraite entre-temps.
                if not os.path.isfile(os.path.join(target, '.complete')):
                    raise
        finally:
            if os.path.isdir(tmp):
                shutil.rmtree(tmp, ignore_errors=True)
        return target

    def _file_path(self, path):
        """Chemin du fichier ``path`` de cette version, ou None."""
        self.ensure_one()
        name = _clean_member(path)
        if not name or name.startswith('.'):
            return None
        root = os.path.realpath(self._extracted_dir())
        full = os.path.realpath(os.path.join(root, *name.split('/')))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return None
        return full

    @api.model
    def _clean_extracted(self):
        """Supprime les extractions des versions qui n'existent plus."""
        root = self._root_dir()
        if not os.path.isdir(root):
            return
        known = set(self.sudo().with_context(active_test=False).search([]).mapped('sha256'))
        for entry in os.listdir(root):
            # « .extract-… » : extraction en cours dans un autre processus.
            if not entry.startswith('.') and entry not in known:
                shutil.rmtree(os.path.join(root, entry), ignore_errors=True)
