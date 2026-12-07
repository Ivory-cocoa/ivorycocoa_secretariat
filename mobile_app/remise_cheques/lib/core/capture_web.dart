import 'dart:typed_data';

import 'package:image_picker/image_picker.dart';

/// Le scanner de documents n'existe pas sur le web.
const bool scannerAvailable = false;

Future<List<Uint8List>?> scanDischarge({int maxPages = 2}) => takePhoto();

Future<List<Uint8List>?> takePhoto() async {
  final file = await ImagePicker().pickImage(source: ImageSource.camera);
  if (file == null) return null;
  return [await file.readAsBytes()];
}
