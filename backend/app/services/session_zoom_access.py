"""Zoom access follows payment.

A priced session that is still unpaid does not get a meeting. A meeting that
already exists is deleted, and the stored join and host links are cleared.
Waived, zero-price, and collect-later sessions keep the meeting at schedule time.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_OPEN = (
    "('CANCELLED', 'RESCHEDULED', 'CANCELLED_BY_GOOGLE', 'CANCELED', 'DECLINED')"
)


def defer_zoom_until_paid(session: Optional[Dict[str, Any]]) -> bool:
    """True when this session must not have a Zoom meeting yet."""
    session = session or {}
    if str(session.get("session_type") or "").strip().lower() == "consultation":
        return False
    flag = session.get("collect_later")
    sd = session.get("session_data")
    if isinstance(sd, str):
        try:
            import json
            sd = json.loads(sd)
        except Exception:
            sd = {}
    if isinstance(sd, dict) and flag in (None, "", False):
        flag = sd.get("collect_later")
    if flag is True or str(flag).strip().lower() in ("true", "1", "yes"):
        return False
    pay = str(session.get("payment_status") or "").strip().lower()
    if pay in ("waived", "paid"):
        return False
    try:
        price = int(session.get("price_cents") or 0)
    except (TypeError, ValueError):
        price = 0
    return price > 0


def _zoom_enabled() -> bool:
    return os.environ.get("ENABLE_ZOOM", "").strip().lower() in ("true", "1", "yes")


async def _delete_meeting(meeting_id: str) -> bool:
    """True when the meeting is gone (deleted now, or already gone)."""
    mid = (meeting_id or "").strip()
    if not mid:
        return True
    if not _zoom_enabled():
        return False
    try:
        from app.services.zoom_client import ZoomClient
        await ZoomClient.from_env().delete_meeting(meeting_id=mid)
        return True
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        text = str(exc)
        if status == 404 or "404" in text or "3001" in text:
            return True
        logger.warning("zoom revoke failed for meeting %s: %s", mid, type(exc).__name__)
        return False


async def _clear_zoom_columns(conn, row_id) -> None:
    await conn.execute(
        """UPDATE coaching_sessions
              SET zoom_link = '',
                  zoom_meeting_id = '',
                  zoom_host_url = '',
                  updated_at = NOW()
            WHERE id = $1""",
        row_id,
    )


async def _refresh_calendar(pool, row: Dict[str, Any], *, cleared: bool) -> None:
    if pool is None:
        return
    try:
        from app.services.google_calendar_session_sync import sync_session_for_participants
        payload = dict(row)
        if cleared:
            payload["zoom_link"] = ""
            payload["zoom_join_url"] = ""
            payload["join_url"] = ""
            payload["zoom_host_url"] = ""
        await sync_session_for_participants(pool, payload, action="update")
    except Exception as exc:
        logger.warning("zoom calendar refresh failed: %s", type(exc).__name__)


async def revoke_zoom_until_paid(conn, pool=None) -> int:
    """Delete meetings on priced sessions that are not paid yet."""
    rows = await conn.fetch(
        f"""SELECT id, session_id, coach_id, client_id, client_name,
                  session_type, scheduled_start, scheduled_end, notes,
                  zoom_meeting_id, zoom_link, zoom_host_url,
                  google_event_id, google_etag
             FROM coaching_sessions
            WHERE LOWER(COALESCE(payment_status, '')) = 'pending'
              AND COALESCE(price_cents, 0) > 0
              AND LOWER(COALESCE(session_type, '')) <> 'consultation'
              AND COALESCE(session_data->>'collect_later', '') NOT IN ('true', '1', 'yes')
              AND COALESCE(zoom_meeting_id, '') <> ''
              AND UPPER(COALESCE(status, '')) NOT IN {_OPEN}"""
    )
    cleared = 0
    for row in rows:
        if not await _delete_meeting(str(row["zoom_meeting_id"] or "")):
            continue
        await _clear_zoom_columns(conn, row["id"])
        await _refresh_calendar(pool, dict(row), cleared=True)
        cleared += 1
        logger.info("zoom revoked until paid: %s", row["session_id"])
    return cleared


async def revoke_zoom_for_closed(conn, pool=None) -> int:
    """Delete a meeting that survived a cancel, decline, or refund."""
    rows = await conn.fetch(
        f"""SELECT id, session_id, coach_id, client_id, client_name,
                  session_type, scheduled_start, scheduled_end, notes,
                  zoom_meeting_id, zoom_link, zoom_host_url,
                  google_event_id, google_etag
             FROM coaching_sessions
            WHERE COALESCE(zoom_meeting_id, '') <> ''
              AND (
                    LOWER(COALESCE(payment_status, '')) IN ('cancelled', 'refunded')
                 OR UPPER(COALESCE(status, '')) IN {_OPEN}
              )"""
    )
    cleared = 0
    for row in rows:
        if not await _delete_meeting(str(row["zoom_meeting_id"] or "")):
            continue
        await _clear_zoom_columns(conn, row["id"])
        await _refresh_calendar(pool, dict(row), cleared=True)
        cleared += 1
        logger.info("zoom revoked on closed session: %s", row["session_id"])
    return cleared


async def revoke_zoom_for_session(conn, session: Dict[str, Any], pool=None) -> bool:
    """Delete the meeting for one session. Used on refund and cancel."""
    sid = str((session or {}).get("session_id") or "").strip()
    if not sid:
        return False
    row = await conn.fetchrow(
        """SELECT id, session_id, coach_id, client_id, client_name,
                  session_type, scheduled_start, scheduled_end, notes,
                  zoom_meeting_id, zoom_link, zoom_host_url,
                  google_event_id, google_etag
             FROM coaching_sessions
            WHERE session_id = $1""",
        sid,
    )
    if not row:
        return False
    mid = str(row["zoom_meeting_id"] or "").strip()
    if not mid:
        return True
    if not await _delete_meeting(mid):
        return False
    await _clear_zoom_columns(conn, row["id"])
    session["zoom_link"] = ""
    session["zoom_meeting_id"] = ""
    session["zoom_host_url"] = ""
    await _refresh_calendar(pool, dict(row), cleared=True)
    return True


async def ensure_zoom_for_paid(conn, pool=None) -> int:
    """Create the meeting once payment has landed and none exists yet."""
    if not _zoom_enabled():
        return 0
    rows = await conn.fetch(
        f"""SELECT id, session_id, coach_id, client_id, client_name,
                  session_type, scheduled_start, scheduled_end, notes,
                  google_event_id, google_etag
             FROM coaching_sessions
            WHERE LOWER(COALESCE(payment_status, '')) = 'paid'
              AND COALESCE(zoom_meeting_id, '') = ''
              AND UPPER(COALESCE(status, '')) NOT IN {_OPEN}
              AND COALESCE(scheduled_start, scheduled_at) > NOW() - INTERVAL '2 hours'"""
    )
    made = 0
    for row in rows:
        if await _create_for_row(conn, dict(row), pool):
            made += 1
    return made


async def _create_for_row(conn, row: Dict[str, Any], pool=None) -> bool:
    start = row.get("scheduled_start")
    end = row.get("scheduled_end")
    dur = 50
    try:
        if start and end and end > start:
            dur = max(5, int((end - start).total_seconds() / 60))
    except Exception:
        dur = 50
    start_iso = start.isoformat() if hasattr(start, "isoformat") else str(start or "")
    topic = f"Session: {row.get('client_name') or row.get('session_id')}"
    try:
        from app.services.zoom_client import ZoomClient
        meeting = await ZoomClient.from_env().create_meeting(
            topic=topic,
            start_time_iso=start_iso,
            duration_minutes=dur,
            agenda=str(row.get("notes") or ""),
        )
    except Exception as exc:
        logger.warning("zoom create after payment failed for %s: %s", row.get("session_id"), type(exc).__name__)
        return False
    join_url = str((meeting or {}).get("join_url") or "")
    host_url = str((meeting or {}).get("start_url") or "")
    mid = str((meeting or {}).get("id") or "")
    if not join_url or not mid:
        return False
    await conn.execute(
        """UPDATE coaching_sessions
              SET zoom_link = $2,
                  zoom_host_url = $3,
                  zoom_meeting_id = $4,
                  updated_at = NOW()
            WHERE id = $1
              AND COALESCE(zoom_meeting_id, '') = ''""",
        row["id"], join_url, host_url, mid,
    )
    row["zoom_link"] = join_url
    row["zoom_host_url"] = host_url
    row["zoom_meeting_id"] = mid
    await _refresh_calendar(pool, row, cleared=False)
    logger.info("zoom created after payment: %s", row.get("session_id"))
    return True
