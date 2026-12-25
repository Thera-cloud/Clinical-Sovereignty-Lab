import 'dart:convert';

/// Opening the client portal uses the normal login process.
/// A stored CLIENT session is not applied when the lobby loads.
bool shouldRestoreClientSessionOnLobbyOpen() => false;

/// Decode a stored client session. Lobby open does not apply this result.
/// Returns null when the token, username, profile, or CLIENT role is missing.
Map<String, dynamic>? decodePersistedClientSession({
  String? token,
  String? username,
  String? profileRaw,
  String? portalMode,
}) {
  if (portalMode == 'COACH') return null;
  final tok = (token ?? '').trim();
  final user = (username ?? '').trim();
  final raw = (profileRaw ?? '').trim();
  if (tok.isEmpty || user.isEmpty || raw.isEmpty) return null;
  try {
    final value = jsonDecode(raw);
    if (value is! Map) return null;
    final decoded = Map<String, dynamic>.from(value);
    final role = (decoded['role'] ?? 'CLIENT').toString().toUpperCase();
    if (role != 'CLIENT') return null;
    decoded.remove('password');
    decoded.remove('credentials');
    decoded['token'] = tok;
    if ((decoded['username'] ?? '').toString().trim().isEmpty) {
      decoded['username'] = user;
    }
    return {
      'username': user,
      'token': tok,
      'profile': decoded,
    };
  } catch (_) {
    return null;
  }
}
