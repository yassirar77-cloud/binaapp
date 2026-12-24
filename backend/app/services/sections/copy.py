"""The copy the AI writes for a composed page — and nothing else.

A small JSON object with hard length caps. Every field is plain text:
tags are stripped, whitespace collapsed, over-long values cut at a word.
Anything that looks invented (an RM amount or a phone number the brief
does not contain, a placeholder token) drops the field back to the
deterministic fallback, which is built from the merchant's own words.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.services.sections.spec import SiteSpec

LIMITS = {
    "kicker": 32,
    "headline": 64,
    "subheadline": 150,
    "menu_lead": 120,
    "about_title": 44,
    "about_paragraph": 340,
    "tagline": 90,
    "contact_lead": 120,
}
MAX_ABOUT_PARAGRAPHS = 3
#: A heading is never cut with "…": one that runs a little over its limit
#: is kept whole (the layout wraps it), one that runs far over is replaced
#: by the fallback heading.
TITLE_FIELDS = ("headline", "about_title")
TITLE_OVERRUN = 1.3

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_PLACEHOLDER_RE = re.compile(r"\{\{|\}\}|\[(?:ISI|INSERT|YOUR|NAMA)|lorem ipsum|contoh:", re.IGNORECASE)
_AMOUNT_RE = re.compile(r"RM\s?\d[\d,]*(?:\.\d{1,2})?", re.IGNORECASE)
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?6?0)?1\d[\s-]?\d{3,4}[\s-]?\d{4}(?!\d)")
_YEAR_RE = re.compile(r"\b(?:sejak|since|est\.?|established)\s*(?:tahun\s*)?(19|20)\d{2}\b", re.IGNORECASE)
_RATING_RE = re.compile(r"\b\d(?:[.,]\d)?\s*/\s*5\b|\b\d{2,}\s*%|\b\d[\d,]*\+?\s*(?:pelanggan|customers|reviews|ulasan)", re.IGNORECASE)


#: Claims a copywriter likes to add and a merchant then has to answer for.
#: Each is (label, what the copy says, what the brief must say for it to
#: stand; None = the same pattern). Kopi Senja (Dec 2026): the brief said
#: "dibancuh segar setiap hari"; the page said "dengan tangan sendiri" and
#: offered "Tempah meja", neither of which the merchant wrote.
_I = re.IGNORECASE
_CLAIM_GROUPS = (
    ("handmade", re.compile(
        r"\btangan\s+sendiri\b|\bbuatan\s+(?:tangan|sendiri)\b|\bhand[\s-]?(?:made|crafted|brewed|pulled|rolled)\b|\bhome[\s-]?made\b", _I), None),
    ("family recipe", re.compile(
        r"\bresipi\s+(?:turun[\s-]temurun|keluarga|warisan|rahsia|nenek|arwah|asli)\b|\bturun[\s-]temurun\b"
        r"|\b(?:family|secret|heirloom)\s+recipe\b|\bfor\s+generations\b", _I),
        re.compile(r"\bresipi\b|\bturun[\s-]temurun\b|\bwarisan\b|\brecipe\b|\bgenerations?\b", _I)),
    ("origin story", re.compile(
        r"\bbermula\s+(?:sebagai|dari|daripada|pada|di)\b|\bditubuhkan\b|\bdiasaskan\b"
        r"|\bstarted\s+(?:as|in|from|out)\b|\bbegan\s+(?:as|in)\b|\bfounded\b", _I),
        re.compile(r"\bbermula\b|\bmula\b|\bditubuhkan\b|\bdiasaskan\b|\bsejak\b|\bdibuka\b|\bstarted\b|\bbegan\b|\bfounded\b|\bsince\b|\bopened\b", _I)),
    ("table booking", re.compile(
        r"\btempah(?:an)?\s+meja\b|\bbook(?:ing)?\s+a\s+table\b|\btable\s+(?:booking|reservation)s?\b|\breserv(?:e|ation)s?\b|\breservasi\b", _I), None),
    ("delivery", re.compile(
        r"\bpenghantaran\b|\bdelivery\b|\bhantar\s+(?:ke|terus|sampai)\b|\bCOD\b", _I),
        re.compile(r"\bpenghantaran\b|\bdelivery\b|\bhantar\b|\bCOD\b|\bpos\b|\brider\b", _I)),
    ("halal claim", re.compile(r"\bhalal\b|\bJAKIM\b", _I), None),
    ("award or fame", re.compile(
        r"\banugerah\b|\baward(?:s|[\s-]winning)?\b|\bpemenang\b|\bjuara\b|\bviral\b|\bterkenal\b|\bfamous\b", _I), None),
    ("ingredient claim", re.compile(
        r"\borgani[kc]\b|\btanpa\s+(?:pengawet|MSG|pewarna)\b|\bno\s+(?:preservatives?|MSG)\b|\bdiimport\b|\bimported\b", _I), None),
    ("cooking method", re.compile(r"\barang\b|\bcharcoal\b|\bkayu\s+api\b|\bwood[\s-]?fired\b", _I), None),
)


@dataclass
class Copy:
    kicker: str = ""
    headline: str = ""
    subheadline: str = ""
    menu_lead: str = ""
    about_title: str = ""
    about_paragraphs: List[str] = field(default_factory=list)
    tagline: str = ""
    contact_lead: str = ""
    source: str = "ai"          # ai | fallback | mixed
    rejected: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "kicker": self.kicker, "headline": self.headline, "subheadline": self.subheadline,
            "menu_lead": self.menu_lead, "about_title": self.about_title,
            "about_paragraphs": list(self.about_paragraphs), "tagline": self.tagline,
            "contact_lead": self.contact_lead, "source": self.source, "rejected": list(self.rejected),
        }


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------

def clean_text(value: Any, limit: int) -> str:
    text = _WS_RE.sub(" ", _TAG_RE.sub(" ", str(value if value is not None else ""))).strip()
    text = text.strip("\"'“”‘’ ")
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut[limit // 2:]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:-–—") + "…"


_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")
_DANGLING_RE = re.compile(r"\s+(?:and|or|with|at|in|the|of|for|dan|atau|dengan|di|yang|untuk|serta|&)$", re.I)


def fit_sentence(value: Any, limit: int) -> str:
    """One finished line of at most ``limit`` characters (the footer line).

    A sentence cut mid-thought with "…" reads as a mistake in a footer
    ("...same-day screen and…"). So: the whole text when it fits, else its
    leading sentences that fit, else its first clause closed with a full
    stop. Only a line with no usable boundary is cut with "…".
    """
    text = clean_text(value, 10_000)
    if len(text) <= limit:
        return text
    kept = ""
    for sentence in _SENTENCE_END_RE.split(text):
        candidate = f"{kept} {sentence}".strip()
        if len(candidate) > limit:
            break
        kept = candidate
    if kept:
        return kept
    cut = text[:limit]
    comma = max(cut.rfind(","), cut.rfind(";"), cut.rfind(" – "), cut.rfind(" — "))
    if comma >= limit * 2 // 5:
        clause = _DANGLING_RE.sub("", cut[:comma].rstrip(" ,;:-–—")).rstrip(" ,;:-–—")
        if clause:
            return clause + "."
    return clean_text(text, limit)


_SEGMENT_RE = re.compile(r"\s+[·•|/–—-]\s+")


def fit_label(value: Any, limit: int) -> str:
    """A short label (the hero kicker) cut to ``limit`` at a natural
    boundary, never with "…": agp shipped "AYAM GEPUK · KOTA BAYU EMAS…".
    Trailing comma detail goes first ("Kota Bayu Emas, Klang" → "Kota Bayu
    Emas"), then whole trailing segments ("Ayam Gepuk · Kota Bayu Emas" →
    "Ayam Gepuk"), then whole words."""
    text = _WS_RE.sub(" ", _TAG_RE.sub(" ", str(value if value is not None else ""))).strip()
    text = text.strip("\"'“”‘’ ").rstrip("…").rstrip(". ").strip()
    if len(text) <= limit:
        return text
    parts = _SEGMENT_RE.split(text)
    seps = _SEGMENT_RE.findall(text)
    while parts:
        last = parts[-1]
        while "," in last:
            last = last[: last.rfind(",")].strip()
            joined = "".join(a + b for a, b in zip(parts[:-1], seps)) + last
            if last and len(joined) <= limit:
                return joined
        if len(parts) == 1:
            break
        parts, seps = parts[:-1], seps[:-1]
        joined = "".join(a + b for a, b in zip(parts[:-1], seps)) + parts[-1]
        if len(joined) <= limit:
            return joined
    words = (parts[0] if parts else text).split()
    out = ""
    for w in words:
        if len(f"{out} {w}".strip()) > limit:
            break
        out = f"{out} {w}".strip()
    return out.rstrip(" ,;:-–—·")


def _sentences(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", str(text or ""))
    return [p.strip() for p in parts if p and p.strip()]


def suspicious(text: str, spec: SiteSpec) -> Optional[str]:
    """Why ``text`` may not be shown: a placeholder, or a fact (price,
    phone, founding year, rating) the merchant never gave."""
    if not text:
        return None
    if _PLACEHOLDER_RE.search(text):
        return "placeholder"
    source = f"{spec.description}\n{' '.join(it.price for it in spec.items)}"
    for m in _AMOUNT_RE.finditer(text):
        amount = re.sub(r"[^\d.]", "", m.group(0))
        if amount and amount not in re.sub(r"[^\d.\s]", " ", source):
            return f"amount {m.group(0)}"
    for m in _PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))[-9:]
        if digits not in re.sub(r"\D", "", source + spec.wa_digits):
            return "phone"
    if _YEAR_RE.search(text) and not _YEAR_RE.search(spec.description):
        return "year"
    if _RATING_RE.search(text) and not _RATING_RE.search(spec.description):
        return "rating"
    return None


_WHATSAPP_RE = re.compile(r"\bwhats\s*app\b|\bwasap\b|\bwassap\b", re.IGNORECASE)
_CALL_RE = re.compile(
    r"\b(?:telefon|call us|give us a call|phone us|ring us|hubungi kami di talian|buat panggilan)\b", re.IGNORECASE)


_EMAIL_WORD_RE = re.compile(r"\be[\s-]?mail(?:s|ed|ing)?\b|\be[\s-]?mel\b|\bemel\b", re.IGNORECASE)
_GALLERY_WORD_RE = re.compile(r"\bportfolio\b|\bgaleri\b|\bgallery\b", re.IGNORECASE)
_MAP_WORD_RE = re.compile(r"\bpeta\b|\bgoogle\s+maps?\b|\bmaps?\b|\bwaze\b", re.IGNORECASE)


def _without_names(text: str, spec: SiteSpec) -> str:
    """``text`` with the business's own name and item names taken out:
    "Galeri Seni Aina" is a name, not a promise of a gallery."""
    names = sorted({n.strip() for n in [spec.business_name, *(it.name for it in spec.items)] if n and len(n.strip()) >= 3}, key=len, reverse=True)
    for name in names:
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    return text


def missing_channel(text: str, spec: SiteSpec) -> Optional[str]:
    """Why ``text`` may not be shown: it sends the reader to something
    this page does not have. WhatsApp or a phone call with no number, an
    email with no address, a portfolio or gallery with no gallery section,
    a map with no map (Weezee: "Browse my portfolio", "book by email")."""
    if not text:
        return None
    scan = _without_names(text, spec)
    if not spec.wa_digits:
        if _WHATSAPP_RE.search(scan):
            return "whatsapp without a number"
        if _CALL_RE.search(scan):
            return "phone call without a number"
    if not spec.email and _EMAIL_WORD_RE.search(scan):
        return "email without an address"
    if not spec.gallery and _GALLERY_WORD_RE.search(scan):
        return "portfolio or gallery without a gallery section"
    if not (spec.include_maps and spec.address) and _MAP_WORD_RE.search(scan):
        return "map without a map"
    return None


def contact_lead_for(spec: SiteSpec) -> str:
    """The line above the contact buttons, for the channels this page has."""
    en = spec.lang == "en"
    if spec.wa_digits:
        return "Message or call us, we reply fast." if en else "Hantar mesej atau telefon, kami balas segera."
    if spec.email:
        return "Send us an email, we reply fast." if en else "Hantar e-mel kepada kami, kami balas segera."
    return ("Send us a message with the chat button on this page." if en
            else "Hantar mesej melalui butang chat di halaman ini.")


def unsupported_claim(text: str, spec: SiteSpec) -> Optional[str]:
    """The first claim in ``text`` (see ``_CLAIM_GROUPS``) that the merchant's
    brief, item names and item descriptions do not back up, else None."""
    if not text:
        return None
    source = "\n".join(
        [spec.description or ""] + [f"{it.name} {getattr(it, 'description', '') or ''}" for it in spec.items]
    )
    for label, claim_re, ground_re in _CLAIM_GROUPS:
        if not claim_re.search(text):
            continue
        if label == "delivery" and getattr(spec, "delivery_available", False):
            continue
        if not (ground_re or claim_re).search(source):
            return label
    return None


def drop_unsupported_sentences(text: str, spec: SiteSpec) -> Tuple[str, List[str]]:
    """``text`` without the sentences that make an unsupported claim, and
    the labels of what was dropped. The rest of the paragraph is kept."""
    kept, dropped = [], []
    for sentence in _sentences(text):
        why = unsupported_claim(sentence, spec) or missing_channel(sentence, spec)
        if why:
            dropped.append(why)
        else:
            kept.append(sentence)
    return " ".join(kept), dropped


# ---------------------------------------------------------------------------
# Fallback copy (no model)
# ---------------------------------------------------------------------------

_VERTICAL_WORD = {
    "ms": {"food": "Restoran", "bakery": "Bakeri", "clothing": "Butik", "salon": "Salun", "services": "Perkhidmatan", "general": "Kedai"},
    "en": {"food": "Restaurant", "bakery": "Bakery", "clothing": "Boutique", "salon": "Salon", "services": "Services", "general": "Shop"},
}


_FACT_SENTENCE_RE = re.compile(
    r"\blevel\s*\d|\brefill\b|\bcaj\b|\bcharge\b|\bcoming\s+soon\b|\bakan\s+datang\b|\+\s*RM|\bRM\s?\d",
    re.IGNORECASE,
)


def fallback_copy(spec: SiteSpec) -> Copy:
    lang = spec.lang
    # The merchant's own sentences, less the ones that send a reader to
    # something this page does not have (their story said "browse my
    # portfolio and book by email"; the page had neither).
    sents = [s for s in _sentences(spec.description) if not missing_channel(s, spec)]
    # Facts the sections already render (levels, refill, charges, coming
    # soon, prices) are not repeated in the about text.
    about_sents = [s for s in sents if not _FACT_SENTENCE_RE.search(s)] or sents
    sub = clean_text(sents[0], LIMITS["subheadline"]) if sents else ""
    if not sub and spec.wa_digits:
        sub = ("Order on WhatsApp, we reply fast." if spec.is_food else "Message us on WhatsApp.") if lang == "en" else (
            "Pesan terus di WhatsApp, kami balas segera." if spec.is_food else "Hubungi kami di WhatsApp."
        )
    if not sub:
        sub = contact_lead_for(spec)
    paragraphs: List[str] = []
    buf = ""
    for s in about_sents[1:] if len(about_sents) > 1 else about_sents:
        if len(buf) + len(s) + 1 > LIMITS["about_paragraph"]:
            if buf:
                paragraphs.append(buf)
            buf = s
        else:
            buf = f"{buf} {s}".strip()
        if len(paragraphs) >= MAX_ABOUT_PARAGRAPHS:
            break
    if buf and len(paragraphs) < MAX_ABOUT_PARAGRAPHS:
        paragraphs.append(buf)
    paragraphs = [clean_text(p, LIMITS["about_paragraph"]) for p in paragraphs][:MAX_ABOUT_PARAGRAPHS]
    if not paragraphs:
        paragraphs = [sub]
    town = ""
    if spec.address:
        m = re.search(r"\b\d{5}\s+([A-Za-z][A-Za-z .]{2,30}?)(?:,|$)", spec.address)
        town = m.group(1).strip() if m else ""
    kicker = _VERTICAL_WORD[lang].get(spec.vertical, _VERTICAL_WORD[lang]["general"]) + (f" · {town}" if town else "")
    return Copy(
        kicker=fit_label(kicker, LIMITS["kicker"]),
        headline=clean_text(spec.business_name, LIMITS["headline"]),
        subheadline=sub,
        menu_lead=(
            (("Prices as listed, order straight on WhatsApp." if lang == "en" else "Harga seperti tertera, pesan terus di WhatsApp.")
             if spec.wa_digits else ("Prices as listed." if lang == "en" else "Harga seperti tertera."))
            if spec.is_food else ""
        ),
        about_title=("About us" if lang == "en" else "Tentang Kami"),
        about_paragraphs=paragraphs,
        tagline=fit_sentence(sub, LIMITS["tagline"]),
        contact_lead=contact_lead_for(spec),
        source="fallback",
    )


# ---------------------------------------------------------------------------
# Prompt + parse
# ---------------------------------------------------------------------------

COPY_SYSTEM_PROMPT = (
    "You are a senior copywriter for Malaysian small-business websites. Write short, warm, specific copy "
    "in the requested language: every line should be something only THIS business could say. "
    "Use ONLY facts in the brief: never invent prices, phone numbers, years, "
    "ratings, awards or claims. The merchant answers to customers for every word: if the brief does not say "
    "it, the page must not say it. No emojis, no hashtags, no HTML. Respond with ONLY a JSON object."
)

#: What separates written copy from filled-in copy. Part of the prompt.
COPY_CRAFT_RULES = (
    "CRAFT RULES:\n"
    "- The headline is a promise, not a label: say what a customer gets here, using the brief's own details "
    "(the dish, the craft, the place, who it is for). The business name already sits in the navigation bar "
    "right above it, so a headline that is only the name wastes the most valuable line on the page.\n"
    "- No filler openers or empty superlatives: no \"Selamat datang\", \"Welcome to\", \"terbaik\", \"No. 1\", "
    "\"berkualiti tinggi\", \"pilihan utama\", unless the brief itself says so.\n"
    "- Each field says something the others do not. Never reuse a sentence in two fields.\n"
    "- Prices, charges, opening hours and the item list are shown elsewhere on the page: do not list them again "
    "in the about paragraphs. The about text is the story the BRIEF tells: restate and connect its own details.\n"
    "- Do not add anything the brief does not state: how things are made (handmade, 'dengan tangan sendiri', "
    "homemade, charcoal, family or secret recipe), how the business began, ingredients (organic, imported, no "
    "preservatives), halal status, awards or fame, or services (table bookings, delivery, catering, dine-in). "
    "A thin brief gets shorter copy, not invented colour: one honest about paragraph beats two padded ones.\n"
    "- Invite only the actions the brief supports (usually: order or ask on WhatsApp).\n"
    "- Plain sentences. At most one exclamation mark in the whole reply. Sentence case, not Title Case."
)


def build_copy_prompt(spec: SiteSpec) -> str:
    lang_name = "English" if spec.lang == "en" else "Bahasa Malaysia (natural, everyday, not formal)"
    items = ", ".join(it.name for it in spec.items[:12]) or "(none supplied)"
    shape = {
        "kicker": f"≤{LIMITS['kicker']} chars, a tiny eyebrow above the headline: the type of business + the town, joined by ' · ' (e.g. 'Bakeri · Taman Melawati')",
        "headline": f"3 to 8 words, ≤{LIMITS['headline']} chars, no full stop: the hero headline, a concrete promise in this business's own details",
        "subheadline": f"≤{LIMITS['subheadline']} chars, one sentence under the headline that adds what the headline left out (what you can get, how to order)",
        "menu_lead": f"≤{LIMITS['menu_lead']} chars, one line under the menu/products heading (empty string if no items)",
        "about_title": f"≤{LIMITS['about_title']} chars, a heading for the story, not just 'About us'",
        "about_paragraphs": f"1 or 2 paragraphs (3 only if the brief has the material), each ≤{LIMITS['about_paragraph']} chars, in the merchant's voice",
        "tagline": f"≤{LIMITS['tagline']} chars, the footer line: the business in one breath",
        "contact_lead": f"≤{LIMITS['contact_lead']} chars, one line above the contact buttons that invites the next step",
    }
    return (
        f"Language: {lang_name}.\n"
        f"Business: {spec.business_name} ({spec.vertical}).\n"
        f"Town/address: {spec.address or '(not given)'}.\n"
        f"WhatsApp/phone number: {'given' if spec.wa_digits else 'NOT given: never mention WhatsApp, phoning or calling in any field'}.\n"
        f"Email address: {'given' if spec.email else 'NOT given: never mention email in any field'}.\n"
        f"Photo gallery / portfolio section: {'on the page' if spec.gallery else 'NOT on the page: never mention a portfolio or a gallery in any field'}.\n"
        f"Map: {'on the page' if (spec.include_maps and spec.address) else 'NOT on the page: never mention a map in any field'}.\n"
        "The brief may itself mention a portfolio, an email or a map that this page does not have: leave those sentences out.\n"
        f"Menu/products (names only): {items}.\n"
        f"Merchant's brief (the only source of facts):\n\"\"\"\n{spec.description.strip()[:3000]}\n\"\"\"\n\n"
        + COPY_CRAFT_RULES + "\n\n"
        "Write the copy as JSON with exactly these keys:\n" + json.dumps(shape, ensure_ascii=False, indent=1)
    )


def parse_copy(raw: Optional[str], spec: SiteSpec) -> Copy:
    """The model's JSON as a ``Copy``; every missing, empty or suspicious
    field takes the fallback value. Never raises."""
    fb = fallback_copy(spec)
    if not raw or not isinstance(raw, str):
        return fb
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return fb
    try:
        data = json.loads(text[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        try:
            data = json.loads(re.sub(r",\s*([}\]])", r"\1", text[start:end + 1]))
        except (json.JSONDecodeError, ValueError):
            return fb
    if not isinstance(data, dict):
        return fb
    out = Copy(source="ai")
    used_fallback = False

    def pick(key: str, limit_key: str, fallback: str, required: bool = True) -> str:
        nonlocal used_fallback
        if key in TITLE_FIELDS:
            value = clean_text(data.get(key, ""), 10_000).rstrip(".").strip()
            if len(value) > LIMITS[limit_key] * TITLE_OVERRUN:
                out.rejected.append(f"{key}: too long ({len(value)} chars)")
                value = ""
        else:
            value = clean_text(data.get(key, ""), LIMITS[limit_key])
        why = suspicious(value, spec) or unsupported_claim(value, spec) or missing_channel(value, spec)
        if why:
            out.rejected.append(f"{key}: {why}")
            value = ""
        if not value and required:
            used_fallback = True
            return fallback
        return value

    out.kicker = fit_label(data.get("kicker", ""), LIMITS["kicker"])
    if out.kicker and suspicious(out.kicker, spec):
        out.rejected.append(f"kicker: {suspicious(out.kicker, spec)}")
        out.kicker = ""
    out.headline = pick("headline", "headline", fb.headline)
    out.subheadline = pick("subheadline", "subheadline", fb.subheadline)
    out.menu_lead = pick("menu_lead", "menu_lead", fb.menu_lead, required=False) if spec.has_menu else ""
    out.about_title = pick("about_title", "about_title", fb.about_title)
    out.tagline = pick("tagline", "tagline", fb.tagline)
    out.contact_lead = pick("contact_lead", "contact_lead", fb.contact_lead)
    raw_paras = data.get("about_paragraphs")
    if isinstance(raw_paras, str):
        raw_paras = [raw_paras]
    paras: List[str] = []
    for p in (raw_paras or [])[:MAX_ABOUT_PARAGRAPHS]:
        value = clean_text(p, LIMITS["about_paragraph"])
        why = suspicious(value, spec)
        if why:
            out.rejected.append(f"about_paragraphs: {why}")
            continue
        # A claim the brief does not make costs the sentence, not the story.
        value, dropped = drop_unsupported_sentences(value, spec)
        out.rejected.extend(f"about_paragraphs: {d} (sentence dropped)" for d in dropped)
        if value:
            paras.append(value)
    if not paras:
        used_fallback = True
        paras = list(fb.about_paragraphs)
    out.about_paragraphs = paras
    if used_fallback or out.rejected:
        out.source = "mixed"
    return out
