# -*- coding: utf-8 -*-
"""Mise en cohérence à l'installation.

Deux réglages ne peuvent pas être livrés en données XML :

* les **seuils de délai d'utilisation** doivent exister sur les sociétés déjà
  créées, qui n'ont pas vu passer la valeur par défaut du champ ;
* le **compteur des bons** doit démarrer au-dessus du plus grand numéro déjà
  enregistré, sinon la première saisie proposerait un numéro déjà utilisé.

La même mise en cohérence est rejouée par la migration 17.0.3.0.0, pour les
bases qui mettent le module à jour au lieu de l'installer.
"""

import base64
import logging

from odoo.tools import file_open

_logger = logging.getLogger(__name__)

#: Fiche de l'application « Remise des chèques » dans le catalogue
#: « Applications mobiles » (module mobile_app_distribution, facultatif).
MOBILE_APP_CODE = 'remise_cheques'
MOBILE_APP_PACKAGE = 'ci.ivorycocoa.remise_cheques'
MOBILE_APP_ICON = 'ivorycocoa_secretariat/mobile_app/remise_cheques/assets/icon/app_icon.png'


def post_init_hook(env):
    align_companies(env)
    align_voucher_sequence(env)
    align_feature_groups(env)


def ensure_mobile_app_entry(env):
    """Inscrit l'application au catalogue « Applications mobiles », si ce
    module est installé, pour que la banderole de mise à jour de l'application
    trouve les versions publiées. Rejouée à chaque installation et mise à jour
    du module (data/secretariat_mobile_app_data.xml). Il ne reste alors qu'à publier l'APK
    (Applications mobiles › Remise des chèques › Publier une version).

    Ne modifie jamais une fiche existante (même code ou même paquet, archivée
    comprise) : l'administrateur garde la main. Renvoie la fiche, ou False.
    """
    if 'mobile.app' not in env:
        return False
    App = env['mobile.app'].sudo().with_context(active_test=False)
    existing = App.search(['|', ('code', '=', MOBILE_APP_CODE),
                           ('package_name', '=', MOBILE_APP_PACKAGE)], limit=1)
    if existing:
        return existing
    groups = env['res.groups']
    for xmlid in ('ivorycocoa_secretariat.group_secretariat_cheque',
                  'ivorycocoa_secretariat.group_secretariat_manager'):
        groups |= env.ref(xmlid, raise_if_not_found=False) or env['res.groups']
    vals = {
        'name': "Remise des chèques",
        'code': MOBILE_APP_CODE,
        'package_name': MOBILE_APP_PACKAGE,
        'description': "Application des secrétariats : remise des chèques aux "
                       "fournisseurs, décharge photographiée et contrôlée.",
        'group_ids': [(6, 0, groups.ids)],
    }
    try:
        with file_open(MOBILE_APP_ICON, 'rb') as icon:
            vals['icon'] = base64.b64encode(icon.read())
    except (OSError, ValueError):
        _logger.info("Icône de l'application introuvable (%s) : fiche sans icône.",
                     MOBILE_APP_ICON)
    app = App.create(vals)
    _logger.info("Application « Remise des chèques » inscrite au catalogue des "
                 "applications mobiles (code %s).", MOBILE_APP_CODE)
    return app


#: Fonctionnalités du secrétariat (17.0.4.1.0), dans l'ordre d'affichage.
FEATURE_GROUPS = (
    'ivorycocoa_secretariat.group_secretariat_fuel',
    'ivorycocoa_secretariat.group_secretariat_billing',
    'ivorycocoa_secretariat.group_secretariat_cheque',
)


def align_feature_groups(env, legacy=False):
    """Met en place l'accès par fonctionnalité. Idempotent.

    * Le Responsable du secrétariat a toutes les fonctionnalités. Son groupe
      est livré en données « noupdate » : une mise à jour ne lui ajouterait
      pas les nouvelles implications, d'où cette écriture explicite (qui les
      propage aussi à ses membres).
    * ``legacy`` (migration depuis une version où « Secrétaire » donnait tout) :
      chaque secrétaire qui n'a encore AUCUNE fonctionnalité garde ce qu'elle
      avait — carburant et facturation. Rien n'est retiré à personne ; le
      Responsable restreint ensuite qui il veut (Accès des secrétaires).
    * Les secrétaires d'une destination de chèques reçoivent « Remise des
      chèques ».
    """
    ref = env.ref
    user_group = ref('ivorycocoa_secretariat.group_secretariat_user').sudo()
    manager = ref('ivorycocoa_secretariat.group_secretariat_manager').sudo()
    fuel, billing, cheque = (ref(xmlid).sudo() for xmlid in FEATURE_GROUPS)
    features = fuel | billing | cheque

    legacy_users = env['res.users'].browse()
    if legacy:
        legacy_users = user_group.users.filtered(
            lambda u: not (u.groups_id & features) and not (u.groups_id & manager))

    manager.write({'implied_ids': [(4, group.id) for group in features]})
    if legacy_users:
        # « Facturation » implique « Carburant » : les deux sont accordés.
        billing.write({'users': [(4, user.id) for user in legacy_users]})
        _logger.info("Secrétariat : carburant et facturation conservés pour %s",
                     ", ".join(legacy_users.mapped('login')))

    secretaries = env['secretariat.cheque.destination'].sudo().with_context(
        active_test=False).search([]).user_ids.filtered(lambda u: not u.share)
    missing = secretaries - cheque.users
    if missing:
        cheque.write({'users': [(4, user.id) for user in missing]})

    user_group.write({'comment': (
        "Accès à l'application Secrétariat. Les fonctionnalités (carburant, "
        "facturation des stations, remise des chèques) s'accordent à part : "
        "Secrétariat › Configuration › Accès des secrétaires.")})


def align_companies(env):
    """Donne des seuils exploitables aux sociétés antérieures au module."""
    companies = env['res.company'].sudo().search([
        '|',
        ('secretariat_usage_alert_days', '=', 0),
        ('secretariat_usage_critical_days', '=', 0),
    ])
    for company in companies:
        alert, critical = company._secretariat_usage_thresholds()
        company.write({
            'secretariat_usage_alert_days': alert,
            'secretariat_usage_critical_days': critical,
        })


def align_voucher_sequence(env):
    """Cale le compteur juste au-dessus du plus grand numéro enregistré."""
    Voucher = env['secretariat.fuel.voucher']
    sequence = Voucher._number_sequence()
    if not sequence or sequence.implementation != 'standard':
        return
    highest = Voucher._highest_recorded_number()
    if highest is None:
        return
    if highest + 1 > sequence.number_next_actual:
        sequence.number_next_actual = highest + 1
        _logger.info(
            "Secrétariat : compteur des bons calé sur %s.", highest + 1)
