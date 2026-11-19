"""Signed access tokens (JWT, EdDSA/Ed25519). The private key lives only on this server: $TTM_DATA_DIR/auth_ed25519.pem, mode 0600.
Back it up with the database; losing it just signs every device out (they pair again)."""
import logging
import os
import threading
import time
import uuid
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .config import settings

log = logging.getLogger("ttm.tokens")
ISSUER = "ttm"
AUDIENCE = "ttm-api"
_lock = threading.Lock()
_cache: dict[str, Ed25519PrivateKey] = {}


def _key_path() -> Path:
    return Path(settings.auth_key_file) if settings.auth_key_file else settings.data_dir / "auth_ed25519.pem"


def _key() -> Ed25519PrivateKey:
    path = _key_path()
    with _lock:
        k = _cache.get(str(path))
        if k is None:
            if path.exists():
                k = serialization.load_pem_private_key(path.read_bytes(), password=None)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                k = Ed25519PrivateKey.generate()
                pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(pem)
                log.warning("auth: generated a new signing key at %s", path)
            _cache[str(path)] = k
        return k


def issue_access(uid: str, device_id: str, ttl: int | None = None) -> str:
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": AUDIENCE, "sub": uid, "did": device_id, "iat": now, "exp": now + (ttl or settings.access_ttl),
              "jti": uuid.uuid4().hex}
    return jwt.encode(claims, _key(), algorithm="EdDSA")


def verify_access(token: str) -> dict | None:
    """Claims if the token is a valid, unexpired token signed by this server, else None."""
    try:
        return jwt.decode(token, _key().public_key(), algorithms=["EdDSA"], audience=AUDIENCE, issuer=ISSUER,
                          options={"require": ["exp", "sub", "did", "iat"]})
    except jwt.PyJWTError:
        return None


def token_alg(token: str) -> str | None:
    try:
        return jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError:
        return None
