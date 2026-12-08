# -*- coding: utf-8 -*-
"""Adresse IP du client derrière le proxy (`proxy_mode`) : une entrée de
X-Forwarded-For inventée par le client ne doit pas changer l'adresse retenue
(sinon les limites de tentatives par adresse se contournent)."""
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import BaseCase, tagged
from odoo.tools import config

from ..controllers import mobile_api as api


@tagged('post_install', '-at_install')
class TestClientIp(BaseCase):

    def ip(self, proxy_mode, forwarded=None, remote='172.18.0.5'):
        headers = {'X-Forwarded-For': forwarded} if forwarded is not None else {}
        fake = SimpleNamespace(httprequest=SimpleNamespace(headers=headers, remote_addr=remote))
        with patch.object(api, 'request', fake), patch.dict(config.options, {'proxy_mode': proxy_mode}):
            return api._client_ip()

    def test_derriere_le_proxy(self):
        # Le proxy ajoute l'adresse réelle EN DERNIER ; ce qui précède vient du client.
        self.assertEqual(self.ip(True, '41.66.1.2'), '41.66.1.2')
        self.assertEqual(self.ip(True, '6.6.6.6, 41.66.1.2'), '41.66.1.2')
        self.assertEqual(self.ip(True, '6.6.6.6,7.7.7.7,  41.66.1.2 '), '41.66.1.2')
        # Pas d'en-tête : l'adresse de la connexion.
        self.assertEqual(self.ip(True), '172.18.0.5')
        self.assertEqual(self.ip(True, ''), '172.18.0.5')

    def test_sans_proxy_en_tete_ignore(self):
        # Sans proxy_mode, l'en-tête vient forcément du client : ignoré.
        self.assertEqual(self.ip(False, '6.6.6.6'), '172.18.0.5')
        self.assertEqual(self.ip(False, '6.6.6.6, 41.66.1.2'), '172.18.0.5')

    def test_adresses_differentes_inventees_meme_resultat(self):
        seen = {self.ip(True, '10.0.%d.%d, 41.66.1.2' % (i, i)) for i in range(20)}
        self.assertEqual(seen, {'41.66.1.2'})
