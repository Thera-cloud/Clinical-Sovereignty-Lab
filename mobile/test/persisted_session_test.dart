import 'package:flutter_test/flutter_test.dart';
import 'package:little_nate/services/persisted_session.dart';

void main() {
  test('lobby open does not restore a stored client session', () {
    expect(shouldRestoreClientSessionOnLobbyOpen(), isFalse);
  });

  test('decodes a CLIENT session with the stored token', () {
    final restored = decodePersistedClientSession(
      token: 'tok_abc',
      username: 'claude',
      profileRaw:
          '{"role":"CLIENT","name":"Claude Buddy","hardware_id":"CHILD_CLAUDE_ID"}',
    );
    expect(restored, isNotNull);
    expect(restored!['username'], 'claude');
    expect(restored['token'], 'tok_abc');
    final profile = restored['profile'] as Map<String, dynamic>;
    expect(profile['token'], 'tok_abc');
    expect(profile['name'], 'Claude Buddy');
    expect(profile['hardware_id'], 'CHILD_CLAUDE_ID');
  });

  test('does not restore on the coach portal', () {
    expect(
      decodePersistedClientSession(
        token: 'tok_abc',
        username: 'claude',
        profileRaw: '{"role":"CLIENT","hardware_id":"CHILD_CLAUDE_ID"}',
        portalMode: 'COACH',
      ),
      isNull,
    );
  });

  test('does not restore a coach session', () {
    expect(
      decodePersistedClientSession(
        token: 'tok_abc',
        username: 'CoachN',
        profileRaw: '{"role":"COACH","hardware_id":"COACH_COACHN_ID"}',
      ),
      isNull,
    );
  });

  test('does not restore when the token is missing', () {
    expect(
      decodePersistedClientSession(
        token: '',
        username: 'claude',
        profileRaw: '{"role":"CLIENT"}',
      ),
      isNull,
    );
  });
}
