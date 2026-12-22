# -*- coding: utf-8 -*-
"""Version web (PWA) : zip vérifié, publication, fichiers servis."""

import base64
import io
import json
import shutil
import zipfile

from odoo.exceptions import UserError
from odoo.tests.common import HttpCase, TransactionCase, tagged

from ..models.secretariat_pwa_release import BASE_HREF, inspect_zip


def make_zip(version='1.4.0', build=15, package='remise_cheques', base=BASE_HREF,
             extra=None, skip=()):
    files = {
        'index.html': '<html><head><base href="%s"></head><body>Remise</body></html>' % base,
        'flutter_bootstrap.js': '/* bootstrap */',
        'main.dart.js': 'console.log("main %s");' % build,
        'sw.js': '/* sw */',
        'manifest.json': '{"name": "Remise des chèques"}',
        'version.json': json.dumps({'app_name': package, 'version': version,
                                    'build_number': str(build), 'package_name': package}),
        'canvaskit/canvaskit.wasm': b'\x00asm\x01\x00\x00\x00',
        'assets/fonts/MaterialIcons-Regular.otf': b'OTTO',
    }
    files.update(extra or {})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, content in files.items():
            if name not in skip:
                archive.writestr(name, content)
    return buffer.getvalue()


class PwaCommon:

    def _release(self, **kw):
        return self.env['secretariat.pwa.release'].create({
            'zip_file': base64.b64encode(make_zip(**kw)), 'zip_filename': 'web.zip'})

    def _cleanup(self):
        shutil.rmtree(self.env['secretariat.pwa.release']._root_dir(), ignore_errors=True)


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestPwaRelease(PwaCommon, TransactionCase):

    def setUp(self):
        super().setUp()
        self.addCleanup(self._cleanup)

    def test_zip_verifie(self):
        info = inspect_zip(make_zip())
        self.assertEqual((info['version'], info['build_number']), ('1.4.0', 15))
        for kwargs, words in (
                ({'skip': ('sw.js',)}, "fichiers absents"),
                ({'package': 'autre_app'}, "autre application"),
                ({'base': '/'}, "base href"),
                ({'version': 'x'}, "version valide"),
                ({'extra': {'../evil.js': 'x'}}, "Nom de fichier refusé")):
            with self.assertRaisesRegex(UserError, words, msg=kwargs):
                inspect_zip(make_zip(**kwargs))
        with self.assertRaisesRegex(UserError, "pas un zip"):
            inspect_zip(b'pas un zip')

    def test_publication_une_seule_version(self):
        first = self._release(build=15)
        self.assertEqual((first.name, first.state), ('1.4.0+15', 'draft'))
        self.assertTrue(first.sha256)
        first.action_publish()
        second = self._release(version='1.4.1', build=16)
        second.action_publish()
        self.assertEqual((first.state, second.state), ('archived', 'published'))
        self.assertEqual(self.env['secretariat.pwa.release']._published(), second)
        # Retour arrière : l'ancienne version republiée.
        first.action_publish()
        self.assertEqual((first.state, second.state), ('published', 'archived'))
        with self.assertRaisesRegex(UserError, "ne se change pas"):
            first.zip_file = base64.b64encode(make_zip(build=17))
        with self.assertRaisesRegex(UserError, "Retirez d'abord"):
            first.unlink()
        first.action_unpublish()
        self.assertFalse(self.env['secretariat.pwa.release']._published())

    def test_fichiers_extraits_et_chemins_surs(self):
        release = self._release()
        path = release._file_path('canvaskit/canvaskit.wasm')
        self.assertTrue(path and path.endswith('canvaskit.wasm'))
        for bad in ('../secretariat_pwa', '/etc/passwd', '.complete', 'absent.js',
                    'canvaskit/../../x', ''):
            self.assertIsNone(release._file_path(bad), bad)
        # Extraction perdue (restauration) : refaite d'elle-même.
        shutil.rmtree(release._root_dir())
        self.assertTrue(release._file_path('index.html'))


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestPwaServed(PwaCommon, HttpCase):

    def setUp(self):
        super().setUp()
        self.addCleanup(self._cleanup)

    def test_application_servie(self):
        response = self.url_open(BASE_HREF)
        self.assertEqual(response.status_code, 404)
        self.assertIn("pas encore publiée", response.text)

        self._release().action_publish()
        # Sans la barre finale : la même application (base href absolue).
        response = self.url_open('/secretariat/app')
        self.assertEqual(response.status_code, 200)
        self.assertIn('<base href="%s">' % BASE_HREF, response.text)

        response = self.url_open(BASE_HREF)
        self.assertEqual(response.status_code, 200)
        self.assertIn('<base href="%s">' % BASE_HREF, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-cache')
        self.assertIn('text/html', response.headers['Content-Type'])
        self.assertNotIn('Content-Security-Policy', response.headers)

        wasm = self.url_open(BASE_HREF + 'canvaskit/canvaskit.wasm')
        self.assertEqual(wasm.headers['Content-Type'], 'application/wasm')
        js = self.url_open(BASE_HREF + 'main.dart.js')
        self.assertIn('javascript', js.headers['Content-Type'])
        etag = js.headers['ETag']
        again = self.url_open(BASE_HREF + 'main.dart.js', headers={'If-None-Match': etag})
        self.assertEqual(again.status_code, 304, "rien n'a changé : pas de contenu")
        sw = self.url_open(BASE_HREF + 'sw.js')
        self.assertEqual(sw.headers['Service-Worker-Allowed'], BASE_HREF)

        self.assertEqual(self.url_open(BASE_HREF + 'absent.js').status_code, 404)
        self.assertEqual(self.url_open(BASE_HREF + '%2e%2e/%2e%2e/etc/passwd').status_code, 404)

        # Nouvelle version : nouvelle ETag, le navigateur la reprend.
        self._release(version='1.4.1', build=16).action_publish()
        fresh = self.url_open(BASE_HREF + 'main.dart.js', headers={'If-None-Match': etag})
        self.assertEqual(fresh.status_code, 200)
        self.assertIn('main 16', fresh.text)
        self.assertIn('"build_number": "16"', self.url_open(BASE_HREF + 'version.json').text)


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestPwaInvite(PwaCommon, TransactionCase):
    """Lien de l'application : QR code et envoi par e-mail."""

    def setUp(self):
        super().setUp()
        self.addCleanup(self._cleanup)
        self.env['ir.config_parameter'].sudo().set_param('mail.default.from', 'odoo@example.com')
        Users = self.env['res.users'].with_context(no_reset_password=True)
        self.denise = Users.create({
            'name': 'Denise Comptable', 'login': 'denise.pwa', 'email': 'denise@example.com',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ivorycocoa_secretariat.group_secretariat_cheque').id])]})
        self.other = Users.create({
            'name': 'Sans Acces', 'login': 'sans.acces.pwa', 'email': 'sans@example.com',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])]})
        self.release = self._release()

    def _wizard(self, users):
        action = self.release.action_send_link()
        return self.env[action['res_model']].with_context(action['context']).create(
            {'user_ids': [(6, 0, users.ids)]})

    def test_qr_et_publication_requise(self):
        self.assertTrue(base64.b64decode(self.release.app_qr).startswith(b'\x89PNG'))
        self.assertTrue(self.release.app_url.endswith(BASE_HREF))
        with self.assertRaisesRegex(UserError, "Publiez d'abord"):
            self.release.action_send_link()

    def test_envoi_du_lien(self):
        self.release.action_publish()
        wizard = self._wizard(self.denise)
        self.assertIn(self.denise, self.denise.search(wizard._recipient_domain()))
        self.assertNotIn(self.other, self.other.search(wizard._recipient_domain()))
        body = str(wizard._body(self.denise))
        self.assertIn('href="%s"' % self.release.app_url, body)
        self.assertIn('denise.pwa', body)
        result = wizard.action_send()
        self.assertEqual(result['params']['type'], 'success')
        self.assertIn('Denise Comptable', result['params']['message'])
        self.assertTrue(self.release.message_ids.filtered(
            lambda m: 'Lien de l' in (m.body or '') and 'Denise Comptable' in m.body))

    def test_destinataire_sans_acces_refuse(self):
        self.release.action_publish()
        with self.assertRaisesRegex(UserError, "Sans accès à l'application : Sans Acces"):
            self._wizard(self.denise | self.other).action_send()

    def test_destinataire_sans_email_refuse(self):
        self.release.action_publish()
        self.denise.email = False
        with self.assertRaisesRegex(UserError, "Sans adresse e-mail"):
            self._wizard(self.denise).action_send()
