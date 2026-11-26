import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from ttm import db, providers

GGUF = "/h/models--ttindall--Qwen3.8-27B-Defiance-Uncensored-MTP-GGUF/snapshots/x/Qwen3.8-27B-Defiance-Uncensored-IQ4_XS.gguf"
MODELS = {"data": [{"id": "Gemma4-12B", "aliases": ["Gemma4-12B", "ttindall/Qwen3.8-27B-Defiance-Uncensored-MTP-GGUF"]}]}


def serve(routes):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = routes.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.end_headers()
            self.wfile.write(json.dumps(body or {}).encode())

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run(base, model):
    db.kv_set("_server", "llm", {"provider": "openai", "base_url": base + "/v1", "model": model})
    return asyncio.run(providers.whats_running())


@pytest.fixture
def llama():
    s = serve({"/props": {"model_path": GGUF}, "/v1/models": MODELS})
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def test_llamacpp_reports_real_weights_not_alias(llama):
    r = run(llama, "ttindall/Qwen3.8-27B-Defiance-Uncensored-MTP-GGUF")
    assert r["running"] == "Qwen3.8-27B-Defiance-Uncensored-IQ4_XS" and r["source"] == "weights" and r["match"] is True


def test_stale_alias_name_is_a_mismatch(llama):
    r = run(llama, "Gemma4-12B-QAT-Uncensored-HauhauCS-Balanced")
    assert r["running"].startswith("Qwen3.8") and r["match"] is False


def test_falls_back_to_models_list_without_props():
    s = serve({"/v1/models": {"data": [{"id": "gpt-x"}]}})
    try:
        r = run(f"http://127.0.0.1:{s.server_port}", "gpt-x")
        assert r["running"] == "gpt-x" and r["source"] == "server-reported" and r["match"] is True
        assert run(f"http://127.0.0.1:{s.server_port}", "other")["match"] is False
    finally:
        s.shutdown()


def test_unreachable_server_is_unknown():
    r = run("http://127.0.0.1:9", "m")
    assert r["running"] is None and r["match"] is None
