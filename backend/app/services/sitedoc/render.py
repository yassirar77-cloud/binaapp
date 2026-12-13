"""The controlled renderer: ``SiteDocument`` → one static HTML page.

Every tag on the page is written by a function in this file. A document
chooses among them (section type + variant) and fills them (validated
props, the restaurant's own content); it cannot add to them. All text is
escaped, every URL comes from a validated asset or is built here, and the
only script on the page is the fixed one at the bottom of this module.

WhatsApp links, prices and the order message are application code:
``order_link`` / ``default_prefill`` / ``format_price`` are the same
helpers the existing composer and ordering flow use.
"""

from __future__ import annotations

import html as _html
import json
import re
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote, quote_plus

from app.services.sections.render import ICONS
from app.services.sitedoc import tokens
from app.services.sitedoc.css import BASE_CSS
from app.services.sitedoc.schema import MenuItem, Page, SiteDocument

RENDERER_MARKER = "binaapp-sitedoc"
RENDERER_VERSION = "1"

AI_LABEL = {"ms": "Gambar hiasan", "en": "Image for illustration"}

STRINGS: Dict[str, Dict[str, str]] = {
    "ms": {
        "skip": "Terus ke kandungan", "nav": "Navigasi utama", "open_nav": "Buka menu navigasi",
        "menu": "Menu", "story": "Cerita", "reviews": "Ulasan", "location": "Lokasi", "faq": "Soalan", "hours": "Waktu",
        "order": "Pesan", "order_wa": "Pesan di WhatsApp", "see_menu": "Lihat menu", "call": "Telefon",
        "from_menu": "Dari menu kami", "see_all": "Lihat semua {n} pilihan", "in_menu": "Dalam menu",
        "choices": "{n} pilihan", "more": "Lain-lain", "order_item": "Pesan {name} di WhatsApp",
        "ask_price": "Tanya harga", "menu_heading": "Menu", "featured_heading": "Pilihan dari dapur",
        "story_heading": "Tentang kami", "gallery_heading": "Galeri", "reviews_heading": "Kata pelanggan",
        "hours_heading": "Waktu operasi", "open_24h": "Buka 24 jam", "every_day": "Setiap hari",
        "location_heading": "Lokasi", "open_maps": "Buka di Google Maps", "waze": "Waze", "map_title": "Peta lokasi {name}",
        "delivery_heading": "Penghantaran", "how_heading": "Cara memesan", "faq_heading": "Soalan lazim",
        "step1_t": "Pilih hidangan", "step1_b": "Lihat menu dan harga di halaman ini.",
        "step2_t": "Tekan Pesan", "step2_b": "WhatsApp terbuka dengan nama hidangan sudah ditulis.",
        "step3_t": "Hantar mesej", "step3_b": "Hantar pesanan terus kepada kedai melalui WhatsApp.",
        "cta_heading": "Lapar? Pesan sekarang.", "cta_body": "Hantar pesanan terus melalui WhatsApp.",
        "promo_label": "Promosi", "claim": "Tuntut promosi", "claim_text": "Assalamualaikum, saya nak tuntut promosi:",
        "contact": "Hubungi", "address": "Alamat", "payment": "Bayaran", "follow": "Ikuti kami", "pages": "Halaman",
        "rights": "Hak cipta terpelihara.", "built": "Dibina dengan BinaApp", "stars": "{n} daripada 5 bintang",
        "signature": "Istimewa", "top": "Kembali ke atas", "whatsapp": "WhatsApp",
        "cod": "Tunai", "qr": "QR / DuitNow", "online": "Perbankan dalam talian", "ewallet": "E-dompet",
    },
    "en": {
        "skip": "Skip to content", "nav": "Main navigation", "open_nav": "Open navigation menu",
        "menu": "Menu", "story": "Story", "reviews": "Reviews", "location": "Location", "faq": "Questions", "hours": "Hours",
        "order": "Order", "order_wa": "Order on WhatsApp", "see_menu": "See the menu", "call": "Call",
        "from_menu": "From our menu", "see_all": "See all {n} items", "in_menu": "On the menu",
        "choices": "{n} items", "more": "More", "order_item": "Order {name} on WhatsApp",
        "ask_price": "Ask for price", "menu_heading": "Menu", "featured_heading": "From the kitchen",
        "story_heading": "About us", "gallery_heading": "Gallery", "reviews_heading": "What customers say",
        "hours_heading": "Opening hours", "open_24h": "Open 24 hours", "every_day": "Every day",
        "location_heading": "Location", "open_maps": "Open in Google Maps", "waze": "Waze", "map_title": "Map showing {name}",
        "delivery_heading": "Delivery", "how_heading": "How to order", "faq_heading": "Common questions",
        "step1_t": "Choose a dish", "step1_b": "See the menu and prices on this page.",
        "step2_t": "Tap Order", "step2_b": "WhatsApp opens with the dish name already written.",
        "step3_t": "Send the message", "step3_b": "Your order goes straight to the restaurant on WhatsApp.",
        "cta_heading": "Hungry? Order now.", "cta_body": "Send your order straight through WhatsApp.",
        "promo_label": "Promotion", "claim": "Claim this offer", "claim_text": "Hi, I would like to claim this offer:",
        "contact": "Contact", "address": "Address", "payment": "Payment", "follow": "Follow us", "pages": "Pages",
        "rights": "All rights reserved.", "built": "Built with BinaApp", "stars": "{n} out of 5 stars",
        "signature": "Signature", "top": "Back to top", "whatsapp": "WhatsApp",
        "cod": "Cash", "qr": "QR / DuitNow", "online": "Online banking", "ewallet": "E-wallet",
    },
}

#: section type → the anchor its root element carries.
ANCHORS = {"menu": "menu", "story": "cerita", "reviews": "ulasan", "location": "lokasi", "faq": "soalan", "hours": "waktu",
           "featured": "pilihan", "gallery": "galeri", "delivery": "penghantaran", "cta": "pesan", "promo": "promosi"}
NAV_ORDER = ("menu", "story", "reviews", "faq", "location")


def esc(value) -> str:
    return _html.escape(str(value if value is not None else ""), quote=True)


def icon(name: str) -> str:
    return ICONS.get(name, "")


def slug(text: str, fallback: str = "x") -> str:
    out = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return out[:40] or fallback


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------

@dataclass
class Ctx:
    doc: SiteDocument
    page: Page
    mode: str = "preview"
    t: Dict[str, str] = field(default_factory=dict)
    lang: str = "ms"
    wa: str = ""
    site_prefill: str = ""
    item_prefill: str = ""
    present: Dict[str, str] = field(default_factory=dict)   # section type → anchor, for visible sections

    @property
    def r(self):
        return self.doc.content.restaurant

    @property
    def content(self):
        return self.doc.content

    def asset(self, asset_id: Optional[str]):
        return self.doc.asset(asset_id)

    def items(self, ids: Sequence[str]) -> List[MenuItem]:
        out = []
        for item_id in ids:
            it = self.content.item(item_id)
            if it is not None:
                out.append(it)
        return out

    # --- links built by the application --------------------------------
    def wa_site(self) -> str:
        return f"https://wa.me/{self.wa}?text={quote(self.site_prefill, safe='')}" if self.wa else ""

    def wa_item(self, item: MenuItem) -> str:
        if not self.wa:
            return ""
        from app.services.menu_fidelity import order_link
        return order_link(self.wa, self.item_prefill, item.name)

    def wa_text(self, text: str) -> str:
        return f"https://wa.me/{self.wa}?text={quote(text, safe='')}" if self.wa else ""

    def tel(self) -> str:
        return f"tel:+{self.wa}" if self.wa else ""

    def maps_url(self) -> str:
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(self.r.address)}" if self.r.address else ""

    def waze_url(self) -> str:
        return f"https://waze.com/ul?q={quote_plus(self.r.address)}&navigate=yes" if self.r.address else ""

    def hours_label(self) -> str:
        if self.r.is_24h:
            return self.t["open_24h"]
        return self.r.hours


def _context(doc: SiteDocument, page: Page, mode: str) -> Ctx:
    from app.services.whatsapp_prefill import default_prefill, item_prefill
    lang = doc.content.restaurant.language
    wa = doc.content.restaurant.wa_digits if doc.integrations.whatsapp_ordering else ""
    ctx = Ctx(
        doc=doc, page=page, mode=mode, t=STRINGS[lang], lang=lang, wa=wa,
        site_prefill=default_prefill(lang, "food"), item_prefill=item_prefill(lang, "food"),
    )
    for section in page.sections:
        if not section.hidden and section.type in ANCHORS and _has_material(ctx, section):
            ctx.present.setdefault(section.type, ANCHORS[section.type])
    return ctx


def _has_material(ctx: Ctx, section) -> bool:
    """Whether the restaurant gave what this section shows. A section with
    nothing true to show renders nothing - never a placeholder."""
    c, r = ctx.content, ctx.r
    kind = section.type
    if kind == "menu":
        return bool(c.menu)
    if kind == "featured":
        return bool(ctx.items(section.props.item_ids))
    if kind == "promo":
        return c.promo is not None
    if kind == "story":
        return bool(section.props.paragraphs)
    if kind == "gallery":
        return len([a for a in section.props.asset_ids if ctx.asset(a)]) >= 2
    if kind == "reviews":
        return bool(c.reviews)
    if kind == "hours":
        return bool(r.hours or r.is_24h)
    if kind == "location":
        return bool(r.address)
    if kind == "delivery":
        return any(n.kind == "delivery" for n in c.notices) or (section.variant == "steps" and bool(ctx.wa))
    if kind == "faq":
        return len(c.faqs) >= 2
    if kind == "cta":
        return bool(ctx.wa)
    if kind == "whatsapp_fab":
        return bool(ctx.wa)
    return True


# ---------------------------------------------------------------------------
# Shared pieces
# ---------------------------------------------------------------------------

def _price(ctx: Ctx, item: MenuItem) -> str:
    if not ctx.r.show_prices or item.price is None:
        return ""
    unit = f'<span class="sd-price__unit">/{esc(item.unit)}</span>' if item.unit else ""
    return f'<span class="sd-price"><span class="sd-price__cur">RM</span>{esc(item.price)}{unit}</span>'


def _price_text(ctx: Ctx, item: MenuItem) -> str:
    if not ctx.r.show_prices or item.price is None:
        return ""
    return f"RM{item.price}" + (f"/{item.unit}" if item.unit else "")


def _order_label(ctx: Ctx, item: MenuItem) -> str:
    label = ctx.t["order_item"].format(name=item.name)
    price = _price_text(ctx, item)
    return f"{label}, {price}" if price else label


def _img(ctx: Ctx, asset, *, cls: str = "", sizes: str = "100vw", eager: bool = False) -> str:
    if asset is None:
        return ""
    dims = f' width="{asset.width}" height="{asset.height}"' if asset.width and asset.height else ""
    loading = ' fetchpriority="high"' if eager else ' loading="lazy"'
    label = f'<span class="sd-figure__note">{esc(AI_LABEL[ctx.lang])}</span>' if asset.illustrative else ""
    return (
        f'<span class="sd-figure {cls}"><img src="{esc(asset.url)}" alt="{esc(asset.alt)}"{dims}{loading} decoding="async" '
        f'sizes="{esc(sizes)}">{label}</span>'
    )


def _btn(label: str, href: str, *, kind: str = "primary", icon_name: str = "", external: bool = False, extra: str = "") -> str:
    if not href:
        return ""
    ext = ' target="_blank" rel="noopener"' if external else ""
    ico = f'<span class="sd-ico">{icon(icon_name)}</span>' if icon_name else ""
    return f'<a class="sd-btn sd-btn--{kind}" href="{esc(href)}"{ext}{extra}>{ico}<span>{esc(label)}</span></a>'


def _order_btn(ctx: Ctx, *, kind: str = "primary", label: Optional[str] = None) -> str:
    return _btn(label or ctx.t["order_wa"], ctx.wa_site(), kind=kind, icon_name="whatsapp", external=True)


def _menu_btn(ctx: Ctx, *, kind: str = "ghost") -> str:
    if "menu" not in ctx.present:
        return ""
    return _btn(ctx.t["see_menu"], "#menu", kind=kind, icon_name="arrow")


def _head(ctx: Ctx, heading: str, lead: str = "", *, kicker: str = "") -> str:
    if not heading and not lead:
        return ""
    k = f'<p class="sd-kicker">{esc(kicker)}</p>' if kicker else ""
    h = f'<h2 class="sd-h2">{esc(heading)}</h2>' if heading else ""
    p = f'<p class="sd-lead">{esc(lead)}</p>' if lead else ""
    return f'<div class="sd-head">{k}{h}{p}</div>'


def _nav_links(ctx: Ctx) -> List[Tuple[str, str]]:
    return [(ctx.t[kind], f"#{ctx.present[kind]}") for kind in NAV_ORDER if kind in ctx.present]


def _brand(ctx: Ctx) -> str:
    logo = next((a for a in ctx.doc.assets if a.kind == "logo"), None)
    mark = (
        f'<img class="sd-brand__logo" src="{esc(logo.url)}" alt="" width="40" height="40" decoding="async">' if logo else ""
    )
    return f'<a class="sd-brand" href="#top">{mark}<span class="sd-brand__name">{esc(ctx.r.name)}</span></a>'


def _drawer(ctx: Ctx) -> str:
    links = "".join(f'<li><a href="{esc(h)}">{esc(label)}</a></li>' for label, h in _nav_links(ctx))
    order = f"<li>{_order_btn(ctx)}</li>" if ctx.wa else ""
    return (
        f'<details class="sd-drawer"><summary aria-label="{esc(ctx.t["open_nav"])}"><span class="sd-ico">{icon("menu")}</span></summary>'
        f'<nav class="sd-drawer__panel" aria-label="{esc(ctx.t["nav"])}"><ul>{links}{order}</ul></nav></details>'
    )


def _nav(ctx: Ctx) -> str:
    links = "".join(f'<li><a href="{esc(h)}">{esc(label)}</a></li>' for label, h in _nav_links(ctx))
    return f'<nav class="sd-nav" aria-label="{esc(ctx.t["nav"])}"><ul>{links}</ul></nav>' if links else ""


def _facts(ctx: Ctx) -> List[Tuple[str, str]]:
    """(icon, text) for the facts the restaurant gave: hours, area, phone."""
    out: List[Tuple[str, str]] = []
    hours = ctx.hours_label()
    if hours:
        out.append(("clock", hours))
    if ctx.r.area:
        out.append(("pin", ctx.r.area))
    if ctx.r.phone_display:
        out.append(("phone", ctx.r.phone_display))
    return out


def _groups(ctx: Ctx) -> List[Tuple[str, List[MenuItem]]]:
    named = [c for c in ctx.content.categories() if c]
    groups: List[Tuple[str, List[MenuItem]]] = []
    for cat in ctx.content.categories():
        label = cat or (ctx.t["more"] if named else "")
        groups.append((label, [it for it in ctx.content.menu if it.category == cat]))
    return groups


def _stars(ctx: Ctx, rating: int) -> str:
    if not rating:
        return ""
    stars = "".join(f'<span class="sd-ico{" is-off" if i >= rating else ""}">{icon("star")}</span>' for i in range(5))
    return f'<p class="sd-stars" role="img" aria-label="{esc(ctx.t["stars"].format(n=rating))}">{stars}</p>'


# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------

def render_header(ctx: Ctx, s) -> str:
    v = s.variant
    order = _order_btn(ctx, label=ctx.t["order"]) if (s.props.show_order_button and ctx.wa) else ""
    facts = _facts(ctx)
    if v == "marquee":
        ticker = "".join(f"<li>{esc(text)}</li>" for _i, text in facts)
        tagline = f"<li>{esc(s.props.tagline)}</li>" if s.props.tagline else ""
        strip = f'<ul class="sd-ticker">{ticker}{tagline}</ul>' if (ticker or tagline) else ""
        return f'{strip}<div class="sd-wrap sd-header__bar">{_brand(ctx)}{_nav(ctx)}<div class="sd-header__end">{order}{_drawer(ctx)}</div></div>'
    if v == "masthead":
        left = esc(ctx.r.area or s.props.tagline)
        right = esc(ctx.hours_label())
        return (
            f'<div class="sd-wrap"><div class="sd-masthead__meta"><span>{left}</span><span>{right}</span></div>'
            f'<div class="sd-masthead__row">{_brand(ctx)}<div class="sd-header__end">{order}{_drawer(ctx)}</div></div>'
            f"{_nav(ctx)}</div>"
        )
    chip = f'<span class="sd-chip"><span class="sd-ico">{icon("clock")}</span>{esc(facts[0][1])}</span>' if facts and facts[0][0] == "clock" else ""
    return f'<div class="sd-wrap sd-header__bar">{_brand(ctx)}{chip}{_nav(ctx)}<div class="sd-header__end">{order}{_drawer(ctx)}</div></div>'


# ---------------------------------------------------------------------------
# Hero
# ---------------------------------------------------------------------------

def _headline_len(text: str) -> str:
    n = len(text)
    return "short" if n <= 18 else ("medium" if n <= 36 else "long")


def _hero_items(ctx: Ctx, s, limit: int) -> List[MenuItem]:
    items = ctx.items(s.props.item_ids)[:limit]
    return items


def _board(ctx: Ctx, items: Sequence[MenuItem], *, label: str) -> str:
    if not items:
        return ""
    rows = "".join(
        f'<li class="sd-leader"><span class="sd-leader__name">{esc(it.name)}</span><span class="sd-leader__dots" aria-hidden="true"></span>{_price(ctx, it)}</li>'
        for it in items
    )
    more = ""
    if "menu" in ctx.present and len(ctx.content.menu) > len(items):
        more = f'<a class="sd-link" href="#menu">{esc(ctx.t["see_all"].format(n=len(ctx.content.menu)))}<span class="sd-ico">{icon("arrow")}</span></a>'
    return f'<aside class="sd-board"><p class="sd-board__label">{esc(label)}</p><ul>{rows}</ul>{more}</aside>'


def render_hero(ctx: Ctx, s) -> str:
    p, v = s.props, s.variant
    photo = ctx.asset(p.asset_id)
    eyebrow = f'<p class="sd-eyebrow">{esc(p.eyebrow)}</p>' if p.eyebrow else ""
    title = f'<h1 class="sd-hero__title" data-len="{_headline_len(p.headline)}">{esc(p.headline)}</h1>'
    sub = f'<p class="sd-hero__sub">{esc(p.subheadline)}</p>' if p.subheadline else ""
    ctas = f'<div class="sd-cta-row">{_order_btn(ctx)}{_menu_btn(ctx)}</div>'
    if v == "signboard":
        figure = _img(ctx, photo, cls="sd-hero__photo", sizes="(min-width: 900px) 40vw, 100vw", eager=True)
        board = _board(ctx, _hero_items(ctx, s, 4), label=ctx.t["from_menu"])
        side = f'<div class="sd-hero__side">{figure}{board}</div>' if (figure or board) else ""
        return (
            f'<div class="sd-wrap">{eyebrow}{title}<div class="sd-hero__grid"><div class="sd-hero__copy">{sub}{ctas}</div>{side}</div></div>'
            '<div class="sd-motif" aria-hidden="true"></div>'
        )
    if v == "editorial":
        if photo:
            side = _img(ctx, photo, cls="sd-hero__photo", sizes="(min-width: 900px) 42vw, 100vw", eager=True)
        else:
            rows = "".join(
                f'<li><span class="sd-index__name">{esc(label or ctx.t["menu"])}</span><span class="sd-index__n">{esc(ctx.t["choices"].format(n=len(items)))}</span></li>'
                for label, items in _groups(ctx)[:6]
            )
            side = (
                f'<aside class="sd-index"><p class="sd-board__label">{esc(ctx.t["in_menu"])}</p><ol>{rows}</ol></aside>' if rows else ""
            )
        facts = "".join(
            f'<li><span class="sd-ico">{icon(name)}</span><span>{esc(text)}</span></li>' for name, text in _facts(ctx)
        )
        strip = f'<ul class="sd-hero__facts">{facts}</ul>' if facts else ""
        return (
            f'<div class="sd-wrap"><div class="sd-hero__grid"><div class="sd-hero__copy">{eyebrow}{title}{sub}{ctas}</div>'
            f'<div class="sd-hero__side">{side}</div></div>{strip}</div>'
        )
    # counter
    chips = "".join(
        f'<li class="sd-chip"><span class="sd-ico">{icon(name)}</span>{esc(text)}</li>' for name, text in _facts(ctx)[:2]
    )
    chip_row = f'<ul class="sd-chips">{chips}</ul>' if chips else ""
    cards = "".join(_dish_card(ctx, it) for it in _hero_items(ctx, s, 4))
    rail = f'<div class="sd-hero__side"><p class="sd-board__label">{esc(ctx.t["from_menu"])}</p><ul class="sd-rail">{cards}</ul></div>' if cards else ""
    figure = _img(ctx, photo, cls="sd-hero__photo", sizes="(min-width: 900px) 44vw, 100vw", eager=True) if photo and not cards else ""
    side = rail or (f'<div class="sd-hero__side">{figure}</div>' if figure else "")
    return f'<div class="sd-wrap sd-hero__grid"><div class="sd-hero__copy">{chip_row}{eyebrow}{title}{sub}{ctas}</div>{side}</div>'


def _dish_card(ctx: Ctx, it: MenuItem, *, tag: str = "li") -> str:
    photo = ctx.asset(it.asset_id)
    media = _img(ctx, photo, cls="sd-dish__photo", sizes="(min-width: 900px) 20vw, 60vw") if photo else ""
    cat = f'<span class="sd-dish__cat">{esc(it.category)}</span>' if it.category else ""
    desc = f'<span class="sd-dish__desc">{esc(it.description)}</span>' if it.description else ""
    href = ctx.wa_item(it)
    action = (
        f'<a class="sd-dish__order" href="{esc(href)}" target="_blank" rel="noopener" aria-label="{esc(_order_label(ctx, it))}">'
        f'<span>{esc(ctx.t["order"])}</span><span class="sd-ico">{icon("arrow")}</span></a>' if href else ""
    )
    return (
        f'<{tag} class="sd-dish{" has-photo" if photo else ""}">{media}<div class="sd-dish__body">{cat}'
        f'<span class="sd-dish__name">{esc(it.name)}</span>{desc}</div><div class="sd-dish__foot">{_price(ctx, it)}{action}</div></{tag}>'
    )


# ---------------------------------------------------------------------------
# Featured dishes
# ---------------------------------------------------------------------------

def render_featured(ctx: Ctx, s) -> str:
    items = ctx.items(s.props.item_ids)
    head = _head(ctx, s.props.heading or ctx.t["featured_heading"], s.props.lead)
    if s.variant == "ledger":
        rows = ""
        for it in items:
            href = ctx.wa_item(it)
            desc = f'<span class="sd-ledger__desc">{esc(it.description)}</span>' if it.description else ""
            order = (
                f'<a class="sd-link" href="{esc(href)}" target="_blank" rel="noopener" aria-label="{esc(_order_label(ctx, it))}">'
                f'{esc(ctx.t["order"])}<span class="sd-ico">{icon("arrow")}</span></a>' if href else ""
            )
            rows += (
                f'<li class="sd-ledger__row"><div><span class="sd-ledger__name">{esc(it.name)}</span>{desc}</div>'
                f'<div class="sd-ledger__end">{_price(ctx, it)}{order}</div></li>'
            )
        return f'<div class="sd-wrap">{head}<ul class="sd-ledger">{rows}</ul></div>'
    if s.variant == "rail":
        cards = "".join(_dish_card(ctx, it) for it in items)
        return f'<div class="sd-wrap">{head}</div><div class="sd-wrap sd-wrap--bleed"><ul class="sd-rail">{cards}</ul></div>'
    tiles = ""
    for i, it in enumerate(items, start=1):
        href = ctx.wa_item(it)
        photo = ctx.asset(it.asset_id)
        media = _img(ctx, photo, cls="sd-tile__photo", sizes="(min-width: 900px) 30vw, 100vw") if photo else ""
        desc = f'<p class="sd-tile__desc">{esc(it.description)}</p>' if it.description else ""
        order = (
            f'<a class="sd-link" href="{esc(href)}" target="_blank" rel="noopener" aria-label="{esc(_order_label(ctx, it))}">'
            f'{esc(ctx.t["order"])}<span class="sd-ico">{icon("arrow")}</span></a>' if href else ""
        )
        tiles += (
            f'<li class="sd-tile">{media}<span class="sd-tile__n" aria-hidden="true">{i:02d}</span>'
            f'<h3 class="sd-tile__name">{esc(it.name)}</h3>{desc}<div class="sd-tile__foot">{_price(ctx, it)}{order}</div></li>'
        )
    return f'<div class="sd-wrap">{head}<ul class="sd-tiles" data-count="{len(items)}">{tiles}</ul></div>'


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

def _cat_links(ctx: Ctx, groups) -> str:
    named = [(i, label) for i, (label, _items) in enumerate(groups, start=1) if label]
    if len(named) < 3:
        return ""
    links = "".join(f'<li><a href="#menu-{i}">{esc(label)}</a></li>' for i, label in named)
    return f'<nav class="sd-cats" aria-label="{esc(ctx.t["menu"])}"><ul>{links}</ul></nav>'


def _row(ctx: Ctx, it: MenuItem, *, show_desc: bool) -> str:
    """One menu line. With a WhatsApp number the whole line is the order
    link (one generous tap target); without one it is plain text."""
    desc = f'<span class="sd-row__desc">{esc(it.description)}</span>' if (show_desc and it.description) else ""
    sig = f'<span class="sd-tag">{esc(ctx.t["signature"])}</span>' if it.signature else ""
    inner = (
        f'<span class="sd-row__main"><span class="sd-row__name">{esc(it.name)}{sig}</span>{desc}</span>'
        f'<span class="sd-row__dots" aria-hidden="true"></span>{_price(ctx, it)}'
    )
    href = ctx.wa_item(it)
    if href:
        return (
            f'<li><a class="sd-row" href="{esc(href)}" target="_blank" rel="noopener" aria-label="{esc(_order_label(ctx, it))}">'
            f'{inner}<span class="sd-row__go"><span class="sd-ico">{icon("arrow")}</span></span></a></li>'
        )
    return f'<li><div class="sd-row">{inner}</div></li>'


def render_menu(ctx: Ctx, s) -> str:
    p, v = s.props, s.variant
    groups = _groups(ctx)
    head = _head(ctx, p.heading or ctx.t["menu_heading"], p.lead)
    cats = _cat_links(ctx, groups)
    blocks = ""
    if v == "cards":
        for i, (label, items) in enumerate(groups, start=1):
            title = f'<h3 class="sd-cat__title">{esc(label)}<span class="sd-cat__n">{len(items)}</span></h3>' if label else ""
            cards = "".join(_dish_card(ctx, it) if p.show_descriptions else _dish_card(ctx, it.model_copy(update={"description": ""})) for it in items)
            blocks += f'<section class="sd-cat" id="menu-{i}" aria-label="{esc(label or ctx.t["menu"])}">{title}<ul class="sd-cards">{cards}</ul></section>'
        return f'<div class="sd-wrap">{head}</div>{cats}<div class="sd-wrap sd-menu__body">{blocks}</div>'
    for i, (label, items) in enumerate(groups, start=1):
        rows = "".join(_row(ctx, it, show_desc=p.show_descriptions) for it in items)
        count = esc(ctx.t["choices"].format(n=len(items)))
        if v == "editorial":
            title = (
                f'<div class="sd-cat__side"><span class="sd-cat__num" aria-hidden="true">{i:02d}</span>'
                f'<h3 class="sd-cat__title">{esc(label or ctx.t["menu"])}</h3><span class="sd-cat__n">{count}</span></div>'
            )
        else:
            title = f'<h3 class="sd-cat__title">{esc(label)}<span class="sd-cat__n">{count}</span></h3>' if label else ""
        blocks += f'<section class="sd-cat" id="menu-{i}" aria-label="{esc(label or ctx.t["menu"])}">{title}<ul class="sd-rows">{rows}</ul></section>'
    foot = f'<div class="sd-menu__foot">{_order_btn(ctx)}</div>' if ctx.wa else ""
    return f'<div class="sd-wrap">{head}{cats}<div class="sd-menu__body">{blocks}</div>{foot}</div>'


# ---------------------------------------------------------------------------
# Promo, story, gallery, reviews
# ---------------------------------------------------------------------------

def render_promo(ctx: Ctx, s) -> str:
    promo = ctx.content.promo
    label = esc(s.props.label or ctx.t["promo_label"])
    detail = f'<p class="sd-promo__detail">{esc(promo.detail)}</p>' if promo.detail else ""
    claim = _btn(ctx.t["claim"], ctx.wa_text(f'{ctx.t["claim_text"]} {promo.text}'), kind="invert", icon_name="whatsapp", external=True)
    return (
        f'<div class="sd-wrap"><div class="sd-promo__card"><p class="sd-promo__label"><span class="sd-ico">{icon("tag")}</span>{label}</p>'
        f'<div class="sd-promo__copy"><p class="sd-promo__text">{esc(promo.text)}</p>{detail}</div>{claim}</div></div>'
    )


def render_story(ctx: Ctx, s) -> str:
    p = s.props
    paras = "".join(f"<p>{esc(text)}</p>" for text in p.paragraphs)
    photo = _img(ctx, ctx.asset(p.asset_id), cls="sd-story__photo", sizes="(min-width: 900px) 40vw, 100vw")
    heading = p.heading or ctx.t["story_heading"]
    if s.variant == "pullquote":
        quote_html = f'<p class="sd-pull">{esc(p.pull_quote)}</p>' if p.pull_quote else ""
        return (
            f'<div class="sd-wrap sd-story__grid"><div class="sd-story__lead"><p class="sd-kicker">{esc(heading)}</p>{quote_html}</div>'
            f'<div class="sd-story__body">{paras}{photo}</div></div>'
        )
    return (
        f'<div class="sd-wrap sd-story__grid">{_head(ctx, heading)}'
        f'<div class="sd-story__body">{paras}</div>{photo}</div>'
    )


def render_gallery(ctx: Ctx, s) -> str:
    assets = [a for a in (ctx.asset(i) for i in s.props.asset_ids) if a][:8]
    tiles = "".join(f"<li>{_img(ctx, a, sizes='(min-width: 900px) 30vw, 50vw')}</li>" for a in assets)
    return f'<div class="sd-wrap">{_head(ctx, s.props.heading or ctx.t["gallery_heading"])}<ul class="sd-gallery__grid" data-count="{len(assets)}">{tiles}</ul></div>'


def render_reviews(ctx: Ctx, s) -> str:
    cards = ""
    for rv in ctx.content.reviews:
        name = f'<footer class="sd-review__by">{esc(rv.name)}</footer>' if rv.name else ""
        cards += (
            f'<li><figure class="sd-review"><span class="sd-review__mark" aria-hidden="true">{icon("quote")}</span>{_stars(ctx, rv.rating)}'
            f'<blockquote><p>{esc(rv.text)}</p></blockquote>{name}</figure></li>'
        )
    return f'<div class="sd-wrap">{_head(ctx, s.props.heading or ctx.t["reviews_heading"])}<ul class="sd-reviews__list" data-count="{len(ctx.content.reviews)}">{cards}</ul></div>'


# ---------------------------------------------------------------------------
# Hours, location, delivery, FAQ
# ---------------------------------------------------------------------------

def render_hours(ctx: Ctx, s) -> str:
    r = ctx.r
    big = ctx.t["open_24h"] if r.is_24h else r.hours
    small = ""
    if r.is_24h and r.hours and not re.search(r"24", r.hours):
        small = r.hours
    note = f'<p class="sd-hours__note">{esc(small)}</p>' if small else ""
    heading = esc(s.props.heading or ctx.t["hours_heading"])
    return (
        f'<div class="sd-wrap sd-hours__row"><p class="sd-kicker"><span class="sd-ico">{icon("clock")}</span>{heading}</p>'
        f'<p class="sd-hours__big" data-len="{_headline_len(big)}">{esc(big)}</p>{note}</div>'
    )


def render_location(ctx: Ctx, s) -> str:
    r, p = ctx.r, s.props
    lines = "".join(f"<span>{esc(part.strip())}</span>" for part in _address_lines(r.address))
    note = f'<p class="sd-location__note">{esc(p.note)}</p>' if p.note else ""
    phone = (
        f'<a class="sd-location__phone" href="{esc(ctx.tel())}"><span class="sd-ico">{icon("phone")}</span>{esc(r.phone_display)}</a>'
        if (ctx.wa and r.phone_display) else ""
    )
    hours = f'<p class="sd-location__hours"><span class="sd-ico">{icon("clock")}</span>{esc(ctx.hours_label())}</p>' if ("hours" not in ctx.present and ctx.hours_label()) else ""
    buttons = (
        f'<div class="sd-cta-row">{_btn(ctx.t["open_maps"], ctx.maps_url(), kind="primary", icon_name="pin", external=True)}'
        f'{_btn(ctx.t["waze"], ctx.waze_url(), kind="ghost", external=True)}</div>'
    )
    info = (
        f'<div class="sd-location__info">{_head(ctx, p.heading or ctx.t["location_heading"])}'
        f'<address class="sd-location__address">{lines}</address>{note}{hours}{phone}{buttons}</div>'
    )
    if s.variant == "map_split" and ctx.doc.integrations.maps:
        src = f"https://maps.google.com/maps?q={quote_plus(r.address)}&z=16&output=embed"
        frame = (
            f'<div class="sd-location__map"><iframe src="{esc(src)}" title="{esc(ctx.t["map_title"].format(name=r.name))}" '
            'loading="lazy" referrerpolicy="no-referrer-when-downgrade" allowfullscreen></iframe></div>'
        )
        return f'<div class="sd-wrap sd-location__grid">{info}{frame}</div>'
    return f'<div class="sd-wrap sd-location__grid is-card">{info}</div>'


def _address_lines(address: str) -> List[str]:
    parts = [p for p in (x.strip() for x in address.split(",")) if p]
    if len(parts) <= 2:
        return [address]
    mid = (len(parts) + 1) // 2
    return [", ".join(parts[:mid]) + ",", ", ".join(parts[mid:])]


def render_delivery(ctx: Ctx, s) -> str:
    notices = [n for n in ctx.content.notices if n.kind == "delivery"]
    p = s.props
    if s.variant == "steps":
        steps = "".join(
            f'<li class="sd-step"><span class="sd-step__n" aria-hidden="true">{i}</span><h3>{esc(ctx.t[f"step{i}_t"])}</h3><p>{esc(ctx.t[f"step{i}_b"])}</p></li>'
            for i in (1, 2, 3)
        )
        extra = "".join(f'<p class="sd-delivery__note"><span class="sd-ico">{icon("tag")}</span>{esc(n.text)}</p>' for n in notices)
        return f'<div class="sd-wrap">{_head(ctx, p.heading or ctx.t["how_heading"])}<ol class="sd-steps">{steps}</ol>{extra}</div>'
    text = "".join(f'<p class="sd-delivery__text">{esc(n.text)}</p>' for n in notices)
    return (
        f'<div class="sd-wrap sd-delivery__row"><div><p class="sd-kicker">{esc(p.heading or ctx.t["delivery_heading"])}</p>{text}</div>'
        f"{_order_btn(ctx, kind='invert')}</div>"
    )


def render_faq(ctx: Ctx, s) -> str:
    faqs = ctx.content.faqs
    head = _head(ctx, s.props.heading or ctx.t["faq_heading"])
    if s.variant == "columns":
        rows = "".join(f'<div class="sd-qa"><dt>{esc(f.question)}</dt><dd>{esc(f.answer)}</dd></div>' for f in faqs)
        return f'<div class="sd-wrap sd-faq__grid">{head}<dl class="sd-faq__list">{rows}</dl></div>'
    rows = "".join(
        f'<details class="sd-qa"><summary><span>{esc(f.question)}</span><span class="sd-ico">{icon("chevron")}</span></summary><p>{esc(f.answer)}</p></details>'
        for f in faqs
    )
    return f'<div class="sd-wrap sd-faq__grid">{head}<div class="sd-faq__list">{rows}</div></div>'


# ---------------------------------------------------------------------------
# Closing CTA, footer, WhatsApp action
# ---------------------------------------------------------------------------

def render_cta(ctx: Ctx, s) -> str:
    p = s.props
    heading = esc(p.heading or ctx.t["cta_heading"])
    body = f'<p class="sd-cta__body">{esc(p.body or ctx.t["cta_body"])}</p>'
    call = _btn(f'{ctx.t["call"]} {ctx.r.phone_display}', ctx.tel(), kind="ghost", icon_name="phone") if ctx.r.phone_display else ""
    buttons = f'<div class="sd-cta-row">{_order_btn(ctx, kind="invert")}{call}</div>'
    return (
        f'<div class="sd-wrap sd-cta__grid"><div><h2 class="sd-cta__title" data-len="{_headline_len(p.heading or ctx.t["cta_heading"])}">{heading}</h2>{body}</div>{buttons}</div>'
    )


def render_footer(ctx: Ctx, s) -> str:
    r, t = ctx.r, ctx.t
    closing = f'<p class="sd-footer__line">{esc(s.props.closing_line)}</p>' if s.props.closing_line else ""
    links = "".join(f'<li><a href="{esc(h)}">{esc(label)}</a></li>' for label, h in _nav_links(ctx))
    contact = ""
    if ctx.wa:
        contact += f'<li><a href="{esc(ctx.wa_site())}" target="_blank" rel="noopener">{esc(t["whatsapp"])} {esc(r.phone_display)}</a></li>'
    if r.email:
        contact += f'<li><a href="mailto:{esc(r.email)}">{esc(r.email)}</a></li>'
    if r.address:
        contact += f"<li>{esc(r.address)}</li>"
    pay = "".join(f"<li>{esc(t.get(m, m))}</li>" for m in r.payment_methods)
    socials = "".join(
        f'<li><a href="{esc(url)}" target="_blank" rel="noopener" aria-label="{esc(name.title())}"><span class="sd-ico">{icon(name)}</span></a></li>'
        for name, url in r.socials.items()
    )
    cols = ""
    if links:
        cols += f'<div class="sd-footer__col"><h2>{esc(t["pages"])}</h2><ul>{links}</ul></div>'
    if contact:
        cols += f'<div class="sd-footer__col"><h2>{esc(t["contact"])}</h2><ul>{contact}</ul></div>'
    if pay:
        cols += f'<div class="sd-footer__col"><h2>{esc(t["payment"])}</h2><ul class="sd-footer__pay">{pay}</ul></div>'
    social_row = f'<ul class="sd-footer__social" aria-label="{esc(t["follow"])}">{socials}</ul>' if socials else ""
    legal = (
        f'<div class="sd-footer__legal"><span>&copy; <span data-sd-year>2026</span> {esc(r.name)}. {esc(t["rights"])}</span>'
        f'<a href="https://www.binaapp.my" target="_blank" rel="noopener">{esc(t["built"])}</a></div>'
    )
    return (
        f'<div class="sd-wrap"><div class="sd-footer__top"><div class="sd-footer__brand"><p class="sd-footer__name">{esc(r.name)}</p>'
        f'{closing}{social_row}</div>{cols}</div>{legal}</div>'
    )


def render_fab(ctx: Ctx, s) -> str:
    label = esc(s.props.label or ctx.t["order_wa"])
    return (
        f'<a class="sd-fab__btn" href="{esc(ctx.wa_site())}" target="_blank" rel="noopener" aria-label="{label}">'
        f'<span class="sd-ico">{icon("whatsapp")}</span><span class="sd-fab__label">{label}</span></a>'
    )


RENDERERS: Dict[str, Callable[[Ctx, object], str]] = {
    "header": render_header, "hero": render_hero, "featured": render_featured, "menu": render_menu,
    "promo": render_promo, "story": render_story, "gallery": render_gallery, "reviews": render_reviews,
    "hours": render_hours, "location": render_location, "delivery": render_delivery, "faq": render_faq,
    "cta": render_cta, "footer": render_footer, "whatsapp_fab": render_fab,
}

_ROOT_TAG = {"header": "header", "footer": "footer", "whatsapp_fab": "div"}

#: The one script a rendered page carries. It only improves what already
#: works without it: the drawer closes after a choice, the category link in
#: view is marked, a photo that fails to load steps aside, the year is set.
PAGE_SCRIPT = (
    '<script id="binaapp-sitedoc-js">(function(){var d=document,dr=d.querySelector(".sd-drawer");'
    'if(dr){dr.addEventListener("click",function(e){if(e.target.closest("a"))dr.removeAttribute("open")});'
    'd.addEventListener("click",function(e){if(dr.open&&!dr.contains(e.target))dr.removeAttribute("open")});'
    'd.addEventListener("keydown",function(e){if(e.key==="Escape"&&dr.open){dr.removeAttribute("open");var s=dr.querySelector("summary");if(s)s.focus()}})}'
    'd.querySelectorAll(".sd-figure img").forEach(function(i){function off(){var f=i.closest(".sd-figure");if(f)f.setAttribute("data-failed","")}'
    'if(i.complete&&i.naturalWidth===0)off();i.addEventListener("error",off)});'
    'var y=d.querySelector("[data-sd-year]");if(y)y.textContent=String(new Date().getFullYear());'
    'var bar=d.querySelector(".sd-cats");if(bar&&"IntersectionObserver" in window){var links={};'
    'bar.querySelectorAll("a[href^=\'#\']").forEach(function(a){links[a.getAttribute("href").slice(1)]=a});'
    'var io=new IntersectionObserver(function(es){es.forEach(function(e){if(!e.isIntersecting)return;'
    'for(var k in links)links[k].removeAttribute("aria-current");var a=links[e.target.id];if(a){a.setAttribute("aria-current","true");'
    'if(bar.scrollWidth>bar.clientWidth){var u=a.closest("ul")||bar;u.scrollTo({left:a.offsetLeft-u.clientWidth/2+a.offsetWidth/2,behavior:"auto"})}}})},'
    '{rootMargin:"-30% 0px -60% 0px"});Object.keys(links).forEach(function(id){var el=d.getElementById(id);if(el)io.observe(el)})}'
    'var fab=d.querySelector(".sd-fab"),hero=d.querySelector(".sd-hero .sd-cta-row");if(fab&&hero&&"IntersectionObserver" in window){'
    'new IntersectionObserver(function(es){fab.toggleAttribute("data-rest",es[0].isIntersecting)}).observe(hero)}'
    '})();</script>'
)


def render_section(ctx: Ctx, section) -> str:
    if section.hidden or not _has_material(ctx, section):
        return ""
    inner = RENDERERS[section.type](ctx, section)
    if not inner:
        return ""
    tag = _ROOT_TAG.get(section.type, "section")
    kind = section.type.replace("_", "-") if section.type != "whatsapp_fab" else "fab"
    anchor = ANCHORS.get(section.type)
    ident = f' id="{anchor}"' if anchor and ctx.present.get(section.type) == anchor else ""
    tone = section.style.tone or "page"
    spacing = f' data-spacing="{section.style.spacing}"' if section.style.spacing else ""
    label = ""
    if tag == "section":
        label = f' aria-label="{esc(_section_label(ctx, section))}"'
    return (
        f'<{tag} class="sd-sec sd-{kind} sd-{kind}--{esc(section.variant.replace("_", "-"))}"{ident}{label} data-tone="{tone}"{spacing} '
        f'data-sd-section="{esc(section.id)}" data-sd-type="{esc(section.type)}" data-sd-variant="{esc(section.variant)}">{inner}</{tag}>'
    )


def _section_label(ctx: Ctx, section) -> str:
    heading = getattr(section.props, "heading", "") or ""
    if heading:
        return heading
    fallback = {"hero": ctx.r.name, "menu": ctx.t["menu_heading"], "featured": ctx.t["featured_heading"], "promo": ctx.t["promo_label"],
                "story": ctx.t["story_heading"], "gallery": ctx.t["gallery_heading"], "reviews": ctx.t["reviews_heading"],
                "hours": ctx.t["hours_heading"], "location": ctx.t["location_heading"], "delivery": ctx.t["delivery_heading"],
                "faq": ctx.t["faq_heading"], "cta": ctx.t["order_wa"]}
    return fallback.get(section.type, section.type)


def _root_css(resolved: tokens.ResolvedTheme) -> str:
    decl = ";".join(f"{k}:{v}" for k, v in resolved.css_vars.items())
    return f":root{{{decl}}}"


def page_title(doc: SiteDocument) -> str:
    r = doc.content.restaurant
    return doc.seo.title or (f"{r.name} | {r.area}" if r.area else r.name)


def _json_ld(doc: SiteDocument, site_url: str) -> str:
    """Restaurant structured data from the facts the restaurant gave. A
    field with no fact behind it is left out, never guessed."""
    r = doc.content.restaurant
    data: Dict[str, object] = {"@context": "https://schema.org", "@type": "Restaurant", "name": r.name}
    if site_url:
        data["url"] = site_url
    if doc.seo.description:
        data["description"] = doc.seo.description
    if r.wa_digits:
        data["telephone"] = f"+{r.wa_digits}"
    if r.address:
        data["address"] = {"@type": "PostalAddress", "streetAddress": r.address, "addressCountry": "MY"}
    if r.cuisine:
        data["servesCuisine"] = r.cuisine
    if r.is_24h:
        data["openingHoursSpecification"] = {
            "@type": "OpeningHoursSpecification", "opens": "00:00", "closes": "23:59",
            "dayOfWeek": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
        }
    hero = doc.home.first("hero")
    image = doc.asset(doc.seo.og_asset_id) or (doc.asset(hero.props.asset_id) if hero else None)
    if image and not image.illustrative:
        data["image"] = image.url
    priced = [it for it in doc.content.menu if it.price is not None] if r.show_prices else []
    if priced:
        sections: Dict[str, List[Dict[str, object]]] = {}
        for it in priced:
            node: Dict[str, object] = {
                "@type": "MenuItem", "name": it.name,
                "offers": {"@type": "Offer", "price": it.price, "priceCurrency": "MYR"},
            }
            if it.description:
                node["description"] = it.description
            sections.setdefault(it.category, []).append(node)
        data["hasMenu"] = {
            "@type": "Menu",
            "hasMenuSection": [
                {"@type": "MenuSection", **({"name": name} if name else {}), "hasMenuItem": nodes} for name, nodes in sections.items()
            ],
        }
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/ld+json">{payload}</script>'


def render_document(doc: SiteDocument, *, mode: str = "preview", page_path: str = "/", site_url: str = "") -> str:
    """The page at ``page_path`` as a complete HTML document.

    ``mode="preview"`` marks the page noindex; ``"publish"`` adds the
    canonical URL when ``site_url`` is known. The body is the same in both,
    so what the owner reviewed is what goes live."""
    page = next((p for p in doc.pages if p.path == page_path), doc.home)
    ctx = _context(doc, page, mode)
    resolved = tokens.resolve(doc.theme)
    header = "".join(render_section(ctx, s) for s in page.sections if s.type == "header")
    footer = "".join(render_section(ctx, s) for s in page.sections if s.type == "footer")
    fab = "".join(render_section(ctx, s) for s in page.sections if s.type == "whatsapp_fab")
    main = "".join(render_section(ctx, s) for s in page.sections if s.type not in ("header", "footer", "whatsapp_fab"))
    r = doc.content.restaurant
    title = page_title(doc)
    description = doc.seo.description
    body_attrs = dict(resolved.attrs)
    for kind, key in (("header", "data-header"), ("whatsapp_fab", "data-fab")):
        found = page.first(kind)
        if found is not None and not found.hidden and _has_material(ctx, found):
            body_attrs[key] = found.variant
    attrs = " ".join(f'{k}="{esc(v)}"' for k, v in body_attrs.items())
    hero = page.first("hero")
    og_asset = doc.asset(doc.seo.og_asset_id) or (doc.asset(hero.props.asset_id) if hero else None)
    head = [
        '<meta charset="UTF-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{esc(title)}</title>",
        f'<meta name="description" content="{esc(description)}">' if description else "",
        f'<meta name="theme-color" content="{esc(resolved.theme_color)}">',
        f'<meta name="generator" content="{RENDERER_MARKER} v{RENDERER_VERSION}" data-world="{esc(doc.theme.world)}" data-direction="{esc(doc.theme.direction)}">',
        '<meta name="robots" content="noindex, nofollow">' if mode != "publish" else "",
        f'<link rel="canonical" href="{esc(site_url)}">' if (mode == "publish" and site_url) else "",
        '<meta property="og:type" content="restaurant">',
        f'<meta property="og:title" content="{esc(title)}">',
        f'<meta property="og:description" content="{esc(description)}">' if description else "",
        f'<meta property="og:url" content="{esc(site_url)}">' if site_url else "",
        f'<meta property="og:image" content="{esc(og_asset.url)}">' if og_asset else "",
        f'<meta property="og:locale" content="{"en_MY" if r.language == "en" else "ms_MY"}">',
        '<link rel="preconnect" href="https://fonts.googleapis.com">',
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>',
        f'<link href="{esc(resolved.fonts_href)}" rel="stylesheet">',
        f'<style id="binaapp-sitedoc-tokens">{_root_css(resolved)}</style>',
        f'<style id="binaapp-sitedoc-css">{BASE_CSS}</style>',
        _json_ld(doc, site_url),
    ]
    website = f' data-website-id="{esc(doc.integrations.website_id)}"' if doc.integrations.website_id else ""
    html = (
        f'<!DOCTYPE html>\n<html lang="{esc(r.language)}">\n<head>\n' + "\n".join(h for h in head if h) + "\n</head>\n"
        f'<body class="sd" id="top" {attrs}{website}>\n<a class="sd-skip" href="#main">{esc(ctx.t["skip"])}</a>\n'
        f'{header}\n<main id="main">\n{main}\n</main>\n{footer}\n{fab}\n{PAGE_SCRIPT}\n</body>\n</html>\n'
    )
    if ctx.wa and r.description:
        from app.services.whatsapp_prefill import enrich_order_links
        items = [{"name": it.name, "category": it.category} for it in doc.content.menu]
        html, _n = enrich_order_links(html, r.description, r.language, items=items)
    return html


def is_sitedoc_html(html: str) -> bool:
    return bool(html) and RENDERER_MARKER in html[:3000]
