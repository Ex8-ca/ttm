# TTM backend

Self-hosted server for the TTM app: live audio over WebSocket, speech-to-text, optional speaker recognition,
AI summaries/action items, and storage (SQLite). Everything runs on hardware you control; the only outside calls are to
the providers **you** configure.

> Status: pre-alpha. Real now: `/v4/listen` (live audio → segments → conversation), conversations list/get/delete,
> onboarding/language state, people (enrolled voices). Everything else the app asks for returns a valid empty reply
> generated from the app's own models (`ttm/contract.json`, see `../selfhost/tools/contract`).
> **Auth is dev-only** (accepts the unsigned test token of the dev app build): run on a private network only.

## Run

```bash
cp .env.example .env      # choose STT + LLM providers
docker compose up -d
curl http://127.0.0.1:8794/v1/health
```

In the app: **Settings → Server**, enter `http://<tailnet-or-LAN-address>:8794`, tap *Test connection*.

## Providers (all via environment variables, see `.env.example`)

| Job | Options |
|---|---|
| Speech to text | any OpenAI-compatible `/audio/transcriptions`: local faster-whisper-server / whisper.cpp server, OpenAI, Groq |
| Summaries | any OpenAI-compatible chat endpoint (OpenAI, Groq, OpenRouter, Ollama, llama.cpp, vLLM) or Anthropic |
| Speakers | local sherpa-onnx embeddings + your enrolled voiceprints (optional) |

## Templates

The summary prompt is a plain file: `ttm/templates/summary.md`. Override it by placing a file with the same name in
`$TTM_DATA_DIR/templates/` (mounted at `./data/templates/`). It must make the model return the JSON object described in it.

## How a conversation is made

Audio frames (PCM or Opus) → voice-activity detection splits speech → each utterance is transcribed and (optionally) matched to an
enrolled voice → segments stream back immediately → after `conversation_timeout` seconds of silence (set by the app, default 120)
or when the socket closes, the transcript is summarized and stored, and the app gets a `memory_created` event.
Conversations shorter than `TTM_MIN_CONVERSATION_CHARS` are dropped.

## Test without a phone

```bash
python tests/stream_wav.py some_16k_mono.wav --url ws://127.0.0.1:8794 --codec opus
```

## Privacy notes

* Voiceprints are biometric data: they stay in `TTM_VOICES_DIR` on this server. Delete a voice by deleting its `.npy`.
* Recording other people can be restricted by law where you live. Get advice before shipping this to others.
* Not yet implemented: real accounts, encryption at rest, audio storage, chat, memories, search.

## Licence

See `../LICENSE` and `../NOTICE.md`. `ttm/models/silero_vad.onnx` is MIT (Silero), licence alongside it.
