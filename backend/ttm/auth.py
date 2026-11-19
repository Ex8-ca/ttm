"""Authentication.

SIGNED auth (always on): devices pair with a one-time code and get Ed25519-signed access tokens + rotating refresh tokens
(tokens.py, sessions.py, auth_routes.py). A signed token proves the server issued it, so the uid in it is trusted.

DEV mode (TTM_DEV_AUTH=1, the default until the app speaks signed auth) accepts the *unsigned* token that the Firebase Auth emulator issues to the dev
app build and trusts its uid. Real signed-token auth for release builds is NOT implemented yet - see ../README.md.

Because the uid is chosen by the client, an unsigned token proves nothing on its own. So the server pins who may use it:

1. ``TTM_ALLOWED_UIDS`` (comma separated) - explicit allowlist. Use a long random uid in the app build; the uid then acts as a
   shared secret.
2. Otherwise, pairing: the uids that already own data in the database are trusted, and if there are none the FIRST uid to sign
   in is pinned (``$TTM_DATA_DIR/paired_uids``). Anyone else gets 401. Delete that file to pair a different phone.
3. ``TTM_PAIRING=open`` restores the old "any uid" behaviour. Only for a throwaway server on a trusted network.
"""
import base64
import hmac
import json
import logging
import os
import threading
import time

from fastapi import HTTPException, Request, WebSocket

from . import sessions, tokens
from .config import settings

log = logging.getLogger("ttm.auth")
MAX_UID_LEN = 128
_pair_lock = threading.Lock()


def _paired_file():
    return settings.data_dir / "paired_uids"


def _read_paired() -> set[str]:
    try:
        return {ln.strip() for ln in _paired_file().read_text().splitlines() if ln.strip()}
    except FileNotFoundError:
        return set()


def _db_uids() -> set[str]:
    """Uids that already own data (so an existing install keeps working after upgrading)."""
    from . import db  # local import: db imports config, keep auth importable without opening the database
    try:
        with db._lock:
            rows = db.conn().execute("SELECT uid FROM conversations UNION SELECT uid FROM kv UNION SELECT uid FROM chat_sessions").fetchall()
        return {r[0] for r in rows if not r[0].startswith("_")}   # "_server" etc. are internal namespaces, not people
    except Exception:
        log.exception("could not read existing uids from the database")
        return set()


def _pin(uid: str) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(_paired_file(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(uid + "\n")


def uid_allowed(uid: str) -> bool:
    """May this (unverified) uid use the server? See the module docstring for the rules."""
    if not uid or len(uid) > MAX_UID_LEN or uid.startswith("_"):   # leading "_" is reserved for internal namespaces
        return False
    if settings.pairing == "open":
        return True
    if settings.allowed_uids:
        return any(hmac.compare_digest(uid.encode(), a.encode()) for a in settings.allowed_uids)
    with _pair_lock:
        trusted = _read_paired()
        if not trusted:
            trusted = _db_uids()
            if trusted:  # existing install: adopt its owners
                for u in sorted(trusted):
                    _pin(u)
                log.warning("auth: pinned existing uid(s) from the database as paired: %d", len(trusted))
        if not trusted:  # brand new server: first sign-in becomes the owner
            _pin(uid)
            log.warning("auth: paired first uid %s...; other uids are now refused (delete %s to re-pair)", uid[:6], _paired_file())
            return True
        return any(hmac.compare_digest(uid.encode(), t.encode()) for t in trusted)


def _uid_from_token(token: str):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        j = json.loads(base64.urlsafe_b64decode(payload))
        exp = j.get("exp")
        if isinstance(exp, (int, float)) and exp < time.time():
            return None
        uid = j.get("user_id") or j.get("uid") or j.get("sub")
        return uid if isinstance(uid, str) else None
    except Exception:
        return None


def auth_info(headers) -> tuple[str, str | None] | None:
    """(uid, device_id) for a valid Authorization header, else None. device_id is None for dev tokens.

    The token's own header decides the path, so an unsigned token can never be checked as (or smuggled past) a signed one:
    alg=EdDSA -> must verify against this server's key and belong to a non-revoked device; alg=none -> dev auth only, if enabled."""
    h = headers.get("authorization", "")
    if not h.lower().startswith("bearer "):
        return None
    token = h[7:].strip()
    alg = tokens.token_alg(token)
    if alg == "EdDSA":
        claims = tokens.verify_access(token)
        if not claims or not sessions.is_active(claims["did"]):
            return None
        sessions.touch(claims["did"])
        return claims["sub"], claims["did"]
    if alg == "none" and settings.dev_auth:
        uid = _uid_from_token(token)
        if uid and uid_allowed(uid):
            return uid, None
    return None


def uid_from_headers(headers) -> str | None:
    info = auth_info(headers)
    return info[0] if info else None


async def current_uid(request: Request) -> str:
    uid = uid_from_headers(request.headers)
    if not uid:
        raise HTTPException(401, "unauthorized")
    return uid


async def ws_uid(ws: WebSocket) -> str | None:
    return uid_from_headers(ws.headers)
