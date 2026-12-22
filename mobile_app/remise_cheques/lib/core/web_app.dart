/// Fonctions propres à la version web (PWA) : version publiée, mise à jour
/// par rechargement, stockage persistant. Sans effet sur Android.
library;

export 'web_app_web.dart' if (dart.library.io) 'web_app_io.dart';
