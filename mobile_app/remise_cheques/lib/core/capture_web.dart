import 'dart:typed_data';

import 'package:image_picker/image_picker.dart';

import 'config.dart';

/// Le scanner de documents n'existe pas sur le web.
const bool scannerAvailable = false;

Future<List<Uint8List>?> scanDischarge({int maxPages = 2}) => takePhoto();

Future<List<Uint8List>?> takePhoto() async {
  // Le navigateur réduit la photo (12 Mpx sur iPhone) avant qu'elle soit
  // contrôlée : le contrôle de netteté reste rapide, et la taille envoyée
  // est celle de l'application Android (côté le plus long : 2400 px).
  final file = await ImagePicker().pickImage(
    source: ImageSource.camera,
    preferredCameraDevice: CameraDevice.rear,
    maxWidth: AppConfig.uploadMaxSide.toDouble(),
    maxHeight: AppConfig.uploadMaxSide.toDouble(),
    imageQuality: 92,
    requestFullMetadata: false,
  );
  if (file == null) return null;
  return [await file.readAsBytes()];
}
