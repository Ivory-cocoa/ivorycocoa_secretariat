/// Session : jeton (stockage chiffré), utilisateur, identifiant
/// d'installation, préférences d'affichage.
library;

import 'dart:convert';
import 'dart:math';

import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'api.dart';
import 'models.dart';

class Session extends ChangeNotifier {
  Session(this.api) {
    api.onUnauthorized = _expired;
  }

  final ApiClient api;
  static const _secure = FlutterSecureStorage();
  static const _kToken = 'rc_token';
  static const _kUser = 'rc_user';
  static const _kInstall = 'rc_install_id';
  static const _kTheme = 'rc_theme';
  static const _kLogin = 'rc_last_login';

  AppUser? user;
  String installId = '';
  String lastLogin = '';
  ThemeMode themeMode = ThemeMode.system;
  bool expired = false;

  bool get loggedIn => api.token != null && user != null;

  Future<void> load() async {
    final prefs = await SharedPreferences.getInstance();
    installId = prefs.getString(_kInstall) ?? '';
    if (installId.isEmpty) {
      installId = randomId();
      await prefs.setString(_kInstall, installId);
    }
    lastLogin = prefs.getString(_kLogin) ?? '';
    themeMode = switch (prefs.getString(_kTheme)) {
      'light' => ThemeMode.light,
      'dark' => ThemeMode.dark,
      _ => ThemeMode.system,
    };
    try {
      api.token = await _secure.read(key: _kToken);
    } catch (_) {
      api.token =
          null; // stockage illisible (restauration d'un autre téléphone)
    }
    final rawUser = prefs.getString(_kUser);
    if (api.token != null && rawUser != null) {
      try {
        user = AppUser.fromJson(jsonDecode(rawUser) as Map<String, dynamic>);
      } catch (_) {
        api.token = null;
      }
    }
    notifyListeners();
  }

  Future<void> signIn(String token, AppUser newUser, String login) async {
    api.token = token;
    user = newUser;
    expired = false;
    lastLogin = login;
    await _secure.write(key: _kToken, value: token);
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_kUser, jsonEncode(newUser.toJson()));
    await prefs.setString(_kLogin, login);
    notifyListeners();
  }

  Future<void> signOut({bool remote = true}) async {
    if (remote) await api.logout();
    api.token = null;
    user = null;
    try {
      await _secure.delete(key: _kToken);
    } catch (_) {}
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_kUser);
    notifyListeners();
  }

  void _expired() {
    if (api.token == null) return;
    expired = true;
    signOut(remote: false);
  }

  Future<void> setThemeMode(ThemeMode mode) async {
    themeMode = mode;
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_kTheme, switch (mode) {
      ThemeMode.light => 'light',
      ThemeMode.dark => 'dark',
      ThemeMode.system => 'system',
    });
    notifyListeners();
  }
}

/// Identifiant aléatoire (forme UUID v4), pour l'installation et pour
/// rendre un envoi rejouable sans doublon.
String randomId() {
  final rnd = Random.secure();
  final b = List<int>.generate(16, (_) => rnd.nextInt(256));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  final h = b.map((x) => x.toRadixString(16).padLeft(2, '0')).join();
  return '${h.substring(0, 8)}-${h.substring(8, 12)}-${h.substring(12, 16)}-'
      '${h.substring(16, 20)}-${h.substring(20)}';
}

/// Compare deux versions « 1.2.3 ». Négatif si a < b.
int compareVersions(String a, String b) {
  List<int> parts(String v) =>
      v.split('.').map((p) => int.tryParse(p.trim()) ?? 0).toList();
  final x = parts(a), y = parts(b);
  for (var i = 0; i < max(x.length, y.length); i++) {
    final d = (i < x.length ? x[i] : 0) - (i < y.length ? y[i] : 0);
    if (d != 0) return d;
  }
  return 0;
}
