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
    allowed_uids = {u for u in os.getenv("TTM_ALLOWED_UIDS", "").split(",") if u}


settings = Settings()
