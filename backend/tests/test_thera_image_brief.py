"""Creation notes, View Brief image split, and Head of Household gate."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest

from app.services.thera_image_brief import (
    HouseholdViewDenied,
    compose_creation_note,
    detroit_week_start,
    format_discussion_block,
    household_view_decision,
    images_for_user_ids,
    is_head_of_household,
    load_household_ai_view,
    note_from_panel,
    profile_is_ai_dependent,
    split_panels,
)


DETROIT = ZoneInfo("America/Detroit")


def test_compose_creation_note_names_themes_landscape_and_archetype():
    note = compose_creation_note(
        themes=["being unseen", "asking for help"],
        biome_name="dark_forest",
        biome_description="Dense fog and lantern light",
        archetype="the watcher",
    )
    assert "being unseen, asking for help" in note
    assert "dark forest" in note
    assert "Dense fog" in note
    assert "the watcher" in note
    assert "clinical" not in note.lower()


def test_compose_creation_note_falls_back_when_fields_are_empty():
    note = compose_creation_note()
    assert "themes Little Nate has saved" in note
    assert "Landscape:" in note
    assert "Archetype:" in note


def test_written_note_wins_over_reconstruction():
    parsed = note_from_panel(
        {
            "biome": "open_sky",
            "character_manifest": "the guide",
            "crystal_domains_used": {
                "themes": ["grief"],
                "archetype": "the guide",
                "creation_note": "Created from conversations about grief. Landscape: open sky. Archetype: the guide.",
            },
        }
    )
    assert parsed["creation_note_source"] == "written_at_creation"
    assert parsed["creation_note"].startswith("Created from conversations about grief")


def test_missing_note_is_rebuilt_from_saved_fields():
    parsed = note_from_panel(
        {
            "biome": "river_valley",
            "character_manifest": "the keeper",
            "crystal_domains_used": {"themes": ["safety"], "domains": ["attachment"]},
        }
    )
    assert parsed["creation_note_source"] == "reconstructed"
    assert "safety" in parsed["creation_note"]
    assert "river valley" in parsed["creation_note"]
    assert "the keeper" in parsed["creation_note"]


def test_this_week_is_detroit_monday_and_recent_keeps_older_images():
    now = datetime(2026, 12, 16, 20, 0, tzinfo=DETROIT)
    assert detroit_week_start(now) == datetime(2026, 12, 14, 0, 0, tzinfo=DETROIT)
    older = {
        "panel_id": "old",
        "creation_note": "older",
        "creation_note_source": "written_at_creation",
        "_generated_dt": datetime(2026, 12, 13, 23, 0, tzinfo=DETROIT),
    }
    monday = {
        "panel_id": "new",
        "creation_note": "this week",
        "creation_note_source": "written_at_creation",
        "_generated_dt": datetime(2026, 12, 14, 0, 30, tzinfo=DETROIT),
    }
    pack = split_panels([monday, older], now=now)
    assert [p["panel_id"] for p in pack["most_recent"]] == ["new", "old"]
    assert [p["panel_id"] for p in pack["this_week"]] == ["new"]
    assert "_generated_dt" not in pack["most_recent"][0]


def test_ai_dependent_and_head_detection():
    assert profile_is_ai_dependent({"ai_dependent": True})
    assert profile_is_ai_dependent({"ai_model": "claude-fable-5"})
    assert not profile_is_ai_dependent({"ai_dependent": False, "name": "Alex"})
    assert is_head_of_household({"family_role": "Head of Household"})
    assert is_head_of_household({"family_role": "HEAD"})
    assert not is_head_of_household({"family_role": "SPOUSE"})


def test_household_gate_rejects_non_head_and_human_members():
    head = {"family_role": "HEAD"}
    spouse = {"family_role": "SPOUSE"}
    ai = {"ai_dependent": True, "ai_model": "claude-fable-5"}
    human = {"family_role": "DEPENDENT"}
    assert household_view_decision(spouse, "fam-1", ai, "fam-1") == "not_head"
    assert household_view_decision(head, "fam-1", ai, "fam-2") == "not_household"
    assert household_view_decision(head, "fam-1", human, "fam-1") == "not_ai_dependent"
    assert household_view_decision(head, "fam-1", ai, "fam-1") is None


def test_claude_packet_has_conversations_and_note_without_other_secrets():
    text = format_discussion_block(
        "Claude",
        [{"timestamp": "2026-12-16T15:00:00+00:00", "user": "I felt unseen", "ai": "Stay with that."}],
        {
            "most_recent": [
                {
                    "panel_id": "p1",
                    "generated_at": "2026-12-16T15:00:00+00:00",
                    "biome": "dark_forest",
                    "archetype": "the watcher",
                    "creation_note": "Created from conversations about being unseen.",
                    "creation_note_source": "written_at_creation",
                }
            ]
        },
        audience="claude",
    )
    assert "outside Sovereign Sanctuary" in text
    assert "I felt unseen" in text
    assert "being unseen" in text
    assert "password" not in text.lower()
    assert "stripe" not in text.lower()


class _Ctx:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *args):
        return False


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Ctx(self.conn)


@pytest.mark.asyncio
async def test_images_for_user_ids_signs_and_splits():
    now = datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc)
    conn = AsyncMock()
    conn.fetch = AsyncMock(
        return_value=[
            {
                "panel_id": "panel-1",
                "r2_url": "r2://nate-vault/panel-1.png",
                "biome": "dark_forest",
                "character_manifest": "the watcher",
                "narrative_text": "A lantern in the trees.",
                "crystal_domains_used": {
                    "themes": ["being unseen"],
                    "archetype": "the watcher",
                    "creation_note": "Created from conversations about being unseen. Landscape: dark forest. Archetype: the watcher.",
                },
                "generated_at": datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc),
                "panel_type": "journey",
            }
        ]
    )
    pack = await images_for_user_ids(conn, ["audit_client"], sign=lambda url: f"signed:{url}", now=now)
    assert pack["most_recent"][0]["r2_url"] == "signed:r2://nate-vault/panel-1.png"
    assert pack["most_recent"][0]["creation_note_source"] == "written_at_creation"
    assert pack["this_week"][0]["panel_id"] == "panel-1"
    assert "narrative_text" not in pack["most_recent"][0]


@pytest.mark.asyncio
async def test_household_view_blocks_a_spouse_before_loading_the_dependent():
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(
        return_value={
            "username": "spouse1",
            "hardware_id": "CLIENT_SPOUSE_ID",
            "role": "CLIENT",
            "family_id": "fam-1",
            "profile_data": {"family_role": "SPOUSE", "name": "Spouse"},
        }
    )
    conn.fetch = AsyncMock()
    with pytest.raises(HouseholdViewDenied) as raised:
        await load_household_ai_view(
            _Pool(conn),
            {"username": "spouse1", "hardware_id": "CLIENT_SPOUSE_ID", "role": "CLIENT"},
            "ai_child",
        )
    assert raised.value.status == 403
    conn.fetch.assert_not_called()


@pytest.mark.asyncio
async def test_household_view_returns_copy_text_for_the_head():
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(
        side_effect=[
            {
                "username": "hoh1",
                "hardware_id": "CLIENT_HOH_ID",
                "role": "CLIENT",
                "family_id": "fam-1",
                "profile_data": {"family_role": "HEAD", "name": "Head"},
            },
            {
                "username": "ai_child",
                "hardware_id": "CLIENT_AI_ID",
                "role": "CLIENT",
                "family_id": "fam-1",
                "profile_data": {
                    "ai_dependent": True,
                    "ai_model": "claude-fable-5",
                    "name": "Claude",
                    "family_role": "DEPENDENT",
                },
            },
        ]
    )
    conn.fetch = AsyncMock(
        side_effect=[
            [
                {
                    "created_at": datetime(2026, 12, 16, 15, 0, tzinfo=timezone.utc),
                    "user_text": "I felt unseen",
                    "ai_text": "Stay with that.",
                }
            ],
            [],
        ]
    )
    with patch("app.services.rls_context.set_rls_admin", return_value=None):
        body = await load_household_ai_view(
            _Pool(conn),
            {"username": "hoh1", "hardware_id": "CLIENT_HOH_ID", "role": "CLIENT"},
            "ai_child",
        )
    assert body["status"] == "ok"
    assert body["member"]["ai_model"] == "claude-fable-5"
    assert body["conversations"][0]["user"] == "I felt unseen"
    assert "outside Sovereign Sanctuary" in body["claude_discussion_text"]
    assert "password" not in body


@pytest.mark.asyncio
async def test_coach_discussion_does_not_leave_admin_access_behind():
    from app.services.rls_context import get_rls_context, set_rls_context
    from app.services.thera_image_brief import load_coach_discussion_block

    set_rls_context(username="CoachN", hardware_id="COACH_COACHN_ID", role="COACH")
    conn = AsyncMock()
    conn.fetchrow = AsyncMock(
        return_value={
            "username": "client1",
            "hardware_id": "CLIENT_1",
            "role": "CLIENT",
            "profile_data": {"name": "Client", "coach_id": "COACH_COACHN_ID"},
        }
    )
    conn.fetch = AsyncMock(side_effect=[[], []])
    with patch(
        "app.services.coach_client_messenger.coach_may_view_client",
        new=AsyncMock(return_value=False),
    ):
        text = await load_coach_discussion_block(
            _Pool(conn),
            {"username": "CoachN", "hardware_id": "COACH_COACHN_ID", "role": "COACH"},
            "client1",
            "CoachN",
        )
    assert text == ""
    assert get_rls_context()["role"] == "COACH"
    assert get_rls_context()["username"] == "CoachN"


@pytest.mark.asyncio
async def test_client_role_does_not_open_another_persons_images():
    from app.services.rls_context import get_rls_context, set_rls_context
    from app.services.thera_image_brief import load_coach_discussion_block

    set_rls_context(username="someone", hardware_id="CLIENT_X", role="CLIENT")
    with patch("app.services.rls_context.set_rls_admin") as elevated:
        text = await load_coach_discussion_block(
            _Pool(AsyncMock()),
            {"role": "CLIENT"},
            "client1",
        )
    assert text == ""
    elevated.assert_not_called()
    assert get_rls_context()["role"] == "CLIENT"
