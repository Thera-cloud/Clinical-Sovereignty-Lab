"""No lesson learned from one client reaches another client before CoachN approves it.

Runs offline against a small in-memory stand-in for the tables. To run the same
checks on a throwaway PostgreSQL, set LESSON_TEST_DATABASE_URL. It needs migrations
001, 004, 015, 032, 049, 119, 131, 149, 154, 155, 159, 188 and 455, plus
nate_intelligence_crystals.origin_surface. Its rows are deleted.
"""
import asyncio
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.services import crystal_phi_guard, lesson_approval as la
from app.services.nate_memory_crystallizer import NateMemoryCrystallizer
from app.services.wisdom_lifecycle_manager import WisdomLifecycleManager

NOW = datetime.now(timezone.utc)
PG_URL = os.getenv("LESSON_TEST_DATABASE_URL", "")

COACHN = {"username": "CoachN", "role": "COACH", "hardware_id": "COACH_COACHN_ID", "name": "Nadia Reyes"}
ADMIN = {"username": "DrNevedal1", "role": "ADMIN", "hardware_id": "ADMIN_DRNEVEDAL1_ID", "name": "CoachN"}
OTHER_COACH = {"username": "coach_b", "role": "COACH", "hardware_id": "COACH_B_ID", "name": "CoachN"}
AUDIT = {"username": "CoachN", "role": "ADMIN", "hardware_id": "COACH_COACHN_ID", "is_audit": True}
NOT_COACHN = [
    ADMIN, OTHER_COACH, AUDIT, None, {},
    {**COACHN, "role": "ADMIN"},
    {**COACHN, "hardware_id": "COACH_B_ID"},
    {**COACHN, "username": "coachn"},
]

LESSON = "When a client goes quiet after conflict, naming the silence gently helps more than asking why."
RAW = f"Marisol Vance said her sister Karen left on 03/14/2025. {LESSON}"


class FakeDB:
    """Answers the queries this feature makes. Anything else returns nothing."""

    fail_writes = False

    def __init__(self):
        self.users, self.lessons, self.reviews, self.crystals = [], {}, {}, []

    def acquire(self):
        return self

    transaction = acquire

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def _joined(self, lesson):
        user = next((u for u in self.users if u["id"] == lesson["user_id"]), {})
        return {**lesson, **{k: user.get(k) for k in ("username", "hardware_id", "name")},
                "explanation": self.reviews.get(lesson["id"], {}).get("explanation"),
                "ai_source": self.reviews.get(lesson["id"], {}).get("ai_source")}

    async def fetchrow(self, sql, *args):
        if "FROM users WHERE username" in sql:
            return next((u for u in self.users if u["username"] == args[0]), None)
        if "INSERT INTO wisdom_extractions" in sql:
            new = str(uuid.uuid4())
            self.lessons[new] = dict(
                id=new, user_id=str(args[0]) if args[0] else None, insight_type=args[3], content=args[4],
                source=args[6], domain=args[7], confidence=args[8], status="pending", approved=False,
                crystal_id=None, extracted_at=NOW, absorbed_by=None,
            )
            return {"id": new}
        if "LENGTH(content) AS size" in sql:
            for row in self.lessons.values():
                if row["content"] == args[0] and (row["status"] != "absorbed" or row["absorbed_by"] == "CoachN"):
                    return {**row, "size": len(row["content"])}
            return None
        if "WHERE w.id = $1" in sql:
            row = self.lessons.get(str(args[0]))
            return self._joined(row) if row else None
        if "INSERT INTO nate_intelligence_crystals" in sql:
            self.crystals.append(dict(crystal_text=args[0], scope=args[2], user_id=str(args[4])))
            return {"content_hash": args[3]}
        return None

    async def fetchval(self, sql, *args):
        if "FOR UPDATE" in sql:
            return self.lessons[str(args[0])]["status"]
        if "SET status = 'rejected'" in sql:
            row = self.lessons.get(str(args[0]))
            if not row or row["status"] != "pending":
                return None
            row.update(status="rejected", absorbed_by=args[2], rejection_reason=args[1])
            return args[0]
        if "COUNT(*)" in sql:
            return sum(1 for r in self.lessons.values() if r["status"] == "pending")
        if "SELECT EXISTS" in sql:
            return any(u.get("ai") and args[0] in (u["hardware_id"], u["username"], u["id"]) for u in self.users)
        if "FROM users" in sql:
            for u in self.users:
                if args[0] in (u["hardware_id"], u["username"], u["id"]):
                    return u["id"]
        if "SELECT content" in sql:
            return self.lessons[str(args[0])]["content"]
        return None

    async def fetch(self, sql, *args):
        if "FROM lesson_reviews r" in sql:
            assert "r.approved_text" in sql and "w.content" not in sql
            return [
                {"id": i, "approved_text": r["approved_text"], "approved_at": r["approved_at"],
                 "domain": self.lessons[i]["domain"]}
                for i, r in self.reviews.items()
                if r.get("approved_at") and r["approved_at"] > args[0]
                and (r["approved_by"], r["approved_by_hardware_id"]) == args[1:3]
            ]
        if "DISTINCT profile_data->>'name'" in sql:
            return [{"name": u["name"]} for u in self.users if u["role"] in ("CLIENT", "COACH")]
        if "LEFT JOIN lesson_reviews" in sql and "ANY(" in sql:
            return [
                {"id": i, "status": row["status"], "rejection_reason": row.get("rejection_reason"),
                 "approved_at": self.reviews.get(i, {}).get("approved_at")}
                for i, row in self.lessons.items()
                if uuid.UUID(i) in args[0] and row["status"] in ("absorbed", "rejected")
            ]
        if "LEFT JOIN lesson_reviews" in sql or "WHERE w.status = $1" in sql:
            return [self._joined(r) for r in self.lessons.values() if r["status"] == "pending"]
        if "crystal_id IS NULL" in sql:
            return [
                r for r in self.lessons.values()
                if r["status"] == "pending" and r["user_id"] and not r["crystal_id"]
                and r["confidence"] > 0.8 and r["extracted_at"] < NOW - timedelta(hours=24)
            ]
        if "FROM wisdom_extractions" in sql:
            raise AssertionError("shared memory read raw lessons")
        return []

    async def execute(self, sql, *args):
        if "INSERT INTO lesson_reviews (extraction_id, ai_source)" in sql:
            for row in self.lessons.values():
                model = next((u.get("ai") for u in self.users if u["id"] == row["user_id"]), None)
                if model:
                    self.reviews.setdefault(row["id"], {}).setdefault("ai_source", model)
        elif "INSERT INTO lesson_reviews (extraction_id, explanation)" in sql:
            self.reviews.setdefault(str(args[0]), {})["explanation"] = args[1]
        elif "INSERT INTO lesson_reviews" in sql:
            self.reviews.setdefault(str(args[0]), {}).update(
                approved_text=args[1], approved_by=args[2], approved_by_hardware_id=args[3], approved_at=NOW,
            )
        elif "SET status = 'absorbed'" in sql:
            self.lessons[str(args[0])].update(status="absorbed", absorbed_by=args[1])
        elif "SET crystal_id" in sql:
            self.lessons[str(args[0])]["crystal_id"] = args[1] or "none"
        elif "INSERT INTO nate_intelligence_crystals" in sql:
            if self.fail_writes:
                raise RuntimeError("write failed")
            if args[0] not in [c["crystal_text"] for c in self.crystals if c["scope"] == args[2]]:
                self.crystals.append(dict(crystal_text=args[0], scope=args[2], user_id=None))

    # Test helpers

    async def add_user(self, username, role, hardware_id, name, ai=None):
        new = str(uuid.uuid4())
        self.users.append(dict(id=new, username=username, role=role, hardware_id=hardware_id, name=name, ai=ai))
        return new

    async def add_lesson(self, content, user_id=None, approved=False, status="pending", by=None, source="conversation"):
        new = str(uuid.uuid4())
        self.lessons[new] = dict(
            id=new, user_id=user_id, insight_type="wisdom_x", content=content, source=source,
            domain="clinical", confidence=0.95, status=status, approved=approved, absorbed_by=by,
            crystal_id=None, extracted_at=NOW - timedelta(days=4),
        )
        return new

    async def all_crystals(self):
        return self.crystals

    async def lesson(self, lesson_id):
        return self.lessons[lesson_id]


class PgDB:
    """The same helpers on a real database."""

    def __init__(self, pool):
        self.pool = pool

    def acquire(self):
        return self.pool.acquire()

    async def add_user(self, username, role, hardware_id, name, ai=None):
        return str(await self.pool.fetchval(
            """INSERT INTO users (username, role, hardware_id, password_hash, name, profile_data)
               VALUES ($1, $2, $3, 'x', $4, $5::jsonb) RETURNING id""",
            username, role, hardware_id, name,
            json.dumps({"name": name, **({"ai_dependent": True, "ai_model": ai} if ai else {})}),
        ))

    async def add_lesson(self, content, user_id=None, approved=False, status="pending", by=None, source="conversation"):
        return str(await self.pool.fetchval(
            """INSERT INTO wisdom_extractions
                   (user_id, insight_type, content, source, confidence, status, approved, absorbed_by, extracted_at)
               VALUES ($1::uuid, 'wisdom_x', $2, $3, 0.95, $4, $5, $6, NOW() - INTERVAL '4 days') RETURNING id""",
            user_id, content, source, status, approved, by,
        ))

    async def all_crystals(self):
        rows = await self.pool.fetch("SELECT crystal_text, scope, user_id::text FROM nate_intelligence_crystals")
        return [dict(r) for r in rows]

    async def lesson(self, lesson_id):
        return dict(await self.pool.fetchrow(
            "SELECT *, id::text AS id FROM wisdom_extractions WHERE id = $1::uuid", lesson_id))


@pytest.fixture
async def db(monkeypatch):
    monkeypatch.setattr(crystal_phi_guard, "_ROSTER_CACHE", set())
    monkeypatch.setattr(crystal_phi_guard, "_ROSTER_LAST_REFRESH", 0.0)
    monkeypatch.setattr(la, "_approved_hashes", set())
    monkeypatch.delenv("ENABLE_COACHN_LESSON_SHARING", raising=False)
    pool = None
    if PG_URL:
        import asyncpg

        pool = await asyncpg.create_pool(PG_URL, min_size=1, max_size=4)
        await pool.execute("TRUNCATE users, wisdom_extractions, lesson_reviews, nate_intelligence_crystals CASCADE")
    store = PgDB(pool) if pool else FakeDB()
    for p in (COACHN, ADMIN, OTHER_COACH):
        await store.add_user(p["username"], p["role"], p["hardware_id"], p["name"])
    store.client = await store.add_user("marisol_v", "CLIENT", "CLIENT_MARISOL_ID", "Marisol Vance")
    yield store
    if pool:
        await pool.close()


async def shared_memory(db):
    """What the crystallizer puts in the pool every client's chats can read."""
    crystallizer = NateMemoryCrystallizer(db)
    crystallizer._last_harvest = NOW - timedelta(days=7)

    async def no_synthesis(cluster):
        return " / ".join(i["text"] for i in cluster["items"])

    crystallizer._synthesize_cluster = no_synthesis
    await crystallizer._harvest_cycle(NOW)
    crystallizer._harvest_buffer = crystallizer._harvest_buffer * 3  # enough to cluster
    await crystallizer._cluster_and_synthesize_cycle(NOW)
    return [c["crystal_text"] for c in await db.all_crystals() if c["scope"] == "global" or not c["user_id"]]


# --- Nothing is shared without CoachN -------------------------------------------------

async def test_pending_lesson_is_not_shared(db):
    await db.add_lesson(RAW, db.client)
    assert await shared_memory(db) == []


async def test_automatic_job_approves_nothing_and_keeps_the_lesson_private(db):
    lesson_id = await db.add_lesson(RAW, db.client)
    assert await WisdomLifecycleManager(db).auto_absorb_high_confidence() == 1
    row = await db.lesson(lesson_id)
    assert (row["status"], row["approved"]) == ("pending", False)
    assert await shared_memory(db) == []
    private = [c for c in await db.all_crystals() if c["user_id"] == db.client]
    assert [c["crystal_text"] for c in private] == [RAW]
    assert await WisdomLifecycleManager(db).auto_absorb_high_confidence() == 0


@pytest.mark.parametrize("by", ["auto_72h_medium", "DrNevedal1", "coach_b", "CoachN"])
async def test_lessons_approved_before_this_change_are_not_collected_again(db, by):
    await db.add_lesson(RAW, db.client, approved=True, status="absorbed", by=by)
    assert await shared_memory(db) == []


@pytest.mark.parametrize("profile", NOT_COACHN)
async def test_nobody_else_can_approve(db, profile):
    lesson_id = await db.add_lesson(RAW, db.client)
    with pytest.raises(la.LessonApprovalDenied):
        await la.approve_lesson(db, profile, lesson_id, LESSON)
    with pytest.raises(la.LessonApprovalDenied):
        await la.reject_lesson(db, profile, lesson_id)
    assert await WisdomLifecycleManager(db).absorb_wisdom(
        lesson_id, absorbed_by="CoachN", approver=profile, approved_text=LESSON) is False
    assert (await db.lesson(lesson_id))["status"] == "pending"
    assert await shared_memory(db) == []


async def test_a_copied_coachn_profile_fails_when_the_account_does_not_match(db):
    if PG_URL:
        await db.pool.execute("UPDATE users SET role = 'CLIENT' WHERE username = 'CoachN'")
    else:
        next(u for u in db.users if u["username"] == "CoachN")["role"] = "CLIENT"
    lesson_id = await db.add_lesson(RAW, db.client)
    with pytest.raises(la.LessonApprovalDenied):
        await la.approve_lesson(db, COACHN, lesson_id, LESSON)


async def test_rejected_lesson_is_not_shared(db):
    lesson_id = await db.add_lesson(RAW, db.client)
    assert await la.reject_lesson(db, COACHN, lesson_id, "too specific")
    assert await shared_memory(db) == []
    with pytest.raises(la.LessonApprovalError):
        await la.approve_lesson(db, COACHN, lesson_id, LESSON)


# --- CoachN's approval shares exactly the approved text --------------------------------

async def test_coachn_approval_shares_only_the_approved_text(db):
    lesson_id = await db.add_lesson(RAW, db.client)
    assert await la.approve_lesson(db, COACHN, lesson_id, LESSON) == {"approved": True, "text": LESSON}
    assert await shared_memory(db) == [LESSON]
    row = await db.lesson(lesson_id)
    assert row["content"] == RAW
    assert row["approved"] is False  # older crystal-factory copies still share raw rows where this is true
    private = [c for c in await db.all_crystals() if c["user_id"] == db.client]
    assert [c["crystal_text"] for c in private] == [RAW]
    with pytest.raises(la.LessonApprovalError):
        await la.approve_lesson(db, COACHN, lesson_id, LESSON + " Again.")


@pytest.mark.skipif(bool(PG_URL), reason="simulates a failed write")
async def test_approved_text_is_never_rewritten_when_its_write_fails(db):
    lesson_id = await db.add_lesson(RAW, db.client)
    await la.approve_lesson(db, COACHN, lesson_id, LESSON)
    db.fail_writes = True
    assert await shared_memory(db) == []


async def test_identifying_text_is_cleaned_and_shown_again_before_sharing(db):
    lesson_id = await db.add_lesson(RAW, db.client)
    first = await la.approve_lesson(db, COACHN, lesson_id, f"Marisol wrote from m@example.com. {LESSON}")
    assert first["approved"] is False
    assert "Marisol" not in first["text"] and "example.com" not in first["text"]
    assert await shared_memory(db) == []
    assert (await la.approve_lesson(db, COACHN, lesson_id, first["text"]))["approved"] is True
    assert await shared_memory(db) == [first["text"]]


async def test_switch_off_pauses_sharing_and_keeps_the_queue(db, monkeypatch):
    done, waiting = await db.add_lesson(RAW, db.client), await db.add_lesson("Another. " + RAW, db.client)
    await la.approve_lesson(db, COACHN, done, LESSON)
    monkeypatch.setenv("ENABLE_COACHN_LESSON_SHARING", "false")
    with pytest.raises(la.LessonApprovalError):
        await la.approve_lesson(db, COACHN, waiting, LESSON)
    assert await shared_memory(db) == []
    assert (await la.list_pending_lessons(db))["total"] == 1


# --- The queue CoachN sees ------------------------------------------------------------

async def test_queue_hides_the_client_and_explains_from_the_cleaned_draft(db):
    await db.add_lesson(RAW, db.client)
    seen = []

    class Router:
        async def generate(self, prompt, **kwargs):
            seen.append(prompt)
            return {"text": "Marisol Vance taught me to name silence. It helps after conflict."}

    page = await la.list_pending_lessons(db)
    await la.add_explanations(db, Router(), page["lessons"])
    lesson = page["lessons"][0]
    assert LESSON in lesson["draft"]
    everything = json.dumps(page) + seen[0]
    for private in ("Marisol", "Vance", "Karen", "03/14/2025", "marisol_v", "CLIENT_", db.client):
        assert private not in everything
    again = await la.list_pending_lessons(db)
    await la.add_explanations(db, None, again["lessons"])
    assert again["lessons"][0]["explanation"] == lesson["explanation"]


async def test_admin_queue_is_cleaned_too(db):
    await db.add_lesson(RAW, db.client)
    queue = await WisdomLifecycleManager(db).get_extraction_queue()
    assert len(queue) == 1
    assert not re.search("Marisol|Karen|marisol_v|CLIENT_", json.dumps(queue, default=str))


async def test_queue_refuses_to_show_drafts_when_names_cannot_be_loaded(db, monkeypatch):
    await db.add_lesson(RAW, db.client)

    async def none(*a, **k):
        return 0

    monkeypatch.setattr(crystal_phi_guard, "refresh_client_name_roster", none)
    with pytest.raises(la.LessonReviewUnavailable):
        await la.list_pending_lessons(db)


async def test_same_lesson_is_queued_once(db):
    first = await la.submit_for_review(db, "coaching", RAW, client_ref="CLIENT_MARISOL_ID")
    assert await la.submit_for_review(db, "coaching", RAW, client_ref="marisol_v") == first
    assert str((await db.lesson(first))["user_id"]) == db.client


@pytest.mark.parametrize("text", [
    RAW,
    "Call me at 586-555-0134 or jo@example.com, born March 3, 1988, 34 years old.",
    "CLIENT_MARISOL_ID wrote https://example.com/x on 2025-03-14. Dr. Hollis agreed.",
])
def test_cleaning_twice_changes_nothing(text):
    client = {"name": "Marisol Vance", "username": "marisol_v", "hardware_id": "CLIENT_MARISOL_ID"}
    once = la.redact_draft(text, client, {"Marisol Vance", "Hope Hill"})
    assert la.redact_known_details(once, client, {"Marisol Vance", "Hope Hill"}) == once
    assert "Marisol" not in once and "example.com" not in once


def test_an_address_or_link_that_contains_the_name_goes_completely():
    client = {"name": "Theo Lindqvist", "username": "theo_l"}
    text = "Write to theo@example.com or theo.lindqvist@mail.example.org, or see example.com/theo and https://theo.example.com/a."
    out = la.redact_draft(text, client, {"Theo Lindqvist"})
    assert out.startswith("Write to [email removed] or [email removed], or see")
    assert "theo" not in out.lower() and "org" not in out


def test_everyday_words_that_are_also_names_survive():
    names = {"Hope Hill", "Mark Will"}
    assert la.redact_draft("There is hope, and it will leave a mark.", None, names) == \
        "There is hope, and it will leave a mark."
    assert "hope" in la.redact_draft(
        "There is hope after conflict, and naming silence still helps.", None, names,
    )


def test_plain_lesson_stays_readable():
    assert la.redact_draft(LESSON, None, {"Marisol Vance"}) == LESSON
    assert "Little Nate" in la.redact_draft(
        "Little Nate waits in Night School until the lesson is reviewed.", None, set(),
    )


@pytest.mark.parametrize("text, leak", [
    ("Mari said naming the silence helped more than asking why.", "Mari"),
    ("She goes by Maz when the room feels unsafe. Naming silence still helps.", "Maz"),
    ("marisol went quiet after conflict, and naming it gently helped.", "marisol"),
    ("theo said naming silence helps more than asking why.", "theo"),
    ("hope said naming silence helps more than asking why.", "hope"),
    ("Jennifer told me the same thing after the argument.", "Jennifer"),
    ("She lives in Detroit and still freezes after conflict.", "Detroit"),
    ("She went to Detroit after the fight, and naming silence helped.", "Detroit"),
    ("They moved to Ann Arbor after the fight, and naming silence helped.", "Ann Arbor"),
    ("He works at Ford and goes quiet when his boss is nearby.", "Ford"),
    ("She studied at Wayne State and learned to name silence.", "Wayne State"),
    ("He graduated from Lincoln High School and still freezes after conflict.", "Lincoln High School"),
    ("The night of the Super Bowl she went quiet, and naming it helped.", "Super Bowl"),
    ("After 9/11 the room felt unsafe, and naming silence helped.", "9/11"),
])
def test_cleaner_catches_details_it_used_to_miss(text, leak):
    client = {"name": "Marisol Vance", "username": "marisol_v", "hardware_id": "CLIENT_MARISOL_ID"}
    names = {"Marisol Vance", "Hope Hill", "Theo Lindqvist"}
    out = la.redact_draft(text, client, names)
    assert leak.lower() not in out.lower()
    assert la.redact_known_details(out, client, names) == out
    kept = [w for w in re.findall(r"[A-Za-z']+", text) if w.lower() not in leak.lower().split()]
    assert sum(1 for w in kept if w.lower() in out.lower()) >= max(3, len(kept) // 2)


# --- Bridge Night School ---------------------------------------------------------------

@pytest.fixture
def night_school(tmp_path):
    pytest.importorskip("websockets")
    from app.websocket.bridge_server import NightSchool, save_json_file

    (tmp_path / "Admin").mkdir()
    school = NightSchool(tmp_path)
    school.save_json = save_json_file
    school.queue = tmp_path / "coach_learning_queue.json"
    return school


async def test_night_school_synthesis_uses_only_curriculum_and_approved_text(db, night_school):
    night_school.add_learning("Coach upload: " + RAW, "COACH_coach_b", "a.txt")
    night_school.add_learning("Raw lesson: " + RAW, "COACH_APPROVED", "b.txt")
    night_school.add_learning("Curriculum: validate feelings before offering solutions.", "ADMIN_CURRICULUM", "c.txt")
    await night_school._synthesize_learnings()
    text = night_school.load_wisdom()
    assert "Curriculum:" in text
    assert "silence" not in text and "Marisol" not in text


async def test_bridge_lessons_wait_for_coachn_then_load_once(db, night_school):
    night_school.save_json(night_school.queue, [
        {"id": "q1", "status": "PENDING", "content": RAW, "client_id": "CLIENT_MARISOL_ID", "coach_id": "COACH_B_ID"},
    ])
    sync = lambda: la.sync_bridge_lessons(db, night_school, night_school.queue, night_school.save_json)  # noqa: E731
    assert await sync() == {"sent": 1, "loaded": 0}
    item = json.loads(night_school.queue.read_text())[0]
    assert item["status"] == la.FORWARDED_STATUS
    assert "silence" not in night_school.load_wisdom()

    await la.approve_lesson(db, COACHN, item["lesson_id"], LESSON)
    assert await sync() == {"sent": 0, "loaded": 1}
    assert LESSON in night_school.load_wisdom() and "Marisol" not in night_school.load_wisdom()
    assert json.loads(night_school.queue.read_text())[0]["status"] == "APPROVED"
    before = night_school.wisdom_file.read_text()
    assert await sync() == {"sent": 0, "loaded": 0}
    assert night_school.wisdom_file.read_text() == before


def test_wisdom_editor_can_remove_shared_lines_but_not_add_them():
    old = "[CLINICAL]: one\n[COACHING]: two"
    assert la.keep_approved_lines(old, "[CLINICAL]: one")
    assert la.keep_approved_lines(old, "")
    assert not la.keep_approved_lines(old, old + "\n[CLINICAL]: three")
    assert not la.keep_approved_lines(old, "[CLINICAL]: one, reworded")
    assert not la.keep_approved_lines(old, ["[CLINICAL]: three"])


# --- Coach notes and the REST surface -----------------------------------------------------

@pytest.fixture
def api(db, tmp_path):
    from fastapi import FastAPI

    from app.routers import night_school_api as ns
    from app.services import api_server

    app = FastAPI()
    app.include_router(ns.router)
    app.state.db_pool = db
    ns.init_night_school(tmp_path, db)

    async def as_user(profile, method, path, **kwargs):
        import httpx

        app.dependency_overrides[api_server.get_current_user] = lambda: profile
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            return await client.request(method, "/api/night-school" + path, **kwargs)

    as_user.director = ns._director
    yield as_user
    ns._director = None


@pytest.mark.parametrize("profile", [ADMIN, OTHER_COACH, AUDIT])
async def test_api_refuses_everyone_but_coachn(db, api, profile):
    lesson_id = await db.add_lesson(RAW, db.client)
    calls = [
        ("GET", "/lessons", {}),
        ("POST", f"/lessons/{lesson_id}/approve", {"json": {"text": LESSON}}),
        ("POST", f"/lessons/{lesson_id}/reject", {"json": {}}),
        ("POST", "/wisdom", {"json": {"content": RAW, "category": "general", "auto_approve": True}}),
        ("POST", "/wisdom/any/approve", {}),
        ("POST", "/versions/any/revert", {}),
        ("POST", "/notes/any/approve", {"json": {"note_id": "any", "text": LESSON}}),
    ]
    for method, path, kwargs in calls:
        response = await api(profile, method, path, **kwargs)
        assert response.status_code == 403, (path, response.status_code, response.text)
    assert await shared_memory(db) == []


async def test_api_lets_coachn_review_edit_and_approve(db, api):
    lesson_id = await db.add_lesson(RAW, db.client)
    page = (await api(COACHN, "GET", "/lessons")).json()
    assert page["total"] == 1 and page["sharing_enabled"] is True
    assert "Marisol" not in json.dumps(page)
    response = await api(COACHN, "POST", f"/lessons/{lesson_id}/approve", json={"text": LESSON})
    assert response.json() == {"approved": True, "text": LESSON}
    assert (await api(COACHN, "GET", "/lessons")).json()["total"] == 0
    assert await shared_memory(db) == [LESSON]


async def test_coach_note_is_decided_once_in_the_lesson_queue(db, api):
    note = {"content": RAW, "client_id": "CLIENT_MARISOL_ID", "client_name": "Marisol Vance"}
    response = await api(OTHER_COACH, "POST", "/notes", json=note)
    assert response.status_code == 200, response.text
    lessons = (await api(COACHN, "GET", "/lessons")).json()["lessons"]
    assert len(lessons) == 1
    assert "silence" not in api.director.get_wisdom_for_prompt()
    await api(COACHN, "POST", f"/lessons/{lessons[0]['id']}/approve", json={"text": LESSON})
    assert api.director.get_pending_notes() == []
    prompt = api.director.get_wisdom_for_prompt()
    assert LESSON in prompt and "Marisol" not in prompt


# --- Lessons from an AI account ------------------------------------------------------------

async def test_ai_lesson_is_tagged_and_waits_for_coachn(db, api):
    from app.services.wisdom_lifecycle_manager import WisdomLifecycleManager

    claude = await db.add_user("claude", "CLIENT", "CLIENT_CLAUDE_ID", "Claude Buddy", ai="claude")
    lesson_id = await db.add_lesson(RAW, claude)
    human_id = await db.add_lesson("Another lesson, from a person, about pausing before a reply.", db.client)
    manager = WisdomLifecycleManager(db, None)
    await manager.auto_absorb_high_confidence()
    assert (await db.lesson(lesson_id))["status"] == "pending"
    assert await shared_memory(db) == []

    page = (await api(COACHN, "GET", "/lessons")).json()
    assert {i["id"]: i["ai_source"] for i in page["lessons"]} == {lesson_id: "claude", human_id: None}
    for profile in (ADMIN, OTHER_COACH, AUDIT):
        response = await api(profile, "POST", f"/lessons/{lesson_id}/approve", json={"text": LESSON})
        assert response.status_code == 403
        assert not await manager.absorb_wisdom(lesson_id, "CoachN", approver=profile, approved_text=LESSON)
    assert await shared_memory(db) == []

    response = await api(COACHN, "POST", f"/lessons/{lesson_id}/approve", json={"text": LESSON})
    assert response.json()["approved"] is True
    assert await shared_memory(db) == [LESSON]


async def test_ai_words_never_become_training_pairs(db):
    from app.services.littlenate_reward import LittleNateReward

    await db.add_user("claude", "CLIENT", "CLIENT_CLAUDE_ID", "Claude Buddy", ai="claude")
    stored = []

    class Conn:
        fetchval = staticmethod(lambda sql, ref: _exists(ref))

        async def execute(self, sql, *args):
            stored.append(args[0])

    async def _exists(ref):
        return await la.is_ai_account(db, ref)

    class Pool:
        def acquire(self):
            return self

        async def __aenter__(self):
            return Conn()

        async def __aexit__(self, *exc):
            return False

    reward = LittleNateReward(Pool())
    for speaker in ("claude", "CLIENT_CLAUDE_ID", "marisol_v"):
        await reward.score_and_store(speaker, "reply", c_knowledge=1, c_quantum_self=1, speaker=speaker)
    assert stored == ["marisol_v"]


async def test_training_data_leaves_out_shared_ai_lessons(db):
    if not isinstance(db, PgDB):
        pytest.skip("needs a real database")
    claude = await db.add_user("claude", "CLIENT", "CLIENT_CLAUDE_ID", "Claude Buddy", ai="claude")
    lesson_id = await db.add_lesson(RAW, claude)
    human_text = "When plans feel heavy, one small promise for the week is easier to keep."
    human_id = await db.add_lesson("Raw: " + human_text, db.client)
    assert (await la.approve_lesson(db, COACHN, human_id, human_text))["approved"]
    assert (await la.approve_lesson(db, COACHN, lesson_id, LESSON))["approved"]
    assert set(await shared_memory(db)) == {LESSON, human_text}
    await db.pool.execute(
        "INSERT INTO nate_intelligence_crystals (crystal_text, scope, generation, confidence, content_hash) "
        "VALUES ('built from several memories', 'global', 1, 0.9, 'built')")
    rows = await db.pool.fetch(
        f"SELECT crystal_text FROM nate_intelligence_crystals c WHERE scope = 'global' AND {la.NOT_FROM_AI_LESSON}")
    assert [r["crystal_text"] for r in rows] == [human_text]
    # The tag stays when the AI account is removed.
    await db.pool.execute("DELETE FROM nate_intelligence_crystals WHERE user_id = $1::uuid", claude)
    await db.pool.execute("DELETE FROM users WHERE id = $1::uuid", claude)
    assert await db.pool.fetchval(
        "SELECT ai_source FROM lesson_reviews WHERE extraction_id = $1::uuid", lesson_id) == "claude"


async def test_training_pipeline_uses_both_filters():
    from app.services.training_pipeline import TrainingPipeline

    seen = []

    class Pool(FakeDB):
        async def fetch(self, sql, *args):
            seen.append(sql)
            return []

    await TrainingPipeline(Pool()).collect_training_data()
    assert la.NOT_FROM_AI_LESSON in seen[0] and la.NOT_AI_CLIENT in seen[1]


# --- Crystal factory -------------------------------------------------------------------

def test_factory_never_mixes_private_and_shared_text_in_one_cluster():
    factory = pytest.importorskip("crystal_factory")
    fragments = [
        {"text": f"private {i}", "domain": "clinical", "scope": "user:marisol_v", "source": "s"} for i in range(6)
    ] + [{"text": f"public {i}", "domain": "clinical", "scope": "global", "source": "s"} for i in range(6)]
    clusters = factory.cluster_fragments(fragments)
    assert clusters
    for cluster in clusters:
        assert {i["scope"] for i in cluster["items"]} == {cluster["scope"]}


def test_factory_and_crystallizer_never_read_raw_lessons():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in ("crystal_factory.py", "app/services/nate_memory_crystallizer.py"):
        with open(os.path.join(root, path), encoding="utf-8") as f:
            assert not re.search(r"FROM\s+wisdom_extractions", f.read()), path
