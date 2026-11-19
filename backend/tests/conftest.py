"""Test setup: every test gets its own empty data dir and a fresh SQLite connection."""
import base64
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ttm import db  # noqa: E402
from ttm.config import settings  # noqa: E402


def make_token(uid="alice", exp_in=3600):
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return b({"alg": "none", "typ": "JWT"}) + "." + b({"uid": uid, "exp": int(time.time()) + exp_in}) + "."


@pytest.fixture(autouse=True)
def fresh_state(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "db_path", tmp_path / "ttm.db")
    monkeypatch.setattr(settings, "voices_dir", tmp_path / "voices")
    monkeypatch.setattr(settings, "dev_auth", True)
    monkeypatch.setattr(settings, "allowed_uids", set())
    monkeypatch.setattr(settings, "pairing", "pin")
    monkeypatch.setattr(db, "_conn", None)
    yield
    if db._conn is not None:
        db._conn.close()
        db._conn = None


@pytest.fixture
def auth_header():
    return lambda uid="alice", **kw: {"Authorization": f"Bearer {make_token(uid, **kw)}"}


@pytest.fixture(autouse=True)
def fresh_auth(monkeypatch):
    from ttm import ratelimit, sessions, tokens
    monkeypatch.setattr(settings, "auth_key_file", "")
    tokens._cache.clear()
    sessions._touched.clear()
    ratelimit.reset()
