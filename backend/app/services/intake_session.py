"""SSE Intake Session — backend handler for the 11-turn Identity Forge conversation
(10 identity turns + 1 Thera-World symbol safety turn, "Your Story's Language").

Called by the Flutter IntakeConversationScreen via POST /api/sse/intake/turn.
"""
from __future__ import annotations

import json, logging
from app.sse.layer1_identity_forge import (
    get_intake_prompt, extract_intake_data, commit_archetype_choice,
    _keyword_fallback_extraction,
)
from app.services.ai_dependent import (
    answer_intake_question,
    archetype_suggestion_message,
    is_intake_question,
    pending_archetype_suggestion,
    resolve_archetype_choice,
    user_is_ai_dependent,
)

logger = logging.getLogger(__name__)

_CLOSING = (
    "Thank you for sharing that with me, {name}. I hear you. "
    "I know where to begin with you now. Your journey starts tomorrow. "
    "I'll be with you every step."
)


async def _enroll_storyboard(user_id: str, intake_data: dict, db_pool) -> None:
    raw_rec = (intake_data or {}).get("recommended_storyboard", "") or ""
    approved = []
    try:
        async with db_pool.acquire() as vc:
            approved = [r["storyboard_id"] for r in await vc.fetch(
                "SELECT DISTINCT storyboard_id FROM sse_delivery_config WHERE status = 'active'"
            )]
    except Exception:
        pass
    storyboard = "you_can_walk_in_it_beloved"
    if raw_rec in approved:
        storyboard = raw_rec
    else:
        for sid in approved:
            if any(w in raw_rec.lower() for w in sid.replace("_", " ").split() if len(w) > 3):
                storyboard = sid
                break
    async with db_pool.acquire() as c:
        await c.execute(
            "INSERT INTO sse_enrolled_users (enrollment_id, user_id, storyboard_id) "
            "VALUES (gen_random_uuid(), $1, $2) "
            "ON CONFLICT (user_id, storyboard_id) DO NOTHING",
            user_id, storyboard)
    logger.info("SSE intake complete: enrolled %s in %s", user_id, storyboard)


def _suggestion_payload(turn: int, hint: str, message: str, history: list, intake_data: dict) -> dict:
    return {
        "turn": turn,
        "nate_message": message,
        "complete": False,
        "awaiting_archetype_choice": True,
        "suggested_archetype": hint,
        "intake_data": intake_data,
        "conversation_history": history,
    }


async def process_intake_turn(
    user_id: str, user_name: str, turn: int,
    user_message: str, conversation_history: list, db_pool,
    ai_dependent: bool | None = None,
) -> dict:
    """Process a single intake turn. Returns the next prompt or extraction result."""
    if ai_dependent is None:
        ai_dependent = await user_is_ai_dependent(db_pool, user_id) if db_pool else False

    pending = pending_archetype_suggestion(conversation_history) if ai_dependent else ""

    if ai_dependent and is_intake_question(user_message):
        conversation_history.append({"role": "user", "content": user_message, "kind": "question"})
        current_prompt = get_intake_prompt(min(turn, 11), user_name, ai_dependent=ai_dependent)
        reply = await answer_intake_question(user_message, current_prompt, user_name)
        if pending:
            reply = reply + "\n\n" + archetype_suggestion_message(pending)
            conversation_history.append({
                "role": "assistant",
                "content": reply,
                "kind": "archetype_suggestion",
                "suggested_archetype": pending,
            })
            return _suggestion_payload(turn, pending, reply, conversation_history, {})
        conversation_history.append({"role": "assistant", "content": reply, "kind": "question_reply"})
        return {
            "turn": turn,
            "nate_message": reply,
            "complete": False,
            "question": True,
            "conversation_history": conversation_history,
        }

    conversation_history.append({"role": "user", "content": user_message, "kind": "answer"})

    if ai_dependent and pending:
        choice = resolve_archetype_choice(user_message, pending)
        if not choice:
            message = archetype_suggestion_message(pending)
            conversation_history.append({
                "role": "assistant",
                "content": message,
                "kind": "archetype_suggestion",
                "suggested_archetype": pending,
            })
            return _suggestion_payload(11, pending, message, conversation_history, {})
        display = (choice.get("custom_name") or choice["archetype"] or "").strip()
        intake_data = {"archetype_hint": display or choice["archetype"]}
        closing = _CLOSING.replace("{name}", user_name)
        if display:
            closing = f"You chose {display}. {closing}"
        conversation_history.append({"role": "assistant", "content": closing})
        if db_pool:
            try:
                intake_data = await commit_archetype_choice(
                    user_id, choice["archetype"], choice.get("custom_text") or "",
                    conversation_history, db_pool,
                    custom_name=choice.get("custom_name") or "",
                )
                await _enroll_storyboard(user_id, intake_data, db_pool)
            except Exception as e:
                if conversation_history and conversation_history[-1].get("content") == closing:
                    conversation_history.pop()
                logger.warning("AI archetype commit failed for %s: %s", user_id, e)
                message = archetype_suggestion_message(pending)
                conversation_history.append({
                    "role": "assistant",
                    "content": message,
                    "kind": "archetype_suggestion",
                    "suggested_archetype": pending,
                })
                return _suggestion_payload(11, pending, message, conversation_history, {})
        return {
            "turn": 11,
            "nate_message": closing,
            "complete": True,
            "archetype_hint": (intake_data or {}).get("archetype_hint") or display or choice["archetype"],
            "intake_data": intake_data,
            "archetype_image_url": (intake_data or {}).get("archetype_image_url"),
            "conversation_history": conversation_history,
        }

    if turn < 11:
        next_prompt = get_intake_prompt(turn + 1, user_name, ai_dependent=ai_dependent)
        conversation_history.append({"role": "assistant", "content": next_prompt})
        return {
            "turn": turn + 1,
            "nate_message": next_prompt,
            "complete": False,
            "conversation_history": conversation_history,
        }

    if ai_dependent:
        if db_pool:
            intake_data = await extract_intake_data(
                conversation_history, db_pool, user_id,
                status="awaiting_archetype", generate_image=False, ai_dependent=True,
            )
        else:
            intake_data = _keyword_fallback_extraction(conversation_history)
        hint = (intake_data or {}).get("archetype_hint") or "explorer"
        message = archetype_suggestion_message(hint)
        conversation_history.append({
            "role": "assistant",
            "content": message,
            "kind": "archetype_suggestion",
            "suggested_archetype": hint,
        })
        return _suggestion_payload(11, hint, message, conversation_history, intake_data or {})

    intake_data = await extract_intake_data(conversation_history, db_pool, user_id)
    closing = _CLOSING.replace("{name}", user_name)
    try:
        await _enroll_storyboard(user_id, intake_data, db_pool)
    except Exception as e:
        logger.warning("SSE enrollment insert failed for %s: %s", user_id, e)
    return {
        "turn": 11,
        "nate_message": closing,
        "complete": True,
        "intake_data": intake_data,
        "archetype_image_url": (intake_data or {}).get("archetype_image_url"),
        "conversation_history": conversation_history,
    }


async def get_intake_status(user_id: str, db_pool) -> dict:
    """Check if a user has completed intake."""
    async with db_pool.acquire() as c:
        row = await c.fetchrow(
            "SELECT character_visual,cultural_context,spiritual_framework,"
            "archetype_hint,presenting_concern,wound_indicator,strength_indicator,"
            "recommended_storyboard,clinical_eligibility_estimate,safety_flags,"
            "language_notes,status,completed_at "
            "FROM sse_identity_forge WHERE user_id=$1", user_id)
    if not row or row["status"] != "complete":
        return {"completed": False, "intake_data": None}
    return {
        "completed": True,
        "intake_data": {
            "character_visual": row["character_visual"],
            "cultural_context": row["cultural_context"],
            "spiritual_framework": row["spiritual_framework"],
            "archetype_hint": row["archetype_hint"],
            "presenting_concern": row["presenting_concern"],
            "wound_indicator": row["wound_indicator"],
            "strength_indicator": row["strength_indicator"],
            "recommended_storyboard": row["recommended_storyboard"],
            "clinical_eligibility_estimate": row["clinical_eligibility_estimate"],
            "safety_flags": json.loads(row["safety_flags"]) if row["safety_flags"] else [],
            "language_notes": row["language_notes"],
            "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
        },
    }
