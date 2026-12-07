/// Remettre un chèque : qui le reçoit → photo de la décharge → contrôle par
/// l'IA → confirmation.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/capture.dart';
import '../core/format.dart';
import '../core/models.dart';
import '../core/outbox.dart';
import '../core/photo_quality.dart';
import '../core/session.dart';
import 'app_scope.dart';
import 'delivery_screen.dart' show PhotoViewer;
import 'theme.dart';
import 'widgets.dart';

enum _Step { recipient, photo, checking, result, done, saved }

class DeliverFlow extends StatefulWidget {
  const DeliverFlow({
    super.key,
    required this.delivery,
    this.siblings = const [],
    this.draft,
  });

  /// Le chèque remis.
  final Delivery delivery;

  /// Autres chèques « à remettre » du même bénéficiaire (une décharge peut
  /// les couvrir tous).
  final List<Delivery> siblings;

  /// Reprise d'une remise gardée sur le téléphone.
  final Draft? draft;

  @override
  State<DeliverFlow> createState() => _DeliverFlowState();
}

class _Photo {
  _Photo(this.report);
  final PhotoReport report;
}

class _DeliverFlowState extends State<DeliverFlow> {
  final _form = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _idNumber = TextEditingController();
  final _phone = TextEditingController();
  final _reason = TextEditingController();
  final _note = TextEditingController();
  late DateTime _date;
  _Step _step = _Step.recipient;
  final List<_Photo> _photos = [];
  bool _analyzing = false;
  String _uuid = randomId();
  DischargeCheck? _check;
  final Set<int> _extra = {};
  bool _busy = false;
  String? _error;
  ConfirmResult? _result;
  Timer? _ticker;
  int _elapsed = 0;

  Delivery get _d => widget.delivery;
  List<int> get _ids => [_d.id, ..._extra];

  @override
  void initState() {
    super.initState();
    _date = DateTime.now();
    final draft = widget.draft;
    if (draft != null) {
      _name.text = draft.recipient.name;
      _idNumber.text = draft.recipient.idNumber;
      _phone.text = draft.recipient.phone;
      _note.text = draft.note;
      _date = draft.recipient.date;
      _uuid = draft.id;
      _extra.addAll(draft.deliveryIds.where((id) => id != _d.id));
      WidgetsBinding.instance.addPostFrameCallback((_) => _resume(draft));
    }
  }

  @override
  void dispose() {
    _ticker?.cancel();
    for (final c in [_name, _idNumber, _phone, _reason, _note]) {
      c.dispose();
    }
    super.dispose();
  }

  RecipientInfo get _recipient => RecipientInfo(
    name: _name.text.trim(),
    idNumber: _idNumber.text.trim(),
    phone: _phone.text.trim(),
    date: _date,
  );

  // ------------------------------------------------------------------
  // Étapes
  // ------------------------------------------------------------------
  Future<void> _resume(Draft draft) async {
    final api = AppScope.of(context).api;
    if (draft.checkId != null) {
      setState(() => _busy = true);
      try {
        final check = await api.check(
          draft.checkId!,
          draft.deliveryIds,
          idNumber: draft.recipient.idNumber,
        );
        setState(() {
          _check = check;
          _step = _Step.result;
        });
      } on ApiException catch (e) {
        setState(() => _error = e.message);
      } finally {
        if (mounted) setState(() => _busy = false);
      }
    } else {
      // Photos déjà contrôlées sur le téléphone : on renvoie.
      for (final p in draft.photos) {
        _photos.add(_Photo(await analyzePhoto(p)));
      }
      _send();
    }
  }

  void _toPhoto() {
    if (!_form.currentState!.validate()) return;
    FocusScope.of(context).unfocus();
    setState(() => _step = _Step.photo);
  }

  Future<void> _capture({bool scanner = true, bool add = false}) async {
    setState(() => _error = null);
    List<Uint8List>? shots;
    try {
      shots = scanner
          ? await scanDischarge(maxPages: add ? 1 : 2)
          : await takePhoto();
    } catch (e) {
      setState(() => _error = 'Impossible d’ouvrir l’appareil photo : $e');
      return;
    }
    if (shots == null || shots.isEmpty) return;
    setState(() => _analyzing = true);
    try {
      final reports = [for (final s in shots) await analyzePhoto(s)];
      setState(() {
        if (!add) _photos.clear();
        _photos.addAll(reports.map(_Photo.new));
        while (_photos.length > 4) {
          _photos.removeAt(0);
        }
        _uuid = randomId(); // nouvelles photos = nouvel envoi
        _check = null;
      });
    } finally {
      if (mounted) setState(() => _analyzing = false);
    }
  }

  Future<void> _send() async {
    final api = AppScope.of(context).api;
    final photos = [for (final p in _photos) p.report.upload];
    setState(() {
      _step = _Step.checking;
      _error = null;
      _elapsed = 0;
    });
    _ticker?.cancel();
    _ticker = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) setState(() => _elapsed++);
    });
    try {
      final check = await api.createCheck(
        deliveryIds: _ids,
        photos: photos,
        clientUuid: _uuid,
        idNumber: _recipient.idNumber,
      );
      if (!mounted) return;
      if (widget.draft != null) {
        await AppScope.of(context).outbox.remove(widget.draft!.id);
      }
      setState(() {
        _check = check;
        _step = _Step.result;
        // Chèques du même bénéficiaire reconnus sur la photo : proposés.
        _extra.addAll(check.suggestedDeliveryIds.where(_knownSibling));
      });
      if (check.suggestedDeliveryIds.isNotEmpty) await _refreshDecision();
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.isNetwork) {
        await _keep(photos: photos);
      } else {
        setState(() {
          _error = e.message;
          _step = _Step.photo;
        });
      }
    } finally {
      _ticker?.cancel();
    }
  }

  bool _knownSibling(int id) => widget.siblings.any((s) => s.id == id);

  Future<void> _refreshDecision() async {
    final check = _check;
    if (check == null) return;
    try {
      final updated = await AppScope.of(
        context,
      ).api.check(check.id, _ids, idNumber: _recipient.idNumber);
      if (mounted) setState(() => _check = updated);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _confirm() async {
    final check = _check!;
    final api = AppScope.of(context).api;
    final needsReason = check.decision == Decision.reason;
    if (needsReason && _reason.text.trim().length < 10) {
      setState(
        () => _error =
            'Expliquez en une phrase (10 caractères au moins) '
            'pourquoi vous confirmez malgré le contrôle.',
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final result = await api.confirm(
        checkId: check.id,
        deliveryIds: _ids,
        recipient: _recipient,
        reason: needsReason ? _reason.text.trim() : '',
        note: _note.text.trim(),
      );
      if (widget.draft != null && mounted) {
        await AppScope.of(context).outbox.remove(widget.draft!.id);
      }
      setState(() {
        _result = result;
        _step = _Step.done;
      });
    } on ApiException catch (e) {
      if (e.isNetwork) {
        await _keep(checkId: check.id);
      } else {
        setState(() => _error = e.message);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// Réseau coupé : la remise est gardée et repartira toute seule.
  Future<void> _keep({List<Uint8List>? photos, int? checkId}) async {
    final outbox = AppScope.of(context).outbox;
    final existing = widget.draft;
    await outbox.add(
      Draft(
        id: _uuid,
        deliveryIds: _ids,
        label: 'Chèque n° ${_d.checkNumber} — ${_d.beneficiary}',
        recipient: _recipient,
        photos:
            photos ??
            existing?.photos ??
            [for (final p in _photos) p.report.upload],
        note: _note.text.trim(),
        createdAt: existing?.createdAt ?? DateTime.now(),
        checkId: checkId ?? existing?.checkId,
      ),
    );
    if (mounted) setState(() => _step = _Step.saved);
  }

  // ------------------------------------------------------------------
  // Affichage
  // ------------------------------------------------------------------
  @override
  Widget build(BuildContext context) {
    final finished = _step == _Step.done || _step == _Step.saved;
    return PopScope(
      canPop: finished || _step == _Step.recipient,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        if (_step == _Step.checking) return; // attendre la réponse
        if (_step == _Step.photo) {
          setState(() => _step = _Step.recipient);
        } else if (_step == _Step.result) {
          setState(() => _step = _Step.photo);
        }
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(switch (_step) {
            _Step.recipient => '1/3 · Qui reçoit le chèque ?',
            _Step.photo => '2/3 · Photo de la décharge',
            _Step.checking || _Step.result => '3/3 · Contrôle de la décharge',
            _Step.done => 'Remise enregistrée',
            _Step.saved => 'Remise gardée',
          }),
          automaticallyImplyLeading: !finished,
        ),
        body: SafeArea(
          child: AnimatedSwitcher(
            duration: const Duration(milliseconds: 200),
            child: KeyedSubtree(
              key: ValueKey(_step),
              child: switch (_step) {
                _Step.recipient => _recipientStep(),
                _Step.photo => _photoStep(),
                _Step.checking => _checkingStep(),
                _Step.result => _resultStep(),
                _Step.done => _doneStep(),
                _Step.saved => _savedStep(),
              },
            ),
          ),
        ),
      ),
    );
  }

  Widget _chequeSummary() {
    final extras = widget.siblings.where((s) => _extra.contains(s.id)).toList();
    final total = _d.amount + extras.fold(0.0, (s, d) => s + d.amount);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Row(
          children: [
            Icon(Icons.receipt_long, color: context.colors.primary),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    _d.beneficiary,
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                  Text(
                    extras.isEmpty
                        ? 'Chèque n° ${_d.checkNumber}'
                        : 'Chèques n° ${[_d, ...extras].map((d) => d.checkNumber).join(', ')}',
                    style: TextStyle(color: context.colors.onSurfaceVariant),
                  ),
                ],
              ),
            ),
            Text(
              amountLike(_d, total),
              style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 16),
            ),
          ],
        ),
      ),
    );
  }

  Widget _bottom(List<Widget> buttons) => Padding(
    padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
    child: Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (var i = 0; i < buttons.length; i++) ...[
          if (i > 0) const SizedBox(height: 8),
          buttons[i],
        ],
      ],
    ),
  );

  Widget _errorBanner() => _error == null
      ? const SizedBox.shrink()
      : Padding(
          padding: const EdgeInsets.only(top: 12),
          child: Banner2(tone: Tone.danger, title: _error!),
        );

  // --- 1. Destinataire --------------------------------------------------
  Widget _recipientStep() {
    final first =
        _d.emissionDate ?? DateTime.now().subtract(const Duration(days: 365));
    return Column(
      children: [
        Expanded(
          child: Form(
            key: _form,
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                _chequeSummary(),
                const SizedBox(height: 16),
                TextFormField(
                  controller: _name,
                  textCapitalization: TextCapitalization.words,
                  textInputAction: TextInputAction.next,
                  decoration: const InputDecoration(
                    labelText: 'Nom et prénoms *',
                    helperText: 'La personne présente, qui signe la décharge',
                    prefixIcon: Icon(Icons.person),
                  ),
                  validator: (v) => (v ?? '').trim().length < 3
                      ? 'Indiquez à qui le chèque est remis.'
                      : null,
                ),
                const SizedBox(height: 14),
                TextFormField(
                  controller: _idNumber,
                  textCapitalization: TextCapitalization.characters,
                  textInputAction: TextInputAction.next,
                  decoration: const InputDecoration(
                    labelText: 'N° de pièce d’identité *',
                    helperText:
                        'Tapez-le sur la pièce qu’il présente : il est comparé à la photocopie',
                    prefixIcon: Icon(Icons.badge_outlined),
                  ),
                  validator: (v) =>
                      (v ?? '').replaceAll(RegExp(r'[^0-9A-Za-z]'), '').length <
                          5
                      ? 'Indiquez le numéro de sa pièce d’identité.'
                      : null,
                ),
                const SizedBox(height: 14),
                TextFormField(
                  controller: _phone,
                  keyboardType: TextInputType.phone,
                  decoration: const InputDecoration(
                    labelText: 'Téléphone',
                    prefixIcon: Icon(Icons.phone_outlined),
                  ),
                ),
                const SizedBox(height: 14),
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: const Icon(Icons.event),
                  title: const Text('Remis le'),
                  subtitle: Text(dayLong(_date)),
                  trailing: const Icon(Icons.edit_calendar),
                  onTap: () async {
                    final picked = await showDatePicker(
                      context: context,
                      initialDate: _date,
                      firstDate: first.isAfter(DateTime.now())
                          ? DateTime.now()
                          : first,
                      lastDate: DateTime.now(),
                      helpText: 'Date de remise',
                    );
                    if (picked != null) setState(() => _date = picked);
                  },
                ),
                TextField(
                  controller: _note,
                  maxLines: 2,
                  decoration: const InputDecoration(
                    labelText: 'Observations (facultatif)',
                    prefixIcon: Icon(Icons.notes),
                  ),
                ),
              ],
            ),
          ),
        ),
        _bottom([
          FilledButton.icon(
            onPressed: _toPhoto,
            icon: const Icon(Icons.document_scanner_outlined),
            label: const Text('Photographier la décharge'),
          ),
        ]),
      ],
    );
  }

  // --- 2. Photo ---------------------------------------------------------
  Widget _photoStep() {
    final blocking = _photos.any((p) => p.report.blocking);
    return Column(
      children: [
        Expanded(
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              if (_photos.isEmpty) ...[
                const _Tips(),
                const SizedBox(height: 16),
              ],
              if (_analyzing)
                const Padding(
                  padding: EdgeInsets.all(32),
                  child: Column(
                    children: [
                      CircularProgressIndicator(),
                      SizedBox(height: 12),
                      Text('Vérification de la netteté…'),
                    ],
                  ),
                ),
              for (var i = 0; i < _photos.length; i++) _photoCard(i),
              _errorBanner(),
            ],
          ),
        ),
        _bottom([
          if (_photos.isEmpty) ...[
            FilledButton.icon(
              onPressed: _analyzing ? null : () => _capture(),
              icon: const Icon(Icons.document_scanner),
              label: Text(
                scannerAvailable ? 'Scanner la décharge' : 'Prendre la photo',
              ),
            ),
            if (scannerAvailable)
              OutlinedButton.icon(
                onPressed: _analyzing ? null : () => _capture(scanner: false),
                icon: const Icon(Icons.photo_camera_outlined),
                label: const Text('Appareil photo simple'),
              ),
          ] else ...[
            FilledButton.icon(
              onPressed: _analyzing || blocking ? null : _send,
              icon: const Icon(Icons.auto_awesome),
              label: const Text('Faire contrôler la décharge'),
            ),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: _analyzing ? null : () => _capture(),
                    icon: const Icon(Icons.replay),
                    label: const Text('Reprendre'),
                  ),
                ),
                if (_photos.length < 4) ...[
                  const SizedBox(width: 8),
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: _analyzing ? null : () => _capture(add: true),
                      icon: const Icon(Icons.add_a_photo_outlined),
                      label: const Text('Ajouter une page'),
                    ),
                  ),
                ],
              ],
            ),
          ],
        ]),
      ],
    );
  }

  Widget _photoCard(int index) {
    final r = _photos[index].report;
    final tone = r.blocking
        ? Tone.danger
        : (r.perfect ? Tone.success : Tone.warning);
    final (bg, fg) = context.tone(tone);
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Card(
        clipBehavior: Clip.antiAlias,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (r.preview.isNotEmpty)
              InkWell(
                onTap: () => Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => PhotoViewer(
                      bytes: r.preview,
                      title: 'Page ${index + 1}',
                    ),
                  ),
                ),
                child: SizedBox(
                  height: 260,
                  child: Image.memory(r.preview, fit: BoxFit.contain),
                ),
              ),
            Container(
              color: bg,
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(
                        r.blocking
                            ? Icons.error_outline
                            : (r.perfect
                                  ? Icons.check_circle
                                  : Icons.info_outline),
                        color: fg,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          r.blocking
                              ? 'Photo inutilisable : reprenez-la'
                              : (r.perfect
                                    ? 'Photo nette'
                                    : 'Photo utilisable, avec réserves'),
                          style: TextStyle(
                            color: fg,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      Text(
                        '${r.score}/100',
                        style: TextStyle(
                          color: fg,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 6),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(4),
                    child: LinearProgressIndicator(
                      value: r.score / 100,
                      minHeight: 6,
                      color: fg,
                      backgroundColor: fg.withValues(alpha: 0.15),
                    ),
                  ),
                  for (final issue in r.issues) ...[
                    const SizedBox(height: 6),
                    Text('• ${issue.message}', style: TextStyle(color: fg)),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  // --- 3. Contrôle ------------------------------------------------------
  Widget _checkingStep() {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox.square(
              dimension: 64,
              child: CircularProgressIndicator(strokeWidth: 5),
            ),
            const SizedBox(height: 24),
            Text(
              'L’IA lit la décharge…',
              style: context.text.titleLarge?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              'Elle vérifie que la photocopie du chèque n° ${_d.checkNumber} '
              'et celle de sa pièce d’identité figurent sur la décharge, et '
              'qu’elle est signée.',
              textAlign: TextAlign.center,
              style: TextStyle(color: context.colors.onSurfaceVariant),
            ),
            const SizedBox(height: 16),
            Text(
              _elapsed < 5
                  ? 'Envoi de la photo…'
                  : '$_elapsed s — cela prend en général moins d’une minute.',
              style: TextStyle(color: context.colors.outline),
            ),
          ],
        ),
      ),
    );
  }

  Widget _resultStep() {
    final check = _check;
    if (check == null) {
      return _busy
          ? const Center(child: CircularProgressIndicator())
          : EmptyState(
              icon: Icons.error_outline,
              title: _error ?? 'Contrôle introuvable.',
            );
    }
    final decision = check.decision;
    final line = check.lineFor(_d.id);
    final suggested = widget.siblings
        .where(
          (s) =>
              check.suggestedDeliveryIds.contains(s.id) ||
              _extra.contains(s.id),
        )
        .toList();

    final banner = switch (decision) {
      Decision.confirm when check.aiUnavailable => Banner2(
        tone: Tone.info,
        icon: Icons.cloud_off,
        title: 'Contrôle par l’IA momentanément indisponible',
        body:
            'Vous pouvez confirmer : la décharge sera contrôlée automatiquement plus tard.',
      ),
      Decision.confirm => Banner2(
        tone: Tone.success,
        title: 'Décharge reconnue',
        body: check.message.isEmpty
            ? 'La photocopie du chèque est signée par le bénéficiaire.'
            : check.message,
      ),
      Decision.reason => Banner2(
        tone: Tone.warning,
        title: 'Le contrôle n’a pas confirmé la décharge',
        body:
            '${check.message}\n\nReprenez la photo si possible. Sinon, '
            'justifiez : le Responsable du secrétariat sera averti.',
      ),
      Decision.retake => Banner2(
        tone: Tone.warning,
        icon: Icons.camera_alt_outlined,
        title: 'Photo à reprendre',
        body: check.message,
      ),
      Decision.blocked => Banner2(
        tone: Tone.danger,
        title: 'Décharge refusée',
        body:
            '${check.message}\n\nPhotographiez la photocopie de CE chèque, signée '
            'par le bénéficiaire. En cas de doute, voyez le Responsable du secrétariat.',
      ),
      Decision.skip => const Banner2(
        tone: Tone.neutral,
        title: 'Décharge jointe sans contrôle',
        body: 'Le contrôle par l’IA n’est pas actif pour cette destination.',
      ),
    };

    final canConfirm =
        decision == Decision.confirm ||
        decision == Decision.reason ||
        decision == Decision.skip;
    return Column(
      children: [
        Expanded(
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              _chequeSummary(),
              const SizedBox(height: 12),
              banner,
              if (line != null &&
                  decision != Decision.skip &&
                  !check.aiUnavailable) ...[
                const SizedBox(height: 12),
                _Criteria(line: line, signature: check.signatureState),
              ],
              if (suggested.isNotEmpty) ...[
                const SizedBox(height: 16),
                Text(
                  'La décharge porte aussi :',
                  style: context.text.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                for (final s in suggested)
                  CheckboxListTile(
                    contentPadding: EdgeInsets.zero,
                    value: _extra.contains(s.id),
                    title: Text(
                      'Chèque n° ${s.checkNumber} — ${deliveryAmount(s)}',
                    ),
                    subtitle: const Text('Le remettre en même temps'),
                    onChanged: _busy
                        ? null
                        : (v) {
                            setState(
                              () => v == true
                                  ? _extra.add(s.id)
                                  : _extra.remove(s.id),
                            );
                            _refreshDecision();
                          },
                  ),
              ],
              if (decision == Decision.reason) ...[
                const SizedBox(height: 16),
                TextField(
                  controller: _reason,
                  maxLines: 3,
                  decoration: const InputDecoration(
                    labelText: 'Justification *',
                    hintText:
                        'Ex. photocopie agrafée au verso, numéro vérifié à l’œil',
                  ),
                ),
              ],
              _errorBanner(),
            ],
          ),
        ),
        _bottom([
          if (canConfirm)
            FilledButton.icon(
              onPressed: _busy ? null : _confirm,
              icon: _busy
                  ? const SizedBox.square(
                      dimension: 20,
                      child: CircularProgressIndicator(strokeWidth: 2.5),
                    )
                  : const Icon(Icons.check),
              label: Text(
                decision == Decision.reason
                    ? 'Confirmer malgré tout'
                    : 'Confirmer la remise',
              ),
            ),
          OutlinedButton.icon(
            onPressed: _busy
                ? null
                : () => setState(() {
                    _photos.clear();
                    _check = null;
                    _error = null;
                    _step = _Step.photo;
                  }),
            icon: const Icon(Icons.replay),
            label: const Text('Reprendre la photo'),
          ),
        ]),
      ],
    );
  }

  // --- Fin --------------------------------------------------------------
  Widget _doneStep() {
    final state = _result?.state ?? 'none';
    return EmptyState(
      icon: Icons.verified,
      title: _ids.length > 1
          ? '${_ids.length} chèques remis à ${_name.text.trim()}'
          : 'Chèque remis à ${_name.text.trim()}',
      body: switch (state) {
        'ok' =>
          'Décharge contrôlée et enregistrée. La comptabilité la retrouve sur la demande de paiement.',
        'review' =>
          'Enregistré avec votre justification : le Responsable du secrétariat vérifiera la décharge.',
        'pending' =>
          'Enregistré. La décharge sera contrôlée automatiquement dès que l’IA sera disponible.',
        _ => 'Décharge enregistrée.',
      },
      action: FilledButton(
        onPressed: () => Navigator.of(context).pop(true),
        child: const Text('Terminer'),
      ),
    );
  }

  Widget _savedStep() {
    return EmptyState(
      icon: Icons.cloud_upload_outlined,
      title: 'Pas de réseau : remise gardée sur le téléphone',
      body:
          'Photo et informations sont enregistrées. Elles partiront toutes seules '
          'dès que le réseau revient ; vous les retrouvez dans « Remises en attente ».',
      action: FilledButton(
        onPressed: () => Navigator.of(context).pop(true),
        child: const Text('Compris'),
      ),
    );
  }
}

class _Tips extends StatelessWidget {
  const _Tips();

  @override
  Widget build(BuildContext context) {
    const tips = [
      (
        Icons.content_copy,
        'La décharge : la photocopie du chèque et celle de sa pièce d’identité, sur la même feuille.',
      ),
      (
        Icons.draw_outlined,
        'La personne qui reçoit le chèque signe au stylo, de préférence bleu, à côté '
            'du chèque, avec son nom, la date et « reçu ».',
      ),
      (
        Icons.visibility_outlined,
        'Le chèque reste visible en entier : numéro, montant, ligne du bas.',
      ),
      (Icons.crop_free, 'Toute la page dans le cadre, posée à plat.'),
      (
        Icons.wb_sunny_outlined,
        'Bonne lumière, sans reflet ni ombre sur les chiffres.',
      ),
    ];
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Avant la photo',
              style: context.text.titleMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 8),
            for (final (icon, text) in tips)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 6),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Icon(icon, size: 22, color: context.colors.primary),
                    const SizedBox(width: 12),
                    Expanded(child: Text(text)),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Ce que l'IA a lu, critère par critère.
class _Criteria extends StatelessWidget {
  const _Criteria({required this.line, required this.signature});

  final CheckLine line;
  final SignatureState signature;

  @override
  Widget build(BuildContext context) {
    Widget row(String label, Criterion c, String read, {bool seen = false}) {
      final (icon, tone) = switch (c) {
        Criterion.match => (Icons.check_circle, Tone.success),
        Criterion.near => (Icons.help, Tone.warning),
        Criterion.mismatch => (Icons.cancel, Tone.danger),
        Criterion.unread => (Icons.visibility_off_outlined, Tone.neutral),
      };
      final (_, fg) = context.tone(tone);
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(
          children: [
            Icon(icon, color: fg),
            const SizedBox(width: 10),
            SizedBox(
              width: 105,
              child: Text(
                label,
                style: const TextStyle(fontWeight: FontWeight.w600),
              ),
            ),
            Expanded(
              child: Text(
                seen
                    ? read
                    : c == Criterion.unread
                    ? 'illisible'
                    : (read.isEmpty ? '—' : 'lu : $read'),
                style: TextStyle(color: context.colors.onSurfaceVariant),
              ),
            ),
          ],
        ),
      );
    }

    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 8, 14, 8),
        child: Column(
          children: [
            row('Numéro', line.number, line.numberRead),
            row('Montant', line.amountResult, line.amountRead),
            row('Bénéficiaire', line.payee, line.payeeRead),
            // Pas de signature vue : c'est un constat, pas une illisibilité.
            row('Signature', signature.criterion, signature.label, seen: true),
          ],
        ),
      ),
    );
  }
}
