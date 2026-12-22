import 'dart:convert';
import 'dart:html' as html;

const _kHtmlSignInKey = 'sc_html_signin';

/// Read the plain-page sign-in handoff once, then delete it.
/// The password is never part of this payload.
Map<String, dynamic>? takeHtmlSignInHandoff() {
  final raw = html.window.sessionStorage[_kHtmlSignInKey];
  html.window.sessionStorage.remove(_kHtmlSignInKey);
  if (raw == null || raw.isEmpty) return null;
  try {
    final decoded = jsonDecode(raw);
    if (decoded is! Map) return null;
    final map = Map<String, dynamic>.from(decoded);
    map.remove('password');
    map.remove('credentials');
    final profile = map['profile'];
    if (profile is Map) {
      final cleaned = Map<String, dynamic>.from(profile);
      cleaned.remove('password');
      cleaned.remove('credentials');
      map['profile'] = cleaned;
    }
    return map;
  } catch (_) {
    return null;
  }
}
