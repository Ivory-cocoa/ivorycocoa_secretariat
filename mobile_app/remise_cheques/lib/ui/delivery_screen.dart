/// Fiche d'un chèque : détail, accusé de réception, remise, décharge.
library;

import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/format.dart';
import '../core/models.dart';
import '../core/outbox.dart';
import 'app_scope.dart';
import 'deliver_flow.dart';
import 'theme.dart';
import 'widgets.dart';

class DeliveryScreen extends StatefulWidget {
  const DeliveryScreen({super.key, required this.deliveryId, this.preview});

  final int deliveryId;
  final Delivery? preview;

  @override
  State<DeliveryScreen> createState() => _DeliveryScreenState();
}

class _DeliveryScreenState extends State<DeliveryScreen> {
  Delivery? _d;
  String? _error;
  bool _busy = false;
  bool _changed = false;
  Outbox? _outbox;

  @override
  void initState() {
    super.initState();
    _d = widget.preview;
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final outbox = AppScope.of(context).outbox;
    if (!identical(outbox, _outbox)) {
      _outbox?.removeListener(_onOutbox);
      _outbox = outbox..addListener(_onOutbox);
    }
  }

  @override
  void dispose() {
    _outbox?.removeListener(_onOutbox);
    super.dispose();
  }

  void _onOutbox() {
    if (!mounted) return;
    // Remise partie toute seule : la fiche change d'état.
    if (_d != null && _outbox!.draftFor(_d!.id) == null) _load();
    setState(() {});
  }

  Future<void> _load() async {
    try {
      final d = await AppScope.of(context).api.delivery(widget.deliveryId);
      if (mounted) {
        setState(() {
          _d = d;
          _error = null;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _receive() async {
    setState(() => _busy = true);
    try {
      await AppScope.of(context).api.receive([widget.deliveryId]);
      _changed = true;
      await _load();
      if (mounted) {
        showMessage(context, 'Réception enregistrée.', tone: Tone.success);
      }
    } on ApiException catch (e) {
      if (mounted) showMessage(context, e.message, tone: Tone.danger);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _deliver() async {
    final d = _d!;
    // Une remise de ce chèque attend déjà sur le téléphone : on la reprend
    // (jamais deux remises du même chèque).
    final draft = AppScope.of(context).outbox.draftFor(d.id);
    final done = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) =>
            DeliverFlow(delivery: d, siblings: d.sameBeneficiary, draft: draft),
      ),
    );
    if (done == true) {
      _changed = true;
      await _load();
    }
  }

  @override
  Widget build(BuildContext context) {
    final d = _d;
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) Navigator.of(context).pop(_changed);
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(d == null ? 'Chèque' : 'Chèque n° ${d.checkNumber}'),
        ),
        body: d == null
            ? (_error != null
                  ? EmptyState(icon: Icons.cloud_off, title: _error!)
                  : const Center(child: CircularProgressIndicator()))
            : RefreshIndicator(
                onRefresh: _load,
                child: ListView(
                  padding: const EdgeInsets.all(16),
                  children: [
                    _header(d),
                    const SizedBox(height: 12),
                    ..._statusBanners(d),
                    _section('Chèque', [
                      InfoRow('Bénéficiaire', d.beneficiary, strong: true),
                      if (d.partnerName != d.beneficiary)
                        InfoRow('Fournisseur', d.partnerName),
                      InfoRow('Numéro', d.checkNumber, strong: true),
                      InfoRow('Banque', d.bank),
                      InfoRow('Date du chèque', day(d.checkDate)),
                      InfoRow('Émis le', day(d.emissionDate)),
                      InfoRow('Demande', d.paymentRequestRef),
                      InfoRow('Objet', d.memo),
                      InfoRow('Destination', d.destinationName),
                    ]),
                    if (d.received || d.delivered)
                      _section('Suivi', [
                        InfoRow('Reçu le', dayTime(d.receivedDate)),
                        InfoRow('Reçu par', d.receivedBy),
                        if (d.delivered) ...[
                          InfoRow(
                            'Remis le',
                            day(d.deliveredDate),
                            strong: true,
                          ),
                          InfoRow('Remis à', d.recipientName, strong: true),
                          InfoRow(
                            'Cachet du fournisseur',
                            d.dischargeStamp ? 'Oui' : '',
                          ),
                          InfoRow(
                            'Coursier',
                            d.courierVigilance
                                ? 'À confirmer (venu sans cachet)'
                                : '',
                          ),
                          InfoRow('Pièce d’identité', d.recipientIdNumber),
                          InfoRow('Téléphone', d.recipientPhone),
                          InfoRow('Par', d.deliveredBy),
                        ],
                      ]),
                    if (d.delivered && d.dischargeIds.isNotEmpty)
                      _section('Décharge signée', [
                        _Discharges(ids: d.dischargeIds),
                      ]),
                    if (d.note.isNotEmpty)
                      _section('Observations', [Text(d.note)]),
                    const SizedBox(height: 80),
                  ],
                ),
              ),
        bottomNavigationBar: d == null || !d.toDeliver
            ? null
            : SafeArea(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(16, 8, 16, 12),
                  child: Row(
                    children: [
                      if (!d.received) ...[
                        Expanded(
                          child: OutlinedButton.icon(
                            onPressed: _busy ? null : _receive,
                            icon: const Icon(Icons.inbox_outlined),
                            label: const Text('Reçu au secrétariat'),
                          ),
                        ),
                        const SizedBox(width: 10),
                      ],
                      Expanded(
                        child: FilledButton.icon(
                          onPressed: _busy ? null : _deliver,
                          icon: const Icon(Icons.how_to_reg),
                          label: Text(
                            _outbox?.draftFor(d.id) != null
                                ? 'Voir la remise en attente'
                                : 'Remettre',
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
      ),
    );
  }

  Widget _header(Delivery d) {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              deliveryAmount(d),
              style: context.text.headlineMedium?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 4),
            Text(d.beneficiary, style: context.text.titleMedium),
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                Pill(
                  d.stateLabel,
                  tone: d.delivered
                      ? Tone.success
                      : (d.toDeliver ? Tone.info : Tone.neutral),
                ),
                if (d.toDeliver)
                  Pill(
                    d.ageDays <= 0
                        ? 'Émis aujourd’hui'
                        : 'Depuis ${plural(d.ageDays, 'jour')}',
                    tone: alertTone(d.alertLevel),
                    icon: Icons.schedule,
                  ),
                if (d.trackingRequired)
                  const Pill(
                    'Décharge obligatoire',
                    icon: Icons.assignment_turned_in_outlined,
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  List<Widget> _statusBanners(Delivery d) {
    final banners = <Widget>[];
    final draft = _outbox?.draftFor(d.id);
    if (d.toDeliver && draft != null) {
      banners.add(
        Banner2(
          tone: Tone.warning,
          icon: Icons.cloud_upload_outlined,
          title: 'Remise en attente sur ce téléphone',
          body:
              'Remis à ${draft.recipient.name} le ${day(draft.recipient.date)}. '
              'Elle partira dès que le réseau revient : ne remettez pas ce chèque une seconde fois.',
        ),
      );
    }
    if (d.toDeliver && d.alertLevel == 'critical') {
      banners.add(
        Banner2(
          tone: Tone.danger,
          title: 'En attente depuis ${plural(d.ageDays, 'jour')}',
          body:
              'Prévenez le bénéficiaire pour qu’il vienne retirer son chèque.',
        ),
      );
    }
    if (d.toDeliver && !d.received) {
      banners.add(
        const Banner2(
          tone: Tone.info,
          title: 'Le chèque est-il arrivé au secrétariat ?',
          body:
              'Signalez-le avec « Reçu au secrétariat » dès que vous l’avez en main.',
        ),
      );
    }
    if (d.delivered && d.aiState.isNotEmpty && d.aiState != 'none') {
      banners.add(
        Banner2(
          tone: aiTone(d.aiState),
          icon: Icons.auto_awesome,
          title: 'Contrôle de la décharge : ${d.aiLabel}',
          body: [
            if (d.aiState == 'pending') 'Il sera refait automatiquement.',
            if (d.aiSummary.isNotEmpty) d.aiSummary,
            if (d.aiReason.isNotEmpty) 'Justification : ${d.aiReason}',
          ].join('\n'),
        ),
      );
    }
    return [
      for (final b in banners)
        Padding(padding: const EdgeInsets.only(bottom: 12), child: b),
    ];
  }

  Widget _section(String title, List<Widget> children) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                style: context.text.titleSmall?.copyWith(
                  color: context.colors.primary,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 6),
              ...children,
            ],
          ),
        ),
      ),
    );
  }
}

/// Vignettes des décharges ; un toucher les ouvre en plein écran.
class _Discharges extends StatefulWidget {
  const _Discharges({required this.ids});

  final List<int> ids;

  @override
  State<_Discharges> createState() => _DischargesState();
}

class _DischargesState extends State<_Discharges> {
  final _bytes = <int, Uint8List>{};
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final api = AppScope.of(context).api;
      for (final id in widget.ids) {
        try {
          final data = await api.attachment(id);
          if (mounted) setState(() => _bytes[id] = data);
        } on ApiException catch (e) {
          if (mounted) setState(() => _error = e.message);
        }
      }
    });
  }

  bool _isImage(Uint8List b) =>
      b.length > 4 &&
      !(b[0] == 0x25 && b[1] == 0x50 && b[2] == 0x44 && b[3] == 0x46);

  @override
  Widget build(BuildContext context) {
    if (_error != null && _bytes.isEmpty) return Text(_error!);
    return Wrap(
      spacing: 10,
      runSpacing: 10,
      children: [
        for (final id in widget.ids)
          SizedBox(
            width: 120,
            height: 160,
            child: _bytes[id] == null
                ? const Center(child: CircularProgressIndicator())
                : !_isImage(_bytes[id]!)
                ? const Card(
                    child: Center(
                      child: Text(
                        'PDF\n(voir dans Odoo)',
                        textAlign: TextAlign.center,
                      ),
                    ),
                  )
                : InkWell(
                    onTap: () => Navigator.of(context).push(
                      MaterialPageRoute(
                        builder: (_) => PhotoViewer(bytes: _bytes[id]!),
                      ),
                    ),
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(10),
                      child: Image.memory(_bytes[id]!, fit: BoxFit.cover),
                    ),
                  ),
          ),
      ],
    );
  }
}

/// Photo en plein écran, zoomable.
class PhotoViewer extends StatelessWidget {
  const PhotoViewer({super.key, required this.bytes, this.title = 'Décharge'});

  final Uint8List bytes;
  final String title;

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        title: Text(title),
        backgroundColor: Colors.black,
        foregroundColor: Colors.white,
      ),
      body: InteractiveViewer(
        maxScale: 6,
        child: Center(child: Image.memory(bytes)),
      ),
    );
  }
}
