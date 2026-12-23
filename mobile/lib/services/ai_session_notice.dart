import 'dart:convert';

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:http/http.dart' as http;

/// Notice token from a Coach Command email link.
/// Query and hash forms both count, matching the other coach deep links.
String readAiNoticeToken() {
  if (!kIsWeb) return '';
  try {
    final uri = Uri.base;
    final direct = (uri.queryParameters['ai_notice'] ?? '').trim();
    if (direct.isNotEmpty) return direct;
    final frag = uri.fragment;
    if (frag.isEmpty) return '';
    final params =
        Uri(query: frag.replaceFirst(RegExp(r'^[/?]+'), '')).queryParameters;
    return (params['ai_notice'] ?? '').trim();
  } catch (_) {
    return '';
  }
}

/// Opens the signed notice after Coach Command has already signed in.
Future<Map<String, dynamic>?> fetchCoachAiNotice({
  required String apiBase,
  required String authToken,
  required String noticeToken,
}) async {
  if (apiBase.isEmpty || authToken.isEmpty || noticeToken.isEmpty) return null;
  final uri = Uri.parse('$apiBase/api/ai-session-monitor/coach/notice').replace(
    queryParameters: {'token': noticeToken},
  );
  final resp = await http.get(
    uri,
    headers: {'Authorization': 'Bearer $authToken'},
  ).timeout(const Duration(seconds: 12));
  if (resp.statusCode != 200) return null;
  final decoded = jsonDecode(resp.body);
  if (decoded is! Map) return null;
  return Map<String, dynamic>.from(decoded);
}
