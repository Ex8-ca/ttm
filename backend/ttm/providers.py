"""Pluggable providers. STT: any OpenAI-compatible transcription endpoint. LLM: OpenAI-compatible chat or Anthropic."""
import io
import json
import logging
import re
import wave
from pathlib import Path

import httpx
import numpy as np

from . import db
from .config import settings

log = logging.getLogger("ttm.providers")

TEMPLATES = Path(__file__).parent / "templates"


def pcm_to_wav(samples_f32: np.ndarray, rate=16000) -> bytes:
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(samples_f32, -1, 1) * 32767).astype("<i2").tobytes())
    return b.getvalue()


async def transcribe(samples_f32: np.ndarray, language="en") -> str:
    headers = {"Authorization": f"Bearer {settings.stt_api_key}"} if settings.stt_api_key else {}
    data = {"model": settings.stt_model, "response_format": "json"}
    if language and language != "multi":
        data["language"] = language.split("-")[0]
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.post(f"{settings.stt_base_url}/audio/transcriptions", headers=headers, data=data,
                         files={"file": ("audio.wav", pcm_to_wav(samples_f32), "audio/wav")})
    r.raise_for_status()
    return (r.json().get("text") or "").strip()


def load_template(name: str) -> str:
    # users can override templates by mounting files into $TTM_DATA_DIR/templates/
    custom = settings.data_dir / "templates" / name
    return (custom if custom.exists() else TEMPLATES / name).read_text(encoding="utf-8")


def llm_cfg() -> dict:
    """Effective LLM settings: environment defaults, overridden by what the user saved in the app (server-wide)."""
    c = {"provider": settings.llm_provider, "base_url": settings.llm_base_url, "model": settings.llm_model,
         "api_key": settings.llm_api_key, "no_think": settings.llm_no_think}
    c.update({k: v for k, v in db.kv_get("_server", "llm", {}).items() if v not in (None, "")})
    c["base_url"] = c["base_url"].rstrip("/")
    return c


async def complete(prompt: str, max_tokens: int | None = None) -> str:
    cfg = llm_cfg()
    p = cfg["provider"]
    if p == "none" or not cfg["model"]:
        raise RuntimeError("no LLM configured")
    budget = max_tokens or settings.llm_max_tokens
    extra = {"chat_template_kwargs": {"enable_thinking": False}} if cfg["no_think"] else {}
    async with httpx.AsyncClient(timeout=settings.llm_timeout) as c:
        if p == "anthropic":
            r = await c.post(
                (cfg["base_url"] or "https://api.anthropic.com") + "/v1/messages",
                headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"},
                json={"model": cfg["model"], "max_tokens": budget, "messages": [{"role": "user", "content": prompt}]},
            )
            r.raise_for_status()
            return "".join(b.get("text", "") for b in r.json()["content"])
        for attempt in range(2):
            r = await c.post(
                f"{cfg['base_url']}/chat/completions",
                headers={"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {},
                json={"model": cfg["model"], "max_tokens": budget, "messages": [{"role": "user", "content": prompt}], **extra},
            )
            r.raise_for_status()
            ch = r.json()["choices"][0]
            text = ch["message"].get("content") or ""
            if text.strip() or ch.get("finish_reason") != "length":
                return text
            budget *= 2          # a reasoning model spent the whole budget thinking: retry with more room
        return ""


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S) or re.search(r"(\{.*\})", text, re.S)
    return json.loads(m.group(1)) if m else {}


async def summarize(transcript: str, language="en") -> dict:
    """Returns {title, overview, emoji, category, action_items, llm}. llm=False means the model failed and a plain extract was used."""
    fallback = {"title": quick_title(transcript), "overview": "", "emoji": "", "category": "other", "action_items": [], "llm": False}
    prompt = load_template("summary.md").replace("{{transcript}}", transcript).replace("{{language}}", language)
    for _ in range(2):                                   # small local models sometimes break JSON once
        try:
            out = _extract_json(await complete(prompt))
            if out.get("title"):
                out.setdefault("overview", ""); out.setdefault("emoji", ""); out.setdefault("category", "other"); out.setdefault("action_items", [])
                out["llm"] = True
                return out
        except Exception as e:
            log.warning("summary attempt failed: %s: %s", type(e).__name__, str(e)[:200])
    return fallback


def quick_title(text: str) -> str:
    """Instant title without an LLM: first sentence of the first spoken words."""
    body = re.sub(r"\[\d+:\d+\]\s*[^:]{0,20}:\s*", "", text).strip()
    first = re.split(r"(?<=[.!?])\s", body, maxsplit=1)[0] or "Conversation"
    return (first[:57] + "...") if len(first) > 60 else first
