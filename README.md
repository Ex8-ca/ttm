# TTM (Talk to Me) — working title

A self-hosted AI wearable companion. Phone app (Flutter, Android first) + a backend you run yourself
(Docker, local network or tailnet). Your audio, transcripts and AI keys stay with you. Planned as a one-time-fee product.

> **TTM is an independent project. It is not affiliated with, endorsed by, or sponsored by Based Hardware or Omi.**
> "Omi" is a trademark of its respective owner and is used here only to describe compatible hardware.
> The name "Talk to Me" has **not** been trademark-cleared.

## Status: early / pre-alpha

- `app/` — Flutter app (Android first), derived from the MIT-licensed [Omi](https://github.com/BasedHardware/omi) mobile app (see [NOTICE.md](NOTICE.md)).
  Rebranded; third-party analytics/support SDKs hard-disabled (`app/lib/brand.dart`); hosted plans/referrals removed.
  Transcription is **My server** (your Docker/tailnet backend) or **On device** only.
- `backend/` — the server you run (Python / FastAPI / SQLite, Docker). Live audio over WebSocket, speech-to-text (any OpenAI-compatible
  endpoint), summaries on a model you choose, optional speaker recognition, a nightly daily recap (with optional hand-off to another
  system), **Ask TTM** chat/voice questions over your own conversations, and an optional spoken-reply service. See [backend/README.md](backend/README.md).
- `tts/` — optional Chatterbox text-to-speech service for spoken replies (needs an NVIDIA GPU).
- `selfhost/` — development tooling: a logging stub backend, a contract generator that derives valid responses from the app's own wire models, and a build script.

**Auth is dev-only.** There are no real accounts yet. The server pins who may use it (first device to sign in, or `TTM_ALLOWED_UIDS`), but the
token is still unsigned, so run it on a private network (tailnet / LAN) and never on the open internet. Real auth is required before any release.

## Run the backend

```bash
cd backend
cp .env.example .env      # choose STT + LLM providers
docker compose up -d
curl http://127.0.0.1:8794/v1/health
```

In the app: **Settings → Server**, enter `http://<tailnet-or-LAN-address>:8794`, tap *Test connection*.

## Tests

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q tests
```

CI (`.github/workflows/ci.yml`) runs the same on every push and pull request.

## Build the app (Linux)

Needs Flutter >= 3.44.5, JDK 21 (with `javac`), Android SDK 36 + NDK 28.2.

```bash
cd selfhost
bash build-app.sh <tailnet-or-LAN-ip> 8794      # builds app-dev-debug.apk pointed at that host
```

The `dev` flavor signs in through the Firebase **Auth emulator** (`selfhost/firebase.json`) using placeholder
local config; no Google Cloud account is used. Replace this with real auth before any release.

## Licence

The upstream MIT licence and copyright notice are in [LICENSE](LICENSE) and must be kept. Our additions: see NOTICE.md.
