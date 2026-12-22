"""Plain client sign-in page: both fields, one page, no challenge widget."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SIGNIN = ROOT / "mobile" / "web" / "signin.html"
MAIN = ROOT / "mobile" / "lib" / "main.dart"
CHAT = ROOT / "mobile" / "lib" / "updated_screens.dart"
INTAKE = ROOT / "mobile" / "lib" / "screens" / "onboarding_paid_screen.dart"
IMAGE = ROOT / "mobile" / "lib" / "widgets" / "thera_panel_image.dart"


def test_signin_page_keeps_both_fields_on_one_page():
    text = SIGNIN.read_text(encoding="utf-8")
    lowered = text.lower()
    assert lowered.count("<form") == 1
    assert 'autocomplete="username"' in text
    assert 'autocomplete="current-password"' in text
    assert 'type="password"' in text
    assert 'id="username"' in text
    assert 'id="password"' in text
    form = text.split("<form", 1)[1].split("</form>", 1)[0]
    assert 'id="username"' in form
    assert 'id="password"' in form
    for banned in (
        "turnstile",
        "recaptcha",
        "hcaptcha",
        "captcha",
        'name="otp"',
        'name="code"',
        "verification code",
    ):
        assert banned not in lowered
    assert '"password":' not in text
    assert "sc_html_signin" in text
    assert 'expected_role: "CLIENT"' in text


def test_client_gate_keeps_original_login_dialog():
    main = MAIN.read_text(encoding="utf-8")
    assert '"I AM A CLIENT"' in main
    assert '() => _showLoginDialog("CLIENT")' in main
    assert "signin.html" not in main
    settings = (ROOT / "mobile" / "lib" / "screens" / "settings_screen.dart").read_text(encoding="utf-8")
    assert "Link Claude" in settings
    assert "AiDependentLinkConsentScreen" in settings


def test_flutter_web_semantics_labels():
    main = MAIN.read_text(encoding="utf-8")
    assert "SemanticsBinding.instance.ensureSemantics()" in main
    chat = CHAT.read_text(encoding="utf-8")
    assert "Message to Little Nate" in chat
    assert "Send message" in chat
    assert "Theraworld legend" in chat
    intake = INTAKE.read_text(encoding="utf-8")
    assert "Your intake answer" in intake
    assert "Send intake answer" in intake
    image = IMAGE.read_text(encoding="utf-8")
    assert "Theraworld image" in image
    assert "Close Theraworld image" in image
