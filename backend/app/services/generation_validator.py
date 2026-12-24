"""Post-generation validator — the blocking gate before publish/preview.

Why this exists
---------------
Every degradation path in the generation pipeline was written as "silently
substitute something plausible and continue": five silent fallbacks on item
names, stock images on generation failure, a placeholder phone default, icon
glyph replacement, and a large CSS block patching layout failures. Nothing
failed loudly and nothing ever compared the OUTPUT against the INPUT — so a
brief with 25 priced items shipped a live site with four invented dishes and
no prices, and nobody found out until a human read the page.

This module is the missing comparison. It is a PURE FUNCTION of
(html, brief) -> ValidationResult. No I/O, no network, no globals, no
side effects, so it is trivially unit-testable and safe to call from any
generation path — GLM, DeepSeek, Qwen, or the pre-built template pipeline.

Severity contract
-----------------
ERROR   — the page is wrong in a way that damages the merchant (fabricated
          items, missing prices they supplied, a fake phone number). Callers
          MUST fail closed: block publish and surface the messages.
WARNING — the page is publishable but degraded (missing OG tags, mixed
          language, an empty container). Never blocks.

Checks that compare against merchant input only ERROR when the input actually
had the data. The validator never demands content the merchant never gave —
that would just push the generator back toward inventing it, which is the
defect this module exists to stop.
"""

from __future__ import annotations

import html as _htmllib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Phone helpers — shared with ai_service so the "what is a fake number"
# definition lives in exactly one place.
# ---------------------------------------------------------------------------

#: Known dummy/example numbers that must never reach a published page.
#: "60123456789" was the pipeline's own default and shipped on live sites.
PLACEHOLDER_PHONE_DIGITS = frozenset({
    "60123456789", "0123456789", "123456789", "601234567890",
    "60111111111", "60000000000", "1234567890", "60123456780",
    "60112345678", "60198765432", "60123456788",
})

_SEQUENTIAL_RUNS = ("0123456789", "9876543210")


def normalize_my_phone_digits(raw: Optional[str]) -> str:
    """Malaysian phone → digits-only, or '' when unusable.

    Returns '' for missing, too-short/too-long, repeated-digit, sequential
    and known-placeholder input. Callers MUST treat '' as "no usable number"
    and omit contact CTAs — never substitute an example number.
    """
    digits = re.sub(r"\D", "", str(raw or ""))
    if digits.startswith("0"):
        digits = "6" + digits
    elif digits.startswith("1"):
        digits = "60" + digits
    if len(digits) < 10 or len(digits) > 15:
        return ""
    if digits in PLACEHOLDER_PHONE_DIGITS:
        return ""
    body = digits[2:] if digits.startswith("60") else digits
    if len(set(body)) <= 1:
        return ""
    if any(body and body in run for run in _SEQUENTIAL_RUNS):
        return ""
    return digits


def is_placeholder_phone(raw: Optional[str]) -> bool:
    """True when this number must never be published."""
    digits = re.sub(r"\D", "", str(raw or ""))
    return bool(digits) and not normalize_my_phone_digits(digits)


# ---------------------------------------------------------------------------
# Inputs / outputs
# ---------------------------------------------------------------------------

#: Generic qualifiers the generator has been observed appending to a business
#: name to manufacture menu items ("Kak Ropiah A0" -> "Set Kak Ropiah A0").
GENERIC_ITEM_SUFFIXES = (
    "set", "combo", "istimewa", "special", "spesial", "pakej", "package",
    "deluxe", "premium", "classic", "original", "signature",
)

#: Shop-type / legal-entity nouns carrying no product identity — ignored when
#: testing whether an item name is "the business name plus a suffix".
BUSINESS_NAME_TYPE_WORDS = frozenset({
    "warung", "kedai", "restoran", "restaurant", "cafe", "kafe", "gerai",
    "stall", "bakery", "bakeri", "catering", "katering", "enterprise",
    "trading", "resources", "sdn", "bhd", "the", "shop", "store", "house",
    "and", "dan", "&",
})

#: Bare section labels from a source brief (A0, B12) — never a product name.
_SECTION_LABEL_RE = re.compile(r"\b[a-z]\d{1,2}\b", re.IGNORECASE)

#: Clock times in supplied operating hours ("6:30", "7.00", "9 pagi", "5pm").
_TIME_RE = re.compile(
    r"\b\d{1,2}[:.]\d{2}\b|\b\d{1,2}\s*(?:am|pm|pagi|petang|malam|tgh)\b",
    re.IGNORECASE,
)

_EN_CTA_STRINGS = (
    "order now", "contact us", "read more", "learn more", "book now",
    "view menu", "get started", "our services", "about us", "send message",
    "shop now", "find us", "opening hours",
)
_MS_CTA_STRINGS = (
    "pesan sekarang", "hubungi kami", "lihat menu", "tempah sekarang",
    "laman utama", "tentang kami", "hantar mesej", "waktu operasi",
    "beli sekarang", "ketahui lebih",
)


@dataclass
class SanitizerRemoval:
    """One sensitive-claim removal and what replaced it (if anything)."""
    claim: str
    substitution: str = ""


@dataclass
class GenerationBrief:
    """The merchant-supplied ground truth a generation is checked against.

    Only fields the validator reads. Build one with brief_from_request().
    """
    business_name: str = ""
    description: str = ""
    language: str = "ms"
    #: "light" / "dark" — the merchant's EXPLICIT pick on the create page.
    #: "" means they expressed no preference and the check stays silent.
    color_mode: str = ""
    whatsapp_number: Optional[str] = None
    location_address: Optional[str] = None
    operating_hours: Optional[str] = None
    menu_items: List[Dict[str, str]] = field(default_factory=list)
    sanitizer_removals: List[SanitizerRemoval] = field(default_factory=list)
    #: Which model produced the HTML — logged with the result so the fallback
    #: ordering can be tuned on real data rather than intuition.
    model: str = ""


@dataclass
class ValidationIssue:
    code: str
    message: str
    detail: str = ""

    def as_dict(self) -> Dict[str, str]:
        return {"code": self.code, "message": self.message, "detail": self.detail}

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}" + (f" ({self.detail})" if self.detail else "")


@dataclass
class ValidationResult:
    errors: List[ValidationIssue] = field(default_factory=list)
    warnings: List[ValidationIssue] = field(default_factory=list)
    model: str = ""

    @property
    def ok(self) -> bool:
        """True when nothing blocks publish. Warnings do not block."""
        return not self.errors

    def error_messages(self) -> List[str]:
        return [str(e) for e in self.errors]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "model": self.model,
            "errors": [e.as_dict() for e in self.errors],
            "warnings": [w.as_dict() for w in self.warnings],
        }


# ---------------------------------------------------------------------------
# HTML helpers — regex-based on purpose: the validator must never fail to run
# because of a parser dependency or malformed markup.
# ---------------------------------------------------------------------------

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_HEADING_RE = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", re.IGNORECASE | re.DOTALL)


def _strip_scripts(html: str) -> str:
    return _SCRIPT_STYLE_RE.sub(" ", html or "")


def visible_text(html: str) -> str:
    """Rendered text only — script/style contents excluded."""
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", _strip_scripts(html))).strip()


def _norm(s: str) -> str:
    """Lowercase, collapse whitespace — for tolerant containment checks."""
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def _tokens(s: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def heading_texts(html: str) -> List[str]:
    """Every heading's visible text — the generator renders card titles as
    <h3> (mandated by the prompt), so this is where fabricated item names
    surface."""
    out = []
    for raw in _HEADING_RE.findall(_strip_scripts(html)):
        # Entities are decoded first: "Kid&#x27;s Menu" is "Kid's Menu",
        # not a heading carrying the section label "x27".
        text = re.sub(r"\s+", " ", _htmllib.unescape(_TAG_RE.sub(" ", raw))).strip()
        if text:
            out.append(text)
    return out


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _check_placeholder_contacts(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """1. Placeholder contacts — ERROR.

    A published site whose WhatsApp link points at a dummy number is a dead
    business, so any placeholder-looking wa.me/tel: number blocks publish.
    """
    issues: List[ValidationIssue] = []
    seen: set = set()

    for match in re.finditer(r"wa\.me/\+?([0-9\s\-()]{6,20})", html or "", re.IGNORECASE):
        raw = match.group(1)
        digits = re.sub(r"\D", "", raw)
        if not digits or digits in seen:
            continue
        seen.add(digits)
        if is_placeholder_phone(digits) or not digits:
            issues.append(ValidationIssue(
                "placeholder_whatsapp",
                "WhatsApp link uses a placeholder or unusable number",
                f"wa.me/{digits}",
            ))

    for match in re.finditer(r"tel:\+?([0-9\s\-()]{6,20})", html or "", re.IGNORECASE):
        digits = re.sub(r"\D", "", match.group(1))
        if not digits or digits in seen:
            continue
        seen.add(digits)
        if is_placeholder_phone(digits):
            issues.append(ValidationIssue(
                "placeholder_phone",
                "Telephone link uses a placeholder number",
                f"tel:{digits}",
            ))

    # An empty href is just as broken as a fake one.
    if re.search(r"wa\.me/[\"'\s>]", html or "", re.IGNORECASE):
        issues.append(ValidationIssue(
            "empty_whatsapp_link", "WhatsApp link has no number", "wa.me/"
        ))
    return issues


def _check_derived_item_names(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """2. Derived item names — ERROR.

    Catches the Warung Kak Ropiah class directly: headings that are the
    business name plus a generic qualifier ("Set Kak Ropiah A0"), and any
    heading carrying a source-brief section label ("A0").

    Names the merchant actually supplied are always allowed, however odd —
    if they list an item called "Set A", that is their data, not fabrication.
    """
    issues: List[ValidationIssue] = []
    supplied = {_norm(i.get("name", "")) for i in (brief.menu_items or []) if i.get("name")}

    biz_tokens = {
        t for t in _tokens(brief.business_name)
        if t not in BUSINESS_NAME_TYPE_WORDS and len(t) > 1
    }

    for heading in heading_texts(html):
        key = _norm(heading)
        if not key or key in supplied:
            continue
        h_tokens = set(_tokens(heading))

        # (a) business name + generic suffix
        if biz_tokens and biz_tokens.issubset(h_tokens):
            extra = h_tokens - biz_tokens
            if extra and any(s in extra for s in GENERIC_ITEM_SUFFIXES):
                issues.append(ValidationIssue(
                    "fabricated_item_name",
                    "Item name is the business name plus a generic qualifier",
                    heading,
                ))
                continue

        # (b) source-brief artefact (bare section label)
        label = _SECTION_LABEL_RE.search(heading)
        if label and not re.fullmatch(r"[a-z]\d{1,2}", key):
            # Ignore genuine product codes the merchant supplied (handled by
            # the `supplied` check above) — anything else is brief residue.
            issues.append(ValidationIssue(
                "section_label_in_item_name",
                "Item name contains a source-brief section label",
                f"{heading} (label: {label.group(0)})",
            ))
    return issues


def _check_price_integrity(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """3. Price integrity — ERROR.

    Compares against the INPUT, never a regex for "RM": the failure mode was
    a page full of confident prose with every supplied price silently gone.
    """
    issues: List[ValidationIssue] = []
    text = _norm(visible_text(html))
    # Tags stripped BEFORE collapsing, so a price split across elements
    # (RM<span>7.00</span>) still counts as present.
    compact = re.sub(r"\s+", "", text)

    for item in (brief.menu_items or []):
        price = (item.get("price") or "").strip()
        if not price:
            continue
        needle = _norm(price)
        if needle in text or re.sub(r"\s+", "", needle) in compact:
            continue
        issues.append(ValidationIssue(
            "missing_price",
            "A supplied price is missing from the page",
            f"{item.get('name', '?')}: {price}",
        ))
    return issues


#: A heading with its position in the document, so a price can be attributed
#: to the card it sits in.
_HEADING_POS_RE = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", re.IGNORECASE | re.DOTALL)


def _headings_with_positions(html: str) -> List[Tuple[int, str]]:
    """``(offset, text)`` for every heading, in document order."""
    out: List[Tuple[int, str]] = []
    for match in _HEADING_POS_RE.finditer(_strip_scripts(html)):
        text = re.sub(r"\s+", " ", _htmllib.unescape(_TAG_RE.sub(" ", match.group(1)))).strip()
        if text:
            out.append((match.start(), text))
    return out


def _price_needles(price: str) -> List[str]:
    """The forms one supplied price can take on the page: ``RM55.00``,
    ``RM 55.00``, ``55.00``. Compared against text with tags stripped."""
    raw = (price or "").strip()
    if not raw:
        return []
    digits = re.sub(r"^\s*rm\s*", "", raw, flags=re.IGNORECASE).strip()
    return [n for n in {raw.lower(), f"rm{digits}".lower(), digits.lower()} if n]


def _check_item_integrity(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """5. The merchant's items survive the pipeline — ERROR.

    Three runs produced three different corruptions of the same input, and
    none of them were visible to any check here:

      * katering — a supplied item ("Pakej Doa Selamat") simply vanished;
      * mkl — item 4 ("Udang Bakar (per kg)", RM55) shipped carrying item
        3's NAME AND DESCRIPTION with its own price, so "Sotong Bakar
        RM55.00" appeared on the page and in the JSON-LD while udang
        appeared nowhere. A customer orders sotong; the kitchen grills
        udang.

    ``_check_price_integrity`` passed both times — every supplied price WAS
    on the page. ``_check_derived_item_names`` passed too: the name on the
    card is a name the merchant supplied, just not for that item. The gap is
    that nothing checked the PAIRING, or that each name appears at all, or
    that it appears once.

    So: every supplied name is present; no supplied name is used by two
    different item cards; and a supplied price sits under its own item's
    name. The name a price is attributed to is the nearest heading above it,
    which is how every generated menu card is built (prompt-mandated <h3>,
    price below it).
    """
    issues: List[ValidationIssue] = []
    items = [i for i in (brief.menu_items or []) if (i.get("name") or "").strip()]
    if not items:
        return issues

    stripped = _strip_scripts(html)
    # Entity-decoded: "Gunting &amp; Blow" on the page IS "Gunting & Blow".
    text = _norm(_htmllib.unescape(_TAG_RE.sub(" ", stripped)))
    headings = _headings_with_positions(html)
    supplied_by_name = {_norm(i["name"]): i for i in items}

    # (a) Nothing the merchant listed may go missing.
    for item in items:
        if _norm(item["name"]) not in text:
            issues.append(ValidationIssue(
                "missing_item_name",
                "A supplied item is missing from the page",
                f"{item['name']}" + (f" ({item.get('price')})" if item.get("price") else ""),
            ))

    # (b) No supplied name may head more cards than the merchant listed rows
    # of that name. One row, one card: an extra one means another item was
    # overwritten with this one. (The same name at two prices is two rows —
    # "Chemical Wash" RM150 and RM180 — and heads two cards.)
    rows_by_name: Dict[str, int] = {}
    for i in items:
        rows_by_name[_norm(i["name"])] = rows_by_name.get(_norm(i["name"]), 0) + 1
    for name, item in supplied_by_name.items():
        used = [h for _pos, h in headings if _norm(h) == name]
        if len(used) > rows_by_name.get(name, 1):
            issues.append(ValidationIssue(
                "duplicate_item_name",
                "One supplied item name heads more than one card",
                f"{item['name']} x{len(used)}",
            ))

    # (c) A price must sit under its OWN name. This is the check that
    # catches a real price wearing another item's name.
    for item in items:
        needles = _price_needles(item.get("price") or "")
        if not needles:
            continue
        own = _norm(item["name"])
        # Two items legitimately share a price (four "Tambahan" at RM3.00):
        # the price under ANOTHER item's name is a swap only when it never
        # appears under its OWN name anywhere on the page.
        under_own = False
        wrong_heading = ""
        for match in re.finditer(r"RM\s?\d[\d,]*(?:\.\d{1,2})?", stripped, re.IGNORECASE):
            if not any(_norm(match.group(0)) == n or _norm(match.group(0)).replace(" ", "") == n.replace(" ", "")
                       for n in needles):
                continue
            heading = ""
            for pos, htext in headings:
                if pos < match.start():
                    heading = htext
                else:
                    break
            key = _norm(heading)
            if key == own:
                under_own = True
                break
            # Only a heading that is ANOTHER supplied item's name is
            # evidence of a swap; a section heading ("Menu") means the price
            # is in a band or a summary, which this check says nothing about.
            if key and key in supplied_by_name and not wrong_heading:
                wrong_heading = heading
        if wrong_heading and not under_own:
            issues.append(ValidationIssue(
                "item_price_name_mismatch",
                "A supplied price is shown under a different item's name",
                f"{item['name']} ({item.get('price')}) appears under \"{wrong_heading}\"",
            ))
    return issues


_INLINE_SCRIPT_RE = re.compile(
    r"<script\b(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL
)

#: What may legally follow a JavaScript string literal. Anything else means
#: the quote we just treated as the closing one was actually inside the
#: string — the shape that broke mkl's Tailwind config.
_AFTER_STRING_CHARS = set(",;:)]}=+&|?.<>!*/%\n\r\t ")


def _unbalanced_string_literal(source: str) -> str:
    """The first string literal in ``source`` that does not end where it
    claims to, or "" when the quoting is consistent.

    Deliberately not a JavaScript parser: it walks quotes and comments only,
    which is all that is needed to catch a family name quoted inside a
    same-quoted string —

        'system-ui, -apple-system, 'Segoe UI', sans-serif'

    — where the literal "closes" immediately before a letter. That is a
    SyntaxError, and a SyntaxError in an inline script means the whole
    block never runs: mkl shipped a tailwind.config that was never applied,
    so every custom colour it declared was silently absent.
    """
    i, n = 0, len(source)
    while i < n:
        ch = source[i]
        if ch in "/" and i + 1 < n and source[i + 1] in "/*":
            if source[i + 1] == "/":
                i = source.find("\n", i)
                if i == -1:
                    return ""
            else:
                end = source.find("*/", i + 2)
                if end == -1:
                    return ""
                i = end + 2
            continue
        if ch not in "\"'`":
            i += 1
            continue
        quote, start = ch, i
        i += 1
        while i < n:
            if source[i] == "\\":
                i += 2
                continue
            if source[i] == quote:
                break
            if quote == "`" and source[i] == "\n":
                i += 1
                continue
            if quote != "`" and source[i] == "\n":
                # A plain string literal cannot span lines.
                return source[start:i].strip()[:120]
            i += 1
        if i >= n:
            return source[start:start + 120].strip()
        i += 1  # past the closing quote
        if quote != "`":
            after = source[i:i + 1]
            if after and after not in _AFTER_STRING_CHARS:
                return source[start:i].strip()[:120]
    return ""


def _check_placeholder_echo(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """5b. No form placeholder or brief fill-in on the page — ERROR.

    "11 pagi – 10 malam, setiap hari" was the EXAMPLE inside a fill-in the
    merchant never filled; the page published it as the opening hours.
    A bracketed fill-in ("[ISI — contoh: ...]") copied verbatim, or any of
    the create form's own input examples, is a placeholder echo."""
    from app.services.placeholder_guard import FORM_PLACEHOLDER_EXAMPLES, _BRACKET_RE, _BRACKET_WORDS_RE
    issues: List[ValidationIssue] = []
    text = visible_text(html)
    norm = re.sub(r"[–—]", "-", text).lower()
    for m in _BRACKET_RE.finditer(text):
        inner = m.group(0).strip("[]")
        if _BRACKET_WORDS_RE.search(inner) or "—" in inner:
            issues.append(ValidationIssue("placeholder_echo", "A fill-in placeholder from the brief is on the page", m.group(0)[:80]))
            break
    for example in FORM_PLACEHOLDER_EXAMPLES:
        needle = re.sub(r"[–—]", "-", example).lower()
        if len(needle) >= 8 and needle in norm:
            issues.append(ValidationIssue("placeholder_echo", "A form placeholder example is on the page", example))
    return issues


def _check_inline_script_syntax(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """6. An inline <script> that cannot parse — ERROR.

    A page whose ``tailwind.config`` throws still LOOKS right when the model
    has also written literal hex classes everywhere, so this never surfaces
    as "the page is broken" — it surfaces months later as "why does
    `bg-primary` do nothing". The failure is total (the block does not run
    at all) and invisible, which is the combination worth blocking on.
    """
    issues: List[ValidationIssue] = []
    for match in _INLINE_SCRIPT_RE.finditer(html or ""):
        body = match.group(1)
        if not body.strip():
            continue
        bad = _unbalanced_string_literal(body)
        if bad:
            label = "tailwind.config" if "tailwind.config" in body else "inline script"
            issues.append(ValidationIssue(
                "invalid_inline_script",
                f"A {label} block has a broken string literal and will not run",
                bad,
            ))
    return issues


def _check_required_fields(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """4. Required fields — ERROR.

    Location and hours are only required when the merchant supplied them:
    demanding content that was never provided would push the generator back
    toward inventing an address, which is the defect this module prevents.
    """
    issues: List[ValidationIssue] = []
    text = _norm(visible_text(html))
    raw = _norm(html)

    if brief.business_name and _norm(brief.business_name) not in text:
        issues.append(ValidationIssue(
            "missing_business_name",
            "Business name does not appear on the page",
            brief.business_name,
        ))

    has_contact = any((
        "wa.me/" in raw,
        "tel:" in raw,
        "mailto:" in raw,
        "<form" in raw,
        "binaapp-contact-slot" in raw,
    ))
    if not has_contact:
        issues.append(ValidationIssue(
            "no_contact_method",
            "Page offers no way to contact the business",
            "expected a wa.me/tel:/mailto: link or a contact form",
        ))

    if brief.location_address:
        # Match on the most distinctive tokens rather than the whole string —
        # the generator legitimately reformats an address across lines.
        addr_tokens = [t for t in _tokens(brief.location_address) if len(t) > 3]
        hits = sum(1 for t in addr_tokens if t in text)
        if addr_tokens and hits < max(1, len(addr_tokens) // 2):
            issues.append(ValidationIssue(
                "missing_location",
                "Supplied address does not appear on the page",
                brief.location_address,
            ))

    if brief.operating_hours:
        # Match on the TIMES, not the surrounding words: "Cawangan Jalan Ipoh
        # 6:30-15:00" shares "jalan"/"ipoh" with the address, so a word-level
        # check passed even when every opening time had been dropped.
        times = _TIME_RE.findall(brief.operating_hours)
        if times:
            present = sum(1 for t in times if _norm(t).replace(" ", "") in
                          re.sub(r"\s+", "", text))
            missing = len(times) - present
            if present < max(1, len(times) // 2):
                issues.append(ValidationIssue(
                    "missing_operating_hours",
                    "Supplied operating hours do not appear on the page",
                    f"{missing} of {len(times)} time(s) missing: {brief.operating_hours}",
                ))
        else:
            hour_tokens = [t for t in _tokens(brief.operating_hours) if len(t) > 2]
            if hour_tokens and not any(t in text for t in hour_tokens):
                issues.append(ValidationIssue(
                    "missing_operating_hours",
                    "Supplied operating hours do not appear on the page",
                    brief.operating_hours,
                ))
    return issues


def _check_empty_containers(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """5. Empty containers — WARNING."""
    issues: List[ValidationIssue] = []
    body = _strip_scripts(html or "")

    empty_imgs = len(re.findall(r"<img\b(?![^>]*\bsrc\s*=\s*[\"'][^\"'\s]+)[^>]*>", body, re.IGNORECASE))
    if empty_imgs:
        issues.append(ValidationIssue(
            "empty_image", f"{empty_imgs} <img> tag(s) with no usable src", ""
        ))

    if re.search(r"url\(\s*[\"']?\s*[\"']?\s*\)", body, re.IGNORECASE):
        issues.append(ValidationIssue(
            "empty_background_url", "A CSS background url() is empty", ""
        ))

    # Injection slots that render as a blank box when the widget never loads.
    for slot in re.finditer(
        r"<(\w+)[^>]*id=[\"']([\w-]*slot[\w-]*)[\"'][^>]*>(.*?)</\1>",
        body, re.IGNORECASE | re.DOTALL,
    ):
        if not visible_text(slot.group(3)):
            issues.append(ValidationIssue(
                "empty_injection_slot",
                "Injection slot has no fallback content",
                f"#{slot.group(2)}",
            ))
    return issues


def _check_metadata(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """6. Metadata — WARNING. Malaysian SMEs share via WhatsApp; without OG
    tags the link previews as a bare URL."""
    issues: List[ValidationIssue] = []
    head = html or ""

    title = re.search(r"<title\b[^>]*>(.*?)</title>", head, re.IGNORECASE | re.DOTALL)
    if not title or not title.group(1).strip():
        issues.append(ValidationIssue("missing_title", "Page has no <title>", ""))

    desc = re.search(
        r"<meta\b[^>]*name=[\"']description[\"'][^>]*content=[\"']([^\"']*)[\"']",
        head, re.IGNORECASE,
    )
    if not desc or not desc.group(1).strip():
        issues.append(ValidationIssue("missing_meta_description", "No meta description", ""))
    elif len(desc.group(1).strip()) > 160:
        issues.append(ValidationIssue(
            "long_meta_description",
            "Meta description exceeds 160 characters",
            f"{len(desc.group(1).strip())} chars",
        ))

    for prop in ("og:title", "og:description", "og:image", "og:url"):
        if not re.search(
            rf"<meta\b[^>]*(?:property|name)=[\"']{re.escape(prop)}[\"']",
            head, re.IGNORECASE,
        ):
            issues.append(ValidationIssue("missing_og_tag", f"Missing {prop}", prop))

    ld = re.findall(
        r"<script\b[^>]*type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        head, re.IGNORECASE | re.DOTALL,
    )
    if not ld:
        issues.append(ValidationIssue("missing_json_ld", "No JSON-LD structured data", ""))
    else:
        for block in ld:
            try:
                json.loads(block.strip())
            except (ValueError, TypeError):
                issues.append(ValidationIssue(
                    "invalid_json_ld", "JSON-LD block is not parseable", block.strip()[:80]
                ))
                break
    return issues


def _check_language_consistency(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """7. Language consistency — WARNING."""
    issues: List[ValidationIssue] = []
    lang_attr = re.search(r"<html\b[^>]*\blang=[\"']([^\"']+)[\"']", html or "", re.IGNORECASE)
    lang = (lang_attr.group(1) if lang_attr else brief.language or "ms").lower()
    text = _norm(visible_text(html))

    if lang.startswith("ms"):
        found = sorted({s for s in _EN_CTA_STRINGS if s in text})
        if found:
            issues.append(ValidationIssue(
                "mixed_language_cta",
                "English CTA text on a Bahasa Malaysia page",
                ", ".join(found[:5]),
            ))
    elif lang.startswith("en"):
        found = sorted({s for s in _MS_CTA_STRINGS if s in text})
        if found:
            issues.append(ValidationIssue(
                "mixed_language_cta",
                "Bahasa Malaysia CTA text on an English page",
                ", ".join(found[:5]),
            ))
    return issues


#: Quantified trust claims the generator invents to fill fixed-slot layouts.
#: Each pattern captures the number so it can be checked against the brief.
_INVENTED_METRIC_PATTERNS = (
    # No trailing lookahead here: an adjacent stat cell ("15+ Tahun 1000+
    # Pelanggan") made a (?!\s*\d) guard reject the very case it must catch.
    ("years_in_business",
     re.compile(r"\b(\d{1,3})\s*\+\s*(?:tahun|years?)\b"
                r"|\b(\d{1,3})\s+(?:tahun|years?)\s+(?:pengalaman|experience|beroperasi)\b",
                re.IGNORECASE)),
    ("customer_count",
     re.compile(r"\b(\d[\d,\.]{1,9})\s*\+?\s*(?:pelanggan|customers?|clients?|"
                r"pesanan|orders?|jualan)\b", re.IGNORECASE)),
    ("rating",
     re.compile(r"\b([0-5][.,]\d)\s*(?:★|\/\s*5|bintang|stars?|rating)\b", re.IGNORECASE)),
    ("review_count",
     re.compile(r"\b(\d[\d,\.]{1,9})\s*\+?\s*(?:ulasan|reviews?|testimoni)\b", re.IGNORECASE)),
)


def _check_invented_metrics(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """Quantified claims not present in the brief — WARNING.

    The generator pads 3-up stat rows with numbers it made up ("15+ Tahun" on
    a business that never stated a founding year). These are trust claims a
    customer will read as fact.

    WARNING rather than ERROR on purpose: a number can legitimately reach the
    page through a supplied menu item or address, and the brief this runs
    against at publish time is weak. It flags for review without blocking a
    merchant whose data genuinely contains the figure.
    """
    issues: List[ValidationIssue] = []
    text = visible_text(html)
    source = " ".join(filter(None, [
        brief.description or "",
        brief.business_name or "",
        brief.operating_hours or "",
        brief.location_address or "",
        " ".join(f"{i.get('name','')} {i.get('price','')}" for i in (brief.menu_items or [])),
    ]))
    source_numbers = set(re.findall(r"\d[\d,\.]*", source))

    for code, pattern in _INVENTED_METRIC_PATTERNS:
        for match in pattern.finditer(text):
            # Patterns may have alternate capture groups; take whichever fired.
            number = next((g for g in match.groups() if g), "")
            if not number or number in source_numbers:
                continue
            issues.append(ValidationIssue(
                "invented_metric",
                f"Quantified claim ({code.replace('_', ' ')}) not present in the brief",
                match.group(0).strip(),
            ))
    return issues


def _check_price_format(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """Round 2 (§B6): ``RM25.oo`` — a price whose decimals are not digits.
    ERROR: the build fails rather than publish a typo as a price."""
    from app.services.data_consistency import find_bad_prices
    bad = find_bad_prices(visible_text(html))
    if not bad:
        return []
    return [ValidationIssue("bad_price_format", "Price with non-numeric decimals", ", ".join(sorted(set(bad))[:5]))]


def _check_sanitizer_trace(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """8. Sanitizer trace — ERROR on bare deletion.

    Stripping an unverified halal/certification claim is correct; deleting it
    and leaving nothing is not. For a Malay F&B site that trust signal is the
    highest-value element on the page, so a removal must always leave
    approved wording behind.
    """
    issues: List[ValidationIssue] = []
    for removal in (brief.sanitizer_removals or []):
        if not (removal.substitution or "").strip():
            issues.append(ValidationIssue(
                "sanitizer_bare_deletion",
                "Sanitizer removed a claim without substituting approved wording",
                removal.claim,
            ))
    return issues


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _check_generic_business_name(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """9. Generic business name — ERROR.

    A page that calls itself "Kedai" is a page that never learned the
    merchant's name. The word reaches <h1>, <title>, og:title, the JSON-LD
    node and the footer copyright at once, and the structured-data copy is
    the one Google reads — so this blocks rather than warns.

    Checked on the RENDERED page, not the brief, because the two failure
    modes are different: the pipeline passing a placeholder through, and the
    model inventing "Kedai Kami" on its own when the name it was handed did
    not fit its layout. Both land here.
    """
    from app.services.business_identity import is_generic_business_name

    issues: List[ValidationIssue] = []
    seen: set = set()

    def _flag(where: str, value: str) -> None:
        text = re.sub(r"\s+", " ", (value or "")).strip()
        if not text or text.lower() in seen:
            return
        seen.add(text.lower())
        if is_generic_business_name(text):
            issues.append(ValidationIssue(
                "generic_business_name",
                "Page identifies the business by a generic word, not a name",
                f"{where}: {text!r}",
            ))

    h1 = re.search(r"<h1\b[^>]*>(.*?)</h1>", _strip_scripts(html or ""), re.IGNORECASE | re.DOTALL)
    if h1:
        _flag("h1", _TAG_RE.sub(" ", h1.group(1)))

    title = re.search(r"<title\b[^>]*>(.*?)</title>", html or "", re.IGNORECASE | re.DOTALL)
    if title:
        # "Kedai — Restoran Mamak" : only the identity half is the name.
        _flag("title", re.split(r"[|\u2014\u2013-]", title.group(1))[0])

    og = re.search(
        r'<meta\b[^>]*property=["\']og:title["\'][^>]*content=["\']([^"\']*)',
        html or "", re.IGNORECASE,
    )
    if og:
        _flag("og:title", og.group(1))

    for block in re.findall(
        r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html or "", re.IGNORECASE | re.DOTALL,
    ):
        try:
            node = json.loads(block.strip())
        except Exception:
            continue
        for candidate in (node if isinstance(node, list) else [node]):
            if isinstance(candidate, dict) and candidate.get("name"):
                _flag("json-ld name", str(candidate["name"]))

    return issues


def _check_color_mode(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """10. Colour mode ignored — ERROR.

    "Gelap" is a choice the merchant made on a toggle, not a hint. A page
    that answers it with a cream background is wrong in the one way the
    merchant is guaranteed to notice, so it blocks and earns a repair
    attempt. services/color_mode_guard.py repaints deterministically if the
    repair does not take.

    Silent when the brief states no preference, or when the page declares no
    background at all (nothing to contradict).
    """
    if brief.color_mode not in ("light", "dark"):
        return []
    from app.services.color_mode_guard import detect_color_mode, page_background

    detected = detect_color_mode(html)
    if not detected or detected == brief.color_mode:
        return []
    return [ValidationIssue(
        "color_mode_mismatch",
        f"Merchant chose {brief.color_mode} mode but the page renders {detected}",
        f"page background {page_background(html) or 'unknown'}",
    )]


def _check_contrast(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """11. Unreadable palette pairings — WARNING.

    Reported, not blocked: contrast_guard repairs what it can repair safely,
    and a pairing it cannot repair (the same accent readable on one of the
    page's own backgrounds and not on another) is a design judgement, not a
    broken page. Surfacing it is what turns "the labels look faded" into a
    number somebody can act on.
    """
    from app.services.contrast_guard import audit_contrast

    return [
        ValidationIssue(
            "low_contrast",
            f"{issue.role} is below WCAG AA",
            str(issue),
        )
        for issue in audit_contrast(html)
    ]


def _check_dead_links(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """12. Controls that lead nowhere — WARNING.

    link_guard removes these during injection, so anything still here is
    either a path that skipped injection or a case the sweep does not cover.
    Reported so that gap is visible rather than assumed closed.
    """
    from app.services.link_guard import document_anchor_ids

    anchor_ids = document_anchor_ids(html or "")
    dead: List[str] = []
    for attrs in re.findall(r"<a\b([^>]*)>", _strip_scripts(html or ""), re.IGNORECASE):
        match = re.search(r"""href\s*=\s*(["\'])(.*?)\1""", attrs, re.IGNORECASE | re.DOTALL)
        href = (match.group(2) if match else "").strip()
        if not href or href in ("#", "#!") or href.lower().startswith("javascript:"):
            dead.append(href or "(no href)")
        elif href.startswith("#") and len(href) > 1 and href[1:] not in anchor_ids:
            dead.append(href)
    if not dead:
        return []
    return [ValidationIssue(
        "dead_link",
        f"{len(dead)} link(s) lead nowhere",
        ", ".join(sorted(set(dead))[:8]),
    )]


def _check_address_locality(html: str, brief: GenerationBrief) -> List[ValidationIssue]:
    """13. The address names a different town than the story — WARNING.

    bji.binaapp.my: the brief said Seksyen 9, Shah Alam; the address field
    carried Kota Damansara (nothing in the pipeline pre-fills it — the
    evidence points at browser autofill on the form). Both went out on the
    same page: hero copy and meta description in one town, contact block,
    map and footer in another. For a walk-in business that is worse than a
    broken video. The two inputs are compared here, before either reaches
    a customer; the create page shows the same hint before Generate.
    """
    from app.services.business_identity import localities_in

    story = localities_in(brief.description)
    address = localities_in(brief.location_address or "")
    if not story or not address or story & address:
        return []
    return [ValidationIssue(
        "address_locality_conflict",
        "The address names a different locality than the business story",
        f"story: {', '.join(sorted(story))} / address: {', '.join(sorted(address))}",
    )]


_ERROR_CHECKS = (
    _check_price_format,
    _check_placeholder_contacts,
    _check_derived_item_names,
    _check_price_integrity,
    _check_item_integrity,
    _check_placeholder_echo,
    _check_inline_script_syntax,
    _check_required_fields,
    _check_sanitizer_trace,
    _check_generic_business_name,
    _check_color_mode,
)
_WARNING_CHECKS = (
    _check_empty_containers,
    _check_metadata,
    _check_language_consistency,
    _check_invented_metrics,
    _check_contrast,
    _check_dead_links,
    _check_address_locality,
)


# ---------------------------------------------------------------------------
# Feature contract — checked AFTER widget injection, not with the rest
# ---------------------------------------------------------------------------

#: What each merchant-facing toggle must put on the page, and how to see it.
#: The test is deliberately structural and forgiving about HOW a feature is
#: rendered: the contract is "the merchant switched this on, so something
#: that does this job exists", not "it looks the way we expect".
FEATURE_MARKERS: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    "contact_form": (
        "Borang Tempahan",
        ("<form", "<input", "binaapp-contact-slot"),
    ),
    "whatsapp": (
        "WhatsApp",
        ("wa.me/", "api.whatsapp.com"),
    ),
    "maps": (
        "Google Map",
        ("google.com/maps", "maps.google", "<iframe"),
    ),
    "social": (
        "Social Media",
        ("instagram.com", "facebook.com", "tiktok.com", "twitter.com", "x.com/"),
    ),
    "delivery_system": (
        "Sistem Penghantaran",
        ("binaapp-order", "delivery-system", "DELIVERY_WHATSAPP", "binaapp-cart"),
    ),
    "qr_payment": (
        "QR payment",
        # The ordering system's own markers, not "an image exists": a page
        # with any picture on it would satisfy that and the check would
        # pass forever without ever seeing a checkout.
        ("PAYMENT_QR_URL", "qr-payment-display", "selectPaymentMethod"),
    ),
}


def check_feature_markup(html: str, enabled: Dict[str, bool]) -> List[ValidationIssue]:
    """Every feature the merchant switched on has to RENDER something.

    Run after widget injection — most of these features are not written by
    the model at all, they are injected afterwards, so running this with the
    rest of the validator would fail on a page that is about to be correct.

    Borang Tempahan shipped a page with no form, no inputs and no slot, and
    QR payment shipped with no checkout. Both were toggles the merchant
    turned on and neither left a trace anywhere — not in the page, not in a
    log, not on the job row. Whatever the cause in any one run (a flag that
    did not arrive, an injector that skipped, a model that ignored its
    slot), the merchant should never be the first to notice.

    Only features that are ON are checked: a feature that is off and absent
    is the correct outcome, and this says nothing about it.
    """
    issues: List[ValidationIssue] = []
    lowered = (html or "").lower()
    for key, on in (enabled or {}).items():
        if not on:
            continue
        marker = FEATURE_MARKERS.get(key)
        if not marker:
            continue
        label, needles = marker
        if any(n.lower() in lowered for n in needles):
            continue
        issues.append(ValidationIssue(
            "feature_rendered_nothing",
            f"{label} is switched on but nothing on the page provides it",
            f"{key}: looked for {', '.join(needles)}",
        ))
    return issues


def validate_generated_site(html: str, brief: GenerationBrief) -> ValidationResult:
    """Validate generated HTML against the merchant's own brief.

    Pure function — no I/O, no globals, no mutation of its arguments.

    An individual check that raises is downgraded to a warning rather than
    taking the generation down: a bug in the validator must never become an
    outage, and a check that cannot run is a check that found nothing.
    """
    result = ValidationResult(model=brief.model or "")

    if not (html or "").strip():
        result.errors.append(ValidationIssue("empty_html", "Generated HTML is empty", ""))
        return result

    for check in _ERROR_CHECKS:
        try:
            result.errors.extend(check(html, brief))
        except Exception as err:  # pragma: no cover - defensive
            result.warnings.append(ValidationIssue(
                "check_failed", f"Validator check {check.__name__} failed", str(err)
            ))
    for check in _WARNING_CHECKS:
        try:
            result.warnings.extend(check(html, brief))
        except Exception as err:  # pragma: no cover - defensive
            result.warnings.append(ValidationIssue(
                "check_failed", f"Validator check {check.__name__} failed", str(err)
            ))
    return result


#: Error codes safe to enforce when only a WEAK brief is available.
#:
#: The validator's power scales with how much ground truth it is given. At
#: generation time we have the full request (menu items, prices, phone,
#: address) and every check is meaningful. At publish time the payload is
#: arbitrary — possibly hand-edited — HTML plus a project name, so checks
#: like "business name must appear" or "must have a contact method" would
#: block legitimate pages (a logo image instead of text, a renamed site).
#:
#: These codes need no merchant data to be certain: the page itself contains
#: something demonstrably fake.
PUBLISH_ENFORCED_CODES = frozenset({
    "placeholder_echo",
    "placeholder_whatsapp",
    "placeholder_phone",
    "empty_whatsapp_link",
    "fabricated_item_name",
    "section_label_in_item_name",
})


def blocking_errors(result: ValidationResult, enforced: Optional[frozenset] = None) -> List[ValidationIssue]:
    """Errors that should block, filtered to `enforced` codes.

    Pass PUBLISH_ENFORCED_CODES on the publish path; omit `enforced` at
    generation time, where the full brief makes every check trustworthy.
    """
    if enforced is None:
        return list(result.errors)
    return [e for e in result.errors if e.code in enforced]


def brief_from_request(
    request: Any,
    sanitizer_removals: Optional[Iterable[Any]] = None,
    model: str = "",
    operating_hours: Optional[str] = None,
) -> GenerationBrief:
    """Build a GenerationBrief from a WebsiteGenerationRequest.

    Tolerant by design: accepts anything with the expected attributes, and
    normalises MenuItemInput models or plain dicts. Never raises — a brief
    that cannot be built fully still validates what it can.
    """
    def _attr(name, default=None):
        return getattr(request, name, default)

    items: List[Dict[str, str]] = []
    for raw in (_attr("menu_items") or []):
        try:
            if hasattr(raw, "model_dump"):
                d = raw.model_dump()
            elif hasattr(raw, "dict"):
                d = raw.dict()
            elif isinstance(raw, dict):
                d = raw
            elif isinstance(raw, str):
                d = {"name": raw}
            else:
                continue
            name = str(d.get("name") or "").strip()
            if not name:
                continue
            items.append({
                "name": name,
                "price": str(d.get("price") or "").strip(),
                "category": str(d.get("category") or "").strip(),
            })
        except Exception:
            continue

    removals: List[SanitizerRemoval] = []
    for raw in (sanitizer_removals or []):
        if isinstance(raw, SanitizerRemoval):
            removals.append(raw)
        elif isinstance(raw, dict):
            removals.append(SanitizerRemoval(
                claim=str(raw.get("claim", "")),
                substitution=str(raw.get("substitution", "")),
            ))
        elif isinstance(raw, str):
            # Legacy trace format: a bare claim string means bare deletion.
            removals.append(SanitizerRemoval(claim=raw, substitution=""))

    language = _attr("language", "ms")
    language = getattr(language, "value", language) or "ms"

    color_mode = str(_attr("color_mode", "") or "").lower().strip()
    if color_mode not in ("light", "dark"):
        color_mode = ""

    return GenerationBrief(
        business_name=str(_attr("business_name", "") or ""),
        description=str(_attr("description", "") or ""),
        language=str(language),
        color_mode=color_mode,
        whatsapp_number=_attr("whatsapp_number"),
        location_address=_attr("location_address"),
        operating_hours=operating_hours,
        menu_items=items,
        sanitizer_removals=removals,
        model=model,
    )
