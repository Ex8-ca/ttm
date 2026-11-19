"""Tiny in-memory failure limiter for the unauthenticated pairing/refresh endpoints (resets on restart, which is fine here)."""
import threading
import time
from collections import defaultdict, deque

WINDOW = 300
PER_CLIENT = 10
GLOBAL = 60
_lock = threading.Lock()
_fails: dict[str, deque] = defaultdict(deque)


def _trim(q, now):
    while q and now - q[0] > WINDOW:
        q.popleft()


def blocked(client: str) -> bool:
    now = time.time()
    with _lock:
        for k in (client, "*"):
            _trim(_fails[k], now)
        return len(_fails[client]) >= PER_CLIENT or len(_fails["*"]) >= GLOBAL


def fail(client: str):
    now = time.time()
    with _lock:
        _fails[client].append(now)
        _fails["*"].append(now)


def reset():
    with _lock:
        _fails.clear()
