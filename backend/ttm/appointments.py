"""Calendar: the phone reads its own calendar (whatever accounts it already syncs) and pushes upcoming/recent events here; the
server stores them and ties each conversation to the appointment it happened during. That event then gives the summary,
memories and goals a piece of true context ("this was the 1 pm visit with Dr Mel Brooks"). Events never leave this server."""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import db

log = logging.getLogger("ttm.calendar")
router = APIRouter()

GRACE = timedelta(minutes=5)         # people arrive early and run over: the appointment window is stretched this much on both sides
MIN_OVERLAP_S = 60                   # a conversation must share at least a minute with the appointment...
MIN_SHARE = 0.25                     # ...or at least a quarter of the conversation must fall inside it
MAX_EVENT_H = 12                     # longer than this is a banner (trip, conference week), not an appointment


def parse(ts: str) -> datetime:
    d = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).isoformat()


def clean_event(e: dict) -> dict | None:
    """One event from the phone -> stored form, or None if unusable. All-day events are kept but flagged: they never get linked."""
    try:
        start, end = parse(e["start"]), parse(e["end"])
        eid = str(e["event_id"]).strip()
    except (KeyError, ValueError, TypeError):
        return None
    if not eid or end < start:
        return None
    people = [a for a in (e.get("attendees") or []) if isinstance(a, dict)]
    return {"event_id": eid[:200], "title": " ".join(str(e.get("title") or "(no title)").split())[:200], "start_ts": iso(start), "end_ts": iso(end),
            "all_day": bool(e.get("all_day")) or (end - start) >= timedelta(hours=MAX_EVENT_H),
            "location": " ".join(str(e.get("location") or "").split())[:200],
            "attendees": [str(a.get("name") or a.get("email") or "")[:80] for a in people if a.get("name") or a.get("email")][:20],
            "attendee_emails": [str(a["email"])[:120] for a in people if a.get("email")][:20],
            "status": str(e.get("status") or "")[:20], "calendar": str(e.get("calendar") or "")[:80]}


def wire(e: dict) -> dict:
    """The app's CalendarEventLink."""
    return {"event_id": e["event_id"], "title": e["title"], "attendees": e.get("attendees", []), "attendee_emails": e.get("attendee_emails", []),
            "start_time": e["start_ts"], "end_time": e["end_ts"], "html_link": None}


def overlap_s(a0, a1, b0, b1) -> float:
    return max(0.0, (min(a1, b1) - max(a0, b0)).total_seconds())


def best_event(uid: str, started_at: str, finished_at: str) -> dict | None:
    """The appointment a conversation belongs to: the one it overlaps most (appointment stretched by GRACE); on a tie the shorter, more
    specific event wins. Declined/cancelled and all-day events are never chosen."""
    c0, c1 = parse(started_at), parse(finished_at)
    if c1 <= c0:
        c1 = c0 + timedelta(seconds=1)
    best, best_key = None, None
    for e in db.cal_between(uid, iso(c0 - GRACE), iso(c1 + GRACE)):
        if e.get("all_day") or e.get("status") in ("declined", "canceled", "cancelled"):
            continue
        e0, e1 = parse(e["start_ts"]) - GRACE, parse(e["end_ts"]) + GRACE
        ov = overlap_s(c0, c1, e0, e1)
        if ov < MIN_OVERLAP_S and ov / max(1.0, (c1 - c0).total_seconds()) < MIN_SHARE:
            continue
        key = (round(ov), -(parse(e["end_ts"]) - parse(e["start_ts"])).total_seconds())
        if best_key is None or key > best_key:
            best, best_key = e, key
    return best


def link_conversation(uid: str, conv: dict) -> bool:
    """Set conv['calendar_event'] when an appointment matches. Respects a manual unlink. Returns True if it changed the conversation."""
    if conv.get("calendar_event") or conv.get("calendar_unlinked") or conv.get("discarded"):
        return False
    e = best_event(uid, conv["started_at"], conv["finished_at"])
    if not e:
        return False
    conv["calendar_event"] = wire(e)
    return True


def context_line(conv: dict, tz) -> str:
    """One sentence for the model prompts. Empty when the conversation has no appointment."""
    ev = conv.get("calendar_event")
    if not ev:
        return ""
    s, e = parse(ev["start_time"]).astimezone(tz), parse(ev["end_time"]).astimezone(tz)
    who = ", ".join(ev.get("attendees") or [])
    return f'"{ev["title"]}" {s:%H:%M}-{e:%H:%M}' + (f" with {who}" if who else "")


# ---- HTTP ----
@router.put("/v1/ttm/calendar/events")
async def calendar_push(request: Request):
    """The phone sends {window_start, window_end, events:[{event_id,title,start,end,all_day,location,attendees:[{name,email}],status}]}.
    Everything the server holds that STARTS inside the window is replaced by this list."""
    b = await request.json()
    try:
        ws, we = iso(parse(b["window_start"])), iso(parse(b["window_end"]))
    except (KeyError, ValueError, TypeError):
        return JSONResponse({"detail": "window_start and window_end are required"}, status_code=400)
    if parse(we) - parse(ws) > timedelta(days=120):
        return JSONResponse({"detail": "window too large"}, status_code=400)
    events = [x for x in (clean_event(e) for e in (b.get("events") or [])[:2000]) if x]
    events = [e for e in events if ws <= e["start_ts"] < we]
    uid = request.state.uid
    db.cal_replace_window(uid, ws, we, events)
    linked = 0
    for c in db.conv_list(uid, 200):          # events that arrive after a conversation (phone syncs lazily) still get tied to it
        if c["started_at"] >= ws and link_conversation(uid, c):
            db.conv_put(uid, c)
            linked += 1
    return {"status": "ok", "stored": len(events), "linked_conversations": linked}


@router.get("/v1/calendar/google/events")
async def calendar_list(request: Request, time_min: str | None = None, time_max: str | None = None, q: str | None = None, max_results: int = 20):
    """The app's event picker (the path keeps its upstream name; the data is the phone's calendar)."""
    now = datetime.now(timezone.utc)
    t0 = iso(parse(time_min)) if time_min else iso(now - timedelta(days=7))
    t1 = iso(parse(time_max)) if time_max else iso(now + timedelta(days=7))
    rows = [e for e in db.cal_between(request.state.uid, t0, t1) if not e.get("all_day")]
    if q:
        rows = [e for e in rows if q.lower() in (e["title"] + " " + " ".join(e.get("attendees", []))).lower()]
    return [wire(e) for e in rows[:max(1, min(max_results, 100))]]


@router.post("/v1/conversations/{cid}/calendar-event/auto-link")
async def calendar_auto_link(cid: str, request: Request):
    uid = request.state.uid
    conv = db.conv_get(uid, cid)
    if not conv:
        return JSONResponse({"detail": "not found"}, status_code=404)
    conv.pop("calendar_unlinked", None)           # asking explicitly overrides an earlier unlink
    if not conv.get("calendar_event"):
        link_conversation(uid, conv)
    if not conv.get("calendar_event"):
        return JSONResponse({"detail": "no overlapping event"}, status_code=404)
    db.conv_put(uid, conv)
    return conv["calendar_event"]


@router.post("/v1/conversations/{cid}/calendar-event")
async def calendar_link(cid: str, request: Request):
    uid = request.state.uid
    conv = db.conv_get(uid, cid)
    ev = db.cal_get(uid, str((await request.json()).get("event_id") or ""))
    if not conv or not ev:
        return JSONResponse({"detail": "not found"}, status_code=404)
    conv["calendar_event"] = wire(ev)
    conv.pop("calendar_unlinked", None)
    db.conv_put(uid, conv)
    return conv["calendar_event"]


@router.delete("/v1/conversations/{cid}/calendar-event")
async def calendar_unlink(cid: str, request: Request):
    uid = request.state.uid
    conv = db.conv_get(uid, cid)
    if not conv:
        return JSONResponse({"detail": "not found"}, status_code=404)
    conv["calendar_event"] = None
    conv["calendar_unlinked"] = True              # the automatic linker must not put it back
    db.conv_put(uid, conv)
    return {"status": "ok"}
