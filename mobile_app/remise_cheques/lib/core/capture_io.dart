import 'dart:io';

import 'package:flutter/services.dart';
import 'package:google_mlkit_document_scanner/google_mlkit_document_scanner.dart';
import 'package:image_picker/image_picker.dart';

/// Scanner de documents de Google (Android, services Google Play).
bool get scannerAvailable => Platform.isAndroid;

/// Ouvre le scanner : la secrétaire cadre la décharge, le scanner détecte
/// la page, la redresse et l'éclaircit. Pas d'import depuis la galerie : la
/// photo est prise sur le moment. `null` si elle annule.
///
/// Scanner indisponible (téléphone sans services Google Play, module en
/// cours de téléchargement…) : repli sur l'appareil photo.
Future<List<Uint8List>?> scanDischarge({int maxPages = 2}) async {
  if (!scannerAvailable) return takePhoto();
  final scanner = DocumentScanner(
    options: DocumentScannerOptions(
      documentFormats: const {DocumentFormat.jpeg},
      mode: ScannerMode.full,
      pageLimit: maxPages,
      isGalleryImport: false,
    ),
  );
  try {
    final result = await scanner.scanDocument();
    final paths = result.images ?? const <String>[];
    if (paths.isEmpty) return null;
    return [for (final p in paths) await File(p).readAsBytes()];
  } on PlatformException catch (e) {
    final text = '${e.code} ${e.message}'.toLowerCase();
    if (text.contains('cancel')) return null;
    return takePhoto();
  } finally {
    await scanner.close();
  }
}

/// Appareil photo du téléphone, pleine définition.
Future<List<Uint8List>?> takePhoto() async {
  final file = await ImagePicker().pickImage(
    source: ImageSource.camera,
    preferredCameraDevice: CameraDevice.rear,
    requestFullMetadata: false,
  );
  if (file == null) return null;
  return [await file.readAsBytes()];
}
