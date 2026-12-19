import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from ttm import chat_routes, hermes_voice, providers
from ttm.config import settings
from ttm.main import app

client = TestClient(app, client=("100.64.1.2", 31337))


@pytest.fixture
def configured(monkeypatch):
    for name, value in {
        "hermes_base_url": "https://hermes.example/v1",
        "hermes_api_key": "test-credential",
        "hermes_owner_uid": "alice",
        "hermes_client_ip": "100.64.1.2",
    }.items():
        monkeypatch.setattr(settings, name, value)


def send(headers, *, assistant: str | None = "hermes", peer=client):
    return peer.post("/v2/voice-messages", headers=headers,
                     data={"assistant": assistant} if assistant else {},
                     files={"file": ("speech.wav", b"test WAV", "audio/wav")})


def test_explicit_hermes_turn_sends_only_the_transcript_and_returns_ttm_frames(configured, auth_header, monkeypatch):
    async def transcribe(files, language):
        return "What is the weather?"

    def gateway(request):
        assert str(request.url) == "https://hermes.example/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-credential"
        body = json.loads(request.content)
        assert [m["role"] for m in body["messages"]] == ["system", "user"]
        assert body["messages"][1]["content"] == "What is the weather?"
        return httpx.Response(200, json={"choices": [{"message": {"content": "Take a coat.\n\nIt is snowing."}}]})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(chat_routes, "_transcribe_upload", transcribe)
    monkeypatch.setattr(hermes_voice.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(gateway), **kw))
    response = send(auth_header())
    assert response.status_code == 200
    frames = response.text.strip().split("\n\n")
    assert len(frames) == 3 and frames[1] == "data: Take a coat.__CRLF____CRLF__It is snowing."
    for frame, role, text in ((frames[0], "human", "What is the weather?"),
                              (frames[2], "ai", "Take a coat.\n\nIt is snowing.")):
        msg = json.loads(base64.b64decode(frame.split(": ", 1)[1]))
        assert msg["sender"] == role and msg["text"] == text
    # The exchange is kept in the TTM chat so the answer can be read in the app.
    assert [m["text"] for m in client.get("/v2/messages", headers=auth_header()).json()] == ["What is the weather?", "Take a coat.\n\nIt is snowing."]


def test_unapproved_source_and_uid_do_not_transcribe(configured, auth_header, monkeypatch):
    async def unexpected(*args):
        pytest.fail("not allowed to transcribe or call Hermes")

    monkeypatch.setattr(chat_routes, "_transcribe_upload", unexpected)
    other_device = TestClient(app, client=("100.64.1.3", 31337))
    response = send({**auth_header(), "X-Forwarded-For": "100.64.1.2"}, peer=other_device)
    assert "not enabled for this device" in response.text
    monkeypatch.setattr(settings, "pairing", "open")
    assert "not enabled for this device" in send(auth_header("bob")).text
    assert send({}).status_code == 401


def test_hermes_unconfigured_never_falls_back_to_chat(configured, auth_header, monkeypatch):
    monkeypatch.setattr(settings, "hermes_api_key", "")
    assert "not configured" in send(auth_header()).text


def test_regular_voice_stays_on_summary_model(configured, auth_header, monkeypatch):
    async def transcribe(files, language):
        return "What did we talk about?"

    async def complete(prompt, **kwargs):
        assert "What did we talk about?" in prompt
        return "The regular TTM answer."

    monkeypatch.setattr(chat_routes, "_transcribe_upload", transcribe)
    monkeypatch.setattr(providers, "complete", complete)
    reply = send(auth_header(), assistant=None)
    assert "data: The regular TTM answer." in reply.text
    assert len(client.get("/v2/messages", headers=auth_header()).json()) == 2


@pytest.mark.parametrize("status,headers", [(503, {}), (200, {"X-Hermes-Completed": "false"})])
def test_hermes_upstream_failure_is_not_reported_as_done(configured, auth_header, monkeypatch, status, headers):
    async def transcribe(files, language):
        return "A question"

    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(status, headers=headers, text="private error"))
    monkeypatch.setattr(chat_routes, "_transcribe_upload", transcribe)
    monkeypatch.setattr(hermes_voice.httpx, "AsyncClient", lambda **kw: real_client(transport=transport, **kw))
    response = send(auth_header())
    assert "Hermes did not answer" in response.text
    assert "private error" not in response.text and "done:" not in response.text
