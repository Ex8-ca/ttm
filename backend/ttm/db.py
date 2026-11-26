"""Tiny SQLite store. One file, no server. Conversations are stored as the exact JSON the app consumes."""
import json
import logging
import sqlite3
import threading
from contextlib import contextmanager

from .config import settings

log = logging.getLogger("ttm.db")
_lock = threading.Lock()
_conn = None


# Schema migrations. MIGRATIONS[n] upgrades a database from version n to n+1, and PRAGMA user_version records where a file is.
# Append only; never edit a released entry. A pre-versioning database (user_version 0) already has the v1 tables, and the
# CREATE ... IF NOT EXISTS statements in step 0 make that safe.
MIGRATIONS = [
    """
    CREATE TABLE IF NOT EXISTS conversations(
      id TEXT PRIMARY KEY, uid TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
      discarded INTEGER NOT NULL DEFAULT 0, json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_conv_uid_time ON conversations(uid, started_at DESC);
    CREATE TABLE IF NOT EXISTS daily_summaries(
      id TEXT PRIMARY KEY, uid TEXT NOT NULL, date TEXT NOT NULL, json TEXT NOT NULL, UNIQUE(uid,date));
    CREATE TABLE IF NOT EXISTS kv(uid TEXT NOT NULL, k TEXT NOT NULL, v TEXT NOT NULL, PRIMARY KEY(uid,k));
    CREATE TABLE IF NOT EXISTS chat_sessions(id TEXT PRIMARY KEY, uid TEXT NOT NULL, updated_at TEXT NOT NULL, json TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS chat_messages(id TEXT PRIMARY KEY, uid TEXT NOT NULL, session_id TEXT NOT NULL, created_at TEXT NOT NULL, json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_chat_msg ON chat_messages(uid, session_id, created_at);
    CREATE TABLE IF NOT EXISTS seg_emb(uid TEXT NOT NULL, seg_id TEXT NOT NULL, emb BLOB NOT NULL, PRIMARY KEY(uid,seg_id));
    """,
    # v2: memories (facts learned about the user) and goals
    """
    CREATE TABLE IF NOT EXISTS memories(
      id TEXT PRIMARY KEY, uid TEXT NOT NULL, created_at TEXT NOT NULL, conversation_id TEXT, json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_mem_uid_time ON memories(uid, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_mem_conv ON memories(uid, conversation_id);
    CREATE TABLE IF NOT EXISTS goals(
      id TEXT PRIMARY KEY, uid TEXT NOT NULL, created_at TEXT NOT NULL, json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_goals_uid ON goals(uid, created_at DESC);
    CREATE TABLE IF NOT EXISTS goal_history(goal_id TEXT NOT NULL, uid TEXT NOT NULL, ts TEXT NOT NULL, value REAL NOT NULL);
    """,
    # v3: calendar events pushed by the phone, and goals the model noticed in conversations (offered to the owner, never auto-created)
    """
    CREATE TABLE IF NOT EXISTS calendar_events(
      uid TEXT NOT NULL, event_id TEXT NOT NULL, start_ts TEXT NOT NULL, end_ts TEXT NOT NULL, json TEXT NOT NULL, PRIMARY KEY(uid, event_id));
    CREATE INDEX IF NOT EXISTS idx_cal_time ON calendar_events(uid, start_ts);
    CREATE TABLE IF NOT EXISTS goal_candidates(
      id TEXT PRIMARY KEY, uid TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL, json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_gc_uid ON goal_candidates(uid, status, created_at DESC);
    """,
    # v4: tasks (the app's "action items"): inferred from conversations, plus ones the owner adds
    """
    CREATE TABLE IF NOT EXISTS action_items(
      id TEXT PRIMARY KEY, uid TEXT NOT NULL, conversation_id TEXT, created_at TEXT NOT NULL, completed INTEGER NOT NULL DEFAULT 0,
      due_at TEXT, json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_ai_uid ON action_items(uid, completed, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_ai_conv ON action_items(uid, conversation_id);
    """,
]


def _migrate(c):
    ver = c.execute("PRAGMA user_version").fetchone()[0]
    if ver > len(MIGRATIONS):
        raise RuntimeError(f"database schema v{ver} is newer than this server understands (v{len(MIGRATIONS)}); refusing to touch it")
    for n in range(ver, len(MIGRATIONS)):
        log.info("database: migrating schema v%d -> v%d", n, n + 1)
        c.executescript("BEGIN;" + MIGRATIONS[n] + f"PRAGMA user_version={n + 1};COMMIT;")


def conn():
    global _conn
    if _conn is None:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(settings.db_path, check_same_thread=False, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")      # readers (the app polling lists) and the writer (live audio) stop blocking each other
        c.execute("PRAGMA synchronous=NORMAL")    # safe with WAL; far fewer fsyncs
        c.execute("PRAGMA busy_timeout=10000")
        _migrate(c)
        _conn = c
    return _conn


@contextmanager
def tx():
    with _lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def kv_get(uid, k, default=None):
    with _lock:
        r = conn().execute("SELECT v FROM kv WHERE uid=? AND k=?", (uid, k)).fetchone()
    return json.loads(r["v"]) if r else default


def kv_set(uid, k, v):
    with tx() as c:
        c.execute("INSERT INTO kv(uid,k,v) VALUES(?,?,?) ON CONFLICT(uid,k) DO UPDATE SET v=excluded.v", (uid, k, json.dumps(v)))


def conv_put(uid, conv):
    with tx() as c:
        c.execute(
            "INSERT OR REPLACE INTO conversations(id,uid,started_at,finished_at,discarded,json) VALUES(?,?,?,?,?,?)",
            (conv["id"], uid, conv["started_at"], conv["finished_at"], 1 if conv.get("discarded") else 0, json.dumps(conv)),
        )


def conv_get(uid, cid):
    with _lock:
        r = conn().execute("SELECT json FROM conversations WHERE id=? AND uid=?", (cid, uid)).fetchone()
    return json.loads(r["json"]) if r else None


def conv_list(uid, limit=50, offset=0, include_discarded=False):
    q = "SELECT json FROM conversations WHERE uid=?" + ("" if include_discarded else " AND discarded=0") + " ORDER BY started_at DESC LIMIT ? OFFSET ?"
    with _lock:
        rows = conn().execute(q, (uid, limit, offset)).fetchall()
    return [json.loads(r["json"]) for r in rows]


def emb_put_many(uid, items):
    """items: {seg_id: float32 vector}. Voice embeddings of transcribed segments (biometric; used to learn labelled voices)."""
    import numpy as np
    with tx() as c:
        c.executemany("INSERT OR REPLACE INTO seg_emb(uid,seg_id,emb) VALUES(?,?,?)", [(uid, k, np.asarray(v, dtype=np.float32).tobytes()) for k, v in items.items()])


def emb_get(uid, seg_ids):
    import numpy as np
    out = {}
    with _lock:
        for i in range(0, len(seg_ids), 500):
            part = seg_ids[i:i + 500]
            rows = conn().execute(f"SELECT seg_id, emb FROM seg_emb WHERE uid=? AND seg_id IN ({','.join('?' * len(part))})", [uid, *part]).fetchall()
            out.update({r["seg_id"]: np.frombuffer(r["emb"], dtype=np.float32) for r in rows})
    return out


def conv_delete(uid, cid):
    conv = conv_get(uid, cid)
    if conv:
        with tx() as c:
            c.executemany("DELETE FROM seg_emb WHERE uid=? AND seg_id=?", [(uid, s["id"]) for s in conv.get("transcript_segments", [])])
    with tx() as c:
        return c.execute("DELETE FROM conversations WHERE id=? AND uid=?", (cid, uid)).rowcount > 0


def conv_between(uid, start_iso, end_iso):
    with _lock:
        rows = conn().execute("SELECT json FROM conversations WHERE uid=? AND discarded=0 AND started_at>=? AND started_at<? ORDER BY started_at",
                              (uid, start_iso, end_iso)).fetchall()
    return [json.loads(r["json"]) for r in rows]


def uids():
    with _lock:
        return [r[0] for r in conn().execute("SELECT DISTINCT uid FROM conversations").fetchall()]


def daily_put(uid, date, summ):
    with tx() as c:
        c.execute("INSERT INTO daily_summaries(id,uid,date,json) VALUES(?,?,?,?) ON CONFLICT(uid,date) DO UPDATE SET json=excluded.json, id=excluded.id",
                  (summ["id"], uid, date, json.dumps(summ)))


def daily_get_by_date(uid, date):
    with _lock:
        r = conn().execute("SELECT json FROM daily_summaries WHERE uid=? AND date=?", (uid, date)).fetchone()
    return json.loads(r["json"]) if r else None


def daily_get(uid, sid):
    with _lock:
        r = conn().execute("SELECT json FROM daily_summaries WHERE uid=? AND id=?", (uid, sid)).fetchone()
    return json.loads(r["json"]) if r else None


def daily_list(uid, limit=30, offset=0):
    with _lock:
        rows = conn().execute("SELECT json FROM daily_summaries WHERE uid=? ORDER BY date DESC LIMIT ? OFFSET ?", (uid, limit, offset)).fetchall()
    return [json.loads(r["json"]) for r in rows]


# ---- chat ----
def chat_session_put(uid, s):
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO chat_sessions(id,uid,updated_at,json) VALUES(?,?,?,?)", (s["id"], uid, s["updated_at"], json.dumps(s)))


def chat_session_get(uid, sid):
    with _lock:
        r = conn().execute("SELECT json FROM chat_sessions WHERE id=? AND uid=?", (sid, uid)).fetchone()
    return json.loads(r["json"]) if r else None


def chat_session_list(uid, limit=50, offset=0, context_type=None, context_id=None):
    """Threads, newest first. No context args = the MAIN threads (those not tied to a conversation); with them = only the threads of that conversation."""
    with _lock:
        rows = conn().execute("SELECT json FROM chat_sessions WHERE uid=? ORDER BY updated_at DESC", (uid,)).fetchall()
    out = []
    for r in rows:
        s = json.loads(r["json"])
        ctx = s.get("context") or {}
        if context_type:
            if ctx.get("type") != context_type or ctx.get("id") != context_id:
                continue
        elif ctx:
            continue
        out.append(s)
    return out[offset:offset + limit]


def chat_session_delete(uid, sid):
    with tx() as c:
        c.execute("DELETE FROM chat_messages WHERE uid=? AND session_id=?", (uid, sid))
        return c.execute("DELETE FROM chat_sessions WHERE uid=? AND id=?", (uid, sid)).rowcount > 0


def chat_message_put(uid, sid, m):
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO chat_messages(id,uid,session_id,created_at,json) VALUES(?,?,?,?,?)", (m["id"], uid, sid, m["created_at"], json.dumps(m)))


def chat_messages(uid, sid, limit=100, offset=0, newest=False):
    order = "DESC" if newest else "ASC"
    with _lock:
        rows = conn().execute(f"SELECT json FROM chat_messages WHERE uid=? AND session_id=? ORDER BY created_at {order} LIMIT ? OFFSET ?", (uid, sid, limit, offset)).fetchall()
    return [json.loads(r["json"]) for r in rows]


def chat_messages_clear(uid, sid):
    with tx() as c:
        return c.execute("DELETE FROM chat_messages WHERE uid=? AND session_id=?", (uid, sid)).rowcount


# ---- memories ----
def mem_put(uid, m):
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO memories(id,uid,created_at,conversation_id,json) VALUES(?,?,?,?,?)",
                  (m["id"], uid, m["created_at"], m.get("conversation_id"), json.dumps(m)))


def mem_get(uid, mid):
    with _lock:
        r = conn().execute("SELECT json FROM memories WHERE id=? AND uid=?", (mid, uid)).fetchone()
    return json.loads(r["json"]) if r else None


def mem_list(uid, limit=100, offset=0):
    with _lock:
        rows = conn().execute("SELECT json FROM memories WHERE uid=? ORDER BY created_at DESC LIMIT ? OFFSET ?", (uid, limit, offset)).fetchall()
    return [json.loads(r["json"]) for r in rows]


def mem_delete(uid, mid=None):
    """One memory by id, or every memory of the user when mid is None. Returns rows removed."""
    with tx() as c:
        if mid is None:
            return c.execute("DELETE FROM memories WHERE uid=?", (uid,)).rowcount
        return c.execute("DELETE FROM memories WHERE id=? AND uid=?", (mid, uid)).rowcount


def mem_has_conversation(uid, cid):
    with _lock:
        return conn().execute("SELECT 1 FROM memories WHERE uid=? AND conversation_id=? LIMIT 1", (uid, cid)).fetchone() is not None


# ---- goals ----
def goal_put(uid, g):
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO goals(id,uid,created_at,json) VALUES(?,?,?,?)", (g["id"], uid, g["created_at"], json.dumps(g)))


def goal_get(uid, gid):
    with _lock:
        r = conn().execute("SELECT json FROM goals WHERE id=? AND uid=?", (gid, uid)).fetchone()
    return json.loads(r["json"]) if r else None


def goal_list(uid):
    with _lock:
        rows = conn().execute("SELECT json FROM goals WHERE uid=? ORDER BY created_at DESC", (uid,)).fetchall()
    return [json.loads(r["json"]) for r in rows]


def goal_delete(uid, gid):
    with tx() as c:
        c.execute("DELETE FROM goal_history WHERE uid=? AND goal_id=?", (uid, gid))
        return c.execute("DELETE FROM goals WHERE id=? AND uid=?", (gid, uid)).rowcount > 0


def goal_history_add(uid, gid, ts, value):
    with tx() as c:
        c.execute("INSERT INTO goal_history(goal_id,uid,ts,value) VALUES(?,?,?,?)", (gid, uid, ts, value))


def goal_history(uid, gid, limit=100):
    with _lock:
        rows = conn().execute("SELECT ts,value FROM goal_history WHERE uid=? AND goal_id=? ORDER BY ts DESC LIMIT ?", (uid, gid, limit)).fetchall()
    return [{"ts": r["ts"], "value": r["value"]} for r in rows]


# ---- calendar (events the phone reads from its own calendar and pushes here) ----
def cal_replace_window(uid, start_ts, end_ts, events):
    """Replace the user's events that START inside [start_ts, end_ts) with `events` (dicts with event_id/start_ts/end_ts).
    Events the phone no longer reports (deleted or moved) disappear; events outside the window are left alone."""
    with tx() as c:
        c.execute("DELETE FROM calendar_events WHERE uid=? AND start_ts>=? AND start_ts<?", (uid, start_ts, end_ts))
        c.executemany("INSERT OR REPLACE INTO calendar_events(uid,event_id,start_ts,end_ts,json) VALUES(?,?,?,?,?)",
                      [(uid, e["event_id"], e["start_ts"], e["end_ts"], json.dumps(e)) for e in events])


def cal_between(uid, start_ts, end_ts):
    """Events overlapping [start_ts, end_ts)."""
    with _lock:
        rows = conn().execute("SELECT json FROM calendar_events WHERE uid=? AND start_ts<? AND end_ts>? ORDER BY start_ts", (uid, end_ts, start_ts)).fetchall()
    return [json.loads(r["json"]) for r in rows]


def cal_get(uid, event_id):
    with _lock:
        r = conn().execute("SELECT json FROM calendar_events WHERE uid=? AND event_id=?", (uid, event_id)).fetchone()
    return json.loads(r["json"]) if r else None


# ---- goal candidates ----
def gc_put(uid, g):
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO goal_candidates(id,uid,created_at,status,json) VALUES(?,?,?,?,?)", (g["id"], uid, g["created_at"], g["status"], json.dumps(g)))


def gc_get(uid, gid):
    with _lock:
        r = conn().execute("SELECT json FROM goal_candidates WHERE id=? AND uid=?", (gid, uid)).fetchone()
    return json.loads(r["json"]) if r else None


def gc_list(uid, status=None, limit=50):
    q, a = "SELECT json FROM goal_candidates WHERE uid=?", [uid]
    if status:
        q, a = q + " AND status=?", a + [status]
    with _lock:
        rows = conn().execute(q + " ORDER BY created_at DESC LIMIT ?", (*a, limit)).fetchall()
    return [json.loads(r["json"]) for r in rows]


# ---- tasks ----
def task_put(uid, t):
    with tx() as c:
        c.execute("INSERT OR REPLACE INTO action_items(id,uid,conversation_id,created_at,completed,due_at,json) VALUES(?,?,?,?,?,?,?)",
                  (t["id"], uid, t.get("conversation_id"), t["created_at"], 1 if t.get("completed") else 0, t.get("due_at"), json.dumps(t)))


def task_get(uid, tid):
    with _lock:
        r = conn().execute("SELECT json FROM action_items WHERE id=? AND uid=?", (tid, uid)).fetchone()
    return json.loads(r["json"]) if r else None


def task_list(uid, completed=None, conversation_id=None, limit=50, offset=0, start=None, end=None, due_start=None, due_end=None):
    q, a = "SELECT json FROM action_items WHERE uid=?", [uid]
    for cond, val in (("completed=?", None if completed is None else int(completed)), ("conversation_id=?", conversation_id),
                      ("created_at>=?", start), ("created_at<?", end), ("due_at>=?", due_start), ("due_at<?", due_end)):
        if val is not None:
            q, a = q + " AND " + cond, a + [val]
    with _lock:
        rows = conn().execute(q + " ORDER BY created_at DESC, id LIMIT ? OFFSET ?", (*a, limit, offset)).fetchall()
    return [json.loads(r["json"]) for r in rows]


def task_delete(uid, ids):
    """Returns the ids that existed and were removed."""
    gone = []
    with tx() as c:
        for i in ids:
            if c.execute("DELETE FROM action_items WHERE id=? AND uid=?", (i, uid)).rowcount:
                gone.append(i)
    return gone


def task_exists_for(uid, conversation_id):
    with _lock:
        return conn().execute("SELECT 1 FROM action_items WHERE uid=? AND conversation_id=? LIMIT 1", (uid, conversation_id)).fetchone() is not None
