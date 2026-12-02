# TTM backend

Self-hosted server for the TTM app: live audio over WebSocket, speech-to-text, optional speaker recognition,
AI summaries/action items, and storage (SQLite). Everything runs on hardware you control; the only outside calls are to
the providers **you** configure.

> Status: pre-alpha. Real now: `/v4/listen` (live audio → segments → conversation), conversations list/get/delete,
> onboarding/language state, people (enrolled voices). Everything else the app asks for returns a valid empty reply
> generated from the app's own models (`ttm/contract.json`, see `../selfhost/tools/contract`).
> **Auth is dev-only** (accepts the unsigned test token of the dev app build): run on a private network only. The server pairs with the
> first device that signs in (or the uids in `TTM_ALLOWED_UIDS`) and refuses every other uid; see "Pairing" below.

## Run

```bash
cp .env.example .env      # choose STT + LLM providers
docker compose up -d
curl http://127.0.0.1:8794/v1/health
```

The container runs as an unprivileged user (uid/gid 1000 by default) with all Linux capabilities dropped. `./data` must be writable by that
user; if your host uid differs, build with `docker compose build --build-arg TTM_UID=$(id -u) --build-arg TTM_GID=$(id -g)`.
Python dependencies are pinned and hash-checked in `requirements.lock` (regenerate with the `uv pip compile` command at the top of that file after
changing `requirements.txt`).

Check the wiring with `GET /v1/health` (is the server up) and, with the app's token, `GET /v1/health/deep` (can it reach your STT, LLM and voice
services, and is the database healthy).

In the app: **Settings → Server**, enter `http://<tailnet-or-LAN-address>:8794`, tap *Test connection*.

## Pairing (who may use this server)

The dev token is unsigned and its uid is chosen by the app, so the server pins it instead of trusting any uid:

* `TTM_ALLOWED_UIDS=a,b` — explicit allowlist. Build the app with a long random uid and it works like a shared secret.
* Otherwise the uids that already own data are trusted; on a brand-new server the **first** uid to sign in is paired (`data/paired_uids`, mode 0600)
  and everyone else gets 401 (403 when asking for a sign-in token). To pair a new phone, delete that file or add the uid to `TTM_ALLOWED_UIDS`.
* `TTM_PAIRING=open` accepts any uid (old behaviour; throwaway servers only).

Pair right after you start a new server, before exposing the port to anyone else.

## Providers (all via environment variables, see `.env.example`)

| Job | Options |
|---|---|
| Speech to text | any OpenAI-compatible `/audio/transcriptions`: local faster-whisper-server / whisper.cpp server, OpenAI, Groq |
| Summaries | any OpenAI-compatible chat endpoint (OpenAI, Groq, OpenRouter, Ollama, llama.cpp, vLLM) or Anthropic |
| Speakers | local sherpa-onnx embeddings + your enrolled voiceprints (optional) |

## Templates

The summary prompt is a plain file: `ttm/templates/summary.md`. Override it by placing a file with the same name in
`$TTM_DATA_DIR/templates/` (mounted at `./data/templates/`). It must make the model return the JSON object described in it.

## Voices: who is talking

* **Your voice:** Settings -> Recording & Transcription -> Voice Profile. The app records a sample (at least ~10 s of speech) and uploads it;
  the server turns it into a voiceprint and discards the audio. Segments that match are marked as you. Re-recording replaces it
  (the previous print is kept as `<id>.npy.bak`).
* **Other people:** Identifying Others. Create a person, then label segments in a conversation with their name; the server learns that
  voice from the labelled segments (weighted by seconds of speech) and names them automatically in later conversations. A person is
  "ready" after about 20 s of labelled speech. Delete a person to delete their voiceprint.
* **Where it lives:** voiceprints are `<id>.npy` in `TTM_VOICES_DIR`; each transcribed segment's embedding is kept in the database
  (table `seg_emb`) so labelling can learn from it. Both are biometric data: never logged, never sent to the app, deleted with the
  person / conversation. Needs `TTM_SPEAKERS=1` + a speaker model, and `ffmpeg`.
* **Limits:** one shared voice folder per server (fine for one household; multi-user needs per-user folders). Spoken replies
  (Voice Response) are not built yet.

## Ask TTM, and hear the answer

* **Ask:** the app's Chat tab (typed) and voice questions go to `/v2/messages` and `/v2/voice-messages`. The configured summary model
  answers from the conversations that best match your question (keyword scoring plus a date window for "today", "yesterday",
  "this week", "last week"), in one to three short sentences. If the notes do not contain the answer it says so.
* **Hear it:** with the voice service running, replies are spoken by Chatterbox (Resemble AI, MIT licence) and streamed as MP3, so
  speech starts after the first sentence (about 1 s on an RTX 5080). Without it the app falls back to the phone's own voice.
* **Run it:** `docker compose --profile voice up -d`, then set `TTM_TTS_URL` (see `.env.example`). Needs an NVIDIA GPU and the NVIDIA
  Container Toolkit. It uses about 4 GB of VRAM, so a 16 GB card also has room for Whisper (about 1.5 GB) and a mid-size local model.
  The image is about 8 GB and the first start downloads the model (about 3 GB).
* **Voices:** the built-in voice needs nothing. To add a cloned voice, put a clean 6-15 s recording of ONE person who agreed to it in
  `data/voices-tts/` (create the folder yourself before the first start, or Docker makes it root-owned), then choose it in the app.
  Chatterbox marks its output with an inaudible watermark; do not use cloned voices to imitate people without their consent.
* **Limits:** answers are only as good as the transcripts; retrieval is keyword-based, so vague questions can miss. One
  speech request is generated at a time. English only for now.

## Talk to Hermes (optional)

Set the `TTM_HERMES_*` variables in `.env.example` for a dedicated, restricted Hermes API gateway and the direct address and UID of
the paired phone. Keep the dev backend on the private network, with no public or untrusted reverse proxy. Start with no write-capable
tools: the audio may contain speech from someone near the wearer, and a prompt is not an authorization boundary.

With an Omi paired, select **Talk to Hermes** as its double-press action. Double-press to start, wait for the haptic, speak, then
double-press again to send. The existing TTM transcription service receives the clip; Hermes gets only that turn's text, not TTM's
conversation history. It can retain the turn according to its own settings. TTM uses the existing voice playback and output preference
to read the reply. Ordinary **Ask a Question** and ambient capture do not use this route.

## Summaries

* **Right after a conversation ends** (silence for `conversation_timeout`, default 120 s) the configured model writes its title,
  summary, emoji, category and action items, and the app gets it immediately. If the model is down, the conversation keeps a plain
  title and the nightly job retries.
* **At the end of the day** (local hour set in the app, default 23:00) one recap is written for the whole day (Daily Recaps screen)
  and, if `TTM_DAILY_HOOK_URL` is set, handed to another system such as a Hermes agent.
* **Choose the model in the app:** Settings -> Server -> Summary model (address, model name, API key, "turn off thinking").
  It is stored on your server and overrides the environment defaults. The key never goes back to the phone.

## Daily recap

Nothing is sent to a language model while you are recording. Once a day, at the local hour set in the app (default 23:00, in the
timezone the phone reports), the server summarizes that day: each conversation gets a title/summary/action items, then one
recap (headline, highlights, action items, decisions, open questions) is written for the app's Daily Recaps screen.
The app's "create recap" button runs it on demand. Conversations recorded after the recap runs are included in the next one
(or re-run it from the app). Until then, a conversation shows a plain title taken from its first words.

Local reasoning models think before answering, which is slow: set `TTM_LLM_NO_THINK=1` for them (about 6x faster here).

## How a conversation is made

Audio frames (PCM or Opus) → voice-activity detection splits speech → each utterance is transcribed and (optionally) matched to an
enrolled voice → segments stream back immediately → after `conversation_timeout` seconds of silence (set by the app, default 120)
or when the socket closes, the transcript is stored and the app gets a `memory_created` event (no AI involved).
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
