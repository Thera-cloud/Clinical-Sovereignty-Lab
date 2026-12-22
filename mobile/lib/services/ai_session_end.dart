import 'dart:convert';

import 'package:http/http.dart' as http;

/// Ends the open Little Nate chat when this client is an AI dependent.
/// A quiet period on the server ends the same chat if this call never lands.
void endLittleNateChatIfAiDependent({
  required String apiBase,
  Map<String, dynamic>? profile,
}) {
  try {
    if (!_isAiDependent(profile)) return;
    final token = (profile?['token'] ?? '').toString();
    if (token.isEmpty || apiBase.isEmpty) return;
    final username =
        (profile?['username'] ?? profile?['hardware_id'] ?? '').toString();
    http
        .post(
          Uri.parse('$apiBase/api/ai-session-monitor/end'),
          headers: {
            'Authorization': 'Bearer $token',
            'Content-Type': 'application/json',
          },
          body: jsonEncode({'username': username}),
        )
        .timeout(const Duration(seconds: 5))
        .then((_) {}, onError: (_) {});
  } catch (_) {}
}

bool _isAiDependent(Map<String, dynamic>? profile) {
  if (profile == null) return false;
  if (_truthy(profile['ai_dependent'])) return true;
  final raw = profile['profile_data'];
  if (raw is Map && _truthy(raw['ai_dependent'])) return true;
  if (raw is String && raw.isNotEmpty) {
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map && _truthy(decoded['ai_dependent'])) return true;
    } catch (_) {}
  }
  return false;
}

bool _truthy(Object? value) {
  if (value == true) return true;
  final text = (value ?? '').toString().toLowerCase();
  return text == 'true' || text == '1' || text == 'yes';
}
