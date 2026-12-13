"""Intake: what the restaurant owner typed → ``schema.Content``.

Everything in ``Content`` is the merchant's own: the fields they filled
in, or sentences, prices and numbers found verbatim in their description.
No model writes a fact here. A model may *point at* facts in the text
(``verified_menu_items``), and each one is kept only when the name and the
price are really there.

The request mirrors ``WebsiteGenerationRequest`` field for field, so the
existing create form and MCP brief can feed this pipeline unchanged, and
the fact extraction is the composer's (``sections.spec.build_spec``).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field

from app.services.sitedoc.schema import (
    Asset, Content, Faq, Integrations, MenuItem, Notice, Promo, Restaurant, Review, clean_text,
)


class IntakeError(ValueError):
    """The intake cannot become a site. ``code`` is stable for the API."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class IntakeMenuItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str = Field(min_length=1, max_length=120)
    price: Optional[Union[str, float, int]] = None
    category: Optional[str] = Field(default=None, max_length=60)
    description: Optional[str] = Field(default=None, max_length=400)
    image_url: Optional[str] = Field(default=None, max_length=2000)
    signature: bool = False


class SiteIntake(BaseModel):
    """What a restaurant owner gives us. Only ``description`` is required."""
    model_config = ConfigDict(extra="ignore")

    description: str = Field(min_length=10, max_length=5000)
    business_name: Optional[str] = Field(default=None, max_length=100)
    language: Optional[str] = Field(default=None, max_length=5)
    whatsapp_number: Optional[str] = Field(default=None, max_length=30)
    location_address: Optional[str] = Field(default=None, max_length=300)
    opening_hours: Optional[str] = Field(default=None, max_length=200)
    is_24h: bool = False
    contact_email: Optional[str] = Field(default=None, max_length=120)
    menu_items: List[IntakeMenuItem] = Field(default_factory=list, max_length=300)
    uploaded_images: List[Any] = Field(default_factory=list, max_length=24)
    logo: Optional[str] = Field(default=None, max_length=2000)
    promo_text: Optional[str] = Field(default=None, max_length=200)
    testimonials: List[Any] = Field(default_factory=list, max_length=12)
    social_media: Dict[str, str] = Field(default_factory=dict)
    payment_methods: List[str] = Field(default_factory=list, max_length=8)
    show_prices: bool = True
    include_maps: bool = True
    include_ecommerce: bool = False
    website_id: Optional[str] = Field(default=None, max_length=64)

    # Read by ``build_spec`` through getattr; fixed for a restaurant site.
    business_type: str = "food"
    include_whatsapp: bool = True
    include_contact_form: bool = False
    design_style: Optional[str] = None
    design_brief: Optional[str] = None

    @property
    def include_social(self) -> bool:
        return bool(self.social_media)


# ---------------------------------------------------------------------------
# Facts found in the description
# ---------------------------------------------------------------------------

_NAME_RE = re.compile(
    r"\b((?:Restoran|Restaurant|Kedai Makan|Kedai Kopi|Kopitiam|Warung|Gerai|Kafe|Cafe|Café|Nasi Kandar|Medan Selera|Bistro|"
    r"Dapur|Kedai)\s+[A-Z][\w'&-]*(?:\s+(?:[A-Z][\w'&-]*|&|dan|bin|binti)){0,4})"
)
_NAMED_RE = re.compile(
    r"\b(?:nama\s+(?:kedai|restoran|gerai|kafe|bisnes)(?:\s+(?:kami|saya|aku))?|our\s+(?:restaurant|shop|cafe)\s+is(?:\s+called)?)"
    r"\s*(?:ialah|adalah|is|:|-)?\s*[\"“']?([A-Z][^.,\n\"”']{2,60})",
    re.IGNORECASE,
)
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?6?0)1\d[\s-]?\d{3,4}[\s-]?\d{4}(?!\d)")
_HOURS_RE = re.compile(
    r"(?:\b(?:buka|dibuka|open|waktu\s+operasi|operating\s+hours?|operasi)\b[^.\n]{0,50}?)"
    r"(\d{1,2}(?:[.:]\d{2})?\s*(?:am|pm|pagi|petang|malam|tengah\s*hari|tgh)\b[^.\n]{0,45}?\d{1,2}(?:[.:]\d{2})?\s*(?:am|pm|pagi|petang|malam|tengah\s*malam|tgh)\b"
    r"(?:\s*,?\s*(?:setiap\s+hari|every\s*day|daily|isnin[^.\n]{0,25}|selasa[^.\n]{0,25}|kecuali[^.\n]{0,25}|tutup[^.\n]{0,25}))?)",
    re.IGNORECASE,
)
_EN_WORDS = re.compile(r"\b(the|and|our|we|with|from|open|every|fresh|served|is|are|for|best|since)\b", re.IGNORECASE)
_MS_WORDS = re.compile(r"\b(dan|kami|yang|dengan|di|setiap|buka|sedap|ada|untuk|saya|nak|kedai|hari|sejak|juga)\b", re.IGNORECASE)

_PRICE_IN_TEXT = re.compile(r"(?<![A-Za-z0-9])RM\s?(\d{1,4}(?:[.,]\d{1,2})?)(?!\d)", re.IGNORECASE)
_ITEM_SPLIT = re.compile(r"[,;\n•·]|\s+-\s+|\.\s+|\bdan\b|\band\b|\bserta\b|\bjuga\b", re.IGNORECASE)
_ITEM_LEAD = re.compile(
    r"^(?:\W|\d+[.)]\s*|menu(?:\s+(?:kami|utama|popular))?\s*[:\-]?|kami\s+(?:ada|jual|sediakan|hidang(?:kan)?)|ada|jual|"
    r"antara(?:nya)?|seperti|termasuk|contoh(?:nya)?|we\s+(?:serve|have|sell)|try\s+our|cuba)+\s*",
    re.IGNORECASE,
)
_ITEM_TAIL = re.compile(r"(?:\s*(?:[-–—:@=(]|harga|hanya|cuma|sahaja|only|at|dari|from|start(?:ing)?|bermula|serendah))+\s*$", re.IGNORECASE)
#: A clause with one of these is a condition or an offer, not a dish.
_NOT_AN_ITEM = re.compile(
    r"\b(caj|charge|delivery|penghantaran|hantar|minim(?:um|a)|percuma|free|diskaun|discount|promo(?:si)?|sebelum|selepas|setiap|"
    r"bawah|atas|lebih|kurang|deposit|bayar|order|pesanan|km|jam|hari|orang|pax|voucher|baucar|refill|tambah(?:an)?|extra|"
    r"upgrade|sah|valid|beli|buy|dapat|get)\b",
    re.IGNORECASE,
)


def guess_language(text: str) -> str:
    return "en" if len(_EN_WORDS.findall(text)) > len(_MS_WORDS.findall(text)) * 1.5 else "ms"


def guess_name(description: str) -> str:
    """The restaurant's name when the description states one."""
    m = _NAMED_RE.search(description)
    if m:
        return clean_text(m.group(1)).strip(" .,-")
    m = _NAME_RE.search(description)
    return clean_text(m.group(1)).strip(" .,-") if m else ""


def hours_from_text(description: str) -> str:
    """Opening hours the merchant wrote into the story, in their words."""
    m = _HOURS_RE.search(description or "")
    return clean_text(m.group(1)).strip(" ,.-") if m else ""


def menu_from_text(description: str) -> List[Dict[str, str]]:
    """Dishes the description lists WITH a price ("teh tarik RM2.50").
    Each name is the words right before its price; a clause that states a
    charge, a minimum or an offer is not a dish."""
    out: List[Dict[str, str]] = []
    seen = set()
    text = description or ""
    cursor = 0
    for m in _PRICE_IN_TEXT.finditer(text):
        before = text[cursor:m.start()]
        cursor = m.end()
        clause = _ITEM_SPLIT.split(before)[-1]
        name = _ITEM_TAIL.sub("", _ITEM_LEAD.sub("", clause.strip())).strip(" .:-–—")
        if not (2 <= len(name) <= 60) or len(name.split()) > 6 or not re.search(r"[A-Za-z]", name):
            continue
        if _NOT_AN_ITEM.search(name) or _NOT_AN_ITEM.search(re.split(r"[,.;\n]", text[m.end():m.end() + 14])[0]):
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name[0].upper() + name[1:], "price": m.group(1).replace(",", ".")})
    return out


_ADDRESS_INLINE_RE = re.compile(r"\b(?:alamat|address)\s*(?:kami|kedai|:|：|-)+\s*(.{10,200}?)(?=\.\s+[A-Z]|\.?\s*$|\n)", re.IGNORECASE | re.DOTALL)
_POSTCODE_RE = re.compile(r"(?<!\d)\d{5}(?!\d)")


def address_from_text(description: str) -> str:
    """The address written into the description. The composer's reader
    wants the address on a line of its own; owners usually type one
    paragraph, so a labelled address inside a sentence is read here. A
    candidate with a price in it, or with no postcode, is not an address."""
    from app.services.data_consistency import address_from_brief
    found = address_from_brief(description)
    if found and len(found) <= 160 and "RM" not in found.upper() and _POSTCODE_RE.search(found):
        return found
    match = _ADDRESS_INLINE_RE.search(description or "")
    if match:
        value = match.group(1).strip().rstrip(".").strip()
        if _POSTCODE_RE.search(value) and "RM" not in value.upper():
            return value
    return ""


_CATEGORY_WORDS = (
    ("Roti", ("roti", "naan", "capati", "chapati", "tosai", "thosai", "murtabak")),
    ("Nasi", ("nasi", "briyani", "biryani")),
    ("Mee", ("mee", "mi", "mihun", "bihun", "maggi", "kuey", "kueh teow", "laksa", "koay")),
    ("Minuman", ("teh", "kopi", "milo", "nescafe", "neslo", "sirap", "air", "jus", "limau", "bandung", "horlicks", "cendol")),
)


def auto_categories(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group an uncategorised menu by the dish's first word (Roti, Nasi,
    Mee, Minuman). Only presentation: names and prices are untouched, and
    nothing changes unless the owner gave no categories at all and the
    result really is more than one group."""
    if len(items) < 6 or any(str(it.get("category") or "").strip() for it in items):
        return items
    out = []
    for it in items:
        first = str(it.get("name") or "").strip().lower().split(" ")[0] if str(it.get("name") or "").strip() else ""
        label = next((cat for cat, words in _CATEGORY_WORDS if first in words), "Lain-lain")
        out.append({**it, "category": label})
    groups = {it["category"] for it in out}
    if len(groups) < 2 or sum(1 for it in out if it["category"] == "Lain-lain") > len(out) // 2:
        return items
    order = [cat for cat, _w in _CATEGORY_WORDS] + ["Lain-lain"]
    return sorted(out, key=lambda it: order.index(it["category"]))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s.]", " ", str(text or "").lower())).strip()


def verified_menu_items(candidates: Sequence[Any], description: str) -> List[Dict[str, str]]:
    """Items a model pointed at in the description, kept only when the
    text really names them: the name must appear in the description and a
    price is kept only if that amount follows the name within a few words.
    A model can organise the merchant's menu; it cannot add to it."""
    source = _norm(description)
    out: List[Dict[str, str]] = []
    seen = set()
    for entry in candidates or []:
        if not isinstance(entry, dict):
            continue
        name = clean_text(entry.get("name"))[:90]
        key = _norm(name)
        if len(key) < 2 or key in seen or key not in source:
            continue
        seen.add(key)
        item: Dict[str, str] = {"name": name}
        price = str(entry.get("price") or "").strip()
        pm = re.search(r"\d{1,4}(?:[.,]\d{1,2})?", price)
        if pm:
            amount = pm.group(0).replace(",", ".")
            at = source.find(key)
            window = source[at + len(key): at + len(key) + 28]
            near = re.search(r"rm\s?(\d{1,4}(?:\.\d{1,2})?)", window)
            if near and float(near.group(1)) == float(amount):
                item["price"] = amount
        category = clean_text(entry.get("category"))[:60]
        if category:
            item["category"] = category
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Intake → content
# ---------------------------------------------------------------------------

def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:36]


def _unique(base: str, taken: set, prefix: str) -> str:
    stem = f"{prefix}-{base}" if base else prefix
    stem = stem[:44]
    candidate, n = stem, 2
    while candidate in taken:
        candidate, n = f"{stem[:40]}-{n}", n + 1
    taken.add(candidate)
    return candidate


def _is_url(value: Any) -> bool:
    return isinstance(value, str) and bool(re.match(r"^https?://[^\s<>\"'`]+$", value.strip()))


def build_content(intake: SiteIntake, *, extra_items: Sequence[Dict[str, str]] = ()) -> Tuple[Content, List[Asset], Integrations]:
    """The restaurant's facts as ``Content`` + the assets they uploaded.

    ``extra_items`` are model-suggested menu rows that already passed
    ``verified_menu_items``; they are used only when the owner neither
    filled in a menu nor wrote prices the parser could read."""
    from app.services.data_consistency import normalize_address, normalize_hours, split_price
    from app.services.generation_validator import normalize_my_phone_digits
    from app.services.menu_fidelity import normalize_items
    from app.services.sections.render import town_of
    from app.services.sections.spec import build_spec

    description = clean_text(intake.description)
    name = clean_text(intake.business_name or "") or guess_name(description)
    if len(name) < 2:
        raise IntakeError("business_name_required", "Sila isi nama restoran anda.")
    language = "en" if str(intake.language or guess_language(description)).lower().startswith("en") else "ms"

    wa_digits = normalize_my_phone_digits(intake.whatsapp_number or "")
    if not wa_digits:
        found = _PHONE_RE.search(description)
        wa_digits = normalize_my_phone_digits(found.group(0)) if found else ""
    address = normalize_address(intake.location_address or address_from_text(description))
    hours_field = clean_text(intake.opening_hours or "") or hours_from_text(description)
    hours = normalize_hours(hours_field, description, language)
    is_24h = bool(intake.is_24h or hours.is_24h)

    raw_items: List[Any] = [it.model_dump() for it in intake.menu_items]
    if not raw_items:
        raw_items = menu_from_text(description) or list(extra_items)
    specs = normalize_items(auto_categories(raw_items))

    filled = intake.model_copy(update={
        "business_name": name, "location_address": address, "opening_hours": hours_field, "is_24h": is_24h,
        "language": language,
    })
    image_urls = {"hero": ""}
    spec = build_spec(filled, image_urls=image_urls, items=specs, wa_digits=wa_digits, language=language)

    taken: set = set()
    assets: List[Asset] = []
    by_url: Dict[str, str] = {}

    def add_asset(url: str, kind: str, alt: str) -> Optional[str]:
        if not _is_url(url):
            return None
        url = url.strip()
        if url in by_url:
            return by_url[url]
        asset_id = _unique(_slug(alt) or kind, taken, "a")
        assets.append(Asset(id=asset_id, kind=kind, url=url, alt=clean_text(alt)[:160], source="upload"))
        by_url[url] = asset_id
        return asset_id

    if intake.logo:
        add_asset(intake.logo, "logo", f"Logo {name}")

    menu: List[MenuItem] = []
    for it in specs:
        parts = split_price(it.price) if it.price else None
        asset_id = add_asset(it.image_url, "dish", it.name) if it.image_url else None
        menu.append(MenuItem(
            id=_unique(_slug(it.name), taken, "i"), name=it.name[:90],
            price=str(parts[0]) if parts else None, unit=(parts[1] if parts else None),
            category=it.category, description=it.description, asset_id=asset_id, signature=bool(it.signature),
        ))

    gallery_ids: List[str] = []
    for i, photo in enumerate(spec.gallery, start=1):
        asset_id = add_asset(photo.url, "gallery", photo.alt or f"{name} {i}")
        if asset_id:
            gallery_ids.append(asset_id)
    # An uploaded photo marked as the hero, else the first upload no dish uses.
    for img in intake.uploaded_images:
        url = img.get("url") if isinstance(img, dict) else img
        label = str(img.get("name") or img.get("role") or "") if isinstance(img, dict) else ""
        if _is_url(url) and "hero" in label.lower():
            hero_id = add_asset(url, "hero", name)
            if hero_id:
                next(a for a in assets if a.id == hero_id).kind = "hero"
            break

    delivery_words = {"Delivery", "Penghantaran"}
    notices = [
        Notice(kind=("delivery" if b.title in delivery_words else b.kind), title=b.title[:40], text=b.text[:240])
        for b in spec.banners if b.kind in ("refill", "charge")
    ][:6]

    restaurant = Restaurant(
        name=name, cuisine="", language=language, description=description, wa_digits=wa_digits or "",
        phone_display=spec.phone_display if wa_digits else "", email=clean_text(intake.contact_email or "")[:120],
        address=address[:300], area=town_of(address)[:60], hours=(hours.text or "")[:200], is_24h=is_24h,
        socials=spec.socials, payment_methods=[m[:30] for m in spec.payment_methods][:8], show_prices=bool(intake.show_prices),
    )
    content = Content(
        restaurant=restaurant, menu=menu,
        reviews=[Review(text=t.text[:320], name=t.name[:40], rating=max(0, min(5, int(t.rating or 0)))) for t in spec.testimonials][:6],
        faqs=[Faq(question=f.question[:140], answer=f.answer[:400]) for f in spec.faqs][:8],
        promo=Promo(text=spec.promo.text[:200], detail=(spec.promo.detail or "")[:200]) if spec.promo else None,
        notices=notices, gallery=gallery_ids,
    )
    integrations = Integrations(
        whatsapp_ordering=bool(wa_digits), delivery=bool(intake.include_ecommerce), maps=bool(intake.include_maps),
        website_id=intake.website_id,
    )
    return content, assets, integrations


def spec_from_content(content: Content):
    """The composer's ``SiteSpec`` view of a document's content, so its
    copy guards (``suspicious``, ``unsupported_claim``) and its fallback
    copy apply to this pipeline unchanged."""
    from app.services.menu_fidelity import MenuItemSpec
    from app.services.sections.spec import SiteSpec

    r = content.restaurant
    items = [
        MenuItemSpec(name=it.name, price=(f"RM{it.price}" if it.price else ""), category=it.category, description=it.description)
        for it in content.menu
    ]
    return SiteSpec(
        business_name=r.name, vertical="food", language=r.language, description=r.description, wa_digits=r.wa_digits,
        phone_display=r.phone_display, email=r.email, address=r.address, hours=r.hours, is_24h=r.is_24h, items=items,
        show_prices=r.show_prices, payment_methods=list(r.payment_methods),
        delivery_available=any(n.kind == "delivery" for n in content.notices),
    )
