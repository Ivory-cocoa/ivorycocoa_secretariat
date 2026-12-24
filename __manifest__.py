# -*- coding: utf-8 -*-
{
    'name': 'Secrétariat',
    'version': '17.0.4.18.0',
    'category': 'Administration',
    'summary': "Outils du secrétariat — tableau de bord, bons de carburant, facturation des stations, remise des chèques",
    'description': """
Secrétariat
===========

Module fourre-tout du secrétariat de direction. Les fonctionnalités sont
ajoutées au fur et à mesure des besoins ; chacune vit dans son propre
sous-menu et apporte sa section au tableau de bord.

Tableau de bord
---------------
Écran d'accueil du secrétariat (composant Owl) : ce qu'il reste à traiter,
les chiffres de la période comparés à la précédente, la tendance sur douze
mois, les palmarès, le suivi des dotations, les consommations inhabituelles,
les derniers bons saisis et les tarifs courants — avec les actions du
quotidien à portée de clic.

Fonctionnalité 1 — Bons de carburant
------------------------------------
Reprend et remplace le classeur Excel tenu à la main (« yasmina_petroleum.xlsx ») :

* Registre des bons de carburant : numéro du bon, date, engin, bénéficiaire,
  type de carburant, prix unitaire, quantité et total (calculé).
* Saisie à la chaîne en liste éditable, avec avertissements non bloquants
  (bon déjà saisi, date à venir, dotation mensuelle dépassée).
* Référentiels : engins, bénéficiaires (employés, services, tiers) et types de
  carburant avec leur prix courant.
* **Dotation mensuelle par engin** (quantité et/ou montant) : suivi de la
  consommation, filtre « en dépassement », pastille au tableau de bord.
* **Import Excel** du classeur existant : détection de l'en-tête, tolérance aux
  variantes d'orthographe des carburants, création automatique des
  référentiels manquants, dédoublonnage (le classeur d'origine recopie les
  feuilles d'un mois sur l'autre) et journal détaillé des lignes ignorées.
* **Export Excel** au format identique au classeur d'origine : une feuille par
  mois, mêmes colonnes, plus une feuille de synthèse optionnelle.
* **Rapports PDF** : le bon lui-même (A5, avec signatures) et l'état
  récapitulatif mensuel à faire viser par la direction.
* Analyse : vues liste / kanban / pivot / graphique pour suivre la
  consommation par engin, par bénéficiaire, par carburant et par mois.
* **Numérotation** : le numéro du bon (huit caractères) est proposé par un
  compteur démarrant au numéro de votre choix, et reste modifiable — la souche
  papier fait foi. Le compteur se recale sur le plus grand numéro utilisé.
* **Deux dates** : date d'émission et date d'utilisation. L'écart alimente le
  tableau de bord (délai moyen, médiane, répartition, bons en circulation) et
  déclenche des recommandations destinées à sensibiliser les porteurs de bons.

Fonctionnalité 2 — Facturation des stations
-------------------------------------------
Les stations facturent deux fois par mois : du 1er au 15, puis du 16 à la fin
du mois.

* **Facture de quinzaine** par station, regroupant les bons servis sur la
  période — rattachés à leur date d'utilisation quand elle est connue.
* **Génération en un clic** : une facture par station, avec aperçu préalable.
  Un bon n'appartient qu'à une seule facture, et une quinzaine déjà facturée
  n'est jamais dupliquée (index unique partiel).
* **Contrôle du relevé** : le montant réclamé par la station est confronté au
  total des bons ; tout écart doit être expliqué avant validation.
* **Suivi du règlement** : échéance, date de paiement, référence, et alerte
  sur les factures en retard.
* **États PDF et Excel** : la facture elle-même, et l'état annuel des factures
  mois par mois et station par station.
* **Station par défaut** paramétrable, pré-remplie à la saisie.

Fonctionnalité 3 — Remise des chèques
-------------------------------------
ICP remet ses chèques par deux secrétariats (San Pedro et Abidjan).

* **Destinations** : chaque secrétariat a ses secrétaires, ses fournisseurs
  rattachés (destination proposée par défaut à l'émission du chèque) et dit si
  le **suivi est obligatoire** (décharge exigée, relances) ou facultatif.
* **Autres chèques du bénéficiaire** : par destination, le Responsable
  choisit si la remise d'un chèque propose (ou non) les autres chèques « à
  remettre » du même bénéficiaire — au guichet, dans l'application mobile
  et dans les suggestions du contrôle par l'IA. Proposés par défaut.
* **Comptable** : la destination se choisit sur la ligne du chèque, et reste
  modifiable après validation de la demande jusqu'à la remise (bouton 📍 sur
  la ligne, « 📍 Destinations » sur la demande, action groupée sur la liste).
  L'écran d'affectation propose une destination pour chaque chèque et dit
  pourquoi (fournisseur rattaché, ses derniers chèques, même demande) ;
  rien n'est écrit avant « Appliquer », et l'opération s'annule d'un clic.
* **Fiche de remise** créée toute seule dès que le chèque est émis (imprimé,
  ou déclaré émis hors Odoo) ; mise « sans objet » s'il est annulé ou remis
  au brouillon, réactivée s'il est de nouveau émis.
* **Secrétaire** : ne voit que les chèques de ses destinations ; accuse
  réception, imprime la décharge pré-remplie, confirme la remise avec la
  décharge signée (scan ou photo) — un seul document pour plusieurs chèques
  d'un même bénéficiaire. La décharge est aussi jointe à la demande de
  paiement, pour la comptabilité.
* **Guichet de remise** (Chèques › Guichet de remise) : l'écran guidé de la
  secrétaire, en cinq étapes — trouver le chèque (douchette acceptée),
  dire qui le reçoit, joindre la décharge (glisser-déposer, Ctrl+V), la
  faire contrôler par l'IA avec la comparaison « attendu / lu », confirmer.
  Mêmes règles que l'application mobile ; récapitulatif toujours visible.
* **Mise à jour de l'application** : la dernière version publiée dans le
  catalogue « Applications mobiles » (s'il est installé) est proposée par une
  banderole ; téléchargement, contrôle de l'empreinte, puis installeur Android.
* **Cachet du fournisseur, à défaut pièce d'identité** : la décharge est
  la photocopie du chèque, portant le CACHET du fournisseur et la
  signature de la personne venue le retirer (son coursier le plus
  souvent). Sans cachet, la photocopie de la pièce d'identité du coursier
  y figure et son numéro est exigé. L'IA lit le cachet (nom, mentions) et
  le confronte au bénéficiaire ; le cachet d'ICP reproduit avec le chèque
  ne compte jamais. La secrétaire dit si le cachet y est (case
  préremplie) ; cachet annoncé mais non vu, photocopié ou au nom d'un
  autre : justification, Responsable averti. Par destination, la pièce
  peut être exigée à chaque remise, même avec le cachet ; ou, au
  contraire, tout cachet apposé peut suffire quel que soit son nom
  (« Nom porté par le cachet » : chèque au nom du gérant, cachet de la
  coopérative…) — le cachet d'ICP et la photocopie ne comptent jamais, et
  un cachet à un autre nom ne confirme pas le coursier d'office. Ce réglage
  vaut pour tous les fournisseurs de la destination, ou seulement / sauf
  ceux choisis ; il peut exiger un coursier déjà confirmé (par défaut, le
  cachet suffit). Le même cachet accepté deux fois : activité « Cachet à
  reconnaître » pour le Responsable.
* **Coursiers des fournisseurs** : le nom du coursier ne figure pas sur
  la décharge ; la secrétaire le lui demande, ou le choisit parmi les
  coursiers déjà venus pour ce fournisseur (guichet, assistant,
  application). Chaque remise enrichit le registre (nom, téléphone,
  pièce). Venu avec le cachet, le coursier est confirmé d'office ; un
  coursier pas encore confirmé qui vient SANS cachet déclenche la
  vigilance (secrétaire prévenue, activité « Coursier à confirmer » pour
  les Responsables, qui confirment ou écartent). Un coursier écarté ne
  reçoit pas le chèque, même sous un nom saisi autrement (même pièce ou
  même téléphone). Les remises déjà faites alimentent le registre à la
  mise à jour.
* **Noms du cachet sur la fiche du fournisseur** : nom commercial, ancien
  nom ou sigle très différent du nom d'Odoo, acceptés à la lecture du
  cachet ; « Reconnaître ce cachet » (Responsable) l'ajoute depuis une
  remise. Un nom de cachet n'habilite qu'un seul fournisseur : refusé s'il
  est déjà celui d'un autre fournisseur (nom de cachet ou nom d'un
  fournisseur du secrétariat) ou celui d'ICP.
* **Mandataires (cachets habilités)** : le cachet d'un intermédiaire (un
  courtier, par exemple KANASSUR) habilité à retirer les chèques de
  plusieurs fournisseurs (ATLANTA, GGA…), déclaré une fois avec ses
  fournisseurs et les dates du mandat ; reconnu pour eux seuls, tracé sur
  la remise (« Cachet du mandataire »), ajouté par « Reconnaître ce cachet ».
* **Application : nom du coursier prérempli** avec le nom du cachet quand
  la décharge ne porte pas son nom (ni pièce, ni nom écrit), à remplacer
  par le nom de la personne présente si ce n'est pas le fournisseur.
* **Pièce d'identité contrôlée** : quand elle est exigée, le numéro saisi
  par la secrétaire est confronté à celui que l'IA lit sur la photocopie
  de la pièce (nom et date d'expiration affichés) ; pièce absente,
  illisible ou différente : la remise doit être justifiée et le
  Responsable du secrétariat en est averti. La signature imprimée sur la
  pièce, reproduite par la photocopie, ne compte pas comme signature.
* **Identité lue sur la décharge** : la secrétaire joint (ou photographie)
  d'abord la décharge ; l'IA lit la photocopie de la pièce d'identité —
  type, numéro, nom et prénoms, date d'expiration — et préremplit « Qui
  reçoit le chèque ». La secrétaire compare avec la pièce présentée, corrige
  au besoin, complète le téléphone. La fiche garde d'où vient le numéro
  (lu, lu puis corrigé, saisi à la main) ; une pièce expirée est signalée
  sans bloquer. Pièce absente ou illisible : saisie à la main, justifiée.
* **Guide d'utilisation en ligne** (Chèques › Guide d'utilisation, bouton
  « ? » du guichet) : le guide de la secrétaire, captures à l'appui, servi
  par le module à toute personne connectée — jamais en accès public.
* **Application web pour iPhone** (Configuration › Application web
  (iPhone)) : la même application que l'APK, construite pour le navigateur
  (``mobile_app/remise_cheques/build_pwa.sh``), déposée en archive zip puis
  publiée ; Odoo la sert à l'adresse ``/secretariat/app/``. Sur l'iPhone :
  Safari › Partager › « Sur l'écran d'accueil ». Une seule version est en
  ligne : l'archive est vérifiée au dépôt (fichiers attendus, adresse de
  base, version) et le retour à une version précédente se fait en la
  republiant. L'application s'ouvre sans réseau, garde les remises en
  attente sur le téléphone (photos comprises) et propose « Mettre à jour »
  dès qu'une nouvelle version est publiée. « Envoyer le lien » adresse par
  e-mail le lien et les étapes d'installation ; le QR code de la version
  publiée s'ouvre avec l'appareil photo de l'iPhone.
* **Tableau de bord** de la remise, recherche des chèques et des décharges
  (aperçu en un clic), analyse des délais.
* **Relances** : délais d'alerte et critique par destination ; chaque matin,
  activité sur les chèques critiques et récapitulatif des chèques en retard.
  Chèque annulé APRÈS sa remise : activité pour le récupérer.

Profils et fonctionnalités
--------------------------

* **Secrétaire** : l'accès à l'application, rien de plus. Les
  fonctionnalités s'accordent une à une, secrétaire par secrétaire
  (Configuration › Accès des secrétaires) :

  - **Carburant** : bons, import/export Excel, état mensuel, engins et
    bénéficiaires ;
  - **Facturation des stations** (inclut le carburant) ;
  - **Remise des chèques** : accordée d'office aux secrétaires d'une
    destination.

  Une fonctionnalité non accordée n'apparaît ni dans les menus ni dans le
  tableau de bord, et le serveur en refuse l'usage. Exemple : la secrétaire
  d'Abidjan n'a que la remise des chèques.
* **Responsable du secrétariat** : toutes les fonctionnalités, plus la
  configuration, la suppression des bons, l'annulation d'une remise et
  l'attribution des accès.
    """,
    'author': 'ICP',
    'website': 'https://www.ivorycocoa.ci',
    'license': 'LGPL-3',
    'depends': [
        'base',
        'mail',
        'hr',
        'payment_request_validation',
    ],
    'external_dependencies': {
        'python': ['openpyxl'],
    },
    'data': [
        # Security
        'security/secretariat_security.xml',
        'security/secretariat_feature_security.xml',
        'security/ir.model.access.csv',
        'security/secretariat_cheque_security.xml',
        # Data
        'data/secretariat_sequence_data.xml',
        'data/secretariat_fuel_data.xml',
        'data/secretariat_cheque_data.xml',
        # Reports (les actions sont référencées par les vues)
        'report/secretariat_report_actions.xml',
        'report/secretariat_fuel_voucher_templates.xml',
        'report/secretariat_fuel_monthly_templates.xml',
        'report/secretariat_fuel_invoice_templates.xml',
        'report/secretariat_fuel_invoice_annual_templates.xml',
        'report/secretariat_cheque_discharge_templates.xml',
        # Views
        'views/secretariat_fuel_type_views.xml',
        'views/secretariat_vehicle_views.xml',
        'views/secretariat_beneficiary_views.xml',
        'views/secretariat_fuel_voucher_views.xml',
        'views/secretariat_fuel_invoice_views.xml',
        'views/secretariat_dashboard_views.xml',
        'views/secretariat_config_settings_views.xml',
        'views/secretariat_cheque_destination_views.xml',
        'views/secretariat_cheque_delivery_views.xml',
        'views/secretariat_courier_views.xml',
        'views/secretariat_stamp_agent_views.xml',
        'views/secretariat_pwa_release_views.xml',
        'views/secretariat_cheque_dashboard_views.xml',
        'views/payment_request_check_views.xml',
        'views/secretariat_discharge_check_views.xml',
        # Wizards
        'wizards/secretariat_fuel_import_wizard_views.xml',
        'wizards/secretariat_fuel_export_wizard_views.xml',
        'wizards/secretariat_fuel_monthly_report_wizard_views.xml',
        'wizards/secretariat_merge_wizard_views.xml',
        'wizards/secretariat_fuel_invoice_generate_wizard_views.xml',
        'wizards/secretariat_fuel_invoice_annual_wizard_views.xml',
        'wizards/secretariat_settings_wizard_views.xml',
        'wizards/secretariat_cheque_wizards_views.xml',
        'wizards/secretariat_access_wizard_views.xml',
        'wizards/secretariat_discharge_settings_wizard_views.xml',
        'wizards/secretariat_pwa_invite_wizard_views.xml',
        # Menus (en dernier : référencent les actions ci-dessus)
        'views/secretariat_menu_views.xml',
        'data/secretariat_mobile_app_data.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ivorycocoa_secretariat/static/src/css/secretariat_dashboard.css',
            'ivorycocoa_secretariat/static/src/js/secretariat_dashboard.js',
            'ivorycocoa_secretariat/static/src/xml/secretariat_dashboard.xml',
            'ivorycocoa_secretariat/static/src/css/secretariat_cheque_dashboard.css',
            'ivorycocoa_secretariat/static/src/js/secretariat_cheque_dashboard.js',
            'ivorycocoa_secretariat/static/src/xml/secretariat_cheque_dashboard.xml',
            'ivorycocoa_secretariat/static/src/css/secretariat_cheque_desk.css',
            'ivorycocoa_secretariat/static/src/js/secretariat_cheque_desk.js',
            'ivorycocoa_secretariat/static/src/xml/secretariat_cheque_desk.xml',
            'ivorycocoa_secretariat/static/src/scss/secretariat_cheque_routing.scss',
            'ivorycocoa_secretariat/static/src/js/secretariat_cheque_routing.js',
            'ivorycocoa_secretariat/static/src/xml/secretariat_cheque_routing.xml',
        ],
        # Mode sombre (chargé seulement quand l'utilisateur l'a choisi) :
        # le guichet redéfinit ses propres couleurs.
        'web.assets_web_dark': [
            'ivorycocoa_secretariat/static/src/css/secretariat_cheque_desk_dark.css',
            'ivorycocoa_secretariat/static/src/scss/secretariat_cheque_routing.dark.scss',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': True,
    'auto_install': False,
}
