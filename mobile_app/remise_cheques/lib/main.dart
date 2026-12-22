import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:intl/date_symbol_data_local.dart';

import 'core/api.dart';
import 'core/outbox.dart';
import 'core/session.dart';
import 'core/web_app.dart';
import 'ui/app_scope.dart';
import 'ui/home_screen.dart';
import 'ui/login_screen.dart';
import 'ui/theme.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  // Web (PWA) : remises en attente à l'abri de l'effacement automatique.
  if (kIsWeb) requestPersistentStorage();
  await initializeDateFormatting('fr_FR');
  final api = ApiClient();
  final session = Session(api);
  await session.load();
  final outbox = Outbox(api);
  await outbox.load();
  runApp(RemiseApp(session: session, outbox: outbox));
}

class RemiseApp extends StatelessWidget {
  const RemiseApp({super.key, required this.session, required this.outbox});

  final Session session;
  final Outbox outbox;

  @override
  Widget build(BuildContext context) {
    return AppScope(
      session: session,
      outbox: outbox,
      child: ListenableBuilder(
        listenable: session,
        builder: (context, _) => MaterialApp(
          title: 'Remise des chèques',
          debugShowCheckedModeBanner: false,
          theme: buildTheme(Brightness.light),
          darkTheme: buildTheme(Brightness.dark),
          themeMode: session.themeMode,
          locale: const Locale('fr', 'FR'),
          supportedLocales: const [Locale('fr', 'FR')],
          localizationsDelegates: const [
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          home: session.loggedIn
              ? HomeScreen(key: ValueKey(session.user!.id))
              : const LoginScreen(),
        ),
      ),
    );
  }
}
