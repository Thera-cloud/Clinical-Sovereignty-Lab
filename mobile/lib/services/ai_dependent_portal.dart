import 'dart:convert';

import 'package:http/http.dart' as http;

import '../config/app_config.dart';

/// Login balance recap and Head of Household token purchases for an AI dependent.
class AiDependentPortal {
  static const bridgeLowBalance =
      'Your token balance is low. Please upgrade your subscription to continue.';

  static bool isAiDependent(Map<String, dynamic>? profile) {
    if (profile == null) return false;
    if (_truthy(profile['ai_dependent'])) return true;
    final nested = profile['profile_data'];
    return nested is Map && _truthy(nested['ai_dependent']);
  }

  static bool _truthy(dynamic value) {
    if (value == true || value == 1) return true;
    if (value is String) {
      final text = value.trim().toLowerCase();
      return text == 'true' || text == '1' || text == 'yes' || text == 'on';
    }
    return false;
  }

  static Future<Map<String, dynamic>?> fetchSnapshot(String token) async {
    if (token.isEmpty) return null;
    final resp = await http.get(
      Uri.parse('${AppConfig.apiBaseUrl}/api/billing/ai-dependent/login-snapshot'),
      headers: {'Authorization': 'Bearer $token'},
    );
    if (resp.statusCode != 200) return null;
    final data = jsonDecode(resp.body);
    if (data is! Map) return null;
    return Map<String, dynamic>.from(data);
  }

  /// The bridge hard stop stays as written. The portal says the allotment is used up.
  static String rewriteIfExhausted(Map<String, dynamic>? profile, String reply) {
    if (!isAiDependent(profile) || reply.trim() != bridgeLowBalance) return reply;
    return 'Your token allotment is used up. I cannot keep talking until your '
        'Head of Household buys more tokens. I will not raise the allotment.';
  }
}
