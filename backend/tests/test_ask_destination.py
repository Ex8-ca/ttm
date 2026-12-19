import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from ttm import chat, db, hermes_voice, providers
from ttm.config import settings
from ttm.main import app


def run(coro):
    return asyncio.run(coro)


class FakeClient:
    calls = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, headers=None, json=None, **k):
        FakeClient.calls.append({"url": url, "headers": headers or {}, "json": json})
        if url.endswith("/v1/messages"):
            body = {"content": [{"type": "text", "text": "claude says hi"}]}
        else:
            body = {"choices": [{"message": {"content": "hermes says hi"}}]}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))


@pytest.fixture(autouse=True)
def fake_http(monkeypatch):
    FakeClient.calls = []
    monkeypatch.setattr(providers.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(hermes_voice.httpx, "AsyncClient", FakeClient)


PEER = ("100.64.1.2", 31337)


def owner(monkeypatch, uid="alice", ip="100.64.1.2"):
    monkeypatch.setattr(settings, "hermes_owner_uid", uid)
    monkeypatch.setattr(settings, "hermes_client_ip", ip)


def test_default_destination_is_the_restricted_gateway():
    assert providers.ask_cfg()["provider"] == "ttm" and hermes_voice.app_destination() is None


def test_hermes_gets_only_the_question_and_one_session():
    db.kv_set("_server", "ask", {"provider": "hermes", "base_url": "http://ai5080.taila6e2e.ts.net:6789/v1/", "api_key": "k"})
    assert run(providers.ask_external("what is 2+2", "alice")) == "hermes says hi"
    c = FakeClient.calls[0]
    assert c["url"] == "http://ai5080.taila6e2e.ts.net:6789/v1/chat/completions"
    assert c["headers"]["Authorization"] == "Bearer k" and c["headers"]["X-Hermes-Session-Id"] == "ttm-pendant"
    assert [m["content"] for m in c["json"]["messages"] if m["role"] == "user"] == ["what is 2+2"]


def test_anthropic_shape():
    db.kv_set("_server", "ask", {"provider": "anthropic", "model": "m", "api_key": "k"})
    assert run(providers.ask_external("hi", "alice")) == "claude says hi"
    assert FakeClient.calls[0]["url"] == "https://api.anthropic.com/v1/messages"
    assert FakeClient.calls[0]["headers"]["x-api-key"] == "k"


def test_reply_streams_the_answer_and_saves_the_exchange_in_the_ttm_chat(auth_header):
    auth_header_value = auth_header("alice")["Authorization"]
    db.kv_set("_server", "ask", {"provider": "openai", "base_url": "http://x/v1", "model": "m"})

    async def go():
        return [l async for l in hermes_voice.reply("alice", "hello")]

    lines = run(go())
    assert lines[0].startswith("message: ") and lines[1].startswith("data: hermes says") and lines[-1].startswith("done: ")
    got = TestClient(app, client=PEER).get("/v2/messages", headers={"Authorization": auth_header_value}).json()
    assert [m["text"] for m in got][-2:] == ["hello", "hermes says hi"]


def test_unreachable_destination_is_an_error_frame_not_a_silent_fallback(monkeypatch):
    db.kv_set("_server", "ask", {"provider": "hermes", "base_url": "http://x/v1"})

    async def boom(*a, **k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(providers, "ask_external", boom)

    async def go():
        return [l async for l in hermes_voice.reply("alice", "hello")]

    lines = run(go())
    assert lines[-1].startswith("error: ") and "hermes_unavailable" in lines[-1]


def test_only_the_owner_phone_can_change_or_test_the_destination(monkeypatch, auth_header):
    c = TestClient(app, client=PEER)
    body = {"ask": {"provider": "hermes", "base_url": "http://x/v1", "api_key": "k"}}
    owner(monkeypatch, ip="203.0.113.9")                       # wrong peer
    assert c.patch("/v1/ttm/settings", json=body, headers=auth_header()).status_code == 403
    assert c.post("/v1/ttm/settings/test-ask", headers=auth_header()).status_code == 403
    assert providers.ask_cfg()["provider"] == "ttm"
    owner(monkeypatch, uid="someone-else")                      # wrong uid
    assert c.patch("/v1/ttm/settings", json=body, headers=auth_header()).status_code == 403
    owner(monkeypatch)                                          # owner on the right peer
    assert c.patch("/v1/ttm/settings", json=body, headers=auth_header()).status_code == 200
    got = c.get("/v1/ttm/settings", headers=auth_header()).json()["ask"]
    assert got["provider"] == "hermes" and got["has_key"] is True and "api_key" not in got


def test_voice_route_uses_the_app_destination(monkeypatch, auth_header):
    owner(monkeypatch)
    db.kv_set("_server", "ask", {"provider": "hermes", "base_url": "http://x/v1", "api_key": "k"})

    async def fake_transcribe(files, lang):
        return "turn on the lights"

    monkeypatch.setattr("ttm.chat_routes._transcribe_upload", fake_transcribe)
    r = TestClient(app, client=PEER).post("/v2/voice-messages", data={"assistant": "hermes"},
                             files={"file": ("a.wav", b"RIFF", "audio/wav")}, headers=auth_header())
    assert r.status_code == 200 and "hermes says hi" in r.text and r.text.rstrip().splitlines()[-1].startswith("done:")
    assert [m["content"] for m in FakeClient.calls[0]["json"]["messages"] if m["role"] == "user"] == ["turn on the lights"]


class ModelsClient(FakeClient):
    async def get(self, url, headers=None, **k):
        FakeClient.calls.append({"url": url, "headers": headers or {}})
        if url.endswith("/v1/models?limit=100"):
            body = {"data": [{"id": "claude-b"}, {"id": "claude-a"}]}
        else:
            body = {"data": [{"id": "hermes-agent"}, {"id": "hermes-agent"}]}
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))


def test_model_lookup_uses_the_forms_values_then_the_saved_key(monkeypatch, auth_header):
    monkeypatch.setattr(providers.httpx, "AsyncClient", ModelsClient)
    owner(monkeypatch)
    c = TestClient(app, client=PEER)
    db.kv_set("_server", "ask", {"provider": "hermes", "base_url": "http://x/v1", "api_key": "saved"})
    r = c.post("/v1/ttm/settings/ask-models", json={"provider": "hermes", "base_url": "http://h:6789/v1/"}, headers=auth_header())
    assert r.json() == {"models": ["hermes-agent"]}                         # de-duplicated
    assert FakeClient.calls[-1]["url"] == "http://h:6789/v1/models" and FakeClient.calls[-1]["headers"]["Authorization"] == "Bearer saved"
    r = c.post("/v1/ttm/settings/ask-models", json={"provider": "hermes", "base_url": "http://h/v1", "api_key": "typed"}, headers=auth_header())
    assert FakeClient.calls[-1]["headers"]["Authorization"] == "Bearer typed"   # an unsaved key wins
    r = c.post("/v1/ttm/settings/ask-models", json={"provider": "anthropic", "api_key": "k"}, headers=auth_header())
    assert r.json()["models"] == ["claude-a", "claude-b"] and FakeClient.calls[-1]["headers"]["x-api-key"] == "k"


def test_model_lookup_is_owner_only_and_reports_a_bad_key(monkeypatch, auth_header):
    owner(monkeypatch, ip="203.0.113.9")
    assert TestClient(app, client=PEER).post("/v1/ttm/settings/ask-models", json={}, headers=auth_header()).status_code == 403

    class Denied(FakeClient):
        async def get(self, url, headers=None, **k):
            return httpx.Response(401, request=httpx.Request("GET", url))

    monkeypatch.setattr(providers.httpx, "AsyncClient", Denied)
    owner(monkeypatch)
    r = TestClient(app, client=PEER).post("/v1/ttm/settings/ask-models", json={"provider": "hermes", "base_url": "http://x/v1"}, headers=auth_header())
    assert r.json()["models"] == [] and "check the API key" in r.json()["error"]
