# TTM self-host — plan (personal first, product later)

Upstream clone (read-only reference): ~/projects/omi-upstream  (BasedHardware/omi, MIT, HEAD 72d5dfdc, 2026-11-11)
Keep their MIT notice in any fork. Do not use their name/logo.

## Findings (verified by reading source)
- Backend: ~763 route decorators in backend/routers (50+ files). Full API parity is NOT realistic.
- App (Flutter, app/): ~50 API client files in app/lib/backend/http/api. Backend URL is configurable:
  `--dart-define=OMI_API_BASE_URL=...` (app/lib/env/env.dart) -> pointing a fork at our server is a config change.
- Auth: Firebase Auth in 16 app files (firebase_auth, google_sign_in, sign_in_with_apple, firebase_messaging, crashlytics).
  Backend verifies Firebase ID tokens, or "<ADMIN_KEY><uid>" bearer (backend/utils/other/endpoints.py) -> easiest path for a
  personal build: ADMIN_KEY impersonation, no Firebase on server.
- Live audio: websocket /v4/listen (backend/routers/transcribe.py). Also /v1|v2/sync-local-files for offline pendant audio.
- `PROVIDER_MODE=offline` is a TEST harness (stubs such as utils/stt/prerecorded_stub.py), NOT a usable self-host mode.
- Their documented self-host path needs Firebase/GCP, Pinecone, OpenAI, Redis, Typesense, STT. Contributor setup, not a product.
- Flutter/dart NOT installed on this machine yet.

## Strategy
Do NOT clone 763 routes. Build a small compat backend ("core subset") the stock-forked app can talk to:
1. auth (ADMIN_KEY style first, own JWT later)
2. /v4/listen websocket  -> our pipeline (Whisper/providers + diarization)
3. conversations (list/get/create/update/delete) incl. structured summary
4. memories, action items, chat, apps/templates (summary + memory prompt templates)
5. stub everything else with empty-but-valid JSON so the app doesn't crash
Provider layer: STT = local faster-whisper | OpenAI | Groq | Deepgram ; LLM = any OpenAI-compatible | Anthropic | Gemini.
Storage: Postgres (+ pgvector for search), Docker Compose.

## Steps
1. [ ] Trace the app's startup + home screen calls to get the exact minimum endpoint list (record real requests with a logging stub).
2. [ ] Docker backend skeleton (FastAPI) + stubs; reuse ~/omi-audio pipeline code.
3. [ ] Install Flutter, build forked app pointing at our backend (Android first, sideload via adb).
4. [ ] Templates: summary + memory prompt templates as files with a schema.
5. [ ] Only then: iOS, store listing, firmware, pricing/legal (privacy policy, recording consent, lawyer).

---
## Progress log
### Nov 11 2026 — rebrand to TTM (branch `selfhost`, commit 63829523)
Name: TTM ("Talk to Me", WORKING TITLE, trademark NOT cleared). Domain ttm.dpmob.com (wildcard-resolves to 104 server; no vhost yet).
Repo target: github.com/Ex8-ca/ttm (free). Package ids: com.dpmob.ttm / com.dpmob.ttm.dev (Kotlin namespace stays com.friend.ios on purpose).
Done: single brand file `app/lib/brand.dart`; ids+app_name; URLs omi.me/omiapi.com/basedhardware.com -> ttm.dpmob.com (incl. credential
allowlists, production default API, Parakeet STT url); 49 arb languages + regenerated l10n (18.5k replacements, values only);
visible native strings; original assets via `app/tools/brand/gen_assets.py` (replaces Omi logo, marketing photos, device photos);
third-party telemetry hard-off (`Brand.thirdPartyTelemetry=false` gates PostHog + Intercom); Legal & About page (non-affiliation + MIT
attribution, in Settings drawer footer); NOTICE.md; upstream LICENSE kept.
Auth loop: stub implements /v1/auth/local-dev/custom-token (unsigned emulator JWT) -> Firebase Auth emulator :9099 accepts it.

### Still Omi-ish / TODO (honest list)
- iOS: bundle ids, xcconfig BUNDLE_DISPLAY_NAME, Siri names partly done; not built/tested.
- Deep-link / OAuth callback scheme `omi://` + `omi-beta` (manifest + environment_profile); Firebase project `based-hardware` in production/mobileBeta profiles.
- Omi-hosted product flows still in UI: Pro plans/paywall/payments/referral/shop/wrapped/training-data pages -> remove or replace by our own.
- Wire-protocol headers `X-Omi-*`, class/identifier names, hardware names ("Omi", "Omi DevKit", "Omi Glass") in device picker (nominative; BLE matching depends on them).
- Kotlin unit tests still assert old notification strings (not run by assembleDebug).
- Device illustrations are generic placeholders; support mailbox `support@dpmob.com` is a placeholder; privacy/terms pages don't exist yet.
- Replace unsigned-JWT local-dev auth with real auth in our own backend before any release.
- Lawyer review (trademark of name, recording-consent, privacy policy) before charging money.

### Nov 11 2026 (later) — clean repo + product decisions
- New clean repo `ttm/` (app + selfhost tooling only; upstream desktop/web/firmware/SDKs, Omi Firebase configs, release scripts, Shorebird config, docs removed). History is fresh by design; MIT notice kept in LICENSE/NOTICE.md.
- `Brand.hostedPlans=false` removes Plan & Usage, Referral, Upgrade rows, paywalls (UsageProvider.showSubscriptionUI) and their search entries.
- Transcription = two modes only: "My server (Docker / tailnet)" (audio -> configured backend via /v4/listen) and "On device". Omi-hosted, Parakeet and BYO cloud-provider modes hidden in UI (code still present; re-enable BYO cloud providers later only if wanted).
- Callback/deeplink schemes now ttm/ttm-dev/ttm-beta; manifest app-link host ttm.dpmob.com; production firebase project id placeholder.
- Contract generator: selfhost/tools/contract/build_contract.py derives 172 valid replies from the app's wire models (all parse via dart validate_samples).
Open: remove remaining Omi-service pages (Wrapped, Training data, Shop, Payments, Apps marketplace) or point them at our backend; competitor-logos asset dir; iOS identifiers; localized strings in 48 other languages still say "TTM device" for the pendant.

### Nov 11 2026 — verification lesson + hardening
- APK scan must target `assets/flutter_assets/kernel_blob.bin` and `classes*.dex` (debug builds have no libapp.so); `unzip -p ... 'lib/*/libapp.so'` silently matched nothing and gave a false "clean".
- Fixed: native OmiBackgroundAudioStreamer defaulted to api.omiapi.com (now no default, refuses to stream with no server); try.omi.me manifest host; basedhardware.com contact string; Intercom call in logger gated.
- Remaining by design: posthog/intercom SDKs are linked but never initialised (RELEASE TODO: remove the dependencies + their ~23 Dart call sites so "no tracker code" is true); `omi.*` ValueKeys and comments.
- Server address: Settings -> Server (runtime, saved on phone), credentials are sent to it (Brand.selfHosted). TODO first-run "where is your server" step. Dev auth emulator host is still compile-time.

### Nov 11 2026 — backend v0 (backend/)
- FastAPI + SQLite. Real: /v4/listen (pcm16/pcm8/opus/opus_fs320 -> silero VAD -> OpenAI-compatible STT -> optional sherpa speaker id -> segments; conversation after timeout/close -> LLM summary -> `memory_created`), conversations CRUD, onboarding/language, people (enrolled voices). Everything else: contract.json replies.
- Verified with tests/stream_wav.py using real recordings: PCM + Opus paths, Marc -> person_id=marc is_user=true, Deanna -> deanna is_user=false; stored conversation parses with the app's GeneratedConversation.fromJson (dart run tool_ttm/validate_conv.dart).
- Runs on tailnet as user unit `ttm-backend` (100.117.6.105:8794, env in ~/.config/ttm/backend.env 0600); replaced the logging stub. Docker image builds; container run test pending approval.
- NOT done: real auth (dev token only), chat/memories/action-items endpoints, audio storage, search, pendant BLE path untested on device, first-run server prompt, Postgres/pgvector, templates beyond summary.

### Nov 11 2026 — summaries moved to a nightly job
- Removed per-conversation LLM; conversations get a plain first-words title. `ttm/daily.py` runs at the user's hour (default 23:00 local, tz from PUT /v1/users/time-zone, fallback TTM_TIMEZONE): digests each conversation then builds the day recap (stored in daily_summaries; served via /v1/users/daily-summaries, POST to run now, daily-summary-settings enable/hour).
- LLM = local Gemma4-12B at 192.168.1.8:8888 (needs API key; thinking model -> TTM_LLM_NO_THINK=1 sends chat_template_kwargs.enable_thinking=false: 6s vs 40s; without it 1800 max_tokens produced EMPTY content). Nightly run on 5 conversations = 17.6s. Recap JSON validated with the app's GeneratedDailySummaryResponse.
- Caveats: conversations after 23:00 miss that day's recap until re-run; env-file values must not contain JSON/quotes (bash/systemd strip them) - use plain flags.

### Nov 11 2026 — voice profile + identifying others
- Root cause of the broken screens: backend returned people as {id,name}; the app's GeneratedPerson needs created_at/updated_at/confidence/voice_* -> parse failed. Voice Profile hit /v3/upload-audio etc. that didn't exist (contract fallback). Voice Response needs /v2/messages chat + /v2/tts/synthesize: NOT built (TTS server .3 is off).
- New: ttm/people.py (voiceprint store, learning by weighted mean, label_segments), ttm/voice_routes.py (included BEFORE the catch-all), seg_emb table, speakers.identify_emb, listen.py stores segment embeddings. ffmpeg decodes uploads via a TEMP FILE (m4a can't be read from a pipe). Dockerfile + requirements gained ffmpeg / python-multipart.
- Tested on a copy of the voices: m4a enrol cos 0.977 vs original, vs Deanna 0.17; new person learned from 78.8 s labels cos 0.904 vs real voice; recognised on fresh audio after the original print was deleted. Dart parser check tool_ttm/validate_people.dart (old shape fails, new passes).
- Not done: speaker-tag prompts ("who is this?" cards need stored audio clips), voice-matches (empty list), per-user voice folders.
