import 'web_release.dart';

Future<WebRelease?> fetchPublishedWebRelease() async => null;

Future<void> reloadForUpdate() async {}

Future<bool> requestPersistentStorage() async => false;

/// Application installée sur l'écran d'accueil (toujours vrai sur Android).
bool get isInstalledWebApp => true;
