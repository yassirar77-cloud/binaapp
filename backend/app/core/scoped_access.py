"""Scoped, expiring proofs for people who have no account.

A customer on a published page never signs in, so a phone number or an
order reference is all the browser can show. Neither is a secret. Where a
route would hand back personal details, the browser must also present a
proof that this server issued to it earlier.

Customer proof: issued when an order is placed. It is bound to one
restaurant, one phone number and a fingerprint of the name and address
that were sent with that order. It can only unlock records that still
carry those same details, i.e. things the holder already knows. It
expires on its own.

Conversation pass: issued to the browser that starts a chat. It is bound
to that one conversation and expires on its own; a browser that keeps
using the chat is handed a fresh one before the old one runs out.

Proofs are signed with a key derived from the server's signing secret;
nothing here is stored.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional

from app.core.config import settings

CUSTOMER_PROOF_DAYS = 90
_PREFIX = "c1"
_SCHEME = "customer"


def _key(purpose: str) -> bytes:
    secret = (settings.JWT_SECRET_KEY or "").encode()
    return hmac.new(secret, f"binaapp/scoped-access/v1/{purpose}".encode(), hashlib.sha256).digest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def phone_digits(raw: Any) -> str:
    return re.sub(r"\D", "", str(raw or ""))


def canonical_phone(raw: Any) -> str:
    """One spelling per number, whichever way it was typed or stored
    (0123456789, +60123456789 and 60123456789 are the same phone). Numbers
    are assumed Malaysian, as everywhere else in the order flow."""
    digits = phone_digits(raw)
    if digits.startswith("60"):
        return digits
    return "60" + digits.lstrip("0") if digits else ""


def phone_spellings(raw: Any) -> list:
    """The forms one number may be stored under."""
    canonical = canonical_phone(raw)
    if not canonical:
        return []
    local = "0" + canonical[2:]
    return [local, canonical, "+" + canonical]


def _norm(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def details_fingerprint(name: Any, address: Any) -> str:
    """Keyed fingerprint of a name and address. Not reversible without the
    server key, and only ever compared for equality."""
    body = f"{_norm(name)}\x1f{_norm(address)}".encode()
    return _b64(hmac.new(_key("details"), body, hashlib.sha256).digest())[:22]


def _signature(website_id: str, phone: str, expires: int, fingerprint: str) -> str:
    body = f"{_PREFIX}|{str(website_id).strip().lower()}|{canonical_phone(phone)}|{expires}|{fingerprint}".encode()
    return _b64(hmac.new(_key("customer"), body, hashlib.sha256).digest())


@dataclass(frozen=True)
class CustomerProof:
    fingerprint: str
    expires: int

    def matches(self, name: Any, address: Any) -> bool:
        return hmac.compare_digest(self.fingerprint, details_fingerprint(name, address))


def issue_customer_proof(website_id: str, phone: Any, name: Any, address: Any, *, now: Optional[float] = None) -> Optional[str]:
    """A proof for the browser that just placed an order with these details."""
    if not website_id or len(phone_digits(phone)) < 9:
        return None
    now = time.time() if now is None else now
    expires = int(now) + CUSTOMER_PROOF_DAYS * 86400
    fingerprint = details_fingerprint(name, address)
    return f"{_PREFIX}.{expires}.{fingerprint}.{_signature(website_id, phone, expires, fingerprint)}"


def read_customer_proof(token: Any, website_id: str, phone: Any, *, now: Optional[float] = None) -> Optional[CustomerProof]:
    """The proof if it was issued here for this restaurant and phone and
    has not expired; otherwise None. Never raises."""
    try:
        prefix, expires_raw, fingerprint, signature = str(token or "").strip().split(".")
        expires = int(expires_raw)
    except (ValueError, AttributeError):
        return None
    if prefix != _PREFIX or not fingerprint or len(str(token)) > 300:
        return None
    now = time.time() if now is None else now
    if expires <= now:
        return None
    expected = _signature(website_id, phone, expires, fingerprint)
    if not hmac.compare_digest(signature, expected):
        return None
    return CustomerProof(fingerprint=fingerprint, expires=expires)


def proof_from_authorization(header: Any) -> Optional[str]:
    """Reads ``Authorization: Customer <proof>``. That header is already
    allowed cross-origin, so published pages need no new CORS rule."""
    parts = str(header or "").strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == _SCHEME:
        return parts[1].strip()
    return None


# ---------------------------------------------------------------------------
# Conversation pass
# ---------------------------------------------------------------------------

CONVERSATION_PASS_DAYS = 30
MAX_PASSES_PER_REQUEST = 6
_PASS_PREFIX = "v1"
_PASS_SCHEME = "conversation"
_PASS_MAX_CHARS = 120


def _pass_signature(conversation_id: Any, expires: int) -> str:
    body = f"{_PASS_PREFIX}|{str(conversation_id).strip().lower()}|{expires}".encode()
    return _b64(hmac.new(_key("conversation"), body, hashlib.sha256).digest())


def issue_conversation_pass(conversation_id: Any, *, now: Optional[float] = None) -> Optional[str]:
    """A pass for the browser that just started this conversation."""
    if not str(conversation_id or "").strip():
        return None
    now = time.time() if now is None else now
    expires = int(now) + CONVERSATION_PASS_DAYS * 86400
    return f"{_PASS_PREFIX}.{expires}.{_pass_signature(conversation_id, expires)}"


def _pass_expiry(token: Any, conversation_id: Any, now: float) -> Optional[int]:
    """When a pass for this conversation runs out, or None if it is not one."""
    text = str(token or "").strip()
    if not text or len(text) > _PASS_MAX_CHARS:
        return None
    try:
        prefix, expires_raw, signature = text.split(".")
        expires = int(expires_raw)
    except ValueError:
        return None
    if prefix != _PASS_PREFIX or expires <= now:
        return None
    if not hmac.compare_digest(signature, _pass_signature(conversation_id, expires)):
        return None
    return expires


def as_passes(value: Any) -> List[str]:
    """Passes as a client may send them: one string, a comma-separated
    string, or a list. Anything else is no pass."""
    if isinstance(value, str):
        items: Iterable[Any] = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        return []
    passes = [str(item).strip() for item in items if isinstance(item, str) and item.strip()]
    return passes[:MAX_PASSES_PER_REQUEST]


def holds_conversation_pass(passes: Any, conversation_id: Any, *, now: Optional[float] = None) -> bool:
    """True when one of the passes was issued here for this conversation
    and has not expired. Never raises."""
    if not str(conversation_id or "").strip():
        return False
    now = time.time() if now is None else now
    return any(_pass_expiry(token, conversation_id, now) for token in as_passes(passes))


def renewed_conversation_pass(passes: Any, conversation_id: Any, *, now: Optional[float] = None) -> Optional[str]:
    """A fresh pass for a holder whose current one is past half its life;
    None for everyone else."""
    now = time.time() if now is None else now
    latest = max(
        (_pass_expiry(token, conversation_id, now) or 0 for token in as_passes(passes)),
        default=0,
    )
    if not latest or latest - now > CONVERSATION_PASS_DAYS * 86400 / 2:
        return None
    return issue_conversation_pass(conversation_id, now=now)


def passes_from_authorization(header: Any) -> List[str]:
    """Reads ``Authorization: Conversation <pass>[,<pass>...]``."""
    parts = str(header or "").strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == _PASS_SCHEME:
        return as_passes(parts[1])
    return []
