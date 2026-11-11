"""Authentication.

DEV mode (TTM_DEV_AUTH=1, default for now): accepts the *unsigned* token that the Firebase Auth emulator issues to the dev
app build and trusts its uid. That is only safe on a private network (tailnet / LAN). Real account auth for release builds
is NOT implemented yet - see ../README.md.
"""
import base64
import json

from fastapi import HTTPException, Request, WebSocket

from .config import settings


def _uid_from_token(token: str):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        j = json.loads(base64.urlsafe_b64decode(payload))
        return j.get("user_id") or j.get("uid") or j.get("sub")
    except Exception:
        return None


def uid_from_headers(headers) -> str | None:
    h = headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        return None
    token = h[7:].strip()
    if not settings.dev_auth:
        return None  # TODO(release): verify a real signed token
    uid = _uid_from_token(token)
    if uid and settings.allowed_uids and uid not in settings.allowed_uids:
        return None
    return uid


async def current_uid(request: Request) -> str:
    uid = uid_from_headers(request.headers)
    if not uid:
        raise HTTPException(401, "unauthorized")
    return uid


async def ws_uid(ws: WebSocket) -> str | None:
    return uid_from_headers(ws.headers)
