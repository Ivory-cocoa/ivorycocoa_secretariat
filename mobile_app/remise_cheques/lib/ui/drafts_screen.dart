/// Remises gardées sur le téléphone (réseau coupé, ou décharge à revoir).
library;

import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/format.dart';
import '../core/outbox.dart';
import 'app_scope.dart';
import 'deliver_flow.dart';
import 'theme.dart';
import 'widgets.dart';

class DraftsScreen extends StatefulWidget {
  const DraftsScreen({super.key});

  @override
  State<DraftsScreen> createState() => _DraftsScreenState();
}

class _DraftsScreenState extends State<DraftsScreen> {
  bool _sending = false;

  Future<void> _retry() async {
    setState(() => _sending = true);
    await AppScope.of(context).outbox.process();
    if (mounted) setState(() => _sending = false);
  }

  Future<void> _open(Draft draft) async {
    final api = AppScope.of(context).api;
    try {
      final delivery = await api.delivery(draft.deliveryIds.first);
      if (!mounted) return;
      if (!delivery.toDeliver) {
        await AppScope.of(context).outbox.remove(draft.id);
        if (mounted) {
          showMessage(
            context,
            'Ce chèque n’est plus à remettre : remise retirée.',
          );
        }
        return;
      }
      await Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) => DeliverFlow(
            delivery: delivery,
            siblings: delivery.sameBeneficiary,
            draft: draft,
          ),
        ),
      );
    } on ApiException catch (e) {
      if (mounted) showMessage(context, e.message, tone: Tone.danger);
    }
  }

  Future<void> _delete(Draft draft) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Supprimer cette remise ?'),
        content: const Text(
          'La photo et les informations saisies seront effacées du téléphone. '
          'Le chèque restera « à remettre ».',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Annuler'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Supprimer'),
          ),
        ],
      ),
    );
    if (ok == true && mounted) {
      await AppScope.of(context).outbox.remove(draft.id);
    }
  }

  @override
  Widget build(BuildContext context) {
    final outbox = AppScope.of(context).outbox;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Remises en attente'),
        actions: [
          IconButton(
            tooltip: 'Envoyer maintenant',
            onPressed: _sending ? null : _retry,
            icon: const Icon(Icons.cloud_upload_outlined),
          ),
        ],
      ),
      body: ListenableBuilder(
        listenable: outbox,
        builder: (context, _) {
          if (outbox.drafts.isEmpty) {
            return const EmptyState(
              icon: Icons.cloud_done_outlined,
              title: 'Tout est envoyé.',
            );
          }
          return ListView.separated(
            padding: const EdgeInsets.all(16),
            itemCount: outbox.drafts.length,
            separatorBuilder: (_, _) => const SizedBox(height: 10),
            itemBuilder: (context, i) {
              final draft = outbox.drafts[i];
              final review = draft.status == DraftStatus.review;
              return Card(
                child: ListTile(
                  onTap: () => _open(draft),
                  leading: Icon(
                    review ? Icons.warning_amber_rounded : Icons.schedule_send,
                    color: context.tone(review ? Tone.warning : Tone.info).$2,
                  ),
                  title: Text(draft.label),
                  subtitle: Text(
                    review
                        ? 'À revoir : ${draft.message}'
                        : 'Remis à ${draft.recipient.name} le ${day(draft.recipient.date)} — en attente du réseau',
                  ),
                  trailing: IconButton(
                    tooltip: 'Supprimer',
                    icon: const Icon(Icons.delete_outline),
                    onPressed: () => _delete(draft),
                  ),
                ),
              );
            },
          );
        },
      ),
    );
  }
}
