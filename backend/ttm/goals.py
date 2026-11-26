"""Goals: targets the owner sets (a 0-10 scale, a count, or done/not done) with progress history. "Suggest" and "advice" use the
configured (local) model over the owner's recent conversation summaries and memories. The app's /v1/goals contract."""
import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import db, providers

log = logging.getLogger("ttm.goals")
router = APIRouter()
TYPES = ("scale", "numeric", "boolean")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def make_goal(b: dict) -> dict:
    title = " ".join(str(b.get("title") or b.get("desired_outcome") or "").split())[:120]
    gtype = b.get("goal_type") if b.get("goal_type") in TYPES else "scale"
    lo, hi = _num(b.get("min_value"), 0), _num(b.get("max_value"), 1 if gtype == "boolean" else 10)
    target = _num(b.get("target_value"), hi)
    if hi < lo:
        lo, hi = hi, lo
    hi = max(hi, target)
    t, gid = now_iso(), str(uuid.uuid4())
    return {"id": gid, "goal_id": gid, "title": title, "desired_outcome": str(b.get("desired_outcome") or title)[:300], "goal_type": gtype,
            "target_value": target, "current_value": _num(b.get("current_value"), lo), "min_value": lo, "max_value": hi,
            "unit": (str(b["unit"])[:20] if b.get("unit") else None), "is_active": True, "status": "background",
            "source": str(b.get("source") or "user"), "created_at": t, "updated_at": t}


def current(uid):
    """The goal the app shows on its home card: the newest active one."""
    gs = [g for g in db.goal_list(uid) if g.get("is_active")]
    return gs[0] if gs else None


def clean_suggestion(out: dict) -> dict:
    gtype = out.get("suggested_type") if out.get("suggested_type") in TYPES else "scale"
    lo = _num(out.get("suggested_min"), 0)
    hi = _num(out.get("suggested_max"), 1 if gtype == "boolean" else 10)
    target = _num(out.get("suggested_target"), hi)
    if gtype == "boolean":
        lo, hi, target = 0.0, 1.0, 1.0
    hi = max(hi, target, lo + 1)
    return {"suggested_title": " ".join(str(out.get("suggested_title") or "").split())[:60], "suggested_type": gtype,
            "suggested_target": target, "suggested_min": lo, "suggested_max": hi, "reasoning": str(out.get("reasoning") or "")[:300]}


def evidence(uid) -> tuple[str, str]:
    convs = db.conv_list(uid, 15)
    c_txt = "\n".join(f"- {c['started_at'][:10]}: {c['structured'].get('title', '')} - {c['structured'].get('overview', '')[:240]}" for c in convs) or "(none yet)"
    m_txt = "\n".join(f"- {m['content']}" for m in db.mem_list(uid, 30)) or "(none yet)"
    return c_txt, m_txt


def fmt_goal(g: dict) -> str:
    unit = f" {g['unit']}" if g.get("unit") else ""
    return f"{g['title']} ({g['goal_type']}, {g['min_value']:g}-{g['max_value']:g}{unit}, target {g['target_value']:g})"


@router.get("/v1/goals")
async def goal_current(request: Request):
    return current(request.state.uid)


@router.get("/v1/goals/all")
async def goal_all(request: Request):
    return db.goal_list(request.state.uid)


@router.get("/v1/goals/suggest")
async def goal_suggest(request: Request):
    uid = request.state.uid
    convs, mems = evidence(uid)
    goals = "\n".join(f"- {fmt_goal(g)}" for g in db.goal_list(uid)) or "(none)"
    prompt = (providers.load_template("goal_suggest.md").replace("{{goals}}", goals).replace("{{memories}}", mems).replace("{{conversations}}", convs))
    try:
        out = providers._extract_json(await providers.complete(prompt))
        if not isinstance(out, dict) or not out.get("suggested_title"):
            raise ValueError("model gave no usable suggestion")
    except Exception as e:
        log.warning("goal suggestion failed: %s", e)
        return JSONResponse({"detail": "The summary model could not suggest a goal right now."}, status_code=503)
    return clean_suggestion(out)


@router.get("/v1/goals/advice")
async def goal_advice(request: Request):
    uid = request.state.uid
    g = current(uid)
    if not g:
        return {"advice": "Set a goal first, then come back for a next step."}
    convs, mems = evidence(uid)
    hist = db.goal_history(uid, g["id"], 5)
    progress = f"now {g['current_value']:g} of {g['target_value']:g}" + (("; recent: " + ", ".join(f"{h['value']:g}" for h in hist)) if hist else "")
    prompt = (providers.load_template("goal_advice.md").replace("{{goal}}", fmt_goal(g)).replace("{{progress}}", progress)
              .replace("{{memories}}", mems).replace("{{conversations}}", convs))
    try:
        text = " ".join((await providers.complete(prompt)).split())
        if not text:
            raise ValueError("empty reply")
    except Exception as e:
        log.warning("goal advice failed: %s", e)
        return JSONResponse({"detail": "The summary model could not give advice right now."}, status_code=503)
    return {"advice": text[:600]}


@router.post("/v1/goals")
async def goal_create(request: Request):
    g = make_goal(await request.json())
    if not g["title"]:
        return JSONResponse({"detail": "title is empty"}, status_code=400)
    db.goal_put(request.state.uid, g)
    db.goal_history_add(request.state.uid, g["id"], g["created_at"], g["current_value"])
    return g


@router.post("/v1/goals/canonical")
async def goal_canonical(request: Request):
    """The goal typed during onboarding. Idempotent on the Idempotency-Key header."""
    uid, key = request.state.uid, request.headers.get("idempotency-key")
    b = await request.json()
    if key:
        for g in db.goal_list(uid):
            if g.get("idempotency_key") == key:
                return g
    g = make_goal({**b, "goal_type": "boolean", "target_value": 1, "current_value": 0, "min_value": 0, "max_value": 1})
    if not g["title"]:
        return JSONResponse({"detail": "title is empty"}, status_code=400)
    if key:
        g["idempotency_key"] = key
    db.goal_put(uid, g)
    return g


@router.patch("/v1/goals/{gid}/progress")
async def goal_progress(gid: str, request: Request, current_value: float):
    uid = request.state.uid
    g = db.goal_get(uid, gid)
    if not g:
        return JSONResponse({"detail": "not found"}, status_code=404)
    g["current_value"], g["updated_at"] = current_value, now_iso()
    db.goal_put(uid, g)
    db.goal_history_add(uid, gid, g["updated_at"], current_value)
    return g


@router.patch("/v1/goals/{gid}")
async def goal_update(gid: str, request: Request):
    uid = request.state.uid
    g = db.goal_get(uid, gid)
    if not g:
        return JSONResponse({"detail": "not found"}, status_code=404)
    b = await request.json()
    if b.get("title"):
        g["title"] = " ".join(str(b["title"]).split())[:120]
    for k in ("target_value", "current_value", "min_value", "max_value"):
        if b.get(k) is not None:
            g[k] = _num(b[k], g[k])
    if "unit" in b:
        g["unit"] = str(b["unit"])[:20] if b["unit"] else None
    g["max_value"] = max(g["max_value"], g["target_value"])
    g["updated_at"] = now_iso()
    db.goal_put(uid, g)
    if b.get("current_value") is not None:
        db.goal_history_add(uid, gid, g["updated_at"], g["current_value"])
    return g


@router.delete("/v1/goals/{gid}")
async def goal_delete(gid: str, request: Request):
    ok = db.goal_delete(request.state.uid, gid)
    return {"success": ok, "deleted_id": gid}


@router.get("/v1/goals/{gid}/history")
async def goal_history(gid: str, request: Request):
    return [{"date": h["ts"][:10], "recorded_at": h["ts"], "value": h["value"]} for h in db.goal_history(request.state.uid, gid)]
