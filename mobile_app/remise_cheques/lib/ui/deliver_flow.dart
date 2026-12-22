/// Remettre un chèque : photo de la décharge → lecture et contrôle par l'IA
/// → qui le reçoit (prérempli par la pièce d'identité lue sur la décharge,
/// que la secrétaire compare à la pièce présentée) → confirmation.
/// Sans réseau, l'identité se saisit à la main et la remise est gardée.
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

enum _Step { photo, checking, result, offline, done, saved }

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
  _Step _step = _Step.photo;

  /// Identité lue sur la décharge (null : rien de lu, saisie à la main).
  IdentityRead? _proposed;

  /// Nom repris du cachet dans « Nom et prénoms » (décharge sans nom du
  /// coursier) : retiré si la lecture change, tant qu'il n'a pas été modifié.
  String? _stampNamePrefill;

  /// « J'ai comparé avec la pièce présentée ».
  bool _compared = false;

  /// La décharge porte le cachet du fournisseur : prérempli par la lecture
  /// tant que la secrétaire n'a pas choisi elle-même.
  bool _stamp = false;
  bool _stampTouched = false;

  /// Coursier choisi parmi ceux déjà venus pour ce fournisseur.
  int? _courierId;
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
      _stamp = draft.recipient.stamp;
      _stampTouched = true;
      _courierId = draft.recipient.courierId;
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
    stamp: _stamp,
    courierId: _chosenCourier?.id,
  );

  /// Le coursier choisi, tant que le nom saisi est encore le sien.
  Courier? get _chosenCourier {
    for (final c in _d.usualCouriers) {
      if (c.id == _courierId &&
          Courier.nameKey(c.name) == Courier.nameKey(_name.text)) {
        return c;
      }
    }
    return null;
  }

  /// Coursier écarté par le Responsable qui ressemble à la personne saisie.
  Courier? get _blockedMatch {
    for (final c in _d.blockedCouriers) {
      if (c.matches(_name.text, _phone.text)) return c;
    }
    return null;
  }

  /// Sans cachet, une personne qui n'est pas un coursier confirmé de ce
  /// fournisseur : vigilance (le serveur décide et avertit le Responsable).
  bool get _courierVigilance {
    if (_stamp || _name.text.trim().length < 3) return false;
    if (Courier.nameKey(_name.text) == Courier.nameKey(_d.beneficiary)) {
      return false;
    }
    final known =
        _chosenCourier ??
        _d.usualCouriers
            .where((c) => c.matches(_name.text, _phone.text))
            .firstOrNull;
    return known == null || !known.confirmed;
  }

  void _chooseCourier(Courier c) => setState(() {
    _courierId = c.id;
    _name.text = c.name;
    if (c.phone.isNotEmpty) _phone.text = c.phone;
    _error = null;
  });

  /// Pièce d'identité exigée : pas de cachet du fournisseur, ou destination
  /// qui l'exige à chaque remise.
  bool get _idRequired =>
      !_stamp || _d.idAlwaysRequired || (_check?.idRequiredWithStamp ?? false);

  /// « J'ai comparé avec la pièce présentée » : seulement si une pièce est
  /// en jeu et que la lecture a proposé quelque chose.
  bool get _needsCompare =>
      _proposed != null && (_idRequired || _idNumber.text.trim().isNotEmpty);

  /// Le cachet lu préremplit le choix, tant que la secrétaire n'y a pas
  /// touché.
  void _applyStamp(StampRead? read) {
    if (!_stampTouched) _stamp = read?.proves ?? false;
    // Pas de nom du coursier sur la décharge (ni sur une pièce, ni écrit à
    // la main) : le nom du cachet préremplit « Nom et prénoms ». À
    // appliquer APRÈS _applyIdentity.
    final previous = _stampNamePrefill;
    final typed = _name.text.trim();
    final proposal = read?.courierNameProposal ?? '';
    _stampNamePrefill = null;
    final fromIdentity = (_proposed?.name ?? '').isNotEmpty;
    if (proposal.isEmpty || fromIdentity || _courierId != null) {
      if (previous != null && typed == previous && !fromIdentity) _name.clear();
      return;
    }
    if (typed.isEmpty || typed == previous) {
      _name.text = proposal;
      _stampNamePrefill = proposal;
    }
  }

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
          stamp: draft.recipient.stamp,
          name: draft.recipient.name,
          phone: draft.recipient.phone,
          courierId: draft.recipient.courierId,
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

  /// Reprend l'identité lue sur la décharge dans les cases encore vides
  /// (ou encore égales à la lecture précédente).
  void _applyIdentity(IdentityRead? read) {
    final previous = _proposed;
    _proposed = (read != null && read.hasSomething) ? read : null;
    _compared = false;
    final next = _proposed;
    if (next == null) return;
    if (next.usable &&
        (_idNumber.text.trim().isEmpty ||
            _idNumber.text.trim() == previous?.numberDisplay)) {
      _idNumber.text = next.numberDisplay;
    }
    if (next.name.isNotEmpty &&
        (_name.text.trim().isEmpty || _name.text.trim() == previous?.name)) {
      _name.text = next.name;
    }
  }

  /// Autre photo : ce qui avait été lu de la précédente ne vaut plus ; ce
  /// que la secrétaire a tapé elle-même reste.
  void _forgetIdentity() {
    final previous = _proposed;
    if (previous != null) {
      if (_idNumber.text.trim() == previous.numberDisplay) _idNumber.clear();
      if (_name.text.trim() == previous.name) _name.clear();
    }
    if (_stampNamePrefill != null && _name.text.trim() == _stampNamePrefill) {
      _name.clear();
    }
    _stampNamePrefill = null;
    _proposed = null;
    _compared = false;
    if (!_stampTouched) _stamp = false;
  }

  bool _identityValid() {
    if (!(_form.currentState?.validate() ?? false)) return false;
    final blocked = _blockedMatch;
    if (blocked != null) {
      setState(() => _error = blocked.blockedMessage);
      return false;
    }
    if (_needsCompare && !_compared) {
      setState(
        () => _error = 'Comparez avec la pièce présentée, puis cochez la case.',
      );
      return false;
    }
    return true;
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
        _forgetIdentity();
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
        // L'identité lue sur la décharge préremplit « Qui le reçoit ».
        _applyIdentity(check.identityRead);
        _applyStamp(check.stampRead);
        // Chèques du même bénéficiaire reconnus sur la photo : proposés.
        _extra.addAll(check.suggestedDeliveryIds.where(_knownSibling));
      });
      if (check.suggestedDeliveryIds.isNotEmpty) await _refreshDecision();
    } on ApiException catch (e) {
      if (!mounted) return;
      if (e.isNetwork) {
        if (widget.draft != null || _recipient.idNumber.isNotEmpty) {
          await _keep(photos: photos);
        } else {
          // Pas de réseau : la décharge ne peut pas être lue maintenant.
          // L'identité se saisit à la main, puis la remise est gardée.
          setState(() => _step = _Step.offline);
        }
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

  Future<void> _keepOffline() async {
    setState(() => _error = null);
    if (!_identityValid()) return;
    FocusScope.of(context).unfocus();
    await _keep(photos: [for (final p in _photos) p.report.upload]);
  }

  bool _knownSibling(int id) => widget.siblings.any((s) => s.id == id);

  Future<void> _refreshDecision() async {
    final check = _check;
    if (check == null) return;
    try {
      final updated = await AppScope.of(context).api.check(
        check.id,
        _ids,
        idNumber: _recipient.idNumber,
        stamp: _stamp,
        name: _recipient.name,
        phone: _recipient.phone,
        courierId: _recipient.courierId,
      );
      if (mounted) setState(() => _check = updated);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _confirm() async {
    final api = AppScope.of(context).api;
    setState(() => _error = null);
    if (!_identityValid()) return;
    FocusScope.of(context).unfocus();
    setState(() => _busy = true);
    try {
      // La pièce validée est confrontée à celle lue sur la décharge : la
      // décision finale (justification ou non) en tient compte.
      final check = await api.check(
        _check!.id,
        _ids,
        idNumber: _recipient.idNumber,
        stamp: _stamp,
        name: _recipient.name,
        phone: _recipient.phone,
        courierId: _recipient.courierId,
      );
      if (!mounted) return;
      setState(() => _check = check);
      final needsReason = check.decision == Decision.reason;
      if (check.decision == Decision.retake ||
          check.decision == Decision.blocked) {
        return;
      }
      if (needsReason && _reason.text.trim().length < 10) {
        setState(
          () => _error =
              'Expliquez en une phrase (10 caractères au moins) '
              'pourquoi vous confirmez malgré le contrôle.',
        );
        return;
      }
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
        await _keep(checkId: _check!.id);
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
      canPop: finished || _step == _Step.photo,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        if (_step == _Step.checking) return; // attendre la réponse
        if (_step == _Step.result || _step == _Step.offline) {
          setState(() {
            _error = null;
            _step = _Step.photo;
          });
        }
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(switch (_step) {
            _Step.photo => '1/3 · Photo de la décharge',
            _Step.checking => '2/3 · Lecture de la décharge',
            _Step.result => '3/3 · Contrôle et identité',
            _Step.offline => 'Sans réseau · Identité',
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
                _Step.photo => _photoStep(),
                _Step.offline => _offlineStep(),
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

  // --- Qui reçoit le chèque (prérempli par la lecture de la décharge) -----
  Widget _originChip(String text, Tone tone) {
    final (bg, fg) = context.tone(tone);
    return Container(
      margin: const EdgeInsets.only(top: 4, bottom: 2),
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        text,
        style: TextStyle(color: fg, fontSize: 12, fontWeight: FontWeight.w600),
      ),
    );
  }

  List<Widget> _identityFields() {
    final first =
        _d.emissionDate ?? DateTime.now().subtract(const Duration(days: 365));
    final read = _proposed;
    final idRead = (read != null && read.usable) ? read.numberDisplay : '';
    final idTyped = _idNumber.text.trim();
    final nameTyped = _name.text.trim();
    final stampRead = _check?.stampRead;
    return [
      Text(
        'La décharge porte-t-elle le cachet du fournisseur ?',
        style: const TextStyle(fontWeight: FontWeight.w600),
      ),
      if (stampRead != null && !(_check?.aiUnavailable ?? true))
        Padding(
          padding: const EdgeInsets.only(top: 2),
          child: Text(
            'Lu sur la décharge : ${stampRead.summary.$2}',
            style: TextStyle(color: context.colors.onSurfaceVariant),
          ),
        ),
      const SizedBox(height: 8),
      SegmentedButton<bool>(
        segments: const [
          ButtonSegment(
            value: true,
            icon: Icon(Icons.approval),
            label: Text('Oui, cachet'),
          ),
          ButtonSegment(
            value: false,
            icon: Icon(Icons.badge_outlined),
            label: Text('Non : pièce'),
          ),
        ],
        selected: {_stamp},
        onSelectionChanged: (v) => setState(() {
          _stamp = v.first;
          _stampTouched = true;
          _error = null;
        }),
      ),
      Padding(
        padding: const EdgeInsets.only(top: 6, bottom: 14),
        child: Text(
          !_stamp
              ? 'Sans cachet, la photocopie de la pièce d’identité du coursier '
                    'figure sur la décharge : son numéro est exigé.'
              : _idRequired
              ? 'Pour cette destination, la pièce d’identité est exigée même '
                    'avec le cachet.'
              : _d.stampAnyName
              ? 'Le cachet tient lieu de pièce d’identité, même s’il porte un '
                    'autre nom${_d.stampAnyNeedsCourier ? ' (avec un coursier '
                              'confirmé du fournisseur)' : ''} : vérifiez qu’il '
                    'a été apposé sur la décharge.'
              : 'Le cachet tient lieu de pièce d’identité : vérifiez qu’il est '
                    'au nom de ${_d.beneficiary}.',
          style: TextStyle(color: context.colors.onSurfaceVariant),
        ),
      ),
      if (_d.usualCouriers.isNotEmpty) ...[
        Text(
          'Déjà venus pour ${_d.partnerName.isEmpty ? _d.beneficiary : _d.partnerName}',
          style: const TextStyle(fontWeight: FontWeight.w600),
        ),
        const SizedBox(height: 6),
        Wrap(
          spacing: 8,
          runSpacing: 6,
          children: [
            for (final c in _d.usualCouriers)
              ChoiceChip(
                avatar: Icon(
                  c.confirmed ? Icons.verified_user : Icons.help_outline,
                  size: 18,
                ),
                label: Text(
                  c.phone.isEmpty ? c.name : '${c.name} · ${c.phone}',
                ),
                tooltip: c.confirmed
                    ? '${c.count} chèque(s) retiré(s)'
                    : 'Pas encore confirmé par le Responsable',
                selected: _chosenCourier?.id == c.id,
                onSelected: (_) => _chooseCourier(c),
              ),
          ],
        ),
        const SizedBox(height: 14),
      ],
      if (_d.blockedCouriers.isNotEmpty) ...[
        Banner2(
          tone: Tone.danger,
          icon: Icons.block,
          title: 'Ne remettez pas le chèque à :',
          body:
              '${_d.blockedCouriers.map((c) => c.phone.isEmpty ? c.name : '${c.name} (${c.phone})').join(', ')}'
              ' — écarté(s) par le Responsable.',
        ),
        const SizedBox(height: 14),
      ],
      if (read != null) ...[
        Banner2(
          tone: Tone.info,
          icon: Icons.badge_outlined,
          title: 'Lu sur la décharge',
          body:
              '${[if (read.numberDisplay.isNotEmpty) read.numberDisplay, if (read.name.isNotEmpty) read.name, if (read.expiry.isNotEmpty) 'valable jusqu’au ${read.expiry}'].join(' · ')}\n'
              '${read.numberDisplay.isNotEmpty ? 'Comparez avec la pièce que la personne vous présente et corrigez ce qui a été mal lu.' : 'Vérifiez le nom avec la personne présente.'}',
        ),
        if (read.expired) ...[
          const SizedBox(height: 8),
          Banner2(
            tone: Tone.danger,
            icon: Icons.event_busy,
            title: 'Pièce expirée depuis le ${read.expiry}',
            body: 'La remise reste possible : ce sera noté sur la fiche.',
          ),
        ],
        if (read.legibility == 'poor') ...[
          const SizedBox(height: 8),
          const Banner2(
            tone: Tone.warning,
            title: 'Photocopie de la pièce peu lisible',
            body: 'Relisez chaque caractère du numéro et du nom.',
          ),
        ],
        const SizedBox(height: 14),
      ],
      TextFormField(
        controller: _name,
        textCapitalization: TextCapitalization.words,
        textInputAction: TextInputAction.next,
        onChanged: (_) => setState(() {}),
        decoration: const InputDecoration(
          labelText: 'Nom et prénoms *',
          helperText:
              'Demandez-le au coursier : il ne l’écrit pas sur la décharge',
          prefixIcon: Icon(Icons.person),
        ),
        validator: (v) => (v ?? '').trim().length < 3
            ? 'Indiquez à qui le chèque est remis.'
            : null,
      ),
      if (_stampNamePrefill != null && nameTyped == _stampNamePrefill)
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            _originChip('repris du cachet', Tone.warning),
            Text(
              'Si la personne n’est pas le fournisseur lui-même, '
              'remplacez-le par son nom à elle.',
              style: TextStyle(
                fontSize: 12,
                color: context.colors.onSurfaceVariant,
              ),
            ),
          ],
        )
      else if (read != null && read.name.isNotEmpty && nameTyped.isNotEmpty)
        Align(
          alignment: Alignment.centerLeft,
          child: nameTyped == read.name
              ? _originChip(
                  read.nameSource == 'id'
                      ? 'lu sur la pièce'
                      : 'lu sur la décharge (manuscrit)',
                  Tone.success,
                )
              : _originChip('modifié', Tone.warning),
        ),
      const SizedBox(height: 14),
      TextFormField(
        controller: _idNumber,
        textCapitalization: TextCapitalization.characters,
        textInputAction: TextInputAction.next,
        onChanged: (_) => setState(() {}),
        decoration: InputDecoration(
          labelText: _idRequired
              ? 'N° de pièce d’identité *'
              : 'N° de pièce d’identité (facultatif)',
          helperText: idRead.isEmpty
              ? 'Recopié de la pièce présentée (CNI, passeport…)'
              : 'Lu sur la photocopie : vérifiez-le sur la pièce',
          helperMaxLines: 2,
          prefixIcon: const Icon(Icons.badge_outlined),
        ),
        validator: (v) {
          final chars = (v ?? '')
              .replaceAll(RegExp(r'[^0-9A-Za-z]'), '')
              .length;
          if (_idRequired && chars < 5) {
            return _stamp
                ? 'La destination exige la pièce même avec le cachet.'
                : 'Sans cachet, indiquez le numéro de sa pièce d’identité.';
          }
          if (!_idRequired && chars > 0 && chars < 5) {
            return 'Numéro incomplet : complétez-le ou laissez-le vide.';
          }
          return null;
        },
      ),
      if (idTyped.isNotEmpty)
        Align(
          alignment: Alignment.centerLeft,
          child: idRead.isEmpty
              ? _originChip('saisi à la main', Tone.neutral)
              : idTyped == idRead
              ? _originChip('lu sur la décharge', Tone.success)
              : _originChip('corrigé', Tone.warning),
        ),
      const SizedBox(height: 14),
      TextFormField(
        controller: _phone,
        keyboardType: TextInputType.phone,
        onChanged: (_) => setState(() {}),
        decoration: const InputDecoration(
          labelText: 'Téléphone',
          prefixIcon: Icon(Icons.phone_outlined),
        ),
      ),
      if (_blockedMatch != null) ...[
        const SizedBox(height: 10),
        Banner2(
          tone: Tone.danger,
          icon: Icons.block,
          title: 'Coursier écarté',
          body: _blockedMatch!.blockedMessage,
        ),
      ] else if (_courierVigilance) ...[
        const SizedBox(height: 10),
        const Banner2(
          tone: Tone.warning,
          icon: Icons.person_search,
          title: 'Coursier à confirmer',
          body:
              'Il n’est pas encore confirmé pour ce fournisseur et la décharge '
              'n’a pas le cachet : vérifiez bien sa pièce d’identité. En cas de '
              'doute, appelez le fournisseur. Le Responsable sera averti.',
        ),
      ],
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
            firstDate: first.isAfter(DateTime.now()) ? DateTime.now() : first,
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
      if (_needsCompare)
        CheckboxListTile(
          contentPadding: EdgeInsets.zero,
          controlAffinity: ListTileControlAffinity.leading,
          value: _compared,
          onChanged: (v) => setState(() {
            _compared = v == true;
            if (_compared) _error = null;
          }),
          title: const Text(
            'J’ai comparé ces informations avec la pièce '
            'd’identité présentée.',
          ),
        ),
    ];
  }

  // --- Sans réseau : identité saisie à la main, remise gardée ------------
  Widget _offlineStep() {
    return Column(
      children: [
        Expanded(
          child: Form(
            key: _form,
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                _chequeSummary(),
                const SizedBox(height: 12),
                const Banner2(
                  tone: Tone.info,
                  icon: Icons.cloud_off,
                  title: 'Pas de réseau : la décharge sera lue plus tard',
                  body:
                      'Dites si la décharge porte le cachet du fournisseur, '
                      'saisissez le nom de la personne et, sans cachet, sa pièce '
                      'd’identité. '
                      'La remise est gardée sur le téléphone et partira toute '
                      'seule dès que le réseau revient.',
                ),
                const SizedBox(height: 16),
                ..._identityFields(),
                _errorBanner(),
              ],
            ),
          ),
        ),
        _bottom([
          FilledButton.icon(
            onPressed: _keepOffline,
            icon: const Icon(Icons.cloud_upload_outlined),
            label: const Text('Garder la remise'),
          ),
          OutlinedButton.icon(
            onPressed: _send,
            icon: const Icon(Icons.refresh),
            label: const Text('Réessayer l’envoi'),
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
              label: const Text('Lire et contrôler la décharge'),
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
              'figure sur la décharge, avec le cachet du fournisseur et une '
              'signature, puis elle lit le nom (et la pièce d’identité, s’il y '
              'en a une) : vous n’aurez qu’à vérifier.',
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
      // Chèque et signature reconnus, mais ni cachet du fournisseur ni
      // pièce d'identité lisible : une justification sera exigée, on ne
      // montre pas un résultat tout vert.
      Decision.confirm
          when check.identityRead != null &&
              !check.identityRead!.usable &&
              (!(check.stampRead?.proves ?? false) ||
                  check.idRequiredWithStamp) =>
        Banner2(
          tone: Tone.warning,
          icon: Icons.badge_outlined,
          title: (check.stampRead?.proves ?? false)
              ? 'Cachet reconnu, pièce d’identité non lue'
              : 'Ni cachet du fournisseur ni pièce d’identité lisible',
          body:
              '${check.identityRead!.seen ? 'Le numéro de la pièce est illisible sur la photocopie.' : 'La photocopie de la pièce d’identité n’apparaît pas sur la décharge.'}\n'
              'Si la décharge porte le cachet du fournisseur, dites-le ci-dessous. '
              'Sinon, reprenez la photo avec une photocopie complète, ou saisissez '
              'le numéro de la pièce présentée : une justification sera demandée.',
        ),
      Decision.confirm => Banner2(
        tone: Tone.success,
        title: 'Décharge reconnue',
        body: check.message.isEmpty
            ? ((check.stampRead?.proves ?? false)
                  ? 'Photocopie du chèque, cachet du fournisseur et signature reconnus.'
                  : 'La photocopie du chèque est signée par la personne.')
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
            '${check.message}\n\nPhotographiez la photocopie de CE chèque, avec le '
            'cachet du fournisseur et la signature. En cas de doute, voyez le '
            'Responsable du secrétariat.',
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
          child: Form(
            key: _form,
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
                  _Criteria(
                    line: line,
                    signature: check.signatureState,
                    stamp: check.stampRead,
                  ),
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
                if (canConfirm) ...[
                  const SizedBox(height: 20),
                  Text(
                    'Qui reçoit le chèque ?',
                    style: context.text.titleMedium?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 10),
                  ..._identityFields(),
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
                    _forgetIdentity();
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
        'La décharge : la photocopie du chèque, avec le cachet du fournisseur.',
      ),
      (
        Icons.badge_outlined,
        'Pas de cachet : la photocopie de la pièce d’identité du coursier, sur la même feuille.',
      ),
      (
        Icons.draw_outlined,
        'Le coursier signe au stylo, de préférence bleu, à côté du chèque, '
            'avec son nom, la date et « reçu ».',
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
  const _Criteria({required this.line, required this.signature, this.stamp});

  final CheckLine line;
  final SignatureState signature;

  /// null avec un serveur d'avant 17.0.4.12.0.
  final StampRead? stamp;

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
            if (stamp != null)
              row('Cachet', stamp!.summary.$1, stamp!.summary.$2, seen: true),
          ],
        ),
      ),
    );
  }
}
