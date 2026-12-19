"""TTM backend: FastAPI app. Real implementations for conversations / live audio / onboarding state; everything else the
app asks for is answered from contract.json (valid empty replies generated from the app's own wire models)."""
import base64
import json
import logging
import re
import time
import urllib.parse
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response

from . import hermes_voice, appointments, tasks, chat_routes, daily, db, goals, listen, memories, providers, speakers, voice_routes
from .auth import uid_allowed, uid_from_headers
from .config import settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("ttm.main")
HERE = Path(__file__).parent
app = FastAPI(title="TTM backend", version="0.1.0")
app.include_router(voice_routes.router)
app.include_router(memories.router)
app.include_router(goals.router)
app.include_router(appointments.router)
app.include_router(tasks.router)
app.include_router(chat_routes.router)     # before the catch-all, so these win over contract replies

@app.on_event("startup")
async def _startup():
    import asyncio
    asyncio.create_task(daily.scheduler())


PUBLIC = {"/v1/health", "/health", "/v1/auth/local-dev/custom-token"}

_contract = [(r["method"], re.compile(r["regex"]), r) for r in json.loads((HERE / "contract.json").read_text())]
_replies = json.loads((HERE / "replies.json").read_text()) if (HERE / "replies.json").exists() else {}


def contract_reply(method, path):
    hit = _replies.get(f"{method} {path}")
    if hit is not None:
        return hit
    hits = sorted((r for m, rx, r in _contract if m == method and rx.match(path)), key=lambda r: r["path"].count("{p}"))
    return hits[0]["sample"] if hits else {}


@app.middleware("http")
async def auth_mw(request: Request, call_next):
    if request.url.path in PUBLIC or request.method == "OPTIONS":
        return await call_next(request)
    uid = uid_from_headers(request.headers)
    if not uid:
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    request.state.uid = uid
    return await call_next(request)


@app.get("/v1/health/deep")
async def health_deep():
    """Authenticated: actually reaches each configured dependency, so "why isn't it transcribing" has an answer."""
    import asyncio
    import httpx

    async def probe(name, url, headers=None):
        t = time.time()
        try:
            async with httpx.AsyncClient(timeout=4) as c:
                r = await c.get(url, headers=headers or {})
            # any HTTP answer means the server is up; 401/403 means up but the key is wrong
            state = "ok" if r.status_code < 400 else ("bad_key" if r.status_code in (401, 403) else f"http_{r.status_code}")
        except Exception as e:
            state = f"unreachable ({type(e).__name__})"
        return name, {"status": state, "ms": int((time.time() - t) * 1000)}

    def auth(key):
        return {"Authorization": f"Bearer {key}"} if key else {}

    jobs = [probe("stt", settings.stt_base_url + "/models", auth(settings.stt_api_key))]
    if settings.llm_provider == "openai" and settings.llm_base_url and settings.llm_model:
        jobs.append(probe("llm", settings.llm_base_url + "/models", auth(settings.llm_api_key)))
    if settings.tts_url:
        jobs.append(probe("tts", settings.tts_url + "/health"))
    out = dict(await asyncio.gather(*jobs))
    if settings.llm_provider == "anthropic":
        out["llm"] = {"status": "not probed (anthropic)", "ms": 0}
    elif "llm" not in out:
        out["llm"] = {"status": "not configured", "ms": 0}
    out.setdefault("tts", {"status": "not configured", "ms": 0})
    out["speakers"] = {"status": "ok" if speakers.available() else "off", "ms": 0}
    out["database"] = {"status": "ok" if db.conn().execute("PRAGMA quick_check").fetchone()[0] == "ok" else "corrupt", "ms": 0}
    return {"ok": all(v["status"] in ("ok", "off", "not configured", "not probed (anthropic)") for v in out.values()), "checks": out}


@app.api_route("/v1/health", methods=["GET", "HEAD"])
@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return {"ok": True, "service": "ttm-backend", "stt": settings.stt_base_url, "llm": settings.llm_provider if settings.llm_model else "none",
            "speakers": speakers.available()}


@app.post("/v1/auth/local-dev/custom-token")
async def dev_token(request: Request):
    if not settings.dev_auth:
        return JSONResponse({"detail": "disabled"}, status_code=404)
    form = (await request.body()).decode()
    uid = urllib.parse.unquote_plus((re.search(r"uid=([^&]+)", form) or [None, "local-dev-user"])[1])[:64]
    if not uid_allowed(uid):
        return JSONResponse({"detail": "this server is paired with another device"}, status_code=403)
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    now = int(time.time())
    em = "firebase-auth-emulator@example.com"
    tok = b({"alg": "none", "typ": "JWT"}) + "." + b({"iss": em, "sub": em, "uid": uid, "iat": now, "exp": now + 3600,
                                                    "aud": "https://identitytoolkit.googleapis.com/google.identity.identitytoolkit.v1.IdentityToolkit"}) + "."
    return {"custom_token": tok}


@app.get("/v1/account/cutover/control")
async def cutover():
    # "new account, nothing to migrate, traffic allowed" - the app refuses to run without this exact shape
    return {"state": "new", "client_action": "none", "offline_queue_instruction": "none", "account_generation": 0, "ui_generation": 0,
            "api_generation": 0, "stranded_new_data": False, "legacy_writes_allowed": False, "product_traffic_allowed": True,
            "auth_bootstrap_reachable": True}


# ---- user state ----
@app.get("/v1/users/onboarding")
async def onboarding_get(request: Request):
    return db.kv_get(request.state.uid, "onboarding", {"acquisition_source": "", "completed": False, "device_onboarding_completed": False})


@app.patch("/v1/users/onboarding")
async def onboarding_patch(request: Request):
    cur = db.kv_get(request.state.uid, "onboarding", {"acquisition_source": "", "completed": False, "device_onboarding_completed": False})
    try:
        cur.update({k: v for k, v in (await request.json()).items() if k in cur})
    except Exception as e:
        log.warning("onboarding patch ignored (bad body): %s", type(e).__name__)
    db.kv_set(request.state.uid, "onboarding", cur)
    return {"status": "ok"}


@app.get("/v1/users/language")
async def lang_get(request: Request):
    return {"language": db.kv_get(request.state.uid, "language", "en")}


@app.patch("/v1/users/language")
async def lang_patch(request: Request):
    try:
        db.kv_set(request.state.uid, "language", (await request.json()).get("language", "en"))
    except Exception as e:
        log.warning("language patch ignored (bad body): %s", type(e).__name__)
    return {"status": "ok", "single_language_mode": False}


# ---- conversations ----
@app.get("/v1/conversations")
async def conversations(request: Request, limit: int = 50, offset: int = 0, include_discarded: bool = False):
    items = db.conv_list(request.state.uid, limit=limit, offset=offset, include_discarded=include_discarded)
    return JSONResponse(items, headers={"x-omi-conversation-page-size": str(len(items))})


@app.get("/v1/conversations/{cid}")
async def conversation(cid: str, request: Request):
    c = db.conv_get(request.state.uid, cid)
    return c if c else JSONResponse({"detail": "not found"}, status_code=404)


@app.delete("/v1/conversations/{cid}")
async def conversation_delete(cid: str, request: Request):
    return {"status": "ok"} if db.conv_delete(request.state.uid, cid) else JSONResponse({"detail": "not found"}, status_code=404)


# ---- server settings the app can change (summary model) ----
@app.get("/v1/ttm/settings")
async def ttm_settings():
    c = providers.llm_cfg()
    return {"llm": {"provider": c["provider"], "base_url": c["base_url"], "model": c["model"], "no_think": bool(c["no_think"]),
                    "has_key": bool(c["api_key"])},
            "ask": {k: v for k, v in providers.ask_cfg().items() if k != "api_key"} | {"has_key": bool(providers.ask_cfg()["api_key"])},
            "daily_delivery": {"configured": bool(settings.daily_hook_url), "kind": settings.daily_hook_kind}}


@app.patch("/v1/ttm/settings")
async def ttm_settings_patch(request: Request):
    body = await request.json()
    if "ask" in body:
        if not hermes_voice.allowed(request.state.uid, request.client.host if request.client else None):
            return JSONResponse({"detail": "Only the owner's paired phone can change the ask destination."}, status_code=403)
        a = body["ask"]
        cur = dict(db.kv_get("_server", "ask", {}))
        if "provider" in a:
            if a["provider"] not in providers.ASK_PROVIDERS:
                return JSONResponse({"detail": "unknown provider"}, status_code=400)
            cur["provider"] = a["provider"]
        if "base_url" in a:
            u = str(a["base_url"]).strip()
            if u and not re.match(r"^https?://[^\s]+$", u):
                return JSONResponse({"detail": "base_url must start with http:// or https://"}, status_code=400)
            cur["base_url"] = u
        if "model" in a:
            cur["model"] = str(a["model"]).strip()
        if a.get("api_key"):
            cur["api_key"] = str(a["api_key"]).strip()
        db.kv_set("_server", "ask", cur)
    b = body.get("llm", {})
    cur = dict(db.kv_get("_server", "llm", {}))
    if "provider" in b and b["provider"] in ("openai", "anthropic", "none"):
        cur["provider"] = b["provider"]
    if "base_url" in b:
        u = str(b["base_url"]).strip()
        if u and not re.match(r"^https?://[^\s]+$", u):
            return JSONResponse({"detail": "base_url must start with http:// or https://"}, status_code=400)
        cur["base_url"] = u
    if "model" in b:
        cur["model"] = str(b["model"]).strip()
    if b.get("api_key"):                 # empty string = keep the saved key; the key is never sent back to the app
        cur["api_key"] = str(b["api_key"]).strip()
    if "no_think" in b:
        cur["no_think"] = bool(b["no_think"])
    if b:
        db.kv_set("_server", "llm", cur)
    return {"status": "ok"}


@app.post("/v1/ttm/settings/test-llm")
async def ttm_test_llm():
    t = time.time()
    try:
        out = await providers.complete("Reply with exactly the word: OK", max_tokens=300)
        res = {"ok": bool(out.strip()), "ms": int((time.time() - t) * 1000), "reply": out.strip()[:80]}
    except Exception as e:
        res = {"ok": False, "ms": int((time.time() - t) * 1000), "error": f"{type(e).__name__}: {str(e)[:160]}"}
    res["server"] = await providers.whats_running()
    return res


@app.post("/v1/ttm/settings/test-ask")
async def ttm_test_ask(request: Request):
    if not hermes_voice.allowed(request.state.uid, request.client.host if request.client else None):
        return JSONResponse({"detail": "Only the owner's paired phone can test the ask destination."}, status_code=403)
    cfg = providers.ask_cfg()
    if cfg["provider"] == "ttm":
        return {"ok": True, "provider": "ttm", "reply": "Questions are answered from your own conversations."}
    t = time.time()
    try:
        out = await providers.ask_external("Reply with exactly the word: OK", request.state.uid, cfg)
        return {"ok": bool(out), "provider": cfg["provider"], "ms": int((time.time() - t) * 1000), "reply": out[:80]}
    except Exception as e:
        return {"ok": False, "provider": cfg["provider"], "ms": int((time.time() - t) * 1000), "error": f"{type(e).__name__}: {str(e)[:160]}"}


@app.post("/v1/ttm/settings/ask-models")
async def ttm_ask_models(request: Request):
    """List the models an endpoint offers, so the app can offer a pick-list. Takes the form's values (not yet saved)."""
    if not hermes_voice.allowed(request.state.uid, request.client.host if request.client else None):
        return JSONResponse({"detail": "Only the owner's paired phone can look up models."}, status_code=403)
    b = await request.json()
    base = str(b.get("base_url", "")).strip()
    if base and not re.match(r"^https?://[^\s]+$", base):
        return JSONResponse({"detail": "base_url must start with http:// or https://"}, status_code=400)
    try:
        return {"models": await providers.ask_models(str(b.get("provider", "")), base, str(b.get("api_key", "")).strip())}
    except httpx.HTTPStatusError as e:
        return {"models": [], "error": f"The endpoint answered {e.response.status_code}" + (" (check the API key)" if e.response.status_code in (401, 403) else "")}
    except Exception as e:
        return {"models": [], "error": f"{type(e).__name__}: {str(e)[:120]}"}


# ---- daily recaps ----
@app.put("/v1/users/time-zone")
async def set_tz(request: Request):
    try:
        tz = (await request.json()).get("time_zone")
        if tz:
            ZoneInfo(tz)    # reject names the server can't use; otherwise the recap would silently run in UTC
            db.kv_set(request.state.uid, "time_zone", tz)
    except Exception as e:
        log.warning("time-zone update ignored: %s: %s", type(e).__name__, str(e)[:80])
    return {"status": "ok"}


@app.get("/v1/users/daily-summary-settings")
async def ds_get(request: Request):
    return db.kv_get(request.state.uid, "daily_settings", {"enabled": True, "hour": settings.daily_hour})


@app.patch("/v1/users/daily-summary-settings")
async def ds_patch(request: Request):
    cur = db.kv_get(request.state.uid, "daily_settings", {"enabled": True, "hour": settings.daily_hour})
    try:
        b = await request.json()
        if "enabled" in b and b["enabled"] is not None:
            cur["enabled"] = bool(b["enabled"])
        if "hour" in b and b["hour"] is not None:
            cur["hour"] = max(0, min(23, int(b["hour"])))
    except Exception as e:
        log.warning("daily-summary settings update ignored: %s", type(e).__name__)
    db.kv_set(request.state.uid, "daily_settings", cur)
    return {"status": "ok"}


@app.get("/v1/users/daily-summaries")
async def ds_list(request: Request, limit: int = 30, offset: int = 0):
    return {"summaries": db.daily_list(request.state.uid, limit, offset)}


@app.post("/v1/users/daily-summaries")
async def ds_create(request: Request):
    date = (await request.json()).get("date", "")
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", date):
        return JSONResponse({"detail": "bad date"}, status_code=400)
    s = await daily.build(request.state.uid, date, db.kv_get(request.state.uid, "language", "en"))
    return s if s else JSONResponse({"detail": "no conversations that day"}, status_code=404)


@app.get("/v1/users/daily-summaries/{sid}")
async def ds_get_one(sid: str, request: Request):
    s = db.daily_get(request.state.uid, sid)
    return s if s else JSONResponse({"detail": "not found"}, status_code=404)


# ---- live audio ----
@app.websocket("/v4/listen")
async def v4_listen(ws: WebSocket, language: str = "en", sample_rate: int = 8000, codec: str = "pcm8", conversation_timeout: int = 120):
    await listen.listen(ws, language=language, sample_rate=sample_rate, codec=codec, conversation_timeout=conversation_timeout)


# ---- everything else: generated valid reply ----
@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"])
async def fallback(path: str, request: Request):
    return JSONResponse(contract_reply(request.method, "/" + path))
