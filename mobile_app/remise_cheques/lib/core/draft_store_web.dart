import 'dart:typed_data';

/// Web (essais seulement) : brouillons en mémoire.
class DraftStore {
  static final Map<String, (Map<String, dynamic>, List<Uint8List>)> _drafts =
      {};

  Future<List<(Map<String, dynamic>, List<Uint8List>)>> loadAll() async =>
      _drafts.values.toList();

  Future<void> save(
    String id,
    Map<String, dynamic> meta,
    List<Uint8List>? photos,
  ) async {
    _drafts[id] = (meta, photos ?? _drafts[id]?.$2 ?? const []);
  }

  Future<void> delete(String id) async => _drafts.remove(id);
}
