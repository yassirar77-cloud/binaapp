"""Rules for URLs the backend is asked to fetch or to hand to a provider.

A URL that arrives in a request is somebody else's choice of destination.
Fetched as-is, it lets a caller point the server at addresses only the
server can reach (its own loopback, the hosting network, cloud metadata).

``check_url`` is the syntactic gate: http(s) only, a real hostname, the
standard port, no embedded credentials.

``safe_get`` is the fetch:

  * the hostname is resolved once and every address it resolves to must be
    a public one;
  * the connection is made to that checked address (the hostname is still
    used for TLS and the Host header), so a second DNS answer cannot swap
    in a different destination after the check;
  * redirects are not followed blindly: each hop goes through the same
    checks, and there is a small hop limit;
  * connect and read timeouts apply, and the body is cut off at a size
    limit.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Awaitable, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import SplitResult, urljoin, urlsplit

import httpx

ALLOWED_PORTS = {"http": 80, "https": 443}
MAX_URL_LENGTH = 2000
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".intranet")
_BLOCKED_NAMES = {"localhost", "metadata", "metadata.google.internal"}

Resolver = Callable[[str, int], Awaitable[List[str]]]


class UnsafeUrl(ValueError):
    """The URL may not be fetched. The message is safe to show a caller."""


def _public_address(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # Addresses that carry an IPv4 address inside are judged by it.
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if inner is not None:
            return _public_address(str(inner))
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def check_url(
    url: str,
    *,
    schemes: Iterable[str] = ("https", "http"),
    allowed_hosts: Optional[Iterable[str]] = None,
) -> SplitResult:
    """Parse ``url`` and refuse anything that is not a plain public web
    address. With ``allowed_hosts`` the host must be one of them or a
    subdomain of one."""
    if not isinstance(url, str) or not url or len(url) > MAX_URL_LENGTH:
        raise UnsafeUrl("URL tidak sah")
    if any(ch in url for ch in ("\r", "\n", "\t", " ", "\\")):
        raise UnsafeUrl("URL tidak sah")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UnsafeUrl("URL tidak sah")
    scheme = (parts.scheme or "").lower()
    if scheme not in set(schemes) or scheme not in ALLOWED_PORTS:
        raise UnsafeUrl("Hanya pautan http(s) dibenarkan")
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrl("URL tidak sah")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeUrl("URL tidak sah")
    if port is not None and port != ALLOWED_PORTS[scheme]:
        raise UnsafeUrl("Port tidak dibenarkan")
    if host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeUrl("Destinasi tidak dibenarkan")
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
        # A hostname needs a dot and may not be a bare number ("2130706433"
        # and "0x7f000001" are other spellings of 127.0.0.1).
        if "." not in host or host.replace(".", "").isdigit() or host.startswith("0x"):
            raise UnsafeUrl("Destinasi tidak dibenarkan")
    if literal is not None and not _public_address(str(literal)):
        raise UnsafeUrl("Destinasi tidak dibenarkan")
    if allowed_hosts is not None:
        allowed = [h.lower().lstrip(".") for h in allowed_hosts if h]
        if not any(host == h or host.endswith("." + h) for h in allowed):
            raise UnsafeUrl("Destinasi tidak dibenarkan")
    return parts


async def _system_resolver(host: str, port: int) -> List[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


async def resolve_public(host: str, port: int, *, resolver: Optional[Resolver] = None) -> str:
    """One address for ``host``, after checking that EVERY address it
    resolves to is public. A name that answers with both a public and an
    internal address is refused outright."""
    try:
        addresses = await (resolver or _system_resolver)(host, port)
    except (OSError, UnicodeError):
        raise UnsafeUrl("Destinasi tidak dapat dicapai")
    if not addresses:
        raise UnsafeUrl("Destinasi tidak dapat dicapai")
    if not all(_public_address(a) for a in addresses):
        raise UnsafeUrl("Destinasi tidak dibenarkan")
    return addresses[0]


async def safe_get(
    url: str,
    *,
    max_bytes: int,
    connect_timeout: float = 5.0,
    read_timeout: float = 10.0,
    total_timeout: float = 20.0,
    max_redirects: int = 3,
    allowed_hosts: Optional[Iterable[str]] = None,
    schemes: Iterable[str] = ("https", "http"),
    headers: Optional[Dict[str, str]] = None,
    resolver: Optional[Resolver] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    """GET ``url`` under the rules in the module docstring.

    Returns (status, headers, body). Raises ``UnsafeUrl`` when the URL, a
    redirect target or a resolved address is not allowed, or when the body
    is larger than ``max_bytes``. Network failures raise ``httpx.HTTPError``.
    """
    allowed = list(allowed_hosts) if allowed_hosts is not None else None

    async def _run() -> Tuple[int, Dict[str, str], bytes]:
        current = url
        timeout = httpx.Timeout(read_timeout, connect=connect_timeout)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, transport=transport,
                                     trust_env=False) as client:
            for _hop in range(max_redirects + 1):
                parts = check_url(current, schemes=schemes, allowed_hosts=allowed)
                host = (parts.hostname or "").rstrip(".").lower()
                scheme = parts.scheme.lower()
                port = ALLOWED_PORTS[scheme]
                address = await resolve_public(host, port, resolver=resolver)
                literal = f"[{address}]" if ":" in address else address
                target = f"{scheme}://{literal}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")
                request_headers = {"Host": host, "Accept-Encoding": "identity", **(headers or {})}
                request = client.build_request("GET", target, headers=request_headers,
                                               extensions={"sni_hostname": host})
                response = await client.send(request, stream=True)
                try:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise UnsafeUrl("Ubah hala tidak sah")
                        current = urljoin(current, location)
                        continue
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise UnsafeUrl("Fail terlalu besar")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > max_bytes:
                            raise UnsafeUrl("Fail terlalu besar")
                    return response.status_code, dict(response.headers), bytes(body)
                finally:
                    await response.aclose()
            raise UnsafeUrl("Terlalu banyak ubah hala")

    try:
        return await asyncio.wait_for(_run(), timeout=total_timeout)
    except asyncio.TimeoutError:
        raise httpx.ReadTimeout("fetch took too long")
