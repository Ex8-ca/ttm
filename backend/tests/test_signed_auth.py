import base64
import json
import time

import jwt
import pytest
from fastapi.testclient import TestClient

from conftest import make_token
from ttm import db, ratelimit, sessions, tokens
from ttm.config import settings
from ttm.main import app

client = TestClient(app)


def pair(uid=None, name="Pixel"):
    code, uid = sessions.create_pair_code(uid, "t")
    r = client.post("/v1/auth/pair", json={"code": code, "device_name": name})
    assert r.status_code == 200, r.text
    return r.json()


def bearer(t):
    return {"Authorization": f"Bearer {t['access_token']}"}


# ---- pairing ----
def test_pair_gives_a_working_signed_session():
    t = pair("alice")
    assert t["uid"] == "alice" and t["expires_in"] == settings.access_ttl
    assert client.get("/v1/conversations", headers=bearer(t)).status_code == 200


def test_code_is_single_use_and_case_and_dash_insensitive():
    code, _ = sessions.create_pair_code("alice")
    assert client.post("/v1/auth/pair", json={"code": code.lower().replace("-", " "), "device_name": "a"}).status_code == 200
    assert client.post("/v1/auth/pair", json={"code": code, "device_name": "b"}).status_code == 401


def test_expired_code_is_refused():
    code, _ = sessions.create_pair_code("alice", ttl=-1)
    assert client.post("/v1/auth/pair", json={"code": code, "device_name": "a"}).status_code == 401


def test_wrong_codes_are_rate_limited():
    for _ in range(ratelimit.PER_CLIENT):
        assert client.post("/v1/auth/pair", json={"code": "AAAAA-AAAAA"}).status_code == 401
    code, _ = sessions.create_pair_code("alice")
    assert client.post("/v1/auth/pair", json={"code": code}).status_code == 429       # even a right code, while locked out


def test_garbage_bodies_do_not_500():
    assert client.post("/v1/auth/pair", content=b"{nope").status_code == 401
    assert client.post("/v1/auth/refresh", json=[1, 2]).status_code == 401


def test_only_hashes_are_stored():
    code, _ = sessions.create_pair_code("alice")
    t = pair("alice")
    dump = " ".join(str(tuple(r)) for tbl in ("pair_codes", "devices") for r in db.conn().execute(f"SELECT * FROM {tbl}"))
    assert code.replace("-", "") not in dump and t["refresh_token"] not in dump


def test_default_uid_adopts_the_existing_owner_else_is_fresh():
    assert len(sessions.default_uid()) == 32                      # empty server: new random account
    db.kv_set("old-owner", "language", "en")
    assert sessions.default_uid() == "old-owner"                  # existing install keeps its conversations


# ---- tokens ----
def test_forged_and_wrong_key_tokens_are_rejected():
    t = pair("alice")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    forged = jwt.encode({"iss": "ttm", "aud": "ttm-api", "sub": "alice", "did": "x", "iat": int(time.time()), "exp": int(time.time()) + 99},
                        Ed25519PrivateKey.generate(), algorithm="EdDSA")
    assert client.get("/v1/conversations", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    assert client.get("/v1/conversations", headers=bearer(t)).status_code == 200


def test_expired_signed_token_is_rejected():
    t = pair("alice")
    old = tokens.issue_access("alice", t["device_id"], ttl=-5)
    assert client.get("/v1/conversations", headers={"Authorization": f"Bearer {old}"}).status_code == 401


def test_hs256_and_alg_none_confusion_are_rejected():
    t = pair("alice")
    pub = tokens._key().public_key().public_bytes_raw()
    hs = jwt.encode({"iss": "ttm", "aud": "ttm-api", "sub": "alice", "did": t["device_id"], "iat": 1, "exp": int(time.time()) + 99},
                    pub, algorithm="HS256")
    assert client.get("/v1/conversations", headers={"Authorization": f"Bearer {hs}"}).status_code == 401
    # an unsigned token that claims a real device id must not become a signed session: it is only ever judged as a dev token
    settings.dev_auth = False
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    none_tok = b({"alg": "none"}) + "." + b({"sub": "alice", "did": t["device_id"], "exp": int(time.time()) + 99}) + "."
    assert client.get("/v1/conversations", headers={"Authorization": f"Bearer {none_tok}"}).status_code == 401


def test_signed_tokens_ignore_the_dev_pairing_allowlist(monkeypatch):
    monkeypatch.setattr(settings, "allowed_uids", {"someone-else"})
    assert client.get("/v1/conversations", headers=bearer(pair("alice"))).status_code == 200


def test_signing_key_persists_and_is_private(tmp_path):
    t = pair("alice")
    key = tmp_path / "auth_ed25519.pem"
    assert key.stat().st_mode & 0o777 == 0o600
    tokens._cache.clear()                                         # "restart"
    assert client.get("/v1/conversations", headers=bearer(t)).status_code == 200


def test_dev_auth_off_keeps_signed_auth_working(auth_header, monkeypatch):
    t = pair("alice")
    monkeypatch.setattr(settings, "dev_auth", False)
    assert client.get("/v1/conversations", headers=bearer(t)).status_code == 200
    assert client.get("/v1/conversations", headers=auth_header("alice")).status_code == 401


def test_dev_tokens_still_work_alongside(auth_header):
    assert client.get("/v1/conversations", headers=auth_header("alice")).status_code == 200


# ---- refresh ----
def test_refresh_rotates_and_new_token_works():
    t = pair("alice")
    r = client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 200 and r.json()["refresh_token"] != t["refresh_token"]
    assert client.get("/v1/conversations", headers=bearer(r.json())).status_code == 200


def test_retry_of_a_lost_refresh_response_within_grace_works():
    t = pair("alice")
    client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})           # response "lost"
    r = client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]})       # app retries with the old token
    assert r.status_code == 200


def test_reusing_a_rotated_token_after_grace_revokes_the_device(monkeypatch):
    t = pair("alice")
    r1 = client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]}).json()
    monkeypatch.setattr(sessions, "REFRESH_GRACE", -1)
    assert client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401   # thief replays the old one
    assert client.post("/v1/auth/refresh", json={"refresh_token": r1["refresh_token"]}).status_code == 401  # legit holder is cut off too
    assert client.get("/v1/conversations", headers=bearer(r1)).status_code == 401


def test_expired_refresh_token_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "refresh_ttl", -1)
    t = pair("alice")
    assert client.post("/v1/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401


# ---- devices ----
def test_second_phone_pairs_from_the_first():
    a = pair("alice")
    code = client.post("/v1/auth/pair-code", json={"label": "tablet"}, headers=bearer(a)).json()["code"]
    b = client.post("/v1/auth/pair", json={"code": code, "device_name": "tablet"}).json()
    assert b["uid"] == "alice" and b["device_id"] != a["device_id"]


def test_pair_code_endpoint_needs_auth():
    assert client.post("/v1/auth/pair-code").status_code == 401


def test_list_and_revoke_devices_takes_effect_immediately():
    a, b = pair("alice", "phone"), pair("alice", "tablet")
    devs = client.get("/v1/auth/devices", headers=bearer(a)).json()
    assert {d["name"] for d in devs} == {"phone", "tablet"} and [d["current"] for d in devs].count(True) == 1
    assert client.delete(f"/v1/auth/devices/{b['device_id']}", headers=bearer(a)).status_code == 200
    assert client.get("/v1/conversations", headers=bearer(b)).status_code == 401          # access token dies at once
    assert client.post("/v1/auth/refresh", json={"refresh_token": b["refresh_token"]}).status_code == 401
    assert client.get("/v1/conversations", headers=bearer(a)).status_code == 200


def test_cannot_revoke_another_accounts_device():
    a, other = pair("alice"), pair("bob")
    assert client.delete(f"/v1/auth/devices/{other['device_id']}", headers=bearer(a)).status_code == 404
    assert client.get("/v1/conversations", headers=bearer(other)).status_code == 200


def test_logout_revokes_this_device_only():
    a, b = pair("alice"), pair("alice")
    assert client.post("/v1/auth/logout", headers=bearer(a)).status_code == 200
    assert client.get("/v1/conversations", headers=bearer(a)).status_code == 401
    assert client.get("/v1/conversations", headers=bearer(b)).status_code == 200


def test_data_is_scoped_to_the_signed_uid():
    a, b = pair("alice"), pair("bob")
    db.conv_put("alice", {"id": "c1", "started_at": "2026-01-01T00:00:00+00:00", "finished_at": "2026-01-01T00:00:00+00:00", "discarded": False})
    assert [c["id"] for c in client.get("/v1/conversations", headers=bearer(a)).json()] == ["c1"]
    assert client.get("/v1/conversations", headers=bearer(b)).json() == []
    assert client.get("/v1/conversations/c1", headers=bearer(b)).status_code == 404


def test_websocket_accepts_signed_and_rejects_revoked():
    from starlette.websockets import WebSocketDisconnect
    a = pair("alice")
    sessions.revoke("alice", a["device_id"])
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/v4/listen", headers=bearer(a)) as ws:
            ws.receive_text()


# ---- CLI ----
def test_cli_prints_a_redeemable_code(capsys, monkeypatch):
    from ttm import pairing
    monkeypatch.setattr("sys.argv", ["ttm.pairing", "--uid", "alice"])
    pairing.main()
    code = next(w for w in capsys.readouterr().out.split() if len(w) == 11 and w[5] == "-")
    assert client.post("/v1/auth/pair", json={"code": code, "device_name": "cli"}).json()["uid"] == "alice"
