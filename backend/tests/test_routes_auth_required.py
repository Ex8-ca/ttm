"""Every route except the public ones must refuse anonymous requests, including the catch-all contract replies."""
import pytest
from fastapi.testclient import TestClient

from ttm.main import PUBLIC, app

client = TestClient(app)


def concrete(path):
    return path.replace("{", "").replace("}", "") if "{" in path else path


def test_no_route_answers_anonymously():
    checked = 0
    for r in app.routes:
        path = getattr(r, "path", None)
        methods = getattr(r, "methods", None)
        if not path or not methods or path in PUBLIC or path in ("/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"):
            continue
        for m in methods - {"HEAD", "OPTIONS"}:
            resp = client.request(m, concrete(path))
            assert resp.status_code == 401, f"{m} {path} answered {resp.status_code} without credentials"
            checked += 1
    assert checked > 10


def test_unknown_paths_also_require_auth():
    assert client.get("/v1/something/the/app/asks/for").status_code == 401
