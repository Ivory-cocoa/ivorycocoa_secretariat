# -*- coding: utf-8 -*-
"""Guide d'utilisation en ligne (17.0.4.11.0) : connexion exigée, images
servies par nom simple seulement."""
from odoo.tests.common import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'secretariat_cheque')
class TestSecretariatGuide(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.secretary = new_test_user(
            cls.env, login='guide_secretaire', password='guide_secretaire_pw',
            groups='base.group_user,ivorycocoa_secretariat.group_secretariat_cheque')
        cls.portal = new_test_user(
            cls.env, login='guide_portail', password='guide_portail_pw',
            groups='base.group_portal')

    def test_visiteur_renvoye_a_la_connexion(self):
        response = self.url_open('/secretariat/guide', allow_redirects=False)
        self.assertIn(response.status_code, (302, 303))
        self.assertIn('/web/login', response.headers.get('Location', ''))
        response = self.url_open('/secretariat/guide/img/g1_liste.jpg', allow_redirects=False)
        self.assertIn(response.status_code, (302, 303))

    def test_secretaire_lit_le_guide_et_ses_images(self):
        self.authenticate('guide_secretaire', 'guide_secretaire_pw')
        response = self.url_open('/secretariat/guide')
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/html', response.headers['Content-Type'])
        self.assertIn('Remise des chèques', response.text)
        # Chaque image citée par le guide existe et est servie.
        import re
        names = set(re.findall(r'img/([a-z0-9_\-]+\.(?:png|jpg|jpeg|svg|webp))', response.text))
        self.assertTrue(names, "Le guide cite ses captures.")
        for name in sorted(names):
            image = self.url_open('/secretariat/guide/img/%s' % name)
            self.assertEqual(image.status_code, 200, name)
            self.assertTrue(image.headers['Content-Type'].startswith('image/'), name)

    def test_noms_de_fichiers_refuses(self):
        self.authenticate('guide_secretaire', 'guide_secretaire_pw')
        for name in ('..%2F__manifest__.py', 'index.html', 'absente.png', '.cache.png'):
            response = self.url_open('/secretariat/guide/img/%s' % name)
            self.assertEqual(response.status_code, 404, name)

    def test_portail_refuse(self):
        self.authenticate('guide_portail', 'guide_portail_pw')
        response = self.url_open('/secretariat/guide')
        self.assertEqual(response.status_code, 403)

    def test_menu_et_action(self):
        action = self.env.ref('ivorycocoa_secretariat.action_secretariat_cheque_guide')
        self.assertEqual(action.url, '/secretariat/guide')
        menu = self.env.ref('ivorycocoa_secretariat.menu_secretariat_cheque_guide')
        self.assertEqual(menu.parent_id, self.env.ref('ivorycocoa_secretariat.menu_secretariat_cheque'))
