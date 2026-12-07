/// Connexion par code reçu par e-mail (pas de mot de passe sur le téléphone).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../core/api.dart';
import '../core/config.dart';
import 'app_scope.dart';
import 'theme.dart';
import 'widgets.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({super.key});

  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _login = TextEditingController();
  final _code = TextEditingController();
  bool _codeSent = false;
  bool _busy = false;
  String? _error;
  String? _info;
  int _wait = 0;
  Timer? _timer;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final session = AppScope.of(context).session;
    if (_login.text.isEmpty) _login.text = session.lastLogin;
    if (session.expired && _info == null) {
      _info = 'Votre session a expiré : reconnectez-vous.';
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    _login.dispose();
    _code.dispose();
    super.dispose();
  }

  void _countdown(int seconds) {
    _timer?.cancel();
    setState(() => _wait = seconds);
    _timer = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted) return t.cancel();
      setState(() => _wait = _wait > 0 ? _wait - 1 : 0);
      if (_wait == 0) t.cancel();
    });
  }

  Future<void> _requestCode() async {
    final login = _login.text.trim();
    if (login.isEmpty) {
      setState(
        () => _error = 'Saisissez votre identifiant ou votre adresse e-mail.',
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final wait = await AppScope.of(context).api.requestOtp(login);
      setState(() {
        _codeSent = true;
        _info =
            'Si ce compte a accès à l’application, un code à 6 chiffres '
            'vient d’être envoyé par e-mail.';
      });
      _countdown(wait);
    } on ApiException catch (e) {
      setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _verify() async {
    final code = _code.text.trim();
    if (code.length != 6) {
      setState(() => _error = 'Le code compte 6 chiffres.');
      return;
    }
    final scope = AppScope.of(context);
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final login = _login.text.trim();
      final (token, user) = await scope.api.verifyOtp(
        login,
        code,
        scope.session.installId,
      );
      await scope.session.signIn(token, user, login);
    } on ApiException catch (e) {
      setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 440),
              child: AutofillGroup(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Icon(
                      Icons.mark_email_read_outlined,
                      size: 64,
                      color: context.colors.primary,
                    ),
                    const SizedBox(height: 12),
                    Text(
                      'Remise des chèques',
                      textAlign: TextAlign.center,
                      style: context.text.headlineSmall?.copyWith(
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      'Secrétariats ICP — San Pedro, Abidjan',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: context.colors.onSurfaceVariant),
                    ),
                    if (AppConfig.isTestServer) ...[
                      const SizedBox(height: 12),
                      Banner2(
                        tone: Tone.warning,
                        title: 'Serveur d’essai',
                        body: AppConfig.baseUrl,
                      ),
                    ],
                    const SizedBox(height: 28),
                    TextField(
                      controller: _login,
                      enabled: !_codeSent && !_busy,
                      keyboardType: TextInputType.emailAddress,
                      autofillHints: const [
                        AutofillHints.email,
                        AutofillHints.username,
                      ],
                      textInputAction: TextInputAction.done,
                      onSubmitted: (_) => _requestCode(),
                      decoration: const InputDecoration(
                        labelText: 'Identifiant ou e-mail Odoo',
                        prefixIcon: Icon(Icons.person_outline),
                      ),
                    ),
                    if (_codeSent) ...[
                      const SizedBox(height: 16),
                      TextField(
                        controller: _code,
                        autofocus: true,
                        enabled: !_busy,
                        keyboardType: TextInputType.number,
                        autofillHints: const [AutofillHints.oneTimeCode],
                        maxLength: 6,
                        inputFormatters: [
                          FilteringTextInputFormatter.digitsOnly,
                        ],
                        textAlign: TextAlign.center,
                        style: const TextStyle(
                          fontSize: 26,
                          letterSpacing: 10,
                          fontWeight: FontWeight.w700,
                        ),
                        onChanged: (v) {
                          if (v.length == 6) _verify();
                        },
                        decoration: const InputDecoration(
                          labelText: 'Code reçu par e-mail',
                          counterText: '',
                        ),
                      ),
                    ],
                    if (_info != null) ...[
                      const SizedBox(height: 16),
                      Banner2(tone: Tone.info, title: _info!),
                    ],
                    if (_error != null) ...[
                      const SizedBox(height: 16),
                      Banner2(tone: Tone.danger, title: _error!),
                    ],
                    const SizedBox(height: 20),
                    FilledButton.icon(
                      onPressed: _busy
                          ? null
                          : (_codeSent ? _verify : _requestCode),
                      icon: _busy
                          ? const SizedBox.square(
                              dimension: 20,
                              child: CircularProgressIndicator(
                                strokeWidth: 2.5,
                              ),
                            )
                          : Icon(_codeSent ? Icons.login : Icons.send),
                      label: Text(
                        _codeSent ? 'Se connecter' : 'Recevoir un code',
                      ),
                    ),
                    if (_codeSent) ...[
                      const SizedBox(height: 8),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          TextButton(
                            onPressed: _busy
                                ? null
                                : () => setState(() {
                                    _codeSent = false;
                                    _code.clear();
                                    _info = null;
                                  }),
                            child: const Text('Changer d’identifiant'),
                          ),
                          TextButton(
                            onPressed: _busy || _wait > 0 ? null : _requestCode,
                            child: Text(
                              _wait > 0
                                  ? 'Renvoyer ($_wait s)'
                                  : 'Renvoyer le code',
                            ),
                          ),
                        ],
                      ),
                    ],
                    const SizedBox(height: 24),
                    Text(
                      'Version ${AppConfig.version}',
                      textAlign: TextAlign.center,
                      style: context.text.bodySmall?.copyWith(
                        color: context.colors.outline,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
