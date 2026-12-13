"""Order references and what an order reference alone may reveal.

Anyone holding an order reference can follow that order: customers track
without an account. That only works as a safeguard if a reference cannot
be worked out from another one, so new orders get a random reference.

Older orders carry counted references. For those, the public tracking
view keeps the order's progress but leaves out contact and address
details once the order is no longer fresh.
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0/O/1/I: read aloud over the phone
_SUFFIX_LENGTH = 7  # the column holds 20 characters; 32^7 references per day
_COUNTED = re.compile(r"^[A-Za-z]{2,5}-\d{8}-\d{1,6}$")
_SHAPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,39}$")

FRESH_FOR = timedelta(hours=24)

# Fields of the public tracking payload that identify or locate a person.
_ORDER_PERSONAL = (
    "customer_name", "customer_phone", "customer_email",
    "delivery_address", "delivery_latitude", "delivery_longitude", "delivery_notes",
)
_RIDER_PERSONAL = ("phone",)


def new_order_number(now: Optional[datetime] = None) -> str:
    """``BNA-YYYYMMDD-XXXXXXX`` with a random suffix that always contains a
    letter, so it can never be mistaken for a counted reference."""
    day = (now or datetime.now(timezone.utc)).strftime("%Y%m%d")
    while True:
        suffix = "".join(secrets.choice(_ALPHABET) for _ in range(_SUFFIX_LENGTH))
        if not suffix.isdigit():
            return f"BNA-{day}-{suffix}"


def looks_like_reference(value: Any) -> bool:
    return bool(_SHAPE.match(str(value or "")))


def is_counted(order_number: Any) -> bool:
    return bool(_COUNTED.match(str(order_number or "")))


def _parse(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def reference_shows_details(order_number: Any, created_at: Any, now: Optional[datetime] = None) -> bool:
    """Random references always show the full tracking view. Counted ones
    do so only while the order is fresh."""
    if not is_counted(order_number):
        return True
    created = _parse(created_at)
    if created is None:
        return False
    return (now or datetime.now(timezone.utc)) - created < FRESH_FOR


def without_personal_details(order: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of an order row with contact and address fields emptied."""
    cleaned = dict(order)
    for field in _ORDER_PERSONAL:
        if field in cleaned:
            cleaned[field] = None
    return cleaned


def rider_without_contact(rider: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not rider:
        return rider
    cleaned = dict(rider)
    for field in _RIDER_PERSONAL:
        if field in cleaned:
            cleaned[field] = ""
    return cleaned
