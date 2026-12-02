"""Routes for chat, voice questions and spoken replies. Included before the catch-all so they win over contract replies."""
import asyncio
import json
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import chat, db, hermes_voice, people, providers, speech

log = logging.getLogger("ttm.chat")
router = APIRouter()


def _err(detail, code=400):
    return JSONResponse({"detail": detail}, status_code=code)


# ---- chat sessions / messages ----
def _session_wire(s):
    return {"id": s["id"], "created_at": s["created_at"], "updated_at": s["updated_at"], "title": s.get("title") or "New chat",
            "message_count": s.get("message_count", 0), "starred": bool(s.get("starred")), "preview": s.get("preview")}


@router.post("/v2/chat-sessions")
async def session_create(request: Request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    return _session_wire(chat.session_new(request.state.uid, (body or {}).get("context")))


@router.get("/v2/chat-sessions")
async def session_list(request: Request, limit: int = 50, offset: int = 0, context_type: str | None = None, context_id: str | None = None):
    """No filter = your main threads. With context_type=conversation&context_id=<id> = only that conversation's threads."""
    rows = db.chat_session_list(request.state.uid, limit, offset, context_type, context_id)
    return [_session_wire(s) for s in rows if s.get("message_count", 0) > 0 or s.get("title") not in (None, "", "New chat")]


@router.post("/v1/ttm/conversation-chat")
async def conversation_chat(request: Request):
    """The thread belonging to one conversation (created on first use) so 'Ask about this conversation' has its own history."""
    uid = request.state.uid
    cid = str((await request.json()).get("conversation_id", "")).strip()
    if not cid or not db.conv_get(uid, cid):
        return _err("conversation not found", 404)
    return _session_wire(chat.conversation_session(uid, cid))


@router.delete("/v2/chat-sessions/{sid}")
async def session_delete(sid: str, request: Request):
    return {"status": "ok"} if db.chat_session_delete(request.state.uid, sid) else _err("not found", 404)


@router.post("/v2/chat/generate-title")
async def generate_title(request: Request):
    b = await request.json()
    first = next((m["text"] for m in b.get("messages", []) if m.get("sender") == "human"), "")
    title = (first.strip().rstrip("?.! ")[:48] or "New chat")
    if b.get("session_id"):
        chat.session_touch(request.state.uid, b["session_id"], title=title)
    return {"title": title}


@router.get("/v2/messages")
async def messages(request: Request, chat_session_id: str | None = None, limit: int = 100, offset: int = 0):
    uid = request.state.uid
    if chat_session_id and not db.chat_session_get(uid, chat_session_id):
        return []
    sid = chat_session_id or (db.chat_session_list(uid, 1) or [{"id": None}])[0]["id"]     # no id = the current MAIN thread
    return db.chat_messages(uid, sid, limit=limit, offset=offset) if sid else []


@router.delete("/v2/messages")
async def clear_messages(request: Request, chat_session_id: str | None = None):
    """Clear Chat: removes the messages of that thread (or of the current main thread) and keeps the thread itself."""
    uid = request.state.uid
    sid = chat_session_id or (db.chat_session_list(uid, 1) or [{"id": None}])[0]["id"]
    if sid and db.chat_session_get(uid, sid):
        db.chat_messages_clear(uid, sid)
        s = db.chat_session_get(uid, sid)
        s.update(message_count=0, preview=None, title="New chat")
        chat.session_save(uid, s)
    m = chat._msg(uid, sid or "", "ai", "")
    return m


@router.post("/v2/messages")
async def send_message(request: Request, chat_session_id: str | None = None):
    uid = request.state.uid
    body = await request.json()
    text = str(body.get("text", "")).strip()
    if not text:
        return _err("empty message")
    ctx = body.get("context") or {}
    sess = db.chat_session_get(uid, chat_session_id) if chat_session_id else None
    if sess is None:
        # no (valid) thread named: a conversation question goes to that conversation's thread, anything else to the current main thread
        if ctx.get("type") == "conversation" and ctx.get("id") and db.conv_get(uid, str(ctx["id"])):
            sess = chat.conversation_session(uid, str(ctx["id"]))
        else:
            sess = chat.main_session(uid)
    scope = chat.scope_of(sess, ctx)
    return StreamingResponse(chat.reply(uid, sess["id"], text, only_conv=scope), media_type="text/event-stream")


# ---- voice questions ----
async def _transcribe_upload(files, language) -> str:
    texts = []
    for f in files:
        x = await asyncio.to_thread(people.decode_audio, await f.read())
        t = await providers.transcribe(x, language or "en")
        if t:
            texts.append(t)
    return " ".join(texts).strip()


def _form_files(form):
    files = [v for k, v in form.multi_items() if hasattr(v, "read")]
    return files, form.get("language")


@router.post("/v2/voice-message/transcribe")
async def voice_transcribe(request: Request):
    files, lang = _form_files(await request.form())
    if not files:
        return _err("no audio")
    try:
        t = await _transcribe_upload(files, lang)
    except ValueError as e:
        return _err(str(e))
    except Exception as e:
        log.warning("transcribe failed: %s", type(e).__name__)
        return _err("transcription server unavailable", 503)
    return {"transcript": t, "language": lang, "outcome": "ok" if t else "empty_transcript"}


@router.post("/v2/voice-messages")
async def voice_message(request: Request):
    """Speak a question, get the answer streamed back (the app reads it aloud with /v2/tts/synthesize)."""
    uid = request.state.uid
    form = await request.form()
    assistant = form.get("assistant")
    if assistant not in (None, "hermes"):
        return _err("unknown voice assistant")
    if assistant == "hermes":
        if not hermes_voice.configured():
            return _voice_error("hermes_unavailable", "Talk to Hermes is not configured on this server.")
        if not hermes_voice.allowed(uid, request.client.host if request.client else None):
            return _voice_error("hermes_unavailable", "Talk to Hermes is not enabled for this device.")
    files, lang = _form_files(form)
    if not files:
        return _err("no audio")
    try:
        question = await _transcribe_upload(files, lang)
    except Exception as e:
        log.warning("voice question transcription failed: %s", type(e).__name__)
        return _err("transcription server unavailable", 503)
    if not question:
        return _voice_error("empty_transcript", "I did not catch that.")
    if assistant == "hermes":
        return StreamingResponse(hermes_voice.reply(uid, question), media_type="text/event-stream")
    sid = chat.main_session(uid)["id"]

    async def stream():
        human_id = None
        q = chat._msg(uid, sid, "human", question)
        human_id = q["id"]
        yield "message: " + chat.b64(q) + "\n\n"               # the app shows what it heard
        async for line in chat.reply(uid, sid, question, human_id=human_id):
            yield line

    return StreamingResponse(stream(), media_type="text/event-stream")


def _voice_error(code, message):
    async def stream():
        yield hermes_voice.error_frame(code, message)
    return StreamingResponse(stream(), media_type="text/event-stream")


# ---- spoken replies ----
@router.get("/v1/tts/voices")
async def tts_voices(request: Request):
    names = await speech.list_voices()
    return {"default_voice_id": "default", "voices": [{"id": n, "name": "Built-in voice" if n == "default" else n.replace("_", " ").title()} for n in names]}


@router.get("/v1/users/voice")
async def get_voice(request: Request):
    return {"voice_id": speech.preferred_voice(request.state.uid)}


@router.put("/v1/users/voice")
async def put_voice(request: Request):
    v = str((await request.json()).get("voice_id", "")).strip()
    if v not in await speech.list_voices():
        return _err("unknown voice", 400)
    db.kv_set(request.state.uid, "assistant_voice", v)
    return {"voice_id": v}


@router.post("/v2/tts/synthesize")
async def synthesize(request: Request):
    if not speech.configured():
        return JSONResponse({"detail": "voice service not configured"}, status_code=503)
    b = await request.json()
    text = str(b.get("text", "")).strip()
    if not text:
        return _err("empty text")
    voice = await speech.resolve_voice(request.state.uid, b.get("voice_id"))
    gen = speech.mp3_stream(text[:2000], voice)
    try:
        first = await gen.__anext__()                         # fail with a clean 503 (the app falls back to the phone's voice)
    except StopAsyncIteration:
        return JSONResponse({"detail": "no audio"}, status_code=503)
    except Exception as e:
        log.warning("tts unavailable: %s", e)
        return JSONResponse({"detail": "voice service unavailable"}, status_code=503, headers={"retry-after": "10"})

    async def body():
        yield first
        async for chunk in gen:
            yield chunk

    return StreamingResponse(body(), media_type="audio/mpeg")
