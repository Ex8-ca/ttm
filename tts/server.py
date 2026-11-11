"""TTM voice service: Chatterbox text-to-speech (Resemble AI, MIT) behind a tiny HTTP API, sized for a 16 GB GPU (~3.5 GB used).

POST /synthesize  {"text": "...", "voice": "default" | "<name>", "exaggeration": 0.5, "cfg_weight": 0.5, "temperature": 0.8}
    -> streamed raw PCM16 little-endian mono, 24 kHz (audio/L16), one sentence at a time so playback can start after the first one.
GET  /voices      -> {"voices": ["default", ...]}.  "default" is the built-in voice.  Any .wav/.mp3/.flac/.ogg/.m4a you put in
                     TTS_VOICES_DIR (6-15 s of clean speech of ONE person) becomes a cloned voice with that file name.
GET  /health

Cloned voices: only use recordings of people who agreed to it. Chatterbox adds an inaudible Perth watermark to everything it makes;
this service does not remove it.
"""
import asyncio
import logging
import os
import re
import threading
import time
from pathlib import Path

import numpy as np
import torch
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("ttm-tts")

VOICES_DIR = Path(os.getenv("TTS_VOICES_DIR", "/voices"))
MAX_CHARS = int(os.getenv("TTS_MAX_CHARS", "2000"))
CHUNK_CHARS = int(os.getenv("TTS_CHUNK_CHARS", "240"))
EXTS = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}

app = FastAPI(title="TTM voice service")
_model = None
_lock = threading.Lock()          # one generation at a time: a second request would fight for VRAM
_state = {"loaded": False, "error": None, "device": None, "since": time.time(), "requests": 0}


def _device() -> str:
    want = os.getenv("TTS_DEVICE", "auto")
    if want != "auto":
        return want
    return "cuda" if torch.cuda.is_available() else "cpu"


def _load():
    global _model
    try:
        from chatterbox.tts import ChatterboxTTS
        dev = _device()
        _state["device"] = dev
        log.info("loading Chatterbox on %s ...", dev)
        t = time.time()
        _model = ChatterboxTTS.from_pretrained(device=dev)
        with torch.inference_mode():                     # the first generation compiles kernels (~9 s); pay that here, not on the first reply
            for w in ("Ready.", "This is a longer warm up sentence, so the first real reply does not pay for it."):
                _model.generate(w)
        _state["loaded"] = True
        log.info("Chatterbox ready in %.0fs (sample rate %d)", time.time() - t, _model.sr)
    except Exception as e:                      # keep the process up so /health can say what is wrong
        _state["error"] = f"{type(e).__name__}: {e}"
        log.exception("model load failed")


@app.on_event("startup")
async def _startup():
    threading.Thread(target=_load, daemon=True).start()


def voices() -> dict[str, Path]:
    out = {}
    if VOICES_DIR.exists():
        for p in sorted(VOICES_DIR.iterdir()):
            if p.is_file() and p.suffix.lower() in EXTS:
                out[p.stem] = p
    return out


_SENT = re.compile(r"(?<=[.!?…])\s+|\n+")


def split_text(text: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Sentences, merged up to `limit` characters (tiny pieces sound choppy; huge ones drift)."""
    text = re.sub(r"[*_`#>]+", "", text)                 # markdown marks would be read out
    text = re.sub(r"\s+", " ", text).strip()
    parts, cur = [], ""
    for s in (x.strip() for x in _SENT.split(text) if x.strip()):
        while len(s) > limit:                            # one very long sentence: cut at a comma/space
            cut = max(s.rfind(", ", 0, limit), s.rfind(" ", 0, limit))
            cut = cut if cut > limit // 2 else limit
            parts.append((cur + " " + s[:cut]).strip() if cur else s[:cut].strip())
            cur, s = "", s[cut:].strip(" ,")
        if cur and len(cur) + 1 + len(s) > limit:
            parts.append(cur)
            cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        parts.append(cur)
    parts = [p for p in parts if re.search(r"\w", p)]
    # Time to first sound matters most: split the opening sentence off so it plays while the rest is still being made.
    if parts and len(parts[0]) > 70:
        m = re.match(r"(.{5,}?[.!?…])\s+(.+)", parts[0])
        if m:
            parts[0:1] = [m.group(1), m.group(2)]
    # A long opening sentence still delays the first sound (~1 s of waiting per 40 characters): cut it at its first clause break.
    if parts and len(parts[0]) > 90:
        m = re.match(r"(.{30,85}?[,;:])\s+(.+)", parts[0])
        if m:
            parts[0:1] = [m.group(1), m.group(2)]
    return parts


class Req(BaseModel):
    text: str = Field(min_length=1)
    voice: str = "default"
    exaggeration: float = Field(0.5, ge=0.25, le=2.0)
    cfg_weight: float = Field(0.5, ge=0.0, le=1.0)
    temperature: float = Field(0.8, ge=0.05, le=2.0)


def _gen_one(text: str, prompt: str | None, r: Req) -> bytes:
    with _lock, torch.inference_mode():
        wav = _model.generate(text, audio_prompt_path=prompt, exaggeration=r.exaggeration, cfg_weight=r.cfg_weight,
                              temperature=r.temperature)
        pcm = (wav.squeeze().clamp(-1, 1).float().cpu().numpy() * 32767).astype(np.int16)
        _state["requests"] += 1
        if _state["device"] == "cuda" and _state["requests"] % 5 == 0:
            torch.cuda.empty_cache()
    return pcm.tobytes()


@app.post("/synthesize")
async def synthesize(r: Req):
    if not _state["loaded"]:
        raise HTTPException(503, _state["error"] or "model still loading")
    if len(r.text) > MAX_CHARS:
        raise HTTPException(413, f"text longer than {MAX_CHARS} characters")
    prompt = None
    if r.voice not in ("", "default"):
        v = voices().get(r.voice)
        if v is None:
            raise HTTPException(404, f"no voice named {r.voice!r}")
        prompt = str(v)
    chunks = split_text(r.text)
    if not chunks:
        raise HTTPException(400, "nothing to say")

    async def stream():
        t0 = time.time()
        for i, c in enumerate(chunks):
            pcm = await asyncio.to_thread(_gen_one, c, prompt, r)
            if i == 0:
                log.info("first audio after %.1fs (%d chunk(s), %d chars)", time.time() - t0, len(chunks), len(r.text))
            yield pcm

    return StreamingResponse(stream(), media_type="audio/L16; rate=24000; channels=1", headers={"x-sample-rate": "24000"})


@app.get("/voices")
async def list_voices():
    return {"voices": ["default", *voices().keys()]}


@app.get("/health")
async def health():
    info = {"ok": _state["loaded"], **{k: _state[k] for k in ("loaded", "error", "device", "requests")}}
    if torch.cuda.is_available():
        free, total = torch.cuda.mem_get_info()
        info["vram_used_mb"] = int((total - free) / 2**20)
        info["vram_total_mb"] = int(total / 2**20)
        info["gpu"] = torch.cuda.get_device_name(0)
    return JSONResponse(info, status_code=200 if _state["loaded"] else 503)
