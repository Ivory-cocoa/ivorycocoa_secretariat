/// Client de l'API du secrétariat (Odoo, `/api/secretariat/v1`).
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import 'config.dart';
import 'models.dart';

/// Erreur de l'API, avec un code stable (voir le contrôleur Odoo) et un
/// message en français, prêt à afficher.
class ApiException implements Exception {
  ApiException(this.code, this.message, {this.status = 0});

  final String code;
  final String message;
  final int status;

  /// Pas de réponse du serveur : réseau coupé, délai dépassé. L'envoi peut
  /// être gardé et refait plus tard.
  bool get isNetwork => code == 'NETWORK' || code == 'TIMEOUT';
  bool get isAuth => status == 401;

  @override
  String toString() => message;
}

class ApiClient {
  ApiClient({http.Client? client, String? baseUrl})
    : _client = client ?? http.Client(),
      _baseUrl = baseUrl ?? AppConfig.baseUrl;

  final http.Client _client;
  final String _baseUrl;
  String? token;

  /// Appelé quand le serveur refuse le jeton (session expirée ou révoquée).
  void Function()? onUnauthorized;

  Uri _uri(String path, [Map<String, String>? query]) {
    final uri = Uri.parse('$_baseUrl${AppConfig.apiPrefix}$path');
    return query == null ? uri : uri.replace(queryParameters: query);
  }

  Map<String, String> get _headers => {
    'Accept': 'application/json',
    if (token != null) 'Authorization': 'Bearer $token',
  };

  Future<dynamic> _send(
    Future<http.Response> Function() request, {
    Duration? timeout,
  }) async {
    http.Response response;
    try {
      response = await request().timeout(timeout ?? AppConfig.requestTimeout);
    } on TimeoutException {
      throw ApiException(
        'TIMEOUT',
        'Le serveur ne répond pas. Vérifiez la connexion et réessayez.',
      );
    } on http.ClientException {
      throw ApiException(
        'NETWORK',
        'Pas de connexion au serveur. Vérifiez le réseau.',
      );
    } catch (e) {
      // SocketException et apparentés (dart:io indisponible sur le web).
      throw ApiException(
        'NETWORK',
        'Pas de connexion au serveur. Vérifiez le réseau.',
      );
    }
    return _decode(response);
  }

  dynamic _decode(http.Response response) {
    Map<String, dynamic>? body;
    try {
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is Map<String, dynamic>) body = decoded;
    } catch (_) {
      body = null;
    }
    if (response.statusCode >= 200 &&
        response.statusCode < 300 &&
        body?['ok'] == true) {
      return body!['data'];
    }
    final error = body?['error'];
    final code = error is Map
        ? '${error['code']}'
        : 'HTTP_${response.statusCode}';
    final message = error is Map
        ? '${error['message']}'
        : 'Réponse inattendue du serveur (${response.statusCode}).';
    if (response.statusCode == 401 && token != null) {
      onUnauthorized?.call();
    }
    throw ApiException(code, message, status: response.statusCode);
  }

  Future<dynamic> get(String path, [Map<String, String>? query]) =>
      _send(() => _client.get(_uri(path, query), headers: _headers));

  Future<dynamic> post(String path, [Map<String, dynamic>? body]) => _send(
    () => _client.post(
      _uri(path),
      headers: {..._headers, 'Content-Type': 'application/json'},
      body: jsonEncode(body ?? const {}),
    ),
  );

  // ------------------------------------------------------------------
  // Connexion
  // ------------------------------------------------------------------
  Future<int> requestOtp(String login) async {
    final data = await post('/auth/request-otp', {'login': login});
    return (data is Map ? data['resend_after'] as int? : null) ?? 60;
  }

  Future<(String, AppUser)> verifyOtp(
    String login,
    String code,
    String installId,
  ) async {
    final data = await post('/auth/verify-otp', {
      'login': login,
      'otp': code,
      'install_id': installId,
      'app_version': AppConfig.version,
    });
    return (
      data['token'] as String,
      AppUser.fromJson(data['user'] as Map<String, dynamic>),
    );
  }

  Future<void> logout() async {
    try {
      await post('/auth/logout');
    } catch (_) {
      // Déconnexion locale de toute façon.
    }
  }

  // ------------------------------------------------------------------
  // Chèques
  // ------------------------------------------------------------------
  Future<Me> me() async =>
      Me.fromJson(await get('/me') as Map<String, dynamic>);

  Future<DeliveryPage> deliveries({
    String scope = 'to_deliver',
    String query = '',
    int? destinationId,
    int offset = 0,
    int limit = 40,
  }) async {
    final data = await get('/deliveries', {
      'scope': scope,
      if (query.isNotEmpty) 'q': query,
      if (destinationId != null) 'destination_id': '$destinationId',
      'offset': '$offset',
      'limit': '$limit',
    });
    return DeliveryPage.fromJson(data as Map<String, dynamic>);
  }

  Future<Delivery> delivery(int id) async =>
      Delivery.fromJson(await get('/deliveries/$id') as Map<String, dynamic>);

  Future<List<Delivery>> receive(List<int> ids) async {
    final data = await post('/deliveries/receive', {'delivery_ids': ids});
    return [
      for (final item in (data['items'] as List))
        Delivery.fromJson(item as Map<String, dynamic>),
    ];
  }

  /// Envoie les photos de la décharge ; le serveur les fait lire par l'IA et
  /// renvoie le verdict. `clientUuid` rend l'envoi rejouable sans doublon.
  Future<DischargeCheck> createCheck({
    required List<int> deliveryIds,
    required List<Uint8List> photos,
    required String clientUuid,
    String idNumber = '',
  }) async {
    final request = http.MultipartRequest('POST', _uri('/discharge-checks'))
      ..headers.addAll(_headers)
      ..fields['delivery_ids'] = deliveryIds.join(',')
      ..fields['client_uuid'] = clientUuid;
    // Pièce saisie : confrontée à celle écrite sur la décharge.
    if (idNumber.isNotEmpty) request.fields['recipient_id_number'] = idNumber;
    for (var i = 0; i < photos.length; i++) {
      request.files.add(
        http.MultipartFile.fromBytes(
          'photos',
          photos[i],
          filename: 'decharge_${i + 1}.jpg',
          contentType: _jpeg,
        ),
      );
    }
    final data = await _send(() async {
      final streamed = await _client.send(request);
      return http.Response.fromStream(streamed);
    }, timeout: AppConfig.checkTimeout);
    return DischargeCheck.fromJson(data as Map<String, dynamic>);
  }

  Future<DischargeCheck> check(
    int id,
    List<int> deliveryIds, {
    String idNumber = '',
    bool? stamp,
    String name = '',
    String phone = '',
    int? courierId,
  }) async {
    final data = await get('/discharge-checks/$id', {
      'delivery_ids': deliveryIds.join(','),
      if (idNumber.isNotEmpty) 'recipient_id_number': idNumber,
      // Cachet du fournisseur annoncé : confronté à la lecture.
      if (stamp != null) 'supplier_stamp': stamp ? '1' : '0',
      // La personne : une destination peut n'accepter un cachet à un
      // autre nom qu'avec un coursier confirmé.
      if (name.isNotEmpty) 'recipient_name': name,
      if (phone.isNotEmpty) 'recipient_phone': phone,
      if (courierId != null) 'courier_id': '$courierId',
    });
    return DischargeCheck.fromJson(data as Map<String, dynamic>);
  }

  Future<ConfirmResult> confirm({
    required int checkId,
    required List<int> deliveryIds,
    required RecipientInfo recipient,
    String reason = '',
    String note = '',
  }) async {
    final data = await post('/deliveries/confirm', {
      'check_id': checkId,
      'delivery_ids': deliveryIds,
      'delivered_date': recipient.dateIso,
      'recipient_name': recipient.name,
      'recipient_id_number': recipient.idNumber,
      'supplier_stamp': recipient.stamp,
      if (recipient.courierId != null) 'courier_id': recipient.courierId,
      'recipient_phone': recipient.phone,
      'reason': reason,
      'note': note,
    });
    return ConfirmResult.fromJson(data as Map<String, dynamic>);
  }

  /// Contenu d'une pièce jointe (décharge d'un chèque remis).
  Future<Uint8List> attachment(int id) async {
    try {
      final response = await _client
          .get(_uri('/attachments/$id'), headers: _headers)
          .timeout(AppConfig.requestTimeout);
      if (response.statusCode == 200) return response.bodyBytes;
      _decode(response);
    } on ApiException {
      rethrow;
    } catch (_) {
      throw ApiException('NETWORK', 'Impossible de charger la décharge.');
    }
    throw ApiException('NOT_FOUND', 'Décharge introuvable.');
  }
}

final _jpeg = MediaType('image', 'jpeg');
