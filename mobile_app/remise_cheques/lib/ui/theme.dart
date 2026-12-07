/// Thème clair et sombre, couleurs d'état lisibles dans les deux.
library;

import 'package:flutter/material.dart';

const brand = Color(0xFF305496);

/// Couleurs d'état (succès, attention, danger, info) : fond doux et texte
/// contrasté, définis pour le clair ET le sombre.
@immutable
class StatusColors extends ThemeExtension<StatusColors> {
  const StatusColors({
    required this.success,
    required this.onSuccess,
    required this.warning,
    required this.onWarning,
    required this.danger,
    required this.onDanger,
    required this.info,
    required this.onInfo,
  });

  final Color success,
      onSuccess,
      warning,
      onWarning,
      danger,
      onDanger,
      info,
      onInfo;

  static const light = StatusColors(
    success: Color(0xFFE3F4E8),
    onSuccess: Color(0xFF14592C),
    warning: Color(0xFFFFF1D6),
    onWarning: Color(0xFF7A4A00),
    danger: Color(0xFFFDE3E1),
    onDanger: Color(0xFF8C1D18),
    info: Color(0xFFE3ECFA),
    onInfo: Color(0xFF1F3D73),
  );

  static const dark = StatusColors(
    success: Color(0xFF173A24),
    onSuccess: Color(0xFFA6E3B8),
    warning: Color(0xFF3D2E0F),
    onWarning: Color(0xFFFFD58A),
    danger: Color(0xFF451A18),
    onDanger: Color(0xFFFFB4AB),
    info: Color(0xFF1A2A45),
    onInfo: Color(0xFFB4CCF5),
  );

  @override
  StatusColors copyWith() => this;

  @override
  StatusColors lerp(ThemeExtension<StatusColors>? other, double t) => this;
}

enum Tone { success, warning, danger, info, neutral }

extension ThemeX on BuildContext {
  ThemeData get theme => Theme.of(this);
  ColorScheme get colors => Theme.of(this).colorScheme;
  TextTheme get text => Theme.of(this).textTheme;
  StatusColors get status => Theme.of(this).extension<StatusColors>()!;

  (Color, Color) tone(Tone tone) => switch (tone) {
    Tone.success => (status.success, status.onSuccess),
    Tone.warning => (status.warning, status.onWarning),
    Tone.danger => (status.danger, status.onDanger),
    Tone.info => (status.info, status.onInfo),
    Tone.neutral => (colors.surfaceContainerHighest, colors.onSurfaceVariant),
  };
}

ThemeData buildTheme(Brightness brightness) {
  final scheme = ColorScheme.fromSeed(seedColor: brand, brightness: brightness);
  final base = ThemeData(
    colorScheme: scheme,
    useMaterial3: true,
    brightness: brightness,
    extensions: [
      brightness == Brightness.dark ? StatusColors.dark : StatusColors.light,
    ],
  );
  return base.copyWith(
    appBarTheme: AppBarTheme(
      backgroundColor: brightness == Brightness.dark ? scheme.surface : brand,
      foregroundColor: brightness == Brightness.dark
          ? scheme.onSurface
          : Colors.white,
      centerTitle: false,
    ),
    cardTheme: CardThemeData(
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(color: scheme.outlineVariant),
      ),
    ),
    inputDecorationTheme: const InputDecorationTheme(
      border: OutlineInputBorder(),
      isDense: false,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size(64, 52),
        textStyle: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(minimumSize: const Size(64, 48)),
    ),
  );
}
