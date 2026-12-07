/// Accès aux services (session, file d'attente) depuis n'importe quel écran.
library;

import 'package:flutter/widgets.dart';

import '../core/api.dart';
import '../core/outbox.dart';
import '../core/session.dart';

class AppScope extends InheritedWidget {
  const AppScope({
    super.key,
    required this.session,
    required this.outbox,
    required super.child,
  });

  final Session session;
  final Outbox outbox;

  ApiClient get api => session.api;

  static AppScope of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<AppScope>()!;

  @override
  bool updateShouldNotify(AppScope oldWidget) =>
      session != oldWidget.session || outbox != oldWidget.outbox;
}
