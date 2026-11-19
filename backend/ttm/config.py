"""All configuration comes from environment variables (see ../.env.example). Nothing here talks to any third party by default."""
import os
from pathlib import Path


def _b(name, default="0"):
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    data_dir = Path(os.getenv("TTM_DATA_DIR", "./data"))
    db_path = data_dir / "ttm.db"

    # --- auth ---
    # DEV auth accepts the unsigned Firebase-Auth-emulator token the dev app build produces. Tailnet/LAN only!
    dev_auth = _b("TTM_DEV_AUTH", "1")

    # Signed auth (always available): the server keeps an Ed25519 key and issues short-lived access tokens + rotating refresh tokens
    # to devices paired with a one-time code (see ttm/pairing.py). Set TTM_DEV_AUTH=0 once every device has paired.
    auth_key_file = os.getenv("TTM_AUTH_KEY_FILE", "")             # default: $TTM_DATA_DIR/auth_ed25519.pem (created on first use, mode 0600)
    access_ttl = int(os.getenv("TTM_ACCESS_TTL", "3600"))          # seconds
    refresh_ttl = int(os.getenv("TTM_REFRESH_TTL_DAYS", "90")) * 86400

    # --- speech to text: any OpenAI-compatible /audio/transcriptions endpoint
    #     (local faster-whisper-server / whisper.cpp server, OpenAI, Groq, ...) ---
    stt_base_url = os.getenv("TTM_STT_BASE_URL", "http://localhost:9001/v1").rstrip("/")
    stt_api_key = os.getenv("TTM_STT_API_KEY", "")
    stt_model = os.getenv("TTM_STT_MODEL", "whisper-1")

    # --- language model for summaries: openai-compatible (OpenAI, Groq, OpenRouter, Ollama, llama.cpp, ...) or anthropic ---
    llm_provider = os.getenv("TTM_LLM_PROVIDER", "openai")  # openai | anthropic | none
    llm_base_url = os.getenv("TTM_LLM_BASE_URL", "").rstrip("/")
    llm_api_key = os.getenv("TTM_LLM_API_KEY", "")
    llm_model = os.getenv("TTM_LLM_MODEL", "")

    # Local reasoning models (llama.cpp etc.) "think" first, which is slow: set to 1 to switch thinking off. Leave 0 for OpenAI/Groq.
    llm_no_think = _b("TTM_LLM_NO_THINK", "0")
    llm_max_tokens = int(os.getenv("TTM_LLM_MAX_TOKENS", "4000"))
    llm_timeout = int(os.getenv("TTM_LLM_TIMEOUT", "300"))
    llm_max_chars = int(os.getenv("TTM_LLM_MAX_CHARS", "12000"))   # per request; local models have small contexts

    # --- daily recap ---
    timezone = os.getenv("TTM_TIMEZONE", "UTC")                    # used until the phone reports its own timezone
    daily_hour = int(os.getenv("TTM_DAILY_HOUR", "23"))            # local hour the daily recap runs (per-user setting overrides)

    # --- voice (text-to-speech): the Chatterbox service in ../tts. Empty = off; the app then speaks with the phone's own voice ---
    tts_url = os.getenv("TTM_TTS_URL", "").rstrip("/")             # e.g. http://tts:8780 (docker compose --profile voice) or http://host:8780
    tts_timeout = int(os.getenv("TTM_TTS_TIMEOUT", "120"))

    # --- end-of-day delivery: after the nightly recap is built, send it somewhere (e.g. Hermes) ---
    daily_hook_url = os.getenv("TTM_DAILY_HOOK_URL", "").rstrip("/")     # hermes: the OpenAI-compatible base url, e.g. http://localhost:6789/v1
    daily_hook_kind = os.getenv("TTM_DAILY_HOOK_KIND", "json")            # json | hermes
    daily_hook_token = os.getenv("TTM_DAILY_HOOK_TOKEN", "")

    # --- voice activity detection ---
    vad_model = os.getenv("TTM_VAD_MODEL", str(Path(__file__).parent / "models" / "silero_vad.onnx"))

    # --- optional speaker recognition (sherpa-onnx) ---
    speakers_enabled = _b("TTM_SPEAKERS", "0")
    speaker_model = os.getenv("TTM_SPEAKER_MODEL", "")          # e.g. nemo_en_titanet_small.onnx
    voices_dir = Path(os.getenv("TTM_VOICES_DIR", str(data_dir / "voices")))
    speaker_threshold = float(os.getenv("TTM_SPEAKER_THRESHOLD", "0.40"))
    user_voice = os.getenv("TTM_USER_VOICE", "")                # enrolled voice name that is "the user" (is_user=true)

    # --- conversation handling ---
    min_conversation_chars = int(os.getenv("TTM_MIN_CONVERSATION_CHARS", "40"))
    allowed_uids = {u.strip() for u in os.getenv("TTM_ALLOWED_UIDS", "").split(",") if u.strip()}
    pairing = os.getenv("TTM_PAIRING", "pin").strip().lower()    # pin (default: trust existing/first uid only) | open (any uid; throwaway servers only)


settings = Settings()
