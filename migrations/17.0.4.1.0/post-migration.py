# -*- coding: utf-8 -*-
"""17.0.4.1.0 — accès aux fonctionnalités du secrétariat, secrétaire par secrétaire.

Jusqu'ici, « Secrétaire » donnait tout (carburant, facturation, chèques).
Désormais chaque fonctionnalité est un groupe à part. Pour que personne ne
perde ce qu'il utilisait la veille, chaque secrétaire existante sans
fonctionnalité reçoit carburant et facturation ; les secrétaires des
destinations de chèques reçoivent la remise des chèques. Le Responsable
restreint ensuite (Secrétariat › Configuration › Accès des secrétaires).
"""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    from odoo.addons.ivorycocoa_secretariat.hooks import align_feature_groups
    align_feature_groups(env, legacy=True)
