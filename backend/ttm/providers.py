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


def calendar_context(line: str) -> str:
    """The prompt sentence for a conversation that happened during a calendar appointment ("" when it did not)."""
    return (f"The owner's calendar says this took place during: {line}. Use that as context (who it was with, what kind of occasion), "
            "but only the transcript tells you what was actually said.") if line else "No calendar appointment overlaps this conversation."


async def summarize(transcript: str, language="en", context: str = "", today: str = "") -> dict:
    """Returns {title, overview, emoji, category, action_items, llm}. llm=False means the model failed and a plain extract was used."""
    fallback = {"title": quick_title(transcript), "overview": "", "emoji": "", "category": "other", "action_items": [], "llm": False}
    prompt = load_template("summary.md").replace("{{transcript}}", transcript).replace("{{language}}", language).replace("{{context}}", calendar_context(context)).replace("{{today}}", today or "unknown")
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


def _gguf_name(path: str) -> str:
    """'/x/models--a--b/snapshots/h/Qwen3.8-27B-IQ4_XS.gguf' -> 'Qwen3.8-27B-IQ4_XS' (the weights actually loaded)."""
    return re.sub(r"\.gguf$", "", path.replace("\\", "/").rsplit("/", 1)[-1], flags=re.I)


async def whats_running() -> dict:
    """Ask the model server what it is REALLY serving. llama.cpp answers any model name with whatever is loaded, and servers
    started with --alias list made-up names in /v1/models, so for llama.cpp the truth is /props -> model_path (the GGUF file).
    Returns {running, source: 'weights'|'server-reported'|None, aliases, configured, match}."""
    cfg = llm_cfg()
    out = {"running": None, "source": None, "aliases": [], "configured": cfg["model"], "match": None}
    if cfg["provider"] != "openai" or not cfg["base_url"]:
        return out
    root = re.sub(r"/v1$", "", cfg["base_url"])
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {}
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(f"{root}/props", headers=headers)
            if r.status_code == 200 and r.json().get("model_path"):
                out["running"], out["source"] = _gguf_name(r.json()["model_path"]), "weights"
            r = await c.get(f"{cfg['base_url']}/models", headers=headers)
            if r.status_code == 200:
                data = r.json().get("data") or []
                for m in data:
                    out["aliases"] += [m.get("id"), *(m.get("aliases") or [])]
                out["aliases"] = list(dict.fromkeys(a for a in out["aliases"] if a))
                if not out["running"] and out["aliases"]:
                    out["running"], out["source"] = out["aliases"][0], "server-reported"
    except Exception:
        pass
    if out["running"]:
        # the configured name is often an HF repo id ("org/Name-MTP-GGUF") while the weights are "Name-IQ4_XS":
        # match when every meaningful word of the configured name appears in the weights' name
        toks = lambda x: set(re.findall(r"[a-z0-9.]+", x.lower().rsplit("/", 1)[-1])) - {"gguf", "mtp"}
        want = toks(cfg["model"])
        if out["source"] == "weights":
            out["match"] = bool(want) and want <= toks(out["running"])
        else:
            out["match"] = cfg["model"] in out["aliases"]
    return out


# ---- where spoken questions are answered (Ask destination) ----
ASK_PROVIDERS = ("ttm", "hermes", "openai", "anthropic")
ASK_SYSTEM = ("This is a spoken request from the owner's wearable pendant, transcribed from microphone audio, so it may be misheard. "
              "Ask for clarification if it is ambiguous, and confirm before anything destructive or irreversible. "
              "Reply in 1 to 3 short plain sentences without Markdown, so it reads well aloud.")


def ask_cfg() -> dict:
    """Saved in the app (server-wide). provider 'ttm' = answer from your own conversations with the summary model."""
    c = {"provider": "ttm", "base_url": "", "model": "", "api_key": ""}
    c.update({k: v for k, v in db.kv_get("_server", "ask", {}).items() if v is not None})
    c["base_url"] = str(c["base_url"]).rstrip("/")
    return c


async def ask_external(question: str, uid: str, cfg: dict | None = None) -> str:
    """Send ONLY the question to the chosen assistant and return its answer. Raises on any failure (the caller falls back)."""
    cfg = cfg or ask_cfg()
    p = cfg["provider"]
    if p not in ("hermes", "openai", "anthropic"):
        raise RuntimeError("ask destination is not external")
    if not cfg["base_url"] and p != "anthropic":
        raise RuntimeError("no ask endpoint configured")
    async with httpx.AsyncClient(timeout=settings.llm_timeout) as c:
        if p == "anthropic":
            if not cfg["model"] or not cfg["api_key"]:
                raise RuntimeError("anthropic needs a model and an API key")
            r = await c.post((cfg["base_url"] or "https://api.anthropic.com") + "/v1/messages",
                             headers={"x-api-key": cfg["api_key"], "anthropic-version": "2023-06-01"},
                             json={"model": cfg["model"], "max_tokens": 1024, "system": ASK_SYSTEM,
                                   "messages": [{"role": "user", "content": question}]})
            r.raise_for_status()
            return "".join(b.get("text", "") for b in r.json()["content"]).strip()
        headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg["api_key"] else {}
        if p == "hermes" and cfg["api_key"]:
            # one continuing Hermes session, so every pendant question lands in the same thread (needs the Hermes API key)
            headers["X-Hermes-Session-Id"] = "ttm-pendant"
        r = await c.post(f"{cfg['base_url']}/chat/completions", headers=headers,
                         json={"model": cfg["model"] or "hermes-agent", "max_tokens": 1024,
                               "messages": [{"role": "system", "content": ASK_SYSTEM}, {"role": "user", "content": question}]})
        r.raise_for_status()
        return (r.json()["choices"][0]["message"].get("content") or "").strip()


async def ask_models(provider: str, base_url: str, api_key: str = "") -> list[str]:
    """Ask the endpoint which models it offers (GET /models). Uses the saved key when none is given. Raises on failure."""
    saved = ask_cfg()
    key = api_key or (saved["api_key"] if saved["provider"] == provider else "")
    base = base_url.strip().rstrip("/")
    if provider == "anthropic":
        url, headers = (base or "https://api.anthropic.com") + "/v1/models?limit=100", {"x-api-key": key, "anthropic-version": "2023-06-01"}
    elif provider in ("hermes", "openai"):
        if not base:
            raise RuntimeError("enter the endpoint first")
        url, headers = base + "/models", ({"Authorization": f"Bearer {key}"} if key else {})
    else:
        raise RuntimeError("this destination has no model list")
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(url, headers=headers)
    r.raise_for_status()
    ids = [str(m.get("id")) for m in r.json().get("data", []) if m.get("id")]
    return sorted(set(ids))
