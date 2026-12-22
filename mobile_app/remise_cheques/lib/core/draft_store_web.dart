import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';
import 'dart:js_interop_unsafe';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

/// Web (PWA, iPhone) : une remise en attente par enregistrement IndexedDB
/// (`meta` en JSON, `photos` en octets). Survit à la fermeture de
/// l'application et au redémarrage du téléphone. Si IndexedDB est
/// indisponible (navigation privée…), repli en mémoire : la remise est
/// gardée tant que l'application reste ouverte.
class DraftStore {
  static const _dbName = 'remise_cheques';
  static const _storeName = 'remises_en_attente';
  static Future<web.IDBDatabase?>? _db;
  static final Map<String, (Map<String, dynamic>, List<Uint8List>)> _memory =
      {};

  Future<web.IDBDatabase?> _open() => _db ??= _openDb();

  static Future<web.IDBDatabase?> _openDb() async {
    try {
      final completer = Completer<web.IDBDatabase?>();
      final request = web.window.indexedDB.open(_dbName, 1);
      request.onupgradeneeded = ((web.Event _) {
        final db = request.result as web.IDBDatabase;
        if (!db.objectStoreNames.contains(_storeName)) {
          db.createObjectStore(_storeName);
        }
      }).toJS;
      request.onsuccess = ((web.Event _) {
        if (!completer.isCompleted) {
          completer.complete(request.result as web.IDBDatabase);
        }
      }).toJS;
      request.onerror = ((web.Event _) {
        if (!completer.isCompleted) completer.complete(null);
      }).toJS;
      request.onblocked = ((web.Event _) {
        if (!completer.isCompleted) completer.complete(null);
      }).toJS;
      return await completer.future.timeout(
        const Duration(seconds: 10),
        onTimeout: () => null,
      );
    } catch (_) {
      return null;
    }
  }

  static Future<JSAny?> _result(web.IDBRequest request) {
    final completer = Completer<JSAny?>();
    request.onsuccess = ((web.Event _) => completer.complete(
      request.result,
    )).toJS;
    request.onerror = ((web.Event _) => completer.completeError(
      StateError(request.error?.message ?? 'IndexedDB'),
    )).toJS;
    return completer.future;
  }

  /// Attend la fin de la transaction : l'écriture est alors sur le disque.
  static Future<void> _done(web.IDBTransaction tx) {
    final completer = Completer<void>();
    tx.oncomplete = ((web.Event _) => completer.complete()).toJS;
    tx.onerror = ((web.Event _) => completer.completeError(
      StateError(tx.error?.message ?? 'IndexedDB'),
    )).toJS;
    tx.onabort = ((web.Event _) => completer.completeError(
      StateError(tx.error?.message ?? 'IndexedDB : écriture annulée'),
    )).toJS;
    return completer.future;
  }

  static JSObject _encode(Map<String, dynamic> meta, List<Uint8List> photos) {
    final record = JSObject();
    record.setProperty('meta'.toJS, jsonEncode(meta).toJS);
    record.setProperty('photos'.toJS, [for (final p in photos) p.toJS].toJS);
    return record;
  }

  static (Map<String, dynamic>, List<Uint8List>)? _decode(JSAny? raw) {
    try {
      final record = raw as JSObject;
      final meta = jsonDecode(
        (record.getProperty('meta'.toJS) as JSString).toDart,
      );
      final photos =
          (record.getProperty('photos'.toJS) as JSArray<JSUint8Array>).toDart
              .map((p) => p.toDart)
              .toList();
      return (meta as Map<String, dynamic>, photos);
    } catch (_) {
      return null; // enregistrement abîmé : ignoré
    }
  }

  Future<List<(Map<String, dynamic>, List<Uint8List>)>> loadAll() async {
    final db = await _open();
    if (db == null) return _memory.values.toList();
    final tx = db.transaction(_storeName.toJS, 'readonly');
    final all = await _result(tx.objectStore(_storeName).getAll());
    final result = <(Map<String, dynamic>, List<Uint8List>)>[];
    for (final raw in (all as JSArray).toDart) {
      final draft = _decode(raw);
      if (draft != null) result.add(draft);
    }
    return result;
  }

  Future<void> save(
    String id,
    Map<String, dynamic> meta,
    List<Uint8List>? photos,
  ) async {
    final db = await _open();
    if (db == null) {
      _memory[id] = (meta, photos ?? _memory[id]?.$2 ?? const []);
      return;
    }
    var kept = photos;
    if (kept == null) {
      // Sans nouvelles photos : on garde celles déjà enregistrées.
      final read = db.transaction(_storeName.toJS, 'readonly');
      final existing = _decode(
        await _result(read.objectStore(_storeName).get(id.toJS)),
      );
      kept = existing?.$2 ?? const [];
    }
    final tx = db.transaction(_storeName.toJS, 'readwrite');
    tx.objectStore(_storeName).put(_encode(meta, kept), id.toJS);
    await _done(tx);
  }

  Future<void> delete(String id) async {
    final db = await _open();
    if (db == null) {
      _memory.remove(id);
      return;
    }
    final tx = db.transaction(_storeName.toJS, 'readwrite');
    tx.objectStore(_storeName).delete(id.toJS);
    await _done(tx);
  }
}
