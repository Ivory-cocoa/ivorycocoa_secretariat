/// Contrôle de la photo AVANT envoi : définition, netteté, lumière.
///
/// Le but n'est pas de juger le contenu (c'est le travail de l'IA côté
/// serveur) mais d'éviter d'envoyer — et de faire attendre la secrétaire
/// pour — une photo que personne ne pourra lire. Les seuils sont prudents :
/// seule une photo franchement inutilisable est refusée ; un doute donne un
/// avertissement, et la secrétaire choisit.
library;

import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:image/image.dart' as img;

import 'config.dart';

enum Severity { warning, blocking }

class PhotoIssue {
  const PhotoIssue(this.code, this.message, this.severity);

  final String code;
  final String message;
  final Severity severity;
}

class PhotoReport {
  PhotoReport({
    required this.width,
    required this.height,
    required this.sharpness,
    required this.brightness,
    required this.contrast,
    required this.issues,
    required this.upload,
    Uint8List? preview,
  }) : preview = preview ?? upload;

  final int width;
  final int height;

  /// Variance du laplacien sur l'image réduite : plus c'est haut, plus c'est net.
  final double sharpness;

  /// Luminosité moyenne (0-255) et écart type.
  final double brightness;
  final double contrast;
  final List<PhotoIssue> issues;

  /// JPEG redressé et réduit, prêt à envoyer (vide si l'image est illisible).
  final Uint8List upload;

  /// Aperçu affiché à la secrétaire, même pour une photo refusée : elle voit
  /// ce qui ne va pas (vide seulement si le fichier est illisible).
  final Uint8List preview;

  bool get blocking => issues.any((i) => i.severity == Severity.blocking);
  bool get perfect => issues.isEmpty;

  /// Note de 0 à 100, pour une jauge simple.
  int get score {
    final s = (sharpness / Thresholds.goodSharpness).clamp(0.0, 1.0);
    final r = (max(width, height) / Thresholds.goodSide).clamp(0.0, 1.0);
    final l = brightness < Thresholds.darkWarn
        ? brightness / Thresholds.darkWarn
        : 1.0;
    return (100 * (0.6 * s + 0.25 * r + 0.15 * l)).round().clamp(0, 100);
  }
}

class Thresholds {
  Thresholds._();

  static const int minSide = 1200; // en dessous : refus
  static const int goodSide = 1600; // en dessous : avertissement
  static const double blurBlock = 25;
  static const double blurWarn = 70;
  static const double goodSharpness = 180;
  static const double darkBlock = 45;
  static const double darkWarn = 80;
  static const double lowContrast = 22;

  /// Côté le plus long de l'image analysée (la mesure de netteté dépend de
  /// l'échelle : on la fait toujours à la même).
  static const int analysisSide = 1000;
}

/// Analyse en tâche de fond (l'interface reste fluide).
Future<PhotoReport> analyzePhoto(Uint8List raw) => compute(_analyze, raw);

PhotoReport _analyze(Uint8List raw) {
  final decoded = img.decodeImage(raw);
  if (decoded == null) {
    return PhotoReport(
      width: 0,
      height: 0,
      sharpness: 0,
      brightness: 0,
      contrast: 0,
      upload: Uint8List(0),
      issues: const [
        PhotoIssue(
          'unreadable',
          "Ce fichier n'est pas une image lisible.",
          Severity.blocking,
        ),
      ],
    );
  }
  final image = img.bakeOrientation(decoded);
  final w = image.width, h = image.height;
  final longSide = max(w, h);

  final scale = Thresholds.analysisSide / longSide;
  final small = img.grayscale(
    scale < 1
        ? img.copyResize(
            image,
            width: (w * scale).round(),
            height: (h * scale).round(),
            interpolation: img.Interpolation.average,
          )
        : image.clone(),
  );
  final stats = measure(
    small.getBytes(order: img.ChannelOrder.red),
    small.width,
    small.height,
  );

  final issues = <PhotoIssue>[
    if (longSide < Thresholds.minSide)
      const PhotoIssue(
        'small',
        'Photo trop petite : rapprochez-vous ou utilisez l’appareil photo du téléphone.',
        Severity.blocking,
      )
    else if (longSide < Thresholds.goodSide)
      const PhotoIssue(
        'small',
        'Photo de faible définition.',
        Severity.warning,
      ),
    if (stats.sharpness < Thresholds.blurBlock)
      const PhotoIssue(
        'blur',
        'Photo floue : tenez le téléphone immobile et laissez-le faire la mise au point.',
        Severity.blocking,
      )
    else if (stats.sharpness < Thresholds.blurWarn)
      const PhotoIssue('blur', 'Photo un peu floue.', Severity.warning),
    if (stats.mean < Thresholds.darkBlock)
      const PhotoIssue(
        'dark',
        'Photo trop sombre : allez vers la lumière ou allumez la pièce.',
        Severity.blocking,
      )
    else if (stats.mean < Thresholds.darkWarn)
      const PhotoIssue('dark', 'Photo un peu sombre.', Severity.warning),
    if (stats.std < Thresholds.lowContrast)
      const PhotoIssue(
        'contrast',
        'Peu de contraste : le texte risque d’être illisible.',
        Severity.warning,
      ),
  ];

  Uint8List upload = Uint8List(0);
  Uint8List? preview;
  if (issues.any((i) => i.severity == Severity.blocking)) {
    final shrink = 900 / longSide;
    preview = img.encodeJpg(
      shrink < 1
          ? img.copyResize(
              image,
              width: (w * shrink).round(),
              height: (h * shrink).round(),
            )
          : image,
      quality: 80,
    );
  } else {
    final shrink = AppConfig.uploadMaxSide / longSide;
    final out = shrink < 1
        ? img.copyResize(
            image,
            width: (w * shrink).round(),
            height: (h * shrink).round(),
            interpolation: img.Interpolation.cubic,
          )
        : image;
    upload = img.encodeJpg(out, quality: AppConfig.uploadQuality);
  }
  return PhotoReport(
    width: w,
    height: h,
    sharpness: stats.sharpness,
    brightness: stats.mean,
    contrast: stats.std,
    issues: issues,
    upload: upload,
    preview: preview,
  );
}

/// Mesures sur une image en niveaux de gris (un octet par pixel).
@visibleForTesting
({double mean, double std, double sharpness}) measure(
  Uint8List gray,
  int width,
  int height,
) {
  final n = width * height;
  if (n == 0 || gray.length < n) return (mean: 0, std: 0, sharpness: 0);
  var sum = 0.0, sumSq = 0.0;
  for (var i = 0; i < n; i++) {
    final v = gray[i].toDouble();
    sum += v;
    sumSq += v * v;
  }
  final mean = sum / n;
  final variance = max(0.0, sumSq / n - mean * mean);

  // Variance du laplacien (noyau 4-voisins), mesure classique de netteté.
  var lSum = 0.0, lSumSq = 0.0;
  var count = 0;
  for (var y = 1; y < height - 1; y++) {
    final row = y * width;
    for (var x = 1; x < width - 1; x++) {
      final i = row + x;
      final lap =
          gray[i - 1] +
          gray[i + 1] +
          gray[i - width] +
          gray[i + width] -
          4 * gray[i];
      lSum += lap;
      lSumSq += lap * lap;
      count++;
    }
  }
  final lMean = count == 0 ? 0.0 : lSum / count;
  final sharpness = count == 0 ? 0.0 : max(0.0, lSumSq / count - lMean * lMean);
  return (mean: mean, std: sqrt(variance), sharpness: sharpness);
}
