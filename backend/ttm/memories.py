"""Memories: durable facts about the owner, learned by the configured (local) model from finished conversations.

Flow: a conversation is stored -> `learn_from_conversation` (background task) asks the model for new facts, drops near-duplicates of
what is already known, and stores them. The app's Memories screen reads/edits them through /v3/memories. Nothing leaves the
providers the user configured, and nothing is extracted while a conversation is still being recorded."""
import asyncio
import json
import logging
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import appointments, daily, db, goals, providers
from .config import settings

log = logging.getLogger("ttm.memories")
router = APIRouter()

KNOWN_CAP = 80          # how many existing memories the model sees (newest first), to avoid repeats
MAX_PER_CONV = 6
MAX_LEN = 300
_locks: dict[str, asyncio.Lock] = {}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_memory(uid, content, category="interesting", conversation_id=None, manual=False, visibility="private") -> dict:
    t = now_iso()
    return {
        "id": str(uuid.uuid4()), "uid": uid, "content": content.strip()[:MAX_LEN],
        "category": category if category in ("system", "interesting", "manual", "workflow") else "interesting",
        "created_at": t, "updated_at": t, "conversation_id": conversation_id,
        "reviewed": manual, "user_review": True if manual else None, "manually_added": manual, "edited": False,
        "is_dismissed": False, "is_locked": False, "is_baseline": False, "visibility": visibility if visibility in ("private", "public", "shared") else "private",
        "layer": None, "deleted": False,
    }


_WORD = re.compile(r"[a-z0-9']+")
_STOP = {"the", "a", "an", "is", "are", "was", "were", "to", "of", "and", "in", "on", "at", "for", "with", "that", "this", "user", "user's", "has", "have", "their", "his", "her"}


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def is_duplicate(content: str, existing: list[str], threshold=0.7) -> bool:
    """Word-overlap check so rewordings of a known fact are not stored twice."""
    a = _tokens(content)
    if not a:
        return True
    for e in existing:
        b = _tokens(e)
        if not b:
            continue
        inter = len(a & b)
        if inter / min(len(a), len(b)) >= threshold and inter / len(a | b) >= 0.5:
            return True
    return False


def parse_extraction(text: str) -> list[dict]:
    """The model's JSON -> [{content, category}], bounded and cleaned. Anything malformed yields []."""
    try:
        out = providers._extract_json(text)
    except Exception:
        return []
    rows = out.get("memories") if isinstance(out, dict) else None
    res = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, str):
            r = {"content": r}
        if not isinstance(r, dict):
            continue
        c = " ".join(str(r.get("content") or "").split())
        if len(c) < 8:
            continue
        res.append({"content": c[:MAX_LEN], "category": "system" if r.get("category") == "system" else "interesting"})
    return res[:MAX_PER_CONV]


def parse_candidates(text: str) -> list[dict]:
    """The model's goal_candidates -> bounded, cleaned dicts (same shape as a suggestion). Malformed input yields []."""
    try:
        out = providers._extract_json(text)
    except Exception:
        return []
    rows = out.get("goal_candidates") if isinstance(out, dict) else None
    res = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or len(" ".join(str(r.get("title") or "").split())) < 6:
            continue
        s = goals.clean_suggestion({"suggested_title": r.get("title"), "suggested_type": r.get("type"), "suggested_target": r.get("target"),
                                    "suggested_min": r.get("min"), "suggested_max": r.get("max"), "reasoning": r.get("reasoning")})
        res.append(s)
    return res[:2]


async def extract(conv: dict, known: list[str], language="en", uid=None, goal_titles=()) -> tuple[list[dict], list[dict]]:
    transcript = daily.transcript_of(conv, settings.llm_max_chars)
    prompt = (providers.load_template("memories.md").replace("{{language}}", language)
              .replace("{{known}}", "\n".join(f"- {k}" for k in known) or "(nothing yet)")
              .replace("{{goals}}", "\n".join(f"- {t}" for t in goal_titles) or "(none)")
              .replace("{{context}}", providers.calendar_context(appointments.context_line(conv, daily.user_tz(uid)) if uid else ""))
              .replace("{{transcript}}", transcript))
    text = await providers.complete(prompt)
    return parse_extraction(text), parse_candidates(text)


async def learn_from_conversation(uid: str, conv: dict) -> int:
    """Extract and store new memories for one finished conversation. Returns how many were added. Never raises."""
    try:
        if conv.get("discarded") or conv.get("memories_mined") or db.mem_has_conversation(uid, conv["id"]):
            return 0
        if providers.llm_cfg()["provider"] == "none" or not providers.llm_cfg()["model"]:
            return 0
        if not conv.get("structured", {}).get("overview") and len(conv.get("transcript_segments") or []) < 2:
            return 0
        async with _locks.setdefault(uid, asyncio.Lock()):          # one extraction at a time per user: duplicates are checked against fresh state
            existing = [m["content"] for m in db.mem_list(uid, KNOWN_CAP)]
            goal_titles = [g["title"] for g in db.goal_list(uid)] + [c["title"] for c in db.gc_list(uid, limit=50) if c["status"] in ("pending", "offered")]
            mems, cands = await extract(conv, existing, conv.get("language") or "en", uid, goal_titles)
            added = 0
            for r in mems:
                if is_duplicate(r["content"], existing):
                    continue
                db.mem_put(uid, make_memory(uid, r["content"], r["category"], conv["id"]))
                existing.append(r["content"])
                added += 1
            offered = 0
            for c in cands:
                if goals.add_candidate(uid, c, conv["id"]):
                    offered += 1
            if added or offered:
                log.info("conversation %s: %d memories, %d goal candidates", conv["id"][:8], added, offered)
            fresh = db.conv_get(uid, conv["id"])         # mark it mined even when nothing was worth keeping, so it is not re-read nightly
            if fresh and not fresh.get("memories_mined"):
                fresh["memories_mined"] = True
                db.conv_put(uid, fresh)
            return added
    except Exception as e:
        log.warning("memory extraction skipped for %s: %s", str(conv.get("id"))[:8], e)
        return 0


async def backfill(uid: str, limit=200) -> dict:
    """Run extraction over stored conversations that have not been mined yet (oldest first so facts stack up in order)."""
    convs = [c for c in db.conv_list(uid, limit, 0) if not c.get("memories_mined") and not db.mem_has_conversation(uid, c["id"])]
    added = 0
    for c in reversed(convs):
        added += await learn_from_conversation(uid, c)
    return {"conversations": len(convs), "added": added}


# ---- HTTP: the app's /v3/memories contract ----
def wire(m: dict) -> dict:
    out = dict(m)
    out.setdefault("layer", None)
    out["uid"] = m.get("uid") or ""
    return out


@router.get("/v3/memories")
async def memories_list(request: Request, limit: int = 100, offset: int = 0):
    return [wire(m) for m in db.mem_list(request.state.uid, max(1, min(limit, 500)), max(0, offset))]


@router.get("/v3/memories/ledger-history")
async def memories_ledger():
    return []


@router.post("/v3/memories")
async def memories_create(request: Request):
    b = await request.json()
    content = str(b.get("content") or "").strip()
    if not content:
        return JSONResponse({"detail": "content is empty"}, status_code=400)
    m = make_memory(request.state.uid, content, str(b.get("category") or "manual"), None, manual=True, visibility=str(b.get("visibility") or "private"))
    db.mem_put(request.state.uid, m)
    return wire(m)


@router.delete("/v3/memories")
async def memories_delete_all(request: Request):
    return {"status": "ok", "deleted": db.mem_delete(request.state.uid)}


@router.delete("/v3/memories/{mid}")
async def memories_delete(mid: str, request: Request):
    return {"status": "ok"} if db.mem_delete(request.state.uid, mid) else JSONResponse({"detail": "not found"}, status_code=404)


def _patch(uid, mid, fn):
    m = db.mem_get(uid, mid)
    if not m:
        return None
    fn(m)
    m["updated_at"] = now_iso()
    db.mem_put(uid, m)
    return m


@router.patch("/v3/memories/{mid}")
async def memories_edit(mid: str, request: Request):
    value = str((await request.json()).get("value") or "").strip()
    if not value:
        return JSONResponse({"detail": "value is empty"}, status_code=400)
    m = _patch(request.state.uid, mid, lambda m: m.update(content=value[:MAX_LEN], edited=True))
    return {"status": "ok", "memory": wire(m)} if m else JSONResponse({"detail": "not found"}, status_code=404)


@router.patch("/v3/memories/{mid}/visibility")
async def memories_visibility(mid: str, request: Request, value: str = "private"):
    if value not in ("private", "public", "shared"):
        return JSONResponse({"detail": "bad visibility"}, status_code=400)
    return {"status": "ok"} if _patch(request.state.uid, mid, lambda m: m.update(visibility=value)) else JSONResponse({"detail": "not found"}, status_code=404)


@router.patch("/v3/memories/{mid}/baseline")
async def memories_baseline(mid: str, request: Request, value: bool = False):
    return {"status": "ok"} if _patch(request.state.uid, mid, lambda m: m.update(is_baseline=value)) else JSONResponse({"detail": "not found"}, status_code=404)


@router.post("/v3/memories/{mid}/review")
async def memories_review(mid: str, request: Request, value: bool = True):
    return {"status": "ok"} if _patch(request.state.uid, mid, lambda m: m.update(reviewed=True, user_review=value, is_dismissed=not value)) else JSONResponse({"detail": "not found"}, status_code=404)


@router.post("/v1/ttm/memories/backfill")
async def memories_backfill(request: Request):
    """Mine conversations that predate this feature. Runs in the background; poll GET /v3/memories."""
    uid = request.state.uid
    asyncio.create_task(backfill(uid))
    return {"status": "started"}
