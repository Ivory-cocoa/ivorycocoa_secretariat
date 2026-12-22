/// Données échangées avec le serveur.
library;

import 'apk_update.dart';

String _s(dynamic v) => v == null || v == false ? '' : '$v';
int _i(dynamic v) => v is int ? v : (v is num ? v.toInt() : 0);
double _d(dynamic v) => v is num ? v.toDouble() : 0.0;
bool _b(dynamic v) => v == true;
DateTime? _date(dynamic v) =>
    v is String && v.isNotEmpty ? DateTime.tryParse(v)?.toLocal() : null;

class AppUser {
  AppUser({
    required this.id,
    required this.name,
    required this.login,
    required this.email,
    required this.isManager,
  });

  factory AppUser.fromJson(Map<String, dynamic> j) => AppUser(
    id: _i(j['id']),
    name: _s(j['name']),
    login: _s(j['login']),
    email: _s(j['email']),
    isManager: _b(j['is_manager']),
  );

  final int id;
  final String name;
  final String login;
  final String email;
  final bool isManager;

  Map<String, dynamic> toJson() => {
    'id': id,
    'name': name,
    'login': login,
    'email': email,
    'is_manager': isManager,
  };
}

class Destination {
  Destination.fromJson(Map<String, dynamic> j)
    : id = _i(j['id']),
      name = _s(j['name']),
      trackingRequired = _b(j['tracking_required']),
      aiMode = _s(j['ai_mode']),
      note = _s(j['note']),
      toDeliver = _i(j['to_deliver']),
      notReceived = _i(j['not_received']),
      overdue = _i(j['overdue']),
      critical = _i(j['critical']);

  final int id;
  final String name;
  final bool trackingRequired;
  final String aiMode;
  final String note;
  final int toDeliver;
  final int notReceived;
  final int overdue;
  final int critical;
}

class Me {
  Me.fromJson(Map<String, dynamic> j)
    : user = AppUser.fromJson(j['user'] as Map<String, dynamic>),
      company = _s(j['company']),
      destinations = [
        for (final d in (j['destinations'] as List? ?? const []))
          Destination.fromJson(d as Map<String, dynamic>),
      ],
      alertOnly = [
        for (final n in (j['alert_only'] as List? ?? const [])) _s(n),
      ],
      deliveredToday = _i(j['delivered_today']),
      toReview = _i(j['to_review']),
      aiConfigured = _b(j['ai_configured']),
      minAppVersion = _s(j['min_app_version']),
      update = ApkUpdate.fromMap(j['update']);

  final AppUser user;
  final String company;
  final List<Destination> destinations;

  /// Destinations dont la personne reçoit les relances sans en être
  /// secrétaire (vide dès qu'elle est secrétaire d'au moins une destination).
  final List<String> alertOnly;
  final int deliveredToday;
  final int toReview;
  final bool aiConfigured;
  final String minAppVersion;

  /// Dernière version publiée dans Odoo (catalogue « Applications mobiles »),
  /// ou null.
  final ApkUpdate? update;

  int get toDeliver => destinations.fold(0, (s, d) => s + d.toDeliver);
  int get overdue => destinations.fold(0, (s, d) => s + d.overdue);
  int get critical => destinations.fold(0, (s, d) => s + d.critical);
}

class Delivery {
  Delivery.fromJson(Map<String, dynamic> j)
    : id = _i(j['id']),
      name = _s(j['name']),
      checkNumber = _s(j['check_number']),
      beneficiary = _s(j['beneficiary']),
      partnerName = _s(j['partner_name']),
      amount = _d(j['amount']),
      currency = _s(j['currency']),
      currencySymbol = _s(j['currency_symbol']),
      currencyDigits = _i(j['currency_digits']),
      bank = _s(j['bank']),
      checkDate = _date(j['check_date']),
      emissionDate = _date(j['emission_date']),
      memo = _s(j['memo']),
      paymentRequestRef = _s(j['payment_request_ref']),
      destinationId = _i(j['destination_id']),
      destinationName = _s(j['destination_name']),
      trackingRequired = _b(j['tracking_required']),
      aiMode = _s(j['ai_mode']),
      idPolicy = _s(j['id_policy']).isEmpty ? 'no_stamp' : _s(j['id_policy']),
      stampNamePolicy = _s(j['stamp_name_policy']).isEmpty
          ? 'beneficiary'
          : _s(j['stamp_name_policy']),
      stampAnyCourier = _s(j['stamp_any_courier']),
      dischargeStamp = _b(j['discharge_stamp']),
      state = _s(j['state']),
      stateLabel = _s(j['state_label']),
      alertLevel = _s(j['alert_level']),
      ageDays = _i(j['age_days']),
      receivedDate = _date(j['received_date']),
      receivedBy = _s(j['received_by']),
      deliveredDate = _date(j['delivered_date']),
      deliveredBy = _s(j['delivered_by']),
      recipientName = _s(j['recipient_name']),
      recipientIdNumber = _s(j['recipient_id_number']),
      recipientPhone = _s(j['recipient_phone']),
      hasDischarge = _b(j['has_discharge']),
      dischargeIds = [
        for (final i in (j['discharge_ids'] as List? ?? const [])) _i(i),
      ],
      aiState = _s(j['discharge_ai_state']),
      aiLabel = _s(j['discharge_ai_label']),
      aiSummary = _s(j['discharge_ai_summary']),
      aiReason = _s(j['discharge_ai_reason']),
      note = _s(j['note']),
      sameBeneficiary = [
        for (final d in (j['same_beneficiary'] as List? ?? const []))
          Delivery.fromJson(d as Map<String, dynamic>),
      ],
      couriers = [
        for (final c in (j['couriers'] as List? ?? const []))
          Courier.fromJson(c as Map<String, dynamic>),
      ],
      courierVigilance = _b(j['courier_vigilance']);

  final int id;
  final String name;
  final String checkNumber;
  final String beneficiary;
  final String partnerName;
  final double amount;
  final String currency;
  final String currencySymbol;
  final int currencyDigits;
  final String bank;
  final DateTime? checkDate;
  final DateTime? emissionDate;
  final String memo;
  final String paymentRequestRef;
  final int destinationId;
  final String destinationName;
  final bool trackingRequired;
  final String aiMode;

  /// « no_stamp » : pièce d'identité exigée seulement sans cachet du
  /// fournisseur ; « always » : exigée même avec le cachet.
  final String idPolicy;

  /// « beneficiary » : le cachet doit porter le nom du bénéficiaire ;
  /// « any » : tout cachet apposé suffit, quel que soit son nom.
  final String stampNamePolicy;
  bool get stampAnyName => stampNamePolicy == 'any';

  /// « confirmed » : un cachet à un autre nom n'est accepté qu'avec un
  /// coursier confirmé du fournisseur.
  final String stampAnyCourier;
  bool get stampAnyNeedsCourier => stampAnyCourier == 'confirmed';

  /// La décharge de ce chèque remis porte le cachet du fournisseur.
  final bool dischargeStamp;
  final String state;
  final String stateLabel;
  final String alertLevel;
  final int ageDays;
  final DateTime? receivedDate;
  final String receivedBy;
  final DateTime? deliveredDate;
  final String deliveredBy;
  final String recipientName;
  final String recipientIdNumber;
  final String recipientPhone;
  final bool hasDischarge;
  final List<int> dischargeIds;
  final String aiState;
  final String aiLabel;
  final String aiSummary;
  final String aiReason;
  final String note;
  final List<Delivery> sameBeneficiary;

  /// Coursiers déjà venus pour ce fournisseur (fiche du chèque seulement) ;
  /// les écartés par le Responsable y figurent aussi.
  final List<Courier> couriers;

  /// Remis à un coursier pas encore confirmé, venu sans le cachet.
  final bool courierVigilance;

  List<Courier> get usualCouriers => couriers.where((c) => !c.blocked).toList();
  List<Courier> get blockedCouriers =>
      couriers.where((c) => c.blocked).toList();

  bool get toDeliver => state == 'to_deliver';
  bool get delivered => state == 'delivered';
  bool get received => receivedDate != null;
  bool get aiActive => aiMode != 'off';
  bool get idAlwaysRequired => idPolicy == 'always';
}

/// Personne déjà venue retirer les chèques d'un fournisseur (registre des
/// coursiers d'Odoo).
class Courier {
  Courier.fromJson(Map<String, dynamic> j)
    : id = _i(j['id']),
      name = _s(j['name']),
      phone = _s(j['phone']),
      idHint = _s(j['id_hint']),
      state = _s(j['state']),
      stateLabel = _s(j['state_label']),
      supplierSelf = _b(j['supplier_self']),
      lastDate = _date(j['last_date']),
      count = _i(j['count']),
      blockedMessage = _s(j['blocked_message']);

  final int id;
  final String name;
  final String phone;

  /// Fin du numéro de sa dernière pièce (« …2345 ») : la pièce présentée
  /// fait foi.
  final String idHint;

  /// to_confirm, confirmed, blocked.
  final String state;
  final String stateLabel;
  final bool supplierSelf;
  final DateTime? lastDate;
  final int count;
  final String blockedMessage;

  bool get blocked => state == 'blocked';
  bool get confirmed => state == 'confirmed';

  /// Même personne que le nom (et le téléphone) saisis ? Règle simple, à
  /// titre d'avertissement : le serveur décide.
  bool matches(String typedName, String typedPhone) {
    final phoneDigits = _phoneKey(typedPhone);
    if (phoneDigits.isNotEmpty && phoneDigits == _phoneKey(phone)) {
      return true;
    }
    return nameKey(typedName).isNotEmpty && nameKey(typedName) == nameKey(name);
  }

  static String nameKey(String value) {
    const accents = {
      'À': 'A',
      'Â': 'A',
      'Ä': 'A',
      'Ç': 'C',
      'É': 'E',
      'È': 'E',
      'Ê': 'E',
      'Ë': 'E',
      'Î': 'I',
      'Ï': 'I',
      'Ô': 'O',
      'Ö': 'O',
      'Ù': 'U',
      'Û': 'U',
      'Ü': 'U',
    };
    // « N’Guessan » = « NGuessan » : l'apostrophe ne sépare pas les mots.
    final upper = value
        .replaceAll(RegExp('[’\'`]'), '')
        .toUpperCase()
        .split('')
        .map((c) => accents[c] ?? c);
    final words =
        upper
            .join()
            .split(RegExp(r'[^A-Z0-9]+'))
            .where((w) => w.isNotEmpty)
            .toList()
          ..sort();
    return words.join(' ');
  }

  static String _phoneKey(String value) {
    var digits = value.replaceAll(RegExp(r'\D'), '');
    for (final prefix in ['00225', '225']) {
      if (digits.startsWith(prefix) && digits.length - prefix.length >= 8) {
        digits = digits.substring(prefix.length);
        break;
      }
    }
    if (digits.length < 8) return '';
    return digits.length > 10 ? digits.substring(digits.length - 10) : digits;
  }
}

class DeliveryPage {
  DeliveryPage.fromJson(Map<String, dynamic> j)
    : total = _i(j['total']),
      items = [
        for (final d in (j['items'] as List? ?? const []))
          Delivery.fromJson(d as Map<String, dynamic>),
      ];

  final int total;
  final List<Delivery> items;
}

/// Résultat d'un critère : numéro, montant ou bénéficiaire.
enum Criterion {
  match,
  near,
  mismatch,
  unread;

  static Criterion parse(dynamic v) => switch (v) {
    'match' => match,
    'near' => near,
    'mismatch' => mismatch,
    _ => unread,
  };
}

class CheckLine {
  CheckLine.fromJson(Map<String, dynamic> j)
    : deliveryId = _i(j['delivery_id']),
      checkNumber = _s(j['check_number']),
      amount = _d(j['amount']),
      verdict = _s(j['verdict']),
      number = Criterion.parse(j['number']),
      amountResult = Criterion.parse(j['amount_result']),
      payee = Criterion.parse(j['payee']),
      numberRead = _s(j['number_read']),
      amountRead = _s(j['amount_read']),
      payeeRead = _s(j['payee_read']),
      reasons = _s(j['reasons']);

  final int deliveryId;
  final String checkNumber;
  final double amount;
  final String verdict;
  final Criterion number;
  final Criterion amountResult;
  final Criterion payee;
  final String numberRead;
  final String amountRead;
  final String payeeRead;
  final String reasons;
}

/// Ce que la règle permet après la lecture de la photo.
enum Decision {
  /// Décharge reconnue (ou IA indisponible : contrôle refait plus tard).
  confirm,

  /// Remise possible avec une justification.
  reason,

  /// Photo à reprendre.
  retake,

  /// Refusée : pas la bonne décharge.
  blocked,

  /// Pas de contrôle (désactivé pour la destination, ou IA non configurée).
  skip;

  static Decision parse(dynamic v) => switch (v) {
    'confirm' => confirm,
    'reason' => reason,
    'retake' => retake,
    'blocked' => blocked,
    _ => skip,
  };
}

/// Signature du bénéficiaire sur la décharge. Seule une signature ajoutée à
/// la main compte : celle du tireur, reproduite par la photocopie, non.
enum SignatureState {
  handwritten(Criterion.match, 'ajoutée à la main'),
  unclear(Criterion.near, 'douteuse : vérifiez la photo'),
  copied(Criterion.mismatch, 'photocopiée, pas signée à la remise'),
  none(Criterion.mismatch, 'aucune signature de la personne');

  const SignatureState(this.criterion, this.label);

  final Criterion criterion;
  final String label;

  /// ``signature_state`` du serveur ; un serveur plus ancien ne donne que
  /// ``signature_present``.
  static SignatureState parse(dynamic state, bool present) => switch (state) {
    'handwritten' => handwritten,
    'unclear' => unclear,
    'copied' => copied,
    'none' => none,
    _ => present ? handwritten : none,
  };
}

/// Identité de la personne qui reçoit le chèque, lue par l'IA sur la
/// photocopie de sa pièce (à défaut, ce qu'elle a écrit à la main). Elle
/// préremplit la remise ; la secrétaire compare avec la pièce présentée.
class IdentityRead {
  IdentityRead.fromJson(Map<String, dynamic> j)
    : seen = _b(j['seen']),
      usable = _b(j['usable']),
      numberDisplay = _s(j['number_display']),
      name = _s(j['name']),
      nameSource = _s(j['name_source']),
      expiry = _s(j['expiry']),
      expired = _b(j['expired']),
      legibility = _s(j['legibility']);

  /// La photocopie de la pièce figure sur la décharge.
  final bool seen;

  /// Un numéro de pièce exploitable a été lu.
  final bool usable;

  /// « CNI CI0012345 » : le numéro précédé du type de pièce.
  final String numberDisplay;
  final String name;

  /// « id » : nom imprimé sur la pièce ; « written » : écrit à la main.
  final String nameSource;
  final String expiry;
  final bool expired;
  final String legibility;

  bool get hasSomething => usable || name.isNotEmpty;
}

/// Cachet du fournisseur lu sur la décharge (serveur 17.0.4.12.0).
class StampRead {
  StampRead.fromJson(Map<String, dynamic> j)
    : state = _s(j['state']).isEmpty ? 'none' : _s(j['state']),
      name = _s(j['name']),
      details = _s(j['details']),
      nameResult = Criterion.parse(j['name_result']),
      proves = _b(j['proves']),
      nameWaived = _b(j['name_waived']),
      courierNeeded = _b(j['courier_needed']),
      seen = _b(j['seen']);

  /// applied | unclear | copied | drawer (celui d'ICP) | none.
  final String state;
  final String name;
  final String details;

  /// Nom du cachet comparé au bénéficiaire.
  final Criterion nameResult;

  /// Apposé au nom du bénéficiaire : il tient lieu de pièce d'identité.
  final bool proves;
  final bool seen;

  /// Nom différent du bénéficiaire, accepté par le réglage de la
  /// destination (« quel que soit le nom du cachet »).
  final bool nameWaived;

  /// Accepté seulement si la personne est un coursier confirmé du
  /// fournisseur (pas encore vérifié : la personne n'est pas saisie).
  final bool courierNeeded;

  /// Nom à proposer pour « Nom et prénoms » quand la décharge ne porte pas
  /// le nom du coursier : celui du cachet du fournisseur, s'il a été
  /// apposé à la remise (jamais celui d'ICP ni d'un cachet photocopié).
  String get courierNameProposal {
    final n = name.trim();
    return state == 'applied' && n.length >= 3 ? n : '';
  }

  /// (critère, texte) pour la carte du contrôle.
  (Criterion, String) get summary {
    if (courierNeeded) {
      return (
        Criterion.near,
        '« $name » : autre nom, accepté avec un coursier confirmé',
      );
    }
    if (nameWaived && nameResult == Criterion.mismatch) {
      return (Criterion.near, '« $name » : autre nom, accepté ici');
    }
    if (seen && nameResult == Criterion.mismatch) {
      return (Criterion.mismatch, 'au nom d’un autre : « $name »');
    }
    return switch (state) {
      'applied' when nameResult == Criterion.unread => (
        Criterion.near,
        'apposé, nom illisible : vérifiez-le',
      ),
      'applied' => (Criterion.match, name.isEmpty ? 'apposé' : '« $name »'),
      'unclear' => (Criterion.near, 'douteux : vérifiez la décharge'),
      'copied' => (Criterion.mismatch, 'photocopié, pas apposé à la remise'),
      'drawer' => (Criterion.mismatch, 'seul celui d’ICP (sur le chèque)'),
      _ => (Criterion.mismatch, 'aucun cachet du fournisseur'),
    };
  }
}

class DischargeCheck {
  DischargeCheck.fromJson(Map<String, dynamic> j)
    : id = _i(j['id']),
      verdict = _s(j['verdict']),
      verdictLabel = _s(j['verdict_label']),
      decision = Decision.parse(j['decision']),
      decisionVerdict = _s(j['decision_verdict']),
      message = _s(j['message']),
      signaturePresent = _b(j['signature_present']),
      signatureState = SignatureState.parse(
        j['signature_state'],
        _b(j['signature_present']),
      ),
      receiptMentionRead = _s(j['receipt_mention_read']),
      recipientNameRead = _s(j['recipient_name_read']),
      identityRead = j['identity_read'] is Map<String, dynamic>
          ? IdentityRead.fromJson(j['identity_read'] as Map<String, dynamic>)
          : null,
      stampRead = j['stamp_read'] is Map<String, dynamic>
          ? StampRead.fromJson(j['stamp_read'] as Map<String, dynamic>)
          : null,
      idRequiredWithStamp = _b(j['id_required_with_stamp']),
      error = _s(j['error']),
      durationS = _d(j['duration_s']),
      lines = [
        for (final l in (j['lines'] as List? ?? const []))
          CheckLine.fromJson(l as Map<String, dynamic>),
      ],
      suggestedDeliveryIds = [
        for (final i in (j['suggested_delivery_ids'] as List? ?? const []))
          _i(i),
      ];

  final int id;
  final String verdict;
  final String verdictLabel;
  final Decision decision;
  final String decisionVerdict;
  final String message;
  final bool signaturePresent;
  final SignatureState signatureState;
  final String receiptMentionRead;
  final String recipientNameRead;

  /// null avec un serveur d'avant 17.0.4.8.0 : saisie à la main.
  final IdentityRead? identityRead;

  /// null avec un serveur d'avant 17.0.4.12.0 : pas de cachet lu.
  final StampRead? stampRead;

  /// La destination exige la pièce même avec le cachet.
  final bool idRequiredWithStamp;
  final String error;
  final double durationS;
  final List<CheckLine> lines;
  final List<int> suggestedDeliveryIds;

  bool get aiUnavailable => decisionVerdict == 'unavailable';

  CheckLine? lineFor(int deliveryId) {
    for (final l in lines) {
      if (l.deliveryId == deliveryId) return l;
    }
    return null;
  }
}

class ConfirmResult {
  ConfirmResult.fromJson(Map<String, dynamic> j)
    : items = [
        for (final d in (j['items'] as List? ?? const []))
          Delivery.fromJson(d as Map<String, dynamic>),
      ],
      state = _s(j['state']),
      repeated = _b(j['repeated']);

  final List<Delivery> items;

  /// État du contrôle : ok, review, pending, none.
  final String state;
  final bool repeated;
}

/// Ce que la secrétaire saisit sur la personne qui reçoit le chèque.
class RecipientInfo {
  RecipientInfo({
    required this.name,
    required this.idNumber,
    required this.phone,
    required this.date,
    this.stamp = false,
    this.courierId,
  });

  factory RecipientInfo.fromJson(Map<String, dynamic> j) => RecipientInfo(
    name: _s(j['name']),
    idNumber: _s(j['id_number']),
    stamp: _b(j['stamp']),
    courierId: j['courier_id'] == null ? null : _i(j['courier_id']),
    phone: _s(j['phone']),
    date: DateTime.tryParse(_s(j['date'])) ?? DateTime.now(),
  );

  final String name;
  final String idNumber;
  final String phone;
  final DateTime date;

  /// La décharge porte le cachet du fournisseur.
  final bool stamp;

  /// Coursier choisi parmi les coursiers habituels du fournisseur.
  final int? courierId;

  String get dateIso =>
      '${date.year.toString().padLeft(4, '0')}-'
      '${date.month.toString().padLeft(2, '0')}-'
      '${date.day.toString().padLeft(2, '0')}';

  Map<String, dynamic> toJson() => {
    'name': name,
    'id_number': idNumber,
    'stamp': stamp,
    'courier_id': courierId,
    'phone': phone,
    'date': dateIso,
  };
}
