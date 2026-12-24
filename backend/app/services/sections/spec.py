"""``SiteSpec``: everything a composed page renders, taken from the
merchant's own data. Nothing in here is written by a model."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

from app.services.menu_fidelity import MenuItemSpec, _url_key, normalize_items

FOOD_VERTICALS = ("food", "bakery")
_LEVEL_WORD_RE = re.compile(r"\blevel\s*(\d)\s*[:\-–—]?\s*([A-Za-z][A-Za-z ]{0,20})?", re.IGNORECASE)


@dataclass
class OptionChip:
    label: str          # "Level 1 · Spicy"
    icon: str = "flame"


@dataclass
class Banner:
    kind: str           # refill | charge | note
    title: str
    text: str


@dataclass
class Promo:
    text: str           # the merchant's own sentence
    detail: str = ""    # its period / conditions, when the brief gave one


@dataclass
class GalleryPhoto:
    url: str
    alt: str = ""
    #: A generated picture, shown under the "Gambar hiasan" label.
    illustrative: bool = False


@dataclass
class Testimonial:
    text: str
    name: str = ""
    rating: int = 0     # 1-5 when the merchant gave one; 0 = no stars shown


@dataclass
class Faq:
    question: str
    answer: str


#: A gallery is a section from this many photos: the merchant's own, and
#: on a page with no item list the generated ones nothing else shows.
GALLERY_MIN_PHOTOS = 2
#: The grids are drawn for these counts; any other count shows the largest
#: one that fits (seven photos show six).
GALLERY_COUNTS = (2, 3, 4, 5, 6, 8)
TESTIMONIALS_MAX = 6
TESTIMONIAL_MAX_CHARS = 320
TESTIMONIAL_NAME_MAX = 40
#: Fewer answers than this is not a section.
FAQ_MIN = 3
FAQ_MAX = 8
PROMO_MAX_CHARS = 200


@dataclass
class SiteSpec:
    business_name: str
    vertical: str = "general"
    language: str = "ms"
    description: str = ""
    wa_digits: str = ""
    phone_display: str = ""
    email: str = ""
    address: str = ""
    hours: str = ""
    is_24h: bool = False
    logo_url: str = ""
    hero_url: str = ""
    hero_illustrative: bool = False
    about_url: str = ""
    about_illustrative: bool = False
    items: List[MenuItemSpec] = field(default_factory=list)
    show_prices: bool = True
    option_chips: List[OptionChip] = field(default_factory=list)
    banners: List[Banner] = field(default_factory=list)
    coming_soon: List[str] = field(default_factory=list)
    promo: Optional[Promo] = None
    gallery: List[GalleryPhoto] = field(default_factory=list)
    testimonials: List[Testimonial] = field(default_factory=list)
    faqs: List[Faq] = field(default_factory=list)
    socials: Dict[str, str] = field(default_factory=dict)
    payment_methods: List[str] = field(default_factory=list)
    delivery_available: bool = False
    include_maps: bool = True
    include_whatsapp: bool = True
    include_contact_form: bool = True
    design_style: Optional[str] = None
    color_mode: str = "light"

    @property
    def is_food(self) -> bool:
        return self.vertical in FOOD_VERTICALS

    @property
    def lang(self) -> str:
        return "en" if str(self.language or "ms").lower().startswith("en") else "ms"

    @property
    def has_menu(self) -> bool:
        return bool(self.items)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "business_name": self.business_name, "vertical": self.vertical, "language": self.language,
            "wa_digits": self.wa_digits, "address": self.address, "hours": self.hours, "is_24h": self.is_24h,
            "logo": bool(self.logo_url), "hero": bool(self.hero_url), "about_photo": bool(self.about_url),
            "items": len(self.items), "chips": [c.label for c in self.option_chips],
            "banners": [b.kind for b in self.banners], "coming_soon": list(self.coming_soon),
            "promo": bool(self.promo), "gallery": len(self.gallery), "testimonials": len(self.testimonials),
            "faqs": len(self.faqs),
            "socials": sorted(self.socials), "payment": list(self.payment_methods),
        }


# ---------------------------------------------------------------------------
# Facts from the brief
# ---------------------------------------------------------------------------

def option_chips_from_facts(facts: Iterable[Any], lang: str = "ms") -> List[OptionChip]:
    """Spice levels (or any "Level n" scale) as chips, one per level."""
    chips: List[OptionChip] = []
    for fact in facts:
        if getattr(fact, "kind", "") != "level":
            continue
        text = str(getattr(fact, "text", "") or "")
        names: Dict[str, str] = {}
        for m in _LEVEL_WORD_RE.finditer(text):
            word = (m.group(2) or "").strip()
            # keep a one- or two-word descriptor ("Spicy", "Extra Hot")
            word = " ".join(word.split()[:2]) if word else ""
            if word.lower() in ("dan", "and", "or", "atau", "level"):
                word = ""
            names.setdefault(m.group(1), word)
        for lvl in sorted(set(getattr(fact, "levels", []) or names.keys())):
            word = names.get(lvl, "")
            chips.append(OptionChip(label=f"Level {lvl}" + (f" · {word}" if word else "")))
        if chips:
            break
    return chips


def _banner_key(title: str, text: str) -> tuple:
    """What a visitor reads on the card, ignoring case, spacing and end
    punctuation: two cards with the same key say the same thing."""
    def norm(value: str) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip(" .!").casefold()
    return (norm(title), norm(text))


def banners_from_facts(facts: Iterable[Any], lang: str = "ms") -> List[Banner]:
    """One info card per thing the brief says. The brief reader returns one
    charge fact per RM amount (each amount is checked on the page), so a
    sentence with three amounts ("RM10 ... RM20 ... free above RM300")
    arrives three times with the same words; it is one card, not three."""
    out: List[Banner] = []
    seen = set()

    def add(kind: str, title: str, text: str) -> None:
        key = _banner_key(title, text)
        if key not in seen:
            seen.add(key)
            out.append(Banner(kind, title, text))

    for fact in facts:
        kind = getattr(fact, "kind", "")
        text = str(getattr(fact, "text", "") or "").strip()
        if not text:
            continue
        if kind == "refill":
            add("refill", "Free refill" if lang == "en" else "Refill percuma", text)
        elif kind == "charge":
            kws = [k.lower() for k in (getattr(fact, "keywords", []) or [])]
            if any("away" in k or "bungkus" in k for k in kws):
                title = "Take-away" if lang == "en" else "Bungkus"
            elif any("deliver" in k or "hantar" in k for k in kws):
                title = "Delivery" if lang == "en" else "Penghantaran"
            else:
                title = "Charges" if lang == "en" else "Caj tambahan"
            add("charge", title, text)
    return out


def coming_soon_from_facts(facts: Iterable[Any]) -> List[str]:
    for fact in facts:
        if getattr(fact, "kind", "") == "coming_soon":
            return [str(i) for i in (getattr(fact, "items", []) or []) if str(i).strip()]
    return []


# ---------------------------------------------------------------------------
# Optional sections: promotion, gallery, testimonials, questions
# ---------------------------------------------------------------------------

def _one_line(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def promo_for(request: Any) -> Optional[Promo]:
    """The promotion band: the text the merchant typed for it, else the
    first promotion their story states, in their own words. Never both,
    and never a sentence too long for a banner."""
    explicit = _one_line(getattr(request, "promo_text", None))
    if explicit:
        return Promo(text=explicit) if len(explicit) <= PROMO_MAX_CHARS else None
    from app.services.brief_facts import extract_promos
    found = extract_promos(getattr(request, "description", None), limit=1)
    return Promo(text=found[0].text, detail=found[0].detail) if found else None


_CAMERA_NAME_RE = re.compile(
    r"^(?:img|dsc|dscn|pxl|mvimg|photo|image|gambar|foto|pic|screenshot|whatsapp\s+image|untitled|gallery|galeri)?[\s_\-.\d()]*$"
    r"|\.(?:jpe?g|png|webp|heic|gif)$",
    re.IGNORECASE,
)


def _photo_alt(name: str, business_name: str, index: int, lang: str) -> str:
    """The merchant's own caption when it reads as words ("Suasana kedai"),
    else a plain numbered description. A camera file name is not a caption."""
    name = _one_line(name)
    if name and len(name) <= 80 and not _CAMERA_NAME_RE.search(name):
        return name
    word = "photo" if lang == "en" else "gambar"
    return f"{business_name} – {word} {index}".strip(" –")


def gallery_photos(
    request: Any, *, taken: Iterable[str] = (), items: Sequence[MenuItemSpec] = (), business_name: str = "", lang: str = "ms",
    generated: Sequence[str] = (),
) -> List[GalleryPhoto]:
    """The merchant's uploaded photos that no other part of the page uses:
    not the hero, the about photo or the logo, not a menu item's photo
    (attached or named after an item) and not a poster. After them come
    the ``generated`` pictures the caller found spare, each marked
    illustrative so it is drawn under its label and never passes for the
    merchant's own photo. Fewer than ``GALLERY_MIN_PHOTOS`` is no gallery."""
    from app.services.image_roles import same_image
    used = [u for u in taken if u] + [it.image_url for it in items if it.image_url]
    item_names = {(it.name or "").strip().lower() for it in items}
    photos: List[GalleryPhoto] = []
    for img in (getattr(request, "uploaded_images", None) or []):
        if isinstance(img, dict):
            url, name = str(img.get("url") or img.get("URL") or "").strip(), str(img.get("name") or "").strip()
        else:
            url, name = str(img or "").strip(), ""
        if not url or not url.lower().startswith(("http://", "https://", "data:image/")):
            continue
        low = name.lower()
        if "hero" in low or (low and low in item_names):
            continue
        if any(same_image(url, u) for u in used):
            continue
        used.append(url)
        photos.append(GalleryPhoto(url=url, alt=_photo_alt(name, business_name, len(photos) + 1, lang)))
    for url in generated:
        if not url or any(same_image(url, u) for u in used):
            continue
        used.append(url)
        # The name a generated picture was made under is a prompt, not a
        # caption: a second attempt draws a scene that names no service.
        photos.append(GalleryPhoto(url=url, alt=_photo_alt("", business_name, len(photos) + 1, lang), illustrative=True))
    return drawn_gallery(photos)


def drawn_gallery(photos: Sequence[GalleryPhoto]) -> List[GalleryPhoto]:
    """The photos a gallery shows: none below ``GALLERY_MIN_PHOTOS``, else
    the largest count a grid is drawn for."""
    photos = list(photos)
    if len(photos) < GALLERY_MIN_PHOTOS:
        return []
    count = max(c for c in GALLERY_COUNTS if c <= len(photos))
    return photos[:count]


def _rating(value: Any) -> int:
    try:
        n = int(round(float(str(value).replace(",", ".").strip())))
    except (TypeError, ValueError):
        return 0
    return n if 1 <= n <= 5 else 0


def testimonials_for(request: Any) -> List[Testimonial]:
    """Customer quotes, only ones the merchant supplied: the structured
    ``testimonials`` list first, then quotes written into the story in the
    explicit ``Testimoni: "…" - Nama`` form. A quote is shown whole or not
    at all, and stars only when the merchant gave a rating."""
    out: List[Testimonial] = []
    seen = set()

    def add(text: Any, name: Any = "", rating: Any = None) -> None:
        quote = _one_line(text).strip("\"“”")
        quote = quote.strip()
        who = _one_line(name).strip(" -–—~")[:TESTIMONIAL_NAME_MAX].strip()
        if len(quote) < 4 or len(quote) > TESTIMONIAL_MAX_CHARS or quote.lower() in seen or len(out) >= TESTIMONIALS_MAX:
            return
        seen.add(quote.lower())
        out.append(Testimonial(text=quote, name=who, rating=_rating(rating)))

    for entry in (getattr(request, "testimonials", None) or []):
        if isinstance(entry, dict):
            add(entry.get("text") or entry.get("quote") or entry.get("review"), entry.get("name") or entry.get("author"), entry.get("rating"))
        elif isinstance(entry, str):
            add(entry)
        else:
            add(getattr(entry, "text", ""), getattr(entry, "name", ""), getattr(entry, "rating", None))
    from app.services.brief_facts import extract_testimonials
    for quote in extract_testimonials(getattr(request, "description", None)):
        add(quote.text, quote.name)
    return out


def _sentence(text: str) -> str:
    text = _one_line(text)
    return text if not text or text[-1] in ".!?" else text + "."


def faqs_for(spec: "SiteSpec", request: Any = None) -> List[Faq]:
    """Questions a customer asks before ordering, answered ONLY from what
    the merchant gave: their own question/answer pairs first, then how to
    order (a WhatsApp number), the hours, the address, the payment methods,
    delivery, and the charges, refill and spice levels their story states.
    A fact the merchant did not give has no question. Fewer than
    ``FAQ_MIN`` answers is no section."""
    en = spec.lang == "en"
    out: List[Faq] = []
    seen = set()

    def add(question: str, answer: str) -> None:
        q, a = _one_line(question), _one_line(answer)
        if q and a and q.lower() not in seen and len(out) < FAQ_MAX:
            seen.add(q.lower())
            out.append(Faq(q, a))

    if request is not None:
        from app.services.brief_facts import extract_qa_pairs
        for q, a in extract_qa_pairs(getattr(request, "description", None)):
            add(q, a)

    phone = spec.phone_display or spec.wa_digits
    if spec.wa_digits:
        if spec.is_food:
            add("How do I order?" if en else "Macam mana nak buat pesanan?",
                f"Tap the WhatsApp button on this page and send us your order at {phone}." if en
                else f"Tekan butang WhatsApp di laman ini dan hantar pesanan anda kepada kami di {phone}.")
        else:
            add("How do I book or ask a question?" if en else "Macam mana nak buat tempahan atau bertanya?",
                f"Tap the WhatsApp button on this page to reach us directly at {phone}." if en
                else f"Tekan butang WhatsApp di laman ini untuk berhubung terus dengan kami di {phone}.")
    if spec.is_24h:
        add("What are your opening hours?" if en else "Bila waktu operasi?",
            "We are open 24 hours, every day." if en else "Kami buka 24 jam, setiap hari.")
    elif spec.hours:
        add("What are your opening hours?" if en else "Bila waktu operasi?",
            _sentence(f"Our opening hours: {spec.hours}" if en else f"Waktu operasi kami: {spec.hours}"))
    if spec.address:
        more = ""
        if spec.include_maps:
            more = " A map and directions are in the Location section below." if en else " Peta dan arah ada di bahagian Lokasi di bawah."
        add("Where are you located?" if en else "Di mana lokasi anda?",
            _sentence(f"We are at {spec.address}" if en else f"Kami terletak di {spec.address}") + more)
    methods = [m for m in spec.payment_methods if m in ("cod", "qr")]
    if methods:
        if "cod" in methods and "qr" in methods:
            answer = "We accept cash on delivery (COD) and QR / online payment." if en else "Kami terima bayaran semasa terima (COD) dan QR / bayaran online."
        elif "cod" in methods:
            answer = "We accept cash on delivery (COD)." if en else "Kami terima bayaran semasa terima (COD)."
        else:
            answer = "We accept QR / online payment." if en else "Kami terima QR / bayaran online."
        add("How can I pay?" if en else "Apakah cara bayaran yang diterima?", answer)
    delivery_title = "Delivery" if en else "Penghantaran"
    takeaway_title = "Take-away" if en else "Bungkus"
    delivery_note = " ".join(dict.fromkeys(
        _sentence(b.text) for b in spec.banners if b.kind == "charge" and b.title == delivery_title
    ))
    if spec.delivery_available or delivery_note:
        lead = ("Yes, we deliver." if en else "Ya, kami menyediakan penghantaran.") if spec.delivery_available else ""
        add("Do you deliver?" if en else "Ada servis penghantaran?", f"{lead} {delivery_note}".strip())
    # One question per kind of note; two charges of a kind share an answer.
    notes: Dict[str, List[str]] = {}
    for b in spec.banners:
        if b.kind == "refill":
            question = "Is there a free refill?" if en else "Ada refill percuma?"
        elif b.kind == "charge" and b.title == takeaway_title:
            question = "Is there a take-away charge?" if en else "Ada caj untuk bungkus?"
        elif b.kind == "charge" and b.title != delivery_title:
            question = "Are there any extra charges?" if en else "Ada caj tambahan?"
        else:
            continue
        notes.setdefault(question, []).append(_sentence(b.text))
    for question, sentences in notes.items():
        add(question, " ".join(dict.fromkeys(sentences)))
    if spec.option_chips:
        levels = ", ".join(c.label for c in spec.option_chips)
        add("Can I choose the spice level?" if en else "Boleh pilih tahap pedas?",
            f"Yes. Choose from: {levels}." if en else f"Boleh. Pilihan: {levels}.")
    return out if len(out) >= FAQ_MIN else []


# ---------------------------------------------------------------------------
# Building the spec from a request
# ---------------------------------------------------------------------------

def _display_phone(digits: str) -> str:
    try:
        from app.services.contact_links import display_phone
        return display_phone(digits) if digits else ""
    except Exception:
        return digits


def _vertical_for(request: Any) -> str:
    from app.services.business_types import detect_business_type, normalize_business_type
    explicit = normalize_business_type(getattr(request, "business_type", None))
    if explicit and explicit != "auto":
        return explicit
    return detect_business_type(str(getattr(request, "description", "") or ""))


def _first_free_photo(
    image_urls: Dict[str, Any], items: Sequence[MenuItemSpec], posters: Sequence[str], ai_urls: Iterable[str] = (),
) -> str:
    """A gallery photo not paired to a menu item and not a poster — the
    about section's picture, if any.

    A generated photo is always made under a name (an item's, or a service
    read out of the story). With no item on the page that name has no card
    to sit on, and the photo was thrown away: a photographer who asked for
    AI images got a hero and nothing else (Weezee, live). The first such
    photo is the about picture, under its "Gambar hiasan" label; the rest
    are the gallery's (``_spare_generated``).

    A photo is known as generated by its image, not its URL: the section
    crops rewrite every URL after the generated ones were noted down."""
    used = _image_keys(it.image_url for it in items)
    generated = _image_keys(ai_urls) if not items else set()
    poster_keys = _image_keys(posters)
    for i in range(1, 5):
        url = image_urls.get(f"gallery{i}")
        if not (isinstance(url, str) and url) or _url_key(url) in used or _url_key(url) in poster_keys:
            continue
        if not image_urls.get(f"gallery{i}_name") or _url_key(url) in generated:
            return url
    return ""


def _image_keys(urls: Iterable[str]) -> set:
    """The images behind ``urls``, whatever crop each URL asks for."""
    return {_url_key(u) for u in (urls or ()) if u}


def _spare_generated(
    image_urls: Dict[str, Any], items: Sequence[MenuItemSpec], posters: Sequence[str], ai_urls: Iterable[str],
    shown: Iterable[str] = (),
) -> List[str]:
    """Generated pictures with no place on the page, in slot order: the
    gallery's, under their labels.

    Only on a page with no item list. With items a generated picture is
    made for one item and sits on its card; one its card refused is not
    shown somewhere else instead."""
    if items:
        return []
    generated, skip = _image_keys(ai_urls), _image_keys(shown) | _image_keys(posters)
    spare: List[str] = []
    for i in range(1, 10):
        url = image_urls.get(f"gallery{i}")
        if isinstance(url, str) and _url_key(url) in generated and _url_key(url) not in skip:
            skip.add(_url_key(url))
            spare.append(url)
    return spare


def build_spec(
    request: Any,
    *,
    image_urls: Optional[Dict[str, Any]] = None,
    items: Optional[Sequence[MenuItemSpec]] = None,
    ai_image_urls: Iterable[str] = (),
    poster_urls: Iterable[str] = (),
    wa_digits: Optional[str] = None,
    language: Optional[str] = None,
    color_mode: str = "light",
) -> SiteSpec:
    from app.services.brief_facts import extract_key_facts

    image_urls = image_urls or {}
    ai_urls = set(ai_image_urls or ())
    posters = list(poster_urls or ())
    lang_value = language or (request.language.value if hasattr(getattr(request, "language", None), "value") else str(getattr(request, "language", "ms") or "ms"))
    lang = "en" if str(lang_value).lower().startswith("en") else "ms"
    if wa_digits is None:
        from app.services.generation_validator import normalize_my_phone_digits
        wa_digits = normalize_my_phone_digits(getattr(request, "whatsapp_number", None) or "") or ""
    if items is None:
        items = normalize_items(getattr(request, "menu_items", None) or [])
    items = list(items)
    facts = extract_key_facts(getattr(request, "description", None), getattr(request, "design_brief", None))
    hero = image_urls.get("hero") if isinstance(image_urls.get("hero"), str) else ""
    if hero and _url_key(hero) in _image_keys(posters):
        hero = ""
    about = _first_free_photo(image_urls, items, posters, ai_urls)
    spare = _spare_generated(image_urls, items, posters, ai_urls, shown=(hero, about))
    ai_keys, spare_keys = _image_keys(ai_urls), _image_keys(spare)
    socials = {}
    if bool(getattr(request, "include_social", False)):
        for k, v in (getattr(request, "social_media", None) or {}).items():
            if isinstance(v, str) and v.strip():
                socials[str(k).lower()] = v.strip()
    hours = str(getattr(request, "opening_hours", None) or "").strip()
    is_24h = bool(getattr(request, "is_24h", False))
    if not is_24h and hours:
        try:
            from app.services.data_consistency import hours_are_24h
            is_24h = hours_are_24h(hours)
        except Exception:
            pass
    business_name = str(getattr(request, "business_name", "") or "").strip()
    logo = str(getattr(request, "logo", None) or "").strip()
    spec = SiteSpec(
        business_name=business_name,
        vertical=_vertical_for(request),
        language=lang,
        description=str(getattr(request, "description", "") or ""),
        wa_digits=wa_digits or "",
        phone_display=_display_phone(wa_digits or ""),
        email=str(getattr(request, "contact_email", None) or "").strip(),
        address=str(getattr(request, "location_address", None) or "").strip(),
        hours=hours,
        is_24h=is_24h,
        logo_url=logo,
        hero_url=hero or "",
        hero_illustrative=bool(hero and _url_key(hero) in ai_keys),
        about_url=about,
        about_illustrative=bool(about and _url_key(about) in ai_keys),
        items=items,
        show_prices=bool(getattr(request, "show_prices", True)),
        option_chips=option_chips_from_facts(facts, lang),
        banners=banners_from_facts(facts, lang),
        coming_soon=coming_soon_from_facts(facts),
        socials=socials,
        payment_methods=[str(p) for p in (getattr(request, "payment_methods", None) or [])],
        delivery_available=bool(getattr(request, "include_ecommerce", False)),
        include_maps=bool(getattr(request, "include_maps", True)),
        include_whatsapp=bool(getattr(request, "include_whatsapp", True)) and bool(wa_digits),
        include_contact_form=bool(getattr(request, "include_contact_form", True)),
        design_style=getattr(request, "design_style", None),
        color_mode=str(color_mode or "light"),
        promo=promo_for(request),
        gallery=gallery_photos(
            request, taken=[hero, about, logo, *posters, *(u for u in ai_urls if _url_key(u) not in spare_keys)], items=items,
            business_name=business_name, lang=lang, generated=spare,
        ),
        testimonials=testimonials_for(request),
    )
    spec.faqs = faqs_for(spec, request)
    return spec
