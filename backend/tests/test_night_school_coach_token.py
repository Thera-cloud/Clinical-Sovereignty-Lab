"""Coach Settings must keep the login token so Night School can authorize.

Flutter is not required: these checks read the Dart sources and simulate the
profile-refresh merge that previously dropped the Bearer token.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = (ROOT / "mobile/lib/screens/settings_screen.dart").read_text()
NIGHT_SCHOOL = (ROOT / "mobile/lib/screens/night_school_screen.dart").read_text()
AI_MODES = (ROOT / "mobile/lib/screens/ai_modes_screen.dart").read_text()


def _keep_session_token(current_profile, widget_profile, refreshed_profile):
    """Mirror CoachSettingsScreen._applyRefreshedProfile token retention."""
    session = str(
        (current_profile or {}).get("token")
        or (widget_profile or {}).get("token")
        or ""
    ).strip()
    merged = dict(refreshed_profile or {})
    if session:
        merged["token"] = session
    return merged


def _night_school_auth_headers(profile):
    """Mirror NightSchoolScreen._authHeaders without logging the token."""
    token = str((profile or {}).get("token") or "").strip()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def test_refresh_keeps_login_token_when_bridge_profile_omits_it():
    login_profile = {"username": "CoachN", "role": "COACH", "token": "session-login"}
    refreshed = {"username": "CoachN", "role": "COACH", "email": "coach@example.test"}
    merged = _keep_session_token(login_profile, login_profile, refreshed)
    assert merged["token"] == "session-login"
    assert merged["email"] == "coach@example.test"
    headers = _night_school_auth_headers(merged)
    assert headers["Authorization"].startswith("Bearer ")
    assert "Authorization" in _night_school_auth_headers(merged)


def test_refresh_without_login_token_does_not_invent_authorization():
    merged = _keep_session_token({"username": "CoachN"}, {}, {"username": "CoachN"})
    assert "token" not in merged
    assert "Authorization" not in _night_school_auth_headers(merged)


def test_coach_settings_reattaches_session_token_after_profile_refresh():
    apply_fn = SETTINGS.split("void _applyRefreshedProfile", 1)[1].split(
        "void _setupHierarchyListener", 1
    )[0]
    assert "_coachSessionToken()" in apply_fn
    assert "_profile['token'] = sessionToken" in apply_fn
    assert "NightSchoolScreen(profile: _profileWithSessionToken())" in SETTINGS
    assert "AIModesSelectorScreen(sessionId: 'coach_session', profile: _profileWithSessionToken())" in SETTINGS
    assert "authToken: _coachSessionToken()" in SETTINGS


def test_night_school_sends_bearer_on_stats_wisdom_and_versions():
    assert "if (_sessionToken.isNotEmpty) 'Authorization': 'Bearer $_sessionToken'" in NIGHT_SCHOOL
    for path in (
        "/api/night-school/stats",
        "/api/night-school/wisdom",
        "/api/night-school/versions",
    ):
        assert path in NIGHT_SCHOOL
    stats = NIGHT_SCHOOL.split("Future<void> _loadStats()", 1)[1].split(
        "Future<void>", 1
    )[0]
    wisdom = NIGHT_SCHOOL.split("Future<void> _loadWisdomEntries()", 1)[1].split(
        "Future<void>", 1
    )[0]
    versions = NIGHT_SCHOOL.split("Future<void> _loadVersions()", 1)[1].split(
        "Future<void>", 1
    )[0]
    assert "headers: _authHeaders" in stats
    assert "headers: _authHeaders" in wisdom
    assert "headers: _authHeaders" in versions


def test_ai_modes_sends_trimmed_profile_token():
    assert "(widget.profile?['token'] ?? '').toString().trim()" in AI_MODES
    assert "if (token.isNotEmpty) 'Authorization': 'Bearer $token'" in AI_MODES
