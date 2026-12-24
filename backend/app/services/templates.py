"""
Template Service
Handles website type detection and feature injection
"""

from typing import List, Dict, Optional
from loguru import logger
import re
from html import escape as html_escape
import json

from app.services.business_types import (
    detect_business_type,
    get_business_config,
    detect_item_category,
    generate_category_buttons_from_menu,
    get_delivery_button_label,
    get_order_config,
)
from app.services.delivery_markers import has_delivery_button
from app.services.menu_validator import log_menu_flow
from app.services.widget_catalogue import WIDGETS, WidgetSpec
from app.utils.html_inject import insert_before_body, insert_before_footer


# ─── Widget theme (delivery/ordering UI) ────────────────────────────────────
# The injected ordering UI inherits the generated site's palette via CSS
# variables. When no palette can be extracted from the site (no CSS vars, no
# Tailwind config colours) it falls back to this neutral dark theme instead
# of the legacy template orange.
WIDGET_FALLBACK_PRIMARY = "#374151"        # gray-700
WIDGET_FALLBACK_PRIMARY_DARK = "#1f2937"   # gray-800
WIDGET_FALLBACK_SECONDARY = "#4b5563"      # gray-600

# Literal template-orange values used throughout the injected ordering UI
# fragments, mapped to the theme CSS variables. Applied ONLY to the fragments
# this module generates — never to the merchant's own page content.
_WIDGET_THEME_SUBSTITUTIONS = [
    ("rgba(234,88,12,0.2)", "var(--binaapp-primary-ring)"),
    ("rgba(234,88,12,0.3)", "var(--binaapp-primary-glow)"),
    ("rgba(234,88,12,0.4)", "var(--binaapp-primary-glow)"),
    ("#fff7ed", "var(--binaapp-primary-soft)"),
    ("#f97316", "var(--binaapp-primary)"),
    ("#ea580c", "var(--binaapp-primary-dark)"),
]


#: Address fragments that stay upper-case in Malaysian addresses. "NO." and
#: "JALAN" become "No." / "Jalan", but a postcode, a state abbreviation or a
#: block code like "L7/L is not a word to title-case.
_ADDRESS_KEEP_UPPER = frozenset({
    "KL", "PJ", "JB", "MY", "WP", "KLCC", "USJ", "TTDI", "PPR", "KM",
})


def normalize_display_address(address: str) -> str:
    """Merchant-typed address -> something fit for a heading.

    Merchants type addresses however the form lets them, and the reported
    page put one straight into an <h2>:

        "NO.41 JALAN KRISTAL L7/L, 40000, shah alam"

    Shouted street name, lower-case town, in the same line. This title-cases
    the words while leaving alone the tokens that are not words: postcodes,
    unit/block codes (L7/L, 2A), and the handful of Malaysian abbreviations
    that are genuinely upper-case.
    """
    text = re.sub(r"\s+", " ", str(address or "")).strip()
    if not text:
        return ""

    def _word(token: str) -> str:
        bare = token.strip(".,")
        if not bare:
            return token
        if bare.upper() in _ADDRESS_KEEP_UPPER:
            return token.upper()
        # Anything carrying a digit is a code, not a word: 40000, L7/L, 2A.
        if any(ch.isdigit() for ch in bare):
            return token.upper() if bare.isupper() else token
        # Mixed-case the merchant chose deliberately ("McDonald") survives.
        if not (token.isupper() or token.islower()):
            return token
        return token.capitalize()

    # "NO.41" -> "No.41": split on the dot so the prefix title-cases but the
    # number stays put.
    parts = []
    for token in text.split(" "):
        if "." in token and not token.startswith("."):
            head, _, tail = token.partition(".")
            parts.append(f"{_word(head)}.{tail}")
        else:
            parts.append(_word(token))
    return " ".join(parts)


def _normalize_hex(color: str) -> Optional[str]:
    """Return a #rrggbb string, or None when `color` isn't a usable hex.

    Accepts the CSS hex forms the theme extractor can surface: #rgb, #rgba,
    #rrggbb and #rrggbbaa (alpha channels are dropped — the widget theme
    derives its own tints)."""
    if not color or not isinstance(color, str):
        return None
    c = color.strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", c) or len(c) in (6, 8):
        return None
    if len(c) == 5:   # #rgba → #rgb
        c = c[:4]
    if len(c) == 4:   # #rgb → #rrggbb
        c = "#" + "".join(ch * 2 for ch in c[1:])
    if len(c) == 9:   # #rrggbbaa → #rrggbb
        c = c[:7]
    return c.lower()


def _shade_hex(color: str, amount: int) -> str:
    """Lighten (amount>0) or darken (amount<0) a #rrggbb colour."""
    c = _normalize_hex(color) or WIDGET_FALLBACK_PRIMARY
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    r, g, b = (max(0, min(255, v + amount)) for v in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def submit_button_colours(primary: str) -> "tuple[str, str]":
    """A filled button in the brand colour and a text colour on it that
    meets WCAG AA (4.5:1): white when white passes, else near-black, else
    white."""
    from app.services.theme_patcher import contrast_ratio
    norm = _normalize_hex(primary)
    bg = primary.strip() if norm else WIDGET_FALLBACK_PRIMARY
    norm = norm or WIDGET_FALLBACK_PRIMARY
    if contrast_ratio("#ffffff", norm) >= 4.5:
        return bg, "#ffffff"
    if contrast_ratio("#111111", norm) >= 4.5:
        return bg, "#111111"
    return bg, "#ffffff"


def _hex_with_alpha(color: str, alpha: int) -> str:
    """#rrggbb + 0-255 alpha → 8-digit #rrggbbaa."""
    c = _normalize_hex(color) or WIDGET_FALLBACK_PRIMARY
    return f"{c}{alpha:02x}"


def resolve_widget_theme(theme_tokens: Optional[Dict[str, str]]) -> Dict[str, str]:
    """Resolve the widget palette from extracted site theme tokens.

    Uses the site's primary/secondary (or accent) when extraction found
    them; otherwise the neutral dark fallback. Derived tints (soft/ring/
    glow) are computed from the resolved primary so hover/selection states
    always match.
    """
    tokens = theme_tokens or {}
    primary = _normalize_hex(tokens.get("primary"))
    if primary:
        primary_dark = _shade_hex(primary, -24)
        secondary = (
            _normalize_hex(tokens.get("secondary"))
            or _normalize_hex(tokens.get("accent"))
            or _shade_hex(primary, 28)
        )
    else:
        primary = WIDGET_FALLBACK_PRIMARY
        primary_dark = WIDGET_FALLBACK_PRIMARY_DARK
        secondary = WIDGET_FALLBACK_SECONDARY
    return {
        "primary": primary,
        "primary_dark": primary_dark,
        "secondary": secondary,
        "primary_soft": _hex_with_alpha(primary, 0x14),
        "primary_ring": _hex_with_alpha(primary, 0x33),
        "primary_glow": _hex_with_alpha(primary, 0x59),
    }


_EMPTY_BG_URL_RE = re.compile(
    r"background-image\s*:\s*url\(\s*['\"]?\s*['\"]?\s*\)",
    re.IGNORECASE,
)
#: Neutral repaint for a background whose URL was stripped. Matches the colours
#: LAYOUT_SAFETY_CSS rule (e) used, so behaviour is unchanged when the rule is
#: eventually retired.
_STRIPPED_BG_REPLACEMENT = (
    "background-image: linear-gradient(135deg, #64748b 0%, #334155 100%); "
    "background-color: #475569"
)


def _repaint_emptied_background_urls(html: str) -> str:
    """Replace `background-image: url()` with a neutral gradient.

    Stripping a banned stock URL out of an inline style leaves an empty
    url(), which renders as a blank block. Repainting here — at the point we
    create the problem — means the page is correct as authored rather than
    correct only because a CSS guard patched it at serve time.
    """
    if not html or "url(" not in html:
        return html
    return _EMPTY_BG_URL_RE.sub(_STRIPPED_BG_REPLACEMENT, html)


def resolve_widget_primary_color(html: Optional[str]) -> str:
    """Primary colour for an injected widget: extracted from the site's own
    palette (CSS variables / Tailwind config), neutral dark fallback when
    nothing usable is found. One helper so every injection path resolves
    the colour identically."""
    try:
        from app.services.ai_service import extract_theme_tokens
        tokens = extract_theme_tokens(html or "") or {}
    except Exception as theme_err:
        logger.warning(f"⚠️ Widget theme extraction failed: {theme_err}")
        tokens = {}
    return _normalize_hex(tokens.get("primary")) or WIDGET_FALLBACK_PRIMARY_DARK


def widget_theme_css_vars(theme: Dict[str, str]) -> str:
    """CSS custom-property block the themed widget fragments resolve against."""
    return (
        ":root {\n"
        f"    --binaapp-primary: {theme['primary']};\n"
        f"    --binaapp-primary-dark: {theme['primary_dark']};\n"
        f"    --binaapp-secondary: {theme['secondary']};\n"
        f"    --binaapp-primary-soft: {theme['primary_soft']};\n"
        f"    --binaapp-primary-ring: {theme['primary_ring']};\n"
        f"    --binaapp-primary-glow: {theme['primary_glow']};\n"
        "}"
    )


def _theme_widget_fragment(fragment: str) -> str:
    """Swap the fragment's hardcoded template-orange literals for the theme
    CSS variables. Call on widget fragments only, never on site content."""
    for literal, var in _WIDGET_THEME_SUBSTITUTIONS:
        fragment = fragment.replace(literal, var)
    return fragment


def _find_widget_slot(html: str, widget: WidgetSpec) -> Optional[str]:
    """Return the slot id present in `html`, or None if no slot was emitted.

    Checks the widget's canonical `slot_id` first, then aliases. The
    injection layer uses this to decide whether to do an inline
    replacement (preferred — the AI placed the widget in a semantically
    correct location) or fall back to the legacy floating/append style.
    """
    if not html or not widget:
        return None
    candidates = [widget.slot_id, *widget.aliases]
    for candidate in candidates:
        if not candidate:
            continue
        # Match id="x" OR id='x' on a div. Cheaper than full HTML parse,
        # and matches the same pattern the prompt instructs the AI to
        # emit.
        if (
            f'id="{candidate}"' in html
            or f"id='{candidate}'" in html
        ):
            return candidate
    return None


def _log_slot_lookup(
    widget_id: str,
    slot_found: bool,
    website_id: Optional[str] = None,
    generation_count: Optional[int] = None,
) -> None:
    """Emit a single tagged line per slot lookup so we can aggregate the
    AI's slot-emission rate (slot_found=True) vs. the legacy fallback
    (slot_found=False) from log search.

    Tag `[slot_lookup]` is unique in the codebase; Render's log search
    can group on it. INFO when the AI emitted the slot (the interesting
    case), DEBUG when it didn't (the common-but-noisy case).
    """
    site = website_id or "-"
    gen = generation_count if generation_count is not None else "-"
    line = (
        f"[slot_lookup] widget={widget_id} slot_found={slot_found} "
        f"website_id={site} generation_count={gen}"
    )
    if slot_found:
        logger.info(line)
    else:
        logger.debug(line)


_SLOT_SIZING_RE = re.compile(
    r"^(?:[a-z0-9]+:)*(?:aspect-\S+|h-\S+|max-h-\S+|overflow-(?:hidden|clip|y-hidden)|line-clamp-\S+)$"
)


def _unclip_slot(html: str, slot_id: str) -> str:
    """Drop fixed-height / aspect / overflow-clipping classes (and an inline
    height or overflow) from the slot's opening tag."""
    m = re.search(rf'<div\b[^>]*\bid=["\']{re.escape(slot_id)}["\'][^>]*>', html, re.IGNORECASE)
    if not m:
        return html
    tag = m.group(0)

    def _cls(cm: "re.Match") -> str:
        kept = [c for c in cm.group(2).split() if not _SLOT_SIZING_RE.match(c)]
        return f'class={cm.group(1)}{" ".join(kept)}{cm.group(1)}'

    new = re.sub(r'class=(["\'])(.*?)\1', _cls, tag, count=1)
    new = re.sub(r'(style=["\'][^"\']*?)\b(?:height|max-height|aspect-ratio|overflow)\s*:[^;"\']*;?', r"\1", new)
    # The page's own stylesheet can size the slot too (agp: .map-slot{
    # aspect-ratio:16/9; overflow:hidden}). Inline style beats it.
    unclip = "aspect-ratio:auto;height:auto;max-height:none;overflow:visible"
    if re.search(r'\bstyle=["\']', new):
        new = re.sub(r'(\bstyle=["\'])', rf"\g<1>{unclip};", new, count=1)
    else:
        new = new[:-1] + f' style="{unclip}">'
    return html[: m.start()] + new + html[m.end():]


def _section_shows_address(html: str, slot_id: Optional[str], address: str) -> bool:
    """The slot's section already prints the street address as text."""
    if not slot_id:
        return False
    m = re.search(rf'<div\b[^>]*\bid=["\']{re.escape(slot_id)}["\']', html or "", re.IGNORECASE)
    if not m:
        return False
    opens = list(re.finditer(r"<section\b", html[: m.start()], re.IGNORECASE))
    if not opens:
        return False
    start = opens[-1].start()
    end = html.find("</section>", m.start())
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html[start:end if end != -1 else len(html)])).lower()
    street = address.split(",")[0:2]
    key = ",".join(street).strip().lower()
    return bool(key) and re.sub(r"\s+", " ", key) in text


def _slot_has_section_heading(html: str, slot_id: str) -> bool:
    """True when the slot's enclosing <section> already has a heading
    (h1–h3) before the slot."""
    m = re.search(rf'<div[^>]*\bid=["\']{re.escape(slot_id)}["\']', html or "", re.IGNORECASE)
    if not m:
        return False
    opens = [o for o in re.finditer(r"<section\b", html[: m.start()], re.IGNORECASE)]
    if not opens:
        return False
    start = opens[-1].start()
    if re.search(r"</section>", html[start: m.start()], re.IGNORECASE):
        return False
    return bool(re.search(r"<h[1-3]\b", html[start: m.start()], re.IGNORECASE))


def _inject_into_slot(html: str, slot_id: str, inner_html: str) -> str:
    """Replace the contents of `<div id="slot_id">…</div>` with `inner_html`.

    Falls back to leaving the html untouched if the slot can't be matched
    (e.g. AI emitted a self-closing tag). The caller should then use the
    legacy injection path.
    """
    if not slot_id or not html:
        return html
    # Match either quoting style. `.*?` is non-greedy so we don't span
    # across other elements.
    pattern = re.compile(
        rf'(<div[^>]*\bid=["\']{re.escape(slot_id)}["\'][^>]*>).*?(</div>)',
        re.IGNORECASE | re.DOTALL,
    )
    if not pattern.search(html):
        return html
    return pattern.sub(lambda m: m.group(1) + inner_html + m.group(2), html, count=1)




FLOAT_GUARD_ID = "binaapp-float-guard"

#: Floating buttons step aside for content. Injected once per page (with the
#: WhatsApp float at generation time, and by the subdomain middleware at
#: serve time so sites generated before it existed get it too).
#:
#: * A float never sits on a price, a link, a button or a form field: while
#:   one is under it, the float fades out and lets taps through; it returns
#:   when the spot is clear. Checked on scroll and resize, at every width.
#: * The WhatsApp float is hidden while another WhatsApp button is already
#:   on screen (the hero button, an item's order link, the contact section):
#:   one WhatsApp action in view at a time.
#: * Phones get a smaller button (52px) and the home-indicator inset.
FLOAT_GUARD_SNIPPET = (
    '<style id="binaapp-float-guard-css">'
    "#whatsapp-button,#binaapp-chat-btn{transition:opacity .2s ease,transform .2s ease!important}"
    "#whatsapp-button{animation:none!important;margin-bottom:env(safe-area-inset-bottom,0px)}"
    "#whatsapp-button.binaapp-float-away,#binaapp-chat-btn.binaapp-float-away"
    "{opacity:0!important;pointer-events:none!important;transform:scale(.7)!important}"
    "@media (max-width:640px){#whatsapp-button{width:52px!important;height:52px!important}"
    "#whatsapp-button svg{width:28px;height:28px}}"
    "@media (prefers-reduced-motion:reduce){#whatsapp-button,#binaapp-chat-btn{transition:none!important}}"
    "</style>"
    '<script id="binaapp-float-guard">(function(){'
    "if(window.__binaappFloatGuard)return;window.__binaappFloatGuard=1;"
    "var FLOATS='#whatsapp-button,#binaapp-chat-btn';"
    "var PROTECT='a[href],button,summary,input,select,textarea,label,.bmf-price,.bs-hero-card-price,[data-price]';"
    "function isFloat(el){return !!(el&&el.closest&&el.closest(FLOATS+',#binaapp-chat-window,.binaapp-order-button'))}"
    "function isPrice(el){return el.children.length===0&&/RM\\s?\\d/.test(el.textContent||'')}"
    "function hits(a,b){return Math.min(a.right,b.right)-Math.max(a.left,b.left)>1&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1}"
    # Measure the float at its full size: one that is stepping aside is
    # scaled down, and judging the smaller box would bring it back on top.
    "function covers(f){var g=f.getBoundingClientRect(),w=f.offsetWidth,h=f.offsetHeight;if(!w||!h)return false;"
    "var cx=(g.left+g.right)/2,cy=(g.top+g.bottom)/2,r={left:cx-w/2,right:cx+w/2,top:cy-h/2,bottom:cy+h/2};"
    "var pad={left:r.left-4,right:r.right+4,top:r.top-4,bottom:r.bottom+4};"
    "var ps=document.querySelectorAll(PROTECT);for(var n=0;n<ps.length;n++){var p=ps[n];if(isFloat(p))continue;"
    "var b=p.getBoundingClientRect();if(b.bottom<pad.top||b.top>pad.bottom||!b.width||!b.height)continue;"
    "if(hits(pad,b)&&getComputedStyle(p).visibility!=='hidden')return true}"
    "var xs=[r.left+3,(r.left+r.right)/2,r.right-3],ys=[r.top+3,(r.top+r.bottom)/2,r.bottom-3];"
    "for(var i=0;i<3;i++)for(var j=0;j<3;j++){var els=document.elementsFromPoint(xs[i],ys[j]);"
    "for(var k=0;k<els.length;k++){var el=els[k];if(isFloat(el))continue;"
    "if(el===document.body||el===document.documentElement)break;"
    "if(el.closest(PROTECT)||isPrice(el))return true;"
    "var bg=getComputedStyle(el).backgroundColor;"
    "if(bg&&bg!=='transparent'&&!/,\\s*0\\)$/.test(bg))break}}"
    "return false}"
    "function waInView(wa){var as=document.querySelectorAll('a[href*=\"wa.me\"],a[href*=\"api.whatsapp.com\"]');"
    "var vh=window.innerHeight,vw=window.innerWidth;"
    "for(var i=0;i<as.length;i++){var a=as[i];if(a===wa||isFloat(a))continue;"
    "var r=a.getBoundingClientRect();if(r.width<8||r.height<8)continue;"
    "var cs=getComputedStyle(a);if(cs.visibility==='hidden'||cs.display==='none')continue;"
    "var cy=(r.top+r.bottom)/2,cx=(r.left+r.right)/2;"
    "if(cy>0&&cy<vh&&cx>0&&cx<vw&&document.elementFromPoint(cx,cy)&&a.contains(document.elementFromPoint(cx,cy)))return true}"
    "return false}"
    "function check(){var wa=document.getElementById('whatsapp-button'),chat=document.getElementById('binaapp-chat-btn');"
    "if(document.documentElement.classList.contains('binaapp-chat-open'))return;"
    "if(wa)wa.classList.toggle('binaapp-float-away',waInView(wa)||covers(wa));"
    "if(chat)chat.classList.toggle('binaapp-float-away',covers(chat))}"
    "var q=0;function later(){if(q)return;q=1;(window.requestAnimationFrame||setTimeout)(function(){q=0;check()})}"
    "window.addEventListener('scroll',later,{passive:true});window.addEventListener('resize',later);"
    "document.addEventListener('DOMContentLoaded',later);window.addEventListener('load',later);"
    "[300,1200,3000].forEach(function(t){setTimeout(later,t)});later()"
    "})();</script>"
)


def ensure_float_guard(html: str) -> str:
    """Add the float guard once, before ``</body>``; a page that already
    carries it is returned unchanged."""
    if FLOAT_GUARD_ID in (html or ""):
        return html
    if "</body>" in html:
        return insert_before_body(html, FLOAT_GUARD_SNIPPET)
    return html + FLOAT_GUARD_SNIPPET


class TemplateService:
    """Service for website template detection and feature injection"""

    # Keywords for website type detection
    WEBSITE_TYPES = {
        "restaurant": [
            "restoran", "restaurant", "cafe", "kedai makan", "makanan", "food",
            "menu", "hidangan", "nasi", "mamak", "warung", "gerai", "stall",
            "kopi", "minuman", "beverages", "tomyam", "goreng", "ayam"
        ],
        "booking": [
            "salon", "spa", "temujanji", "appointment", "booking", "tempahan",
            "clinic", "klinik", "doctor", "doktor", "studio", "gunting rambut",
            "barber", "workshop", "class", "kelas", "training", "latihan"
        ],
        "portfolio": [
            "portfolio", "photographer", "jurugambar", "designer", "artist",
            "freelancer", "creative", "works", "karya", "gallery", "galeri",
            "model", "videographer", "graphic", "architecture", "arkitek"
        ],
        "shop": [
            "kedai", "shop", "store", "toko", "butik", "boutique", "pakaian",
            "baju", "clothes", "fashion", "tudung", "hijab", "kasut", "shoes",
            "aksesori", "accessories", "produk", "products", "jualan", "jual"
        ],
        "general": []  # Fallback
    }

    # Keywords for feature detection
    FEATURE_KEYWORDS = {
        "whatsapp": [
            "whatsapp", "wa", "phone", "telefon", "hubungi", "contact",
            "order", "tempah", "call", "message", "chat"
        ],
        "cart": [
            "menu", "produk", "products", "jualan", "jual", "beli", "buy",
            "cart", "bakul", "order", "tempah", "harga", "price", "rm"
        ],
        "maps": [
            "address", "alamat", "location", "lokasi", "maps", "peta",
            "direction", "arah", "navigate", "tempat", "area", "cawangan"
        ],
        "booking": [
            "booking", "tempahan", "appointment", "temujanji", "reserve",
            "schedule", "jadual", "slot", "available", "tersedia"
        ],
        "contact": [
            "contact", "hubungi", "email", "form", "borang", "inquiry",
            "pertanyaan", "message", "mesej", "feedback", "maklumbalas"
        ]
    }

    def detect_website_type(self, description: str) -> str:
        """
        Detect website type based on description
        Returns: restaurant, booking, portfolio, shop, or general
        """
        description_lower = description.lower()

        # Count matches for each type
        type_scores = {}
        for website_type, keywords in self.WEBSITE_TYPES.items():
            if website_type == "general":
                continue

            score = sum(1 for keyword in keywords if keyword in description_lower)
            type_scores[website_type] = score

        # Get type with highest score
        if type_scores:
            best_type = max(type_scores.items(), key=lambda x: x[1])
            if best_type[1] > 0:
                logger.info(f"Detected website type: {best_type[0]} (score: {best_type[1]})")
                return best_type[0]

        logger.info("No specific type detected, using: general")
        return "general"

    def detect_features(self, description: str) -> List[str]:
        """
        Detect required features based on description
        Returns: List of features ["whatsapp", "cart", "maps", "booking", "contact"]
        """
        description_lower = description.lower()
        detected_features = []

        for feature, keywords in self.FEATURE_KEYWORDS.items():
            # Check if any keyword matches
            if any(keyword in description_lower for keyword in keywords):
                detected_features.append(feature)

        # Always include contact form
        if "contact" not in detected_features:
            detected_features.append("contact")

        logger.info(f"Detected features: {detected_features}")
        return detected_features

    #: Prefill text for the floating WhatsApp button, by page language.
    #: The floating button used to hardcode English ("Hi, I'm interested")
    #: while the menu-card CTAs generated by the prompt were Malay — two
    #: WhatsApp entry points on one page speaking different languages.
    #: One source, language-aware.
    WHATSAPP_DEFAULT_MESSAGE = {
        "ms": "Assalamualaikum, saya berminat dengan perkhidmatan anda",
        "en": "Hi, I'm interested in your services",
    }

    @classmethod
    def whatsapp_default_message(cls, language: Optional[str] = None, business_type: Optional[str] = None) -> str:
        """Language- AND vertical-appropriate WhatsApp prefill. Defaults to
        Malay — the product's primary market. A food business gets order
        wording ("saya nak order"); everything else keeps the enquiry line."""
        from app.services.whatsapp_prefill import default_prefill
        return default_prefill(language, business_type)

    @staticmethod
    def wa_me_number(phone_clean: str) -> str:
        """The form ``wa.me`` wants: digits only, no ``+``, no separators.

        Every inline CTA on a generated page already uses it; the floating
        button did not, and shipped ``wa.me/+60176119872`` next to five
        ``wa.me/60176119872`` links on the same page (mimk). WhatsApp is
        forgiving about the ``+`` in a browser and is not on every Android
        in-app webview, which is where a floating button gets tapped most.
        Display text keeps its ``+``; the LINK never has one.
        """
        return re.sub(r"\D", "", str(phone_clean or ""))

    def inject_whatsapp_button(
        self,
        html: str,
        phone_number: str,
        default_message: Optional[str] = None,
        theme_tokens: Optional[Dict[str, str]] = None,
        language: Optional[str] = None,
        business_type: Optional[str] = None,
    ) -> str:
        """
        Inject WhatsApp floating button into HTML.

        default_message=None resolves from `language` so the floating button
        speaks the same language as the page's other WhatsApp CTAs.

        `theme_tokens` is accepted for API parity with the other widget
        injectors. WhatsApp keeps the brand green (#25D366) regardless —
        users recognise it and changing the colour reduces conversions.
        Parameter is reserved for future ring/glow accent overrides.
        """
        _ = theme_tokens  # currently unused; see docstring above
        if not default_message:
            default_message = self.whatsapp_default_message(language, business_type)
        # Skip if a floating WhatsApp button is already in the page.
        # Re-injecting causes a duplicate that overlaps the contact section.
        if 'id="whatsapp-button"' in html or "id='whatsapp-button'" in html:
            logger.info("⏭️ Skipping WhatsApp button injection - already present")
            return html

        # A pulsing green button that opens a chat with a stranger is worse
        # than no button at all: the merchant loses the customer AND never
        # finds out. normalize_my_phone_digits returns "" for missing,
        # malformed and known-example numbers alike (60123456789 was this
        # pipeline's own default and shipped on live sites).
        from app.services.generation_validator import normalize_my_phone_digits

        digits = normalize_my_phone_digits(phone_number)
        if not digits:
            logger.warning(
                f"📵 Not rendering the WhatsApp button — unusable number ({phone_number!r})"
            )
            return html
        phone_clean = "+" + digits

        whatsapp_html = f"""
<!-- WhatsApp Floating Button -->
<a href="https://wa.me/{self.wa_me_number(phone_clean)}?text={default_message.replace(' ', '%20')}"
   id="whatsapp-button"
   target="_blank"
   rel="noopener"
   aria-label="WhatsApp"
   style="position:fixed;bottom:20px;right:20px;background:#25D366;color:white;
          width:60px;height:60px;border-radius:50%;display:flex;align-items:center;
          justify-content:center;font-size:30px;z-index:1000;text-decoration:none;
          box-shadow:0 4px 12px rgba(37,211,102,0.4);transition:all 0.3s ease;">
  <svg viewBox="0 0 24 24" width="32" height="32" fill="white">
    <path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.890-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z"/>
  </svg>
</a>
<style>
#whatsapp-button:hover {{
  transform: scale(1.1);
  box-shadow: 0 6px 20px rgba(37,211,102,0.6);
}}
</style>
"""

        # Inject before closing body tag
        if "</body>" in html:
            html = insert_before_body(html, whatsapp_html)
        else:
            html += whatsapp_html

        return ensure_float_guard(html)

    @staticmethod
    def map_direction_buttons(address: str, language: Optional[str] = None, *, lat: Optional[float] = None, lng: Optional[float] = None) -> str:
        """'Buka di Google Maps' + 'Waze' links for the address (or the
        pinned coordinates). An embed shows where; a button gets them there."""
        from urllib.parse import quote_plus
        addr = re.sub(r"\s+", " ", str(address or "")).strip()
        if not addr and lat is None:
            return ""
        is_en = str(language or "ms").lower().startswith("en")
        if lat is not None and lng is not None:
            gmaps = f"https://www.google.com/maps/dir/?api=1&destination={lat:.6f},{lng:.6f}"
            waze = f"https://waze.com/ul?ll={lat:.6f},{lng:.6f}&navigate=yes"
        else:
            gmaps = f"https://www.google.com/maps/search/?api=1&query={quote_plus(addr)}"
            waze = f"https://waze.com/ul?q={quote_plus(addr)}&navigate=yes"
        label_g = "Open in Google Maps" if is_en else "Buka di Google Maps"
        label_w = "Navigate with Waze" if is_en else "Waze"
        btn = (
            "display:inline-flex;align-items:center;gap:.5rem;padding:.65rem 1.1rem;border-radius:999px;"
            "font-weight:700;font-size:.95rem;text-decoration:none;border:2px solid var(--primary-color, currentColor);"
        )
        return (
            '<div class="binaapp-map-actions" style="display:flex;flex-wrap:wrap;justify-content:center;gap:.75rem;margin-top:1rem;">'
            f'<a href="{html_escape(gmaps)}" target="_blank" rel="noopener" style="{btn}background:var(--primary-color, #1C1917);color:var(--on-primary, #fff);">'
            f'<i class="fa-solid fa-location-dot" aria-hidden="true"></i> {label_g}</a>'
            f'<a href="{html_escape(waze)}" target="_blank" rel="noopener" style="{btn}background:transparent;color:var(--primary-color, inherit);">'
            f'<i class="fa-brands fa-waze" aria-hidden="true"></i> {label_w}</a>'
            "</div>"
        )

    def inject_google_maps(
        self,
        html: str,
        address: str,
        theme_tokens: Optional[Dict[str, str]] = None,
        website_id: Optional[str] = None,
        generation_count: Optional[int] = None,
        business_name: Optional[str] = None,
        language: Optional[str] = None,
    ) -> str:
        """
        Inject Google Maps embed into HTML.

        If the AI emitted a designated `binaapp-maps-slot` div, the embed
        is rendered there (correct semantic position). Otherwise we fall
        back to appending a full section before </body>.

        `website_id` and `generation_count` are passed through to slot-
        lookup logging only — they don't affect injection behaviour. Both
        are optional so existing callers keep working.
        """
        address_encoded = address.replace(' ', '+')
        tokens = theme_tokens or {}
        # var() first, literal token second: the block then follows the page
        # even after a theme repaint, and still renders if the page declares
        # no variables at all. The previous version hardcoded #1f2937 on
        # #f9fafb, so the map arrived as a light strip pasted onto whatever
        # the site's palette happened to be.
        heading_color = f"var(--primary-color, {tokens.get('primary', 'currentColor')})"
        heading_font = "var(--font-heading, inherit)"
        display_address = normalize_display_address(address)
        # Round 2 (§B7): the map block heading is the business name; the
        # address is body text beneath it, never a heading.
        _name = (business_name or "").strip()
        map_heading = html_escape(_name) if _name else "Lokasi Kami"

        # Slot-aware path first: when the AI-emitted slot already sits under
        # a section heading, the widget adds no heading of its own and no
        # 60px padding (agp.binaapp.my showed the business name twice, with
        # a band of empty space, under the page's own "Lokasi" heading).
        widget = WIDGETS.get("maps")
        slot_id = _find_widget_slot(html, widget) if widget else None
        compact = bool(slot_id) and _slot_has_section_heading(html, slot_id)
        heading_html = "" if compact else (
            f'<h2 style="text-align:center;font-size:clamp(1.75rem,4vw,2.5rem);margin-bottom:0.5rem;'
            f'color:{heading_color};font-family:{heading_font};">{map_heading}</h2>'
        )
        wrap_padding = "0" if compact else "60px 20px"

        # The section already prints the address (agp: an "Alamat" column
        # beside the map): the widget does not print it again.
        address_line = (
            "" if compact and _section_shows_address(html, slot_id, display_address) else
            f'<p style="text-align:center;margin:0 auto 1rem;max-width:40rem;">📍 {display_address}</p>'
        )
        # Inner contents (no outer <section> — caller decides container)
        maps_inner = f"""
  <div class="binaapp-map-widget" style="max-width:1200px;margin:0 auto;padding:{wrap_padding};">
    {heading_html}
    {address_line}
    <div style="position:relative;padding-bottom:56.25%;height:0;overflow:hidden;border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,0.15);">
      <iframe
        title="Peta lokasi {display_address}"
        src="https://www.google.com/maps?q={address_encoded}&output=embed"
        width="100%"
        height="100%"
        style="position:absolute;top:0;left:0;border:0;"
        loading="lazy"
        referrerpolicy="no-referrer-when-downgrade">
      </iframe>
    </div>
    {self.map_direction_buttons(address, language=language)}
  </div>
"""

        _log_slot_lookup(
            "maps",
            slot_found=bool(slot_id),
            website_id=website_id,
            generation_count=generation_count,
        )
        if slot_id:
            new_html = _inject_into_slot(html, slot_id, maps_inner)
            if new_html != html:
                # The model sized the slot for a bare iframe (agp: "aspect-
                # [16/9] overflow-hidden"); the widget's address line, 16:9
                # map and Google Maps / Waze buttons were clipped out of
                # sight. The slot gives up its fixed height and clipping.
                new_html = _unclip_slot(new_html, slot_id)
                logger.info(f"✅ Google Maps injected into AI-emitted slot '{slot_id}'")
                return new_html

        # Legacy/fallback: a real content section, placed where a content
        # section belongs — BEFORE the footer. Appending before </body> put
        # the map underneath the footer on every published site that had no
        # maps slot, which is how a full-width map ended up stranded below
        # the copyright line.
        maps_html = (
            f'\n<!-- Google Maps Section -->\n'
            f'<section id="location" style="background:var(--surface-color, transparent);'
            f'color:var(--text-color, inherit);">{maps_inner}</section>\n'
        )
        return insert_before_footer(html, maps_html)

    def inject_shopping_cart(self, html: str) -> str:
        """
        Inject shopping cart functionality into HTML
        """
        cart_js = """
<!-- Shopping Cart System -->
<div id="cart-icon" style="position:fixed;top:20px;right:20px;background:#3b82f6;color:white;
     width:50px;height:50px;border-radius:50%;display:flex;align-items:center;
     justify-content:center;cursor:pointer;z-index:999;box-shadow:0 4px 12px rgba(59,130,246,0.4);"
     onclick="toggleCart()">
  🛒
  <span id="cart-count" style="position:absolute;top:-5px;right:-5px;background:#ef4444;
        width:24px;height:24px;border-radius:50%;display:flex;align-items:center;
        justify-content:center;font-size:12px;font-weight:bold;">0</span>
</div>

<div id="cart-modal" style="display:none;position:fixed;top:0;right:0;width:100%;max-width:400px;
     height:100vh;background:white;box-shadow:-4px 0 20px rgba(0,0,0,0.2);z-index:1000;
     overflow-y:auto;padding:20px;">
  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;">
    <h3 style="margin:0;font-size:1.5rem;">🛒 Cart</h3>
    <button onclick="toggleCart()" style="background:none;border:none;font-size:1.5rem;cursor:pointer;">✕</button>
  </div>
  <div id="cart-items"></div>
  <div style="margin-top:20px;padding-top:20px;border-top:2px solid #e5e7eb;">
    <div style="display:flex;justify-content:space-between;font-size:1.2rem;font-weight:bold;margin-bottom:15px;">
      <span>Total:</span>
      <span id="cart-total">RM 0.00</span>
    </div>
    <button onclick="checkout()" style="width:100%;padding:15px;background:#25D366;color:white;
            border:none;border-radius:8px;font-size:1.1rem;font-weight:bold;cursor:pointer;">
      Checkout via WhatsApp
    </button>
  </div>
</div>

<script>
let cart = JSON.parse(localStorage.getItem('cart')) || [];

function addToCart(name, price) {
  const item = { name, price, quantity: 1, id: Date.now() };
  cart.push(item);
  localStorage.setItem('cart', JSON.stringify(cart));
  updateCartUI();

  // Show notification
  const notification = document.createElement('div');
  notification.textContent = '✓ Added to cart';
  notification.style.cssText = 'position:fixed;top:80px;right:20px;background:#10b981;color:white;padding:15px 25px;border-radius:8px;z-index:1001;animation:slideIn 0.3s ease';
  document.body.appendChild(notification);
  setTimeout(() => notification.remove(), 2000);
}

function removeFromCart(id) {
  cart = cart.filter(item => item.id !== id);
  localStorage.setItem('cart', JSON.stringify(cart));
  updateCartUI();
}

function updateCartUI() {
  const cartCount = document.getElementById('cart-count');
  const cartItems = document.getElementById('cart-items');
  const cartTotal = document.getElementById('cart-total');

  cartCount.textContent = cart.length;

  if (cart.length === 0) {
    cartItems.innerHTML = '<p style="text-align:center;color:#9ca3af;padding:40px 0;">Cart is empty</p>';
    cartTotal.textContent = 'RM 0.00';
    return;
  }

  let total = 0;
  cartItems.innerHTML = cart.map(item => {
    total += item.price;
    return `
      <div style="display:flex;justify-content:space-between;align-items:center;padding:15px;
           background:#f9fafb;border-radius:8px;margin-bottom:10px;">
        <div>
          <div style="font-weight:600;">${item.name}</div>
          <div style="color:#6b7280;">RM ${item.price.toFixed(2)}</div>
        </div>
        <button onclick="removeFromCart(${item.id})"
                style="background:#ef4444;color:white;border:none;padding:5px 10px;
                border-radius:6px;cursor:pointer;">Remove</button>
      </div>
    `;
  }).join('');

  cartTotal.textContent = `RM ${total.toFixed(2)}`;
}

function toggleCart() {
  const modal = document.getElementById('cart-modal');
  modal.style.display = modal.style.display === 'none' ? 'block' : 'none';
}

function checkout() {
  if (cart.length === 0) {
    alert('Your cart is empty!');
    return;
  }

  const orderText = cart.map(item => `${item.name} - RM ${item.price.toFixed(2)}`).join('%0A');
  const total = cart.reduce((sum, item) => sum + item.price, 0);
  const message = `Hi! I would like to order:%0A%0A${orderText}%0A%0ATotal: RM ${total.toFixed(2)}`;

  // Get WhatsApp number from the page's own button. There is no fallback
  // on purpose: sending the order to an example number loses it silently.
  const waButton = document.querySelector('a[href*="wa.me/"]');
  const waMatch = waButton ? waButton.href.match(/wa\.me\/(\d{8,15})/) : null;
  if (!waMatch) { return; }

  window.open(`https://wa.me/${waMatch[1]}?text=${message}`, '_blank');
}

// Initialize
updateCartUI();
</script>
<style>
@keyframes slideIn {
  from { transform: translateX(100%); opacity: 0; }
  to { transform: translateX(0); opacity: 1; }
}
</style>
"""

        # Inject before closing body tag
        if "</body>" in html:
            html = insert_before_body(html, cart_js)
        else:
            html += cart_js

        return html

    def inject_contact_form(
        self,
        html: str,
        email: str = "",
        theme_tokens: Optional[Dict[str, str]] = None,
        website_id: Optional[str] = None,
        generation_count: Optional[int] = None,
        language: Optional[str] = None,
    ) -> str:
        """
        Inject contact form into HTML.

        Uses the AI-emitted `binaapp-contact-slot` when present, otherwise
        falls back to appending a full section before </body>.
        Submit button colour follows the extracted site palette so it
        doesn't clash with the AI-chosen design.

        `website_id` and `generation_count` are passed through to slot-
        lookup logging only — they don't affect injection behaviour.
        """
        tokens = theme_tokens or {}
        primary = tokens.get("primary", "#3b82f6")
        accent = tokens.get("accent", primary)

        # WhatsApp is injected before this one, so the page already tells
        # us whether the booking has somewhere to go.
        has_whatsapp = "wa.me/" in html or "api.whatsapp.com" in html

        widget = WIDGETS.get("contact")
        slot_id = _find_widget_slot(html, widget) if widget else None
        _log_slot_lookup(
            "contact",
            slot_found=bool(slot_id),
            website_id=website_id,
            generation_count=generation_count,
        )
        if slot_id:
            slot_form_inner = self._build_contact_form_inner(
                email, primary, accent, container=False, language=language,
                has_whatsapp=has_whatsapp,
            )
            new_html = _inject_into_slot(html, slot_id, slot_form_inner)
            if new_html != html:
                logger.info(f"✅ Contact form injected into AI-emitted slot '{slot_id}'")
                return new_html

        # The fallback path (no slot in the page) renders the SAME form as
        # the slot path rather than a second, divergent copy. The two had
        # drifted: this one had a phone field and the slot one did not, and
        # only this one carried the submit handler's full message body.
        form_html = (
            "\n<!-- Contact Form Section -->\n"
            + self._build_contact_form_inner(
                email, primary, accent, container=True, language=language,
                has_whatsapp=has_whatsapp,
            )
            + "\n"
        )

        # Inject before closing body tag
        if "</body>" in html:
            html = insert_before_body(html, form_html)
        else:
            html += form_html

        return html

    #: The booking form's own copy, per page language. Every other injected
    #: widget is language-aware; this one was not, so a Malay page carrying
    #: a Malay WhatsApp button also carried "Name / Email / Message / Send
    #: Message" and an English alert — the exact split the floating button
    #: was fixed for.
    CONTACT_FORM_STRINGS = {
        "ms": {
            "heading": "Hubungi & Tempahan",
            "name": "Nama",
            "phone": "Nombor telefon",
            "email": "E-mel",
            "message": "Mesej / butiran tempahan",
            "submit": "Hantar tempahan",
            "sent": "Terima kasih! Kami akan hubungi anda tidak lama lagi.",
            "wa_label": "Tempahan",
        },
        "en": {
            "heading": "Contact & Booking",
            "name": "Name",
            "phone": "Phone number",
            "email": "Email",
            "message": "Message / booking details",
            "submit": "Send booking",
            "sent": "Thank you! We will get back to you shortly.",
            "wa_label": "Booking",
        },
    }

    @classmethod
    def contact_form_strings(cls, language: Optional[str] = None) -> Dict[str, str]:
        lang = str(language or "ms").lower()
        return cls.CONTACT_FORM_STRINGS["en" if lang.startswith("en") else "ms"]

    def _build_contact_form_inner(
        self,
        email: str,
        primary: str,
        accent: str,
        container: bool = True,
        language: Optional[str] = None,
        has_whatsapp: bool = True,
    ) -> str:
        """Render the booking form used by both the slot and the legacy
        fallback path. When `container=False`, the outer <section> is
        omitted so the caller (slot injection) can sit it inside its own
        <div>.

        Three things this form got wrong for as long as it has existed:

        * it spoke English on a Malay page;
        * the slot version had no PHONE field, on a feature whose label is
          "Borang Tempahan" — a booking with no number to call back is not
          a booking, and the merchant cannot answer it;
        * it painted itself #f9fafb with #374151 labels, so on a dark site
          it was a white sticker pasted over the design (the same defect
          the QR block was fixed for).

        Colours here are neutral and relative — `currentColor` borders over
        a faint grey wash — so the form reads on a cream page and on a
        near-black one without knowing which it is on.
        """
        t = self.contact_form_strings(language)
        # One solid brand colour, with the text colour that reads on it. The
        # old primary→accent gradient ended on the accent, which on many
        # themes is near-white, under white text (1.1:1 at the button's end).
        # The accent stays as the button's bottom edge, never under text.
        button_bg, button_fg = submit_button_colours(primary)
        field = (
            "width:100%;padding:12px;border:1px solid rgba(127,127,127,0.4);"
            "border-radius:8px;font-size:1rem;background:rgba(127,127,127,0.08);"
            "color:inherit;font-family:inherit;"
        )
        label = "display:block;margin-bottom:8px;font-weight:600;color:inherit;opacity:0.85;"
        # Ask for the channel the merchant can actually reply on. With a
        # WhatsApp number on the page the booking goes to WhatsApp and the
        # phone number is the reply address; without one it falls back to
        # mailto, and then an email nobody collected is a booking nobody can
        # answer. Every extra field costs completions, so it is one or the
        # other, never both.
        email_field = "" if has_whatsapp else f"""
      <div style="margin-bottom:20px;">
        <label style="{label}">{t['email']}</label>
        <input type="email" name="email" required autocomplete="email" style="{field}">
      </div>"""
        form = f"""
    <form id="contact-form" onsubmit="return handleContactSubmit(event)"
          style="background:transparent;color:inherit;padding:0;max-width:600px;margin:0 auto;">
      <div style="margin-bottom:20px;">
        <label style="{label}">{t['name']}</label>
        <input type="text" name="name" required autocomplete="name" style="{field}">
      </div>
      <div style="margin-bottom:20px;">
        <label style="{label}">{t['phone']}</label>
        <input type="tel" name="phone" required autocomplete="tel"
               inputmode="tel" style="{field}">
      </div>
      {email_field}
      <div style="margin-bottom:20px;">
        <label style="{label}">{t['message']}</label>
        <textarea name="message" rows="5" required
                  style="{field}resize:vertical;"></textarea>
      </div>
      <button type="submit"
              style="width:100%;padding:15px;background:{button_bg};
              color:{button_fg};border:none;box-shadow:inset 0 -3px 0 {accent};border-radius:8px;font-size:1.1rem;font-weight:bold;cursor:pointer;">
        {t['submit']}
      </button>
    </form>
<script>
function handleContactSubmit(e) {{
  e.preventDefault();
  var form = e.target;
  var data = new FormData(form);
  var name = data.get('name') || '';
  var message = data.get('message') || '';
  // The merchant reads this on their phone: who, which number to call
  // back, and what they asked for — in that order.
  var reply = (data.get('phone') || data.get('email') || '');
  var body = '{t["wa_label"]}%0A%0A'
    + encodeURIComponent(name) + '%0A'
    + encodeURIComponent(reply) + '%0A%0A'
    + encodeURIComponent(message);
  var waButton = document.querySelector('a[href*="wa.me"]');
  var phoneMatch = waButton && waButton.href.match(/wa\.me\/([^?]+)/);
  if (phoneMatch) {{
    window.open('https://wa.me/' + phoneMatch[1] + '?text=' + body, '_blank');
  }} else if ("{email}") {{
    window.location.href = 'mailto:{email}?subject={t["wa_label"]}&body=' + body;
  }}
  form.reset();
  alert({t['sent']!r});
  return false;
}}
</script>
"""
        if container:
            return (
                f'<section id="contact" style="padding:60px 20px;background:inherit;color:inherit;">'
                f'<h2 style="text-align:center;font-size:2rem;margin-bottom:1.5rem;color:inherit;">{t["heading"]}</h2>'
                f'{form}'
                f'</section>'
            )
        return form

    def inject_qr_code(self, html: str, url: str, language: Optional[str] = "ms") -> str:
        """
        Inject QR code for the website
        """
        # NOTE: For subdomain-served sites the middleware (middleware/subdomain.py
        # _inject_qr_block) strips this block and re-injects a corrected one that
        # encodes the REAL published URL and localises the label. This baked block
        # is what standalone exports get, so keep it centered (Tailwind preflight
        # sets img{display:block}, so text-align on the wrapper is not enough —
        # center the <img> itself with margin:0 auto).
        # color:inherit / transparent background so the block adopts whatever
        # it is dropped into. The old version painted itself #f9fafb with
        # #1f2937 text, so inside a dark footer it read as a white sticker
        # someone had pasted over the design.
        from app.services.qr_service import qr_label
        label = qr_label(language)
        qr_html = f"""
<!-- QR Code Section -->
<div style="text-align:center;padding:32px 20px 8px;background:inherit;color:inherit;">
  <p style="font-size:1.1rem;font-weight:600;margin:0 auto 1rem;text-align:center;color:inherit;">{label}</p>
  <img src="https://api.qrserver.com/v1/create-qr-code/?size=200x200&data={url}"
       alt="QR Code" width="200" height="200"
       style="margin:0 auto;display:block;background:#fff;padding:8px;border-radius:12px;box-shadow:0 4px 12px rgba(0,0,0,0.15);">
</div>
"""

        # Round 2 (§D13): inside the footer's last container, never a strip
        # after the footer's bottom border.
        from app.middleware.subdomain import insert_in_footer
        return insert_in_footer(html, qr_html)

    def inject_delivery_section(
        self,
        html: str,
        delivery_data: Dict,
        phone_number: str
    ) -> str:
        """
        Inject delivery section with order form into HTML
        """
        delivery_area = delivery_data.get('area', 'Dalam 5km')
        delivery_fee = delivery_data.get('fee', 'RM5')
        minimum_order = delivery_data.get('minimum', 'RM20')
        delivery_hours = delivery_data.get('hours', '11am-9pm')

        # Clean phone number for WhatsApp link
        phone_clean = re.sub(r'[^\d+]', '', phone_number)
        if not phone_clean.startswith('+'):
            if phone_clean.startswith('60'):
                phone_clean = '+' + phone_clean
            elif phone_clean.startswith('0'):
                phone_clean = '+6' + phone_clean
            else:
                phone_clean = '+60' + phone_clean

        delivery_html = f"""
<!-- Delivery Section -->
<section id="delivery" style="padding:60px 20px;background:linear-gradient(135deg, #fff5eb 0%, #ffe4cc 100%);">
  <div style="max-width:1200px;margin:0 auto;">
    <div style="text-align:center;margin-bottom:40px;">
      <h2 style="font-size:2.5rem;font-weight:bold;margin-bottom:16px;color:#c2410c;">🛵 Delivery Sendiri</h2>
      <p style="font-size:1.25rem;color:#7c2d12;margin-bottom:32px;">Kami hantar terus ke rumah anda!</p>

      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:16px;max-width:800px;margin:0 auto 32px;">
        <div style="background:white;padding:24px;border-radius:16px;box-shadow:0 4px 12px rgba(0,0,0,0.1);">
          <div style="font-size:2rem;margin-bottom:8px;">📍</div>
          <div style="font-weight:bold;color:#1f2937;">Kawasan</div>
          <div style="color:#6b7280;margin-top:4px;">{delivery_area}</div>
        </div>
        <div style="background:white;padding:24px;border-radius:16px;box-shadow:0 4px 12px rgba(0,0,0,0.1);">
          <div style="font-size:2rem;margin-bottom:8px;">💰</div>
          <div style="font-weight:bold;color:#1f2937;">Caj Delivery</div>
          <div style="color:#6b7280;margin-top:4px;">{delivery_fee}</div>
        </div>
        <div style="background:white;padding:24px;border-radius:16px;box-shadow:0 4px 12px rgba(0,0,0,0.1);">
          <div style="font-size:2rem;margin-bottom:8px;">🛒</div>
          <div style="font-weight:bold;color:#1f2937;">Minimum</div>
          <div style="color:#6b7280;margin-top:4px;">{minimum_order}</div>
        </div>
        <div style="background:white;padding:24px;border-radius:16px;box-shadow:0 4px 12px rgba(0,0,0,0.1);">
          <div style="font-size:2rem;margin-bottom:8px;">🕐</div>
          <div style="font-weight:bold;color:#1f2937;">Waktu</div>
          <div style="color:#6b7280;margin-top:4px;">{delivery_hours}</div>
        </div>
      </div>

      <p style="font-size:1rem;color:#7c2d12;margin-top:24px;">
        💡 Sila gunakan butang delivery untuk membuat pesanan / Use the delivery button to place your order
      </p>
    </div>
  </div>
</section>
"""

        # Inject before closing body tag
        if "</body>" in html:
            html = insert_before_body(html, delivery_html)
        else:
            html += delivery_html

        return html

    def create_delivery_order_page(
        self,
        business_name: str,
        menu_items: List[Dict],
        delivery_zones: List[Dict],
        phone_number: str,
        business_description: str = ""
    ) -> str:
        """
        NEW METHOD - Creates a complete standalone delivery order page

        This is the CRITICAL FIX for Problem #1: Missing Delivery Page
        Creates a SEPARATE page (not just a section) with:
        - Delivery zone selection cards
        - Full menu grid with AI-generated images
        - Shopping cart (sidebar on desktop, floating button on mobile)
        - WhatsApp checkout integration

        Args:
            business_name: Name of the business
            menu_items: List of menu items with {'name', 'price', 'description', 'image_url', 'category'}
            delivery_zones: List of zones with {'name', 'location', 'delivery_time', 'fee'}
            phone_number: WhatsApp phone number
            business_description: Optional business description

        Returns:
            Complete HTML for standalone delivery order page
        """
        # Clean phone number
        phone_clean = re.sub(r'[^\d+]', '', phone_number)
        if not phone_clean.startswith('+'):
            if phone_clean.startswith('60'):
                phone_clean = '+' + phone_clean
            elif phone_clean.startswith('0'):
                phone_clean = '+6' + phone_clean
            else:
                phone_clean = '+60' + phone_clean

        # Prepare menu items JSON
        menu_json = json.dumps(menu_items)
        zones_json = json.dumps(delivery_zones)

        # Build zone cards HTML
        zone_cards_html = ""
        for zone in delivery_zones:
            zone_cards_html += f"""
        <div class="zone-card" onclick="selectZone('{zone['name']}', '{zone['fee']}')">
          <div class="zone-icon">📍</div>
          <h3>{zone['name']}</h3>
          <div class="zone-details">
            <div>🕐 {zone.get('delivery_time', '30-45 min')}</div>
            <div>💰 {zone['fee']}</div>
          </div>
        </div>
"""

        # Build menu items HTML by category
        categories = {}
        for item in menu_items:
            cat = item.get('category', 'Menu')
            if cat not in categories:
                categories[cat] = []
            categories[cat].append(item)

        menu_html = ""
        for category, items in categories.items():
            menu_html += f"""
      <div class="category-section">
        <h2 class="category-title">{category}</h2>
        <div class="menu-grid">
"""
            for item in items:
                img_url = item.get('image_url', 'https://images.unsplash.com/photo-1546069901-ba9599a7e63c?w=600&q=80')
                menu_html += f"""
          <div class="menu-card">
            <img src="{img_url}" alt="{item['name']}" class="menu-image">
            <div class="menu-content">
              <h3>{item['name']}</h3>
              <p class="menu-desc">{item.get('description', '')}</p>
              <div class="menu-footer">
                <span class="price">{item['price']}</span>
                <button class="add-btn" onclick="addToCart('{item['name']}', '{item['price']}', '{img_url}')">
                  <svg width="20" height="20" fill="white" viewBox="0 0 20 20">
                    <path d="M10 5v10M5 10h10" stroke="white" stroke-width="2" stroke-linecap="round"/>
                  </svg>
                  Tambah
                </button>
              </div>
            </div>
          </div>
"""
            menu_html += """
        </div>
      </div>
"""

        # Complete HTML
        html = f"""<!DOCTYPE html>
<html lang="ms">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Order Delivery - {business_name}</title>
  <style>
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #f9fafb; }}

    /* Header */
    .header {{ background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 20px; position: sticky; top: 0; z-index: 100; box-shadow: 0 2px 8px rgba(0,0,0,0.1); }}
    .header-content {{ max-width: 1400px; margin: 0 auto; display: flex; justify-content: space-between; align-items: center; }}
    .back-btn {{ background: rgba(255,255,255,0.2); color: white; border: none; padding: 10px 20px; border-radius: 8px; cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 8px; }}
    .back-btn:hover {{ background: rgba(255,255,255,0.3); }}

    /* Zone Selection */
    .zone-section {{ max-width: 1400px; margin: 40px auto; padding: 0 20px; }}
    .zone-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 20px; margin-top: 24px; }}
    .zone-card {{ background: white; padding: 24px; border-radius: 16px; box-shadow: 0 4px 12px rgba(0,0,0,0.1); cursor: pointer; transition: all 0.3s; border: 3px solid transparent; }}
    .zone-card:hover {{ transform: translateY(-4px); box-shadow: 0 8px 24px rgba(0,0,0,0.15); }}
    .zone-card.selected {{ border-color: #25D366; background: #f0fdf4; }}
    .zone-icon {{ font-size: 3rem; text-align: center; margin-bottom: 12px; }}
    .zone-card h3 {{ text-align: center; margin-bottom: 12px; color: #1f2937; }}
    .zone-details {{ display: flex; justify-content: space-around; color: #6b7280; font-size: 0.9rem; }}

    /* Menu */
    .menu-section {{ max-width: 1400px; margin: 40px auto; padding: 0 20px; }}
    .category-section {{ margin-bottom: 48px; }}
    .category-title {{ font-size: 2rem; margin-bottom: 24px; color: #1f2937; }}
    .menu-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 24px; }}
    .menu-card {{ background: white; border-radius: 16px; overflow: hidden; box-shadow: 0 4px 12px rgba(0,0,0,0.1); transition: transform 0.3s; }}
    .menu-card:hover {{ transform: translateY(-4px); box-shadow: 0 8px 24px rgba(0,0,0,0.15); }}
    .menu-image {{ width: 100%; height: 200px; object-fit: cover; }}
    .menu-content {{ padding: 20px; }}
    .menu-card h3 {{ font-size: 1.25rem; margin-bottom: 8px; color: #1f2937; }}
    .menu-desc {{ color: #6b7280; font-size: 0.9rem; margin-bottom: 16px; line-height: 1.5; }}
    .menu-footer {{ display: flex; justify-content: space-between; align-items: center; }}
    .price {{ font-size: 1.5rem; font-weight: bold; color: #667eea; }}
    .add-btn {{ background: #25D366; color: white; border: none; padding: 12px 20px; border-radius: 8px; cursor: pointer; display: flex; align-items: center; gap: 8px; font-weight: bold; }}
    .add-btn:hover {{ background: #1fa855; }}

    /* Cart Sidebar (Desktop) */
    .cart-sidebar {{ position: fixed; right: 0; top: 0; width: 400px; height: 100vh; background: white; box-shadow: -4px 0 24px rgba(0,0,0,0.1); transform: translateX(100%); transition: transform 0.3s; z-index: 200; display: flex; flex-direction: column; }}
    .cart-sidebar.open {{ transform: translateX(0); }}
    .cart-header {{ padding: 24px; background: #667eea; color: white; display: flex; justify-content: space-between; align-items: center; }}
    .cart-close {{ background: none; border: none; color: white; font-size: 1.5rem; cursor: pointer; }}
    .cart-items {{ flex: 1; overflow-y: auto; padding: 20px; }}
    .cart-item {{ display: flex; gap: 12px; padding: 16px; background: #f9fafb; border-radius: 12px; margin-bottom: 12px; }}
    .cart-item-img {{ width: 60px; height: 60px; border-radius: 8px; object-fit: cover; }}
    .cart-item-details {{ flex: 1; }}
    .cart-item-name {{ font-weight: bold; margin-bottom: 4px; }}
    .cart-item-price {{ color: #667eea; }}
    .cart-remove {{ background: #ef4444; color: white; border: none; padding: 4px 12px; border-radius: 6px; cursor: pointer; font-size: 0.8rem; }}
    .cart-footer {{ padding: 24px; border-top: 2px solid #e5e7eb; }}
    .cart-total {{ display: flex; justify-content: space-between; font-size: 1.5rem; font-weight: bold; margin-bottom: 16px; }}
    .checkout-btn {{ width: 100%; background: #25D366; color: white; border: none; padding: 16px; border-radius: 12px; font-size: 1.1rem; font-weight: bold; cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 8px; }}
    .checkout-btn:hover {{ background: #1fa855; }}

    /* Cart Button (Mobile) */
    .cart-fab {{ display: none; position: fixed; bottom: 20px; right: 20px; width: 64px; height: 64px; background: #667eea; color: white; border-radius: 50%; border: none; box-shadow: 0 8px 24px rgba(102,126,234,0.4); cursor: pointer; z-index: 150; align-items: center; justify-content: center; font-size: 1.5rem; }}
    .cart-count {{ position: absolute; top: -8px; right: -8px; background: #ef4444; color: white; width: 28px; height: 28px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 0.9rem; font-weight: bold; }}

    @media (max-width: 768px) {{
      .cart-sidebar {{ width: 100%; }}
      .cart-fab {{ display: flex; }}
      .header-content {{ flex-direction: column; gap: 12px; }}
    }}
  </style>
</head>
<body>
  <!-- Header -->
  <div class="header">
    <div class="header-content">
      <h1>🛵 {business_name} - Delivery</h1>
      <a href="/" class="back-btn">← Kembali</a>
    </div>
  </div>

  <!-- Zone Selection -->
  <div class="zone-section">
    <h2 style="font-size: 2rem; color: #1f2937;">Pilih Kawasan Delivery</h2>
    <div class="zone-grid">
{zone_cards_html}
    </div>
  </div>

  <!-- Menu -->
  <div class="menu-section" id="menu-section">
    <h2 style="font-size: 2.5rem; color: #1f2937; margin-bottom: 32px;">Menu Kami</h2>
{menu_html}
  </div>

  <!-- Cart Sidebar -->
  <div class="cart-sidebar" id="cartSidebar">
    <div class="cart-header">
      <h2>Troli Saya</h2>
      <button class="cart-close" onclick="toggleCart()">×</button>
    </div>
    <div class="cart-items" id="cartItems">
      <p style="text-align: center; color: #6b7280; margin-top: 40px;">Troli masih kosong</p>
    </div>
    <div class="cart-footer">
      <div class="cart-total">
        <span>Total:</span>
        <span id="cartTotal">RM 0.00</span>
      </div>
      <button class="checkout-btn" onclick="checkout()">
        <svg width="24" height="24" fill="white" viewBox="0 0 24 24">
          <path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.890-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413z"/>
        </svg>
        Checkout via WhatsApp
      </button>
    </div>
  </div>

  <!-- Cart FAB (Mobile) -->
  <button class="cart-fab" onclick="toggleCart()">
    🛒
    <span class="cart-count" id="cartCount">0</span>
  </button>

  <script>
    let cart = [];
    let selectedZone = null;

    function selectZone(name, fee) {{
      selectedZone = {{ name, fee }};
      document.querySelectorAll('.zone-card').forEach(card => card.classList.remove('selected'));
      event.currentTarget.classList.add('selected');

      // Scroll to menu
      document.getElementById('menu-section').scrollIntoView({{ behavior: 'smooth' }});
    }}

    function addToCart(name, price, image) {{
      if (!selectedZone) {{
        alert('Sila pilih kawasan delivery terlebih dahulu!');
        window.scrollTo({{ top: 0, behavior: 'smooth' }});
        return;
      }}

      cart.push({{ name, price, image, id: Date.now() }});
      updateCart();

      // Show cart on mobile
      if (window.innerWidth <= 768) {{
        toggleCart();
      }}
    }}

    function removeFromCart(id) {{
      cart = cart.filter(item => item.id !== id);
      updateCart();
    }}

    function updateCart() {{
      const cartItems = document.getElementById('cartItems');
      const cartCount = document.getElementById('cartCount');
      const cartTotal = document.getElementById('cartTotal');

      if (cart.length === 0) {{
        cartItems.innerHTML = '<p style="text-align: center; color: #6b7280; margin-top: 40px;">Troli masih kosong</p>';
        cartCount.textContent = '0';
        cartTotal.textContent = 'RM 0.00';
        return;
      }}

      // Update count
      cartCount.textContent = cart.length;

      // Calculate total
      const total = cart.reduce((sum, item) => {{
        const price = parseFloat(item.price.replace('RM', '').replace(',', ''));
        return sum + price;
      }}, 0);

      cartTotal.textContent = `RM ${{total.toFixed(2)}}`;

      // Render items
      cartItems.innerHTML = cart.map(item => `
        <div class="cart-item">
          <img src="${{item.image}}" class="cart-item-img" alt="${{item.name}}">
          <div class="cart-item-details">
            <div class="cart-item-name">${{item.name}}</div>
            <div class="cart-item-price">${{item.price}}</div>
          </div>
          <button class="cart-remove" onclick="removeFromCart(${{item.id}})">×</button>
        </div>
      `).join('');
    }}

    function toggleCart() {{
      document.getElementById('cartSidebar').classList.toggle('open');
    }}

    function checkout() {{
      if (cart.length === 0) {{
        alert('Troli masih kosong!');
        return;
      }}

      if (!selectedZone) {{
        alert('Sila pilih kawasan delivery!');
        toggleCart();
        window.scrollTo({{ top: 0, behavior: 'smooth' }});
        return;
      }}

      // Build WhatsApp message
      let message = `*Order Delivery dari {business_name}*%0A%0A`;
      message += `*Kawasan:* ${{selectedZone.name}}%0A`;
      message += `*Caj Delivery:* ${{selectedZone.fee}}%0A%0A`;
      message += `*Pesanan:*%0A`;

      cart.forEach((item, index) => {{
        message += `${{index + 1}}. ${{item.name}} - ${{item.price}}%0A`;
      }});

      const total = cart.reduce((sum, item) => {{
        const price = parseFloat(item.price.replace('RM', '').replace(',', ''));
        return sum + price;
      }}, 0);

      const deliveryFee = parseFloat(selectedZone.fee.replace('RM', '').replace(',', ''));
      const grandTotal = total + deliveryFee;

      message += `%0A*Subtotal:* RM ${{total.toFixed(2)}}%0A`;
      message += `*Delivery:* ${{selectedZone.fee}}%0A`;
      message += `*TOTAL:* RM ${{grandTotal.toFixed(2)}}`;

      // Open WhatsApp
      window.open(`https://wa.me/{self.wa_me_number(phone_clean)}?text=${{message}}`, '_blank');
    }}
  </script>
</body>
</html>
"""
        return html

    def inject_ordering_system(
        self,
        html: str,
        menu_items: List[Dict],
        delivery_zones: List[Dict],
        business_info: Dict,
        business_type: str = None,
        language: str = "ms",
        description: str = "",
        website_id: str = "",
        api_url: str = "https://binaapp-backend.onrender.com/api/v1",
        theme_tokens: Optional[Dict[str, str]] = None,
    ) -> str:
        """
        COMPLETE DELIVERY PAGE - With all dependencies included
        Uses inline styles to avoid CSS framework dependency issues

        BACKEND INTEGRATION: Creates orders via API and supports rider tracking

        Category tabs are derived from the merchant's actual menu items —
        never from the static business-type template categories.

        Theming: the injected UI resolves its colours from `theme_tokens`
        (the palette extracted from the generated site); when no tokens are
        provided it extracts them from `html` directly, and falls back to a
        neutral dark theme when nothing can be extracted.
        """
        # CRITICAL: Ensure website_id is never empty for BinaApp Chat integration
        if not website_id or website_id.strip() == "":
            logger.error("❌ CRITICAL: website_id is empty! Chat and order creation will fail.")
            logger.error("Orders require a valid website_id to create conversations and link customers.")
            raise ValueError("website_id is required for ordering system. Cannot inject without valid website_id.")

        logger.info(f"✅ Injecting ordering system for website_id: {website_id}")

        # Auto-detect business type if not provided
        if not business_type:
            desc_for_detection = description or business_info.get("description", business_info.get("name", ""))
            business_type = detect_business_type(desc_for_detection)
        
        logger.info(f"🏢 Business type for delivery system: {business_type}")
        business_name = business_info.get("name", "Our Restaurant")
        # No example number: an order sent to wa.me/60123456789 is an order
        # the merchant never sees. "" disables the WhatsApp hand-off in the
        # ordering script (DELIVERY_WHATSAPP guards on it) and leaves the
        # backend order API — which is the real path anyway — untouched.
        from app.services.generation_validator import normalize_my_phone_digits

        _phone_digits = normalize_my_phone_digits(business_info.get("phone"))
        if not _phone_digits and business_info.get("phone"):
            logger.warning(
                f"📵 Ordering system: unusable phone {business_info.get('phone')!r} "
                "— WhatsApp hand-off disabled"
            )
        phone_clean = ("+" + _phone_digits) if _phone_digits else ""

        # Extract payment data for QR payment support
        payment_data = business_info.get("payment", {})
        payment_qr_url = payment_data.get("qr_image", "") if payment_data else ""
        payment_cod_enabled = payment_data.get("cod", True) if payment_data else True
        payment_qr_enabled = payment_data.get("qr", False) if payment_data else False
        logger.info(f"💳 Payment config: COD={payment_cod_enabled}, QR={payment_qr_enabled}, QR Image={'Yes' if payment_qr_url else 'No'}")

        # Get business config for this type
        biz_config = get_business_config(business_type)
        default_description = biz_config.get("item_description_default", "Produk berkualiti pilihan kami")
        if language == "en":
            default_description = biz_config.get("item_description_default_en", default_description)

        # Resolve the widget palette: caller-supplied theme tokens win, else
        # extract from the generated site HTML here, else neutral dark.
        # Lazy import — ai_service is heavy and templates must stay cheap to
        # import (and free of import cycles).
        if not theme_tokens:
            try:
                from app.services.ai_service import extract_theme_tokens
                theme_tokens = extract_theme_tokens(html)
            except Exception as theme_err:
                logger.warning(f"⚠️ Theme extraction failed, using neutral dark widget theme: {theme_err}")
                theme_tokens = {}
        widget_theme = resolve_widget_theme(theme_tokens)
        logger.info(
            f"🎨 Widget theme: primary={widget_theme['primary']} "
            f"secondary={widget_theme['secondary']} "
            f"(extracted={'yes' if (theme_tokens or {}).get('primary') else 'no — neutral dark fallback'})"
        )
        
        # =========================================================================
        # RALPH LOOP: Log menu items received for injection
        # =========================================================================
        log_menu_flow("STEP 3: Menu items received in inject_ordering_system", menu_items)

        # Format menu items with dynamic category auto-detection based on business type
        # CRITICAL: Use user's EXACT names - do not generate or modify names
        formatted_menu = []
        for idx, item in enumerate(menu_items):
            # Use user's exact name - DO NOT fallback to generic names
            raw_name = item.get('name', '')
            name = raw_name.strip() if raw_name and raw_name.strip() else None
            
            # Skip items without valid names
            if not name:
                logger.warning(f"   ⚠️ Skipping menu item {idx} - no valid name (got: '{raw_name}')")
                continue
            
            # Prefer the merchant's OWN category value when the item carries
            # one; keyword detection is only the fallback for untagged items.
            raw_category = str(item.get('category') or '').strip().lower()
            category = raw_category or detect_item_category(name, business_type)

            formatted_menu.append({
                'id': idx + 1,
                'name': name,  # User's exact name
                'desc': item.get('description', default_description),
                'price': float(item.get('price', 15)),
                'image': item.get('image_url', 'https://images.unsplash.com/photo-1546069901-ba9599a7e63c?w=600&q=80'),
                'category': category
            })
            logger.info(f"   ✅ Menu item: {name} - RM{float(item.get('price', 15)):.2f} [{category}]")

        # Format zones - ensure we have at least one default zone
        formatted_zones = []
        if delivery_zones:
            for idx, zone in enumerate(delivery_zones):
                # CRITICAL: Ensure zone name is never empty
                zone_name = zone.get('zone_name') or zone.get('name') or f'Zone {idx+1}'
                if not zone_name or str(zone_name).strip() == '':
                    zone_name = 'Kawasan Delivery'

                formatted_zones.append({
                    'id': idx + 1,
                    'name': zone_name,
                    'fee': float(zone.get('delivery_fee', zone.get('fee', 5))),
                    'time': zone.get('estimated_time', zone.get('delivery_time', '30-45 min')),
                    'active': True
                })
                logger.info(f"   ✓ Zone: {zone_name} - RM{zone.get('delivery_fee', zone.get('fee', 5))}")
        else:
            # Default zone if none provided
            formatted_zones = [{
                'id': 1,
                'name': 'Kawasan Sekitar',
                'fee': 5.0,
                'time': '30-45 min',
                'active': True
            }]

        menu_json = json.dumps(formatted_menu)
        zones_json = json.dumps(formatted_zones)
        minimum_order = 30
        delivery_hours = '11am - 9pm'

        # =========================================================================
        # RALPH LOOP: Final log before injecting into HTML
        # This is the FINAL data that will appear in deliveryMenuData
        # =========================================================================
        log_menu_flow("STEP 4: FINAL formatted_menu (will become deliveryMenuData)", formatted_menu)

        # Get dynamic labels and configuration based on business type
        order_config = get_order_config(business_type, language)
        button_label = get_delivery_button_label(business_type, language)
        # Category tabs come from the merchant's actual items — never the
        # static business-type template categories (Baju/Tudung/... etc.).
        category_buttons_html = generate_category_buttons_from_menu(
            formatted_menu, business_type, language
        )

        order_emoji = order_config["order_emoji"]
        order_title = order_config["order_title"]
        page_title = order_config["page_title"]
        whatsapp_closing = order_config["whatsapp_closing"]

        logger.info(f"🛵 Injecting delivery system: {len(formatted_menu)} items, {len(formatted_zones)} zones, type: {business_type}")

        # STEP 1: Add Tailwind CSS and Font Awesome (CRITICAL!)
        # Idempotent: the homepage template already loads Tailwind + Font Awesome
        # (ai_service.py:2325 in the prompt, plus a guard at ai_service.py:3129).
        # Injecting a second copy here loaded two Tailwind runtimes on one page,
        # which caused unpredictable rendering on published sites.
        has_tailwind = "cdn.tailwindcss.com" in html.lower()
        has_fontawesome = "font-awesome/6.4.0" in html.lower()
        tailwind_tag = "" if has_tailwind else (
            '<!-- Tailwind CSS for Delivery System -->\n'
            '<script src="https://cdn.tailwindcss.com"></script>\n'
        )
        fontawesome_tag = "" if has_fontawesome else (
            '<!-- Font Awesome for Icons -->\n'
            '<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">\n'
        )
        if has_tailwind:
            logger.info("   ↩️  Tailwind already present in <head> — skipping duplicate injection")
        if has_fontawesome:
            logger.info("   ↩️  Font Awesome already present in <head> — skipping duplicate injection")
        # NOTE: this MUST stay a plain triple-quoted string (not an f-string).
        # The CSS block below has dozens of literal { ... } braces that an
        # f-string parser would try to evaluate as Python expressions —
        # crashing the whole module at import time. The conditional tailwind/
        # fontawesome tags are prepended via concatenation instead. (Render
        # caught the f-string mistake on deploy: SyntaxError invalid decimal
        # literal at "@keyframes deliveryFloat { 0%,100%{...} }".)
        css_libraries = "\n" + tailwind_tag + fontawesome_tag + '''<!-- Leaflet Map for Rider Tracking -->
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
/* BinaApp widget theme — resolved from the site palette (neutral dark fallback) */
__BINAAPP_WIDGET_THEME_VARS__
/* Delivery System Styles */
.delivery-page { display: none; }
.delivery-page.active { display: block; }
.delivery-zone-card { transition: all 0.2s ease; border: 2px solid transparent; cursor: pointer; }
.delivery-zone-card:hover { border-color: #ea580c; background: #fff7ed; }
.delivery-zone-card.selected { border-color: #ea580c; background: #fff7ed; box-shadow: 0 0 0 3px rgba(234,88,12,0.2); }
.delivery-menu-card { transition: all 0.2s ease; }
.delivery-menu-card:hover { transform: translateY(-4px); box-shadow: 0 12px 24px rgba(0,0,0,0.1); }
.delivery-qty-btn { transition: transform 0.1s; }
.delivery-qty-btn:active { transform: scale(0.9); }
.delivery-floating-cart { animation: deliveryFloat 3s ease-in-out infinite; }
@keyframes deliveryFloat { 0%,100%{transform:translateY(0)} 50%{transform:translateY(-8px)} }
@keyframes deliveryPulse { 0%,100%{transform:scale(1)} 50%{transform:scale(1.1)} }
.delivery-cart-badge { animation: deliveryPulse 2s infinite; }

/* MOBILE RESPONSIVE FIXES */
@media (max-width: 768px) {
    /* Menu grid - single column on mobile */
    #delivery-menu-grid { grid-template-columns: 1fr !important; }
    /* Zone grid - single column on mobile */
    #delivery-zones { grid-template-columns: 1fr !important; }
    /* Hide desktop cart sidebar on mobile */
    #delivery-cart-sidebar { display: none !important; }
    /* Show mobile cart button */
    #mobile-cart-btn { display: flex !important; }
    /* Category buttons scroll on mobile */
    .delivery-cat-btn { flex-shrink: 0; }
    /* Full width buttons on mobile */
    #page-order button[style*="fixed"] { width: calc(100% - 32px) !important; left: 16px !important; right: 16px !important; }
    /* Mobile cart overlay */
    .mobile-cart-overlay { position: fixed; top: 0; left: 0; right: 0; bottom: 0; background: rgba(0,0,0,0.5); z-index: 100; display: none; }
    .mobile-cart-overlay.active { display: block; }
    .mobile-cart-panel { position: fixed; bottom: 0; left: 0; right: 0; background: white; border-radius: 24px 24px 0 0; max-height: 85vh; overflow-y: auto; z-index: 101; transform: translateY(100%); transition: transform 0.3s ease; padding-bottom: 20px; }
    .mobile-cart-panel.active { transform: translateY(0); }
    /* Make cart footer scrollable content visible */
    #cart-footer-mobile { padding-bottom: 120px !important; }
    /* QR display mobile fixes - increased margin for scrollability */
    #qr-payment-display-mobile { margin-bottom: 140px !important; }
    /* Ensure QR download button is always accessible */
    #qr-payment-display-mobile a[download] { 
        position: relative; 
        z-index: 10; 
        margin-bottom: 20px !important;
        display: inline-block !important;
    }
    /* Fix cart overlay to allow scrolling */
    .mobile-cart-overlay.active > div:last-child {
        max-height: 90vh !important;
        overflow-y: auto !important;
        padding-bottom: env(safe-area-inset-bottom, 20px) !important;
    }
}
@media (max-width: 480px) {
    /* Smaller padding on very small screens */
    #page-order > div:first-child > div { padding: 0 12px !important; }
    /* Smaller header text */
    #page-order h1 { font-size: 20px !important; }
}
</style>'''
        # Resolve the theme-var placeholder and swap the fragment's hardcoded
        # template-orange literals for the CSS variables. Applied before the
        # fragment touches the page so the merchant's own HTML is never
        # rewritten.
        css_libraries = _theme_widget_fragment(css_libraries).replace(
            "__BINAAPP_WIDGET_THEME_VARS__", widget_theme_css_vars(widget_theme)
        )

        if "</head>" in html:
            html = html.replace("</head>", css_libraries + "\n</head>")
        elif "<head>" in html:
            html = html.replace("<head>", "<head>\n" + css_libraries)
        else:
            # No head tag - add it at the beginning
            html = "<!DOCTYPE html><html><head>" + css_libraries + "</head>" + html

        # STEP 2: Wrap existing content + add delivery page
        if "<body" in html:
            body_start = html.find("<body")
            body_content_start = html.find(">", body_start) + 1
            body_end = html.find("</body>")

            if body_content_start > 0 and body_end > 0:
                body_content = html[body_content_start:body_end]

                # Complete delivery page HTML with inline styles as fallback.
                # body_content goes in via a sentinel so the theme substitution
                # below can never rewrite colours inside the merchant's own page.
                _body_sentinel = "\x00BINAAPP_BODY_CONTENT\x00"
                page_html = f'''<div id="page-home" class="delivery-page active">{_body_sentinel}</div>
                <div id="page-order" class="delivery-page">
    <div style="background:linear-gradient(to right,#f97316,#ea580c);color:white;padding:24px 0;position:sticky;top:0;z-index:40;">
        <div style="max-width:1200px;margin:0 auto;padding:0 16px;">
            <div style="display:flex;align-items:center;justify-content:space-between;">
                <div>
                    <button onclick="showDeliveryPage('home')" style="background:none;border:none;color:rgba(255,255,255,0.8);cursor:pointer;font-size:14px;margin-bottom:4px;display:flex;align-items:center;gap:4px;">
                        ← Kembali
                    </button>
                    <h1 style="font-size:24px;font-weight:bold;margin:0;">{button_label}</h1>
                    <p style="color:rgba(255,255,255,0.8);font-size:14px;margin:4px 0 0 0;">{business_name} • {delivery_hours}</p>
                </div>
                <button onclick="toggleDeliveryMobileCart()" id="mobile-cart-btn" style="display:none;background:rgba(255,255,255,0.2);border:none;padding:12px;border-radius:50%;cursor:pointer;position:relative;">
                    🛒
                    <span id="cart-badge-mobile" style="display:none;position:absolute;top:-4px;right:-4px;background:#facc15;color:#7c2d12;font-size:12px;font-weight:bold;width:20px;height:20px;border-radius:50%;display:flex;align-items:center;justify-content:center;">0</span>
                </button>
            </div>
        </div>
    </div>

    <div style="max-width:1200px;margin:0 auto;padding:24px 16px;">
        <div style="display:grid;grid-template-columns:1fr;gap:24px;">
            <div style="display:flex;flex-direction:column;gap:24px;">
                
                <!-- Zone Selection -->
                <div style="background:white;border-radius:16px;padding:24px;box-shadow:0 4px 12px rgba(0,0,0,0.1);">
                    <div style="display:flex;align-items:center;gap:12px;margin-bottom:20px;">
                        <div style="width:40px;height:40px;background:#f97316;color:white;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:bold;font-size:18px;">1</div>
                        <div>
                            <h2 style="font-weight:bold;font-size:20px;color:#111827;margin:0;">Pilih Kawasan Delivery</h2>
                            <p style="color:#6b7280;font-size:14px;margin:4px 0 0 0;">Min. order: RM{minimum_order}</p>
                        </div>
                    </div>
                    <div id="delivery-zones" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px;"></div>
                    <div id="selected-zone-info" style="display:none;margin-top:16px;padding:16px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:12px;">
                        <div style="display:flex;align-items:center;gap:8px;color:#15803d;">
                            ✓ <span style="font-weight:600;">Kawasan: <span id="zone-name-display">-</span></span>
                            <span style="margin-left:auto;">Caj: RM<span id="zone-fee-display">0</span></span>
                        </div>
                    </div>
                </div>

                <!-- Menu -->
                <div style="background:white;border-radius:16px;padding:24px;box-shadow:0 4px 12px rgba(0,0,0,0.1);">
                    <div style="display:flex;align-items:center;gap:12px;margin-bottom:20px;">
                        <div style="width:40px;height:40px;background:#f97316;color:white;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:bold;font-size:18px;">2</div>
                        <div>
                            <h2 style="font-weight:bold;font-size:20px;color:#111827;margin:0;">Pilih Menu</h2>
                            <p style="color:#6b7280;font-size:14px;margin:4px 0 0 0;">Klik untuk tambah ke bakul</p>
                        </div>
                    </div>
                    <div style="display:flex;gap:8px;margin-bottom:24px;overflow-x:auto;padding-bottom:8px;">
                        {category_buttons_html}
                    </div>
                    <div id="delivery-menu-grid" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px;"></div>
                </div>
            </div>

            <!-- Desktop Cart Sidebar -->
            <div id="delivery-cart-sidebar" style="display:none;position:fixed;right:20px;top:120px;width:380px;background:white;border-radius:16px;box-shadow:0 4px 24px rgba(0,0,0,0.15);overflow:hidden;z-index:50;">
                <div style="background:linear-gradient(to right,#f97316,#ea580c);color:white;padding:20px;">
                    <h3 style="font-weight:bold;font-size:18px;display:flex;align-items:center;gap:8px;margin:0;">
                        🛒 Bakul Pesanan
                        <span id="cart-count-desktop" style="background:white;color:#ea580c;font-size:14px;padding:2px 8px;border-radius:9999px;margin-left:auto;">0</span>
                    </h3>
                </div>
                <div style="padding:20px;">
                    <div id="cart-empty-desktop" style="text-align:center;padding:32px 0;">
                        <div style="width:64px;height:64px;background:#f3f4f6;border-radius:50%;display:flex;align-items:center;justify-content:center;margin:0 auto 16px auto;font-size:24px;">🛒</div>
                        <p style="color:#6b7280;margin:0;">Bakul anda kosong</p>
                    </div>
                    <div id="cart-items-desktop" style="display:none;max-height:280px;overflow-y:auto;"></div>
                    <div id="cart-summary-desktop" style="display:none;border-top:1px solid #e5e7eb;padding-top:16px;margin-top:16px;">
                        <div style="display:flex;justify-content:space-between;color:#6b7280;margin-bottom:8px;"><span>Subtotal</span><span>RM<span id="subtotal-desktop">0.00</span></span></div>
                        <div style="display:flex;justify-content:space-between;color:#6b7280;margin-bottom:8px;"><span>Caj Delivery</span><span>RM<span id="delivery-fee-desktop">0.00</span></span></div>
                        <div style="display:flex;justify-content:space-between;font-size:20px;font-weight:bold;padding-top:8px;border-top:1px solid #e5e7eb;"><span>Jumlah</span><span style="color:#ea580c;">RM<span id="total-desktop">0.00</span></span></div>
                    </div>
                    <!-- Payment Options Section -->
                    <div id="payment-section-desktop" style="display:none;border-top:1px solid #e5e7eb;padding-top:16px;margin-top:16px;">
                        <h4 style="font-weight:600;margin-bottom:12px;display:flex;align-items:center;gap:8px;">💳 Cara Bayaran</h4>
                        <div id="payment-options-desktop"></div>
                    </div>
                    <button id="checkout-btn-desktop" onclick="showCheckoutForm()" style="display:none;width:100%;margin-top:20px;background:linear-gradient(to right,#22c55e,#16a34a);color:white;font-weight:bold;padding:16px;border-radius:12px;border:none;cursor:pointer;font-size:16px;">
                        ✅ Teruskan Pesanan
                    </button>
                </div>
            </div>
        </div>
    </div>

    <!-- Floating Cart Button (Mobile) -->
    <!-- bottom:100px keeps it stacked above the chat-widget.js floating button
         (which sits at bottom:24px right:24px). Without this offset both
         buttons collapse onto the same coordinates and visually overlap. -->
    <div id="delivery-floating-cart-btn" style="display:none;position:fixed;bottom:100px;right:24px;z-index:50;">
        <button onclick="toggleDeliveryMobileCart()" style="background:linear-gradient(to right,#f97316,#ea580c);color:white;padding:16px 20px;border-radius:9999px;box-shadow:0 8px 24px rgba(234,88,12,0.4);display:flex;align-items:center;gap:12px;border:none;cursor:pointer;">
            🛒
            <span style="font-weight:bold;">RM<span id="floating-total">0</span></span>
            <span style="background:white;color:#ea580c;font-size:14px;font-weight:bold;width:24px;height:24px;border-radius:50%;display:flex;align-items:center;justify-content:center;" id="floating-count">0</span>
        </button>
    </div>

    <!-- Mobile Cart Overlay -->
    <div id="delivery-mobile-cart-overlay" style="display:none;position:fixed;inset:0;z-index:100;">
        <div style="position:absolute;inset:0;background:rgba(0,0,0,0.5);" onclick="toggleDeliveryMobileCart()"></div>
        <div style="position:absolute;bottom:0;left:0;right:0;background:white;border-radius:24px 24px 0 0;max-height:90vh;overflow-y:auto;-webkit-overflow-scrolling:touch;">
            <div style="position:sticky;top:0;z-index:10;padding:16px;border-bottom:1px solid #e5e7eb;display:flex;align-items:center;justify-content:space-between;background:white;border-radius:24px 24px 0 0;">
                <h3 style="font-weight:bold;font-size:18px;margin:0;">Bakul Pesanan</h3>
                <button onclick="toggleDeliveryMobileCart()" style="width:40px;height:40px;background:#f3f4f6;border-radius:50%;border:none;cursor:pointer;font-size:18px;">✕</button>
            </div>
            <div style="padding:16px;">
                <div id="cart-empty-mobile" style="text-align:center;padding:32px 0;"><p style="color:#6b7280;margin:0;">Bakul anda kosong</p></div>
                <div id="cart-items-mobile" style="display:none;"></div>
            </div>
            <div id="cart-footer-mobile" style="display:none;padding:16px;padding-bottom:140px;border-top:1px solid #e5e7eb;background:#f9fafb;">
                <div style="margin-bottom:16px;">
                    <div style="display:flex;justify-content:space-between;margin-bottom:8px;"><span>Subtotal</span><span>RM<span id="subtotal-mobile">0</span></span></div>
                    <div style="display:flex;justify-content:space-between;margin-bottom:8px;"><span>Caj Delivery</span><span>RM<span id="delivery-fee-mobile">0</span></span></div>
                    <div style="display:flex;justify-content:space-between;font-weight:bold;font-size:18px;"><span>Jumlah</span><span style="color:#ea580c;">RM<span id="total-mobile">0</span></span></div>
                </div>
                <!-- Payment Options Section - Mobile -->
                <div style="margin-bottom:16px;">
                    <h4 style="font-weight:600;margin-bottom:12px;display:flex;align-items:center;gap:8px;">💳 Cara Bayaran</h4>
                    <div id="payment-options-mobile"></div>
                </div>
                <button onclick="showCheckoutForm()" style="width:100%;background:linear-gradient(to right,#22c55e,#16a34a);color:white;font-weight:bold;padding:16px;border-radius:12px;border:none;cursor:pointer;font-size:16px;margin-bottom:env(safe-area-inset-bottom, 20px);">
                    ✅ Teruskan Pesanan
                </button>
            </div>
        </div>
    </div>
</div>

<!-- Checkout Form Overlay -->
<div id="checkout-form-overlay" style="display:none;position:fixed;inset:0;z-index:200;background:rgba(0,0,0,0.5);">
    <div style="position:absolute;bottom:0;left:0;right:0;background:white;border-radius:24px 24px 0 0;max-height:90vh;overflow-y:auto;-webkit-overflow-scrolling:touch;">
        <div style="position:sticky;top:0;z-index:10;padding:16px;border-bottom:1px solid #e5e7eb;display:flex;align-items:center;justify-content:space-between;background:white;border-radius:24px 24px 0 0;">
            <h3 style="font-weight:bold;font-size:18px;margin:0;">📝 Maklumat Penghantaran</h3>
            <button onclick="hideCheckoutForm()" style="width:40px;height:40px;background:#f3f4f6;border-radius:50%;border:none;cursor:pointer;font-size:18px;">✕</button>
        </div>
        <form id="checkout-form" onsubmit="submitOrderToBackend(event)" style="padding:16px;">
            <div style="margin-bottom:16px;">
                <label style="display:block;font-weight:600;margin-bottom:8px;">Nama Anda *</label>
                <input type="text" id="customer-name" required placeholder="Contoh: Ahmad bin Ali" style="width:100%;padding:12px;border:2px solid #e5e7eb;border-radius:12px;font-size:16px;box-sizing:border-box;">
            </div>
            <div style="margin-bottom:16px;">
                <label style="display:block;font-weight:600;margin-bottom:8px;">No. Telefon *</label>
                <input type="tel" id="customer-phone" required placeholder="Contoh: 0123456789" style="width:100%;padding:12px;border:2px solid #e5e7eb;border-radius:12px;font-size:16px;box-sizing:border-box;">
            </div>
            <div style="margin-bottom:16px;">
                <label style="display:block;font-weight:600;margin-bottom:8px;">Alamat Penghantaran *</label>
                <textarea id="customer-address" required rows="3" placeholder="Alamat penuh termasuk poskod" style="width:100%;padding:12px;border:2px solid #e5e7eb;border-radius:12px;font-size:16px;resize:vertical;box-sizing:border-box;"></textarea>
            </div>
            <div style="margin-bottom:16px;">
                <label style="display:block;font-weight:600;margin-bottom:8px;">Nota Tambahan (pilihan)</label>
                <textarea id="customer-notes" rows="2" placeholder="Contoh: Letak depan pintu" style="width:100%;padding:12px;border:2px solid #e5e7eb;border-radius:12px;font-size:16px;resize:vertical;box-sizing:border-box;"></textarea>
            </div>
            <div id="checkout-summary" style="background:#f9fafb;padding:16px;border-radius:12px;margin-bottom:16px;">
                <div style="display:flex;justify-content:space-between;margin-bottom:8px;"><span>Subtotal</span><span>RM<span id="checkout-subtotal">0.00</span></span></div>
                <div style="display:flex;justify-content:space-between;margin-bottom:8px;"><span>Caj Delivery</span><span>RM<span id="checkout-delivery-fee">0.00</span></span></div>
                <div style="display:flex;justify-content:space-between;font-size:18px;font-weight:bold;padding-top:8px;border-top:1px solid #e5e7eb;"><span>Jumlah</span><span style="color:#ea580c;">RM<span id="checkout-total">0.00</span></span></div>
            </div>
            <button type="submit" id="submit-order-btn" style="width:100%;background:linear-gradient(to right,#22c55e,#16a34a);color:white;font-weight:bold;padding:16px;border-radius:12px;border:none;cursor:pointer;font-size:16px;">
                ✅ Hantar Pesanan
            </button>
        </form>
    </div>
</div>

<!-- Order Tracking View -->
<div id="tracking-view-overlay" style="display:none;position:fixed;inset:0;z-index:200;background:rgba(0,0,0,0.5);">
    <div style="position:absolute;bottom:0;left:0;right:0;background:white;border-radius:24px 24px 0 0;max-height:90vh;overflow-y:auto;-webkit-overflow-scrolling:touch;">
        <div id="success-header" style="position:sticky;top:0;z-index:10;background:linear-gradient(135deg,#22c55e,#16a34a);color:white;border-radius:24px 24px 0 0;transition:all 0.3s ease;">
            <!-- Toggle Button -->
            <button id="success-toggle-btn" onclick="toggleSuccessHeader()" style="position:absolute;top:12px;right:12px;background:rgba(255,255,255,0.2);border:none;color:white;width:32px;height:32px;border-radius:50%;cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:16px;transition:background 0.2s ease;z-index:11;" onmouseover="this.style.background='rgba(255,255,255,0.3)'" onmouseout="this.style.background='rgba(255,255,255,0.2)'">
                <span id="toggle-icon">▼</span>
            </button>
            <!-- Full Content (shown when expanded) -->
            <div id="success-full-content" style="padding:16px;text-align:center;transition:opacity 0.3s ease;overflow:hidden;opacity:1;">
                <div style="font-size:48px;margin-bottom:8px;">✅</div>
                <h3 style="font-weight:bold;font-size:20px;margin:0 0 4px 0;">Pesanan Berjaya!</h3>
                <p style="margin:0;opacity:0.9;" id="tracking-order-number">No. Pesanan: -</p>
                <p style="margin:4px 0 0 0;opacity:0.8;font-size:13px;" id="tracking-timestamp">Dikemaskini: -</p>
            </div>
            <!-- Minimized Content (shown when collapsed) -->
            <div id="success-minimized-content" style="display:none;padding:12px 16px;padding-right:50px;transition:opacity 0.3s ease;opacity:0;">
                <div style="display:flex;align-items:center;gap:10px;">
                    <span style="font-size:20px;">✅</span>
                    <div>
                        <span style="font-weight:bold;font-size:15px;">Pesanan Berjaya!</span>
                        <span style="opacity:0.9;font-size:14px;margin-left:8px;" id="tracking-order-number-mini">No. Pesanan: -</span>
                    </div>
                </div>
            </div>
        </div>
        <div style="padding:16px;">
            <!-- Order Status -->
            <div style="background:#f9fafb;padding:16px;border-radius:12px;margin-bottom:16px;">
                <h4 style="font-weight:600;margin:0 0 12px 0;display:flex;align-items:center;gap:8px;">📦 Status Pesanan</h4>
                <div id="order-status-display" style="display:flex;align-items:center;gap:12px;">
                    <div style="width:48px;height:48px;background:#fef3c7;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:24px;" id="status-emoji">⏳</div>
                    <div>
                        <p style="font-weight:600;margin:0;" id="status-text">Menunggu Pengesahan</p>
                        <p style="font-size:14px;color:#6b7280;margin:4px 0 0 0;" id="status-time">-</p>
                    </div>
                </div>
            </div>

            <!-- Rider Info (will be shown when assigned) -->
            <div id="rider-info-section" style="display:none;background:#f0fdf4;padding:16px;border-radius:12px;margin-bottom:16px;border:2px solid #bbf7d0;">
                <h4 style="font-weight:600;margin:0 0 12px 0;display:flex;align-items:center;gap:8px;">🛵 Maklumat Rider</h4>
                <div style="display:flex;align-items:center;gap:12px;">
                    <div style="width:48px;height:48px;background:#dcfce7;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:24px;" id="rider-avatar">🧑</div>
                    <div style="flex:1;">
                        <p style="font-weight:600;margin:0;" id="rider-name">-</p>
                        <p style="font-size:14px;color:#6b7280;margin:4px 0 0 0;" id="rider-vehicle">-</p>
                    </div>
                    <a id="rider-call-btn" href="tel:" style="width:44px;height:44px;background:#22c55e;border-radius:50%;display:flex;align-items:center;justify-content:center;text-decoration:none;font-size:20px;">📞</a>
                    <a id="rider-whatsapp-btn" href="" target="_blank" style="width:44px;height:44px;background:#25D366;border-radius:50%;display:flex;align-items:center;justify-content:center;text-decoration:none;">
                        <svg viewBox="0 0 24 24" width="22" height="22" fill="white"><path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347z"/></svg>
                    </a>
                </div>
            </div>

            <!-- Rider Location Map (Independent from Chat) -->
            <div id="rider-map-container" style="display:none;background:#f9fafb;padding:16px;border-radius:12px;margin-bottom:16px;border:2px solid #e0e7ff;">
                <h4 style="font-weight:600;margin:0 0 12px 0;display:flex;align-items:center;gap:8px;justify-content:space-between;">
                    <span>🗺️ Lokasi Rider</span>
                    <button onclick="toggleMapSize()" style="background:#ea580c;color:white;border:none;padding:6px 12px;border-radius:8px;cursor:pointer;font-size:12px;">Expand</button>
                </h4>
                <div id="rider-map" style="width:100%;height:250px;border-radius:12px;"></div>
                <p style="font-size:12px;color:#6b7280;margin:8px 0 0 0;text-align:center;" id="map-last-update">Menunggu lokasi rider...</p>
            </div>

            <!-- BinaApp Chat Section -->
            <div id="chat-section" style="display:none;margin-bottom:16px;">
                <!-- Chat Interface -->
                <div style="background:#f9fafb;border-radius:12px;border:2px solid #fed7aa;overflow:hidden;margin-bottom:16px;">
                    <div style="background:linear-gradient(135deg,#ea580c,#f97316);color:white;padding:12px 16px;">
                        <h4 style="font-weight:600;margin:0;display:flex;align-items:center;gap:8px;">
                            💬 Chat dengan Pemikedai
                            <span id="chat-status" style="width:8px;height:8px;background:#22c55e;border-radius:50%;margin-left:auto;"></span>
                            <button onclick="closeChatModal()" style="background:rgba(255,255,255,0.2);border:none;color:white;width:28px;height:28px;border-radius:50%;cursor:pointer;display:flex;align-items:center;justify-content:center;font-size:18px;padding:0;margin-left:8px;">✕</button>
                        </h4>
                    </div>

                    <!-- Messages Container -->
                    <div id="chat-messages" style="height:300px;overflow-y:auto;padding:16px;background:white;display:flex;flex-direction:column;gap:12px;">
                        <div style="text-align:center;color:#6b7280;font-size:14px;padding:20px;">
                            <p>Menyambung ke chat...</p>
                        </div>
                    </div>

                    <!-- Typing Indicator -->
                    <div id="typing-indicator" style="display:none;padding:8px 16px;background:#f0f9ff;font-size:13px;color:#6b7280;font-style:italic;">
                        Pemikedai sedang menaip...
                    </div>

                    <!-- Input Area -->
                    <div style="padding:12px;background:#f9fafb;border-top:2px solid #e5e7eb;">
                        <div style="display:flex;gap:8px;align-items:flex-end;">
                            <button onclick="showImageUpload()" style="background:#e5e7eb;border:none;padding:10px;border-radius:8px;cursor:pointer;font-size:18px;flex-shrink:0;">📷</button>
                            <textarea id="chat-input" placeholder="Tulis mesej..." onkeypress="handleChatKeyPress(event)" oninput="handleTyping()" style="flex:1;padding:10px;border:2px solid #e5e7eb;border-radius:8px;resize:none;font-size:14px;font-family:inherit;min-height:40px;max-height:100px;"></textarea>
                            <button onclick="sendChatMessage()" style="background:linear-gradient(135deg,#ea580c,#f97316);color:white;border:none;padding:10px 16px;border-radius:8px;cursor:pointer;font-weight:600;flex-shrink:0;">Hantar</button>
                        </div>
                    </div>
                </div>

                <!-- Image Upload Input (Hidden) -->
                <input type="file" id="chat-image-input" accept="image/*" style="display:none;" onchange="handleImageUpload(event)" />

                <!-- Payment Proof Upload Button -->
                <div id="payment-proof-section" style="display:none;margin-bottom:16px;">
                    <button onclick="showPaymentUpload()" style="width:100%;background:linear-gradient(135deg,#10b981,#059669);color:white;border:none;padding:14px;border-radius:12px;cursor:pointer;font-weight:600;display:flex;align-items:center;justify-content:center;gap:8px;">
                        📸 Hantar Bukti Bayaran
                    </button>
                    <input type="file" id="payment-proof-input" accept="image/*" style="display:none;" onchange="handlePaymentUpload(event)" />
                </div>
            </div>

            <!-- Order Summary -->
            <div style="background:#f9fafb;padding:16px;border-radius:12px;margin-bottom:16px;">
                <h4 style="font-weight:600;margin:0 0 12px 0;display:flex;align-items:center;gap:8px;">📋 Ringkasan Pesanan</h4>
                <div id="tracking-items-list"></div>
                <div style="border-top:1px solid #e5e7eb;margin-top:12px;padding-top:12px;">
                    <div style="display:flex;justify-content:space-between;font-size:18px;font-weight:bold;"><span>Jumlah</span><span style="color:#ea580c;">RM<span id="tracking-total">0.00</span></span></div>
                </div>
            </div>

            <button onclick="closeTrackingView()" style="width:100%;background:#f3f4f6;color:#374151;font-weight:bold;padding:16px;border-radius:12px;border:none;cursor:pointer;font-size:16px;margin-bottom:16px;">
                ✕ Tutup
            </button>
            <button onclick="refreshTracking()" style="width:100%;background:linear-gradient(135deg,#ea580c,#f97316);color:white;font-weight:bold;padding:16px;border-radius:12px;border:none;cursor:pointer;font-size:16px;">
                🔄 Refresh Status
            </button>
        </div>
    </div>
</div>'''

                page_html = _theme_widget_fragment(page_html).replace(
                    _body_sentinel, body_content
                )
                html = html[:body_content_start] + page_html + html[body_end:]

        # STEP 3: Add delivery button - multiple injection points with INLINE STYLES
        delivery_button_inline = f'''
<!-- Delivery Button - BinaApp -->
<button onclick="showDeliveryPage('order')" id="binaapp-delivery-btn" style="position:fixed;bottom:24px;left:24px;background:linear-gradient(135deg,#f97316,#ea580c);color:white;padding:14px 24px;border-radius:50px;font-weight:600;z-index:9999;display:flex;align-items:center;gap:8px;border:none;cursor:pointer;box-shadow:0 4px 20px rgba(234,88,12,0.4);font-family:sans-serif;font-size:15px;">
    {button_label}
</button>'''
        delivery_button_inline = _theme_widget_fragment(delivery_button_inline)

        # Always inject the button before </body> if not already present
        if not has_delivery_button(html) and "</body>" in html:
            html = insert_before_body(html, delivery_button_inline)

        # STEP 3.5: Add floating chat button - always visible (site theme, separate ID from chat-widget.js)
        chat_button_inline = '''
<!-- Always-visible Chat Button - BinaApp (Site Theme) -->
<button id="binaapp-inline-chat-btn" onclick="event.stopPropagation(); openGeneralChat();" style="position:fixed;bottom:100px;left:24px;width:56px;height:56px;border-radius:50%;background:linear-gradient(135deg,#ea580c,#f97316);color:white;border:none;cursor:pointer;font-size:24px;box-shadow:0 4px 16px rgba(234,88,12,0.4);z-index:9998;display:flex;align-items:center;justify-content:center;font-family:sans-serif;">💬</button>

<!-- Customer Info Form Modal for Chat -->
<div id="binaapp-customer-info-modal" style="display:none;position:fixed;top:0;left:0;right:0;bottom:0;background:rgba(0,0,0,0.5);z-index:10001;align-items:center;justify-content:center;">
    <div style="background:white;border-radius:16px;padding:24px;max-width:400px;width:90%;margin:20px;box-shadow:0 20px 60px rgba(0,0,0,0.3);">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:20px;">
            <h3 style="margin:0;font-size:20px;font-weight:600;color:#1f2937;">💬 Chat dengan Kami</h3>
            <button onclick="closeCustomerInfoModal()" style="background:#f3f4f6;border:none;width:32px;height:32px;border-radius:50%;cursor:pointer;font-size:18px;color:#6b7280;">✕</button>
        </div>
        <p style="color:#6b7280;margin:0 0 20px;font-size:14px;">Masukkan maklumat anda untuk memulakan chat:</p>
        <div style="margin-bottom:16px;">
            <input type="text" id="binaapp-chat-name" placeholder="Nama anda *" style="width:100%;padding:14px;border:2px solid #e5e7eb;border-radius:10px;font-size:15px;box-sizing:border-box;transition:border-color 0.2s;" onfocus="this.style.borderColor='#ea580c'" onblur="this.style.borderColor='#e5e7eb'" />
        </div>
        <div style="margin-bottom:24px;">
            <input type="tel" id="binaapp-chat-phone" placeholder="No. telefon (cth: 0123456789)" style="width:100%;padding:14px;border:2px solid #e5e7eb;border-radius:10px;font-size:15px;box-sizing:border-box;transition:border-color 0.2s;" onfocus="this.style.borderColor='#ea580c'" onblur="this.style.borderColor='#e5e7eb'" />
        </div>
        <button onclick="submitCustomerInfoChat()" style="width:100%;background:linear-gradient(135deg,#ea580c,#f97316);color:white;border:none;padding:16px;border-radius:10px;font-size:16px;font-weight:600;cursor:pointer;box-shadow:0 4px 12px rgba(234,88,12,0.3);transition:transform 0.1s,box-shadow 0.1s;" onmousedown="this.style.transform='scale(0.98)'" onmouseup="this.style.transform='scale(1)'">Mula Chat</button>
        <p id="binaapp-chat-error" style="display:none;color:#ef4444;font-size:13px;margin:12px 0 0;text-align:center;"></p>
    </div>
</div>'''

        chat_button_inline = _theme_widget_fragment(chat_button_inline)

        # Inject chat button if not already present. Checking both IDs plus
        # the external chat-widget.js script tag ("widgets/chat-widget.js" is
        # the src path — a plain "chat-widget.js" match would false-positive
        # on the stacking comment in page_html above) keeps this the SINGLE
        # chat entry point — the page must never render two floating chat
        # buttons.
        if (
            "binaapp-inline-chat-btn" not in html
            and "binaapp-chat-btn" not in html
            and "widgets/chat-widget.js" not in html
            and "</body>" in html
        ):
            html = insert_before_body(html, chat_button_inline)

        # Convert Python booleans to JavaScript string for injection
        payment_qr_enabled_js = "true" if payment_qr_enabled else "false"
        payment_cod_enabled_js = "true" if payment_cod_enabled else "false"

        # STEP 4: JavaScript - Complete delivery system with prefixed functions
        script = f'''
<script>
// BinaApp Delivery System - Complete Implementation with Backend Integration
(function() {{
    const DELIVERY_WHATSAPP = '{self.wa_me_number(phone_clean)}';
    const DELIVERY_BUSINESS = '{business_name}';
    const DELIVERY_MINIMUM = {minimum_order};
    const deliveryZonesData = {zones_json};
    const deliveryMenuData = {menu_json};

    // Backend API configuration for real order creation and rider tracking
    const API_URL = '{api_url}';
    const WEBSITE_ID = '{website_id}';

    // Payment configuration
    const PAYMENT_QR_URL = '{payment_qr_url}';
    const PAYMENT_COD_ENABLED = {payment_cod_enabled_js};
    const PAYMENT_QR_ENABLED = {payment_qr_enabled_js};

    let deliveryCart = [];
    let deliverySelectedZone = null;
    let deliveryFeeAmount = 0;
    let deliveryCurrentCategory = 'all';
    let selectedPaymentMethod = PAYMENT_COD_ENABLED ? 'cod' : (PAYMENT_QR_ENABLED ? 'qr' : 'cod');
    let currentOrderNumber = null;
    let trackingPollInterval = null;

    // =====================================================
    // CUSTOMER IDENTITY & BINAAPP CHAT STATE MANAGEMENT
    // =====================================================

    // Customer identity persistence with localStorage
    let customerId = localStorage.getItem('binaapp_customer_id_' + WEBSITE_ID) || null;
    let customerName = localStorage.getItem('binaapp_customer_name_' + WEBSITE_ID) || null;
    let customerPhone = localStorage.getItem('binaapp_customer_phone_' + WEBSITE_ID) || null;

    // Chat state variables
    let currentConversationId = null;
    let chatWebSocket = null;
    let chatMessages = [];
    let chatConnected = false;
    let reconnectAttempts = 0;
    let chatTypingTimeout = null;
    let riderLocationMarker = null;
    let chatMap = null;

    // Guard flags to prevent infinite loops and race conditions
    let isChatOpening = false;
    let isCreatingConversation = false;

    // WebSocket URL derived from API_URL
    const WS_URL = API_URL.replace('https://', 'wss://').replace('http://', 'ws://');

    // Save customer identity to localStorage
    function saveCustomerIdentity(id, name, phone) {{
        customerId = id;
        customerName = name;
        customerPhone = phone;
        localStorage.setItem('binaapp_customer_id_' + WEBSITE_ID, id);
        localStorage.setItem('binaapp_customer_name_' + WEBSITE_ID, name);
        localStorage.setItem('binaapp_customer_phone_' + WEBSITE_ID, phone);
        console.log('[BinaChat] ✅ Customer identity saved:', id);
    }}

    // Clear customer identity (for testing/logout)
    window.clearCustomerIdentity = function() {{
        localStorage.removeItem('binaapp_customer_id_' + WEBSITE_ID);
        localStorage.removeItem('binaapp_customer_name_' + WEBSITE_ID);
        localStorage.removeItem('binaapp_customer_phone_' + WEBSITE_ID);
        customerId = null;
        customerName = null;
        customerPhone = null;
        console.log('[BinaChat] Customer identity cleared');
    }};

    // =====================================================
    // GENERAL CHAT - Open chat without placing an order
    // =====================================================

    // Show customer info form modal
    function showCustomerInfoModal() {{
        const modal = document.getElementById('binaapp-customer-info-modal');
        if (modal) {{
            modal.style.display = 'flex';
            // Pre-fill if we have stored values
            const nameInput = document.getElementById('binaapp-chat-name');
            const phoneInput = document.getElementById('binaapp-chat-phone');
            if (nameInput && customerName) nameInput.value = customerName;
            if (phoneInput && customerPhone) phoneInput.value = customerPhone;
            // Focus on name input
            setTimeout(() => nameInput && nameInput.focus(), 100);
        }}
    }}

    // Close customer info modal
    window.closeCustomerInfoModal = function() {{
        const modal = document.getElementById('binaapp-customer-info-modal');
        if (modal) modal.style.display = 'none';
        // Clear error message
        const errorEl = document.getElementById('binaapp-chat-error');
        if (errorEl) errorEl.style.display = 'none';
    }};

    // Submit customer info and start chat
    window.submitCustomerInfoChat = async function() {{
        const nameInput = document.getElementById('binaapp-chat-name');
        const phoneInput = document.getElementById('binaapp-chat-phone');
        const errorEl = document.getElementById('binaapp-chat-error');

        const name = nameInput ? nameInput.value.trim() : '';
        const phone = phoneInput ? phoneInput.value.trim() : '';

        // Validate
        if (!name) {{
            if (errorEl) {{
                errorEl.textContent = 'Sila masukkan nama anda';
                errorEl.style.display = 'block';
            }}
            nameInput && nameInput.focus();
            return;
        }}

        // Hide error and store info
        if (errorEl) errorEl.style.display = 'none';
        customerName = name;
        customerPhone = phone;

        // Close modal and create conversation
        closeCustomerInfoModal();
        await createChatConversation();
    }};

    // Open general chat from floating button
    window.openGeneralChat = async function() {{
        // Guard: Prevent re-entry if already opening or chat is already displayed
        const chatSection = document.getElementById('chat-section');
        if (isChatOpening || (chatSection && chatSection.style.display === 'block')) {{
            console.log('[BinaChat] ⏳ Chat already open or opening, skipping...');
            return;
        }}

        isChatOpening = true;
        console.log('[BinaChat] 🎯 Opening general chat...');

        try {{
            // If no customer identity, show form modal
            if (!customerName || !customerPhone) {{
                showCustomerInfoModal();
                return;
            }}

            // Create conversation if not exists
            if (!currentConversationId) {{
                await createChatConversation();
            }} else {{
                showChatModal();
            }}
        }} finally {{
            isChatOpening = false;
        }}
    }};

    // Create chat conversation via API
    async function createChatConversation() {{
        // Guard: Prevent concurrent conversation creation
        if (isCreatingConversation) {{
            console.log('[BinaChat] ⏳ Already creating conversation, skipping...');
            return;
        }}

        isCreatingConversation = true;

        try {{
            console.log('[BinaChat] 📝 Creating conversation...', {{ customerName, customerPhone, WEBSITE_ID }});

            const response = await fetch(API_URL + '/chat/conversations', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify({{
                    website_id: WEBSITE_ID,
                    customer_name: customerName,
                    customer_phone: customerPhone
                }})
            }});

            const data = await response.json();
            console.log('[BinaChat] API Response:', data);

            if (data.success || data.conversation_id || data.id) {{
                // Handle both conversation_id and id fields for compatibility
                currentConversationId = data.conversation_id || data.id;

                // Save customer identity with real UUID from backend
                if (data.customer_id) {{
                    saveCustomerIdentity(data.customer_id, customerName, customerPhone);
                    console.log('[BinaChat] ✅ Customer identity saved with UUID:', data.customer_id);
                }}

                console.log('[BinaChat] ✅ Conversation created:', currentConversationId);
                showChatModal();
                initializeChat();
            }} else {{
                throw new Error(data.message || 'Failed to create conversation');
            }}
        }} catch (error) {{
            console.error('[BinaChat] ❌ Create conversation failed:', error);
            // Show error in the customer info modal instead of browser alert
            showCustomerInfoModal();
            const errorEl = document.getElementById('binaapp-chat-error');
            if (errorEl) {{
                errorEl.textContent = 'Gagal membuka chat. Sila cuba lagi.';
                errorEl.style.display = 'block';
            }}
        }} finally {{
            isCreatingConversation = false;
        }}
    }}

    // Show chat as a modal popup
    function showChatModal() {{
        const chatSection = document.getElementById('chat-section');
        if (chatSection) {{
            // CRITICAL: Move chat-section to body if it's inside a hidden parent
            // The tracking-view-overlay has display:none, making children invisible
            const trackingOverlay = document.getElementById('tracking-view-overlay');
            if (trackingOverlay && trackingOverlay.contains(chatSection) && trackingOverlay.style.display === 'none') {{
                // Move to body so it's not hidden by parent
                document.body.appendChild(chatSection);
                console.log('[BinaChat] 📦 Moved chat to body for visibility');
            }}

            chatSection.style.display = 'block';
            chatSection.style.position = 'fixed';
            chatSection.style.bottom = '20px';
            chatSection.style.right = '20px';
            chatSection.style.width = '350px';
            chatSection.style.maxWidth = '90vw';
            chatSection.style.maxHeight = '500px';
            chatSection.style.zIndex = '9999';
            chatSection.style.borderRadius = '16px';
            chatSection.style.boxShadow = '0 8px 32px rgba(0,0,0,0.2)';
            chatSection.style.background = 'white';
            chatSection.style.overflow = 'hidden';

            console.log('[BinaChat] ✅ Chat modal displayed');
        }} else {{
            console.error('[BinaChat] ❌ chat-section element not found');
        }}
    }}

    // Close chat modal
    window.closeChatModal = function() {{
        const chatSection = document.getElementById('chat-section');
        if (chatSection) {{
            chatSection.style.display = 'none';
            // Remove modal-specific styles to avoid conflicts with tracking view
            chatSection.style.position = '';
            chatSection.style.bottom = '';
            chatSection.style.right = '';
            chatSection.style.width = '';
            chatSection.style.maxWidth = '';
            chatSection.style.maxHeight = '';
            chatSection.style.zIndex = '';
            chatSection.style.borderRadius = '';
            chatSection.style.boxShadow = '';

            console.log('[BinaChat] ✅ Chat modal closed');
        }}
    }};

    // Page switching
    window.showDeliveryPage = function(page) {{
        document.querySelectorAll('.delivery-page').forEach(p => p.classList.remove('active'));
        const targetPage = document.getElementById('page-' + page);
        if (targetPage) {{
            targetPage.classList.add('active');
            window.scrollTo(0, 0);
            // Show/hide cart sidebar on desktop
            const sidebar = document.getElementById('delivery-cart-sidebar');
            if (sidebar) {{
                sidebar.style.display = page === 'order' ? 'block' : 'none';
            }}
        }}
    }};

    // Mobile cart toggle
    window.toggleDeliveryMobileCart = function() {{
        const overlay = document.getElementById('delivery-mobile-cart-overlay');
        if (overlay) {{
            const isVisible = overlay.style.display === 'flex';
            overlay.style.display = isVisible ? 'none' : 'flex';
        }}
    }};

    // Render zones
    function renderDeliveryZones() {{
        const container = document.getElementById('delivery-zones');
        if (!container) return;
        container.innerHTML = deliveryZonesData.filter(z => z.active).map(zone => `
            <button onclick="selectDeliveryZone(${{zone.id}}, '${{zone.name}}', ${{zone.fee}})" id="delivery-zone-${{zone.id}}" class="delivery-zone-card" style="padding:16px;border-radius:12px;text-align:left;background:#f9fafb;border:2px solid transparent;cursor:pointer;">
                <div style="display:flex;align-items:center;justify-content:space-between;">
                    <div style="display:flex;align-items:center;gap:12px;">
                        <div style="width:40px;height:40px;background:#fed7aa;border-radius:50%;display:flex;align-items:center;justify-content:center;">📍</div>
                        <div><div style="font-weight:600;color:#111827;">${{zone.name}}</div><div style="font-size:14px;color:#6b7280;">${{zone.time}}</div></div>
                    </div>
                    <div style="color:#ea580c;font-weight:bold;">RM${{zone.fee}}</div>
                </div>
            </button>
        `).join('');
    }}

    // Render menu
    function renderDeliveryMenu() {{
        const container = document.getElementById('delivery-menu-grid');
        if (!container) return;
        const filtered = deliveryCurrentCategory === 'all' ? deliveryMenuData : deliveryMenuData.filter(i => i.category === deliveryCurrentCategory);
        container.innerHTML = filtered.map(item => {{
            const inCart = deliveryCart.find(c => c.id === item.id);
            return `
            <div class="delivery-menu-card" style="background:#f9fafb;border-radius:12px;overflow:hidden;display:flex;gap:12px;padding:12px;">
                <div style="width:80px;height:80px;border-radius:8px;overflow:hidden;flex-shrink:0;">
                    <img src="${{item.image}}" alt="${{item.name}}" style="width:100%;height:100%;object-fit:cover;">
                </div>
                <div style="flex:1;display:flex;flex-direction:column;justify-content:space-between;min-width:0;">
                    <div><h4 style="font-weight:bold;color:#111827;margin:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${{item.name}}</h4><p style="font-size:12px;color:#6b7280;margin:4px 0 0 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${{item.desc}}</p></div>
                    <div style="display:flex;align-items:center;justify-content:space-between;margin-top:8px;">
                        <span style="font-weight:bold;color:#ea580c;">RM${{item.price.toFixed(2)}}</span>
                        ${{inCart ? `
                            <div style="display:flex;align-items:center;gap:8px;">
                                <button onclick="updateDeliveryQty(${{item.id}}, -1)" class="delivery-qty-btn" style="width:32px;height:32px;background:#e5e7eb;border-radius:50%;border:none;cursor:pointer;">-</button>
                                <span style="font-weight:bold;width:24px;text-align:center;">${{inCart.qty}}</span>
                                <button onclick="updateDeliveryQty(${{item.id}}, 1)" class="delivery-qty-btn" style="width:32px;height:32px;background:#f97316;color:white;border-radius:50%;border:none;cursor:pointer;">+</button>
                            </div>
                        ` : `<button onclick="addToDeliveryCart(${{item.id}})" style="background:#f97316;color:white;font-size:14px;font-weight:600;padding:8px 16px;border-radius:9999px;border:none;cursor:pointer;">+ Tambah</button>`}}
                    </div>
                </div>
            </div>`;
        }}).join('');
    }}

    // Select zone
    window.selectDeliveryZone = function(id, name, fee) {{
        document.querySelectorAll('.delivery-zone-card').forEach(el => el.classList.remove('selected'));
        const zoneEl = document.getElementById('delivery-zone-' + id);
        if (zoneEl) zoneEl.classList.add('selected');
        deliverySelectedZone = {{ id, name, fee }};
        deliveryFeeAmount = fee;
        const zoneInfo = document.getElementById('selected-zone-info');
        if (zoneInfo) zoneInfo.style.display = 'block';
        const zoneName = document.getElementById('zone-name-display');
        if (zoneName) zoneName.textContent = name;
        const zoneFee = document.getElementById('zone-fee-display');
        if (zoneFee) zoneFee.textContent = fee;
        updateDeliveryCartDisplay();
    }};

    // Add to cart
    window.addToDeliveryCart = function(id) {{
        const item = deliveryMenuData.find(m => m.id === id);
        if (item) {{
            deliveryCart.push({{...item, qty: 1}});
            updateDeliveryCartDisplay();
            renderDeliveryMenu();
        }}
    }};

    // Update quantity
    window.updateDeliveryQty = function(id, delta) {{
        const idx = deliveryCart.findIndex(c => c.id === id);
        if (idx > -1) {{
            deliveryCart[idx].qty += delta;
            if (deliveryCart[idx].qty <= 0) deliveryCart.splice(idx, 1);
        }}
        updateDeliveryCartDisplay();
        renderDeliveryMenu();
    }};

    // Update cart display
    function updateDeliveryCartDisplay() {{
        const subtotal = deliveryCart.reduce((sum, item) => sum + (item.price * item.qty), 0);
        const total = subtotal + deliveryFeeAmount;
        const count = deliveryCart.reduce((sum, item) => sum + item.qty, 0);
        const hasItems = deliveryCart.length > 0;

        ['desktop', 'mobile'].forEach(t => {{
            const sub = document.getElementById('subtotal-' + t);
            const fee = document.getElementById('delivery-fee-' + t);
            const tot = document.getElementById('total-' + t);
            if (sub) sub.textContent = subtotal.toFixed(2);
            if (fee) fee.textContent = deliveryFeeAmount.toFixed(2);
            if (tot) tot.textContent = total.toFixed(2);
        }});

        const cartCount = document.getElementById('cart-count-desktop');
        if (cartCount) cartCount.textContent = count;
        
        const emptyD = document.getElementById('cart-empty-desktop');
        const itemsD = document.getElementById('cart-items-desktop');
        const summaryD = document.getElementById('cart-summary-desktop');
        const checkoutD = document.getElementById('checkout-btn-desktop');
        const paymentD = document.getElementById('payment-section-desktop');
        const emptyM = document.getElementById('cart-empty-mobile');
        const itemsM = document.getElementById('cart-items-mobile');
        const footerM = document.getElementById('cart-footer-mobile');

        if (emptyD) emptyD.style.display = hasItems ? 'none' : 'block';
        if (itemsD) itemsD.style.display = hasItems ? 'block' : 'none';
        if (summaryD) summaryD.style.display = hasItems ? 'block' : 'none';
        if (checkoutD) checkoutD.style.display = hasItems ? 'block' : 'none';
        if (paymentD) paymentD.style.display = hasItems ? 'block' : 'none';
        if (emptyM) emptyM.style.display = hasItems ? 'none' : 'block';
        if (itemsM) itemsM.style.display = hasItems ? 'block' : 'none';
        if (footerM) footerM.style.display = hasItems ? 'block' : 'none';

        // Update QR total amount if payment method is QR
        if (hasItems && selectedPaymentMethod === 'qr') {{
            const qrTotal = document.getElementById('qr-total-amount');
            const qrTotalMobile = document.getElementById('qr-total-amount-mobile');
            if (qrTotal) qrTotal.textContent = total.toFixed(2);
            if (qrTotalMobile) qrTotalMobile.textContent = total.toFixed(2);
        }}

        const floatingBtn = document.getElementById('delivery-floating-cart-btn');
        if (floatingBtn) {{
            floatingBtn.style.display = hasItems ? 'block' : 'none';
            const floatTotal = document.getElementById('floating-total');
            const floatCount = document.getElementById('floating-count');
            if (floatTotal) floatTotal.textContent = total.toFixed(0);
            if (floatCount) floatCount.textContent = count;
        }}

        renderDeliveryCartItems();
    }}

    // Render cart items
    function renderDeliveryCartItems() {{
        const html = deliveryCart.map(item => `
            <div style="display:flex;align-items:center;gap:12px;padding:12px;background:#f9fafb;border-radius:12px;margin-bottom:8px;">
                <img src="${{item.image}}" style="width:48px;height:48px;border-radius:8px;object-fit:cover;">
                <div style="flex:1;min-width:0;"><div style="font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${{item.name}}</div><div style="color:#ea580c;font-weight:bold;">RM${{(item.price * item.qty).toFixed(2)}}</div></div>
                <div style="display:flex;align-items:center;gap:8px;">
                    <button onclick="updateDeliveryQty(${{item.id}}, -1)" style="width:28px;height:28px;background:#e5e7eb;border-radius:50%;border:none;cursor:pointer;font-size:12px;">-</button>
                    <span style="font-weight:bold;width:16px;text-align:center;font-size:14px;">${{item.qty}}</span>
                    <button onclick="updateDeliveryQty(${{item.id}}, 1)" style="width:28px;height:28px;background:#f97316;color:white;border-radius:50%;border:none;cursor:pointer;font-size:12px;">+</button>
                </div>
            </div>
        `).join('');
        const desktopItems = document.getElementById('cart-items-desktop');
        const mobileItems = document.getElementById('cart-items-mobile');
        if (desktopItems) desktopItems.innerHTML = html;
        if (mobileItems) mobileItems.innerHTML = html;
    }}

    // Filter category
    window.filterDeliveryCategory = function(category) {{
        deliveryCurrentCategory = category;
        document.querySelectorAll('.delivery-cat-btn').forEach(btn => {{
            btn.style.background = '#f3f4f6';
            btn.style.color = '#374151';
        }});
        event.target.style.background = '#f97316';
        event.target.style.color = 'white';
        renderDeliveryMenu();
    }};

    // Toggle mobile cart
    window.toggleDeliveryMobileCart = function() {{
        const overlay = document.getElementById('delivery-mobile-cart-overlay');
        if (overlay) {{
            overlay.style.display = overlay.style.display === 'none' ? 'block' : 'none';
        }}
    }};

    // Payment selection
    window.selectPaymentMethod = function(method) {{
        selectedPaymentMethod = method;
        // Update UI
        document.querySelectorAll('.payment-option').forEach(el => {{
            el.classList.remove('selected');
            el.style.borderColor = '#e5e7eb';
        }});
        const selected = document.querySelector('.payment-option[data-method="' + method + '"]');
        if (selected) {{
            selected.classList.add('selected');
            selected.style.borderColor = '#f97316';
        }}
        // Show/hide QR display
        const qrDisplay = document.getElementById('qr-payment-display');
        const qrDisplayMobile = document.getElementById('qr-payment-display-mobile');
        if (qrDisplay) qrDisplay.style.display = method === 'qr' ? 'block' : 'none';
        if (qrDisplayMobile) qrDisplayMobile.style.display = method === 'qr' ? 'block' : 'none';
        // Update QR total amount
        if (method === 'qr') {{
            const subtotal = deliveryCart.reduce((sum, item) => sum + (item.price * item.qty), 0);
            const total = subtotal + deliveryFeeAmount;
            const qrTotal = document.getElementById('qr-total-amount');
            const qrTotalMobile = document.getElementById('qr-total-amount-mobile');
            if (qrTotal) qrTotal.textContent = total.toFixed(2);
            if (qrTotalMobile) qrTotalMobile.textContent = total.toFixed(2);
        }}
    }};

    // Render payment options
    function renderPaymentOptions() {{
        const paymentHtml = [];
        if (PAYMENT_COD_ENABLED) {{
            paymentHtml.push(`
                <div class="payment-option ${{selectedPaymentMethod === 'cod' ? 'selected' : ''}}" data-method="cod" onclick="selectPaymentMethod('cod')" style="display:flex;align-items:center;gap:12px;padding:12px;border:2px solid ${{selectedPaymentMethod === 'cod' ? '#f97316' : '#e5e7eb'}};border-radius:12px;cursor:pointer;margin-bottom:8px;">
                    <span style="font-size:20px;">💵</span>
                    <div><p style="font-weight:600;margin:0;">Bayar Tunai (COD)</p><p style="font-size:12px;color:#6b7280;margin:0;">Bayar bila terima</p></div>
                </div>
            `);
        }}
                        if (PAYMENT_QR_ENABLED && PAYMENT_QR_URL) {{
                            paymentHtml.push(`
                                <div class="payment-option ${{selectedPaymentMethod === 'qr' ? 'selected' : ''}}" data-method="qr" onclick="selectPaymentMethod('qr')" style="display:flex;align-items:center;gap:12px;padding:12px;border:2px solid ${{selectedPaymentMethod === 'qr' ? '#f97316' : '#e5e7eb'}};border-radius:12px;cursor:pointer;margin-bottom:8px;">
                                    <span style="font-size:20px;">📱</span>
                                    <div><p style="font-weight:600;margin:0;">QR Payment</p><p style="font-size:12px;color:#6b7280;margin:0;">Scan & bayar sekarang</p></div>
                                </div>
                                <div id="qr-payment-display" style="display:${{selectedPaymentMethod === 'qr' ? 'block' : 'none'}};text-align:center;padding:20px;background:#f0fdf4;border-radius:16px;margin-bottom:140px;border:2px solid #bbf7d0;">
                                    <p style="font-weight:600;margin-bottom:16px;font-size:16px;">📱 Scan untuk bayar</p>
                                    <img src="${{PAYMENT_QR_URL}}" alt="Payment QR" style="width:200px;height:200px;border-radius:12px;border:4px solid white;box-shadow:0 4px 16px rgba(0,0,0,0.15);">
                                    <p style="margin-top:16px;font-size:16px;">Jumlah: <strong style="color:#ea580c;font-size:24px;">RM<span id="qr-total-amount">0.00</span></strong></p>
                                    <a href="${{PAYMENT_QR_URL}}" download="payment-qr.png" style="display:inline-flex;align-items:center;gap:8px;margin-top:16px;margin-bottom:20px;padding:14px 28px;background:#10b981;color:white;border-radius:10px;text-decoration:none;font-weight:600;font-size:16px;box-shadow:0 4px 12px rgba(16,185,129,0.3);">📥 Download QR</a>
                                    <p style="font-size:13px;color:#6b7280;margin-top:12px;padding-bottom:30px;">Screenshot bukti bayaran & hantar via WhatsApp</p>
                                </div>
                            `);
                        }}

        // Inject payment options into desktop cart
        const paymentContainer = document.getElementById('payment-options-desktop');
        if (paymentContainer) paymentContainer.innerHTML = paymentHtml.join('');

        // Inject payment options into mobile cart
        const paymentContainerMobile = document.getElementById('payment-options-mobile');
        if (paymentContainerMobile) {{
            // Clone for mobile with mobile-specific IDs
            const mobileHtml = paymentHtml.join('').replace('qr-payment-display', 'qr-payment-display-mobile').replace('qr-total-amount', 'qr-total-amount-mobile');
            paymentContainerMobile.innerHTML = mobileHtml;
        }}
    }}

    // =====================================================
    // CHECKOUT & ORDER CREATION (BACKEND-FIRST APPROACH)
    // =====================================================

    // Show checkout form overlay
    window.showCheckoutForm = function() {{
        if (deliveryCart.length === 0) {{ alert('Sila tambah item ke dalam bakul'); return; }}
        if (!deliverySelectedZone) {{ alert('Sila pilih kawasan delivery terlebih dahulu'); return; }}
        const subtotal = deliveryCart.reduce((sum, item) => sum + (item.price * item.qty), 0);
        if (subtotal < DELIVERY_MINIMUM) {{ alert('Minimum order adalah RM' + DELIVERY_MINIMUM); return; }}

        // Update checkout summary
        const total = subtotal + deliveryFeeAmount;
        document.getElementById('checkout-subtotal').textContent = subtotal.toFixed(2);
        document.getElementById('checkout-delivery-fee').textContent = deliveryFeeAmount.toFixed(2);
        document.getElementById('checkout-total').textContent = total.toFixed(2);

        // Close mobile cart overlay if open
        const mobileOverlay = document.getElementById('delivery-mobile-cart-overlay');
        if (mobileOverlay) mobileOverlay.style.display = 'none';

        // Show checkout form
        document.getElementById('checkout-form-overlay').style.display = 'block';
    }};

    // Hide checkout form
    window.hideCheckoutForm = function() {{
        document.getElementById('checkout-form-overlay').style.display = 'none';
    }};

    // Submit order to backend API
    window.submitOrderToBackend = async function(event) {{
        event.preventDefault();

        const submitBtn = document.getElementById('submit-order-btn');
        const originalText = submitBtn.innerHTML;
        submitBtn.disabled = true;
        submitBtn.innerHTML = '⏳ Menghantar pesanan...';

        try {{
            const customerName = document.getElementById('customer-name').value.trim();
            const customerPhone = document.getElementById('customer-phone').value.trim();
            const customerAddress = document.getElementById('customer-address').value.trim();
            const customerNotes = document.getElementById('customer-notes').value.trim();

            const subtotal = deliveryCart.reduce((sum, item) => sum + (item.price * item.qty), 0);
            const total = subtotal + deliveryFeeAmount;

            // Build order payload for simplified /api/delivery/orders endpoint
            // This endpoint stores items as JSON directly without menu_item_id UUID lookups
            const orderPayload = {{
                website_id: WEBSITE_ID,
                customer_name: customerName,
                customer_phone: customerPhone,
                delivery_address: customerAddress,
                delivery_area: deliverySelectedZone ? deliverySelectedZone.name : "",
                notes: customerNotes || "",
                delivery_zone_id: deliverySelectedZone ? String(deliverySelectedZone.id) : "",
                items: deliveryCart.map(item => ({{
                    name: item.name,
                    price: item.price,
                    quantity: item.qty
                }})),
                subtotal: subtotal,
                delivery_fee: deliveryFeeAmount,
                total_amount: total,
                payment_method: selectedPaymentMethod === 'qr' ? 'online' : 'cod'
            }};

            console.log('[BinaApp] Creating order via backend API...', orderPayload);

            // Create order in backend - use simplified endpoint that doesn't require UUID lookups
            // /api/delivery/orders (not /api/v1/delivery/orders) stores items as JSON directly
            const simpleApiUrl = API_URL.replace('/api/v1', '/api');
            const postOrder = (payload) => fetch(simpleApiUrl + '/delivery/orders', {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify(payload)
            }});
            let response = await postOrder(orderPayload);

            // The server prices the order from the shop's own menu. When its
            // total is not the one shown here, nothing has been ordered yet:
            // show the customer the shop's amounts and only order again if
            // they agree.
            if (response.status === 409) {{
                let review = null;
                try {{ review = await response.clone().json(); }} catch (e) {{ review = null; }}
                const pricing = review && review.code === 'PRICE_CHANGED' ? review.pricing : null;
                if (pricing && typeof pricing.total_amount === 'number') {{
                    const agreed = confirm(
                        'Harga semasa kedai berbeza daripada yang dipaparkan.\\n\\n' +
                        'Subtotal: RM' + Number(pricing.subtotal).toFixed(2) + '\\n' +
                        'Caj Delivery: RM' + Number(pricing.delivery_fee).toFixed(2) + '\\n' +
                        'JUMLAH BAHARU: RM' + pricing.total_amount.toFixed(2) +
                        ' (sebelum ini RM' + total.toFixed(2) + ')\\n\\n' +
                        'Teruskan pesanan dengan jumlah baharu?'
                    );
                    if (!agreed) {{
                        alert('Pesanan tidak dihantar. Sila semak troli anda.');
                        return;
                    }}
                    response = await postOrder(Object.assign({{}}, orderPayload, {{ confirmed_total: pricing.total_amount }}));
                }}
            }}

            if (response.ok) {{
                const orderData = await response.json();
                currentOrderNumber = orderData.order_number;
                console.log('[BinaApp] ✅ Order created:', currentOrderNumber);

                // Show the amounts the server stored.
                const finalSubtotal = typeof orderData.subtotal === 'number' ? orderData.subtotal : subtotal;
                const finalTotal = typeof orderData.total_amount === 'number' ? orderData.total_amount : total;
                if (typeof orderData.delivery_fee === 'number') deliveryFeeAmount = orderData.delivery_fee;

                // CRITICAL: Save customer identity from order response
                if (orderData.customer_id) {{
                    saveCustomerIdentity(
                        orderData.customer_id,
                        customerName,
                        customerPhone
                    );
                }}

                // CRITICAL: Save conversation ID for BinaApp Chat
                if (orderData.conversation_id) {{
                    currentConversationId = orderData.conversation_id;
                    console.log('[BinaChat] ✅ Conversation created:', currentConversationId);
                }}

                // Hide checkout form
                hideCheckoutForm();

                // Send WhatsApp notification to merchant
                sendWhatsAppNotification(customerName, customerPhone, customerAddress, customerNotes, finalSubtotal, finalTotal);

                // Show tracking view with chat
                showTrackingView(orderData, finalSubtotal, finalTotal);

                // Initialize BinaApp Chat if conversation exists
                if (currentConversationId && customerId) {{
                    setTimeout(() => {{
                        initializeChat();
                    }}, 1000); // Delay to let tracking view render first
                }}

                // Clear cart
                deliveryCart = [];
                deliverySelectedZone = null;
                deliveryFeeAmount = 0;
                updateDeliveryCartDisplay();
                renderDeliveryMenu();

                // Reset form
                document.getElementById('checkout-form').reset();

            }} else {{
                const errorText = await response.text();
                let errorMessage = 'Gagal membuat pesanan';
                try {{
                    const errorJson = JSON.parse(errorText);
                    // Handle different error response formats:
                    // 1. error_ms (from /api/delivery/orders)
                    // 2. error (from /api/delivery/orders)
                    // 3. detail (from /api/v1 Pydantic validation)
                    if (errorJson.error_ms) {{
                        errorMessage = errorJson.error_ms;
                    }} else if (errorJson.error) {{
                        errorMessage = errorJson.error;
                    }} else if (errorJson.detail) {{
                        // Handle array of error objects (validation errors)
                        if (Array.isArray(errorJson.detail)) {{
                            errorMessage = errorJson.detail.map(err => {{
                                if (typeof err === 'object' && err.msg) {{
                                    return err.msg;
                                }} else if (typeof err === 'string') {{
                                    return err;
                                }} else {{
                                    return JSON.stringify(err);
                                }}
                            }}).join(', ');
                        }} else if (typeof errorJson.detail === 'string') {{
                            errorMessage = errorJson.detail;
                        }} else {{
                            errorMessage = JSON.stringify(errorJson.detail);
                        }}
                    }}
                }} catch (e) {{
                    errorMessage = errorText || errorMessage;
                }}
                console.error('[BinaApp] ❌ Order creation failed:', errorMessage);
                alert('Gagal membuat pesanan: ' + errorMessage);
            }}
        }} catch (error) {{
            console.error('[BinaApp] ❌ Order error:', error);
            alert('Ralat rangkaian. Sila cuba lagi.');
        }} finally {{
            submitBtn.disabled = false;
            submitBtn.innerHTML = originalText;
        }}
    }};

    // Send WhatsApp notification to merchant (notification only, not the main order flow)
    function sendWhatsAppNotification(name, phone, address, notes, subtotal, total) {{
        let msg = '🆕 *PESANAN BARU*\\n';
        msg += '*No. Pesanan:* ' + currentOrderNumber + '\\n\\n';
        msg += '{order_emoji} *{order_title} - ' + DELIVERY_BUSINESS + '*\\n\\n';
        msg += '📍 *Kawasan:* ' + (deliverySelectedZone ? deliverySelectedZone.name : '-') + '\\n';
        msg += '💳 *Bayaran:* ' + (selectedPaymentMethod === 'cod' ? 'Tunai (COD)' : 'QR Payment') + '\\n';
        msg += '━━━━━━━━━━━━━━━━\\n\\n';
        msg += '👤 *Pelanggan:*\\n';
        msg += 'Nama: ' + name + '\\n';
        msg += 'Tel: ' + phone + '\\n';
        msg += 'Alamat: ' + address + '\\n';
        if (notes) msg += 'Nota: ' + notes + '\\n';
        msg += '\\n━━━━━━━━━━━━━━━━\\n\\n📝 *Pesanan:*\\n';
        deliveryCart.forEach(item => {{ msg += '• ' + item.name + ' x' + item.qty + ' - RM' + (item.price * item.qty).toFixed(2) + '\\n'; }});
        msg += '\\n━━━━━━━━━━━━━━━━\\nSubtotal: RM' + subtotal.toFixed(2) + '\\nCaj Delivery: RM' + deliveryFeeAmount.toFixed(2) + '\\n*JUMLAH: RM' + total.toFixed(2) + '*\\n\\n';
        msg += '📱 *Urus pesanan di Dashboard BinaApp*';

        if (DELIVERY_WHATSAPP) {{
            const whatsappUrl = 'https://wa.me/' + DELIVERY_WHATSAPP + '?text=' + encodeURIComponent(msg);
            // Auto-open disabled: keep user on tracking page.
            console.log('[BinaApp] WhatsApp notification prepared:', whatsappUrl);
        }}
    }}

    // =====================================================
    // ORDER TRACKING (REAL-TIME FROM BACKEND)
    // =====================================================

    // Status text mapping
    const statusMap = {{
        'pending': {{ text: 'Menunggu Pengesahan', emoji: '⏳', color: '#fef3c7' }},
        'confirmed': {{ text: 'Pesanan Disahkan', emoji: '✅', color: '#dcfce7' }},
        'assigned': {{ text: 'Rider Ditetapkan', emoji: '🛵', color: '#e9d5ff' }},
        'preparing': {{ text: 'Sedang Disediakan', emoji: '👨‍🍳', color: '#dbeafe' }},
        'ready': {{ text: 'Sedia Untuk Diambil', emoji: '📦', color: '#e0e7ff' }},
        'picked_up': {{ text: 'Rider Sedang Mengambil', emoji: '🛵', color: '#fae8ff' }},
        'delivering': {{ text: 'Sedang Dihantar', emoji: '🚀', color: '#ccfbf1' }},
        'delivered': {{ text: 'Sudah Dihantar', emoji: '🎉', color: '#d1fae5' }},
        'completed': {{ text: 'Selesai', emoji: '✨', color: '#d1fae5' }},
        'cancelled': {{ text: 'Dibatalkan', emoji: '❌', color: '#fee2e2' }},
        'rejected': {{ text: 'Ditolak', emoji: '🚫', color: '#fee2e2' }}
    }};

    // Show tracking view with order data
    function showTrackingView(orderData, subtotal, total) {{
        const orderNumber = orderData.order_number || currentOrderNumber;
        const currentTime = new Date().toLocaleString('ms-MY');

        document.getElementById('tracking-order-number').textContent = 'No. Pesanan: ' + orderNumber;
        document.getElementById('tracking-order-number-mini').textContent = 'No. Pesanan: ' + orderNumber;
        document.getElementById('tracking-timestamp').textContent = 'Dikemaskini: ' + currentTime;

        // Update status
        const status = orderData.status || 'pending';
        const statusInfo = statusMap[status] || statusMap['pending'];
        document.getElementById('status-emoji').textContent = statusInfo.emoji;
        document.getElementById('status-emoji').style.background = statusInfo.color;
        document.getElementById('status-text').textContent = statusInfo.text;
        document.getElementById('status-time').textContent = new Date().toLocaleString('ms-MY');

        // Update rider info if assigned
        if (orderData.rider) {{
            document.getElementById('rider-info-section').style.display = 'block';
            document.getElementById('rider-name').textContent = orderData.rider.name || 'Rider';
            document.getElementById('rider-vehicle').textContent = (orderData.rider.vehicle_type || 'Motosikal') + (orderData.rider.vehicle_plate ? ' • ' + orderData.rider.vehicle_plate : '');
            document.getElementById('rider-call-btn').href = 'tel:' + (orderData.rider.phone || '');
            document.getElementById('rider-whatsapp-btn').href = 'https://wa.me/' + (orderData.rider.phone || '').replace(/[^0-9]/g, '');
            if (orderData.rider.photo_url) {{
                document.getElementById('rider-avatar').innerHTML = '<img src="' + orderData.rider.photo_url + '" style="width:100%;height:100%;border-radius:50%;object-fit:cover;">';
            }}

            // Initialize/update map with rider's GPS location if available
            if (orderData.rider.current_latitude && orderData.rider.current_longitude) {{
                const locationData = {{
                    latitude: parseFloat(orderData.rider.current_latitude),
                    longitude: parseFloat(orderData.rider.current_longitude),
                    timestamp: orderData.rider.last_location_update || new Date().toISOString(),
                    speed: null,
                    heading: null
                }};
                setTimeout(() => {{
                    updateRiderLocation(locationData);
                    console.log('[BinaApp] 🗺️ Map initialized with rider GPS:', locationData);
                }}, 500);
            }}
        }} else {{
            document.getElementById('rider-info-section').style.display = 'none';
        }}

        // Update order items list
        const itemsHtml = deliveryCart.map(item => `
            <div style="display:flex;justify-content:space-between;margin-bottom:8px;">
                <span>${{item.name}} x${{item.qty}}</span>
                <span>RM${{(item.price * item.qty).toFixed(2)}}</span>
            </div>
        `).join('');
        document.getElementById('tracking-items-list').innerHTML = itemsHtml;
        document.getElementById('tracking-total').textContent = total.toFixed(2);

        // Show tracking overlay
        document.getElementById('tracking-view-overlay').style.display = 'block';

        // Restore success header minimize/expand state from localStorage
        restoreSuccessHeaderState();

        // Start auto-refresh
        startTrackingPolling();
    }}

    // Load tracking data from API
    async function loadTracking() {{
        console.log('[BinaApp] loadTracking called, orderNumber:', currentOrderNumber);
        if (!currentOrderNumber) {{
            console.warn('[BinaApp] No order number set, skipping tracking fetch');
            return;
        }}

        try {{
            const trackingUrl = API_URL + '/delivery/orders/' + currentOrderNumber + '/track';
            console.log('[BinaApp] Fetching tracking from:', trackingUrl);
            const response = await fetch(trackingUrl);
            console.log('[BinaApp] Tracking response status:', response.status);
            if (response.ok) {{
                const data = await response.json();
                console.log('[BinaApp] Tracking data received:', data);
                updateTrackingDisplay(data);
            }} else {{
                const errorText = await response.text();
                console.error('[BinaApp] Tracking fetch failed:', response.status, errorText);
            }}
        }} catch (error) {{
            console.error('[BinaApp] Tracking fetch error:', error);
        }}
    }}

    // Update tracking display with API data
    function updateTrackingDisplay(data) {{
        console.log('[BinaApp] updateTrackingDisplay called with:', data);

        // API returns order data nested under 'order' key
        const order = data.order || {{}};
        const status = order.status || 'pending';
        const statusInfo = statusMap[status] || statusMap['pending'];

        console.log('[BinaApp] Order status:', status, '- Display text:', statusInfo.text);

        document.getElementById('status-emoji').textContent = statusInfo.emoji;
        document.getElementById('status-emoji').style.background = statusInfo.color;
        document.getElementById('status-text').textContent = statusInfo.text;

        // Get the most relevant timestamp based on current status
        // Order has specific timestamps: created_at, confirmed_at, preparing_at, ready_at, picked_up_at, delivered_at, completed_at, cancelled_at
        const statusTimestamps = {{
            'pending': order.created_at,
            'confirmed': order.confirmed_at || order.created_at,
            'assigned': order.confirmed_at || order.created_at,
            'preparing': order.preparing_at || order.confirmed_at || order.created_at,
            'ready': order.ready_at || order.preparing_at || order.created_at,
            'picked_up': order.picked_up_at || order.ready_at || order.created_at,
            'delivering': order.picked_up_at || order.created_at,
            'delivered': order.delivered_at || order.picked_up_at || order.created_at,
            'completed': order.completed_at || order.delivered_at || order.created_at,
            'cancelled': order.cancelled_at || order.created_at,
            'rejected': order.cancelled_at || order.created_at
        }};

        const statusTimestamp = statusTimestamps[status] || order.created_at;
        if (statusTimestamp) {{
            const formattedTime = new Date(statusTimestamp).toLocaleString('ms-MY');
            document.getElementById('status-time').textContent = formattedTime;
            document.getElementById('tracking-timestamp').textContent = 'Dikemaskini: ' + formattedTime;
        }}

        // Update rider info
        if (data.rider) {{
            document.getElementById('rider-info-section').style.display = 'block';
            document.getElementById('rider-name').textContent = data.rider.name || 'Rider';
            document.getElementById('rider-vehicle').textContent = (data.rider.vehicle_type || 'Motosikal') + (data.rider.vehicle_plate ? ' • ' + data.rider.vehicle_plate : '');
            document.getElementById('rider-call-btn').href = 'tel:' + (data.rider.phone || '');
            document.getElementById('rider-whatsapp-btn').href = 'https://wa.me/' + (data.rider.phone || '').replace(/[^0-9]/g, '');
            if (data.rider.photo_url) {{
                document.getElementById('rider-avatar').innerHTML = '<img src="' + data.rider.photo_url + '" style="width:100%;height:100%;border-radius:50%;object-fit:cover;">';
            }}

            // Initialize/update map with rider's GPS location if available
            if (data.rider.current_latitude && data.rider.current_longitude) {{
                const locationData = {{
                    latitude: parseFloat(data.rider.current_latitude),
                    longitude: parseFloat(data.rider.current_longitude),
                    timestamp: data.rider.last_location_update || new Date().toISOString(),
                    speed: null,
                    heading: null
                }};
                updateRiderLocation(locationData);
                console.log('[BinaApp] 🗺️ Map initialized with rider GPS from API:', locationData);
            }}
        }} else {{
            document.getElementById('rider-info-section').style.display = 'none';
        }}

        // Update total if available
        if (order.total_amount) {{
            document.getElementById('tracking-total').textContent = parseFloat(order.total_amount).toFixed(2);
        }}
    }}

    // Start polling for tracking updates
    function startTrackingPolling() {{
        if (trackingPollInterval) clearInterval(trackingPollInterval);
        trackingPollInterval = setInterval(loadTracking, 30000); // Every 30 seconds
    }}

    // Refresh tracking manually
    window.refreshTracking = function() {{
        console.log('[BinaApp] 🔄 Refresh button clicked');
        loadTracking();
    }};

    // Toggle success header (minimize/expand)
    window.toggleSuccessHeader = function() {{
        const fullContent = document.getElementById('success-full-content');
        const miniContent = document.getElementById('success-minimized-content');
        const toggleIcon = document.getElementById('toggle-icon');

        const isExpanded = fullContent.style.display !== 'none';

        if (isExpanded) {{
            // Collapse/Minimize
            fullContent.style.opacity = '0';
            setTimeout(() => {{
                fullContent.style.display = 'none';
                miniContent.style.display = 'block';
                setTimeout(() => {{
                    miniContent.style.opacity = '1';
                }}, 10);
            }}, 150);
            toggleIcon.textContent = '▲';
            localStorage.setItem('binaapp_success_minimized', 'true');
        }} else {{
            // Expand
            miniContent.style.opacity = '0';
            setTimeout(() => {{
                miniContent.style.display = 'none';
                fullContent.style.display = 'block';
                setTimeout(() => {{
                    fullContent.style.opacity = '1';
                }}, 10);
            }}, 150);
            toggleIcon.textContent = '▼';
            localStorage.setItem('binaapp_success_minimized', 'false');
        }}
    }};

    // Restore success header state from localStorage
    function restoreSuccessHeaderState() {{
        const isMinimized = localStorage.getItem('binaapp_success_minimized') === 'true';
        if (isMinimized) {{
            const fullContent = document.getElementById('success-full-content');
            const miniContent = document.getElementById('success-minimized-content');
            const toggleIcon = document.getElementById('toggle-icon');

            if (fullContent && miniContent && toggleIcon) {{
                fullContent.style.display = 'none';
                fullContent.style.opacity = '0';
                miniContent.style.display = 'block';
                miniContent.style.opacity = '1';
                toggleIcon.textContent = '▲';
            }}
        }}
    }}

    // Close tracking view
    window.closeTrackingView = function() {{
        document.getElementById('tracking-view-overlay').style.display = 'none';
        if (trackingPollInterval) {{
            clearInterval(trackingPollInterval);
            trackingPollInterval = null;
        }}
        // Close WebSocket connection
        if (chatWebSocket) {{
            chatWebSocket.close();
            chatWebSocket = null;
        }}
        // Reset chat state
        chatConnected = false;
        chatMessages = [];
        currentConversationId = null;
        // Destroy map
        if (chatMap) {{
            chatMap.remove();
            chatMap = null;
            riderLocationMarker = null;
        }}
    }};

    // =====================================================
    // BINAAPP CHAT SYSTEM - WEBSOCKET & MESSAGING
    // =====================================================

    // Initialize chat connection
    function initializeChat() {{
        if (!currentConversationId || !customerId || !WEBSITE_ID) {{
            console.error('[BinaChat] ❌ Missing required IDs:', {{ currentConversationId, customerId, WEBSITE_ID }});
            return;
        }}

        console.log('[BinaChat] 🚀 Initializing chat...');

        // Show chat section
        const chatSection = document.getElementById('chat-section');
        if (chatSection) chatSection.style.display = 'block';

        // Show payment proof button if QR payment selected
        if (selectedPaymentMethod === 'qr') {{
            const paymentSection = document.getElementById('payment-proof-section');
            if (paymentSection) paymentSection.style.display = 'block';
        }}

        // Load existing messages first
        loadChatMessages();

        // Connect WebSocket
        connectChat();

        console.log('[BinaChat] ✅ Chat initialized');
    }}

    // Load chat messages from API
    async function loadChatMessages() {{
        try {{
            const response = await fetch(`${{API_URL}}/chat/conversations/${{currentConversationId}}`);
            if (!response.ok) throw new Error('Failed to load messages');

            const data = await response.json();
            chatMessages = data.messages || [];
            console.log('[BinaChat] ✅ Loaded', chatMessages.length, 'messages');
            renderChatMessages();
            scrollChatToBottom();
        }} catch (error) {{
            console.error('[BinaChat] ❌ Error loading messages:', error);
            addSystemMessage('Ralat memuatkan mesej. Sila refresh.');
        }}
    }}

    // Connect to WebSocket
    function connectChat() {{
        if (chatWebSocket && chatWebSocket.readyState === WebSocket.OPEN) {{
            console.log('[BinaChat] Already connected');
            return;
        }}

        const wsUrl = `${{WS_URL}}/chat/ws/${{currentConversationId}}/customer/${{customerId}}`;
        console.log('[BinaChat] Connecting to:', wsUrl);

        chatWebSocket = new WebSocket(wsUrl);

        chatWebSocket.onopen = () => {{
            console.log('[BinaChat] ✅ WebSocket connected');
            chatConnected = true;
            reconnectAttempts = 0;
            updateChatStatus(true);

            // Send ping every 30 seconds to keep connection alive
            setInterval(() => {{
                if (chatWebSocket && chatWebSocket.readyState === WebSocket.OPEN) {{
                    chatWebSocket.send(JSON.stringify({{ type: 'ping' }}));
                }}
            }}, 30000);
        }};

        chatWebSocket.onmessage = (event) => {{
            try {{
                const data = JSON.parse(event.data);
                handleChatMessage(data);
            }} catch (error) {{
                console.error('[BinaChat] ❌ Error parsing message:', error);
            }}
        }};

        chatWebSocket.onerror = (error) => {{
            console.error('[BinaChat] ❌ WebSocket error:', error);
            updateChatStatus(false);
        }};

        chatWebSocket.onclose = () => {{
            console.log('[BinaChat] 🔌 Disconnected');
            chatConnected = false;
            updateChatStatus(false);

            // Attempt to reconnect (max 5 attempts)
            if (reconnectAttempts < 5) {{
                reconnectAttempts++;
                console.log(`[BinaChat] 🔄 Reconnecting... attempt ${{reconnectAttempts}}`);
                setTimeout(connectChat, 3000 * reconnectAttempts);
            }}
        }};
    }}

    // Handle incoming WebSocket messages
    function handleChatMessage(data) {{
        switch (data.type) {{
            case 'new_message':
                chatMessages.push(data.message);
                renderChatMessages();
                scrollChatToBottom();

                // Mark as read if from owner/rider
                if (data.message.sender_type !== 'customer') {{
                    markMessagesAsRead();
                }}
                break;

            case 'typing':
                if (data.user_type !== 'customer') {{
                    showTypingIndicator(data.is_typing);
                }}
                break;

            case 'rider_location':
                updateRiderLocation(data.data);
                break;

            case 'rider_assigned':
                addSystemMessage(`🛵 Rider ${{data.rider_name}} telah ditugaskan untuk penghantaran anda.`);
                break;

            case 'pong':
                // Keep-alive response
                break;

            default:
                console.log('[BinaChat] Unknown message type:', data.type);
        }}
    }}

    // Send chat message
    window.sendChatMessage = function() {{
        const input = document.getElementById('chat-input');
        const message = input.value.trim();

        if (!message || !chatWebSocket || chatWebSocket.readyState !== WebSocket.OPEN) {{
            return;
        }}

        // Send via WebSocket
        chatWebSocket.send(JSON.stringify({{
            type: 'message',
            sender_name: customerName || 'Pelanggan',
            message_type: 'text',
            message_text: message
        }}));

        // Clear input
        input.value = '';
        input.style.height = '40px';
    }};

    // Handle Enter key press
    window.handleChatKeyPress = function(event) {{
        if (event.key === 'Enter' && !event.shiftKey) {{
            event.preventDefault();
            sendChatMessage();
        }}
    }};

    // Handle typing indicator
    window.handleTyping = function() {{
        if (!chatWebSocket || chatWebSocket.readyState !== WebSocket.OPEN) return;

        // Auto-resize textarea
        const input = document.getElementById('chat-input');
        input.style.height = '40px';
        input.style.height = Math.min(input.scrollHeight, 100) + 'px';

        // Send typing indicator
        if (chatTypingTimeout) clearTimeout(chatTypingTimeout);

        chatWebSocket.send(JSON.stringify({{
            type: 'typing',
            is_typing: true
        }}));

        chatTypingTimeout = setTimeout(() => {{
            chatWebSocket.send(JSON.stringify({{
                type: 'typing',
                is_typing: false
            }}));
        }}, 1000);
    }};

    // Render chat messages
    function renderChatMessages() {{
        const container = document.getElementById('chat-messages');
        if (!container) return;

        if (chatMessages.length === 0) {{
            container.innerHTML = '<div style="text-align:center;color:#6b7280;font-size:14px;padding:20px;"><p>Belum ada mesej. Mulakan perbualan!</p></div>';
            return;
        }}

        container.innerHTML = chatMessages.map(msg => {{
            const isCustomer = msg.sender_type === 'customer';
            const isSystem = msg.sender_type === 'system';
            // Normalize message text field (backend uses message_text, some APIs use content)
            const messageText = msg.message_text || msg.content || '';

            if (isSystem) {{
                return `
                    <div style="text-align:center;font-size:13px;color:#6b7280;padding:8px;background:#f9fafb;border-radius:8px;">
                        ${{escapeHtml(messageText)}}
                    </div>
                `;
            }}

            const alignment = isCustomer ? 'flex-end' : 'flex-start';
            const bgColor = isCustomer ? '#dbeafe' : '#f3f4f6';
            const textAlign = isCustomer ? 'right' : 'left';

            let contentHtml = '';
            if (msg.message_type === 'image' || msg.message_type === 'payment') {{
                contentHtml = `
                    <img src="${{msg.media_url}}" alt="Image" style="max-width:100%;border-radius:8px;margin-bottom:8px;cursor:pointer;" onclick="window.open('${{msg.media_url}}', '_blank')">
                    <p style="margin:0;font-size:13px;">${{escapeHtml(messageText)}}</p>
                `;
            }} else {{
                contentHtml = `<p style="margin:0;">${{escapeHtml(messageText)}}</p>`;
            }}

            const time = new Date(msg.created_at).toLocaleTimeString('ms-MY', {{ hour: '2-digit', minute: '2-digit' }});

            return `
                <div style="display:flex;justify-content:${{alignment}};align-items:flex-end;gap:8px;">
                    ${{!isCustomer ? '<div style="width:32px;height:32px;background:#e0e7ff;border-radius:50%;display:flex;align-items:center;justify-content:center;flex-shrink:0;font-size:16px;">👤</div>' : ''}}
                    <div style="max-width:70%;background:${{bgColor}};padding:10px 14px;border-radius:12px;text-align:${{textAlign}};">
                        ${{!isCustomer ? `<p style="margin:0 0 4px 0;font-size:12px;font-weight:600;color:#374151;">${{escapeHtml(msg.sender_name || 'Pemikedai')}}</p>` : ''}}
                        ${{contentHtml}}
                        <p style="margin:4px 0 0 0;font-size:11px;color:#6b7280;">${{time}}</p>
                    </div>
                    ${{isCustomer ? '<div style="width:32px;height:32px;background:#dbeafe;border-radius:50%;display:flex;align-items:center;justify-content:center;flex-shrink:0;font-size:16px;">👤</div>' : ''}}
                </div>
            `;
        }}).join('');
    }}

    // Scroll chat to bottom
    function scrollChatToBottom() {{
        const container = document.getElementById('chat-messages');
        if (container) {{
            container.scrollTop = container.scrollHeight;
        }}
    }}

    // Show typing indicator
    function showTypingIndicator(show) {{
        const indicator = document.getElementById('typing-indicator');
        if (indicator) {{
            indicator.style.display = show ? 'block' : 'none';
        }}
    }}

    // Update chat connection status
    function updateChatStatus(connected) {{
        const statusDot = document.getElementById('chat-status');
        if (statusDot) {{
            statusDot.style.background = connected ? '#22c55e' : '#ef4444';
        }}
    }}

    // Add system message
    function addSystemMessage(text) {{
        chatMessages.push({{
            id: 'sys_' + Date.now(),
            conversation_id: currentConversationId,
            sender_type: 'system',
            message_type: 'status',
            content: text,
            created_at: new Date().toISOString(),
            is_read: true
        }});
        renderChatMessages();
        scrollChatToBottom();
    }}

    // Mark messages as read
    async function markMessagesAsRead() {{
        try {{
            await fetch(`${{API_URL}}/chat/messages/mark-read`, {{
                method: 'POST',
                headers: {{ 'Content-Type': 'application/json' }},
                body: JSON.stringify({{
                    conversation_id: currentConversationId,
                    user_type: 'customer'
                }})
            }});
        }} catch (error) {{
            console.error('[BinaChat] ❌ Error marking messages as read:', error);
        }}
    }}

    // Image upload handling
    window.showImageUpload = function() {{
        document.getElementById('chat-image-input').click();
    }};

    window.handleImageUpload = async function(event) {{
        const file = event.target.files[0];
        if (!file) return;

        const formData = new FormData();
        formData.append('file', file);
        formData.append('conversation_id', currentConversationId);
        formData.append('sender_type', 'customer');
        formData.append('sender_id', customerId);
        formData.append('sender_name', customerName || 'Pelanggan');

        try {{
            addSystemMessage('📤 Menghantar gambar...');

            const response = await fetch(`${{API_URL}}/chat/messages/upload-image`, {{
                method: 'POST',
                body: formData
            }});

            if (!response.ok) throw new Error('Upload failed');

            addSystemMessage('✅ Gambar dihantar');

            // Clear input
            event.target.value = '';
        }} catch (error) {{
            console.error('[BinaChat] ❌ Image upload error:', error);
            addSystemMessage('❌ Gagal menghantar gambar');
        }}
    }};

    // Payment proof upload
    window.showPaymentUpload = function() {{
        document.getElementById('payment-proof-input').click();
    }};

    window.handlePaymentUpload = async function(event) {{
        const file = event.target.files[0];
        if (!file) return;

        const formData = new FormData();
        formData.append('file', file);
        formData.append('conversation_id', currentConversationId);
        formData.append('sender_id', customerId);
        formData.append('sender_name', customerName || 'Pelanggan');
        formData.append('order_id', currentOrderNumber);

        // Get total amount
        const subtotal = deliveryCart.reduce((sum, item) => sum + (item.price * item.qty), 0);
        const total = subtotal + deliveryFeeAmount;
        formData.append('amount', total);

        try {{
            addSystemMessage('📤 Menghantar bukti bayaran...');

            const response = await fetch(`${{API_URL}}/chat/messages/upload-payment`, {{
                method: 'POST',
                body: formData
            }});

            if (!response.ok) throw new Error('Upload failed');

            addSystemMessage('✅ Bukti bayaran dihantar. Menunggu pengesahan.');

            // Hide payment button after successful upload
            const paymentSection = document.getElementById('payment-proof-section');
            if (paymentSection) paymentSection.style.display = 'none';

            // Clear input
            event.target.value = '';
        }} catch (error) {{
            console.error('[BinaChat] ❌ Payment upload error:', error);
            addSystemMessage('❌ Gagal menghantar bukti bayaran');
        }}
    }};

    // Escape HTML for XSS protection
    function escapeHtml(text) {{
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }}

    // =====================================================
    // RIDER LOCATION TRACKING WITH LEAFLET MAP
    // =====================================================

    // Update rider location on map
    function updateRiderLocation(locationData) {{
        const {{ latitude, longitude, heading, speed, timestamp }} = locationData;

        // Initialize map if not exists
        if (!chatMap) {{
            initializeRiderMap(latitude, longitude);
        }}

        // Update marker position
        if (riderLocationMarker) {{
            riderLocationMarker.setLatLng([latitude, longitude]);

            // Rotate marker if heading available
            if (heading !== undefined) {{
                const icon = riderLocationMarker.getElement();
                if (icon) {{
                    icon.style.transform = `rotate(${{heading}}deg)`;
                }}
            }}
        }} else {{
            // Create new marker
            const icon = window.L.icon({{
                iconUrl: 'https://raw.githubusercontent.com/pointhi/leaflet-color-markers/master/img/marker-icon-2x-blue.png',
                shadowUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/images/marker-shadow.png',
                iconSize: [25, 41],
                iconAnchor: [12, 41],
                popupAnchor: [1, -34],
                shadowSize: [41, 41]
            }});

            riderLocationMarker = window.L.marker([latitude, longitude], {{ icon: icon }})
                .addTo(chatMap)
                .bindPopup('🛵 Lokasi Rider');
        }}

        // Center map on rider
        chatMap.setView([latitude, longitude], 15);

        // Show map container
        const mapContainer = document.getElementById('rider-map-container');
        if (mapContainer) mapContainer.style.display = 'block';

        // Update timestamp
        const updateTime = new Date(timestamp).toLocaleTimeString('ms-MY');
        const updateEl = document.getElementById('map-last-update');
        if (updateEl) updateEl.textContent = `Dikemaskini: ${{updateTime}}${{speed ? ` • ${{Math.round(speed)}} km/j` : ''}}`;

        console.log('[BinaChat] 🗺️ Rider location updated:', latitude, longitude);
    }}

    // Initialize Leaflet map
    function initializeRiderMap(lat, lng) {{
        const mapEl = document.getElementById('rider-map');
        if (!mapEl || !window.L) {{
            console.error('[BinaChat] ❌ Map element or Leaflet not available');
            return;
        }}

        chatMap = window.L.map('rider-map').setView([lat, lng], 15);

        window.L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
            attribution: '© OpenStreetMap contributors',
            maxZoom: 19
        }}).addTo(chatMap);

        console.log('[BinaChat] 🗺️ Map initialized');
    }}

    // Toggle map size
    window.toggleMapSize = function() {{
        const mapEl = document.getElementById('rider-map');
        const btn = event.target;

        if (mapEl.style.height === '250px') {{
            mapEl.style.height = '400px';
            btn.textContent = 'Collapse';
        }} else {{
            mapEl.style.height = '250px';
            btn.textContent = 'Expand';
        }}

        // Invalidate map size after transition
        setTimeout(() => {{
            if (chatMap) chatMap.invalidateSize();
        }}, 300);
    }};

    // =====================================================
    // INITIALIZATION
    // =====================================================

    document.addEventListener('DOMContentLoaded', function() {{
        renderDeliveryZones();
        renderDeliveryMenu();
        renderPaymentOptions();
        console.log('🛵 BinaApp Delivery System loaded (Backend-Connected)');
        console.log('📡 API URL:', API_URL);
        console.log('🏪 Website ID:', WEBSITE_ID);
        console.log('📦 Menu items:', deliveryMenuData.length, ', Zones:', deliveryZonesData.length);
        console.log('💳 Payment: COD=' + PAYMENT_COD_ENABLED + ', QR=' + PAYMENT_QR_ENABLED);
    }});
}})();
</script>'''
        script = _theme_widget_fragment(script)

        if "</body>" in html:
            html = insert_before_body(html, script)
        else:
            html += script

        logger.info("✅ Delivery system injected successfully")
        return html

    def inject_delivery_widget(
        self,
        html: str,
        website_id: str,
        whatsapp_number: str,
        primary_color: str = WIDGET_FALLBACK_PRIMARY_DARK,
        business_type: str = None,
        description: str = "",
        language: str = "ms",
        theme_tokens: Optional[Dict[str, str]] = None,
    ) -> str:
        """
        Inject BinaApp Delivery Widget
        Shows floating button for ordering based on business type.

        If `theme_tokens` is provided and contains a primary colour, it
        overrides the explicit `primary_color` argument — the AI-chosen
        site palette wins over the caller's default so the floating
        button blends into the design. The widget JS reads
        `data-primary-color` to skin its CTA.

        Args:
            html: Website HTML
            website_id: Website UUID
            whatsapp_number: WhatsApp number for orders
            primary_color: Fallback brand colour
            business_type: Type of business
            description: Business description for auto-detection
            language: "ms" or "en"
            theme_tokens: Extracted theme tokens (primary/accent/surface)

        Returns:
            HTML with delivery widget injected
        """
        # Theme inheritance: prefer the AI's palette; without one the caller
        # default (neutral dark) applies so the button never ships template
        # orange on a site with a different palette.
        tokens = theme_tokens or {}
        primary_color = tokens.get("primary", primary_color) or primary_color
        # Skip if delivery widget already present (avoid duplicate buttons)
        if "delivery-widget.js" in html or "binaapp-widget" in html:
            return html

        # Auto-detect business type if not provided
        if not business_type:
            business_type = detect_business_type(description)

        # Get dynamic button label
        button_label = get_delivery_button_label(business_type, language)
        
        # Clean WhatsApp number
        whatsapp_clean = re.sub(r'[^\d+]', '', whatsapp_number)
        if not whatsapp_clean.startswith('+'):
            if whatsapp_clean.startswith('60'):
                whatsapp_clean = '+' + whatsapp_clean
            elif whatsapp_clean.startswith('0'):
                whatsapp_clean = '+6' + whatsapp_clean
            else:
                whatsapp_clean = '+60' + whatsapp_clean

        # Inject actual widget script with data-website-id attribute
        # The widget will auto-initialize from these data attributes
        delivery_button = f'''
<!-- BinaApp Delivery Widget Script -->
<script src="https://binaapp-backend.onrender.com/static/widgets/delivery-widget.js"
        data-website-id="{website_id}"
        data-api-url="https://binaapp-backend.onrender.com/api/v1"
        data-primary-color="{primary_color}"
        data-business-type="{business_type or 'food'}"
        data-language="{language}"></script>'''

        # Inject before </body>
        if "</body>" in html:
            html = insert_before_body(html, delivery_button)
        else:
            # Fallback: append to end
            html += delivery_button

        logger.info(f"✅ Delivery button link injected for website {website_id}")
        return html

    def inject_chat_widget(
        self,
        html: str,
        website_id: str,
        api_url: str = "https://binaapp-backend.onrender.com",
        theme_tokens: Optional[Dict[str, str]] = None,
    ) -> str:
        """
        Inject BinaApp Chat Widget for customer-owner communication
        Shows floating chat button on restaurant websites.

        `theme_tokens` is passed through to the widget as a CSS variable
        on document.documentElement (via inline style) so the widget JS
        can pick it up. We avoid passing it as a data-attribute because
        chat-widget.js predates this contract and a missing dataset key
        falls back to the brand blue, which is the desired default.

        Args:
            html: Website HTML
            website_id: Website UUID
            api_url: Backend API URL
            theme_tokens: Extracted theme tokens (primary/accent/surface)

        Returns:
            HTML with chat widget injected
        """
        # Skip if a chat entry point is already present — either the external
        # chat-widget.js script tag ("widgets/chat-widget.js" is the src
        # path; a bare "chat-widget.js" match would false-positive on the
        # inline ordering system's stacking comment) or the inline chat
        # button baked in by inject_ordering_system. The page must only ever
        # get ONE floating chat button.
        if "widgets/chat-widget.js" in html or "binaapp-inline-chat-btn" in html:
            logger.info(f"⏭️ Skipping chat widget injection - chat entry point already present for website {website_id}")
            return html

        tokens = theme_tokens or {}
        primary = tokens.get("primary")
        # When we have a theme primary, expose it as --binaapp-chat-primary
        # so future chat-widget.js revs can inherit it without a redeploy.
        theme_var_block = (
            f'<style>:root {{ --binaapp-chat-primary: {primary}; }}</style>'
            if primary
            else ''
        )

        # Chat widget script tag
        chat_widget = f'''
<!-- BinaApp Chat Widget - Customer to Owner Chat -->
{theme_var_block}
<script src="{api_url}/static/widgets/chat-widget.js"
        data-website-id="{website_id}"
        data-api-url="{api_url}"></script>'''

        # Inject before </body>
        if "</body>" in html:
            html = insert_before_body(html, chat_widget)
        else:
            html += chat_widget

        logger.info(f"✅ Chat widget injected for website {website_id}")
        return html


    def inject_integrations(
        self,
        html: str,
        features: List[str],
        user_data: Dict
    ) -> str:
        """
        Inject all requested integrations into HTML
        """
        logger.info(f"Injecting integrations: {features}")

        # Pull theme tokens once — they're shared across all widget calls
        # below so widgets inherit the AI-chosen palette.
        theme_tokens = user_data.get("theme_tokens") or {}

        # Threaded into slot-aware injectors so per-website slot emission
        # rates can be aggregated from logs. Optional — None values are
        # rendered as "-" in the log line.
        website_id_for_log = user_data.get("website_id")
        generation_count_for_log = user_data.get("generation_count")

        # Check if delivery widget is enabled (mutually exclusive with legacy delivery UI)
        # Widget is enabled when: website_id exists AND delivery features are requested
        delivery_widget_enabled = bool(
            user_data.get("website_id") and
            ("delivery_system" in features or user_data.get("delivery"))
        )

        # WhatsApp
        if "whatsapp" in features and user_data.get("phone"):
            html = self.inject_whatsapp_button(
                html,
                user_data["phone"],
                user_data.get("whatsapp_message"),
                theme_tokens=theme_tokens,
                language=user_data.get("language"),
                business_type=user_data.get("business_type"),
            )

        # Google Maps
        if "maps" in features and user_data.get("address"):
            html = self.inject_google_maps(
                html,
                user_data["address"],
                theme_tokens=theme_tokens,
                website_id=website_id_for_log,
                generation_count=generation_count_for_log,
                business_name=user_data.get("business_name") or user_data.get("name"),
                language=user_data.get("language"),
            )

        # Shopping Cart
        if "cart" in features:
            html = self.inject_shopping_cart(html)

        # Legacy Delivery Section - SKIP if widget is enabled
        if user_data.get("delivery") and user_data.get("phone") and not delivery_widget_enabled:
            logger.info("Injecting legacy delivery section")
            html = self.inject_delivery_section(
                html,
                user_data["delivery"],
                user_data["phone"]
            )

        # Contact Form
        if "contact" in features:
            html = self.inject_contact_form(
                html,
                user_data.get("email", ""),
                theme_tokens=theme_tokens,
                website_id=website_id_for_log,
                generation_count=generation_count_for_log,
                language=user_data.get("language"),
            )

        # QR Code - Inject BEFORE delivery system so it ends up inside page-home div
        # SKIP if widget is enabled (widget has its own flow)
        if user_data.get("url") and not delivery_widget_enabled:
            html = self.inject_qr_code(html, user_data["url"], language=user_data.get("language"))

        # Delivery System handling
        if "delivery_system" in features or user_data.get("delivery"):
            website_id = user_data.get("website_id", "")
            whatsapp = user_data.get("phone") or ""
            primary_color = user_data.get("primary_color", WIDGET_FALLBACK_PRIMARY_DARK)
            menu_items = user_data.get("menu_items", [])
            delivery_zones = user_data.get("delivery_zones", [])
            payment_data = user_data.get("payment", {})

            # DECISION: Use inline ordering system when menu_items exist (full featured)
            # Use external delivery page only when no menu_items (fallback)
            use_inline_system = len(menu_items) > 0 or user_data.get("use_inline_delivery", False)

            if use_inline_system:
                # INLINE ORDERING SYSTEM - Full featured with backend API integration
                logger.info(f"Injecting inline ordering system with backend API - {len(menu_items)} menu items, {len(delivery_zones)} zones")

                if not delivery_zones and (user_data.get("delivery") or user_data.get("fulfillment")):
                    delivery_data = user_data.get("delivery", {})
                    fulfillment_data = user_data.get("fulfillment", {})

                    # Get fee from either source
                    fee_value = delivery_data.get("fee") or fulfillment_data.get("delivery_fee") or "5"
                    if isinstance(fee_value, str):
                        fee_value = float(fee_value.replace("RM", "").replace(",", "").strip()) if fee_value.strip() else 5.0
                    else:
                        fee_value = float(fee_value) if fee_value else 5.0

                    # Get zone name from either source - FIXED: Check fulfillment_data too
                    area_from_delivery = (delivery_data.get("area") or "").strip()
                    area_from_fulfillment = (fulfillment_data.get("delivery_area") or "").strip()
                    zone_name = area_from_delivery if area_from_delivery else (area_from_fulfillment if area_from_fulfillment else "Kawasan Delivery")

                    default_zone = {
                        "id": "default",
                        "zone_name": zone_name,
                        "delivery_fee": fee_value,
                        "estimated_time": delivery_data.get("hours") or fulfillment_data.get("hours") or "30-45 min",
                        "is_active": True
                    }
                    delivery_zones = [default_zone]
                    logger.info(f"Created fallback delivery zone: {zone_name} - RM{fee_value}")

                # Get business type for proper categories
                business_type = user_data.get("business_type", "")
                description = user_data.get("description", user_data.get("business_name", ""))

                # Generate a website_id if not available (for backend order creation)
                ordering_website_id = website_id if website_id else ""

                html = self.inject_ordering_system(
                    html,
                    menu_items,
                    delivery_zones,
                    {
                        "name": user_data.get("business_name", "Our Business"),
                        "phone": user_data.get("phone") or "",
                        "payment": payment_data  # Pass payment data for QR support
                    },
                    business_type=business_type,
                    description=description,
                    website_id=ordering_website_id,
                    api_url="https://binaapp-backend.onrender.com/api/v1",
                    theme_tokens=theme_tokens,
                )
            elif website_id:
                # EXTERNAL DELIVERY PAGE - Fallback when no menu_items but website_id exists
                logger.info(f"Injecting external delivery page button for website {website_id}")
                html = self.inject_delivery_widget(
                    html,
                    website_id,
                    whatsapp,
                    primary_color,
                    theme_tokens=theme_tokens,
                )
            else:
                logger.warning("Delivery system requested but no menu_items and no website_id - skipping")

        # Dead-control sweep. Runs LAST, after every widget is in place, so a
        # "WhatsApp Kami" button is judged against the wa.me link the injector
        # just added rather than removed a step too early. Removes social
        # icons the merchant ticked but never gave a URL for, re-points
        # WhatsApp-labelled buttons that scroll to a section instead, and
        # unwraps anchors pointing at ids the document never defines.
        try:
            from app.services.link_guard import (
                remove_empty_floating_slots,
                strip_dead_links,
            )

            html, link_report = strip_dead_links(html)
            if link_report.changed:
                logger.info(f"🔗 Dead links swept: {link_report.summary()}")
                for label in link_report.removed:
                    logger.info(f"   ✂️ removed control with no destination: {label!r}")

            # Slots the model left for widgets that position themselves.
            # Runs after injection so a slot that WAS filled is never touched.
            html, empty_slots = remove_empty_floating_slots(html)
            if empty_slots:
                logger.info(f"🧹 Removed empty floating slot(s): {empty_slots}")
        except Exception as link_err:
            logger.warning(f"⚠️ Dead-link sweep skipped: {link_err}")

        # Final layout safety pass - defensive CSS that survives AOS failures,
        # broken contact-section HTML from AI truncation, and mixed-image menu grids.
        html = self.apply_layout_safety_guard(html)

        return html

    # CSS block applied to every generated/served website. Inline so it survives
    # any external CSS that fails to load. Fixes three classes of bug that the
    # AI-generated HTML keeps producing:
    #   (a) data-aos elements that stay opacity:0 forever when AOS JS fails,
    #   (b) heroes with min-h-screen + items-end + no <img> = huge blank top,
    #   (c) menu cards with empty <img> placeholders rendering at uneven heights.
    LAYOUT_SAFETY_CSS = """
<!-- BinaApp Layout Safety Guard -->
<style id="binaapp-layout-safety">
/* (a0) Fixed-navbar offset for anchor navigation. The generated header is
   position:fixed, so in-page anchors (#menu, #hubungi, #home) would otherwise
   scroll their target up UNDER the navbar. scroll-padding-top reserves the
   navbar's height at the top of every scroll landing. Applies to all sites. */
html { scroll-padding-top: 5.5rem; }

/* (a) AOS fallback: content must NEVER stay permanently invisible — not when
   aos.js fails to load, and not when AOS initialises but its scroll pipeline
   stalls (slow connections compute element offsets before images settle, so
   nothing past the first paint ever gets .aos-animate; the page arms
   `aos-initialized` immediately after AOS.init, which used to hide every
   [data-aos] element with an important opacity:0 forever).

   Design: no important declarations anywhere in this block — a keyframe
   animation can never override an important author declaration, and the
   2.5s rescue below is the safety net for the stalled case. The tripled
   [data-aos] attribute selector gives (0,3,1) specificity, beating
   aos.css's hide rules in both
   2.x ([data-aos^=fade][data-aos^=fade], (0,2,0)) and 3.x
   (html:not(.no-js) [data-aos^=fade], (0,2,1)) without importance. */
html [data-aos][data-aos][data-aos] { opacity: 1; transform: none; }
html.aos-initialized [data-aos][data-aos][data-aos].aos-init:not(.aos-animate) {
  opacity: 0;
  transition-property: opacity, transform;
  transition-duration: 600ms;
  transition-timing-function: ease-out;
  /* Rescue: if AOS never delivers .aos-animate (stalled observer/scroll
     handler), force the element visible after 2.5s anyway. */
  animation: binaapp-aos-rescue 0.6s ease-out 2.5s forwards;
}
html.aos-initialized [data-aos][data-aos][data-aos].aos-init.aos-animate {
  opacity: 1;
  transform: none;
  animation: none;
}
@keyframes binaapp-aos-rescue {
  to { opacity: 1; transform: none; }
}

/* (b1) Bound non-hero section heights so AI-emitted min-h-screen / 100vh on content
   sections doesn't push everything off-screen.
   The hero is exempt three ways: by id; by being the FIRST section in its
   parent (the generator's editorial heroes carry no id at all — goki, ikan —
   and this rule was collapsing a full-bleed h-screen hero to the height of
   its two lines of text); and by carrying the hero-video marker, which
   names the hero outright. */
section:not([id="home"]):not([id="hero"]):not([id="laman-utama"]):not([id="page-order"]):not([data-binaapp-hero-video]):not(:first-of-type) {
  min-height: auto;
}
section:not([id="home"]):not([id="hero"]):not([id="laman-utama"]):not([id="page-order"]):not([data-binaapp-hero-video]):not(:first-of-type).h-screen,
section:not([id="home"]):not([id="hero"]):not([id="laman-utama"]):not([id="page-order"]):not([data-binaapp-hero-video]):not(:first-of-type).min-h-screen {
  height: auto !important;
  min-height: auto !important;
}

/* (b2) Hero with no image: AI emits min-h-screen + items-end thinking there'll be
   a hero photo behind it, but when no image is supplied the section is 100vh of
   blank space with content stuck at the bottom. Cap it and re-centre content.
   :has() guards mean this only kicks in when there's truly no <img> AND no
   inline background-image style on the hero or its descendants. */
section[id="home"]:not([data-binaapp-hero-video]):not(:has(img)):not(:has([style*="background-image"])),
section[id="hero"]:not([data-binaapp-hero-video]):not(:has(img)):not(:has([style*="background-image"])),
section[id="laman-utama"]:not([data-binaapp-hero-video]):not(:has(img)):not(:has([style*="background-image"])) {
  /* A video hero is exempt EXPLICITLY. It used to be exempt by accident: the
     injected layer carries an inline poster background-image, which stopped
     the :has() test matching — the right outcome (a video hero deserves its
     full height, and the patcher sets the floor itself) reached by a side
     effect that would silently flip on any other :has(img) guard. */
  min-height: 60vh !important;
  height: auto !important;
  align-items: center !important;
  /* The hero starts at y=0 behind the position:fixed header. With the section
     capped to 60vh + centred content, the H1 collides with the navbar. Reserve
     the navbar height at the top. Only fires on the no-image branch (the
     :has() guards above) — image heroes keep their photo flush to the top. */
  padding-top: 6rem !important;
}

/* (c) Menu grid: equal-height cards. When AI mixes image-and-no-image items the
   empty placeholder divs collapse and cards become uneven; flex columns plus
   stretched rows keep them aligned. */
section[id="menu"] .grid,
section[id*="menu"] .grid {
  align-items: stretch;
  grid-auto-rows: 1fr;
}
section[id="menu"] .grid > div,
section[id*="menu"] .grid > div {
  display: flex;
  flex-direction: column;
  height: 100%;
}
/* Fixed-height image area with placeholder background for cards without an <img>.
   :has() falls back gracefully where unsupported - the explicit empty selector
   covers Safari < 15.4 and older Chrome too. */
section[id="menu"] .grid > div > div:first-child,
section[id*="menu"] .grid > div > div:first-child {
  min-height: 200px;
  flex-shrink: 0;
}
section[id="menu"] .grid > div > div.overflow-hidden:first-child:empty,
section[id*="menu"] .grid > div > div.overflow-hidden:first-child:not(:has(img)),
section[id*="menu"] .grid > div > div.overflow-hidden:first-child:has(img[src=""]) {
  background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%);
  position: relative;
}
section[id="menu"] .grid > div > div.overflow-hidden:first-child:empty::after,
section[id*="menu"] .grid > div > div.overflow-hidden:first-child:not(:has(img))::after {
  content: "\\1F37D"; /* 🍽 - works without Font Awesome */
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 3rem;
  color: rgba(255,255,255,0.85);
}

/* (d) Non-menu image slots the AI left empty. The generator only ever supplies
   HERO + GALLERY image URLs — the "Tentang Kami"/About photo container gets
   none, so the model emits an empty box (e.g. <div class="... aspect-[4/3]
   bg-gray-100"></div>) which renders as a bare grey rectangle. Menu cards are
   covered by rule (c); this catches empty photo containers OUTSIDE the menu.
   Guards: the box must look like a media holder (an aspect-ratio class, or a
   plain gray placeholder with no children), contain no image/icon/media/text,
   and carry no gradient class or inline background-image of its own — so we
   never repaint a real content panel. :has() unsupported → selector is dropped
   and the box simply keeps its original background (graceful no-op). */
section:not([id="menu"]):not([id*="menu"]) [class*="aspect-"]:not(:has(img)):not(:has(picture)):not(:has(svg)):not(:has(i)):not(:has(video)):not(:has(iframe)):not([class*="gradient"]):not([style*="background-image"]),
section:not([id="menu"]):not([id*="menu"]) .bg-gray-100:not(:has(*)):not([class*="gradient"]):not([style*="background-image"]) {
  position: relative;
  min-height: 200px;
  background-image: linear-gradient(135deg, #eef2f7 0%, #d7dee8 100%);
  overflow: hidden;
}
section:not([id="menu"]):not([id*="menu"]) [class*="aspect-"]:not(:has(img)):not(:has(picture)):not(:has(svg)):not(:has(i)):not(:has(video)):not(:has(iframe)):not([class*="gradient"]):not([style*="background-image"])::after,
section:not([id="menu"]):not([id*="menu"]) .bg-gray-100:not(:has(*)):not([class*="gradient"]):not([style*="background-image"])::after {
  content: "\\1F5BC"; /* 🖼 framed picture — works without Font Awesome */
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 2.75rem;
  opacity: 0.4;
}

/* (e) Hero fallback hardening. When the image safety guard strips a banned
   stock URL (e.g. images.unsplash.com) out of an inline background-image it
   leaves `background-image: url()` behind, so the hero renders as a blank block
   — rule (b2) can't catch it because the emptied style still matches
   [style*="background-image"]. Repaint any emptied-URL background with a neutral
   gradient so a stripped image never shows as a bare empty container. */
[style*="background-image: url()"],
[style*="background-image:url()"],
[style*="background-image: url('')"],
[style*="background-image:url('')"],
[style*='background-image: url("")'],
[style*='background-image:url("")'] {
  background-image: linear-gradient(135deg, #64748b 0%, #334155 100%) !important;
  background-color: #475569 !important;
}

/* (f) Hero mini-stats / numbers rows: long Malay labels ("Berpatutan",
   "Shah Alam") overflow their column and collide with neighbours because
   grid items default to min-width:auto — a long unbreakable word refuses to
   shrink below its own width. Force grid cells in the hero/header to shrink
   (min-width:0) and let words wrap (overflow-wrap inherits to the labels).
   Harmless for grids without long words — nothing changes visually. */
section[id="home"] .grid > *,
header .grid > * {
  min-width: 0;
}
section[id="home"] .grid,
header .grid {
  overflow-wrap: break-word;
}

/* (b cont.) Floating WhatsApp button must always be fixed bottom-right, never
   absorbed into the content flow even when the AI HTML it landed next to has
   unclosed tags. */
#whatsapp-button {
  position: fixed !important;
  bottom: 20px !important;
  right: 20px !important;
  z-index: 999 !important;
}
/* Inline contact WhatsApp icon: ensure the brand mark uses WhatsApp green so a
   primary-tinted container doesn't look like a broken orange circle. */
.fa-whatsapp, .fab.fa-whatsapp, .fa-brands.fa-whatsapp { color: #25D366; }

/* (g) Centred text stays centred. The generated stylesheet caps measure with
   `p { max-width: 65ch }` and no auto margins, so a centred paragraph (the
   contact phone, the copyright line, the QR label) sat flush-left inside its
   centred parent. Centre the box, not just the text. */
.text-center p, p.text-center, [class*="text-center"] > p,
.text-center li, [class*="text-center"] > li { margin-left: auto; margin-right: auto; }

/* (h) Footer text follows the footer. The generic `p { color: … }` rule in
   the page stylesheet outranks the colour the footer inherits, which is how
   a #5C3A2A copyright line landed on a #1A0F0A footer (unreadable). An
   element rule here restores inheritance; a utility class on the element
   (`text-white/70`) still wins by specificity, as it should. The runtime
   nav-contrast guard below covers the footer as well. */
footer p, footer li, footer dd, footer dt, footer small, footer address { color: inherit; }

/* (i) Menu grid orphans: a lone card on the last row of a 3-up grid is
   centred instead of stranded under the first column. Two-orphan rows are
   left to the grid; the deterministic menu block uses a centred flex-wrap. */
@media (min-width: 768px) {
  section[id*="menu"] .grid[class~="md:grid-cols-3"] > :last-child:nth-child(3n+1) { grid-column: 2 / 3; }
}
@media (min-width: 1024px) {
  section[id*="menu"] .grid[class~="lg:grid-cols-3"] > :last-child:nth-child(3n+1) { grid-column: 2 / 3; }
}
</style>
"""

    # Runtime contrast guard for the navigation bar. Served with the layout
    # guard on every page, so it reaches already-published sites too.
    #
    # WHY: the colour-mode repaint (and the model itself) sets the nav's text
    # from the page palette, but a nav background written as a literal
    # (`.nav-blur{background:rgba(43,30,26,0.9)}`) is not a palette token and
    # stays dark on a light page — jojokitchen shipped #1C1917 links on a
    # dark-brown bar: 1.3:1, invisible. No static pass can see a background
    # the page sets in its own stylesheet; the browser can. This reads each
    # nav text's COMPUTED colour against the first opaque background above
    # it and repaints only what fails 3:1 (WCAG AA for UI text). A control
    # that paints its own surface (the green WhatsApp pill) is a designed
    # unit and is left alone, label included. A nav that paints no
    # background at all (transparent over the hero) is not judged.
    NAV_CONTRAST_GUARD_JS = r"""
<!-- BinaApp Nav Contrast Guard -->
<script id="binaapp-nav-contrast">
(function(){
  var MIN=3,LIGHT='#FFFFFF',DARK='#1C1917',ATTR='data-binaapp-contrast';
  function parse(c){var m=/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+))?\s*\)/.exec(c||'');if(!m)return null;return{r:+m[1],g:+m[2],b:+m[3],a:m[4]===undefined?1:parseFloat(m[4])};}
  function ch(v){v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);}
  function lum(c){return 0.2126*ch(c.r)+0.7152*ch(c.g)+0.0722*ch(c.b);}
  function ratio(a,b){var x=lum(a),y=lum(b);if(x<y){var t=x;x=y;y=t;}return(x+0.05)/(y+0.05);}
  function own(el){var c=parse(getComputedStyle(el).backgroundColor);return c&&c.a>=0.5?c:null;}
  function backdrop(el){for(var e=el;e;e=e.parentElement){var c=own(e);if(c)return c;if(e===document.body)break;}return null;}
  function hasText(el){for(var n=el.firstChild;n;n=n.nextSibling){if(n.nodeType===3&&n.nodeValue.trim())return true;}return(el.tagName==='A'||el.tagName==='BUTTON')&&!!el.querySelector('i,svg')&&!el.textContent.trim();}
  function fix(root){
    var rootBg=backdrop(root);if(!rootBg)return;
    var nodes=root.querySelectorAll('a,button,span,p,li,h1,h2,h3,h4,h5,h6,strong,em,small,label,div');
    for(var i=0;i<nodes.length;i++){
      var el=nodes[i];if(!hasText(el))continue;
      var bg=null,control=false;
      for(var e=el;e&&e!==root.parentElement;e=e.parentElement){var c=own(e);if(c){control=(e.tagName==='A'||e.tagName==='BUTTON');bg=c;break;}}
      if(control)continue;
      if(!bg)bg=rootBg;
      var color=parse(getComputedStyle(el).color);
      if(!color||color.a<0.5)continue;
      if(ratio(color,bg)>=MIN)continue;
      el.style.setProperty('color',lum(bg)<0.5?LIGHT:DARK,'important');
      el.setAttribute(ATTR,'fixed');
    }
  }
  function run(){try{var roots=document.querySelectorAll('header,body>nav,footer');for(var i=0;i<roots.length;i++)fix(roots[i]);}catch(e){}}
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',run);else run();
  window.addEventListener('load',run);
  setTimeout(run,1500);
})();
</script>
"""

    def apply_layout_safety_guard(self, html: str) -> str:
        """
        Inject the layout safety CSS (and the nav contrast script) into <head>.

        Idempotent AND self-upgrading: if an older copy of the guard is already
        baked into the HTML (e.g. injected at generation time and stored), the
        old <style> block is stripped and replaced with the current CSS rather
        than skipped. This is what lets CSS fixes reach ALREADY-published sites
        on the next serve without a republish. Re-running with identical CSS is
        a no-op (strip + re-inject the same block), so middleware + generator
        can still both call this safely.

        Fixes the recurring layout bugs after the new AI design rolled out:
        whitespace from broken AOS, broken WhatsApp button placement, uneven
        menu cards, and empty About/hero image containers. See LAYOUT_SAFETY_CSS.
        """
        if not html:
            return html

        # Remove any previously-injected guard block (any version) so CSS
        # updates always propagate. Matches the LAYOUT_SAFETY_CSS shape:
        # an optional leading comment followed by the marked <style> element.
        html = re.sub(
            r'\s*(?:<!-- BinaApp Layout Safety Guard -->\s*)?'
            r'<style id="binaapp-layout-safety">.*?</style>',
            '',
            html,
            flags=re.DOTALL,
        )
        html = re.sub(
            r'\s*(?:<!-- BinaApp Nav Contrast Guard -->\s*)?'
            r'<script id="binaapp-nav-contrast">.*?</script>',
            '',
            html,
            flags=re.DOTALL,
        )

        css = self.LAYOUT_SAFETY_CSS + self.NAV_CONTRAST_GUARD_JS

        if "</head>" in html:
            return html.replace("</head>", css + "\n</head>", 1)
        if "<head>" in html:
            return html.replace("<head>", "<head>\n" + css, 1)
        # No <head> - prepend so it still applies as <style> in <body>.
        return css + html

    def apply_image_safety_guard(
        self,
        html: str,
        image_choice: str,
        user_images: List[str] = None
    ) -> str:
        """
        SAFETY GUARD: Remove unwanted images from HTML

        STRICT RULES:
        - image_choice == 'none' → Remove ALL images from HTML
        - image_choice == 'upload' → Keep only user-uploaded images
        - image_choice == 'ai' → Keep all images (AI was explicitly requested)

        This is the LAST LINE OF DEFENSE before returning HTML to user.

        Args:
            html: The HTML content
            image_choice: User's explicit choice ('none', 'upload', 'ai')
            user_images: List of user-uploaded image URLs

        Returns:
            HTML with unwanted images removed
        """
        if not html:
            return html

        user_images = user_images or []

        # ALWAYS remove banned stock image domains (security measure)
        banned_domains = [
            'images.unsplash.com',
            'www.pexels.com',
            'stock.adobe.com',
            'placeholder.com',
            'via.placeholder.com',
            'picsum.photos',
            'dummyimage.com',
            'placehold.it',
            'placeimg.com'
        ]

        for domain in banned_domains:
            # Remove img tags from banned domains
            html = re.sub(
                rf'<img[^>]*src=["\']https?://{re.escape(domain)}[^"\']*["\'][^>]*/*>',
                '',
                html,
                flags=re.IGNORECASE
            )
            # Remove URLs from banned domains in any attributes
            html = re.sub(
                rf'https?://{re.escape(domain)}[^"\')\s]*',
                '',
                html,
                flags=re.IGNORECASE
            )

        # Blanking a URL inside url(...) above leaves `background-image: url()`,
        # which renders as an empty block. LAYOUT_SAFETY_CSS rule (e) exists
        # only to repaint that — a guard patching a defect we create ourselves.
        # Fix it at the source instead, so the CSS rule becomes dead weight and
        # can be retired once telemetry confirms it no longer fires.
        html = _repaint_emptied_background_urls(html)

        if image_choice == 'ai':
            # User explicitly wanted AI images - keep everything (except banned stock images already removed above)
            logger.info("🖼️ SAFETY GUARD: image_choice='ai' - keeping AI images (stock images removed)")
            return html

        if image_choice == 'none':
            # User wants NO images - remove all img tags and background-images
            logger.info("🚫 SAFETY GUARD: image_choice='none' - removing ALL images")

            # Remove <img> tags completely
            img_pattern = r'<img[^>]*src=["\'][^"\']*["\'][^>]*/?>'
            html = re.sub(img_pattern, '', html, flags=re.IGNORECASE)

            # Remove background-image styles
            bg_pattern = r'background-image\s*:\s*url\([^)]*\)\s*;?'
            html = re.sub(bg_pattern, 'background: linear-gradient(135deg, #7c3aed 0%, #3b82f6 100%)', html, flags=re.IGNORECASE)

            # Remove style attributes with background-image
            style_bg_pattern = r'style=["\']([^"\']*?)background-image:[^;]*;?([^"\']*?)["\']'
            html = re.sub(
                style_bg_pattern,
                r'style="\1\2"',
                html,
                flags=re.IGNORECASE
            )

            # Remove src attributes that might have images
            src_pattern = r'src=["\']https?://[^"\']*\.(jpg|jpeg|png|gif|webp|svg)["\']'
            html = re.sub(src_pattern, 'src=""', html, flags=re.IGNORECASE)

            # Remove cloudinary URLs (AI generated images)
            html = re.sub(r'https?://res\.cloudinary\.com/[^"\')\s]*', '', html, flags=re.IGNORECASE)

            logger.info("✅ SAFETY GUARD: All images removed from HTML")
            return html

        if image_choice == 'upload':
            # User wants only THEIR images - this is handled upstream
            # But as a safety net, we log a warning if we detect non-user images
            if user_images:
                user_image_domains = set()
                for img_url in user_images:
                    if img_url:
                        # Extract domain from URL
                        import urllib.parse
                        parsed = urllib.parse.urlparse(img_url)
                        user_image_domains.add(parsed.netloc)

                # Check for images from known AI/stock domains
                ai_domains = ['stability.ai', 'replicate.com', 'cloudinary.com', 'unsplash.com']
                for domain in ai_domains:
                    if domain in html and domain not in str(user_image_domains):
                        logger.warning(f"⚠️ SAFETY GUARD: Detected potential AI image from {domain} when user wanted uploads only")

            logger.info("📷 SAFETY GUARD: image_choice='upload' - using user images only")
            return html

        # Unknown image_choice - log warning and return as-is
        logger.warning(f"⚠️ SAFETY GUARD: Unknown image_choice='{image_choice}' - no changes made")
        return html


# Create singleton instance
template_service = TemplateService()
