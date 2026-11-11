"""Logging stub for the forked Omi app. Records every call, answers {} (or a per-path canned reply from replies.json).
Log: requests.jsonl. Tokens/auth values are never written, only whether they were present."""
import json, time, re
from pathlib import Path
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

HERE = Path(__file__).parent
LOG = HERE / "requests.jsonl"
app = FastAPI()
SECRET = re.compile(r'("(?:token|access_token|id_token|refresh_token|password|secret|code|key)"\s*:\s*")[^"]+', re.I)

def replies():
    f = HERE / "replies.json"
    return json.loads(f.read_text()) if f.exists() else {}

_C = {"mt": 0, "rows": []}
def contract(method, path):
    f = HERE / "contract.json"
    if not f.exists(): return None
    if f.stat().st_mtime != _C["mt"]:
        _C["mt"] = f.stat().st_mtime; _C["rows"] = [(r["method"], re.compile(r["regex"]), r) for r in json.loads(f.read_text())]
    hits = [r for m, rx, r in _C["rows"] if m == method and rx.match(path)]
    if not hits: return None
    hits.sort(key=lambda r: r["path"].count("{p}"))   # most specific (fewest wildcards) first
    return hits[0]["sample"]

STATE = HERE / "state.json"
def st():
    return json.loads(STATE.read_text()) if STATE.exists() else {"onboarding": {"acquisition_source": "", "completed": False, "device_onboarding_completed": False}, "language": "en"}
def st_save(s): STATE.write_text(json.dumps(s))

def stateful(method, path, body):
    s = st()
    if path == "/v1/users/onboarding":
        if method == "PATCH":
            try: s["onboarding"].update({k: v for k, v in json.loads(body or "{}").items() if k in s["onboarding"]})
            except Exception: pass
            st_save(s); return {"status": "ok"}
        if method == "GET": return s["onboarding"]
    if path == "/v1/users/language":
        if method == "PATCH":
            try: s["language"] = json.loads(body).get("language", s["language"])
            except Exception: pass
            st_save(s); return {"status": "ok", "single_language_mode": False}
        if method == "GET": return {"language": s["language"]}
    return None

def log(rec):
    rec["t"] = round(time.time(), 2)
    with open(LOG, "a") as f: f.write(json.dumps(rec) + "\n")

def canned(method, path):
    r = replies()
    for k in (f"{method} {path}", path):
        if k in r: return r[k]
    # prefix match: longest key ending with *
    best = None
    for k, v in r.items():
        k2 = k.split(" ", 1)[-1]
        if k2.endswith("*") and path.startswith(k2[:-1]) and (best is None or len(k2) > len(best[0])): best = (k2, v)
    return best[1] if best else None

@app.websocket("/{p:path}")
async def ws(ws: WebSocket, p: str):
    await ws.accept()
    log({"kind": "ws", "path": "/" + p, "query": ws.url.query[:300], "auth": bool(ws.headers.get("authorization"))})
    n = b = 0
    try:
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect": break
            n += 1; b += len(m.get("bytes") or b"") + len(m.get("text") or "")
            if n in (1, 2, 5, 20): log({"kind": "ws-msg", "path": "/" + p, "n": n, "bytes": b, "text": (m.get("text") or "")[:200]})
    except WebSocketDisconnect: pass
    log({"kind": "ws-close", "path": "/" + p, "msgs": n, "bytes": b})

@app.api_route("/{p:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def any_(request: Request, p: str):
    path = "/" + p
    body = (await request.body())[:600].decode("utf-8", "replace")
    ct = request.headers.get("content-type", "")
    if "json" not in ct and "text" not in ct and "urlencoded" not in ct: body = f"<{ct or 'no-ct'} {len(body)}B>"
    c = stateful(request.method, path, body)
    src = "state" if c is not None else None
    if c is None:
        c = canned(request.method, path); src = "replies" if c is not None else None
    if c is None:
        c = contract(request.method, path); src = "contract" if c is not None else None
    if path == "/v1/auth/local-dev/custom-token" and request.method == "POST":
        import base64, urllib.parse
        uid = (urllib.parse.parse_qs(body).get("uid") or ["local-dev-user"])[0][:64]
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
        now = int(time.time()); em = "firebase-auth-emulator@example.com"
        tok = b({"alg": "none", "typ": "JWT"}) + "." + b({"iss": em, "sub": em, "aud": "https://identitytoolkit.googleapis.com/google.identity.identitytoolkit.v1.IdentityToolkit",
                                                          "iat": now, "exp": now + 3600, "uid": uid}) + "."
        c = {"custom_token": tok}
    rec = {"kind": "http", "m": request.method, "path": path, "query": str(request.url.query)[:300],
           "auth": bool(request.headers.get("authorization")), "ua": request.headers.get("user-agent", "")[:60],
           "body": SECRET.sub(r"\1***", body), "canned": c is not None, "src": src}
    log(rec)
    return JSONResponse(c if c is not None else {})
