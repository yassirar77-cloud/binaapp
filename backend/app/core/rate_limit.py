"""Small in-process request limits for routes that cost money or accept
files from callers we cannot identify.

Each ``Limit`` is a sliding window over a key: a user id where there is
one; otherwise the restaurant, conversation or page visitor the request is
about, with the caller's address as a second, wider ceiling. Like the
generation limits this lives in process memory: Render runs one worker,
and a restart forgets the counters, which errs towards letting a caller
through. It is a brake on abuse, not an accounting system.
"""

from __future__ import annotations

import ipaddress
import os
import threading
import time
from collections import deque
from functools import lru_cache
from typing import Any, Deque, Dict, List, Mapping, Optional, Tuple, Union

from fastapi import HTTPException
from starlette.requests import HTTPConnection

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


# ---------------------------------------------------------------------------
# The caller's address
# ---------------------------------------------------------------------------
# A forwarded address is only believed when the request reached us through
# a proxy we were told about; otherwise the socket's own address is used
# and the forwarding headers are ignored.
#
# TRUSTED_PROXY_CIDRS    networks our own proxies connect from (comma
#                        separated). Default: loopback and private ranges,
#                        which is where the hosting platform's router
#                        sits. Set it to "none" to ignore every forwarding
#                        header.
# CLIENT_ADDRESS_HEADER  the single-address header the platform edge sets
#                        on every request it passes on. Default
#                        "cf-connecting-ip"; set it empty to rely on
#                        X-Forwarded-For alone.
#
# X-Forwarded-For is read from the right: each proxy appends the address
# it received the request from, so entries added by trusted proxies are
# skipped and the first one left is the caller. Anything a caller put at
# the front of that header is never reached.

DEFAULT_TRUSTED_PROXY_CIDRS = (
    "127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,fc00::/7"
)
DEFAULT_CLIENT_ADDRESS_HEADER = "cf-connecting-ip"
_Network = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]
_Address = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


@lru_cache(maxsize=8)
def _networks(raw: str) -> Tuple[_Network, ...]:
    if raw.strip().lower() in {"none", "off", "-"}:
        return ()
    found: List[_Network] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            found.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            continue  # a typo must not widen what is trusted
    return tuple(found)


def trusted_proxies() -> Tuple[_Network, ...]:
    raw = os.getenv("TRUSTED_PROXY_CIDRS")
    return _networks(DEFAULT_TRUSTED_PROXY_CIDRS if raw is None else raw)


def client_address_header() -> str:
    raw = os.getenv("CLIENT_ADDRESS_HEADER")
    return (DEFAULT_CLIENT_ADDRESS_HEADER if raw is None else raw).strip().lower()


def _as_address(value: Any) -> Optional[_Address]:
    """One IP address from a header value or a socket peer, or None."""
    text = str(value or "").strip()
    if not text:
        return None
    if text.startswith("["):  # [v6]:port
        text = text[1:].split("]", 1)[0]
    elif text.count(":") == 1:  # v4:port
        text = text.split(":", 1)[0]
    try:
        address = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    return mapped or address


def _is_proxy(address: _Address, networks: Tuple[_Network, ...]) -> bool:
    return any(address.version == net.version and address in net for net in networks)


def client_address(request: HTTPConnection) -> str:
    """The address to count a caller under (see the notes above)."""
    client = request.client
    peer = client.host if client else ""
    peer_address = _as_address(peer)
    networks = trusted_proxies()
    # Port 0 means the ASGI server already replaced the socket peer from
    # the proxy headers, by its own allow-list; that value is the caller's
    # claim (the FIRST forwarded entry), so it is not used as the answer.
    replaced_by_server = bool(client) and client.port == 0
    via_proxy = bool(networks) and (
        replaced_by_server or (peer_address is not None and _is_proxy(peer_address, networks))
    )
    if via_proxy:
        headers: Mapping[str, str] = request.headers
        name = client_address_header()
        if name:
            edge = _as_address(headers.get(name))
            if edge is not None:
                return str(edge)
        for entry in reversed([p for p in (headers.get("x-forwarded-for") or "").split(",") if p.strip()]):
            hop = _as_address(entry)
            if hop is None:
                break  # not an address: nothing further left is believable
            if not _is_proxy(hop, networks):
                return str(hop)
        if replaced_by_server:
            return "unknown"
    return str(peer_address) if peer_address is not None else (peer or "unknown")


def scope_key(**parts: Any) -> str:
    """A limiter key made of named parts, e.g. ``site=…, ip=…``. Counting
    under the restaurant and the address together keeps two restaurants'
    visitors who share an address (a mobile carrier, an office) apart."""
    return "|".join(f"{name}:{str(value).strip().lower()}" for name, value in parts.items())


def caller_key(request: HTTPConnection, user: Optional[Mapping[str, Any]] = None) -> str:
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

    def has(self, key: str, item: str, *, now: Optional[float] = None) -> bool:
        """Whether ``key`` already touched ``item`` inside the window."""
        now = time.time() if now is None else now
        with self._lock:
            at = self._seen.get(key, {}).get(item)
            return at is not None and at > now - self.window

    def wait(self, key: str, *, now: Optional[float] = None) -> int:
        """Seconds until ``key`` may touch a NEW item; 0 while it still
        has room. Nothing is recorded."""
        if self.cap <= 0:
            return 0
        now = time.time() if now is None else now
        with self._lock:
            live = [at for at in self._seen.get(key, {}).values() if at > now - self.window]
            if len(live) < self.cap:
                return 0
            return max(1, int(min(live) + self.window - now) + 1)

    def reset(self) -> None:
        with self._lock:
            self._seen.clear()


def enforce_distinct(*limits: "tuple[DistinctLimit, str, str]", message: str = "Terlalu banyak permintaan. Sila cuba sebentar lagi.") -> None:
    """Apply every (limit, key, item) triple; raise 429 on the first that is spent."""
    for limit, key, item in limits:
        wait = limit.take(key, item)
        if wait:
            raise HTTPException(status_code=429, detail=message, headers={"Retry-After": str(wait)})
