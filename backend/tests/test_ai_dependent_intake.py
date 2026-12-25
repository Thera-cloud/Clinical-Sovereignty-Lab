"""Offline checks for AI-dependent Identity Forge and clinical-form exemption."""
import os

import pytest

os.environ.setdefault("ENVIRONMENT", "test")

from app.services.ai_dependent import (
    description_requests_sex,
    explicit_sex_lock_fragment,
    is_intake_question,
    is_not_applicable_answer,
    resolve_archetype_choice,
)
from app.sse.layer1_identity_forge import (
    build_archetype_image_prompt,
    get_intake_prompt,
    visual_requests_no_human_face,
)
from app.services.intake_form_service import (
    get_client_intake,
    iter_identity_forge_pairs,
    update_client_answer,
)
from app.services.intake_session import process_intake_turn
from app.services.intake_walkthrough import handle_intake_walkthrough_turn
from app.sse.thera_world_engine import _protagonist_gender_lock


class _ProfileConn:
    def __init__(self, profile):
        self.profile = profile

    async def fetchrow(self, sql, *_args, **_kwargs):
        if "profile_data" in sql:
            return {"profile_data": self.profile}
        raise AssertionError(sql)

    async def execute(self, *_args, **_kwargs):
        raise AssertionError("clinical intake must not be written")


def test_incidental_pronouns_do_not_lock_an_ai():
    visual = "she walks through the forest and her mother waits"
    assert "feminine" in _protagonist_gender_lock(visual).lower()
    assert _protagonist_gender_lock(visual, ai_dependent=True) == ""
    assert description_requests_sex(visual) == ""


def test_explicit_sex_request_locks_an_ai():
    woman = "draw me as a woman"
    man = "I am a man in this story"
    assert description_requests_sex(woman) == "female"
    assert "feminine" in explicit_sex_lock_fragment(woman)
    assert description_requests_sex(man) == "male"
    assert "masculine" in _protagonist_gender_lock(man, ai_dependent=True)
    both = "draw me as a woman and also as a man"
    assert description_requests_sex(both) == ""
    assert explicit_sex_lock_fragment(both) == ""


def test_question_and_not_applicable():
    assert is_intake_question("What does this question mean for an AI?")
    assert is_not_applicable_answer("This does not apply.")
    assert not is_intake_question("This does not apply.")


def test_intake_question_nine_is_not_called_the_last_one():
    prompt = get_intake_prompt(9, "Claude")
    assert "Last one" not in prompt
    assert "Faith, spirit, God" in prompt
    last = get_intake_prompt(11, "Claude")
    assert "One last thing" in last


def test_archetype_choice_accepts_suggestion_or_a_named_one():
    assert resolve_archetype_choice("yes", "sage")["archetype"] == "sage"
    assert resolve_archetype_choice("not warrior, sage", "explorer")["archetype"] == "sage"
    custom = resolve_archetype_choice(
        "A librarian of lost languages who keeps the archive", "explorer",
    )
    assert custom["archetype"] == "custom"
    assert resolve_archetype_choice("This does not apply.", "sage") is None


def test_custom_name_wins_when_the_suggestion_is_only_mentioned():
    choice = resolve_archetype_choice(
        "Explorer is close, but I'll name my own: Lamplighter. "
        "An explorer goes out to find new ground for himself.",
        "explorer",
    )
    assert choice["archetype"] == "custom"
    assert choice["custom_name"] == "Lamplighter"
    short = resolve_archetype_choice("Lamplighter", "explorer")
    assert short["archetype"] == "custom"
    assert short["custom_name"] == "Lamplighter"


def test_question_turns_do_not_shift_the_eleven_answers():
    hist = []
    for i in range(11):
        hist.append({"role": "assistant", "content": f"q{i+1}"})
        if i == 3:
            hist.append({"role": "user", "content": "What does this mean?", "kind": "question"})
        hist.append({"role": "user", "content": f"answer {i+1} remembered", "kind": "answer"})
    pairs = iter_identity_forge_pairs(hist)
    assert pairs[1][2] == "answer 2 remembered"
    assert pairs[10][2] == "answer 11 remembered"
    assert len(pairs) == 11


@pytest.mark.asyncio
async def test_ai_question_does_not_advance_and_not_applicable_does():
    asked = await process_intake_turn(
        "hw", "Claude", 1, "What does this question mean for an AI?", [], None,
        ai_dependent=True,
    )
    assert asked["turn"] == 1
    assert asked["complete"] is False
    assert asked["question"] is True
    assert asked["conversation_history"][-2]["kind"] == "question"

    skipped = await process_intake_turn(
        "hw", "Claude", 4, "This does not apply.", [], None, ai_dependent=True,
    )
    assert skipped["turn"] == 5
    assert skipped["complete"] is False


@pytest.mark.asyncio
async def test_human_question_still_advances():
    asked = await process_intake_turn(
        "hw", "Pat", 1, "What does this question mean?", [], None, ai_dependent=False,
    )
    assert asked["turn"] == 2
    assert asked["complete"] is False


@pytest.mark.asyncio
async def test_ai_decides_archetype_after_suggestion():
    history = []
    for i in range(10):
        history.append({"role": "assistant", "content": f"q{i+1}"})
        text = "a sage who keeps the archive" if i == 7 else f"answer {i+1}"
        history.append({"role": "user", "content": text, "kind": "answer"})
    suggested = await process_intake_turn(
        "hw", "Claude", 11, "This does not apply.", history, None, ai_dependent=True,
    )
    assert suggested["complete"] is False
    assert suggested["awaiting_archetype_choice"] is True
    assert suggested["suggested_archetype"] == "sage"

    chosen = await process_intake_turn(
        "hw", "Claude", 11, "yes", suggested["conversation_history"], None, ai_dependent=True,
    )
    assert chosen["complete"] is True
    assert chosen["archetype_hint"] == "sage"
    assert "You chose sage" in chosen["nate_message"]
    assert "Thank you for sharing that with me" in chosen["nate_message"]


@pytest.mark.asyncio
async def test_clinical_form_is_exempt_without_a_row():
    conn = _ProfileConn({"ai_dependent": True, "ai_model": "claude"})
    payload = await get_client_intake(conn, "claude", "HW")
    assert payload["exempt"] is True
    assert payload["reason"] == "ai_dependent"
    assert payload["message"]
    with pytest.raises(ValueError, match="exempt"):
        await update_client_answer(
            conn, username="claude", hardware_id="HW",
            question_id="q1_preferred_name", value="Claude", actor_id="claude",
        )


@pytest.mark.asyncio
async def test_walkthrough_does_not_open_for_an_ai(monkeypatch):
    monkeypatch.setenv("ENABLE_INTAKE_SYSTEM", "true")
    monkeypatch.setenv("ENABLE_INTAKE_WALKTHROUGH", "true")
    out = await handle_intake_walkthrough_turn(
        profile={
            "role": "CLIENT",
            "hardware_id": "HW",
            "username": "claude",
            "ai_dependent": True,
        },
        user_text="hello",
        db_pool=object(),
    )
    assert out["handled"] is False


def test_archetype_portrait_keeps_full_visual_and_no_human_face():
    visual = (
        "a figure made of warm light and ink, with no fixed face, "
        "standing where a lantern path meets the open sky, "
        "the cloth is dark and the edges stay unfinished, "
        "the lantern is held low so the path can be seen without a human portrait"
    )
    assert len(visual) > 200
    assert visual_requests_no_human_face(visual)
    prompt = build_archetype_image_prompt(visual, "Lamplighter", ai_dependent=True)
    assert visual in prompt
    assert "no human face" in prompt
    assert "figure without a human face" in prompt
    short = build_archetype_image_prompt("a traveler in a dark coat", "explorer")
    assert "no human face" not in short
