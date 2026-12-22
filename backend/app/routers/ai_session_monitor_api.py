"""Signed session-monitor links.

CoachN and the Head of Household each have one route.
The email token is checked first. The summary opens only after that person signs in.
"""

from __future__ import annotations

import html
import time
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.services.ai_session_monitor import verify_viewer_token
from app.services.api_server import get_current_user

router = APIRouter(prefix="/api/ai-session-monitor", tags=["ai-session-monitor"])

_FAILS: dict = {}
_FAIL_LIMIT = 8
_FAIL_WINDOW = 600


def _monitor(request: Request):
    monitor = getattr(request.app.state, "ai_session_monitor", None)
    if monitor is None:
        return None
    return monitor


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for") or ""
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host or ""
    return ""


def _limited(ip: str) -> bool:
    now = time.time()
    count, start = _FAILS.get(ip, (0, now))
    if now - start > _FAIL_WINDOW:
        return False
    return count >= _FAIL_LIMIT


def _mark_fail(ip: str) -> None:
    now = time.time()
    count, start = _FAILS.get(ip, (0, now))
    if now - start > _FAIL_WINDOW:
        _FAILS[ip] = (1, now)
    else:
        _FAILS[ip] = (count + 1, start)


def _clear_fail(ip: str) -> None:
    _FAILS.pop(ip, None)


def _viewer_from_cookie(request: Request, audience: str) -> Optional[str]:
    raw = request.cookies.get("ai_monitor_viewer") or ""
    parsed = verify_viewer_token(raw)
    if not parsed:
        return None
    username, cookie_audience = parsed
    if cookie_audience != audience:
        return None
    return username


def _sign_in_page(audience: str, token: str, message: str = "") -> str:
    who = "CoachN" if audience == "coach" else "Head of Household"
    note = f"<p>{html.escape(message)}</p>" if message else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Sign in</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
</head><body>
<h1>Sign in</h1>
<p>Sign in as the {html.escape(who)} to open this notice.</p>
{note}
<form method="post">
<label>Username <input name="username" autocomplete="username" required></label>
<label>Password <input name="password" type="password" autocomplete="current-password" required></label>
<input type="hidden" name="token" value="{html.escape(token, quote=True)}">
<button type="submit">Sign in</button>
</form>
</body></html>"""


def _summary_page(page: dict) -> str:
    points = page.get("key_points") or []
    items = "".join(f"<li>{html.escape(str(item))}</li>" for item in points) or "<li>None</li>"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(page.get("event") or "Notice")}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
</head><body>
<p>{html.escape(page.get("event") or "")}</p>
<p>Tokens left: {int(page.get("tokens_left") or 0)}</p>
<h2>Summary</h2>
<pre>{html.escape(page.get("summary") or "")}</pre>
<h2>Key points</h2>
<ul>{items}</ul>
</body></html>"""


def _html(body: str, status: int = 200) -> HTMLResponse:
    response = HTMLResponse(body, status_code=status)
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _with_cookie(response: HTMLResponse, viewer_token: str) -> HTMLResponse:
    response.set_cookie(
        "ai_monitor_viewer",
        viewer_token,
        max_age=8 * 3600,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/api/ai-session-monitor",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


async def _show(request: Request, audience: str, token: str) -> HTMLResponse:
    monitor = _monitor(request)
    if monitor is None or not token:
        return _html("This link is not valid.", 404)
    if not await monitor.token_is_valid(token, audience):
        return _html("This link is not valid.", 404)
    viewer = _viewer_from_cookie(request, audience)
    if viewer:
        page = await monitor.page_for_viewer(token, audience, viewer)
        if page:
            return _html(_summary_page(page))
    return _html(_sign_in_page(audience, token))


async def _submit(request: Request, audience: str) -> HTMLResponse:
    monitor = _monitor(request)
    form = await request.form()
    token = str(form.get("token") or request.query_params.get("token") or "")
    username = str(form.get("username") or "")
    password = str(form.get("password") or "")
    if monitor is None or not token:
        return _html("This link is not valid.", 404)
    if not await monitor.token_is_valid(token, audience):
        return _html("This link is not valid.", 404)
    ip = _client_ip(request)
    if _limited(ip):
        return _html(_sign_in_page(audience, token, "Try again later."), 429)
    from app.services.ai_session_monitor import make_viewer_token

    page = await monitor.sign_in(token, audience, username, password)
    if not page:
        _mark_fail(ip)
        return _html(_sign_in_page(audience, token, "Sign-in failed."), 401)
    _clear_fail(ip)
    viewer = make_viewer_token(username.strip(), audience)
    return _with_cookie(_html(_summary_page(page)), viewer)


@router.get("/coach")
async def coach_notice(request: Request, token: str = ""):
    return await _show(request, "coach", token or request.query_params.get("token") or "")


@router.post("/coach")
async def coach_sign_in(request: Request):
    return await _submit(request, "coach")


@router.get("/household")
async def household_notice(request: Request, token: str = ""):
    return await _show(request, "hoh", token or request.query_params.get("token") or "")


@router.post("/household")
async def household_sign_in(request: Request):
    return await _submit(request, "hoh")


@router.post("/end")
async def end_little_nate_chat(request: Request, user: dict = Depends(get_current_user)):
    """End the open Little Nate chat for an AI dependent. Quiet expiry also ends it."""
    monitor = _monitor(request)
    if monitor is None:
        return JSONResponse({"status": "ok", "ended": False})
    identity = (user or {}).get("username") or (user or {}).get("hardware_id") or ""
    result = await monitor.end_chat(identity, reason="explicit")
    if not result.get("status"):
        result["status"] = "ok"
    return result
