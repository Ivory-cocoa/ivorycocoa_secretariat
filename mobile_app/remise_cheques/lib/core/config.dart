/// Configuration de l'application « Remise des chèques ».
library;

import 'package:flutter/foundation.dart' show kIsWeb;

class AppConfig {
  AppConfig._();

  /// Version affichée et envoyée au serveur. Doit rester égale à celle de
  /// pubspec.yaml (vérifié par un test).
  static const String version = '1.4.0';

  /// Numéro de build (après le « + » dans pubspec.yaml), comparé au
  /// ``version_code`` publié dans Odoo pour proposer la mise à jour.
  static const int versionCode = 15;

  /// Serveur Odoo. Production par défaut ; `--dart-define=BASE_URL=…` pour un
  /// serveur d'essai (build_apk.sh produit alors un APK « (test) »). Version
  /// web (PWA) : le serveur qui la sert (même origine que l'API).
  static const String _baseUrlOverride = String.fromEnvironment('BASE_URL');
  static const String productionUrl = 'https://odoo.ivorycocoa.ci';

  static String get baseUrl {
    if (_baseUrlOverride.isNotEmpty) return _baseUrlOverride;
    if (kIsWeb) return Uri.base.origin;
    return productionUrl;
  }

  static bool get isTestServer => baseUrl != productionUrl;

  static const String apiPrefix = '/api/secretariat/v1';

  /// Délai des requêtes ordinaires, et de la lecture de la décharge par
  /// l'IA (le serveur attend la réponse du modèle, jusqu'à deux minutes).
  static const Duration requestTimeout = Duration(seconds: 30);
  static const Duration checkTimeout = Duration(seconds: 170);

  /// Photo envoyée : côté le plus long, qualité JPEG. Le serveur ramène de
  /// toute façon l'image à 2000 px pour l'IA ; 2400 px garde une marge pour
  /// l'archive sans alourdir l'envoi sur un réseau mobile faible.
  static const int uploadMaxSide = 2400;
  static const int uploadQuality = 88;

  /// Le scanner de documents n'existe que sur Android.
  static bool get canUseDocumentScanner => !kIsWeb;
}
