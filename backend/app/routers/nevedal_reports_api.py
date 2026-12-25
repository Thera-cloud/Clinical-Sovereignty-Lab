"""
Nevedal Research Reports API
Generates 5 report types for the Nevedal Research Laboratory (SC_07).
Includes client-facing weekly coherence brief.
"""

import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from fastapi import APIRouter, Depends, Request, HTTPException
from uuid import UUID
from typing import List, Optional

from app.services.api_server import require_admin, require_coach
from app.auth import get_current_user_id

logger = logging.getLogger("nevedal.reports")

_DATA_ROOT = Path(os.environ.get("DATA_DIR", "/app/data"))
_VAULT_ROOT = _DATA_ROOT / "Vaults"
_BRIDGE_VAULT_ROOT = Path(os.environ.get("BRIDGE_DATA_DIR", "/app/bridge_data")) / "Vaults"
_COACH_NOTES_FILE = _DATA_ROOT / "coach_session_notes.json"

_TOPIC_KEYWORDS = (
    "anxiety", "anxious", "depression", "family", "work", "relationship",
    "sleep", "stress", "anger", "angry", "fear", "grief", "trauma",
    "childhood", "parent", "mother", "father", "spouse", "child",
    "boss", "friend", "loneliness", "lonely", "self-worth", "confidence",
    "divorce", "loss", "addiction", "alcohol", "faith", "purpose",
    "shame", "guilt", "overwhelm", "panic", "boundary", "boundaries",
)

_TOOL_BY_TOPIC = (
    (("anxiety", "anxious", "panic", "fear", "stress", "overwhelm"),
     "5-4-3-2-1 grounding",
     "When the week spikes, name 5 things you see, 4 you feel, 3 you hear, 2 you smell, and 1 you taste. Stay with the senses until the body settles."),
    (("anger", "angry"),
     "STOP skill",
     "When anger rises: Stop, Take a breath, Observe the body cue, then Proceed with one sentence about the need underneath."),
    (("grief", "loss", "divorce"),
     "10-minute feeling window",
     "Set 10 minutes to let the loss be present without fixing it. When the timer ends, place a hand on your chest and name one thing that still holds you."),
    (("family", "relationship", "spouse", "parent", "mother", "father", "child"),
     "pause-and-name",
     "Before the next hard conversation, pause and name the cycle: am I pursuing, withdrawing, or protecting? Then say one feeling and one need."),
    (("sleep"),
     "wind-down cue",
     "Pick one repeated cue 30 minutes before bed — dim light, same stretch, no problem-solving — so the body learns the day is closing."),
    (("work", "boss", "boundary", "boundaries"),
     "one-boundary sentence",
     "Write one sentence you can actually say this week: what you will do, what you will not do, and when you will revisit it."),
    (("shame", "guilt", "self-worth", "confidence"),
     "self-compassion break",
     "When the harsh voice starts: name the feeling, remember you are not the only one who feels this, then offer yourself the sentence you would give a friend."),
    (("loneliness", "lonely", "friend"),
     "one reach-out",
     "Choose one person and send one honest check-in. Connection is a practice, not a mood you have to wait for."),
)

router = APIRouter(
    prefix="/api/research/nevedal/reports",
    tags=["nevedal_reports"],
)

_REPORT_TIERS = {"TOP_TIER", "SOVEREIGN_CIRCLE", "STANDARD", "INNER_CHAMBER", "TRIAL"}


async def _check_report_tier(
    request: Request,
    user_id: str = Depends(get_current_user_id),
) -> str:
    """Verify user has at least TRIAL tier for reports (all tiers get some reports)."""
    pool = getattr(request.app.state, "db_pool", None)
    if pool:
        try:
            row = await pool.fetchrow(
                "SELECT tier, profile_data->>'subscription_plan' AS plan "
                "FROM users WHERE hardware_id = $1 AND deleted_at IS NULL LIMIT 1",
                user_id,
            )
            if row:
                tier = (row["tier"] or row["plan"] or "TRIAL").upper()
                if tier in ("COACH_ONLY",):
                    raise HTTPException(
                        403,
                        "Nevedal reports are not available on Coach Only plan.",
                    )
                return user_id
        except HTTPException:
            raise
        except Exception as e:
            logger.warning("_check_report_tier: %s", e)
    return user_id


@router.post("/generate")
async def generate_report(request: Request, viewer: dict = Depends(require_coach)):
    """
    Generate a Nevedal research report.

    Body:
        report_type: individual_coherence | dyad_comparison | family_dynamics
                     | longitudinal_trends | coach_efficacy
        subject_ids: list of UUID strings (user/coach IDs)
        date_range_days: int (default 84 = 12 weeks)
        family_id: optional UUID (for family_dynamics)
    """
    body = await request.json()
    report_type = body.get("report_type")
    subject_ids_raw = body.get("subject_ids") or body.get("user_ids", [])
    date_range_days = body.get("date_range_days", 84)
    family_id = body.get("family_id")

    if not report_type:
        raise HTTPException(400, "report_type is required")
    if not subject_ids_raw and report_type != "family_dynamics":
        raise HTTPException(400, "subject_ids is required")

    db = request.app.state.db_pool
    subject_ids = []
    for sid in subject_ids_raw:
        try:
            subject_ids.append(UUID(sid) if isinstance(sid, str) else sid)
        except ValueError:
            async with db.acquire() as conn:
                resolved = await conn.fetchval(
                    "SELECT id FROM users WHERE hardware_id = $1 OR username = $1",
                    sid,
                )
            if resolved:
                subject_ids.append(resolved)
            else:
                raise HTTPException(400, f"Could not resolve user: {sid}")

    from app.services.nevedal_report_generator import NevedalReportGenerator

    if (viewer.get("role") or "").upper() == "COACH":
        from app.services.coach_client_messenger import coach_may_view_client_conn
        async with db.acquire() as conn:
            for sid in subject_ids:
                row = await conn.fetchrow(
                    "SELECT profile_data, role FROM users WHERE id = $1",
                    sid,
                )
                if not row or (row["role"] or "").upper() != "CLIENT":
                    continue
                profile = row["profile_data"]
                if isinstance(profile, str):
                    profile = json.loads(profile)
                if not isinstance(profile, dict) or not await coach_may_view_client_conn(conn, viewer, profile):
                    raise HTTPException(403, "COACH_NOT_ASSIGNED")
            if family_id:
                members = await conn.fetch(
                    """SELECT profile_data FROM users
                       WHERE role = 'CLIENT' AND profile_data->>'family_id' = $1""",
                    str(family_id),
                )
                if not members:
                    raise HTTPException(403, "COACH_NOT_ASSIGNED")
                for member in members:
                    profile = member["profile_data"]
                    if isinstance(profile, str):
                        profile = json.loads(profile)
                    if not isinstance(profile, dict) or not await coach_may_view_client_conn(conn, viewer, profile):
                        raise HTTPException(403, "COACH_NOT_ASSIGNED")

    gen = NevedalReportGenerator(db)

    kwargs = {}
    if family_id:
        kwargs["family_id"] = UUID(family_id) if isinstance(family_id, str) else family_id

    report = await gen.generate(
        report_type=report_type,
        subject_ids=subject_ids,
        date_range_days=date_range_days,
        **kwargs,
    )

    return report


@router.get("/types", dependencies=[Depends(get_current_user_id)])
async def list_report_types():
    """List available report types (accessible to any authenticated user)."""
    return {
        "report_types": [
            {
                "id": "individual_coherence",
                "name": "Individual Coherence Report",
                "description": (
                    "Nevedal platform packet: C_emo level, range, CEE density. "
                    "Not industry symptom or treatment-plan change."
                ),
                "required_ids": ["user_id"],
            },
            {
                "id": "dyad_comparison",
                "name": "Dyad Comparison Report",
                "description": "Coach-client synchrony, correlation, shared CEE moments",
                "required_ids": ["subject_a_id", "subject_b_id"],
            },
            {
                "id": "family_dynamics",
                "name": "Family Dynamics Report",
                "description": "Multi-member coherence matrix, family wellness index",
                "required_ids": ["family_id"],
            },
            {
                "id": "longitudinal_trends",
                "name": "Longitudinal Trends (Review Board Investigation)",
                "description": (
                    "Industry packet for a mental health board: treatment-plan growth, "
                    "anxiety/depression, dissatisfaction, dissociation, shame, blaming, "
                    "cycle detections, transgenerational/PMB, Little Nate tactics and review. "
                    "Not C_emo / CEE."
                ),
                "required_ids": ["user_id"],
            },
            {
                "id": "coach_efficacy",
                "name": "Coach Efficacy Analysis",
                "description": "Coach effectiveness across all assigned clients",
                "required_ids": ["coach_id"],
            },
        ]
    }


@router.get("/brief")
async def weekly_coherence_brief(
    request: Request,
    user_id: str = Depends(_check_report_tier),
):
    """
    Generate a personalized weekly brief from this week's conversations,
    vault check-in history, and coach notes.
    """
    db = request.app.state.db_pool
    week_end = datetime.utcnow()
    week_start = week_end - timedelta(days=7)
    username = user_id
    hardware_id = user_id
    client_name = "friend"
    profile = {}
    chat_rows = []
    coach_sessions = []
    coach_notes_text = ""

    try:
        async with db.acquire() as conn:
            user_row = await conn.fetchrow(
                "SELECT id, username, hardware_id, profile_data FROM users "
                "WHERE (hardware_id = $1 OR username = $1) AND deleted_at IS NULL LIMIT 1",
                user_id,
            )
            if not user_row:
                return {
                    "brief": "I couldn't find your profile. Try logging in again.",
                    "mood_summary": {"sessions": 0, "data_points": 0},
                    "goal": "Reconnect with Little Nate to start tracking your week.",
                }
            user_uuid = user_row["id"]
            username = user_row["username"]
            hardware_id = user_row["hardware_id"] or user_id
            profile = user_row["profile_data"] or {}
            if isinstance(profile, str):
                try:
                    profile = json.loads(profile)
                except Exception:
                    profile = {}
            client_name = profile.get("name", username)

            chat_rows = await conn.fetch(
                """
                SELECT user_text, ai_text, created_at
                FROM conversation_history
                WHERE user_id = ANY($1::text[])
                  AND created_at >= NOW() - INTERVAL '7 days'
                  AND LENGTH(COALESCE(user_text, '')) > 8
                ORDER BY created_at ASC
                """,
                [username, hardware_id, user_id],
            )
            coach_sessions = await conn.fetch(
                """
                SELECT id, started_at
                FROM sessions
                WHERE user_id = $1
                  AND session_type = 'COACH'
                  AND started_at >= NOW() - INTERVAL '7 days'
                ORDER BY started_at ASC
                """,
                user_uuid,
            )
    except Exception as e:
        logger.warning("Brief data fetch error: %s", e)

    excerpts = []
    topic_source = []
    days_present = set()
    for row in chat_rows[-20:]:
        user_text = (row["user_text"] or "").strip()
        ai_text = (row["ai_text"] or "").strip()
        if row["created_at"]:
            days_present.add(row["created_at"].date().isoformat())
        topic_source.append(user_text)
        excerpts.append(f"  Client: {user_text[:180]}\n  Nate: {ai_text[:180]}")
    memory_context = "\n".join(excerpts[-10:])
    topics_found = _topics_from_texts(topic_source)

    vault_metrics = _read_week_vault_metrics(hardware_id, username, user_id)
    vault_history = _week_vault_history(vault_metrics, week_start)
    checkin_vals = [
        float(h["C_emo"]) for h in vault_history
        if isinstance(h.get("C_emo"), (int, float))
    ]
    chat_cee_count = _week_cee_count(vault_metrics, week_start)
    avg_checkin = round(sum(checkin_vals) / len(checkin_vals), 3) if checkin_vals else None
    trend = _trend_from_values(checkin_vals)
    tool_name, tool_practice = _tool_for_topics(topics_found)

    coach_notes_text = _week_coach_notes(profile, hardware_id, user_id, week_start)

    mood_summary = {
        "sessions": len(days_present),
        "days_present": len(days_present),
        "conversation_turns": len(chat_rows),
        "coach_sessions": len(coach_sessions),
        "data_points": len(checkin_vals),
        "avg_c_emo": avg_checkin,
        "checkin_label": "Check-in",
        "cee_windows": chat_cee_count,
        "trend": trend,
        "week_start": week_start.date().isoformat(),
        "week_end": week_end.date().isoformat(),
        "topics": sorted(topics_found),
        "metric_notes": _metric_notes(len(days_present), len(chat_rows), avg_checkin, chat_cee_count, trend),
        "talk_prompt": _talk_prompt(topics_found, tool_name),
    }

    if not chat_rows and not checkin_vals and not coach_sessions:
        return {
            "brief": "This week is still quiet. Even one conversation gives me something real to work with. "
                     "Come talk when you are ready, and I will build the brief from what actually happened.",
            "mood_summary": mood_summary,
            "goal": "Start one conversation with Little Nate this week so the brief can follow your actual days.",
            "tool": {"name": tool_name, "practice": tool_practice},
        }

    topics_str = ", ".join(sorted(topics_found)) if topics_found else "general check-ins"
    checkin_text = (
        f"{avg_checkin:.2f} average across {len(checkin_vals)} vault readings"
        if avg_checkin is not None else
        "not enough changing check-in readings to score"
    )
    context_sections = [
        f"""Data from {mood_summary['week_start']} to {mood_summary['week_end']}:
- Client name: {client_name}
- Days they talked with Nate: {len(days_present)}
- Conversation turns: {len(chat_rows)}
- Coach sessions: {len(coach_sessions)}
- Check-in score: {checkin_text}
- Trend: {trend}
- Deep connection moments: {chat_cee_count}
- Topics discussed: {topics_str}
- Suggested tool for this week: {tool_name}. Practice: {tool_practice}"""
    ]
    if memory_context:
        context_sections.append(
            "Recent conversation excerpts from THIS WEEK only — reference them:\n" + memory_context
        )
    if coach_notes_text:
        context_sections.append("Coach notes from this week:\n" + coach_notes_text)

    prompt = f"""You are Little Nate, a warm AI therapy companion walking with {client_name}.
Write this week's brief from the evidence below. Be specific to THIS week.

{chr(10).join(context_sections)}

Structure:
1. A greeting that names something specific from this week's conversations
2. What you noticed, tied to the actual topics and days
3. Explain the numbers in plain language a client can use in chat: days present, check-in score, deep moments, trend
4. One or two usable psychology tools matched to what happened this week, including how to practice them
5. Invite them to talk with you about any change they noticed

Rules:
- Use only this week's evidence. Do not invent events.
- Do not use markdown asterisks.
- Keep it under 280 words.
- End with: This week's tool: ..."""

    brief_text = ""
    try:
        from app.services.nate_inference_router import NateInferenceRouter, TIER_CLINICAL

        router_svc = getattr(request.app.state, "inference_router", None) or NateInferenceRouter()
        out = await router_svc.generate(
            prompt=prompt,
            system=f"You are Little Nate writing a weekly brief for {client_name}. Plain language. No markdown.",
            tier=TIER_CLINICAL,
            domain="clinical",
            max_tokens=550,
        )
        brief_text = _plain_text((out.get("text") if isinstance(out, dict) else out) or "")
    except Exception as e:
        logger.warning("Weekly brief generation failed: %s", e)

    if len(brief_text) < 80:
        brief_text = _generate_fallback_brief(mood_summary, topics_found, excerpts)

    goal_line = _extract_goal(brief_text, tool_name, tool_practice)
    return {
        "brief": brief_text,
        "mood_summary": mood_summary,
        "goal": goal_line,
        "tool": {"name": tool_name, "practice": tool_practice},
    }


def _plain_text(text: str) -> str:
    cleaned = (text or "").replace("**", "").replace("__", "")
    return cleaned.strip()


def _topics_from_texts(texts) -> set:
    found = set()
    blob = " ".join(t or "" for t in texts).lower()
    for kw in _TOPIC_KEYWORDS:
        if kw in blob:
            found.add(kw)
    return found


def _tool_for_topics(topics) -> tuple:
    topic_set = set(topics or [])
    for keys, name, practice in _TOOL_BY_TOPIC:
        if topic_set.intersection(keys):
            return name, practice
    return (
        "notice-and-name",
        "Once a day, pause and name one emotion in a single word. Do not change it. Just let it be known.",
    )


def _trend_from_values(vals) -> str:
    if len(vals) < 3:
        return "stable"
    if max(vals) - min(vals) < 0.02:
        return "stable"
    half = len(vals) // 2
    first = sum(vals[:half]) / max(half, 1)
    second = sum(vals[half:]) / max(len(vals) - half, 1)
    if second > first + 0.05:
        return "improving"
    if second < first - 0.05:
        return "dipping"
    return "stable"


def _metric_notes(days, turns, avg_checkin, cee, trend) -> str:
    checkin = (
        f"Check-in {avg_checkin:.2f} is the week's average emotional tone from recorded conversations."
        if avg_checkin is not None else
        "Check-in is blank because this week's recorded tone did not change enough to score."
    )
    trend_word = {"improving": "rising", "dipping": "softer", "stable": "steady"}.get(trend, "steady")
    return (
        f"Days {days} counts the days you actually talked this week, across {turns} conversation turns. "
        f"{checkin} Deep moments {cee} counts the times a conversation opened into stronger feeling. "
        f"Trend is {trend_word}. Ask Nate about any of these if you want to look at a change."
    )


def _talk_prompt(topics, tool_name) -> str:
    topic_bit = ", ".join(sorted(topics)[:4]) if topics else "what came up"
    return (
        f"I just read my weekly brief. Can we talk about {topic_bit}, "
        f"and how to use {tool_name} with what happened this week?"
    )


def _vault_metrics_paths(hardware_id: str, username: str, user_id: str):
    names = [n for n in (hardware_id, username, user_id) if n]
    for root in (_BRIDGE_VAULT_ROOT, _VAULT_ROOT):
        for name in names:
            path = root / "Clients" / name / "metrics.json"
            if path.exists():
                yield path


def _read_week_vault_metrics(hardware_id: str, username: str, user_id: str) -> dict:
    for path in _vault_metrics_paths(hardware_id, username, user_id):
        try:
            data = json.loads(path.read_text() or "{}")
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.warning("Brief vault read failed: %s", e)
    return {}


def _week_vault_history(metrics: dict, week_start: datetime) -> list:
    history = metrics.get("history") or []
    out = []
    for point in history:
        if not isinstance(point, dict):
            continue
        ts = str(point.get("timestamp") or "")
        if ts and ts[:10] < week_start.date().isoformat():
            continue
        out.append(point)
    return out


def _week_cee_count(metrics: dict, week_start: datetime) -> int:
    ns = metrics.get("nevedal_state") or {}
    cee_exp = ns.get("cee_experiences") or []
    if not isinstance(cee_exp, list):
        return 0
    cutoff = week_start.date().isoformat()
    return sum(1 for ce in cee_exp if isinstance(ce, dict) and str(ce.get("timestamp") or "")[:10] >= cutoff)


def _week_coach_notes(profile: dict, hardware_id: str, user_id: str, week_start: datetime) -> str:
    try:
        if not _COACH_NOTES_FILE.exists():
            return ""
        store = json.loads(_COACH_NOTES_FILE.read_text())
        family_id = (profile or {}).get("family_id", "")
        key = f"family:{family_id}" if family_id else f"client:{hardware_id or user_id}"
        notes = store.get(key, []) or store.get(f"client:{hardware_id}", []) or store.get(f"client:{user_id}", [])
        cutoff = week_start.isoformat()
        recent = [n for n in notes if str(n.get("created_at") or "") >= cutoff]
        parts = []
        for n in recent[-5:]:
            coach = n.get("coach_name", "Coach")
            text = (n.get("note_text") or n.get("text") or "")[:200]
            parts.append(f"  {coach}: {text}")
        return "\n".join(parts)
    except Exception as e:
        logger.warning("Brief coach notes read error: %s", e)
        return ""


def _extract_goal(brief_text: str, tool_name: str, tool_practice: str) -> str:
    for line in (brief_text or "").split("\n"):
        lower = line.lower().strip()
        if "this week's tool" in lower or lower.startswith("tool:"):
            return _plain_text(line).lstrip("- •").strip()
    return f"This week's tool: {tool_name}. {tool_practice}"


def _generate_fallback_brief(mood_summary: dict, topics=None, excerpts=None) -> str:
    """Week-specific brief when live generation is unavailable."""
    days = mood_summary.get("days_present", mood_summary.get("sessions", 0))
    turns = mood_summary.get("conversation_turns", 0)
    cee = mood_summary.get("cee_windows", 0)
    coach_sess = mood_summary.get("coach_sessions", 0)
    trend = mood_summary.get("trend", "stable")
    avg = mood_summary.get("avg_c_emo")
    topics = set(topics or mood_summary.get("topics") or [])
    tool_name, tool_practice = _tool_for_topics(topics)
    topic_str = ", ".join(sorted(topics)) if topics else "the conversations you did have"
    trend_msg = {
        "improving": "The week's check-in readings rose from the first half to the second.",
        "dipping": "The week's check-in readings softened from the first half to the second.",
        "stable": "The week's check-in readings stayed close together.",
    }.get(trend, "I stayed with the week's recorded pattern.")
    checkin_line = (
        f"Your check-in average was {avg:.2f}."
        if isinstance(avg, (int, float)) else
        "There were not enough changing check-in readings to score a weekly average."
    )
    excerpt_line = ""
    if excerpts:
        first_client = ""
        for block in excerpts:
            if "Client:" in block:
                first_client = block.split("Client:", 1)[1].split("\n", 1)[0].strip()
                break
        if first_client:
            excerpt_line = f" One thread that stayed with me: \"{first_client[:140]}\""
    coach_note = ""
    if coach_sess:
        coach_note = f" You also had {coach_sess} coach session{'s' if coach_sess != 1 else ''}."
    return _plain_text(
        f"I looked at this week with you, not a generic template. "
        f"You talked with me on {days} day{'s' if days != 1 else ''} across {turns} conversation turns, "
        f"mostly around {topic_str}.{excerpt_line}{coach_note}\n\n"
        f"{trend_msg} {checkin_line} "
        f"Deep connection moments this week: {cee}. "
        f"Days counts when you actually showed up in conversation. "
        f"Ask me about any of these numbers if you want to look at a change.\n\n"
        f"This week's tool: {tool_name}. {tool_practice}"
    )
