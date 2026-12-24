"""The contact details a merchant wrote into the story.

Weezee (Dec 2026): the story said "Contact via WhatsApp 011-23456789 or
email hello@photos.com", the WhatsApp field was left empty and the form
has no email field. The page closed on "Email me to book your session"
over no email, no number and no button.

A number or address is read here only when the merchant's own fields are
empty, and only out of the merchant's own words: nothing is guessed, a
placeholder number is refused like anywhere else, and a number is taken
as the WhatsApp number when the story calls it that, or when it is the
only mobile number the story gives. Pure functions; no I/O.
"""

from __future__ import annotations

import re
from typing import List, Optional

from app.services.generation_validator import normalize_my_phone_digits

#: Malaysian mobile numbers as people write them: 012-697 3105,
#: 0126973105, +60 12-697 3105, 6011 2345 6789. Landlines (03-…) are
#: never a WhatsApp number.
_MOBILE_RE = re.compile(r"(?<![\w/.=:-])(\+?6?0\s?1\d[\s-]?\d{3,4}[\s-]?\d{4})(?![\w/-])")
_WA_WORD = r"whats\s*app|wasap|wassap|w/s|\bws\b|\bwa\b"
_WA_BEFORE_RE = re.compile(_WA_WORD, re.IGNORECASE)
_WA_AFTER_RE = re.compile(rf"\s*[(\[-]?\s*(?:{_WA_WORD})", re.IGNORECASE)
_NOT_A_PHONE_RE = re.compile(r"\b(?:fax|faks)\b[\s.:-]*$", re.IGNORECASE)
_EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")

#: How far back a "WhatsApp" label reaches: "WhatsApp kami di talian 012…".
_LABEL_REACH = 40


def whatsapp_from_story(*texts: Optional[str]) -> str:
    """The WhatsApp number the story gives, as 60-prefixed digits, or "".

    A number the story labels as WhatsApp wins. With no labelled number, a
    story that gives exactly one mobile number means that one. Two
    different unlabelled numbers are not chosen between."""
    labelled: List[str] = []
    plain: List[str] = []
    for text in texts:
        text = str(text or "")
        prev_end = 0
        for m in _MOBILE_RE.finditer(text):
            before = text[max(prev_end, m.start() - _LABEL_REACH):m.start()].split("\n")[-1]
            prev_end = m.end()
            digits = normalize_my_phone_digits(m.group(1))
            if not digits or _NOT_A_PHONE_RE.search(before):
                continue
            if _WA_BEFORE_RE.search(before) or _WA_AFTER_RE.match(text[m.end():m.end() + 16]):
                labelled.append(digits)
            else:
                plain.append(digits)
    if labelled:
        return labelled[0]
    distinct = list(dict.fromkeys(plain))
    return distinct[0] if len(distinct) == 1 else ""


def email_from_story(*texts: Optional[str]) -> str:
    """The first well-formed email address in the story, or ""."""
    for text in texts:
        for m in _EMAIL_RE.finditer(str(text or "")):
            email = m.group(0).rstrip(".-")
            if _valid_email(email):
                return email
    return ""


def _valid_email(email: str) -> bool:
    """Whether the request schema (``EmailStr``) will take it: an address
    it refuses would fail the whole build."""
    try:
        from pydantic import EmailStr, TypeAdapter
        TypeAdapter(EmailStr).validate_python(email)
        return True
    except Exception:
        return False


#: Any phone number, landline included: a contact method even where it
#: is not a WhatsApp number.
_ANY_PHONE_RE = re.compile(r"(?<![\w/.=:-])(\+?6?0\d{1,2}[\s-]?\d{3,4}[\s-]?\d{4})(?![\w/-])")

MISSING_CONTACT_MESSAGE = {
    "ms": (
        "Sila masukkan nombor WhatsApp kedai anda supaya pelanggan boleh hubungi anda. "
        "Tiada WhatsApp? Tulis emel atau nombor telefon dalam cerita kedai anda."
    ),
    "en": (
        "Please add your shop's WhatsApp number so customers can reach you. "
        "No WhatsApp? Write an email address or phone number in your story."
    ),
}


def missing_contact_message(language: str = "ms") -> str:
    lang = "en" if str(language or "ms").lower().startswith("en") else "ms"
    return MISSING_CONTACT_MESSAGE[lang]


def contact_methods(
    whatsapp_number: Optional[str] = None,
    *story: Optional[str],
    email: Optional[str] = None,
    social_media: Optional[dict] = None,
) -> List[str]:
    """The ways a customer could reach this business, from what the
    merchant gave: ``whatsapp``, ``email``, ``phone``, ``social``. Empty
    means the page would have no working contact button at all (Weezee:
    "book by email" over no email, no number and no button), and the
    merchant is asked for one before anything is generated."""
    found: List[str] = []
    if normalize_my_phone_digits(whatsapp_number or "") or whatsapp_from_story(*story):
        found.append("whatsapp")
    if (email and _valid_email(str(email).strip())) or email_from_story(*story):
        found.append("email")
    if any(_ANY_PHONE_RE.search(str(text or "")) for text in story):
        found.append("phone")
    if isinstance(social_media, dict) and any(isinstance(v, str) and v.strip() for v in social_media.values()):
        found.append("social")
    return found
