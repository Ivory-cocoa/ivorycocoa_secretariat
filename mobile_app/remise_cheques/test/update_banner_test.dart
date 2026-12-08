// Banderole de mise à jour : lecture de /me et affichage.
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:remise_cheques/core/apk_update.dart';
import 'package:remise_cheques/core/config.dart';
import 'package:remise_cheques/core/models.dart';

Map<String, dynamic> _me({Object? update}) => {
  'user': {
    'id': 6,
    'name': 'N\'GUESSAN Aya',
    'login': 'secretaire',
    'email': 'secretaire@formation.ci',
    'is_manager': false,
  },
  'company': 'Ivory Cocoa Products',
  'destinations': const [],
  'delivered_today': 0,
  'to_review': 0,
  'ai_configured': true,
  'min_app_version': '',
  'update': update,
};

Map<String, dynamic> _published(int code) => {
  'version': '9.9.$code',
  'version_code': code,
  'url': 'https://odoo.ivorycocoa.ci/m/remise_cheques/6.1.sig',
  'sha256': 'ABCDEF',
  'release_notes': '',
  'file_size': 22020096,
};

Widget _host(ApkUpdate? update) => MaterialApp(
  home: Scaffold(
    body: UpdateBanner(
      update: update,
      currentVersionCode: AppConfig.versionCode,
      updater: ApkUpdater(),
    ),
  ),
);

void main() {
  test('/me sans catalogue ni version publiée : pas de mise à jour', () {
    expect(Me.fromJson(_me()).update, isNull);
    expect(Me.fromJson(_me(update: false)).update, isNull);
    expect(Me.fromJson(_me(update: {'version': '2.0.0'})).update, isNull);
  });

  test('/me avec une version publiée', () {
    final update = Me.fromJson(
      _me(update: _published(AppConfig.versionCode + 1)),
    ).update!;
    expect(update.versionCode, AppConfig.versionCode + 1);
    expect(update.url, contains('/m/remise_cheques/'));
    expect(update.sha256, 'abcdef'); // comparée en minuscules
    expect(update.isNewerThan(AppConfig.versionCode), isTrue);
  });

  testWidgets('banderole pour une version plus récente seulement', (
    tester,
  ) async {
    final newer = ApkUpdate.fromMap(_published(AppConfig.versionCode + 1));
    await tester.pumpWidget(_host(newer));
    expect(
      find.text('Nouvelle version 9.9.${AppConfig.versionCode + 1} disponible'),
      findsOneWidget,
    );
    expect(find.text('Mettre à jour'), findsOneWidget);
    expect(find.textContaining('21,0 Mo'), findsOneWidget);

    for (final code in [AppConfig.versionCode, AppConfig.versionCode - 1]) {
      await tester.pumpWidget(_host(ApkUpdate.fromMap(_published(code))));
      expect(find.text('Mettre à jour'), findsNothing, reason: 'code $code');
    }
  });
}
