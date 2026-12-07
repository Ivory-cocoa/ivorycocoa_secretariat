/// Éléments d'interface partagés.
library;

import 'package:flutter/material.dart';

import '../core/format.dart';
import '../core/models.dart';
import 'theme.dart';

/// Pastille colorée (statut, alerte).
class Pill extends StatelessWidget {
  const Pill(this.label, {super.key, this.tone = Tone.neutral, this.icon});

  final String label;
  final Tone tone;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    final (bg, fg) = context.tone(tone);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(20),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (icon != null) ...[
            Icon(icon, size: 14, color: fg),
            const SizedBox(width: 4),
          ],
          Text(
            label,
            style: TextStyle(
              color: fg,
              fontSize: 12.5,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}

/// Encadré de message (succès, avertissement, refus…).
class Banner2 extends StatelessWidget {
  const Banner2({
    super.key,
    required this.tone,
    required this.title,
    this.body,
    this.icon,
    this.action,
  });

  final Tone tone;
  final String title;
  final String? body;
  final IconData? icon;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final (bg, fg) = context.tone(tone);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon ?? _icon(tone), color: fg),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: TextStyle(
                    color: fg,
                    fontWeight: FontWeight.w700,
                    fontSize: 15,
                  ),
                ),
                if (body != null && body!.isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(body!, style: TextStyle(color: fg, height: 1.35)),
                ],
                if (action != null) ...[const SizedBox(height: 8), action!],
              ],
            ),
          ),
        ],
      ),
    );
  }

  static IconData _icon(Tone tone) => switch (tone) {
    Tone.success => Icons.check_circle,
    Tone.warning => Icons.warning_amber_rounded,
    Tone.danger => Icons.block,
    Tone.info => Icons.info_outline,
    Tone.neutral => Icons.info_outline,
  };
}

Tone alertTone(String level) => switch (level) {
  'critical' => Tone.danger,
  'alert' => Tone.warning,
  'ok' => Tone.success,
  _ => Tone.neutral,
};

Tone aiTone(String state) => switch (state) {
  'ok' || 'reviewed' => Tone.success,
  'review' || 'pending' => Tone.warning,
  'alert' => Tone.danger,
  _ => Tone.neutral,
};

/// Carte d'un chèque dans une liste.
class DeliveryCard extends StatelessWidget {
  const DeliveryCard({
    super.key,
    required this.delivery,
    this.onTap,
    this.trailing,
  });

  final Delivery delivery;
  final VoidCallback? onTap;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    final d = delivery;
    return Card(
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      d.beneficiary.isEmpty ? d.partnerName : d.beneficiary,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: context.text.titleSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      'Chèque n° ${d.checkNumber.isEmpty ? '—' : d.checkNumber}'
                      '${d.bank.isEmpty ? '' : ' · ${d.bank}'}',
                      style: context.text.bodySmall?.copyWith(
                        color: context.colors.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        if (d.toDeliver) ...[
                          Pill(
                            d.ageDays <= 0
                                ? 'Émis aujourd’hui'
                                : 'Depuis ${plural(d.ageDays, 'jour')}',
                            tone: alertTone(d.alertLevel),
                            icon: Icons.schedule,
                          ),
                          if (!d.received)
                            const Pill(
                              'Pas encore reçu',
                              icon: Icons.inbox_outlined,
                            ),
                        ],
                        if (d.delivered) ...[
                          Pill(
                            'Remis le ${day(d.deliveredDate)}',
                            tone: Tone.success,
                          ),
                          if (d.aiState.isNotEmpty && d.aiState != 'none')
                            Pill(
                              d.aiLabel,
                              tone: aiTone(d.aiState),
                              icon: Icons.auto_awesome,
                            ),
                        ],
                      ],
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    deliveryAmount(d),
                    style: context.text.titleMedium?.copyWith(
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                  if (trailing != null) ...[
                    const SizedBox(height: 6),
                    trailing!,
                  ],
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Écran vide ou en erreur, avec action.
class EmptyState extends StatelessWidget {
  const EmptyState({
    super.key,
    required this.icon,
    required this.title,
    this.body,
    this.action,
  });

  final IconData icon;
  final String title;
  final String? body;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 56, color: context.colors.outline),
            const SizedBox(height: 12),
            Text(
              title,
              textAlign: TextAlign.center,
              style: context.text.titleMedium,
            ),
            if (body != null) ...[
              const SizedBox(height: 6),
              Text(
                body!,
                textAlign: TextAlign.center,
                style: TextStyle(color: context.colors.onSurfaceVariant),
              ),
            ],
            if (action != null) ...[const SizedBox(height: 16), action!],
          ],
        ),
      ),
    );
  }
}

/// Ligne « libellé : valeur » d'une fiche.
class InfoRow extends StatelessWidget {
  const InfoRow(this.label, this.value, {super.key, this.strong = false});

  final String label;
  final String value;
  final bool strong;

  @override
  Widget build(BuildContext context) {
    if (value.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 5),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 130,
            child: Text(
              label,
              style: TextStyle(color: context.colors.onSurfaceVariant),
            ),
          ),
          Expanded(
            child: Text(
              value,
              style: TextStyle(
                fontWeight: strong ? FontWeight.w700 : FontWeight.w500,
                fontSize: strong ? 16 : 14.5,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

void showMessage(
  BuildContext context,
  String text, {
  Tone tone = Tone.neutral,
}) {
  final (bg, fg) = context.tone(tone == Tone.neutral ? Tone.info : tone);
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        content: Text(text, style: TextStyle(color: fg)),
        backgroundColor: bg,
        behavior: SnackBarBehavior.floating,
      ),
    );
}
