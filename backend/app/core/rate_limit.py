"""Small in-process request limits for routes that cost money or accept
files from callers we cannot identify.

Each ``Limit`` is a sliding window over a key (a user id, or an address
for anonymous callers). Like the generation limits this lives in process
memory: Render runs one worker, and a restart forgets the counters, which
errs towards letting a caller through. It is a brake on abuse, not an
accounting system.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Mapping, Optional

from fastapi import HTTPException, Request

MAX_KEYS = 50_000  # memory bound; the oldest keys are dropped past this


class Limit:
    def __init__(self, name: str, cap: int, window_seconds: float) -> None:
        self.name = name
        self.cap = cap
        self.window = float(window_seconds)
        self._hits: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str, *, now: Optional[float] = None) -> int:
        """Count one request for ``key``. Returns 0 when it is allowed,
        otherwise the number of seconds to wait."""
        if self.cap <= 0:
            return 0
        now = time.time() if now is None else now
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                if len(self._hits) >= MAX_KEYS:
                    self._hits.pop(next(iter(self._hits)))
                q = self._hits[key] = deque()
            while q and q[0] <= now - self.window:
                q.popleft()
            if len(q) >= self.cap:
                return max(1, int(q[0] + self.window - now) + 1)
            q.append(now)
            return 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def client_address(request: Request) -> str:
    """The caller's address behind Render's proxy. Proxies append to
    X-Forwarded-For, so the last entry is the one our edge added; entries
    a client put in front of it are ignored."""
    headers: Mapping[str, str] = request.headers
    for name in ("cf-connecting-ip", "true-client-ip"):
        value = (headers.get(name) or "").strip()
        if value:
            return value
    parts = [p.strip() for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]
    if parts:
        return parts[-1]
    return request.client.host if request.client else "unknown"


def caller_key(request: Request, user: Optional[Mapping[str, Any]] = None) -> str:
    """A signed-in caller is limited by account, everyone else by address."""
    user_id = (user or {}).get("sub") or (user or {}).get("id") if user else None
    return f"u:{user_id}" if user_id else f"ip:{client_address(request)}"


def enforce(*limits_and_keys: "tuple[Limit, str]", message: str = "Terlalu banyak permintaan. Sila cuba sebentar lagi.") -> None:
    """Apply every (limit, key) pair; raise 429 on the first that is spent."""
    for limit, key in limits_and_keys:
        wait = limit.take(key)
        if wait:
            raise HTTPException(status_code=429, detail=message, headers={"Retry-After": str(wait)})


class DistinctLimit:
    """Caps how many DIFFERENT items one key may touch in a window.

    Repeating the same item is free, so a page that polls one order is
    never slowed down, while walking through many references is.
    """

    def __init__(self, name: str, cap: int, window_seconds: float) -> None:
        self.name = name
        self.cap = cap
        self.window = float(window_seconds)
        self._seen: Dict[str, Dict[str, float]] = {}
        self._lock = threading.Lock()

    def take(self, key: str, item: str, *, now: Optional[float] = None) -> int:
        """Record ``item`` for ``key``. Returns 0 when allowed, otherwise
        the number of seconds to wait."""
        if self.cap <= 0:
            return 0
        now = time.time() if now is None else now
        with self._lock:
            seen = self._seen.get(key)
            if seen is None:
                if len(self._seen) >= MAX_KEYS:
                    self._seen.pop(next(iter(self._seen)))
                seen = self._seen[key] = {}
            for old in [i for i, at in seen.items() if at <= now - self.window]:
                del seen[old]
            if item in seen:
                return 0
            if len(seen) >= self.cap:
                return max(1, int(min(seen.values()) + self.window - now) + 1)
            seen[item] = now
            return 0

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


def enforce_distinct(*limits: "tuple[DistinctLimit, str, str]", message: str = "Terlalu banyak permintaan. Sila cuba sebentar lagi.") -> None:
    """Apply every (limit, key, item) triple; raise 429 on the first that is spent."""
    for limit, key, item in limits:
        wait = limit.take(key, item)
        if wait:
            raise HTTPException(status_code=429, detail=message, headers={"Retry-After": str(wait)})
