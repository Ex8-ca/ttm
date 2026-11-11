"""Pluggable providers. STT: any OpenAI-compatible transcription endpoint. LLM: OpenAI-compatible chat or Anthropic."""
import io
import json
import re
import wave
from pathlib import Path

import httpx
import numpy as np

from .config import settings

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


async def complete(prompt: str, max_tokens=1500) -> str:
    p = settings.llm_provider
    if p == "none" or not settings.llm_model:
        raise RuntimeError("no LLM configured")
    async with httpx.AsyncClient(timeout=180) as c:
        if p == "anthropic":
            r = await c.post(
                (settings.llm_base_url or "https://api.anthropic.com") + "/v1/messages",
                headers={"x-api-key": settings.llm_api_key, "anthropic-version": "2023-06-01"},
                json={"model": settings.llm_model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]},
            )
            r.raise_for_status()
            return "".join(b.get("text", "") for b in r.json()["content"])
        r = await c.post(
            f"{settings.llm_base_url}/chat/completions",
            headers={"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {},
            json={"model": settings.llm_model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]},
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S) or re.search(r"(\{.*\})", text, re.S)
    return json.loads(m.group(1)) if m else {}


async def summarize(transcript: str, language="en") -> dict:
    """Returns {title, overview, emoji, category, action_items:[{description, due?}]}. Falls back to a plain extract."""
    fallback = {"title": (transcript.strip().split(". ")[0] or "Conversation")[:60], "overview": transcript[:400],
                "emoji": "🗣️", "category": "other", "action_items": []}
    try:
        prompt = load_template("summary.md").replace("{{transcript}}", transcript[:60000]).replace("{{language}}", language)
        out = _extract_json(await complete(prompt))
        if not out.get("title"):
            return fallback
        out.setdefault("overview", ""); out.setdefault("emoji", "🗣️"); out.setdefault("category", "other"); out.setdefault("action_items", [])
        return out
    except Exception:
        return fallback
