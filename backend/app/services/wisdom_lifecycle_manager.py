"""
Wisdom Lifecycle Manager — extraction queue → CoachN review → shared memory.

Lessons wait here until CoachN decides. See lesson_approval.py for the gate.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional
from uuid import UUID

logger = logging.getLogger(__name__)


def schedule_wisdom_extraction_after_conversation(
    db_pool,
    hardware_id: str,
    crystal_text: str,
    user_uuid_str: Optional[str],
    domain: str,
    origin_surface: str,
    confidence: float,
) -> None:
    """Fire-and-forget extraction after a new conversation crystal is forged."""

    async def _run() -> None:
        try:
            mgr = WisdomLifecycleManager(db_pool, None)
            src = "sanctuary" if origin_surface == "family_sanctuary" else "conversation"
            await mgr.extract_wisdom(
                src,
                crystal_text,
                user_id=user_uuid_str,
                domain=domain,
                confidence=float(confidence),
            )
        except Exception as e:
            logger.debug("wisdom extraction after conversation (non-fatal): %s", e)

    try:
        asyncio.get_running_loop().create_task(_run())
    except RuntimeError:
        logger.debug("schedule_wisdom_extraction_after_conversation: no running loop")


class WisdomLifecycleManager:
    def __init__(self, db_pool, night_school=None):
        self.db = db_pool
        self.night_school = night_school

    def _parse_user_uuid(self, user_id: Optional[str]) -> Optional[UUID]:
        if not user_id:
            return None
        try:
            return UUID(str(user_id).strip())
        except (ValueError, TypeError):
            return None

    async def extract_wisdom(
        self,
        source: str,
        content: str,
        user_id: str = None,
        domain: str = "clinical",
        confidence: float = 0.5,
        session_id: str = None,
        family_id: str = None,
    ) -> Optional[str]:
        """
        Extract a wisdom entry from a therapeutic interaction.
        Sources include: sanctuary, coaching, assessment, session_summary,
        conversation, classroom.

        The same text for the same client is queued once, whatever was decided
        about it. Several features report one coach note, sometimes shortened or
        without naming the client, and CoachN should be asked about it once.
        """
        if not self.db or not (content or "").strip():
            return None
        uid = self._parse_user_uuid(user_id)
        sid = self._parse_user_uuid(session_id)
        fid = self._parse_user_uuid(family_id)
        insight_type = f"wisdom_{(source or 'unknown')[:40]}"
        eff = float(confidence)
        text = (content or "").strip()[:20000]
        try:
            async with self.db.acquire() as conn:
                known = await conn.fetchrow(
                    """
                    SELECT id::text AS id, status, LENGTH(content) AS size, user_id
                    FROM wisdom_extractions
                    WHERE extracted_at > NOW() - INTERVAL '30 days'
                      AND (status <> 'absorbed' OR absorbed_by = 'CoachN')
                      AND (LEFT(content, 2000) = LEFT($1::text, 2000)
                           OR content = 'Session notes: ' || LEFT($1::text, 500))
                      AND COALESCE(user_id, $2::uuid) IS NOT DISTINCT FROM COALESCE($2::uuid, user_id)
                    ORDER BY extracted_at ASC LIMIT 1
                    """,
                    text, uid,
                )
                if known:
                    if known["status"] == "pending" and (
                        len(text) > known["size"] or (uid and not known["user_id"])
                    ):
                        await conn.execute(
                            """
                            UPDATE wisdom_extractions
                            SET content = CASE WHEN LENGTH($2::text) > LENGTH(content)
                                               THEN $2::text ELSE content END,
                                user_id = COALESCE(user_id, $3::uuid)
                            WHERE id = $1::uuid AND status = 'pending'
                            """,
                            known["id"], text, uid,
                        )
                    return known["id"]
                row = await conn.fetchrow(
                    """
                    INSERT INTO wisdom_extractions (
                        user_id, family_id, session_id, insight_type, content,
                        effectiveness_score, source, domain, confidence, status
                    )
                    VALUES ($1, $2, $3, $4, $5, $6::double precision, $7, $8, $9::double precision, 'pending')
                    RETURNING id::text
                    """,
                    uid,
                    fid,
                    sid,
                    insight_type,
                    text,
                    eff,
                    (source or "unknown")[:64],
                    (domain or "clinical")[:64],
                    eff,
                )
                return row["id"] if row else None
        except Exception as e:
            logger.warning("extract_wisdom failed: %s", e)
            return None

    async def absorb_wisdom(
        self,
        extraction_id: str,
        absorbed_by: str = "system",
        approver: Optional[Dict[str, Any]] = None,
        approved_text: Optional[str] = None,
    ) -> bool:
        """
        Share a lesson. Works only with CoachN's signed-in profile and the text
        CoachN approved; ``absorbed_by`` is a label and grants nothing.
        """
        from app.services.lesson_approval import (
            LessonApprovalDenied, LessonApprovalError, LessonReviewUnavailable, approve_lesson,
        )

        if not self.db or not extraction_id:
            return False
        try:
            result = await approve_lesson(self.db, approver, extraction_id, approved_text)
            return bool(result["approved"])
        except LessonApprovalDenied:
            logger.warning("absorb_wisdom refused: only CoachN can approve (asked by %s)", absorbed_by)
        except (LessonApprovalError, LessonReviewUnavailable) as e:
            logger.warning("absorb_wisdom not approved: %s", e)
        except Exception as e:
            logger.warning("absorb_wisdom failed: %s", type(e).__name__)
        return False

    async def reject_wisdom(
        self,
        extraction_id: str,
        rejected_by: str,
        reason: str,
    ) -> bool:
        if not self.db or not extraction_id:
            return False
        try:
            eid = UUID(str(extraction_id).strip())
        except (ValueError, TypeError):
            return False
        try:
            async with self.db.acquire() as conn:
                rid = await conn.fetchval(
                    """
                    UPDATE wisdom_extractions
                    SET status = 'rejected',
                        rejection_reason = $2,
                        absorbed_by = $3
                    WHERE id = $1 AND status = 'pending'
                    RETURNING id
                    """,
                    eid,
                    (reason or "")[:4000],
                    (rejected_by or "admin")[:256],
                )
                return rid is not None
        except Exception as e:
            logger.warning("reject_wisdom failed: %s", e)
            return False

    async def get_extraction_queue(self, status: str = "pending") -> List[Dict[str, Any]]:
        if not self.db:
            return []
        st = (status or "pending").lower()
        if st not in ("pending", "absorbed", "rejected", "expired"):
            st = "pending"
        try:
            from app.services.lesson_approval import _LESSON_COLUMNS, _client_of, _load_names, redact_draft

            names = await _load_names(self.db)
            async with self.db.acquire() as conn:
                rows = await conn.fetch(
                    f"""
                    SELECT {_LESSON_COLUMNS}, w.absorbed_at, w.absorbed_by,
                           w.night_school_entry_id, w.rejection_reason
                    FROM wisdom_extractions w
                    LEFT JOIN users u ON u.id = w.user_id
                    WHERE w.status = $1
                    ORDER BY w.extracted_at ASC
                    LIMIT 500
                    """,
                    st,
                )
            out: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["content"] = redact_draft(d["content"], _client_of(r), names)
                for private in ("user_id", "username", "hardware_id", "name"):
                    d.pop(private, None)
                for k, v in list(d.items()):
                    if hasattr(v, "isoformat"):
                        d[k] = v.isoformat()
                out.append(d)
            return out
        except Exception as e:
            logger.warning("get_extraction_queue failed: %s", e)
            return []

    async def auto_absorb_high_confidence(self) -> int:
        """
        Store aged lessons in the private memory of the client they came from.

        Approves nothing. The rows stay pending for CoachN, and rows without a
        source client are left alone because they have no private owner. The age
        and confidence tiers are the ones used when this job still approved.
        """
        if not self.db:
            return 0
        try:
            from app.services.lesson_approval import keep_private_copy, tag_ai_lessons

            async with self.db.acquire() as conn:
                await tag_ai_lessons(conn)
                rows = await conn.fetch(
                    """
                    SELECT id::text AS id, user_id, content, domain, source, crystal_id
                    FROM wisdom_extractions
                    WHERE status = 'pending'
                      AND user_id IS NOT NULL
                      AND crystal_id IS NULL
                      AND (
                        (confidence > 0.8 AND extracted_at < NOW() - INTERVAL '24 hours')
                        OR (
                          confidence >= 0.5
                          AND extracted_at < NOW() - INTERVAL '72 hours'
                          AND source IN ('sanctuary', 'coaching', 'classroom', 'assessment')
                        )
                      )
                    ORDER BY confidence DESC, extracted_at ASC
                    LIMIT 20
                    """
                )
            n = 0
            for r in rows:
                if await keep_private_copy(self.db, r):
                    n += 1
            if n:
                logger.info("auto_absorb_high_confidence: %s lesson(s) stored privately, none shared", n)
            return n
        except Exception as e:
            logger.warning("auto_absorb_high_confidence failed: %s", e)
            return 0
