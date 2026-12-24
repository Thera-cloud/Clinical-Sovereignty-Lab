"""Main chat send unfocus and 4001 session-replace reconnect skip."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CHAT = (REPO / "mobile/lib/updated_screens.dart").read_text()
MAIN = (REPO / "mobile/lib/main.dart").read_text()
DAILY = (REPO / "mobile/lib/screens/daily_reconnect_screen.dart").read_text()


def test_send_unfocuses_composer_and_draft_listener_skips_full_rebuild():
    send = CHAT.split("Future<void> _sendMessage() async {", 1)[1].split(
        "void _scrollToBottom", 1
    )[0]
    assert "FocusManager.instance.primaryFocus?.unfocus();" in send
    draft = CHAT.split("void _onDraftChanged() {", 1)[1].split(
        "void _dbgLog", 1
    )[0]
    assert "setState" not in draft
    assert "ValueListenableBuilder<TextEditingValue>" in CHAT


def test_neural_link_banner_once_per_chat_open():
    assert CHAT.count('_addSystemMsg("Neural Link Established.")') == 1
    assert "void _announceNeuralLink()" in CHAT
    assert CHAT.count("_announceNeuralLink();") >= 2
    assert MAIN.count('_addSystemMsg("Neural Link Established.")') == 1
    assert "void _announceNeuralLink()" in MAIN


def test_hub_records_4001_and_chat_skips_reconnect():
    assert "lastCloseCode = ch.closeCode;" in MAIN
    assert "session_replaced_by_new_login" in MAIN
    assert "static bool get replacedByNewLogin" in MAIN
    assert "if (ClientWsHub.replacedByNewLogin) return;" in CHAT
    assert 'Signed in elsewhere' in CHAT
    assert "if (_ClientWsHub.replacedByNewLogin) return;" in MAIN
    assert "ClientWsHub.replacedByNewLogin" in DAILY
    assert "if (ClientWsHub.replacedByNewLogin) return;" in DAILY
