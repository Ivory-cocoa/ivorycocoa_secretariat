import 'dart:convert';
import 'dart:js_interop';
import 'dart:js_interop_unsafe';

import 'package:http/http.dart' as http;
import 'package:web/web.dart' as web;

import 'web_release.dart';

/// `version.json` à côté de l'application, sans cache (ni navigateur, ni
/// service worker : il le laisse passer).
Future<WebRelease?> fetchPublishedWebRelease() async {
  try {
    final base = Uri.parse(web.document.baseURI);
    final uri = base
        .resolve('version.json')
        .replace(
          queryParameters: {'t': '${DateTime.now().millisecondsSinceEpoch}'},
        );
    final response = await http
        .get(uri, headers: {'Cache-Control': 'no-cache'})
        .timeout(const Duration(seconds: 15));
    if (response.statusCode != 200) return null;
    return WebRelease.fromJson(jsonDecode(response.body));
  } catch (_) {
    return null;
  }
}

/// Recharge l'application sur sa nouvelle version : le service worker est
/// d'abord relu, puis la page rechargée (le réseau passe avant le cache).
Future<void> reloadForUpdate() async {
  try {
    final registration = await web.window.navigator.serviceWorker
        .getRegistration()
        .toDart;
    if (registration != null) await registration.update().toDart;
  } catch (_) {}
  web.window.location.reload();
}

/// Demande au navigateur de ne pas effacer les données de l'application
/// (remises en attente) quand l'espace manque.
Future<bool> requestPersistentStorage() async {
  try {
    return (await web.window.navigator.storage.persist().toDart).toDart;
  } catch (_) {
    return false;
  }
}

/// Ouverte depuis l'écran d'accueil (et non dans un onglet de Safari).
bool get isInstalledWebApp {
  try {
    if (web.window.matchMedia('(display-mode: standalone)').matches) {
      return true;
    }
    final standalone = web.window.navigator.getProperty('standalone'.toJS);
    return standalone.isA<JSBoolean>() && (standalone as JSBoolean).toDart;
  } catch (_) {
    return true;
  }
}
