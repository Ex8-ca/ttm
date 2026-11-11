"""Optional speaker recognition with sherpa-onnx (embedding model + enrolled voiceprints, all local).

Enrolled voices are .npy unit vectors in TTM_VOICES_DIR (same format as the original omi-audio tooling). A segment is labelled
with the best-matching enrolled name if cosine >= threshold, otherwise "Speaker N" (unknown). The user's own voice
(TTM_USER_VOICE) sets is_user=true. Voiceprints are biometric data: they stay on this server and are never logged.
"""
import glob
from pathlib import Path

import numpy as np

from .config import settings

_ex = None
_voices: dict[str, np.ndarray] = {}
_loaded_at = 0.0


def available() -> bool:
    return settings.speakers_enabled and bool(settings.speaker_model) and Path(settings.speaker_model).exists()


def _extractor():
    global _ex
    if _ex is None:
        import sherpa_onnx
        _ex = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=settings.speaker_model, num_threads=2, provider="cpu"))
    return _ex


def _reload_voices():
    global _loaded_at
    import time
    if time.time() - _loaded_at < 20:
        return
    _loaded_at = time.time()
    _voices.clear()
    for p in glob.glob(str(settings.voices_dir / "*.npy")):
        _voices[Path(p).stem] = np.load(p)


def embed(x: np.ndarray) -> np.ndarray:
    ex = _extractor()
    s = ex.create_stream()
    s.accept_waveform(16000, x.astype(np.float32))
    s.input_finished()
    e = np.array(ex.compute(s))
    return e / (np.linalg.norm(e) + 1e-9)


def identify_emb(x: np.ndarray):
    """-> (enrolled name or None, score, embedding or None). Embeds even when nobody is enrolled yet, so voices can be learned later."""
    if not available() or x.size < 12800:
        return None, 0.0, None
    _reload_voices()
    e = embed(x)
    if not _voices:
        return None, 0.0, e
    name, score = max(((n, float(e @ v)) for n, v in _voices.items()), key=lambda t: t[1])
    return ((name, score) if score >= settings.speaker_threshold else (None, score)) + (e,)


def identify(x: np.ndarray) -> tuple[str | None, float]:
    """-> (enrolled name or None, score). Needs >= 0.8 s of speech to be meaningful."""
    if not available() or x.size < 12800:
        return None, 0.0
    _reload_voices()
    if not _voices:
        return None, 0.0
    e = embed(x)
    name, score = max(((n, float(e @ v)) for n, v in _voices.items()), key=lambda t: t[1])
    return (name, score) if score >= settings.speaker_threshold else (None, score)
