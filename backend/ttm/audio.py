"""Decode the audio frames the app streams into 16 kHz mono float32.

Codecs (query param `codec`): pcm16 (16-bit LE @ sample_rate), pcm8 (16-bit LE @ 8 kHz in practice; the app calls the
8 kHz stream "pcm8"), opus / opus_fs320 (raw Opus packets, 16 kHz mono, 20 ms). Unsupported: aac, lc3_fs1030.
"""
import numpy as np

TARGET = 16000


class UnsupportedCodec(Exception):
    pass


def _resample(x: np.ndarray, src: int) -> np.ndarray:
    if src == TARGET or x.size == 0:
        return x
    n = int(round(x.size * TARGET / src))
    return np.interp(np.linspace(0, x.size - 1, n), np.arange(x.size), x).astype(np.float32)


class Decoder:
    def __init__(self, codec: str, sample_rate: int):
        self.codec = codec
        self.rate = sample_rate or 16000
        self._opus = None
        if codec in ("opus", "opus_fs320"):
            import opuslib  # needs libopus (apt: libopus0)
            self._opus = opuslib.Decoder(16000, 1)
        elif codec not in ("pcm16", "pcm8"):
            raise UnsupportedCodec(codec)

    def decode(self, payload: bytes) -> np.ndarray:
        if self._opus is not None:
            try:
                pcm = self._opus.decode(bytes(payload), 960)  # up to 60 ms @16k; opus returns the packet's real size
            except Exception:
                return np.zeros(0, dtype=np.float32)
            return np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        n = len(payload) // 2 * 2
        x = np.frombuffer(payload[:n], dtype="<i2").astype(np.float32) / 32768
        return _resample(x, 8000 if self.codec == "pcm8" else self.rate)
