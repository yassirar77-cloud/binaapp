"""``SiteDocument``: the versioned, portable description of a restaurant site.

A site is DATA, never markup. The document says which approved sections a
page has, in which approved variant, with which validated props, dressed
in which design tokens; ``app.services.sitedoc.render`` turns that into
HTML with components this application wrote. Nothing in a document is
executed, and nothing in it can name a component, a class, a script or a
style the registry does not define.

Two halves, kept apart on purpose:

``content``   The restaurant's own facts: name, menu, prices, hours,
              address, WhatsApp number, reviews the merchant supplied. The
              application owns it. No model writes it and no generative
              edit may change it.
``theme`` +   What a concept is free to decide: tokens, section order,
``pages``     variants, copy. A model proposes these; ``repair`` validates
              or replaces every value before a document exists.

The JSON form uses camelCase keys (``schemaVersion``, ``restaurantId``)
so the same document can be read by a TypeScript editor; Python reads and
writes it through these models only.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

SCHEMA_VERSION = 1

# ---------------------------------------------------------------------------
# Scalars
# ---------------------------------------------------------------------------

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁠-⁤﻿]")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_URL_RE = re.compile(r"^https?://[^\s<>\"'`]+$", re.IGNORECASE)


def _hex(value: str) -> str:
    v = str(value or "").strip()
    if len(v) == 4 and v.startswith("#"):
        v = "#" + "".join(ch * 2 for ch in v[1:])
    if not _HEX_RE.match(v):
        raise ValueError("colour must be #RRGGBB")
    return v.upper()


def _ident(value: str) -> str:
    v = str(value or "").strip()
    if not _ID_RE.match(v):
        raise ValueError("id must be lowercase letters, digits, '-' or '_' (2-48 chars, starting with a letter)")
    return v


def clean_text(value: Any) -> str:
    """Plain text: control and invisible characters removed, runs of
    spaces collapsed, newlines kept. Text is always escaped at render, so
    markup in it is shown as written and never interpreted."""
    text = _CONTROL_RE.sub("", str(value or ""))
    text = "\n".join(_WS_RE.sub(" ", line).strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _line(value: Any) -> str:
    return clean_text(value).replace("\n", " ")


def _url(value: str) -> str:
    v = str(value or "").strip()
    if not _URL_RE.match(v) or len(v) > 2000:
        raise ValueError("asset url must be an http(s) URL")
    return v


HexColor = Annotated[str, AfterValidator(_hex)]
Ident = Annotated[str, AfterValidator(_ident)]
HttpUrl = Annotated[str, AfterValidator(_url)]


def _text(max_length: int, *, multiline: bool = False):
    def check(value: str) -> str:
        v = clean_text(value) if multiline else _line(value)
        if len(v) > max_length:
            raise ValueError(f"text longer than {max_length} characters")
        return v
    return Annotated[str, AfterValidator(check)]


Label = _text(40)
Heading = _text(90)
Sentence = _text(220)
Paragraph = _text(600, multiline=True)


class Model(BaseModel):
    """Base for everything in a document: unknown keys are an error, so a
    model cannot smuggle a property the renderer does not know."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid", validate_assignment=True)

    def to_json(self) -> Dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)


# ---------------------------------------------------------------------------
# Content: the restaurant's own facts (application-owned)
# ---------------------------------------------------------------------------

class MenuItem(Model):
    id: Ident
    name: _text(90)  # type: ignore[valid-type]
    #: Canonical decimal string, "9.50"; None = the merchant gave no price.
    price: Optional[str] = None
    unit: Optional[_text(12)] = None  # type: ignore[valid-type]
    category: _text(60) = ""  # type: ignore[valid-type]
    description: _text(400) = ""  # type: ignore[valid-type]
    asset_id: Optional[Ident] = None
    signature: bool = False

    @field_validator("price")
    @classmethod
    def _price(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return None
        try:
            dec = Decimal(str(v))
        except InvalidOperation as err:
            raise ValueError("price must be a decimal number") from err
        if dec < 0 or dec >= Decimal("1000000"):
            raise ValueError("price out of range")
        return f"{dec.quantize(Decimal('0.01'))}"


class Review(Model):
    """A review the merchant supplied. Never written by a model."""
    text: _text(320)  # type: ignore[valid-type]
    name: _text(40) = ""  # type: ignore[valid-type]
    rating: int = Field(default=0, ge=0, le=5)


class Faq(Model):
    question: _text(140)  # type: ignore[valid-type]
    answer: _text(400)  # type: ignore[valid-type]


class Promo(Model):
    text: _text(200)  # type: ignore[valid-type]
    detail: _text(200) = ""  # type: ignore[valid-type]


class Notice(Model):
    """A stated condition: a charge, a refill rule, a delivery fee."""
    kind: Literal["refill", "charge", "delivery", "note"] = "note"
    title: _text(40)  # type: ignore[valid-type]
    text: _text(240)  # type: ignore[valid-type]


class Restaurant(Model):
    name: _text(100)  # type: ignore[valid-type]
    cuisine: _text(40) = ""  # type: ignore[valid-type]
    language: Literal["ms", "en"] = "ms"
    #: The merchant's own description, verbatim. The source every claim in
    #: generated copy is checked against.
    description: _text(5000, multiline=True) = ""  # type: ignore[valid-type]
    wa_digits: str = Field(default="", pattern=r"^(\d{10,15})?$")
    phone_display: _text(24) = ""  # type: ignore[valid-type]
    email: _text(120) = ""  # type: ignore[valid-type]
    address: _text(300) = ""  # type: ignore[valid-type]
    area: _text(60) = ""  # type: ignore[valid-type]
    hours: _text(200) = ""  # type: ignore[valid-type]
    is_24h: bool = False
    socials: Dict[str, str] = Field(default_factory=dict)
    payment_methods: List[_text(30)] = Field(default_factory=list, max_length=8)  # type: ignore[valid-type]
    show_prices: bool = True

    @field_validator("socials")
    @classmethod
    def _socials(cls, v: Dict[str, str]) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for key, url in (v or {}).items():
            k = str(key).strip().lower()
            if k in ("instagram", "facebook", "tiktok") and _URL_RE.match(str(url or "").strip()):
                out[k] = str(url).strip()[:300]
        return out


class Content(Model):
    restaurant: Restaurant
    menu: List[MenuItem] = Field(default_factory=list, max_length=300)
    reviews: List[Review] = Field(default_factory=list, max_length=6)
    faqs: List[Faq] = Field(default_factory=list, max_length=8)
    promo: Optional[Promo] = None
    notices: List[Notice] = Field(default_factory=list, max_length=6)
    gallery: List[Ident] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def _unique_items(self) -> "Content":
        ids = [it.id for it in self.menu]
        if len(ids) != len(set(ids)):
            raise ValueError("menu item ids must be unique")
        return self

    def item(self, item_id: str) -> Optional[MenuItem]:
        return next((it for it in self.menu if it.id == item_id), None)

    def categories(self) -> List[str]:
        seen: List[str] = []
        for it in self.menu:
            if it.category not in seen:
                seen.append(it.category)
        return seen


# ---------------------------------------------------------------------------
# Assets and integrations (references only)
# ---------------------------------------------------------------------------

class Asset(Model):
    id: Ident
    kind: Literal["logo", "hero", "dish", "interior", "gallery"] = "gallery"
    url: HttpUrl
    alt: _text(160) = ""  # type: ignore[valid-type]
    source: Literal["upload", "generated", "library"] = "upload"
    #: A generated picture is decoration, not a photo of the real dish; the
    #: renderer labels it so.
    illustrative: bool = False
    width: Optional[int] = Field(default=None, ge=1, le=10000)
    height: Optional[int] = Field(default=None, ge=1, le=10000)

    @model_validator(mode="after")
    def _generated_is_illustrative(self) -> "Asset":
        if self.source == "generated" and not self.illustrative:
            object.__setattr__(self, "illustrative", True)
        return self


class Integrations(Model):
    """Which application features the site switches on. The features
    themselves (order totals, payments, delivery fees) live in the
    application and are never described here."""
    whatsapp_ordering: bool = True
    delivery: bool = False
    maps: bool = True
    website_id: Optional[str] = Field(default=None, max_length=64)


class PublishState(Model):
    status: Literal["draft", "published"] = "draft"
    version_id: Optional[str] = Field(default=None, max_length=64)
    published_at: Optional[str] = Field(default=None, max_length=40)
    subdomain: Optional[str] = Field(default=None, max_length=63)


# ---------------------------------------------------------------------------
# Theme: design tokens
# ---------------------------------------------------------------------------

WorldKey = Literal["mamak"]
RadiusToken = Literal["none", "soft", "round"]
BorderToken = Literal["none", "hairline", "ink"]
ShadowToken = Literal["none", "hard", "soft"]
RhythmToken = Literal["compact", "regular", "airy"]
MotifToken = Literal["none", "checker", "rule", "stripe"]
ImageToken = Literal["plain", "frame", "arch"]
ScaleToken = Literal["compact", "regular", "dramatic"]
CaseToken = Literal["normal", "upper"]


class Palette(Model):
    """Eight roles. ``tokens.resolve`` repairs contrast between them and
    derives every other colour, so a section never checks its own."""
    bg: HexColor
    surface: HexColor
    ink: HexColor
    muted: HexColor
    primary: HexColor
    accent: HexColor
    #: The dark (or brand-coloured) block some sections sit on, and its text.
    band: HexColor
    on_band: HexColor


class Typography(Model):
    display: _text(40)  # type: ignore[valid-type]
    body: _text(40)  # type: ignore[valid-type]
    scale: ScaleToken = "regular"
    display_case: CaseToken = "normal"

    @model_validator(mode="after")
    def _approved_fonts(self) -> "Typography":
        from app.services.sitedoc.tokens import FONTS
        for role in ("display", "body"):
            name = getattr(self, role)
            meta = FONTS.get(name)
            if not meta:
                raise ValueError(f"font {name!r} is not in the approved library")
            if role not in meta["roles"]:
                raise ValueError(f"font {name!r} is not approved as a {role} face")
        return self


class Shape(Model):
    radius: RadiusToken = "soft"
    border: BorderToken = "hairline"
    shadow: ShadowToken = "none"


class Theme(Model):
    world: WorldKey = "mamak"
    #: The concept direction inside the world this theme was built from.
    direction: Ident
    palette: Palette
    typography: Typography
    shape: Shape = Field(default_factory=Shape)
    rhythm: RhythmToken = "regular"
    motif: MotifToken = "none"
    image: ImageToken = "plain"


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

class SectionStyle(Model):
    """The only style a section may override: which of the theme's own
    surfaces it sits on and how much room it takes. No free CSS."""
    tone: Optional[Literal["page", "surface", "band", "accent"]] = None
    spacing: Optional[RhythmToken] = None


class SectionBase(Model):
    id: Ident
    style: SectionStyle = Field(default_factory=SectionStyle)
    hidden: bool = False


class HeaderProps(Model):
    tagline: Label = ""
    show_order_button: bool = True


class HeaderSection(SectionBase):
    type: Literal["header"] = "header"
    variant: Literal["marquee", "masthead", "orderbar"] = "orderbar"
    props: HeaderProps = Field(default_factory=HeaderProps)


class HeroProps(Model):
    eyebrow: Label = ""
    headline: Heading
    subheadline: Sentence = ""
    asset_id: Optional[Ident] = None
    #: Up to four of the restaurant's own items shown in the hero.
    item_ids: List[Ident] = Field(default_factory=list, max_length=4)


class HeroSection(SectionBase):
    type: Literal["hero"] = "hero"
    variant: Literal["signboard", "editorial", "counter"] = "counter"
    props: HeroProps


class FeaturedProps(Model):
    heading: Heading = ""
    lead: Sentence = ""
    item_ids: List[Ident] = Field(default_factory=list, max_length=6)


class FeaturedSection(SectionBase):
    type: Literal["featured"] = "featured"
    variant: Literal["tiles", "ledger", "rail"] = "tiles"
    props: FeaturedProps = Field(default_factory=FeaturedProps)


class MenuProps(Model):
    heading: Heading = ""
    lead: Sentence = ""
    show_descriptions: bool = True


class MenuSection(SectionBase):
    type: Literal["menu"] = "menu"
    variant: Literal["board", "editorial", "cards"] = "cards"
    props: MenuProps = Field(default_factory=MenuProps)


class PromoProps(Model):
    label: Label = ""


class PromoSection(SectionBase):
    type: Literal["promo"] = "promo"
    variant: Literal["band", "ticket"] = "band"
    props: PromoProps = Field(default_factory=PromoProps)


class StoryProps(Model):
    heading: Heading = ""
    paragraphs: List[Paragraph] = Field(default_factory=list, max_length=3)
    pull_quote: Sentence = ""
    asset_id: Optional[Ident] = None


class StorySection(SectionBase):
    type: Literal["story"] = "story"
    variant: Literal["columns", "pullquote"] = "columns"
    props: StoryProps = Field(default_factory=StoryProps)


class GalleryProps(Model):
    heading: Heading = ""
    asset_ids: List[Ident] = Field(default_factory=list, max_length=8)


class GallerySection(SectionBase):
    type: Literal["gallery"] = "gallery"
    variant: Literal["grid", "strip"] = "grid"
    props: GalleryProps = Field(default_factory=GalleryProps)


class ReviewsProps(Model):
    heading: Heading = ""


class ReviewsSection(SectionBase):
    type: Literal["reviews"] = "reviews"
    variant: Literal["quotes", "wall"] = "quotes"
    props: ReviewsProps = Field(default_factory=ReviewsProps)


class HoursProps(Model):
    heading: Heading = ""


class HoursSection(SectionBase):
    type: Literal["hours"] = "hours"
    variant: Literal["plaque", "inline"] = "plaque"
    props: HoursProps = Field(default_factory=HoursProps)


class LocationProps(Model):
    heading: Heading = ""
    note: Sentence = ""


class LocationSection(SectionBase):
    type: Literal["location"] = "location"
    variant: Literal["map_split", "address_card"] = "map_split"
    props: LocationProps = Field(default_factory=LocationProps)


class DeliveryProps(Model):
    heading: Heading = ""


class DeliverySection(SectionBase):
    type: Literal["delivery"] = "delivery"
    variant: Literal["band", "steps"] = "band"
    props: DeliveryProps = Field(default_factory=DeliveryProps)


class FaqProps(Model):
    heading: Heading = ""


class FaqSection(SectionBase):
    type: Literal["faq"] = "faq"
    variant: Literal["accordion", "columns"] = "accordion"
    props: FaqProps = Field(default_factory=FaqProps)


class CtaProps(Model):
    heading: Heading = ""
    body: Sentence = ""


class CtaSection(SectionBase):
    type: Literal["cta"] = "cta"
    variant: Literal["band", "split"] = "band"
    props: CtaProps = Field(default_factory=CtaProps)


class FooterProps(Model):
    closing_line: Sentence = ""


class FooterSection(SectionBase):
    type: Literal["footer"] = "footer"
    variant: Literal["columns", "minimal"] = "columns"
    props: FooterProps = Field(default_factory=FooterProps)


class WhatsAppFabProps(Model):
    label: Label = ""


class WhatsAppFabSection(SectionBase):
    type: Literal["whatsapp_fab"] = "whatsapp_fab"
    variant: Literal["bar", "bubble"] = "bar"
    props: WhatsAppFabProps = Field(default_factory=WhatsAppFabProps)


Section = Annotated[
    Union[
        HeaderSection, HeroSection, FeaturedSection, MenuSection, PromoSection, StorySection, GallerySection,
        ReviewsSection, HoursSection, LocationSection, DeliverySection, FaqSection, CtaSection, FooterSection,
        WhatsAppFabSection,
    ],
    Field(discriminator="type"),
]

#: type → section model. The single list of what a document may contain.
SECTION_MODELS: Dict[str, type] = {
    "header": HeaderSection, "hero": HeroSection, "featured": FeaturedSection, "menu": MenuSection,
    "promo": PromoSection, "story": StorySection, "gallery": GallerySection, "reviews": ReviewsSection,
    "hours": HoursSection, "location": LocationSection, "delivery": DeliverySection, "faq": FaqSection,
    "cta": CtaSection, "footer": FooterSection, "whatsapp_fab": WhatsAppFabSection,
}
SECTION_TYPES = tuple(SECTION_MODELS)
#: At most one of each of these on a page.
SINGLETON_TYPES = ("header", "hero", "menu", "promo", "reviews", "hours", "location", "delivery", "faq", "footer", "whatsapp_fab")
MAX_SECTIONS = 24


def variants_of(section_type: str) -> tuple:
    """The approved variants of a section type, default first."""
    model = SECTION_MODELS[section_type]
    field = model.model_fields["variant"]
    values = tuple(field.annotation.__args__)
    default = field.default
    return (default,) + tuple(v for v in values if v != default)


class Page(Model):
    id: Ident = "home"
    path: str = Field(default="/", pattern=r"^/[a-z0-9/_-]{0,60}$")
    title: _text(120) = ""  # type: ignore[valid-type]
    sections: List[Section] = Field(default_factory=list, max_length=MAX_SECTIONS)

    @model_validator(mode="after")
    def _structure(self) -> "Page":
        ids = [s.id for s in self.sections]
        if len(ids) != len(set(ids)):
            raise ValueError("section ids must be unique within a page")
        for kind in SINGLETON_TYPES:
            if sum(1 for s in self.sections if s.type == kind) > 1:
                raise ValueError(f"a page has at most one {kind} section")
        return self

    def section(self, section_id: str) -> Optional[Any]:
        return next((s for s in self.sections if s.id == section_id), None)

    def first(self, section_type: str) -> Optional[Any]:
        return next((s for s in self.sections if s.type == section_type), None)


class Seo(Model):
    title: _text(70) = ""  # type: ignore[valid-type]
    description: _text(170) = ""  # type: ignore[valid-type]
    og_asset_id: Optional[Ident] = None


class Concept(Model):
    """Which creative direction produced this document, in words a
    restaurant owner can choose between."""
    key: Ident
    name: _text(40)  # type: ignore[valid-type]
    rationale: _text(280) = ""  # type: ignore[valid-type]


class SiteDocument(Model):
    schema_version: Literal[1] = SCHEMA_VERSION
    restaurant_id: Optional[str] = Field(default=None, max_length=64)
    concept: Concept
    theme: Theme
    content: Content
    pages: List[Page] = Field(min_length=1, max_length=6)
    seo: Seo = Field(default_factory=Seo)
    assets: List[Asset] = Field(default_factory=list, max_length=60)
    integrations: Integrations = Field(default_factory=Integrations)
    publish: PublishState = Field(default_factory=PublishState)

    @model_validator(mode="after")
    def _references(self) -> "SiteDocument":
        asset_ids = [a.id for a in self.assets]
        if len(asset_ids) != len(set(asset_ids)):
            raise ValueError("asset ids must be unique")
        known_assets = set(asset_ids)
        known_items = {it.id for it in self.content.menu}
        paths = [p.path for p in self.pages]
        if len(paths) != len(set(paths)):
            raise ValueError("page paths must be unique")
        for it in self.content.menu:
            if it.asset_id and it.asset_id not in known_assets:
                raise ValueError(f"menu item {it.id} references unknown asset {it.asset_id}")
        for asset_id in self.content.gallery:
            if asset_id not in known_assets:
                raise ValueError(f"gallery references unknown asset {asset_id}")
        if self.seo.og_asset_id and self.seo.og_asset_id not in known_assets:
            raise ValueError("seo.ogAssetId references an unknown asset")
        for page in self.pages:
            for section in page.sections:
                props = section.props
                for ref in _asset_refs(props):
                    if ref not in known_assets:
                        raise ValueError(f"section {section.id} references unknown asset {ref}")
                for ref in getattr(props, "item_ids", None) or []:
                    if ref not in known_items:
                        raise ValueError(f"section {section.id} references unknown menu item {ref}")
        return self

    @property
    def home(self) -> Page:
        return self.pages[0]

    def asset(self, asset_id: Optional[str]) -> Optional[Asset]:
        if not asset_id:
            return None
        return next((a for a in self.assets if a.id == asset_id), None)


def _asset_refs(props: Any) -> List[str]:
    refs: List[str] = []
    single = getattr(props, "asset_id", None)
    if single:
        refs.append(single)
    refs.extend(getattr(props, "asset_ids", None) or [])
    return refs


def parse_document(data: Any) -> SiteDocument:
    """Stored JSON → a validated document. Raises ``pydantic.ValidationError``
    for anything the schema does not allow."""
    if isinstance(data, SiteDocument):
        return data
    return SiteDocument.model_validate(data)
