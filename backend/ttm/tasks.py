"""Tasks (the app's "action items"): things that need doing, inferred from conversations by the summary model, plus the ones the owner
adds by hand. Each conversation is turned into tasks exactly once (`tasks_synced`), so deleting a task never brings it back."""
import logging
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from . import db
from .config import settings

log = logging.getLogger("ttm.tasks")
router = APIRouter()

MAX_DESC = 300
_STOP = {"the", "a", "an", "to", "of", "and", "in", "on", "at", "for", "with", "my", "i", "be", "get", "up", "it", "that", "this"}
_WORD = re.compile(r"[a-z0-9']+")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _toks(t: str) -> set[str]:
    return {w for w in _WORD.findall(t.lower()) if w not in _STOP}


def similar(a: str, b: str, threshold=0.8) -> bool:
    x, y = _toks(a), _toks(b)
    return bool(x and y) and len(x & y) / min(len(x), len(y)) >= threshold and len(x & y) / len(x | y) >= 0.6


def parse_due(v) -> str | None:
    """'2026-11-28' / ISO datetime -> UTC ISO string; anything else (null, 'tomorrow', junk) -> None."""
    if not v or not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if "T" not in v and " " not in v.strip():
        d = d.replace(hour=12)                       # a bare date: noon UTC, which is that same calendar day anywhere in the Americas or Europe
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).isoformat()


def make_task(uid, description, conversation_id=None, due_at=None, completed=False, created_at=None) -> dict:
    t = created_at or now_iso()
    return {"id": str(uuid.uuid4()), "description": " ".join(str(description).split())[:MAX_DESC], "completed": bool(completed),
            "completed_at": t if completed else None, "created_at": t, "updated_at": t, "due_at": due_at, "conversation_id": conversation_id,
            "is_locked": False, "exported": False, "sort_order": 0, "indent_level": 0, "source": "ttm"}


def owner_present(conv: dict) -> bool:
    """With speaker recognition on, a conversation only produces tasks if the owner actually spoke in it: a TV drama in the next room has
    plenty of 'action items' but none of them are the owner's. (Without speaker recognition nothing is marked as the owner, so no gate.)"""
    if not settings.speakers_enabled:
        return True
    segs = conv.get("transcript_segments") or []
    mine = sum(1 for s in segs if s.get("is_user"))
    return mine >= 3 and (mine / max(1, len(segs)) >= 0.15 or mine >= 10)


def sync_conversation(uid: str, conv: dict) -> int:
    """Turn the conversation's summarized action items into tasks, once. Returns how many were added. The caller persists conv."""
    if conv.get("tasks_synced") or conv.get("discarded"):
        return 0
    items = (conv.get("structured") or {}).get("action_items") or [] if owner_present(conv) else []
    active = [t["description"] for t in db.task_list(uid, completed=False, limit=300)]
    added = 0
    for a in items:
        d = " ".join(str(a.get("description") or "").split()) if isinstance(a, dict) else ""
        if len(d) < 4 or any(similar(d, x) for x in active):
            continue
        db.task_put(uid, make_task(uid, d, conv["id"], parse_due(a.get("due")), bool(a.get("completed")), conv.get("finished_at") or conv.get("created_at")))
        active.append(d)
        added += 1
    conv["tasks_synced"] = True
    if added:
        log.info("conversation %s: %d tasks", str(conv["id"])[:8], added)
    return added


def import_existing(uid: str) -> dict:
    """One-off: tasks for conversations summarized before tasks existed. Safe to repeat (each conversation is done once)."""
    done = added = 0
    for c in reversed(db.conv_list(uid, 1000, 0)):
        if c.get("tasks_synced") or not (c.get("structured") or {}).get("action_items"):
            continue
        added += sync_conversation(uid, c)
        db.conv_put(uid, c)
        done += 1
    return {"conversations": done, "added": added}


# ---- HTTP: the app's /v1/action-items contract ----
def wire(t: dict) -> dict:
    out = dict(t)
    out.setdefault("exported", False)
    return out


@router.get("/v1/action-items")
async def tasks_list(request: Request, limit: int = 50, offset: int = 0, completed: bool | None = None, conversation_id: str | None = None,
                     start_date: str | None = None, end_date: str | None = None, due_start_date: str | None = None, due_end_date: str | None = None):
    def iso(v):
        return parse_due(v) if v else None
    rows = db.task_list(request.state.uid, completed, conversation_id, max(1, min(limit, 500)) + 1, max(0, offset),
                        iso(start_date), iso(end_date), iso(due_start_date), iso(due_end_date))
    n = max(1, min(limit, 500))
    return {"action_items": [wire(t) for t in rows[:n]], "has_more": len(rows) > n}


@router.get("/v1/action-items/{tid}")
async def tasks_get(tid: str, request: Request):
    t = db.task_get(request.state.uid, tid)
    return wire(t) if t else JSONResponse({"detail": "not found"}, status_code=404)


@router.post("/v1/action-items")
async def tasks_create(request: Request):
    b = await request.json()
    d = " ".join(str(b.get("description") or "").split())
    if not d:
        return JSONResponse({"detail": "description is empty"}, status_code=400)
    t = make_task(request.state.uid, d, b.get("conversation_id"), parse_due(b.get("due_at")), bool(b.get("completed")))
    db.task_put(request.state.uid, t)
    return wire(t)


@router.post("/v1/action-items/batch-delete")
async def tasks_batch_delete(request: Request):
    ids = [str(i) for i in ((await request.json()).get("ids") or [])][:500]
    gone = db.task_delete(request.state.uid, ids)
    return {"status": "ok", "deleted_count": len(gone), "deleted_ids": gone}


@router.patch("/v1/action-items/batch")
async def tasks_batch_update(request: Request):
    uid, ids = request.state.uid, []
    for it in ((await request.json()).get("items") or [])[:500]:
        t = db.task_get(uid, str(it.get("id")))
        if not t:
            continue
        for k in ("sort_order", "indent_level"):
            if isinstance(it.get(k), int):
                t[k] = it[k]
        db.task_put(uid, t)
        ids.append(t["id"])
    return {"status": "ok", "updated_count": len(ids), "updated_ids": ids}


@router.patch("/v1/action-items/{tid}")
async def tasks_update(tid: str, request: Request):
    uid = request.state.uid
    t = db.task_get(uid, tid)
    if not t:
        return JSONResponse({"detail": "not found"}, status_code=404)
    b = await request.json()
    if b.get("description"):
        t["description"] = " ".join(str(b["description"]).split())[:MAX_DESC]
    if "completed" in b and b["completed"] is not None:
        done = bool(b["completed"])
        if done != t["completed"]:
            t["completed"], t["completed_at"] = done, now_iso() if done else None
    if "due_at" in b:                                  # an explicit null clears the deadline
        t["due_at"] = parse_due(b["due_at"])
    for k in ("exported", "export_platform", "apple_reminder_id", "export_date", "sort_order", "indent_level"):
        if k in b:
            t[k] = b[k]
    t["updated_at"] = now_iso()
    db.task_put(uid, t)
    return wire(t)


@router.delete("/v1/action-items/{tid}")
async def tasks_delete(tid: str, request: Request):
    return Response(status_code=204) if db.task_delete(request.state.uid, [tid]) else JSONResponse({"detail": "not found"}, status_code=404)


@router.post("/v1/ttm/tasks/import")
async def tasks_import(request: Request):
    return import_existing(request.state.uid)
