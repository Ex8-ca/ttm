"""Text-to-speech through the Chatterbox service: raw 24 kHz PCM in, MP3 out, streamed so playback starts after the first sentence."""
import asyncio
import logging

import httpx

from . import db
from .config import settings

log = logging.getLogger("ttm.speech")


def configured() -> bool:
    return bool(settings.tts_url)


async def list_voices() -> list[str]:
    if not configured():
        return []
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(settings.tts_url + "/voices")
            r.raise_for_status()
            return list(r.json().get("voices", []))
    except Exception as e:
        log.warning("voice list unavailable: %s", type(e).__name__)
        return []


def preferred_voice(uid: str) -> str:
    return db.kv_get(uid, "assistant_voice", "") or "default"


async def resolve_voice(uid: str, wanted: str | None) -> str:
    """A voice the service has, else the default. (The app may still hold an id from the original catalogue.)"""
    v = wanted or preferred_voice(uid)
    return v if v in await list_voices() else "default"


async def mp3_stream(text: str, voice: str):
    """Async generator of MP3 bytes. Raises httpx.HTTPError / RuntimeError BEFORE yielding if the service is not usable."""
    client = httpx.AsyncClient(timeout=httpx.Timeout(settings.tts_timeout, connect=5))
    req = client.build_request("POST", settings.tts_url + "/synthesize", json={"text": text, "voice": voice})
    resp = await client.send(req, stream=True)
    if resp.status_code != 200:
        body = (await resp.aread())[:200]
        await resp.aclose()
        await client.aclose()
        raise RuntimeError(f"tts service {resp.status_code}: {body!r}")
    ff = await asyncio.create_subprocess_exec(
        # nobuffer + zero probing + no Xing header: without these ffmpeg holds ALL output until its input ends (measured: 0 bytes after 4 s)
        "ffmpeg", "-v", "error", "-fflags", "nobuffer", "-probesize", "32", "-analyzeduration", "0",
        "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", "pipe:0", "-f", "mp3", "-b:a", "96k", "-write_xing", "0", "-flush_packets", "1", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

    async def pump():
        try:
            async for chunk in resp.aiter_raw():
                ff.stdin.write(chunk)
                await ff.stdin.drain()
        except Exception as e:
            log.warning("tts stream interrupted: %s", type(e).__name__)
        finally:
            try:
                ff.stdin.close()
            except Exception:
                pass

    task = asyncio.create_task(pump())
    try:
        while True:
            data = await ff.stdout.read(4096)
            if not data:
                break
            yield data
    finally:                                   # also runs when the phone hangs up mid-sentence
        task.cancel()
        if ff.returncode is None:
            ff.kill()
        await resp.aclose()
        await client.aclose()
