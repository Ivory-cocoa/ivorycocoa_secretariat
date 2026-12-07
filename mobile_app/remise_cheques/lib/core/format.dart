/// Mise en forme française : montants, dates.
library;

import 'package:intl/intl.dart';

import 'models.dart';

String money(double amount, {String symbol = 'F CFA', int digits = 0}) {
  final f = NumberFormat.decimalPatternDigits(
    locale: 'fr_FR',
    decimalDigits: digits,
  );
  // Espace insécable fine → espace simple : rendu identique partout.
  final text = f.format(amount).replaceAll(' ', ' ').replaceAll(' ', ' ');
  return symbol.isEmpty ? text : '$text $symbol';
}

String deliveryAmount(Delivery d) => amountLike(d, d.amount);

/// Montant quelconque (un total de plusieurs chèques) dans la devise du chèque.
String amountLike(Delivery d, double amount) => money(
  amount,
  symbol: d.currency == 'XOF' || d.currency.isEmpty
      ? 'F CFA'
      : d.currencySymbol,
  digits: d.currencyDigits,
);

String day(DateTime? date) =>
    date == null ? '—' : DateFormat('dd/MM/yyyy', 'fr_FR').format(date);

String dayLong(DateTime? date) =>
    date == null ? '—' : DateFormat('EEEE d MMMM yyyy', 'fr_FR').format(date);

String dayTime(DateTime? date) => date == null
    ? '—'
    : DateFormat("dd/MM/yyyy 'à' HH:mm", 'fr_FR').format(date);

String plural(int n, String one, [String? many]) =>
    '$n ${n > 1 ? (many ?? '${one}s') : one}';
