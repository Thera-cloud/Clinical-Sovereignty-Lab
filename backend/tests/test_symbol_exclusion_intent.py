"""Offline checks for conversational symbol-exclusion wording."""

from app.sse.symbol_safety import detect_exclusion_intent


def test_claude_turn_eleven_halo_and_cross_are_exclusions():
    text = (
        "please don't place sacred symbols on me as though they were mine, "
        "a halo or a cross for example"
    )
    hits = dict(detect_exclusion_intent(text))
    assert hits.get("halo_deity_figure") == "excluded"
    assert hits.get("cross_crescent_star") == "excluded"


def test_plain_mention_of_a_cross_is_not_an_exclusion():
    hits = dict(detect_exclusion_intent("I walked past a cross on the hill."))
    assert "cross_crescent_star" not in hits
