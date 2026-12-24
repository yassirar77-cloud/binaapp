"""Masking for customer details in log lines.

Logs are kept by the host for weeks and read by anyone with dashboard
access, so a log line must not carry a customer's full name, email
address or phone number. These helpers keep just enough to tell two
customers apart while debugging:

    mask_name("Siti Aminah")           -> "S***"
    mask_email("siti@example.com")     -> "s***@example.com"
    mask_phone("+60 12-345 6789")      -> "***6789"

Use them only for what is written to a log. Never pass a masked value on
to a payment gateway, an email or the database.
"""

from __future__ import annotations

from typing import Any

EMPTY = "(none)"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def mask_name(value: Any) -> str:
    """First letter only."""
    text = _text(value)
    return f"{text[0]}***" if text else EMPTY


def mask_email(value: Any) -> str:
    """First letter of the mailbox, then the domain. A value without an
    "@" (or a display form like "Name <a@b.my>") never comes back whole."""
    text = _text(value)
    if not text:
        return EMPTY
    if "<" in text and text.endswith(">"):
        text = text[text.rfind("<") + 1:-1].strip()
    local, at, domain = text.rpartition("@")
    if not at or not local or not domain or " " in domain:
        return mask_name(text)
    return f"{local[0]}***@{domain}"


def mask_phone(value: Any) -> str:
    """Last four digits only; fewer than seven digits shows none."""
    digits = "".join(ch for ch in _text(value) if ch.isdigit())
    if not digits:
        return EMPTY
    return f"***{digits[-4:]}" if len(digits) >= 7 else "***"
