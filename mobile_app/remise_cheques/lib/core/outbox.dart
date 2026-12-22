/// Remises en attente d'envoi : rien n'est perdu quand le réseau coupe.
///
/// Une remise photographiée mais pas envoyée (réseau coupé, serveur
/// injoignable) est gardée sur le téléphone, photos comprises, avec son
/// identifiant d'envoi. Elle repart toute seule au retour du réseau ; le
/// serveur reconnaît l'identifiant et ne la traite jamais deux fois.
///
/// Repartie, elle est confirmée d'office si la décharge est reconnue
/// (c'est ce que la secrétaire avait demandé). Sinon elle reste en attente
/// « à revoir » : la secrétaire l'ouvre, voit le verdict et décide.
library;

import 'dart:async';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter/foundation.dart';

import 'api.dart';
import 'draft_store.dart';
import 'models.dart';

class Draft {
  Draft({
    required this.id,
    required this.deliveryIds,
    required this.label,
    required this.recipient,
    required this.photos,
    required this.createdAt,
    this.note = '',
    this.checkId,
    this.status = DraftStatus.waiting,
    this.message = '',
  });

  factory Draft.fromJson(
    Map<String, dynamic> j,
    List<Uint8List> photos,
  ) => Draft(
    id: j['id'] as String,
    deliveryIds: [for (final i in j['delivery_ids'] as List) i as int],
    label: j['label'] as String? ?? '',
    recipient: RecipientInfo.fromJson(j['recipient'] as Map<String, dynamic>),
    photos: photos,
    note: j['note'] as String? ?? '',
    createdAt:
        DateTime.tryParse(j['created_at'] as String? ?? '') ?? DateTime.now(),
    checkId: j['check_id'] as int?,
    status: DraftStatus.values.asNameMap()[j['status']] ?? DraftStatus.waiting,
    message: j['message'] as String? ?? '',
  );

  /// Identifiant d'envoi (client_uuid).
  final String id;
  final List<int> deliveryIds;
  final String label;
  final RecipientInfo recipient;
  final List<Uint8List> photos;
  final String note;
  final DateTime createdAt;
  int? checkId;
  DraftStatus status;
  String message;

  Map<String, dynamic> toJson() => {
    'id': id,
    'delivery_ids': deliveryIds,
    'label': label,
    'recipient': recipient.toJson(),
    'note': note,
    'created_at': createdAt.toIso8601String(),
    'check_id': checkId,
    'status': status.name,
    'message': message,
  };
}

enum DraftStatus {
  /// En attente du réseau.
  waiting,

  /// Envoyée, mais la décharge n'a pas été reconnue : la secrétaire décide.
  review,
}

class Outbox extends ChangeNotifier {
  Outbox(this.api, {DraftStore? store}) : _store = store ?? DraftStore();

  final ApiClient api;
  final DraftStore _store;
  final List<Draft> drafts = [];
  StreamSubscription<List<ConnectivityResult>>? _sub;
  bool _busy = false;

  /// Appelé quand une remise en attente a été confirmée toute seule.
  void Function(Draft draft)? onDelivered;

  int get count => drafts.length;

  /// Remise gardée sur ce téléphone pour ce chèque (une seule à la fois).
  Draft? draftFor(int deliveryId) {
    for (final d in drafts) {
      if (d.deliveryIds.contains(deliveryId)) return d;
    }
    return null;
  }

  Future<void> load() async {
    drafts
      ..clear()
      ..addAll([
        for (final (meta, photos) in await _store.loadAll())
          Draft.fromJson(meta, photos),
      ])
      ..sort((a, b) => a.createdAt.compareTo(b.createdAt));
    notifyListeners();
    _sub ??= Connectivity().onConnectivityChanged.listen((results) {
      if (results.any((r) => r != ConnectivityResult.none)) process();
    });
  }

  Future<void> add(Draft draft) async {
    await _store.save(draft.id, draft.toJson(), draft.photos);
    drafts.removeWhere((d) => d.id == draft.id);
    drafts.add(draft);
    notifyListeners();
  }

  Future<void> update(Draft draft) async {
    await _store.save(draft.id, draft.toJson(), null);
    notifyListeners();
  }

  Future<void> remove(String id) async {
    await _store.delete(id);
    drafts.removeWhere((d) => d.id == id);
    notifyListeners();
  }

  /// Renvoie les remises en attente. Silencieux : une nouvelle panne réseau
  /// laisse simplement la remise en attente.
  Future<void> process() async {
    if (_busy || api.token == null) return;
    _busy = true;
    try {
      for (final draft in List.of(drafts)) {
        if (draft.status != DraftStatus.waiting) continue;
        try {
          final check = await api.createCheck(
            deliveryIds: draft.deliveryIds,
            photos: draft.photos,
            clientUuid: draft.id,
            idNumber: draft.recipient.idNumber,
          );
          draft.checkId = check.id;
          // Décision finale : cachet annoncé et pièce saisie confrontés à
          // la lecture de la décharge.
          final decided = await api.check(
            check.id,
            draft.deliveryIds,
            idNumber: draft.recipient.idNumber,
            stamp: draft.recipient.stamp,
          );
          if (decided.decision == Decision.confirm ||
              decided.decision == Decision.skip) {
            await api.confirm(
              checkId: check.id,
              deliveryIds: draft.deliveryIds,
              recipient: draft.recipient,
              note: draft.note,
            );
            await remove(draft.id);
            onDelivered?.call(draft);
          } else {
            draft
              ..status = DraftStatus.review
              ..message = decided.message;
            await update(draft);
          }
        } on ApiException catch (e) {
          if (e.isNetwork) break; // toujours pas de réseau : on réessaiera
          draft
            ..status = DraftStatus.review
            ..message = e.message;
          await update(draft);
        }
      }
    } finally {
      _busy = false;
    }
  }

  @override
  void dispose() {
    _sub?.cancel();
    super.dispose();
  }
}
