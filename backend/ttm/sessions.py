"""Pairing codes, devices and refresh tokens. Only SHA-256 hashes of codes and refresh tokens are stored.

Flow: the owner creates a one-time code (CLI ``python -m ttm.pairing`` or, from an already paired phone, POST /v1/auth/pair-code) ->
the new device redeems it at POST /v1/auth/pair -> it gets a short-lived access token plus a refresh token that rotates on every use.
Presenting an old (already rotated) refresh token means it was copied: that device is revoked.
"""
import hashlib
import hmac
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone

from . import db, tokens
from .config import settings

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # no 0/O, 1/I/L
CODE_LEN = 10
CODE_TTL = 600
REFRESH_GRACE = 60      # seconds an already-rotated refresh token may be retried


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.isoformat()


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def normalize_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def default_uid() -> str:
    """The uid that owns this server's data: the single existing owner (so a pre-signed-auth install keeps its conversations), else new."""
    from . import auth  # late: auth imports this module
    owners = auth._read_paired() | auth._db_uids()
    owners |= {r["uid"] for r in _rows("SELECT DISTINCT uid FROM devices WHERE revoked_at IS NULL")}
    owners = {u for u in owners if not u.startswith("_")}
    return next(iter(owners)) if len(owners) == 1 else uuid.uuid4().hex


def _rows(q, args=()):
    with db._lock:
        return db.conn().execute(q, args).fetchall()


def create_pair_code(uid: str | None = None, label: str = "", ttl: int = CODE_TTL) -> tuple[str, str]:
    """Returns (display_code, uid). Display form is XXXXX-XXXXX."""
    uid = uid or default_uid()
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
    now = _now()
    with db.tx() as c:
        c.execute("DELETE FROM pair_codes WHERE expires_at < ?", (_iso(now - timedelta(days=1)),))     # tidy old rows
        c.execute("INSERT INTO pair_codes(hash,uid,label,created_at,expires_at) VALUES(?,?,?,?,?)",
                  (_h(raw), uid, label[:80], _iso(now), _iso(now + timedelta(seconds=ttl))))
    return f"{raw[:5]}-{raw[5:]}", uid


def _bundle(uid, did, refresh):
    return {"access_token": tokens.issue_access(uid, did), "refresh_token": refresh, "token_type": "Bearer",
            "expires_in": settings.access_ttl, "uid": uid, "device_id": did}


def redeem(code: str, device_name: str) -> dict | None:
    """Exchange a one-time code for a device session. Atomic: a code can never be used twice."""
    now = _now()
    refresh = secrets.token_urlsafe(32)
    did = uuid.uuid4().hex
    with db.tx() as c:
        row = c.execute("SELECT uid FROM pair_codes WHERE hash=? AND used_at IS NULL AND expires_at > ?",
                        (_h(normalize_code(code)), _iso(now))).fetchone()
        if not row:
            return None
        c.execute("UPDATE pair_codes SET used_at=? WHERE hash=?", (_iso(now), _h(normalize_code(code))))
        c.execute("INSERT INTO devices(id,uid,name,created_at,last_seen,refresh_hash,refresh_expires) VALUES(?,?,?,?,?,?,?)",
                  (did, row["uid"], (device_name or "device")[:80], _iso(now), _iso(now), _h(refresh),
                   _iso(now + timedelta(seconds=settings.refresh_ttl))))
        uid = row["uid"]
    return _bundle(uid, did, refresh)


def refresh(refresh_token: str) -> dict | None:
    """Rotate: new refresh token + new access token. Returns None if unknown/expired/revoked. A reused old token revokes the device."""
    h, now = _h(refresh_token), _now()
    new = secrets.token_urlsafe(32)
    with db.tx() as c:
        d = c.execute("SELECT * FROM devices WHERE refresh_hash=?", (h,)).fetchone()
        if d is None:
            d = c.execute("SELECT * FROM devices WHERE prev_refresh_hash=?", (h,)).fetchone()
            if d is None:
                return None
            # The holder already rotated past this token. Within a short grace it is a lost response being retried (flaky mobile
            # network): re-rotate. Later than that, assume the token was copied and revoke the device.
            if d["revoked_at"] or not d["rotated_at"] or (now - datetime.fromisoformat(d["rotated_at"])).total_seconds() > REFRESH_GRACE:
                c.execute("UPDATE devices SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (_iso(now), d["id"]))
                return None
        if d["revoked_at"] or d["refresh_expires"] < _iso(now):
            return None
        c.execute("UPDATE devices SET prev_refresh_hash=?, rotated_at=?, refresh_hash=?, refresh_expires=?, last_seen=? WHERE id=?",
                  (h, _iso(now), _h(new), _iso(now + timedelta(seconds=settings.refresh_ttl)), _iso(now), d["id"]))
    return _bundle(d["uid"], d["id"], new)


def is_active(device_id: str) -> bool:
    rows = _rows("SELECT 1 FROM devices WHERE id=? AND revoked_at IS NULL", (device_id,))
    return bool(rows)


def touch(device_id: str):
    """last_seen, at most once a minute per device (cheap enough to call per request)."""
    now = time.time()
    if now - _touched.get(device_id, 0) < 60:
        return
    _touched[device_id] = now
    with db.tx() as c:
        c.execute("UPDATE devices SET last_seen=? WHERE id=?", (_iso(_now()), device_id))


_touched: dict[str, float] = {}


def list_devices(uid: str) -> list[dict]:
    return [{"id": r["id"], "name": r["name"], "created_at": r["created_at"], "last_seen": r["last_seen"], "revoked": bool(r["revoked_at"])}
            for r in _rows("SELECT * FROM devices WHERE uid=? ORDER BY created_at", (uid,))]


def revoke(uid: str, device_id: str) -> bool:
    with db.tx() as c:
        return c.execute("UPDATE devices SET revoked_at=? WHERE id=? AND uid=? AND revoked_at IS NULL",
                         (_iso(_now()), device_id, uid)).rowcount > 0


def revoke_all(uid: str) -> int:
    with db.tx() as c:
        return c.execute("UPDATE devices SET revoked_at=? WHERE uid=? AND revoked_at IS NULL", (_iso(_now()), uid)).rowcount
