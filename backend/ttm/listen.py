"""/v4/listen - the live audio WebSocket the app speaks.

app -> server : binary frames (codec per ?codec=), small JSON text messages (client state; ignored)
server -> app : {"type":"service_status","status":"ready"} on connect, then JSON arrays of transcript segments as speech is
                recognised, and {"type":"memory_created","memory":<conversation>,"messages":[]} when a conversation ends.
A conversation ends after `conversation_timeout` seconds without new speech, or when the socket closes.
"""
import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timezone

import numpy as np
from fastapi import WebSocket, WebSocketDisconnect

from . import appointments, audio, daily, db, memories, people, providers, speakers
from .auth import ws_uid
from .config import settings

log = logging.getLogger("ttm.listen")


_bg_tasks: set = set()


def _bg(coro):
    """Fire-and-forget that keeps a reference (asyncio only holds weak refs to tasks)."""
    t = asyncio.ensure_future(coro)
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def make_vad():
    import sherpa_onnx
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = settings.vad_model
    cfg.silero_vad.threshold = 0.5
    cfg.silero_vad.min_silence_duration = 0.6   # a pause this long closes an utterance
    cfg.silero_vad.min_speech_duration = 0.25
    cfg.silero_vad.max_speech_duration = 20.0   # force a split on very long speech
    cfg.sample_rate = 16000
    return sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=90)


STT_RENOTIFY_S = 60


class Session:
    def __init__(self, ws: WebSocket, uid: str, language: str, timeout: int):
        self.ws, self.uid, self.language, self.timeout = ws, uid, language, timeout
        self.vad = make_vad()
        self.queue: asyncio.Queue = asyncio.Queue()
        self.segments: list[dict] = []
        self.embs: dict = {}      # segment id -> voice embedding, kept until the conversation is stored
        self.conv_t0 = None                  # stream-time (s) of the first segment in the current conversation
        self.conv_wall0 = None
        self.last_speech_wall = 0.0
        self.session_wall0 = time.time()
        self.stt_failed_notified = False
        self.stt_failed_at = 0.0
        self.closed = False
        self.finalizing: list[asyncio.Task] = []

    async def send(self, obj):
        if self.closed:
            return
        try:
            await self.ws.send_text(json.dumps(obj))
        except Exception:
            self.closed = True

    # ---- audio in ----
    def feed(self, samples: np.ndarray):
        if samples.size == 0:
            return
        self.vad.accept_waveform(samples)
        self._drain_vad()

    def _drain_vad(self):
        while not self.vad.empty():
            seg = self.vad.front
            self.queue.put_nowait((seg.start / 16000.0, np.array(seg.samples, dtype=np.float32)))
            self.vad.pop()

    def flush(self):
        self.vad.flush()
        self._drain_vad()

    # ---- recognise ----
    async def worker(self):
        while True:
            item = await self.queue.get()
            if item is None:
                return
            start, x = item
            try:
                text = await providers.transcribe(x, self.language)
                self.stt_failed_notified = False
            except Exception as e:
                log.warning("stt failed: %s", e)
                # tell the app again if it keeps failing (a long recording must not stay silent after one early notice)
                if not self.stt_failed_notified or time.time() - self.stt_failed_at > STT_RENOTIFY_S:
                    self.stt_failed_notified = True
                    self.stt_failed_at = time.time()
                    await self.send({"type": "service_status", "status": "stt_failed", "status_text": "Transcription server unreachable"})
                continue
            if not text:
                continue
            name, _score, emb = (None, 0.0, None)
            if speakers.available():
                name, _score, emb = await asyncio.to_thread(speakers.identify_emb, x)
            if self.conv_t0 is None:
                self.conv_t0, self.conv_wall0 = start, self.session_wall0 + start
            seg = {
                "id": str(uuid.uuid4()), "text": text,
                "speaker": "SPEAKER_00", "speaker_id": 0,
                "is_user": (name == people.user_voice_id(self.uid)) if speakers.available() else True,
                "start": round(start - self.conv_t0, 2), "end": round(start - self.conv_t0 + x.size / 16000.0, 2),
                "translations": [], "speech_profile_processed": True, "stt_provider": "ttm",
            }
            if name and name != people.user_voice_id(self.uid):
                seg["person_id"] = name
            if emb is not None:
                self.embs[seg["id"]] = emb
            self.segments.append(seg)
            self.last_speech_wall = time.time()
            await self.send([seg])

    # ---- conversations ----
    async def maybe_finalize_on_silence(self):
        while not self.closed:
            await asyncio.sleep(2)
            if self.segments and time.time() - self.last_speech_wall > self.timeout:
                await self.finalize()

    async def finalize(self):
        segs, wall0 = self.segments, self.conv_wall0 or time.time()
        self.segments, self.conv_t0, self.conv_wall0 = [], None, None
        embs = {s["id"]: self.embs.pop(s["id"]) for s in segs if s["id"] in self.embs}
        if not segs:
            return
        names = {}
        lines = []
        for s in segs:
            who = s.get("person_id") or ("You" if s["is_user"] else "Speaker")
            m, sec = divmod(int(s["start"]), 60)
            lines.append(f"[{m:02d}:{sec:02d}] {who}: {s['text']}")
        transcript = "\n".join(lines)
        if len(" ".join(s["text"] for s in segs)) < settings.min_conversation_chars:
            log.info("conversation too short, dropped")
            return
        # Plain first-words title now (instant); the model summary is added below, and the nightly job retries it if that fails.
        title = providers.quick_title(transcript)
        now = time.time()
        conv = {
            "id": str(uuid.uuid4()), "created_at": iso(now), "started_at": iso(wall0), "finished_at": iso(max(now, wall0)),
            "language": self.language, "status": "completed", "discarded": False, "starred": False, "is_locked": False,
            "structured": {"title": title, "overview": " ".join(x["text"] for x in segs)[:200], "emoji": "", "category": "other", "action_items": []},
            "transcript_segments": segs, "apps_results": [], "plugins_results": [], "photos": [], "audio_files": [],
        }
        # Summarize right away with the configured (local) model; if it is slow or down the plain title stays and the nightly job retries.
        try:
            appointments.link_conversation(self.uid, conv)          # the summary below then knows which appointment this was
        except Exception as e:
            log.warning("calendar link skipped: %s", e)
        try:
            await asyncio.wait_for(daily.digest_conversation(conv, self.language, self.uid), 90)
        except Exception as e:
            log.warning("immediate summary skipped: %s", e)
        await asyncio.to_thread(db.conv_put, self.uid, conv)
        if embs:
            await asyncio.to_thread(db.emb_put_many, self.uid, embs)
        log.info("conversation %s stored (%d segments)", conv["id"], len(segs))
        _bg(memories.learn_from_conversation(self.uid, conv))          # facts for the Memories screen; never blocks or fails the conversation
        await self.send({"type": "memory_created", "memory": conv, "messages": []})


async def listen(ws: WebSocket, language="en", sample_rate=8000, codec="pcm8", conversation_timeout=120, **_ignored):
    uid = await ws_uid(ws)
    if not uid:
        await ws.close(code=4401)
        return
    try:
        dec = audio.Decoder(codec, sample_rate)
    except audio.UnsupportedCodec:
        await ws.close(code=4415)
        return
    await ws.accept()
    s = Session(ws, uid, language, max(5, int(conversation_timeout)))
    await s.send({"type": "service_status", "status": "ready"})
    tasks = [asyncio.create_task(s.worker()), asyncio.create_task(s.maybe_finalize_on_silence())]
    try:
        while True:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                break
            if m.get("bytes"):
                s.feed(dec.decode(m["bytes"]))
            # text frames (client state, evidence-frame headers) carry nothing we need yet
    except WebSocketDisconnect:
        pass
    finally:
        s.flush()
        await s.queue.put(None)
        try:
            await asyncio.wait_for(tasks[0], 120)      # let queued utterances finish transcribing
        except Exception:
            pass
        tasks[1].cancel()
        s.closed = True
        await s.finalize()                                # stored even though the socket is gone
