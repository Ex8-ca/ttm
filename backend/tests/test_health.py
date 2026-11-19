import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from ttm.config import settings
from ttm.main import app

client = TestClient(app)


@pytest.fixture
def upstream():
    """A tiny HTTP server: /good/* -> 200, /locked/* -> 401, /broken/* -> 500."""
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            code = 401 if self.path.startswith("/locked") else 500 if self.path.startswith("/broken") else 200
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_deep_health_requires_auth():
    assert client.get("/v1/health/deep").status_code == 401


def test_all_good(upstream, auth_header, monkeypatch):
    monkeypatch.setattr(settings, "stt_base_url", upstream + "/good")
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_base_url", upstream + "/good")
    monkeypatch.setattr(settings, "llm_model", "m")
    monkeypatch.setattr(settings, "tts_url", "")
    j = client.get("/v1/health/deep", headers=auth_header()).json()
    assert j["ok"] is True
    assert j["checks"]["stt"]["status"] == "ok" and j["checks"]["llm"]["status"] == "ok"
    assert j["checks"]["tts"]["status"] == "not configured" and j["checks"]["database"]["status"] == "ok"


def test_each_failure_mode_is_named(upstream, auth_header, monkeypatch):
    monkeypatch.setattr(settings, "stt_base_url", "http://127.0.0.1:1/v1")          # nothing listening
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_base_url", upstream + "/locked")
    monkeypatch.setattr(settings, "llm_model", "m")
    monkeypatch.setattr(settings, "tts_url", upstream + "/broken")
    j = client.get("/v1/health/deep", headers=auth_header()).json()
    assert j["ok"] is False
    assert j["checks"]["stt"]["status"].startswith("unreachable")
    assert j["checks"]["llm"]["status"] == "bad_key"
    assert j["checks"]["tts"]["status"] == "http_500"
