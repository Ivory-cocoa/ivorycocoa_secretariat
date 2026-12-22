import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:image/image.dart' as img;
import 'package:intl/date_symbol_data_local.dart';
import 'package:remise_cheques/core/config.dart';
import 'package:remise_cheques/core/format.dart';
import 'package:remise_cheques/core/models.dart';
import 'package:remise_cheques/core/photo_quality.dart';
import 'package:remise_cheques/core/session.dart';
import 'package:remise_cheques/core/web_release.dart';

/// Page « document » : fond clair, lignes de texte noires bien contrastées.
Uint8List document(int w, int h, {int blur = 0, int light = 235}) {
  final im = img.Image(width: w, height: h);
  img.fill(im, color: img.ColorRgb8(light, light, light));
  final rnd = Random(7);
  for (var y = 40; y < h - 40; y += 28) {
    for (var x = 40; x < w - 40; x += 14) {
      if (rnd.nextDouble() < .7) {
        img.fillRect(
          im,
          x1: x,
          y1: y,
          x2: x + 8,
          y2: y + 14,
          color: img.ColorRgb8(20, 20, 20),
        );
      }
    }
  }
  final out = blur > 0 ? img.gaussianBlur(im, radius: blur) : im;
  return img.encodeJpg(out, quality: 92);
}

void main() {
  setUpAll(() => initializeDateFormatting('fr_FR'));

  test('la version de l’app suit pubspec.yaml', () {
    final pubspec = File('pubspec.yaml').readAsStringSync();
    final m = RegExp(
      r'^version:\s*([\d.]+)\+(\d+)',
      multiLine: true,
    ).firstMatch(pubspec)!;
    expect(AppConfig.version, m.group(1));
    // Le numéro de build est le versionCode Android : la banderole de mise à
    // jour le compare à celui publié dans Odoo.
    expect(AppConfig.versionCode, int.parse(m.group(2)!));
  });

  test('comparaison de versions', () {
    expect(compareVersions('1.0.0', '1.0.0'), 0);
    expect(compareVersions('1.0.9', '1.0.10'), isNegative);
    expect(compareVersions('1.2', '1.1.9'), isPositive);
    expect(compareVersions('2.0.0', '2'), 0);
  });

  test('identifiant aléatoire au format UUID v4, unique', () {
    final a = randomId(), b = randomId();
    expect(
      a,
      matches(
        RegExp(
          r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$',
        ),
      ),
    );
    expect(a, isNot(b));
  });

  test('montants en français', () {
    expect(money(1250000), '1 250 000 F CFA');
    expect(money(1234.5, symbol: '€', digits: 2), '1 234,50 €');
    expect(plural(1, 'jour'), '1 jour');
    expect(plural(3, 'jour'), '3 jours');
  });

  test('mesure : une image unie n’a aucune netteté, un damier en a', () {
    final flat = Uint8List.fromList(List.filled(100 * 100, 128));
    expect(measure(flat, 100, 100).sharpness, 0);
    expect(measure(flat, 100, 100).mean, 128);
    final checker = Uint8List.fromList([
      for (var y = 0; y < 100; y++)
        for (var x = 0; x < 100; x++) ((x ~/ 4 + y ~/ 4).isEven ? 0 : 255),
    ]);
    expect(measure(checker, 100, 100).sharpness, greaterThan(1000));
    expect(measure(Uint8List(0), 0, 0).sharpness, 0);
  });

  test('photo nette et grande : acceptée', () async {
    final r = await analyzePhoto(document(2400, 3200));
    expect(r.blocking, isFalse, reason: r.issues.map((i) => i.message).join());
    expect(r.upload, isNotEmpty);
    final up = img.decodeJpg(r.upload)!;
    expect(
      max(up.width, up.height),
      lessThanOrEqualTo(AppConfig.uploadMaxSide),
    );
  });

  test('photo floue, trop petite ou sombre : refusée', () async {
    final soft = await analyzePhoto(document(2400, 3200, blur: 15));
    expect(soft.blocking, isFalse);
    expect(soft.issues.map((i) => i.code), contains('blur'));
    final blurred = await analyzePhoto(document(2400, 3200, blur: 30));
    expect(blurred.blocking, isTrue);
    expect(blurred.upload, isEmpty, reason: 'jamais envoyée');
    expect(blurred.preview, isNotEmpty, reason: 'mais montrée');
    expect((await analyzePhoto(document(700, 900))).blocking, isTrue);
    expect(
      (await analyzePhoto(document(2400, 3200, light: 30))).blocking,
      isTrue,
    );
  });

  test('fichier illisible : refusé sans planter', () async {
    final r = await analyzePhoto(Uint8List.fromList([1, 2, 3]));
    expect(r.blocking, isTrue);
    expect(r.upload, isEmpty);
  });

  test('lecture d’un contrôle renvoyé par le serveur', () {
    final c = DischargeCheck.fromJson({
      'id': 12,
      'verdict': 'mismatch',
      'decision': 'blocked',
      'decision_verdict': 'mismatch',
      'message': 'Numéro différent',
      'signature_present': true,
      'lines': [
        {
          'delivery_id': 5,
          'number': 'mismatch',
          'amount_result': 'match',
          'payee': 'near',
          'number_read': '1234567',
        },
      ],
      'suggested_delivery_ids': [7],
    });
    expect(c.decision, Decision.blocked);
    expect(c.aiUnavailable, isFalse);
    expect(c.lineFor(5)!.number, Criterion.mismatch);
    expect(c.lineFor(5)!.payee, Criterion.near);
    expect(c.lineFor(6), isNull);
    expect(c.suggestedDeliveryIds, [7]);
    // Valeur inconnue (serveur plus récent) : prudence.
    expect(Decision.parse('nouveau'), Decision.skip);
    expect(Criterion.parse(null), Criterion.unread);
  });

  test('identité lue sur la décharge : elle préremplit la remise', () {
    final c = DischargeCheck.fromJson({
      'id': 7,
      'decision': 'confirm',
      'identity_read': {
        'seen': true,
        'usable': true,
        'number_display': 'CNI CI0012345',
        'name': 'KOUASSI Jean',
        'name_source': 'id',
        'expiry': '12/05/2030',
        'expired': false,
        'legibility': 'good',
      },
    });
    final read = c.identityRead!;
    expect(read.hasSomething, isTrue);
    expect(read.numberDisplay, 'CNI CI0012345');
    expect(read.name, 'KOUASSI Jean');
    expect(read.expired, isFalse);
    // Serveur plus ancien : pas d'identité lue, saisie à la main.
    expect(DischargeCheck.fromJson({'id': 8}).identityRead, isNull);
    // Rien de lisible : rien à proposer.
    final empty = DischargeCheck.fromJson({
      'id': 9,
      'identity_read': {'seen': false, 'usable': false, 'name': false},
    });
    expect(empty.identityRead!.hasSomething, isFalse);
  });

  test('signature du bénéficiaire : seule la signature à la main compte', () {
    DischargeCheck parse(Map<String, dynamic> j) =>
        DischargeCheck.fromJson({'id': 1, ...j});
    expect(
      parse({'signature_state': 'handwritten'}).signatureState.criterion,
      Criterion.match,
    );
    expect(
      parse({'signature_state': 'unclear'}).signatureState.criterion,
      Criterion.near,
    );
    expect(
      parse({
        'signature_state': 'copied',
        'signature_present': false,
      }).signatureState.criterion,
      Criterion.mismatch,
    );
    // Serveur plus ancien : seulement « signature_present ».
    expect(
      parse({'signature_present': true}).signatureState,
      SignatureState.handwritten,
    );
    expect(parse({}).signatureState, SignatureState.none);
  });

  test('lecture d’un chèque, champs manquants ou false (Odoo)', () {
    final d = Delivery.fromJson({
      'id': 3,
      'check_number': '0012345',
      'amount': 1500000,
      'currency': 'XOF',
      'bank': false,
      'emission_date': '2026-12-01',
      'same_beneficiary': [
        {'id': 4, 'check_number': '0012346', 'amount': 20.5},
      ],
    });
    expect(d.bank, '');
    expect(d.amount, 1500000.0);
    expect(d.emissionDate, DateTime(2026, 12, 1));
    expect(d.sameBeneficiary.single.amount, 20.5);
    expect(deliveryAmount(d), '1 500 000 F CFA');
  });

  test('cachet du fournisseur lu et brouillon de remise', () {
    final check = DischargeCheck.fromJson({
      'id': 9,
      'decision': 'confirm',
      'id_required_with_stamp': false,
      'stamp_read': {
        'state': 'applied',
        'name': 'SCA KAVOKIVA',
        'name_result': 'near',
        'proves': true,
        'seen': true,
      },
    });
    expect(check.stampRead!.proves, isTrue);
    expect(check.stampRead!.summary.$1, Criterion.match);
    expect(check.idRequiredWithStamp, isFalse);
    // Serveur d'avant le cachet : rien de lu.
    expect(DischargeCheck.fromJson({'id': 1}).stampRead, isNull);
    final other = StampRead.fromJson({
      'state': 'applied',
      'name': 'TRANSPORTS YAO',
      'name_result': 'mismatch',
      'seen': true,
    });
    expect(other.summary.$1, Criterion.mismatch);
    expect(
      StampRead.fromJson({'state': 'drawer'}).summary.$1,
      Criterion.mismatch,
    );
    // Le cachet annoncé survit au brouillon gardé sans réseau.
    final kept = RecipientInfo.fromJson(
      RecipientInfo(
        name: 'YAO Koffi',
        idNumber: '',
        phone: '',
        date: DateTime(2026, 12, 22),
        stamp: true,
      ).toJson(),
    );
    expect(kept.stamp, isTrue);
    expect(RecipientInfo.fromJson({'name': 'X'}).stamp, isFalse);
    final d = Delivery.fromJson({'id': 1, 'id_policy': 'always'});
    expect(d.idAlwaysRequired, isTrue);
    expect(Delivery.fromJson({'id': 2}).idPolicy, 'no_stamp');
  });

  test('coursiers habituels du fournisseur et coursier choisi', () {
    final d = Delivery.fromJson({
      'id': 3,
      'beneficiary': 'COOPERATIVE TEST',
      'couriers': [
        {
          'id': 7,
          'name': 'YAO Koffi',
          'phone': '07 07 07 07 07',
          'state': 'confirmed',
          'count': 4,
          'last_date': '2026-12-20',
        },
        {'id': 8, 'name': 'KONE Ali', 'state': 'to_confirm', 'phone': false},
        {
          'id': 9,
          'name': 'DIALLO Issa',
          'phone': '0505050505',
          'state': 'blocked',
          'blocked_message': 'Écarté.',
        },
      ],
      'courier_vigilance': true,
    });
    expect(d.usualCouriers.map((c) => c.id), [7, 8]);
    expect(d.blockedCouriers.single.blockedMessage, 'Écarté.');
    expect(d.courierVigilance, isTrue);
    final yao = d.usualCouriers.first;
    expect(yao.confirmed, isTrue);
    expect(yao.lastDate, DateTime(2026, 12, 20));
    expect(yao.matches('koffi yao', ''), isTrue, reason: 'ordre des mots');
    expect(
      yao.matches('Autre', '+225 0707070707'),
      isTrue,
      reason: 'téléphone',
    );
    expect(yao.matches('YAO Kouamé', ''), isFalse);
    expect(d.blockedCouriers.single.matches('X', '05 05 05 05 05'), isTrue);
    expect(
      Courier.nameKey('Éloi  N’GUESSAN'),
      Courier.nameKey('nguessan eloi'),
    );
    expect(Delivery.fromJson({'id': 4}).couriers, isEmpty);

    final info = RecipientInfo(
      name: 'YAO Koffi',
      idNumber: '',
      phone: '0707070707',
      date: DateTime(2026, 12, 22),
      stamp: true,
      courierId: 7,
    );
    final again = RecipientInfo.fromJson(info.toJson());
    expect(again.courierId, 7);
    expect(RecipientInfo.fromJson({'name': 'X'}).courierId, isNull);
  });

  test('cachet à un autre nom accepté par la destination', () {
    final strict = StampRead.fromJson({
      'state': 'applied',
      'name': 'TRANSPORTS YAO',
      'name_result': 'mismatch',
      'proves': false,
      'seen': true,
    });
    expect(strict.summary.$1, Criterion.mismatch);
    final waived = StampRead.fromJson({
      'state': 'applied',
      'name': 'TRANSPORTS YAO',
      'name_result': 'mismatch',
      'proves': true,
      'name_waived': true,
      'seen': true,
    });
    expect(waived.proves, isTrue);
    expect(waived.summary.$1, Criterion.near);
    expect(waived.summary.$2, contains('accepté'));
    final pending = StampRead.fromJson({
      'state': 'applied',
      'name': 'TRANSPORTS YAO',
      'name_result': 'mismatch',
      'proves': true,
      'name_waived': true,
      'courier_needed': true,
      'seen': true,
    });
    expect(pending.summary.$2, contains('coursier confirmé'));
  });

  test('nom du cachet proposé pour le coursier', () {
    StampRead read(String state, String name) => StampRead.fromJson({
      'state': state,
      'name': name,
      'name_result': 'match',
      'seen': true,
    });
    expect(
      read('applied', ' COOP YAKASSE ').courierNameProposal,
      'COOP YAKASSE',
    );
    expect(read('copied', 'COOP YAKASSE').courierNameProposal, isEmpty);
    expect(read('drawer', 'IVORY COCOA PRODUCTS').courierNameProposal, isEmpty);
    expect(read('applied', 'AB').courierNameProposal, isEmpty);
    expect(read('applied', '').courierNameProposal, isEmpty);
  });

  test('Version web publiée : lue dans version.json, comparée au build', () {
    final r = WebRelease.fromJson({
      'app_name': 'remise_cheques',
      'version': '1.4.1',
      'build_number': '16',
    });
    expect(r, isNotNull);
    expect(r!.version, '1.4.1');
    expect(r.isNewerThan(15), isTrue);
    expect(r.isNewerThan(16), isFalse);
    expect(r.isNewerThan(17), isFalse);
    expect(WebRelease.fromJson({'version': '1.4.1'}), isNull);
    expect(WebRelease.fromJson({'version': '', 'build_number': '16'}), isNull);
    expect(WebRelease.fromJson('pas un objet'), isNull);
    expect(WebRelease.fromJson(null), isNull);
  });
}
