"""One-shot pendant turns to an operator-configured, restricted Hermes gateway."""
import asyncio
import ipaddress
import json
import logging

import httpx

from . import chat
from .config import settings

log = logging.getLogger("ttm.hermes_voice")

_PROMPT = (
    "You are Hermes answering a short spoken request from a pendant. Reply in 1 to 3 short, plain sentences, "
    "without Markdown. The request is speech recognition output; ask for clarification if it is ambiguous. "
    "Never claim to have performed an action unless a tool result confirms it. For actions outside the tools "
    "available on this gateway, say that the wearer should use their regular Hermes channel."
)


def configured():
    return bool(settings.hermes_base_url and settings.hermes_api_key and
                settings.hermes_owner_uid and settings.hermes_client_ip)


def allowed(uid, peer):
    # The dev Firebase UID alone is not authentication. Require the exact
    # transport peer, not any client-supplied X-Forwarded-For header.
    if uid != settings.hermes_owner_uid or peer is None:
        return False
    try:
        return ipaddress.ip_address(peer) == ipaddress.ip_address(settings.hermes_client_ip)
    except ValueError:
        return False


def error_frame(code, message):
    return "error: " + json.dumps({"error": code, "message": message}) + "\n\n"


async def reply(uid, question):
    # Do not include ongoing recordings, TTM chat history or a client-supplied
    # destination. The TTM turn itself is not written into the chat database.
    yield "message: " + chat.b64(chat._msg(uid, "", "human", question)) + "\n\n"
    try:
        async with asyncio.timeout(35), httpx.AsyncClient(trust_env=False) as client:
            response = await client.post(
                settings.hermes_base_url + "/chat/completions",
                timeout=httpx.Timeout(35, connect=5),
                headers={"Authorization": f"Bearer {settings.hermes_api_key}"},
                json={
                    "model": "hermes-agent",
                    "stream": False,
                    "messages": [
                        {"role": "system", "content": _PROMPT},
                        {"role": "user", "content": question},
                    ],
                },
            )
            response.raise_for_status()
            if response.headers.get("X-Hermes-Completed", "").lower() == "false":
                raise ValueError("incomplete Hermes response")
            text = response.json()["choices"][0]["message"]["content"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("empty Hermes response")
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as exc:
        log.warning("Hermes voice reply unavailable: %s", type(exc).__name__)
        yield error_frame("hermes_unavailable", "Hermes did not answer. Try again in a moment.")
        return

    # Prevent a generated blank line from creating a spurious SSE frame.
    text = text.strip().replace("\r\n", "\n").replace("\r", "\n")
    for i in range(0, len(text), 48):
        chunk = text[i:i + 48].replace("\n", "__CRLF__")
        yield "data: " + chunk + "\n\n"
    yield "done: " + chat.b64(chat._msg(uid, "", "ai", text)) + "\n\n"
