import 'dart:async';
import 'dart:convert';

import 'package:web_socket_channel/web_socket_channel.dart';

import '../config/app_config.dart';
import 'ai_dependent_portal.dart';

/// Head of Household linking for a free AI dependent (Claude first).
/// Eligibility matches the server create gate. No household username is hardcoded.
class AiDependentLink {
  static const consentVersion = 'v13.1_2026';
  static const model = 'claude';
  static const displayName = 'Claude';

  static const _headRoles = {'HEAD', 'HOH', 'HEAD_OF_HOUSEHOLD'};
  static const _memberRoles = {
    'SPOUSE',
    'PARTNER',
    'DEPENDENT',
    'CHILD',
    'MEMBER',
  };
  static const _sovereignPlans = {
    'TOP_TIER',
    'SOVEREIGN_CIRCLE',
    'SOVEREIGN',
    'TOP',
  };

  /// True only for a signed-in Sovereign Circle Head of Household.
  static bool canOpen(Map<String, dynamic>? profile) {
    if (profile == null) return false;
    if (AiDependentPortal.isAiDependent(profile)) return false;
    final role = _field(profile, 'role').toUpperCase();
    if (role != 'CLIENT') return false;
    if (!_isHead(profile)) return false;
    return _isSovereignCircle(profile);
  }

  static String blockedReason(Map<String, dynamic>? profile) {
    if (profile == null || _field(profile, 'token').isEmpty) {
      return 'Sign in as a Sovereign Circle Head of Household to link Claude.';
    }
    if (AiDependentPortal.isAiDependent(profile)) {
      return 'An AI dependent cannot link another AI dependent.';
    }
    final role = _field(profile, 'role').toUpperCase();
    if (role != 'CLIENT') {
      return 'Only a client Head of Household can link Claude.';
    }
    if (!_isHead(profile)) {
      return 'Only the Head of Household can link Claude. Spouses and dependents cannot.';
    }
    if (!_isSovereignCircle(profile)) {
      return 'Linking Claude is available on Sovereign Circle only.';
    }
    return '';
  }

  static bool householdHasActiveLink(List<Map<String, dynamic>> members) {
    for (final member in members) {
      if (AiDependentPortal.isAiDependent(member)) return true;
    }
    return false;
  }

  static Map<String, dynamic>? linkedMember(List<Map<String, dynamic>> members) {
    for (final member in members) {
      if (AiDependentPortal.isAiDependent(member)) {
        return member;
      }
    }
    return null;
  }

  static Map<String, dynamic> createPayload({required bool consentAccepted}) {
    return {
      'type': 'create_ai_dependent',
      'ai_model': model,
      'consent_accepted': consentAccepted,
      'consent_version': consentVersion,
    };
  }

  static Map<String, dynamic> revealPayload(String currentPassword) {
    return {
      'type': 'reveal_ai_dependent_credential',
      'ai_model': model,
      'current_password': currentPassword,
    };
  }

  static Map<String, dynamic> cancelPayload() {
    return {
      'type': 'cancel_ai_dependent',
      'ai_model': model,
    };
  }

  /// Create is allowed only after the Head of Household accepts consent.
  static bool canSendCreate({
    required Map<String, dynamic>? profile,
    required bool consentAccepted,
  }) {
    return canOpen(profile) && consentAccepted;
  }

  static bool _isHead(Map<String, dynamic> profile) {
    final familyRole = _field(profile, 'family_role')
        .toUpperCase()
        .replaceAll(' ', '_')
        .replaceAll('-', '_');
    if (_memberRoles.contains(familyRole)) return false;
    if (familyRole.isNotEmpty && !_headRoles.contains(familyRole)) return false;
    if (familyRole.isEmpty &&
        (_field(profile, 'head_of_household_id').isNotEmpty ||
            _field(profile, 'guardian_id').isNotEmpty)) {
      return false;
    }
    return true;
  }

  static bool _isSovereignCircle(Map<String, dynamic> profile) {
    final plan = _field(profile, 'subscription_plan').isNotEmpty
        ? _field(profile, 'subscription_plan')
        : _field(profile, 'tier');
    final upper = plan.toUpperCase();
    if (_sovereignPlans.contains(upper)) return true;
    return upper.contains('SOVEREIGN') || upper.contains('TOP_TIER');
  }

  static String _field(Map<String, dynamic> profile, String key) {
    final direct = profile[key];
    if (direct != null && direct.toString().trim().isNotEmpty) {
      return direct.toString().trim();
    }
    final nested = profile['profile_data'];
    if (nested is Map && nested[key] != null) {
      return nested[key].toString().trim();
    }
    return '';
  }
}

typedef AiDependentWsSender = Future<Map<String, dynamic>> Function(
  Map<String, dynamic> request,
);

/// Short-lived authenticated WebSocket request for AI-dependent link actions.
Future<Map<String, dynamic>> sendAiDependentWs({
  required String token,
  required String hardwareId,
  required Map<String, dynamic> request,
  required Set<String> expectedTypes,
  Duration timeout = const Duration(seconds: 30),
}) async {
  if (token.isEmpty) {
    throw Exception('Not authenticated');
  }

  WebSocketChannel? socket;
  StreamSubscription? sub;
  final completer = Completer<Map<String, dynamic>>();

  try {
    socket = WebSocketChannel.connect(Uri.parse(AppConfig.wsUrl));
    sub = socket.stream.listen((raw) {
      if (completer.isCompleted) return;
      try {
        final data = jsonDecode(raw as String) as Map<String, dynamic>;
        final type = (data['type'] ?? '').toString();
        if (type == 'connected') {
          socket?.sink.add(jsonEncode({
            'type': 'auth',
            'token': token,
            'hardware_id': hardwareId,
          }));
        } else if (type == 'auth_success' || type == 'login_success') {
          socket?.sink.add(jsonEncode(request));
        } else if (type == 'auth_failed') {
          completer.completeError(Exception('Authentication failed'));
        } else if (expectedTypes.contains(type) || type == 'error') {
          completer.complete(data);
        }
      } catch (_) {}
    }, onError: (e) {
      if (!completer.isCompleted) {
        completer.completeError(Exception('Connection error'));
      }
    }, onDone: () {
      if (!completer.isCompleted) {
        completer.completeError(Exception('Connection closed before response'));
      }
    });

    return await completer.future.timeout(timeout, onTimeout: () {
      throw TimeoutException('Request timed out');
    });
  } finally {
    await sub?.cancel();
    try {
      await socket?.sink.close();
    } catch (_) {}
  }
}
