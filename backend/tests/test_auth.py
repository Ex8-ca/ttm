from fastapi.testclient import TestClient

from conftest import make_token
from ttm import db
from ttm.auth import uid_from_headers
from ttm.config import settings
from ttm.main import app

client = TestClient(app)


def test_public_endpoints_need_no_auth():
    assert client.get("/v1/health").json()["ok"] is True


def test_missing_and_garbage_tokens_are_rejected():
    assert client.get("/v1/conversations").status_code == 401
    assert client.get("/v1/conversations", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert client.get("/v1/conversations", headers={"Authorization": "Basic abc"}).status_code == 401


def test_expired_token_is_rejected(auth_header):
    assert client.get("/v1/conversations", headers=auth_header(exp_in=-10)).status_code == 401


def test_first_uid_is_paired_and_others_are_refused(auth_header, tmp_path):
    assert client.get("/v1/conversations", headers=auth_header("alice")).status_code == 200
    assert (tmp_path / "paired_uids").read_text().split() == ["alice"]
    assert client.get("/v1/conversations", headers=auth_header("mallory")).status_code == 401
    assert client.get("/v1/conversations", headers=auth_header("alice")).status_code == 200


def test_pairing_file_is_private(auth_header, tmp_path):
    client.get("/v1/conversations", headers=auth_header("alice"))
    assert (tmp_path / "paired_uids").stat().st_mode & 0o777 == 0o600


def test_existing_install_adopts_uids_already_in_the_database(auth_header):
    db.kv_set("old-owner", "language", "en")
    assert client.get("/v1/conversations", headers=auth_header("mallory")).status_code == 401
    assert client.get("/v1/conversations", headers=auth_header("old-owner")).status_code == 200


def test_explicit_allowlist_wins(auth_header, monkeypatch):
    monkeypatch.setattr(settings, "allowed_uids", {"bob"})
    assert client.get("/v1/conversations", headers=auth_header("alice")).status_code == 401
    assert client.get("/v1/conversations", headers=auth_header("bob")).status_code == 200


def test_open_pairing_is_opt_in(auth_header, monkeypatch):
    monkeypatch.setattr(settings, "pairing", "open")
    assert client.get("/v1/conversations", headers=auth_header("anyone")).status_code == 200
    assert client.get("/v1/conversations", headers=auth_header("someone-else")).status_code == 200


def test_oversized_uid_is_rejected(auth_header):
    assert client.get("/v1/conversations", headers=auth_header("x" * 500)).status_code == 401


def test_dev_auth_off_rejects_everything(auth_header, monkeypatch):
    monkeypatch.setattr(settings, "dev_auth", False)
    assert client.get("/v1/conversations", headers=auth_header()).status_code == 401
    assert client.post("/v1/auth/local-dev/custom-token", data={"uid": "alice"}).status_code == 404


def test_token_minting_respects_pairing():
    r = client.post("/v1/auth/local-dev/custom-token", data={"uid": "alice"})
    assert r.status_code == 200 and r.json()["custom_token"]
    assert client.post("/v1/auth/local-dev/custom-token", data={"uid": "mallory"}).status_code == 403
    assert client.post("/v1/auth/local-dev/custom-token", data={"uid": "alice"}).status_code == 200


def test_minted_token_round_trips():
    tok = client.post("/v1/auth/local-dev/custom-token", data={"uid": "alice"}).json()["custom_token"]
    assert uid_from_headers({"authorization": f"Bearer {tok}"}) == "alice"


def test_minted_uid_is_url_decoded():
    settings.pairing = "open"
    tok = client.post("/v1/auth/local-dev/custom-token", content=b"uid=a%20b%2Bc").json()["custom_token"]
    assert uid_from_headers({"authorization": f"Bearer {tok}"}) == "a b+c"


def test_websocket_rejects_unpaired_uid():
    from starlette.websockets import WebSocketDisconnect
    import pytest
    client.get("/v1/conversations", headers={"Authorization": f"Bearer {make_token('alice')}"})
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/v4/listen", headers={"Authorization": f"Bearer {make_token('mallory')}"}) as ws:
            ws.receive_text()


def test_internal_namespaces_are_not_people(auth_header):
    db.kv_set("_server", "x", 1)
    db.kv_set("owner", "x", 1)
    assert client.get("/v1/conversations", headers=auth_header("_server")).status_code == 401
    assert client.get("/v1/conversations", headers=auth_header("owner")).status_code == 200


def test_bad_time_zone_is_not_stored(auth_header):
    h = auth_header("alice")
    assert client.put("/v1/users/time-zone", json={"time_zone": "Mars/Olympus"}, headers=h).status_code == 200
    assert db.kv_get("alice", "time_zone") is None
    client.put("/v1/users/time-zone", json={"time_zone": "America/Regina"}, headers=h)
    assert db.kv_get("alice", "time_zone") == "America/Regina"


def test_malformed_patch_bodies_do_not_500(auth_header):
    h = auth_header("alice")
    for path in ("/v1/users/onboarding", "/v1/users/language", "/v1/users/daily-summary-settings"):
        assert client.patch(path, content=b"{not json", headers=h).status_code == 200
