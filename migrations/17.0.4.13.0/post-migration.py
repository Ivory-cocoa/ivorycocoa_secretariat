# -*- coding: utf-8 -*-
"""17.0.4.13.0 — registre des coursiers des fournisseurs.

Les remises déjà confirmées alimentent le registre : chaque personne qui a
retiré un chèque devient un coursier « confirmé » (historique) de son
fournisseur, sans activité pour les Responsables. Ainsi, au premier jour,
les coursiers habituels sont déjà connus et seuls les vrais nouveaux venus
sans cachet déclenchent la vigilance.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    count = env['secretariat.courier']._backfill_from_history()
    _logger.info("Registre des coursiers : %d remise(s) reprise(s) de l'historique, "
                 "%d coursier(s).", count, env['secretariat.courier'].search_count([]))
