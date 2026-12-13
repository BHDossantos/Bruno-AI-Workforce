"""Brute-force protection for the admin sign-in (POST /auth/token).

Counts FAILED sign-ins in a sliding window, per client IP and per account (email),
and refuses further attempts with HTTP 429 once either limit is hit, until the
window has passed. A successful sign-in clears the counters for that account and
IP. Kept in process memory: the backend runs as one instance, and a restart only
resets the counters (fails open, never locks anyone out permanently).

The per-account limit is what protects the admin account even if an attacker
rotates IPs (or forges X-Forwarded-For); the per-IP limit stops one client from
spraying many accounts.
"""
from __future__ import annotations

import threading
import time
from collections import deque

WINDOW_SECONDS = 15 * 60
MAX_FAILURES_PER_IP = 10
MAX_FAILURES_PER_ACCOUNT = 5
_MAX_KEYS = 10_000  # bound memory if someone sprays random emails/IPs

_lock = threading.Lock()
_failures: dict[str, deque[float]] = {}


def _account_key(email: str | None) -> str:
    return "acct:" + (email or "").strip().lower()


def _ip_key(ip: str | None) -> str:
    return "ip:" + (ip or "unknown")


def _prune(key: str, now: float) -> deque[float]:
    q = _failures.get(key)
    if q is None:
        return deque()
    while q and now - q[0] >= WINDOW_SECONDS:
        q.popleft()
    if not q:
        _failures.pop(key, None)
    return q


def retry_after(ip: str | None, email: str | None, now: float | None = None) -> int:
    """Seconds until another attempt is allowed (0 = allowed now)."""
    now = time.monotonic() if now is None else now
    wait = 0.0
    with _lock:
        for key, limit in ((_ip_key(ip), MAX_FAILURES_PER_IP),
                           (_account_key(email), MAX_FAILURES_PER_ACCOUNT)):
            q = _prune(key, now)
            if len(q) >= limit:
                wait = max(wait, WINDOW_SECONDS - (now - q[-limit]))
    return int(wait) + (1 if wait else 0)


def record_failure(ip: str | None, email: str | None, now: float | None = None) -> None:
    now = time.monotonic() if now is None else now
    with _lock:
        if len(_failures) >= _MAX_KEYS:
            for key in list(_failures):
                _prune(key, now)
            if len(_failures) >= _MAX_KEYS:  # still full: drop the stalest entries
                for key in sorted(_failures, key=lambda k: _failures[k][-1])[: _MAX_KEYS // 10]:
                    _failures.pop(key, None)
        for key in (_ip_key(ip), _account_key(email)):
            _failures.setdefault(key, deque()).append(now)


def record_success(ip: str | None, email: str | None) -> None:
    with _lock:
        _failures.pop(_ip_key(ip), None)
        _failures.pop(_account_key(email), None)


def reset() -> None:
    with _lock:
        _failures.clear()
