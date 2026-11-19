"""Signed-auth endpoints. /pair and /refresh are public (they ARE the sign-in) and rate-limited; the rest need a valid token."""
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import ratelimit, sessions

log = logging.getLogger("ttm.auth")
router = APIRouter()


def _err(detail, code):
    return JSONResponse({"detail": detail}, status_code=code)


def _client(request: Request) -> str:
    return request.client.host if request.client else "?"


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
        return b if isinstance(b, dict) else {}
    except Exception:
        return {}


@router.post("/v1/auth/pair")
async def pair(request: Request):
    """{code, device_name} -> {access_token, refresh_token, expires_in, uid, device_id}"""
    who = _client(request)
    if ratelimit.blocked(who):
        return _err("too many attempts, wait a few minutes", 429)
    b = await _body(request)
    out = sessions.redeem(str(b.get("code", "")), str(b.get("device_name", "")))
    if not out:
        ratelimit.fail(who)
        log.warning("auth: pairing failed from %s", who)
        return _err("invalid or expired code", 401)
    log.warning("auth: paired device %s (%s) for uid %s...", out["device_id"][:8], str(b.get("device_name", ""))[:30], out["uid"][:6])
    return out


@router.post("/v1/auth/refresh")
async def refresh(request: Request):
    """{refresh_token} -> a fresh token set. The old refresh token stops working."""
    who = _client(request)
    if ratelimit.blocked(who):
        return _err("too many attempts, wait a few minutes", 429)
    out = sessions.refresh(str((await _body(request)).get("refresh_token", "")))
    if not out:
        ratelimit.fail(who)
        return _err("invalid, expired or revoked refresh token", 401)
    return out


@router.post("/v1/auth/pair-code")
async def new_pair_code(request: Request):
    """From an already signed-in device: a one-time code (10 min) to pair another phone to the SAME account."""
    b = await _body(request)
    code, _uid = sessions.create_pair_code(request.state.uid, str(b.get("label", "")))
    return {"code": code, "expires_in": sessions.CODE_TTL}


@router.get("/v1/auth/devices")
async def devices(request: Request):
    cur = getattr(request.state, "did", None)
    return [{**d, "current": d["id"] == cur} for d in sessions.list_devices(request.state.uid)]


@router.delete("/v1/auth/devices/{did}")
async def revoke_device(did: str, request: Request):
    return {"status": "ok"} if sessions.revoke(request.state.uid, did) else _err("not found", 404)


@router.post("/v1/auth/logout")
async def logout(request: Request):
    did = getattr(request.state, "did", None)
    if did:
        sessions.revoke(request.state.uid, did)
    return {"status": "ok"}
