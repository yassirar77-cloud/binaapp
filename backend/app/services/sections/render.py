"""Section renderers. Each returns an HTML fragment that uses only the
classes ``theme.render_css`` defines. No layout decisions are made by a
model anywhere in this file: the plan picks which hero composition a page
with a photo gets (``Theme.hero``) and the rest follows from the merchant's
own data (a photo or none, items or none, an address or none)."""

from __future__ import annotations

import re
from typing import Dict, List, Sequence, Tuple
from urllib.parse import quote

from app.services.sections.copy import Copy
from app.services.sections.spec import SiteSpec
from app.services.sections.theme import esc

MENU_SLOT_ID = "binaapp-menu-slot"
MAPS_SLOT_ID = "binaapp-maps-slot"
CONTACT_SLOT_ID = "binaapp-contact-slot"

AI_LABEL = {"ms": "Gambar hiasan", "en": "Image for illustration"}

#: Category jump links appear from this many named categories.
MIN_CATEGORIES_FOR_JUMP_LINKS = 3
#: Rows in the photo-less hero's "from the menu" card.
HERO_CARD_ROWS = 3
#: A headline longer than this many characters is set one step smaller on
#: a wider measure, so it breaks into two or three lines, not five.
LONG_HEADLINE_FROM = 38

# ---------------------------------------------------------------------------
# Icons (inline SVG, currentColor)
# ---------------------------------------------------------------------------

ICONS: Dict[str, str] = {
    "whatsapp": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17.5 14.4c-.3-.1-1.8-.9-2-1-.3-.1-.5-.1-.7.1-.2.3-.8 1-.9 1.2-.2.2-.3.2-.6.1-.3-.1-1.3-.5-2.4-1.5-.9-.8-1.5-1.8-1.7-2.1-.2-.3 0-.5.1-.6l.4-.5.3-.5c.1-.2 0-.4 0-.5l-.9-2.2c-.2-.6-.5-.5-.7-.5h-.6c-.2 0-.5.1-.8.4-.3.3-1 1-1 2.5s1.1 2.9 1.2 3.1c.1.2 2.1 3.2 5.1 4.5 2.5 1 3 .8 3.6.7.6-.1 1.8-.7 2-1.4.2-.7.2-1.3.2-1.4-.1-.2-.3-.3-.6-.4zM12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2zm0 18.2c-1.5 0-3-.4-4.3-1.2l-.3-.2-3 .8.8-2.9-.2-.3A8.2 8.2 0 1 1 12 20.2z"/></svg>',
    "phone": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.6 10.8a15.1 15.1 0 0 0 6.6 6.6l2.2-2.2c.3-.3.7-.4 1-.2 1.1.4 2.3.6 3.6.6.6 0 1 .4 1 1V20c0 .6-.4 1-1 1A17 17 0 0 1 3 4c0-.6.4-1 1-1h3.5c.6 0 1 .4 1 1 0 1.3.2 2.5.6 3.6.1.3 0 .7-.2 1l-2.3 2.2z"/></svg>',
    "mail": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2zm0 4-8 5-8-5V6l8 5 8-5v2z"/></svg>',
    "pin": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a7 7 0 0 0-7 7c0 5.3 7 13 7 13s7-7.7 7-13a7 7 0 0 0-7-7zm0 9.5A2.5 2.5 0 1 1 12 6.5a2.5 2.5 0 0 1 0 5z"/></svg>',
    "clock": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm0 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16zm.5-13H11v6l5.2 3.2.8-1.3-4.5-2.7V7z"/></svg>',
    "flame": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13.5 2s.6 3.3-1.3 5.6C10.4 9.8 8 11 8 14.5A5.5 5.5 0 0 0 13.5 20c3 0 5.5-2.2 5.5-5.5 0-3-2-4.3-2-4.3s.3 1.6-.9 2.5c.4-3.7-2.6-10.7-2.6-10.7zM7 15.5C7 18.5 9 22 13.5 22c-5 0-8.5-3-8.5-7.5 0-2 1-3.5 1-3.5s.1 2.5 1 4.5z"/></svg>',
    "gift": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 7h-2.2A3 3 0 0 0 15 2.5c-1.2 0-2.3.8-3 2-.7-1.2-1.8-2-3-2A3 3 0 0 0 6.2 7H4a2 2 0 0 0-2 2v2h20V9a2 2 0 0 0-2-2zM9 4.5c.6 0 1.4.8 1.9 2.5H9a1.3 1.3 0 0 1 0-2.5zm6 0a1.3 1.3 0 0 1 0 2.5h-1.9c.5-1.7 1.3-2.5 1.9-2.5zM3 13v7a2 2 0 0 0 2 2h6v-9H3zm10 9h6a2 2 0 0 0 2-2v-7h-8v9z"/></svg>',
    "tag": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21.4 11.6 12.4 2.6A2 2 0 0 0 11 2H4a2 2 0 0 0-2 2v7c0 .5.2 1 .6 1.4l9 9a2 2 0 0 0 2.8 0l7-7a2 2 0 0 0 0-2.8zM6.5 8A1.5 1.5 0 1 1 6.5 5a1.5 1.5 0 0 1 0 3z"/></svg>',
    "menu": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16v2H4zm0 5h16v2H4zm0 5h16v2H4z"/></svg>',
    "arrow": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13.3 5.3 12 6.7l4.3 4.3H4v2h12.3L12 17.3l1.3 1.4L20 12z"/></svg>',
    "sparkle": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2l1.8 5.7L19.5 9.5l-5.7 1.8L12 17l-1.8-5.7L4.5 9.5l5.7-1.8L12 2zm7 12l.9 2.6 2.6.9-2.6.9L19 21l-.9-2.6-2.6-.9 2.6-.9L19 14z"/></svg>',
    "star": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.5l2.9 6.1 6.6.9-4.8 4.6 1.2 6.6L12 17.6l-5.9 3.1 1.2-6.6L2.5 9.5l6.6-.9L12 2.5z"/></svg>',
    "quote": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18v-5.2C4 8.6 6.2 6 10 5.5v2.3c-1.9.5-2.9 1.8-3 3.7h3V18H4zm10 0v-5.2c0-4.2 2.2-6.8 6-7.3v2.3c-1.9.5-2.900 1.800-3 3.700h3V18h-6z"/></svg>',
    "chevron": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15.6 5.3 8.9l1.4-1.4L12 12.8l5.3-5.3 1.4 1.4z"/></svg>',
    "instagram": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7.5 2h9A5.5 5.5 0 0 1 22 7.5v9a5.5 5.5 0 0 1-5.5 5.5h-9A5.5 5.5 0 0 1 2 16.5v-9A5.5 5.5 0 0 1 7.5 2zm0 2A3.5 3.5 0 0 0 4 7.5v9A3.5 3.5 0 0 0 7.5 20h9a3.5 3.5 0 0 0 3.5-3.5v-9A3.5 3.5 0 0 0 16.5 4h-9zM12 7a5 5 0 1 1 0 10 5 5 0 0 1 0-10zm0 2a3 3 0 1 0 0 6 3 3 0 0 0 0-6zm5.3-2.8a1.2 1.2 0 1 1 0 2.4 1.2 1.2 0 0 1 0-2.4z"/></svg>',
    "facebook": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13.5 22v-8h2.7l.4-3.2h-3.1V8.8c0-.9.3-1.6 1.6-1.6h1.7V4.4c-.3 0-1.3-.1-2.5-.1-2.5 0-4.1 1.5-4.1 4.2v2.3H7.4V14h2.8v8h3.3z"/></svg>',
    "chat": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm0 2v9h2v1.8L8.3 15H20V6H4z"/></svg>',
    "tiktok": '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M16.5 2c.3 2.3 1.6 3.7 3.9 3.9v3.3c-1.4 0-2.7-.4-3.9-1.2v6.6a5.9 5.9 0 1 1-5-5.8v3.4a2.5 2.5 0 1 0 1.7 2.4V2h3.3z"/></svg>',
}

#: Closes the phone menu after a link is chosen, on a tap outside it and on
#: Escape. The menu itself is a <details>: it opens without any script.
DRAWER_SCRIPT = (
    '<script id="binaapp-sections-js">(function(){var d=document.querySelector(".bs-drawer");if(!d)return;'
    'd.addEventListener("click",function(e){if(e.target.closest("a"))d.removeAttribute("open")});'
    'document.addEventListener("click",function(e){if(d.open&&!d.contains(e.target))d.removeAttribute("open")});'
    'document.addEventListener("keydown",function(e){if(e.key==="Escape")d.removeAttribute("open")})})();'
    # category links: mark the category on screen, keep its link in view
    '(function(){var bar=document.querySelector(".bs-cats");if(!bar||!("IntersectionObserver" in window))return;'
    'var links={};bar.querySelectorAll("a[href^=\'#\']").forEach(function(a){links[a.getAttribute("href").slice(1)]=a});'
    'var heads=Object.keys(links).map(function(id){return document.getElementById(id)}).filter(Boolean);if(!heads.length)return;'
    'function mark(id){for(var k in links){if(k===id)links[k].setAttribute("aria-current","true");else links[k].removeAttribute("aria-current")}'
    'var a=links[id];if(a&&bar.scrollWidth>bar.clientWidth){bar.scrollTo({left:a.offsetLeft-bar.clientWidth/2+a.offsetWidth/2,behavior:"smooth"})}}'
    'function update(){var line=window.innerHeight*0.35,cur=null;heads.forEach(function(h){if(h.getBoundingClientRect().top<=line)cur=h.id});'
    'var m=document.getElementById("menu");if(m){var r=m.getBoundingClientRect();if(r.bottom<line||r.top>window.innerHeight)cur=null}'
    'if(cur)mark(cur);else for(var k in links)links[k].removeAttribute("aria-current")}'
    'var q=0;window.addEventListener("scroll",function(){if(q)return;q=1;requestAnimationFrame(function(){q=0;update()})},{passive:true});update()})();'
    '</script>'
)


#: The contact band's chat button: shown once the page's chat is there to
#: open, and a click on it is a click on the chat's own button. The inline
#: chat button's id is spelled in two halves on purpose: the serving and
#: publishing steps read that id anywhere in the page as "this page already
#: has a chat" and would then not add one.
CHAT_OPEN_SCRIPT = (
    '<script id="binaapp-chatopen-js">(function(){var b=document.querySelector(".bs-chat-open");if(!b)return;'
    'function chat(){return document.getElementById("binaapp-chat-btn")||document.getElementById("binaapp-inline"+"-chat-btn")}'
    'function show(){if(chat()){b.hidden=false;return true}return false}'
    'b.addEventListener("click",function(e){e.preventDefault();e.stopPropagation();var c=chat();if(c)c.click()});'
    'if(show())return;var n=0,t=setInterval(function(){if(show()||++n>40)clearInterval(t)},500)})();</script>'
)


#: Phones: a bar with the order button, fixed to the bottom of the screen
#: once the hero's button has scrolled away, so an order can be placed from
#: anywhere in the page. It steps away while another order button is on
#: screen, while the chat window is open, and on a site whose ordering runs
#: through BinaApp delivery (its own order button already stays on screen).
ORDER_BAR_ID = "bs-orderbar"
ORDER_BAR_SCRIPT = (
    '<script id="binaapp-orderbar-js">(function(){var bar=document.getElementById("bs-orderbar");if(!bar)return;'
    'var root=document.documentElement,hero=document.querySelector(".bs-hero .bs-cta-row"),'
    'mq=window.matchMedia?window.matchMedia("(max-width:767px)"):{matches:false};'
    'var OWN="a.binaapp-order-button,#binaapp-delivery-btn,#delivery-floating-cart-btn";'
    'function others(){var as=document.querySelectorAll("a.bs-btn-wa"),vh=window.innerHeight;'
    'for(var i=0;i<as.length;i++){var a=as[i];if(bar.contains(a)||a.closest(".bs-nav,.bs-drawer"))continue;'
    'var r=a.getBoundingClientRect();if(r.width&&r.bottom>0&&r.top<vh)return true}return false}'
    'function update(){var on=mq.matches&&!document.querySelector(OWN);'
    'if(on){if(hero){on=hero.getBoundingClientRect().bottom<0}else{on=window.scrollY>window.innerHeight*0.6}}'
    'if(on)on=!others();root.classList.toggle("bs-bar-on",on)}'
    'var q=0;function later(){if(q)return;q=1;(window.requestAnimationFrame||setTimeout)(function(){q=0;update()})}'
    'window.addEventListener("scroll",later,{passive:true});window.addEventListener("resize",later);'
    'window.addEventListener("load",later);[600,2000].forEach(function(t){setTimeout(later,t)});update()})();</script>'
)


def render_order_bar(spec: SiteSpec) -> str:
    """The phone order bar; nothing when the page has no WhatsApp number."""
    if not spec.wa_digits:
        return ""
    return f'<div class="bs-orderbar" id="{ORDER_BAR_ID}" data-binaapp-not-item>{primary_cta(spec)}</div>{ORDER_BAR_SCRIPT}'


def icon(name: str) -> str:
    return ICONS.get(name, "")


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

def wa_link(digits: str, prefill: str) -> str:
    return f"https://wa.me/{digits}?text={quote(prefill)}" if digits else "#contact"


def tel_link(digits: str) -> str:
    return f"tel:+{digits}" if digits else "#contact"


def town_of(address: str) -> str:
    """"41200 Klang, Selangor" -> "Klang": the town after the postcode, else
    the second-last comma part, else nothing."""
    text = str(address or "").strip()
    if not text:
        return ""
    m = re.search(r"\b\d{5}\s*,?\s*([A-Za-z][A-Za-z .'-]{1,30}?)\s*(?:,|$)", text)
    if m:
        return m.group(1).strip()
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) >= 2:
        return re.sub(r"^\d{5}\s*", "", parts[-2])
    return ""


def strings(spec: SiteSpec) -> Dict[str, str]:
    from app.services.site_strings import strings_for
    return strings_for(spec.lang)


def catalogue_words(spec: SiteSpec) -> Dict[str, str]:
    """Nav label, heading and CTA for the items section, per vertical."""
    s = strings(spec)
    if spec.is_food:
        return {"nav": s["nav_menu"], "heading": s["heading_menu"], "cta": s["cta_view_menu"]}
    if spec.vertical == "clothing":
        return {"nav": s["nav_collection"], "heading": s["heading_collection"], "cta": s["cta_view_collection"]}
    if spec.vertical in ("salon", "services"):
        return {"nav": s["nav_services"], "heading": s["heading_services_prices"], "cta": s["cta_view_services"]}
    return {"nav": s["nav_products"], "heading": s["heading_products"], "cta": s["cta_view_products"]}


def named_categories(spec: SiteSpec) -> List[str]:
    """The merchant's category names, in the order the menu block shows them."""
    seen: List[str] = []
    for it in spec.items:
        cat = (it.category or "").strip()
        if cat and cat not in seen:
            seen.append(cat)
    return seen


def category_anchor(index: int) -> str:
    """The id the menu block gives its ``index``-th category heading (1-based)."""
    return f"menu-cat-{index}"


_REPAIR_WORDS = re.compile(
    r"\b(repairs?|baiki|membaiki|pembaikan|servis|tukar skrin|screen replacement|battery replacement)\b", re.I)


def cta_vertical(spec: SiteSpec) -> str:
    """The trade the WhatsApp wording is written for. The merchant's own
    business type, except a general shop whose price list is mostly repair
    work: its customer comes for a quote, not to buy. Only the wording
    follows this; the theme keeps the type the merchant chose."""
    if spec.vertical != "general":
        return spec.vertical
    names = [it.name for it in spec.items]
    repairs = sum(1 for n in names if _REPAIR_WORDS.search(n))
    if repairs >= 2 or (not names and _REPAIR_WORDS.search(spec.description or "")):
        return "services"
    return spec.vertical


def wa_cta_label(spec: SiteSpec) -> str:
    """What the WhatsApp button says, for what this kind of business's
    customer comes to do: order food, book an appointment, ask for a
    quote, buy. One label for every trade reads as a template."""
    s = strings(spec)
    if spec.is_food:
        return s["cta_order_whatsapp"]
    return s.get(f"cta_wa_{cta_vertical(spec)}") or s["cta_chat_whatsapp"]


def item_cta_label(spec: SiteSpec) -> str:
    """The word on an item's own order link, per vertical."""
    s = strings(spec)
    if spec.is_food:
        return s["cta_order_item"]
    return s.get(f"cta_item_{cta_vertical(spec)}") or s["cta_item_general"]


def primary_cta(spec: SiteSpec, *, on_dark: bool = False, in_nav: bool = False) -> str:
    """The WhatsApp CTA: icon + label, always."""
    from app.services.whatsapp_prefill import default_prefill
    label = wa_cta_label(spec)
    href = wa_link(spec.wa_digits, default_prefill(spec.lang, "food" if spec.is_food else "general"))
    cls = "bs-btn bs-btn-wa"
    text = f'<span class="bs-btn-text">{esc(label)}</span>' if in_nav else esc(label)
    return f'<a class="{cls}" href="{esc(href)}" target="_blank" rel="noopener" aria-label="{esc(label)}">{icon("whatsapp")}{text}</a>'


def promo_cta(spec: SiteSpec) -> str:
    """The promotion's own button: it claims the offer, and the message it
    opens names the offer, so it is not a third copy of the order button."""
    s = strings(spec)
    label = s["cta_promo"]
    text = " ".join((spec.promo.text if spec.promo else "").split())[:160]
    href = wa_link(spec.wa_digits, s["promo_prefill"].format(promo=text))
    return (f'<a class="bs-btn bs-btn-wa" href="{esc(href)}" target="_blank" rel="noopener" '
            f'aria-label="{esc(label)}">{icon("tag")}{esc(label)}</a>')


def secondary_cta(spec: SiteSpec, *, on_dark: bool = False) -> str:
    words = catalogue_words(spec)
    cls = "bs-btn bs-btn-ghost" + (" bs-on-dark" if on_dark else "")
    if spec.has_menu:
        return f'<a class="{cls}" href="#menu">{icon("menu")}{esc(words["cta"])}</a>'
    s = strings(spec)
    if spec.wa_digits:
        return f'<a class="{cls}" href="{esc(tel_link(spec.wa_digits))}">{icon("phone")}{esc(s["cta_call"])}</a>'
    return f'<a class="{cls}" href="#about">{icon("sparkle")}{esc(s["nav_about"])}</a>'


def _same_line(a: str, b: str) -> bool:
    """Two lines that say the same thing: equal once case, spacing and
    punctuation are ignored, or one is the start of the other."""
    na, nb = (re.sub(r"[^a-z0-9]+", " ", str(t or "").lower()).strip() for t in (a, b))
    if not na or not nb:
        return False
    return na == nb or na.startswith(nb) or nb.startswith(na)


def _head(title: str, lead: str = "") -> str:
    """A section heading: title, accent rule, optional lead."""
    lead_html = f'<p class="bs-lead">{esc(lead)}</p>' if lead else ""
    return f'<div class="bs-head"><h2 class="bs-h2">{esc(title)}</h2><div class="bs-rule" aria-hidden="true"></div>{lead_html}</div>'


def _section_cls(base: str, alt: bool) -> str:
    return f"bs-section{' bs-alt' if alt else ''}{' ' + base if base else ''}"


def _page_links(spec: SiteSpec) -> List[Tuple[str, str]]:
    s = strings(spec)
    links: List[Tuple[str, str]] = []
    if spec.has_menu:
        links.append(("#menu", catalogue_words(spec)["nav"]))
    links.append(("#about", s["nav_about"]))
    if spec.address:
        links.append(("#location", s["nav_location"]))
    links.append(("#contact", s["nav_contact"]))
    return links


def extra_section_words(spec: SiteSpec) -> Dict[str, str]:
    """Headings of the optional sections, per language and vertical."""
    en = spec.lang == "en"
    s = strings(spec)
    # "Our work" is a claim about the photos under it. A generated picture
    # is not the merchant's work, so a gallery holding one is a gallery.
    work = spec.vertical in ("salon", "services") and not any(p.illustrative for p in spec.gallery)
    return {
        "promo": "Promotion" if en else "Promosi",
        "gallery": s["heading_our_work"] if work else s["heading_gallery"],
        "testimonials": "What our customers say" if en else "Kata pelanggan kami",
        "testimonials_nav": s["heading_testimonials"],
        "faq": "Questions & answers" if en else "Soalan lazim",
        "faq_nav": "FAQ" if en else "Soalan lazim",
    }


def _all_links(spec: SiteSpec) -> List[Tuple[str, str]]:
    """Every section a visitor can jump to, in page order: the phone menu
    and the footer list them all. The desktop bar keeps to the short
    ``_page_links`` so it never wraps."""
    words = extra_section_words(spec)
    extra: List[Tuple[str, str]] = []
    if spec.gallery:
        extra.append(("#gallery", words["gallery"]))
    if spec.testimonials:
        extra.append(("#testimonials", words["testimonials_nav"]))
    if spec.faqs:
        extra.append(("#faq", words["faq_nav"]))
    links = _page_links(spec)
    if not extra:
        return links
    at = next((i + 1 for i, (href, _) in enumerate(links) if href == "#about"), len(links))
    return links[:at] + extra + links[at:]


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def render_nav(spec: SiteSpec) -> str:
    """Brand, page links (desktop), the WhatsApp CTA and, on phones, a
    menu button that opens the same links plus the CTA with its label."""
    brand_inner = (
        f'<img src="{esc(spec.logo_url)}" alt="{esc(spec.business_name)}" width="120" height="40">'
        if spec.logo_url else ""
    ) + f"<span>{esc(spec.business_name)}</span>"
    pages = _page_links(spec)
    links = "".join(f'<li><a href="{href}">{esc(label)}</a></li>' for href, label in pages)
    cta = primary_cta(spec, in_nav=True) if spec.wa_digits else ""
    open_label = "Open menu" if spec.lang == "en" else "Buka menu"
    drawer_links = "".join(f'<a class="bs-drawer-link" href="{href}">{esc(label)}</a>' for href, label in _all_links(spec))
    drawer = (
        f'<details class="bs-drawer"><summary aria-label="{esc(open_label)}">{icon("menu")}</summary>'
        f'<div class="bs-drawer-panel">{drawer_links}{primary_cta(spec) if spec.wa_digits else ""}</div></details>'
    )
    return (
        '<header class="bs-nav" id="top"><div class="bs-wrap">'
        f'<a class="bs-brand" href="#top">{brand_inner}</a>'
        f'<nav aria-label="Menu utama"><ul class="bs-nav-links">{links}</ul></nav>'
        f'<div class="bs-nav-end">{cta}{drawer}</div></div></header>'
    )


def _hero_notes(spec: SiteSpec) -> str:
    notes: List[str] = []
    if spec.is_24h:
        notes.append(icon("clock") + ("Open 24 hours" if spec.lang == "en" else "Buka 24 jam"))
    elif spec.hours:
        notes.append(icon("clock") + esc(spec.hours))
    town = town_of(spec.address)
    if town:
        notes.append(icon("pin") + esc(town))
    return f'<div class="bs-hero-note">{"".join(f"<span>{n}</span>" for n in notes)}</div>' if notes else ""


def hero_card_items(spec: SiteSpec, limit: int = HERO_CARD_ROWS) -> Sequence:
    """The merchant's own items for the photo-less hero: signature items
    first, then menu order. Nothing is ranked or invented."""
    signature = [it for it in spec.items if it.signature]
    rest = [it for it in spec.items if not it.signature]
    return (signature + rest)[:limit]


def _hero_card(spec: SiteSpec) -> str:
    rows = hero_card_items(spec)
    if not rows:
        return ""
    if spec.is_food:
        title = "From our menu" if spec.lang == "en" else "Dari menu kami"
    else:
        title = "What we offer" if spec.lang == "en" else "Antara tawaran kami"
    lis = []
    for it in rows:
        price = f'<span class="bs-hero-card-price">{esc(it.price)}</span>' if spec.show_prices and it.price else ""
        from app.services.menu_fidelity import LONG_NAME_FROM
        name_cls = "bs-hero-card-name bs-name-long" if len(it.name) >= LONG_NAME_FROM else "bs-hero-card-name"
        lis.append(f'<li><span class="{name_cls}">{esc(it.name)}</span>{price}</li>')
    more = ""
    if len(spec.items) > len(rows):
        n = len(spec.items)
        label = f"See all {n}" if spec.lang == "en" else f"Lihat semua {n} pilihan"
        more = f'<a class="bs-hero-card-more" href="#menu">{esc(label)}{icon("arrow")}</a>'
    return (
        f'<aside class="bs-hero-card" aria-label="{esc(title)}"><span class="bs-hero-card-title">{esc(title)}</span>'
        f'<ul>{"".join(lis)}</ul>{more}</aside>'
    )


def render_hero(spec: SiteSpec, copy: Copy, hero: str = "cover", seal: str = "", frame: str = "") -> str:
    """Three compositions from one set of parts:

    * a photo and ``hero="cover"``: the photo fills the section under a
      scrim, copy over it;
    * a photo and ``hero="split"``: copy on the page colour, the photo
      framed beside it (under it on a phone);
    * no photo: the solid hero, with up to three of the merchant's own
      items in a card beside the copy when there is a menu.

    ``seal`` is the round seal of the atelier and block looks
    (``studio.render_seal``): it sits on the corner of the framed photo, or
    of the section when the photo fills it or there is none.

    ``frame`` is the shape of a look's photo frame ("3:4") when it is far
    from the hero's own 16:9 crop: the framed photo is then cropped to it.
    """
    has_photo = bool(spec.hero_url)
    split = has_photo and hero == "split"
    over_photo = has_photo and not split
    kicker = f'<span class="bs-kicker">{esc(copy.kicker)}</span>' if copy.kicker else ""
    ctas = []
    if spec.wa_digits:
        ctas.append(primary_cta(spec, on_dark=over_photo))
    ctas.append(secondary_cta(spec, on_dark=over_photo))
    h1_cls = "bs-h1 bs-h1-long" if len(copy.headline or "") >= LONG_HEADLINE_FROM else "bs-h1"
    text = (
        f'<div class="bs-hero-copy">{kicker}<h1 class="{h1_cls}">{esc(copy.headline)}</h1>'
        f'<p class="bs-sub">{esc(copy.subheadline)}</p>'
        f'<div class="bs-cta-row">{"".join(ctas)}</div>{_hero_notes(spec)}</div>'
    )
    if not has_photo:
        card = _hero_card(spec)
        wrap_cls = "bs-wrap bs-has-card" if card else "bs-wrap"
        return f'<section class="bs-hero bs-hero-solid" id="home"><div class="{wrap_cls}">{text}{card}</div>{seal}</section>'
    label = f'<span class="bs-ai-label">{esc(AI_LABEL[spec.lang])}</span>' if spec.hero_illustrative else ""
    src, width, height = spec.hero_url, 1600, 900
    if split and frame:
        from app.services.image_intelligence import recrop
        framed = recrop(src, frame)
        if framed != src:
            fw, fh = (int(n) for n in frame.split(":"))
            src, width, height = framed, 900, round(900 * fh / fw)
    media = (
        f'<div class="bs-hero-media"><img src="{esc(src)}" alt="{esc(spec.business_name)}" '
        f'width="{width}" height="{height}" fetchpriority="high">{label}</div>'
    )
    if split:
        return (
            f'<section class="bs-hero" id="home" data-hero="split"><div class="bs-wrap">{text}'
            f'<div class="bs-hero-figure">{media}{seal}</div></div></section>'
        )
    return f'<section class="bs-hero" id="home">{media}<div class="bs-hero-scrim"></div><div class="bs-wrap">{text}</div>{seal}</section>'


def render_options_strip(spec: SiteSpec) -> str:
    if not spec.option_chips:
        return ""
    title = "Spice level" if spec.lang == "en" else "Tahap pedas"
    chips = "".join(f'<span class="bs-chip">{icon(c.icon)}{esc(c.label)}</span>' for c in spec.option_chips)
    return f'<div class="bs-strip" id="options" aria-label="{esc(title)}"><div class="bs-wrap"><span class="bs-strip-title">{esc(title)}</span>{chips}</div></div>'


#: A promotion line from this many characters is set one step smaller.
LONG_PROMO_FROM = 90


def render_promo(spec: SiteSpec) -> str:
    """The promotion band: the merchant's own sentence, its conditions
    when they gave them, and the WhatsApp button."""
    promo = spec.promo
    if promo is None or not promo.text:
        return ""
    words = extra_section_words(spec)
    text_cls = "bs-promo-text bs-promo-long" if len(promo.text) >= LONG_PROMO_FROM else "bs-promo-text"
    detail = f'<p class="bs-promo-detail">{esc(promo.detail)}</p>' if promo.detail else ""
    cta = f'<div class="bs-promo-cta">{promo_cta(spec)}</div>' if spec.wa_digits else ""
    return (
        f'<section class="bs-promo" id="promo" aria-label="{esc(words["promo"])}"><div class="bs-wrap"><div class="bs-promo-card">'
        f'<div class="bs-promo-body"><span class="bs-promo-tag">{icon("tag")}{esc(words["promo"])}</span>'
        f'<p class="{text_cls}">{esc(promo.text)}</p>{detail}</div>{cta}</div></div></section>'
    )


def render_banners(spec: SiteSpec) -> str:
    if not spec.banners:
        return ""
    cards = []
    for b in spec.banners:
        ic = "gift" if b.kind == "refill" else "tag"
        cards.append(f'<div class="bs-banner">{icon(ic)}<div><strong>{esc(b.title)}</strong><p>{esc(b.text)}</p></div></div>')
    return f'<section class="bs-banners" id="info"><div class="bs-wrap">{"".join(cards)}</div></section>'


def render_menu_section(spec: SiteSpec, copy: Copy, *, alt: bool = False) -> str:
    """The heading, the category jump links and an EMPTY slot;
    ``menu_fidelity`` renders the items."""
    if not spec.has_menu:
        return ""
    words = catalogue_words(spec)
    cats = named_categories(spec)
    jump = ""
    if len(cats) >= MIN_CATEGORIES_FOR_JUMP_LINKS:
        label = "Categories" if spec.lang == "en" else "Kategori"
        links = "".join(f'<a href="#{category_anchor(i)}">{esc(c)}</a>' for i, c in enumerate(cats, 1))
        jump = f'<nav class="bs-cats" aria-label="{esc(label)}">{links}</nav>'
    # One filled button for the whole list (each row is its own quiet
    # order link), with the line that says the rows can be tapped.
    closing = ""
    if spec.wa_digits:
        s = strings(spec)
        kind = cta_vertical(spec)
        hint_key = "food" if spec.is_food else (kind if kind in ("salon", "services") else "general")
        closing = f'<div class="bs-menu-cta" data-binaapp-not-item><p>{esc(s["hint_tap_" + hint_key])}</p>{primary_cta(spec)}</div>'
    return (
        f'<section class="{_section_cls("", alt)}" id="menu"><div class="bs-wrap">{_head(words["heading"], copy.menu_lead)}'
        f'{jump}<div id="{MENU_SLOT_ID}"></div>{closing}</div></section>'
    )


def render_coming_soon(spec: SiteSpec, *, alt: bool = True) -> str:
    if not spec.coming_soon:
        return ""
    title = "Coming soon" if spec.lang == "en" else "Akan datang"
    items = "".join(f"<li>{esc(i)}</li>" for i in spec.coming_soon[:12])
    return (
        f'<section class="{_section_cls("", alt)}" id="coming-soon"><div class="bs-wrap">{_head(title)}'
        f'<ul class="bs-soon-list">{items}</ul></div></section>'
    )


def about_facts(spec: SiteSpec) -> List[Tuple[str, str]]:
    """Facts about the BUSINESS that help a customer decide, all from the
    merchant's data. Shown only as a row of two or more: one alone reads
    as filler. A count of the page's own items or categories is not a
    fact about the business (the menu is right there), so none is made."""
    en = spec.lang == "en"
    facts: List[Tuple[str, str]] = []
    if spec.is_24h:
        facts.append(("24h", "open every day" if en else "buka setiap hari"))
    if spec.delivery_available:
        facts.append(("Delivery" if en else "Hantar", "we deliver" if en else "penghantaran tersedia"))
    return facts if len(facts) >= 2 else []


def render_about(spec: SiteSpec, copy: Copy, *, alt: bool = False) -> str:
    paras = "".join(f"<p>{esc(p)}</p>" for p in copy.about_paragraphs)
    photo = ""
    if spec.about_url:
        label = f'<span class="bs-ai-label">{esc(AI_LABEL[spec.lang])}</span>' if spec.about_illustrative else ""
        photo = f'<div class="bs-about-photo"><img src="{esc(spec.about_url)}" alt="{esc(spec.business_name)}" loading="lazy" width="800" height="600">{label}</div>'
    facts = "".join(f'<div class="bs-fact"><strong>{esc(v)}</strong><span>{esc(k)}</span></div>' for v, k in about_facts(spec))
    facts_html = f'<div class="bs-about-facts">{facts}</div>' if facts else ""
    wrap_cls = "bs-wrap" + (" bs-has-photo" if photo else "")
    return (
        f'<section class="{_section_cls("bs-about", alt)}" id="about"><div class="{wrap_cls}">'
        f'<div class="bs-about-text"><div class="bs-about-head"><h2 class="bs-h2">{esc(copy.about_title)}</h2>'
        f'<div class="bs-rule" aria-hidden="true"></div></div>'
        f'<div class="bs-about-body">{paras}{facts_html}</div></div>'
        f"{photo}</div></section>"
    )


def render_gallery(spec: SiteSpec, *, alt: bool = False) -> str:
    """The gallery's photos in a grid drawn for their count, a generated
    one under the same label the hero and the about picture carry."""
    photos = spec.gallery
    if not photos:
        return ""
    words = extra_section_words(spec)
    label = f'<span class="bs-ai-label">{esc(AI_LABEL[spec.lang])}</span>'
    tiles = "".join(
        f'<figure class="bs-gal-item"><img src="{esc(p.url)}" alt="{esc(p.alt)}" loading="lazy" width="800" height="800">'
        f'{label if p.illustrative else ""}</figure>'
        for p in photos
    )
    return (
        f'<section class="{_section_cls("bs-gallery", alt)}" id="gallery"><div class="bs-wrap">{_head(words["gallery"])}'
        f'<div class="bs-gal bs-gal-{len(photos)}">{tiles}</div></div></section>'
    )


def _stars(rating: int, lang: str) -> str:
    if not rating:
        return ""
    label = f"{rating} out of 5 stars" if lang == "en" else f"{rating} daripada 5 bintang"
    stars = "".join(f'<span class="{"bs-star" if i < rating else "bs-star bs-star-off"}">{icon("star")}</span>' for i in range(5))
    return f'<div class="bs-stars" role="img" aria-label="{esc(label)}">{stars}</div>'


def render_testimonials(spec: SiteSpec, *, alt: bool = False) -> str:
    """What customers said, exactly as the merchant supplied it: the
    quote, who said it when a name was given, stars when a rating was."""
    quotes = spec.testimonials
    if not quotes:
        return ""
    words = extra_section_words(spec)
    cards = []
    for t in quotes:
        who = ""
        if t.name:
            initial = next((ch for ch in t.name if ch.isalnum()), "")
            who = (
                f'<figcaption class="bs-quote-who"><span class="bs-quote-initial" aria-hidden="true">{esc(initial.upper())}</span>'
                f'<span class="bs-quote-name">{esc(t.name)}</span></figcaption>'
            )
        cards.append(
            f'<figure class="bs-quote"><span class="bs-quote-mark" aria-hidden="true">{icon("quote")}</span>{_stars(t.rating, spec.lang)}'
            f'<blockquote><p>{esc(t.text)}</p></blockquote>{who}</figure>'
        )
    # 1 = one large quote; 2 and 4 = two columns; 3, 5 and 6 = three (five
    # as a row of three over a row of two, so no row ends on a gap).
    n = len(cards)
    count_cls = "bs-quotes-1" if n == 1 else ("bs-quotes-2" if n in (2, 4) else ("bs-quotes-3 bs-quotes-5" if n == 5 else "bs-quotes-3"))
    return (
        f'<section class="{_section_cls("bs-testimonials", alt)}" id="testimonials"><div class="bs-wrap">{_head(words["testimonials"])}'
        f'<div class="bs-quotes {count_cls}">{"".join(cards)}</div></div></section>'
    )


def render_faq(spec: SiteSpec, *, alt: bool = False) -> str:
    """Questions and answers as native disclosure rows (no script); the
    first is open so the section never looks like a list of dead links."""
    faqs = spec.faqs
    if not faqs:
        return ""
    words = extra_section_words(spec)
    rows = "".join(
        f'<details class="bs-faq-item"{" open" if i == 0 else ""}><summary><span>{esc(f.question)}</span>{icon("chevron")}</summary>'
        f'<div class="bs-faq-answer"><p>{esc(f.answer)}</p></div></details>'
        for i, f in enumerate(faqs)
    )
    more = ""
    if spec.wa_digits:
        from app.services.whatsapp_prefill import default_prefill
        ask = "Have another question?" if spec.lang == "en" else "Ada soalan lain?"
        link = "Ask us on WhatsApp" if spec.lang == "en" else "Tanya kami di WhatsApp"
        href = wa_link(spec.wa_digits, default_prefill(spec.lang, "general"))
        more = (
            f'<p class="bs-faq-more">{esc(ask)} <a href="{esc(href)}" target="_blank" rel="noopener">'
            f'{icon("whatsapp")}{esc(link)}</a></p>'
        )
    return (
        f'<section class="{_section_cls("bs-faq", alt)}" id="faq"><div class="bs-wrap">{_head(words["faq"])}'
        f'<div class="bs-faq-body"><div class="bs-faq-list">{rows}</div>{more}</div></div></section>'
    )


def _email_label(spec: SiteSpec) -> str:
    return "Email" if spec.lang == "en" else "E-mel"


def _info_rows(spec: SiteSpec) -> str:
    s = strings(spec)
    rows: List[str] = []
    if spec.address:
        rows.append(f'<div class="bs-info-row">{icon("pin")}<div><strong>{esc(s["label_address"])}</strong><span>{esc(spec.address)}</span></div></div>')
    if spec.is_24h or spec.hours:
        hours = ("Open 24 hours, every day" if spec.lang == "en" else "Buka 24 jam, setiap hari") if spec.is_24h else spec.hours
        rows.append(f'<div class="bs-info-row">{icon("clock")}<div><strong>{esc(s["heading_hours"])}</strong><span>{esc(hours)}</span></div></div>')
    if spec.wa_digits:
        rows.append(f'<div class="bs-info-row">{icon("phone")}<div><strong>{esc(s["cta_call"])}</strong><a href="{esc(tel_link(spec.wa_digits))}">{esc(spec.phone_display)}</a></div></div>')
    if spec.email:
        rows.append(f'<div class="bs-info-row">{icon("mail")}<div><strong>{_email_label(spec)}</strong><a href="mailto:{esc(spec.email)}">{esc(spec.email)}</a></div></div>')
    return "".join(rows)


def render_location(spec: SiteSpec, *, alt: bool = True) -> str:
    """Address card + the maps slot. The slot is filled by
    ``TemplateService.inject_google_maps`` (iframe + Maps/Waze buttons);
    the ``bs-map`` box never clips it."""
    if not spec.address:
        return ""
    s = strings(spec)
    map_html = f'<div class="bs-map"><div id="{MAPS_SLOT_ID}"></div></div>' if spec.include_maps else ""
    grid_cls = "bs-grid" if map_html else "bs-grid bs-solo"
    # "Lokasi & Waktu" only when opening hours are shown under it.
    heading = s["heading_location"] if (spec.is_24h or spec.hours) else s["nav_location"]
    return (
        f'<section class="{_section_cls("bs-location", alt)}" id="location"><div class="bs-wrap">{_head(heading)}'
        f'<div class="{grid_cls}"><div class="bs-info-card">{_info_rows(spec)}</div>{map_html}</div></div></section>'
    )


def render_contact(spec: SiteSpec, copy: Copy) -> str:
    """The closing band: one message, the ways to reach the business, and
    the booking form's slot."""
    s = strings(spec)
    ctas: List[str] = []
    if spec.wa_digits:
        ctas.append(primary_cta(spec))
        ctas.append(f'<a class="bs-btn bs-btn-ghost" href="{esc(tel_link(spec.wa_digits))}">{icon("phone")}{esc(s["cta_call"])} {esc(spec.phone_display)}</a>')
    if spec.email:
        ctas.append(f'<a class="bs-btn bs-btn-ghost" href="mailto:{esc(spec.email)}">{icon("mail")}{_email_label(spec)}</a>')
    socials = "".join(
        f'<a class="bs-btn bs-btn-ghost" href="{esc(url)}" target="_blank" rel="noopener">{icon(name)}{esc(name.title())}</a>'
        for name, url in spec.socials.items() if name in ("instagram", "facebook", "tiktok")
    )
    # No WhatsApp number: the page's chat is the way to reach the business,
    # so the closing band carries a button that opens it. The button stays
    # hidden until the chat is on the page (a preview has none).
    chat = ""
    if not spec.wa_digits:
        label = "Chat with us" if spec.lang == "en" else "Chat dengan kami"
        chat = (f'<button type="button" class="bs-btn bs-btn-primary bs-chat-open" hidden>'
                f'{icon("chat")}{esc(label)}</button>')
    rows = _info_rows(spec)
    info = "" if (spec.address or not rows) else f'<div class="bs-info-card">{rows}</div>'
    form_slot = f'<div id="{CONTACT_SLOT_ID}"></div>' if spec.include_contact_form else ""
    row = f'<div class="bs-cta-row">{chat}{"".join(ctas)}{socials}</div>' if (chat or ctas or socials) else ""
    return (
        f'<section class="bs-section bs-contact" id="contact"><div class="bs-wrap">{_head(s["heading_contact"], copy.contact_lead)}'
        f"{row}{info}{form_slot}</div></section>{CHAT_OPEN_SCRIPT if chat else ''}"
    )


def render_footer(spec: SiteSpec, copy: Copy, wordmark: str = "") -> str:
    """Brand + tagline, page links, contact details, the studio looks'
    wordmark, then a closing row.
    The closing row is the footer's LAST container on purpose: the
    payment QR is inserted before the footer's last ``</div>`` and so
    lands beside the copyright line."""
    s = strings(spec)
    brand = (f'<img src="{esc(spec.logo_url)}" alt="" width="120" height="40">' if spec.logo_url else "") + f"<span>{esc(spec.business_name)}</span>"
    links = "".join(f'<li><a href="{href}">{esc(label)}</a></li>' for href, label in _all_links(spec))
    contact: List[str] = []
    if spec.wa_digits:
        contact.append(f'<li><a href="{esc(wa_link(spec.wa_digits, ""))}" target="_blank" rel="noopener">WhatsApp {esc(spec.phone_display)}</a></li>')
        contact.append(f'<li><a href="{esc(tel_link(spec.wa_digits))}">{esc(s["cta_call"])}: {esc(spec.phone_display)}</a></li>')
    if spec.email:
        contact.append(f'<li><a href="mailto:{esc(spec.email)}">{esc(spec.email)}</a></li>')
    if spec.address:
        contact.append(f"<li>{esc(spec.address)}</li>")
    pay = ""
    if spec.payment_methods:
        badges = "".join(f"<span>{esc(s['payment_cod'] if p == 'cod' else s['payment_qr'])}</span>" for p in spec.payment_methods if p in ("cod", "qr"))
        if badges:
            pay = f'<div class="bs-footer-pay">{badges}</div>'
    social = "".join(
        f'<a href="{esc(url)}" target="_blank" rel="noopener" aria-label="{esc(name.title())}">{icon(name)}</a>'
        for name, url in spec.socials.items() if name in ("instagram", "facebook", "tiktok")
    )
    social_html = f'<div class="bs-footer-social">{social}</div>' if social else ""
    # The footer line is shown only when it says something the hero did
    # not: the same sentence at the top and the bottom of one page reads
    # as generated.
    tagline = f'<p class="bs-footer-tag">{esc(copy.tagline)}</p>' if copy.tagline and not _same_line(copy.tagline, copy.subheadline) else ""
    import datetime as _dt
    year = _dt.date.today().year
    links_title = s["nav_menu"] if spec.is_food else ("Explore" if spec.lang == "en" else "Pautan")
    # A heading over an empty list is a broken column: with no number, email
    # or address the footer has two columns. (The opening hours are not put
    # there instead: the contact band right above already shows them.)
    contact_col = f'<div><h4>{esc(s["heading_contact"])}</h4><ul>{"".join(contact)}</ul></div>' if contact else ""
    return (
        '<footer class="bs-footer" id="footer"><div class="bs-wrap bs-footer-grid">'
        f'<div><a class="bs-brand" href="#top">{brand}</a>{tagline}{pay}{social_html}</div>'
        f'<div><h4>{esc(links_title)}</h4><ul>{links}</ul></div>'
        f'{contact_col}'
        f'</div>{wordmark}<div class="bs-wrap bs-footer-end"><p class="bs-footer-bottom">© {year} {esc(spec.business_name)}. {esc(s["footer_rights"])}.</p></div></footer>'
    )
