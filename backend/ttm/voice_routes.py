"""Routes behind the app's Voice Profile and Identifying Others screens. Included before the catch-all so they win over contract replies."""
import asyncio
import logging

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse, Response

from . import db, people, speakers

log = logging.getLogger("ttm.voice")
router = APIRouter()


def _err(detail: str, code: int = 400):
    return JSONResponse({"detail": detail}, status_code=code)


# ---- your own voice profile ----
@router.get("/v3/speech-profile")
async def has_profile(request: Request):
    return {"has_profile": people.has_voice(people.user_voice_id(request.state.uid))}


@router.get("/v3/speech-profile/stt-availability")
async def stt_availability():
    return {"available": True}


@router.get("/v4/speech-profile")
async def profile_url():
    return {"url": None}      # the sample itself is never kept; only the voiceprint derived from it


@router.post("/v3/upload-audio")
async def upload_profile(request: Request, file: UploadFile = File(...)):
    if not speakers.available():
        return _err("Speaker recognition is not enabled on this server (TTM_SPEAKERS=1 and a speaker model are required).", 503)
    data = await file.read()
    if len(data) > 60 * 1024 * 1024:
        return _err("Recording is too large.", 413)
    try:
        x = await asyncio.to_thread(people.decode_audio, data)
        secs = await asyncio.to_thread(people.enroll_user, request.state.uid, x)
    except ValueError as e:
        return _err(str(e))
    except Exception as e:
        log.warning("voice enrollment failed: %s", type(e).__name__)
        return _err("Could not create the voice profile.", 500)
    log.info("voice profile saved (%.0f s of speech)", secs)       # never log the vector
    return {"url": "ttm-local"}


@router.get("/v3/speech-profile/expand")
async def expand_get():
    return []


@router.delete("/v3/speech-profile/expand")
async def expand_delete():
    return {"status": "ok"}


# ---- people ----
@router.get("/v1/users/people")
async def list_people(request: Request):
    out = people.list_people(request.state.uid)
    return JSONResponse(out, headers={"x-omi-list-truncated": "false"})


@router.post("/v1/users/people")
async def create_person(request: Request):
    name = str((await request.json()).get("name", "")).strip()
    if not name:
        return _err("name is required")
    return people.create(request.state.uid, name)


@router.get("/v1/users/people/{pid}")
async def get_person(pid: str, request: Request):
    p = people.get_person(request.state.uid, pid)
    return p if p else _err("person not found", 404)


@router.patch("/v1/users/people/{pid}/name")
async def rename_person(pid: str, value: str, request: Request):
    return {"status": "ok"} if people.rename(request.state.uid, pid, value) else _err("person not found", 404)


@router.patch("/v1/users/people/{pid}/pinned")
async def pin_person(pid: str, value: bool, request: Request):
    return {"status": "ok"} if people.pin(request.state.uid, pid, value) else _err("person not found", 404)


@router.delete("/v1/users/people/{pid}")
async def delete_person(pid: str, request: Request):
    return Response(status_code=204) if people.delete(request.state.uid, pid) else _err("person not found", 404)


@router.delete("/v1/users/people/{pid}/speech-samples/{idx}")
async def delete_sample(pid: str, idx: int, request: Request):
    # a person's voice is one averaged voiceprint, not separate clips: removing "a sample" resets what was learned
    return {"status": "ok"} if people.forget_voice(request.state.uid, pid) else _err("person not found", 404)


@router.get("/v1/users/people/{pid}/voice-matches")
async def voice_matches(pid: str):
    return {"matches": []}


# ---- labelling segments in a conversation (this is how a person's voice is learned) ----
async def _assign(cid: str, request: Request, speaker_id: int | None = None):
    uid = request.state.uid
    try:
        body = await request.json()
    except Exception:
        body = {}
    q = request.query_params
    assign_type = body.get("assign_type") or q.get("assign_type") or "person_id"
    value = body.get("value", q.get("value"))
    ids = list(body.get("segment_ids") or [])
    if not ids and speaker_id is not None:
        conv = db.conv_get(uid, cid)
        ids = [s["id"] for s in (conv or {}).get("transcript_segments", []) if s.get("speaker_id") == speaker_id]
    ok, msg = await asyncio.to_thread(people.label_segments, uid, cid, ids, assign_type, value)
    if not ok:
        return _err(msg, 404 if "not found" in msg else 400)
    log.info("labelled: %s", msg)
    return {"status": "ok"}


@router.patch("/v1/conversations/{cid}/segments/assign-bulk")
async def assign_bulk(cid: str, request: Request):
    return await _assign(cid, request)


@router.patch("/v1/conversations/{cid}/assign-speaker/{speaker_id}")
async def assign_speaker(cid: str, speaker_id: int, request: Request):
    return await _assign(cid, request, speaker_id)


@router.post("/v1/conversations/{cid}/speakers/{speaker_id}/reject")
async def reject_speaker(cid: str, speaker_id: int, request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    conv = people.clear_labels(request.state.uid, cid, body.get("segment_ids"), speaker_id)
    return conv if conv else _err("conversation not found", 404)
