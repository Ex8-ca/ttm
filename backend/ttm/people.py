"""People and voice profiles.

A *voice* is a unit vector in TTM_VOICES_DIR/<id>.npy (same format the nightly tooling used). The user's own voice is the one named
by user_voice_id(); everyone else is a "person" in a per-user registry (kv "people"). Voiceprints are biometric data: they stay on
this server, are never logged and never sent to the app (the app only sees whether a voice is learned and how much speech it heard).

Learning: every transcribed segment keeps its voice embedding (table seg_emb). When the user labels segments in the app
("this is Deanna"), those embeddings are folded into that person's voiceprint, weighted by seconds of speech.
"""
import glob
import io
import logging
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import db, speakers
from .config import settings

log = logging.getLogger("ttm.people")

NEEDED_SECONDS = 20.0       # speech needed before a person's voice counts as "ready"
MAX_WEIGHT_SECONDS = 180.0  # an old voiceprint never outweighs new speech by more than this


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def user_voice_id(uid: str) -> str:
    return db.kv_get(uid, "user_voice_id", "") or settings.user_voice or "me"


def _path(vid: str) -> Path:
    return settings.voices_dir / f"{vid}.npy"


def _safe(vid: str) -> bool:
    return bool(vid) and vid.replace("-", "").replace("_", "").isalnum()


def has_voice(vid: str) -> bool:
    return _safe(vid) and _path(vid).exists()


def _registry(uid: str) -> dict:
    reg = db.kv_get(uid, "people", None)
    if reg is None:
        reg = {}
    changed = False
    me = user_voice_id(uid)
    # import voiceprints enrolled by the older tooling (e.g. deanna.npy) as people, once
    if settings.voices_dir.exists():
        for p in sorted(glob.glob(str(settings.voices_dir / "*.npy"))):
            stem = Path(p).stem
            if stem != me and stem not in reg and not db.kv_get(uid, f"person_removed:{stem}", False):
                reg[stem] = {"name": stem.replace("_", " ").title(), "created_at": _now(), "updated_at": _now(), "pinned": False,
                             "seconds": NEEDED_SECONDS}
                changed = True
    if changed:
        db.kv_set(uid, "people", reg)
    return reg


def _save(uid: str, reg: dict):
    db.kv_set(uid, "people", reg)


def to_wire(pid: str, p: dict) -> dict:
    secs = float(p.get("seconds", 0.0))
    ready = has_voice(pid) and secs >= NEEDED_SECONDS
    return {
        "id": pid, "name": p["name"], "created_at": p["created_at"], "updated_at": p["updated_at"],
        "speech_samples": [], "speech_sample_transcripts": [], "speech_samples_version": 3,
        "pinned": bool(p.get("pinned")), "pinned_at": p.get("pinned_at"),
        "confidence": "confirmed" if ready else "unverified", "confidence_reasons": [],
        "voice_readiness": "ready" if ready else "needs_voice",
        "voice_learning_state": "learned" if ready else "needs_more_speech",
        "voice_speech_seconds": round(secs, 1), "voice_needed_seconds": max(0.0, round(NEEDED_SECONDS - secs, 1)),
    }


def list_people(uid: str) -> list[dict]:
    return [to_wire(i, p) for i, p in _registry(uid).items()]


def get_person(uid: str, pid: str):
    reg = _registry(uid)
    return to_wire(pid, reg[pid]) if pid in reg else None


def create(uid: str, name: str) -> dict:
    reg = _registry(uid)
    pid = uuid.uuid4().hex[:12]
    reg[pid] = {"name": name.strip()[:60] or "Unnamed", "created_at": _now(), "updated_at": _now(), "pinned": False, "seconds": 0.0}
    _save(uid, reg)
    return to_wire(pid, reg[pid])


def rename(uid: str, pid: str, name: str) -> bool:
    reg = _registry(uid)
    if pid not in reg or not name.strip():
        return False
    reg[pid]["name"], reg[pid]["updated_at"] = name.strip()[:60], _now()
    _save(uid, reg)
    return True


def pin(uid: str, pid: str, value: bool) -> bool:
    reg = _registry(uid)
    if pid not in reg:
        return False
    reg[pid]["pinned"], reg[pid]["pinned_at"] = value, (_now() if value else None)
    _save(uid, reg)
    return True


def forget_voice(uid: str, pid: str) -> bool:
    """Delete only the learned voiceprint of a person (keeps the name)."""
    reg = _registry(uid)
    if pid not in reg:
        return False
    if _path(pid).exists():
        _path(pid).unlink()
    reg[pid]["seconds"], reg[pid]["updated_at"] = 0.0, _now()
    _save(uid, reg)
    speakers._loaded_at = 0.0
    return True


def delete(uid: str, pid: str) -> bool:
    reg = _registry(uid)
    if pid not in reg:
        return False
    if _safe(pid) and _path(pid).exists():
        _path(pid).unlink()
    del reg[pid]
    _save(uid, reg)
    db.kv_set(uid, f"person_removed:{pid}", True)       # don't re-import a deleted legacy voiceprint
    # segments already labelled with this person fall back to unlabelled
    for c in db.conv_list(uid, limit=100000, include_discarded=True):
        dirty = False
        for s in c.get("transcript_segments", []):
            if s.get("person_id") == pid:
                s["person_id"] = None
                dirty = True
        if dirty:
            db.conv_put(uid, c)
    speakers._loaded_at = 0.0
    return True


# ---- audio -> voiceprint ----
def decode_audio(data: bytes) -> np.ndarray:
    """Any audio file the phone can record -> mono 16 kHz float32. Goes through a temp file: m4a/mp4 can't be read from a pipe."""
    import os
    import tempfile
    fd, name = tempfile.mkstemp(prefix="ttm-voice-", suffix=".audio")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", name, "-f", "f32le", "-ac", "1", "-ar", "16000", "pipe:1"],
                           capture_output=True, timeout=60)
    finally:
        os.unlink(name)       # the raw sample is never kept; only the derived voiceprint is
    if p.returncode != 0 or not p.stdout:
        raise ValueError("could not read that audio file")
    return np.frombuffer(p.stdout, dtype=np.float32)


def voiceprint_from_audio(x: np.ndarray) -> tuple[np.ndarray, float]:
    """Average embedding over the speech windows of a sample. Returns (unit vector, seconds of speech used)."""
    win = 16000 * 6
    embs, used = [], 0.0
    for i in range(0, max(x.size - 16000 * 2 + 1, 1), win):
        w = x[i:i + win]
        if w.size < 16000 * 2 or float(np.sqrt(np.mean(w ** 2))) < 0.008:    # skip silence / tail scraps
            continue
        embs.append(speakers.embed(w) * (w.size / 16000.0))
        used += w.size / 16000.0
    if not embs:
        raise ValueError("no speech heard in that recording")
    v = np.sum(embs, axis=0)
    return v / (np.linalg.norm(v) + 1e-9), used


def enroll_user(uid: str, x: np.ndarray) -> float:
    if not speakers.available():
        raise RuntimeError("speaker recognition is not enabled on this server")
    v, secs = voiceprint_from_audio(x)
    if secs < 8.0:
        raise ValueError(f"only {secs:.0f} s of speech heard; record at least 10 s")
    settings.voices_dir.mkdir(parents=True, exist_ok=True)
    vid = user_voice_id(uid)
    if _path(vid).exists():
        _path(vid).replace(_path(vid).with_suffix(".npy.bak"))
    np.save(_path(vid), v.astype(np.float32))
    _path(vid).chmod(0o600)
    db.kv_set(uid, "user_voice_seconds", secs)
    speakers._loaded_at = 0.0
    return secs


def learn(uid: str, vid: str, embs: list[np.ndarray], seconds: float, is_user=False) -> bool:
    """Fold labelled segment embeddings into a voiceprint (running weighted mean)."""
    if not embs or seconds <= 0 or not _safe(vid):
        return False
    new = np.mean(embs, axis=0)
    new = new / (np.linalg.norm(new) + 1e-9)
    reg = _registry(uid)
    old_sec = float(db.kv_get(uid, "user_voice_seconds", 0.0)) if is_user else float(reg.get(vid, {}).get("seconds", 0.0))
    if _path(vid).exists():
        old = np.load(_path(vid))
        w0 = min(old_sec if old_sec > 0 else MAX_WEIGHT_SECONDS / 2, MAX_WEIGHT_SECONDS)
        v = old * w0 + new * seconds
        v = v / (np.linalg.norm(v) + 1e-9)
    else:
        v = new
    settings.voices_dir.mkdir(parents=True, exist_ok=True)
    np.save(_path(vid), v.astype(np.float32))
    _path(vid).chmod(0o600)
    if is_user:
        db.kv_set(uid, "user_voice_seconds", old_sec + seconds)
    elif vid in reg:
        reg[vid]["seconds"], reg[vid]["updated_at"] = old_sec + seconds, _now()
        _save(uid, reg)
    speakers._loaded_at = 0.0
    return True


def label_segments(uid: str, cid: str, seg_ids: list[str], assign_type: str, value) -> tuple[bool, str]:
    """Apply a label chosen in the app to segments of a conversation and learn from them. -> (ok, message)"""
    conv = db.conv_get(uid, cid)
    if conv is None:
        return False, "conversation not found"
    pid = None
    if assign_type == "person_id" and value not in (None, "", "null", "None"):
        pid = str(value)
        if pid not in _registry(uid):
            return False, "person not found"
    elif assign_type not in ("is_user", "person_id"):
        return False, "bad assign_type"
    want = set(seg_ids)
    hit = [s for s in conv.get("transcript_segments", []) if s["id"] in want]
    if not hit:
        return False, "no matching segments"
    for s in hit:
        if assign_type == "is_user":
            s["is_user"], s["person_id"] = True, None
        else:
            s["is_user"], s["person_id"] = False, pid
    db.conv_put(uid, conv)
    embs_map = db.emb_get(uid, [s["id"] for s in hit])
    embs = [embs_map[s["id"]] for s in hit if s["id"] in embs_map]
    secs = sum(max(0.0, s["end"] - s["start"]) for s in hit if s["id"] in embs_map)
    if assign_type == "is_user":
        learn(uid, user_voice_id(uid), embs, secs, is_user=True)
    elif pid:
        learn(uid, pid, embs, secs)
    return True, f"{len(hit)} segment(s) labelled, learned from {len(embs)}"


def clear_labels(uid: str, cid: str, seg_ids: list[str] | None, speaker_id: int | None):
    conv = db.conv_get(uid, cid)
    if conv is None:
        return None
    want = set(seg_ids or [])
    for s in conv.get("transcript_segments", []):
        if (seg_ids and s["id"] in want) or (not seg_ids and (speaker_id is None or s.get("speaker_id") == speaker_id)):
            s["is_user"], s["person_id"] = False, None
    db.conv_put(uid, conv)
    return conv
