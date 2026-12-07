import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:path_provider/path_provider.dart';

/// Un dossier par remise : `draft.json` et les photos `photo_N.jpg`.
class DraftStore {
  Future<Directory> _root() async {
    final base = await getApplicationDocumentsDirectory();
    final dir = Directory('${base.path}/remises_en_attente');
    if (!dir.existsSync()) dir.createSync(recursive: true);
    return dir;
  }

  Future<List<(Map<String, dynamic>, List<Uint8List>)>> loadAll() async {
    final root = await _root();
    final result = <(Map<String, dynamic>, List<Uint8List>)>[];
    for (final entry in root.listSync().whereType<Directory>()) {
      try {
        final meta = jsonDecode(
          File('${entry.path}/draft.json').readAsStringSync(),
        );
        final photos = <Uint8List>[];
        for (var i = 1; File('${entry.path}/photo_$i.jpg').existsSync(); i++) {
          photos.add(File('${entry.path}/photo_$i.jpg').readAsBytesSync());
        }
        result.add((meta as Map<String, dynamic>, photos));
      } catch (_) {
        // Dossier incomplet (écriture interrompue) : ignoré.
      }
    }
    return result;
  }

  Future<void> save(
    String id,
    Map<String, dynamic> meta,
    List<Uint8List>? photos,
  ) async {
    final root = await _root();
    final dir = Directory('${root.path}/$id');
    if (!dir.existsSync()) dir.createSync(recursive: true);
    if (photos != null) {
      for (var i = 0; i < photos.length; i++) {
        await File(
          '${dir.path}/photo_${i + 1}.jpg',
        ).writeAsBytes(photos[i], flush: true);
      }
    }
    // Écrit en dernier, via un fichier temporaire : un brouillon n'existe
    // que complet.
    final tmp = File('${dir.path}/draft.json.tmp');
    await tmp.writeAsString(jsonEncode(meta), flush: true);
    await tmp.rename('${dir.path}/draft.json');
  }

  Future<void> delete(String id) async {
    final root = await _root();
    final dir = Directory('${root.path}/$id');
    if (dir.existsSync()) dir.deleteSync(recursive: true);
  }
}
