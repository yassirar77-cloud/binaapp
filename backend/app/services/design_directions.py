"""
Direction library — the seed catalogue of design directions a site can take.

A *direction* is a complete, opinionated starting point: a palette family, a
type pairing, a hero treatment and ONE signature device, plus the merchant
verticals and picker styles it serves. The design-plan step (Pass 1, see
``design_plan.py``) picks the closest direction for the food, audience and
place described in the brief, adapts the colours to the merchant's own photos
and writes the plan the HTML pass (Pass 2) must then execute.

Why a library instead of "let the model design freely": with no anchor every
generation converged on the same look — cream background, serif display, one
gold/terracotta accent, an italic word in every headline, an ALL-CAPS eyebrow
above every heading, identical rounded cards, fade-up on every section. A
catalogue of visibly different starting points plus a rolling "do not repeat
the last three directions in this category" rule is what keeps two mamak
sites from looking like the same template with a new colour.

House rules encoded here:

* **Bright by default.** Malaysian F&B sites are bright, appetising, warm and
  welcoming unless the merchant chose *Gelap* or the brief asks for a dark or
  night concept. Only ``theme == "dark"`` directions are dark, and the picker
  decides which theme family is even eligible.
* **Merchant picks are law.** ``styles`` tags map straight onto the create
  page's *Gaya design* picker (doodle / elegant / minimal / playful / bold /
  classic). A picked style restricts the candidate set to directions carrying
  that tag; *Auto* leaves the whole (theme-eligible) library open.
* **Every style × theme has at least two directions** so a pick can always
  rotate away from the previous site's direction (tested).
* **Non-F&B verticals get their own directions and section sets** — a salon
  never gets a "Menu" section.

Everything here is pure data + pure functions (no network, no I/O).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# ============================================================================
# TYPOGRAPHY — the curated allowlist (§4)
#
# Deliberately small. Every family here ships latin-ext so Bahasa Malaysia
# diacritics render, every one is a Google Fonts family the css2 API serves
# at the weights listed (a wrong weight 400s the whole stylesheet), and the
# display list is chosen so any two of them look different from each other.
# ============================================================================

#: role -> font -> {class, weights}. ``class`` drives the pairing rule: two
#: sans faces of the SAME class ("grotesk" + "grotesk") read as one font that
#: does not quite match, so they are never paired; serif + grotesk, grotesk +
#: humanist, rounded + humanist all read as deliberate.
DISPLAY_FONTS: Dict[str, Dict[str, str]] = {
    "Fraunces": {"class": "serif", "weights": "400;500;600;700;900"},
    "Playfair Display": {"class": "serif", "weights": "400;500;600;700;800"},
    "Instrument Serif": {"class": "serif", "weights": "400"},
    "Bricolage Grotesque": {"class": "grotesk", "weights": "400;500;600;700;800"},
    "Syne": {"class": "grotesk", "weights": "400;500;600;700;800"},
    "Unbounded": {"class": "grotesk", "weights": "400;500;600;700;800;900"},
    "Archivo Black": {"class": "grotesk", "weights": "400"},
    "Familjen Grotesk": {"class": "grotesk", "weights": "400;500;600;700"},
    "Rubik": {"class": "rounded", "weights": "400;500;600;700;800;900"},
    "Outfit": {"class": "rounded", "weights": "400;500;600;700;800;900"},
    # The two doodle / cartoon faces — the only way that style is allowed to
    # land. Emoji are never a substitute for a rounded display face.
    "Fredoka": {"class": "rounded", "weights": "400;500;600;700"},
    "Baloo 2": {"class": "rounded", "weights": "400;500;600;700;800"},
    # The studio looks (see ``Direction.look``). Condensed faces carry the
    # poster-scale uppercase headlines; the three serifs are the light,
    # high-contrast display serifs; the two grotesks are the quiet
    # sentence-case display faces.
    "Oswald": {"class": "condensed", "weights": "400;500;600;700"},
    "Barlow Condensed": {"class": "condensed", "weights": "500;600;700;800"},
    "Anton": {"class": "condensed", "weights": "400"},
    "Cormorant Garamond": {"class": "serif", "weights": "400;500;600;700"},
    "Newsreader": {"class": "serif", "weights": "300;400;500;600"},
    "Bodoni Moda": {"class": "serif", "weights": "400;500;600;700"},
    "Space Grotesk": {"class": "grotesk", "weights": "400;500;600;700"},
    "Geist": {"class": "grotesk", "weights": "400;500;600;700"},
}

BODY_FONTS: Dict[str, Dict[str, str]] = {
    "DM Sans": {"class": "grotesk", "weights": "400;500;600;700"},
    "Inter": {"class": "grotesk", "weights": "400;500;600;700"},
    "Manrope": {"class": "grotesk", "weights": "400;500;600;700"},
    "IBM Plex Sans": {"class": "grotesk", "weights": "400;500;600;700"},
    "Source Sans 3": {"class": "humanist", "weights": "400;500;600;700"},
    "Nunito": {"class": "rounded", "weights": "400;500;600;700"},
    "Hanken Grotesk": {"class": "grotesk", "weights": "400;500;600;700"},
    "Geist": {"class": "grotesk", "weights": "400;500;600;700"},
    "Figtree": {"class": "humanist", "weights": "400;500;600;700"},
}

#: The small label face of the ``console`` and ``index`` looks (section
#: numbers, meta rows). Never a display or body face, so it is not in the
#: allowlist a plan chooses from.
LABEL_FONTS: Dict[str, Dict[str, str]] = {
    "JetBrains Mono": {"class": "mono", "weights": "400;500"},
}

ALLOWED_FONTS: Dict[str, Dict[str, str]] = {**DISPLAY_FONTS, **BODY_FONTS}

#: CSS fallback stack per class — what shows while (or if) the webfont never arrives.
#: No family name inside these is quoted, and that is deliberate. The stack
#: is handed to the model as a string and the model writes it into a
#: single-quoted JavaScript string in `tailwind.config`; an inner `'Segoe
#: UI'` closed that string early and the whole config became a SyntaxError
#: (mkl, 2026-09-16 — `tailwind.config` never applied, so `primary`,
#: `secondary`, `accent` and `surface` were never registered and the page
#: only looked right because the model also wrote literal hex classes).
#: A multi-word family name is legal CSS unquoted, so nothing here needs a
#: quote and neither quote character can break the file it lands in.
FONT_FALLBACKS_FOR: Dict[str, str] = {
    "serif": "Georgia, Times New Roman, serif",
    "grotesk": "system-ui, -apple-system, Segoe UI, sans-serif",
    "humanist": "system-ui, -apple-system, Segoe UI, sans-serif",
    "rounded": "Trebuchet MS, system-ui, sans-serif",
    "condensed": "Arial Narrow, Roboto Condensed, Impact, system-ui, sans-serif",
}
_FONT_LOOKUP = {name.lower(): name for name in ALLOWED_FONTS}

#: Modular type scales the plan may name. Anything else is snapped to the
#: nearest one so the CSS the page ships is always a real ratio.
TYPE_SCALES: Dict[str, float] = {
    "1.2 minor third": 1.2,
    "1.25 major third": 1.25,
    "1.333 perfect fourth": 1.333,
    "1.414 augmented fourth": 1.414,
    "1.5 perfect fifth": 1.5,
    "1.618 golden ratio": 1.618,
}


def resolve_allowed_font(name: Optional[str], role: str = "any") -> Optional[str]:
    """Map a model-supplied font name onto the allowlist (case/quote/plus
    tolerant). ``role`` narrows to display or body families."""
    if not name or not isinstance(name, str):
        return None
    cleaned = name.strip().strip("'\"").replace("+", " ")
    cleaned = cleaned.split(",")[0].strip().strip("'\"")
    cleaned = re.sub(r"\s+", " ", cleaned)
    canonical = _FONT_LOOKUP.get(cleaned.lower())
    if canonical is None:
        return None
    if role == "display" and canonical not in DISPLAY_FONTS:
        return None
    if role == "body" and canonical not in BODY_FONTS:
        return None
    return canonical


def font_class(name: str) -> str:
    return ALLOWED_FONTS.get(name, {}).get("class", "grotesk")


def is_valid_pairing(display: str, body: str) -> bool:
    """One family, or two clearly distinct families. Two sans of the same
    class (grotesk + grotesk) are the "two similar sans" the rules forbid."""
    if display == body:
        return True
    return font_class(display) != font_class(body)


def nearest_type_scale(value) -> str:
    """Snap a free-text scale ("1.25", "major third", "1.3") to a known one."""
    if isinstance(value, str):
        text = value.strip().lower()
        for label in TYPE_SCALES:
            if text == label or text in label or label.split(" ", 1)[1] in text:
                return label
        m = re.search(r"\d+(?:\.\d+)?", text)
        value = float(m.group(0)) if m else None
    try:
        ratio = float(value) if value is not None else None
    except (TypeError, ValueError):
        ratio = None
    if ratio is None:
        return "1.25 major third"
    return min(TYPE_SCALES, key=lambda label: abs(TYPE_SCALES[label] - ratio))


# ============================================================================
# DIRECTIONS
# ============================================================================

HERO_TREATMENTS = ("photo-full-bleed", "photo-split", "typographic", "pattern", "menu-first")

#: The picker's wire values (schemas.py design_style) and their labels.
STYLE_TAGS = ("doodle", "elegant", "minimal", "playful", "bold", "classic", "studio")
STYLE_LABELS_MS = {
    "doodle": "Doodle Kartun",
    "elegant": "Mewah",
    "minimal": "Minimalis",
    "playful": "Ceria",
    "bold": "Berani",
    "classic": "Klasik",
    "studio": "Studio Premium",
}

#: The studio looks: thirty-seven complete page dressings (navigation, type scale,
#: hero composition, section furniture, motion) the composer renders on top
#: of the same sections. A direction names the one it is drawn for.
#:   grand   – poster-scale condensed capitals, floating pill navigation,
#:             full-colour bands, a word band under the hero
#:   atelier – display serif, arched photographs, a turning seal, ornaments
#:   lab     – calm sentence-case display, soft colour wash, hairline panels
#:   console – label face, ruled grid, bracketed section numbers, sharp corners
#:   index   – oversized grotesk, numbered sections, a wordmark band, no chrome
#:   resort  – centred thin tracked capitals, a hairline inside every photograph
#:   gazette – a newspaper sheet: double rules, a ticker, columns, a drop cap
#:   sprint  – slanted capitals, a hazard stripe, slanted buttons
#:   block   – the page as coloured tiles, a turning sticker
#:   quiet   – small type, wide margins, text links, nothing crossing the page
#:   raw     – ink boxes, a ticker in ink, nothing softened
#:   dial    – round photographs inside a ring of minute marks
#:   plate   – mounted photographs, headings in the margin, a dated line
#:   cinema  – a letterboxed picture, a perforated strip, credits
#:   atlas   – contour lines, a dotted route from stop to stop
#:   pulse   – a ruler, a playhead, a dot field, a turning ring
#:   window  – every section a window with a title bar
#: and twenty drawn in depth (``sections/studio_depth.py``):
#:   orbit   – a small round world, a tilted orbit, a moon going round
#:   frost   – cut corners, a frosted pane floating over the picture
#:   fluid   – the picture in a slow-moving blob, outlines at other depths
#:   expand  – the picture lies back and rises as the page is scrolled
#:   iso     – the picture as the top tile of a stack seen from above
#:   stage   – the picture turning on a round podium under a light
#:   hud     – a cut-cornered frame, scan lines, floating brackets
#:   relic   – stepped battlements, fluted columns, carved capitals
#:   cosmos  – three layers of stars, a planet's edge
#:   dune    – the picture as a sun going down behind layered ridges
#:   saga    – a pointed arch inside deeper arches, mist on the ground
#:   thread  – stitched swatches, a thread running down the page
#:   aura    – the picture afloat over a turning glow, rings of sound
#:   gloss   – a capsule under glass, glossy beads at three depths
#:   beam    – a floor grid running to the horizon, beams of light
#:   wall    – the picture framed and hung on a wall, a floor under it
#:   echo    – letters and a picture with a side that swings with the pointer
#:   prism   – a gradient-edged card that tilts, a sheen crossing it
#:   slab    – the picture as a standing slab with a side, a ruled grid
#:   tier    – the picture on a flight of steps, centred capitals
LOOKS = (
    "grand", "atelier", "lab", "console", "index", "resort", "gazette", "sprint", "block", "quiet", "raw",
    "dial", "plate", "cinema", "atlas", "pulse", "window",
    "orbit", "frost", "fluid", "expand", "iso",
    "stage", "hud", "relic", "cosmos", "dune",
    "saga", "thread", "aura", "gloss", "beam",
    "wall", "echo", "prism", "slab", "tier",
)

THEMES = ("bright", "dark")

#: Verticals as persisted on websites.business_type.
VERTICALS = ("food", "bakery", "clothing", "salon", "services", "general")


@dataclass(frozen=True)
class Direction:
    key: str
    name: str
    feel: str
    audience: str
    verticals: Tuple[str, ...]
    styles: Tuple[str, ...]
    theme: str  # "bright" | "dark"
    palette: Dict[str, str]  # bg, surface, text, muted, accent, accent_2
    type: Dict[str, object]  # display, body, scale, display_weight
    hero_treatment: str
    signature_element: str
    layout_notes: str
    motion: str
    avoid: Tuple[str, ...]
    keywords: Tuple[str, ...] = ()
    #: Cream + serif + gold is the default everything converges on. It is
    #: only allowed when a direction (or the plan's own justification)
    #: explicitly reaches for it.
    cream_allowed: bool = False
    #: Category-specific dish/service image cue used when images are generated.
    image_cue: str = ""
    #: The studio look this direction is drawn for (one of ``LOOKS``), or
    #: empty for the house dressings (soft / outline / editorial), which
    #: follow the merchant's style chip.
    look: str = ""

    def as_dict(self) -> Dict:
        return {
            "key": self.key,
            "name": self.name,
            "feel": self.feel,
            "audience": self.audience,
            "verticals": list(self.verticals),
            "styles": list(self.styles),
            "theme": self.theme,
            "palette": dict(self.palette),
            "type": dict(self.type),
            "hero_treatment": self.hero_treatment,
            "signature_element": self.signature_element,
            "layout_notes": self.layout_notes,
            "motion": self.motion,
            "avoid": list(self.avoid),
            "cream_allowed": self.cream_allowed,
            "look": self.look,
        }


_DEFAULT_AVOID = (
    "italic or recoloured word inside a headline",
    "ALL-CAPS tracked eyebrow label above every heading",
    "identical rounded cards with the same grey shadow on every section",
    "fade-up on every section",
    "arrow glyphs appended to button text",
    "middle-dot meta strings (A · B · C)",
)


def _d(**kw) -> Direction:
    kw.setdefault("avoid", _DEFAULT_AVOID)
    return Direction(**kw)


DIRECTIONS: Tuple[Direction, ...] = (
    # ------------------------------------------------------------------ F&B bright
    _d(
        key="warung_cerah",
        name="Warung Cerah",
        feel="bright, loud, friendly",
        audience="mamak, nasi kandar, warung, kopitiam — walk-in crowds who order fast",
        verticals=("food",),
        styles=("playful", "bold"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#FFF4D6", "text": "#1F1A17", "muted": "#5C5148", "accent": "#E8541E", "accent_2": "#F5B400"},
        type={"display": "Archivo Black", "body": "Source Sans 3", "scale": "1.333 perfect fourth", "display_weight": 400},
        hero_treatment="menu-first",
        signature_element="a saturated full-width colour band (turmeric yellow, not cream) that carries the menu highlights right under the name, with a hand-drawn wavy SVG divider top and bottom",
        layout_notes="left-aligned, tight 12-column grid, menu tiles with big RM prices, story as a plain two-column band with no card, contact as one strip",
        motion="the price tiles in the hero band slide in from the left once on load; nothing else moves",
        keywords=("mamak", "nasi kandar", "warung", "kopitiam", "gerai", "kedai makan", "tomyam", "roti canai", "teh tarik", "nasi campur", "restoran"),
        image_cue="close-up plated Malaysian dishes on a stainless steel counter, daylight",
    ),
    _d(
        key="pasar_pagi",
        name="Pasar Pagi",
        feel="fresh, morning light",
        audience="breakfast places, roti canai and nasi lemak stalls, morning kuih",
        verticals=("food", "bakery"),
        styles=("playful", "minimal"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F3F7F2", "text": "#17201B", "muted": "#4F5B54", "accent": "#D7262D", "accent_2": "#2E7D4F"},
        type={"display": "Bricolage Grotesque", "body": "Source Sans 3", "scale": "1.25 major third", "display_weight": 800},
        hero_treatment="photo-split",
        signature_element="oversized prices set in the display face next to each dish name, sized like a market chalkboard",
        layout_notes="white page, one strong warm colour used for prices and the order button only, split hero with the photo on the right, menu as a two-column list with hairline rules instead of cards",
        motion="the hero photo fades in and the headline settles up 8px on load; nothing else",
        keywords=("sarapan", "breakfast", "nasi lemak", "roti canai", "kuih", "pagi", "morning", "bubur", "lontong"),
        image_cue="nasi lemak and kuih on banana leaf in bright morning light",
    ),
    _d(
        key="kedai_kek",
        name="Kedai Kek",
        feel="soft, playful",
        audience="bakeries, dessert shops, cafés selling cakes and pastries",
        verticals=("bakery", "food"),
        styles=("doodle", "playful"),
        theme="bright",
        palette={"bg": "#FFF6F1", "surface": "#FFFFFF", "text": "#3B2A2A", "muted": "#7A6363", "accent": "#E4658A", "accent_2": "#6BB8A8"},
        type={"display": "Fredoka", "body": "Source Sans 3", "scale": "1.25 major third", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="a rounded product grid with generous whitespace where each tile sits on a soft pastel blob shape (SVG), never a hard-cornered card",
        layout_notes="pastel page, rounded display face, product grid 3-up desktop / 2-up mobile with 32px gutters, story as photo + text with no box",
        motion="the pastel blobs behind the hero photo drift 6px once on load; nothing else",
        keywords=("kek", "cake", "bakery", "bakeri", "roti", "pastri", "pastry", "dessert", "pencuci mulut", "cupcake", "brownies", "cookies", "biskut"),
        image_cue="cakes and pastries on a pale marble counter, soft window light",
    ),
    _d(
        key="kopi_moden",
        name="Kopi Moden",
        feel="calm, editorial-light",
        audience="specialty coffee, minimalist cafés, brunch spots",
        verticals=("food",),
        styles=("minimal",),
        theme="bright",
        palette={"bg": "#FAFAF8", "surface": "#F1EFEA", "text": "#1B1B19", "muted": "#5F5E58", "accent": "#5B7B63", "accent_2": "#B5654A"},
        type={"display": "Fraunces", "body": "Manrope", "scale": "1.333 perfect fourth", "display_weight": 500},
        hero_treatment="typographic",
        signature_element="a very large typographic hero — the shop name and one line about the coffee set at display size on an almost empty page, the photo arriving only in the second screen",
        layout_notes="near-white, one muted accent, wide margins (max-width 1100px), no cards anywhere: menu is a ruled list, story is two columns of text, location is a single line",
        motion="the hero headline's lines rise into place one after another on load; nothing else",
        keywords=("kopi", "coffee", "cafe", "café", "kafe", "espresso", "latte", "brunch", "specialty", "roaster"),
        image_cue="flat white and pour-over on a light wooden table, soft daylight",
    ),
    _d(
        key="dapur_keluarga",
        name="Dapur Keluarga",
        feel="warm, trustworthy",
        audience="family restaurants, catering, kenduri and home-cooked meals",
        verticals=("food",),
        styles=("classic",),
        theme="bright",
        palette={"bg": "#F7F1E6", "surface": "#FFFFFF", "text": "#2B2119", "muted": "#6A5A4E", "accent": "#9A3B2E", "accent_2": "#4F7A4A"},
        type={"display": "Fraunces", "body": "Source Sans 3", "scale": "1.25 major third", "display_weight": 600},
        hero_treatment="photo-full-bleed",
        signature_element="a photo-led story band: one wide kitchen or family photo with two short paragraphs beside it, set on the page background with no frame",
        layout_notes="cream is allowed here on purpose; humanist sans body; menu as equal tiles with photos; the story band and contact strip are open layouts with no cards",
        motion="the hero photo scales from 1.04 to 1 over 1.2s on load; nothing else",
        keywords=("keluarga", "family", "katering", "catering", "kenduri", "masakan kampung", "masakan rumah", "home cooked", "restoran keluarga"),
        cream_allowed=True,
        image_cue="a spread of home-cooked Malay dishes on a family table, warm daylight",
    ),
    _d(
        key="laut_api",
        name="Laut & Api",
        feel="bold, elemental",
        audience="seafood restaurants, ikan bakar, BBQ and grill houses",
        verticals=("food",),
        styles=("bold",),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#EDF3F6", "text": "#15232B", "muted": "#4C5C66", "accent": "#F25C1F", "accent_2": "#14506B"},
        type={"display": "Unbounded", "body": "Source Sans 3", "scale": "1.414 augmented fourth", "display_weight": 700},
        hero_treatment="photo-full-bleed",
        signature_element="one deep-sea blue texture band (SVG wave or grain) that cuts across the page between menu and story, with the flame-orange accent used only for prices and the order button",
        layout_notes="full-bleed hero with a solid bottom-left panel for the name, menu as a tight 3-up grid of photo tiles, story as text on the blue band in white, contact as one strip",
        motion="the hero photo fades in and the headline panel slides up once on load; nothing else",
        keywords=("seafood", "makanan laut", "ikan bakar", "bbq", "grill", "bakar", "udang", "ketam", "sotong", "steamboat"),
        image_cue="grilled fish and prawns over charcoal, close-up, bright daylight",
    ),
    _d(
        key="halal_street",
        name="Halal Street",
        feel="punchy, youthful",
        audience="burger stalls, western street food, food trucks",
        verticals=("food",),
        styles=("bold", "doodle"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#FFF8E1", "text": "#121212", "muted": "#4A4A4A", "accent": "#FF3D00", "accent_2": "#FFC400"},
        type={"display": "Archivo Black", "body": "Rubik", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="menu-first",
        signature_element="rotated sticker badges (SVG, -6deg) carrying the real prices and the signature item name, poster-style, on the hero and the menu",
        layout_notes="high-contrast poster type, tight 8px grid with 16px gutters, menu as a dense 2-up grid, story as one bold pull-paragraph, contact strip in the accent colour",
        motion="the sticker badges pop in with a 200ms scale on load; nothing else",
        keywords=("burger", "street food", "food truck", "western", "hotdog", "chicken chop", "fries", "wrap", "kebab", "nachos"),
        image_cue="a stacked burger and fries on kraft paper, hard daylight, bold shadows",
    ),
    _d(
        key="coret_ceria",
        name="Coret Ceria",
        feel="hand-drawn, cheerful",
        audience="any shop that asked for the doodle / cartoon look",
        verticals=("food", "bakery", "general", "clothing"),
        styles=("doodle",),
        theme="bright",
        palette={"bg": "#FFFCF2", "surface": "#FFFFFF", "text": "#2B2B2B", "muted": "#6B6B6B", "accent": "#2F6BFF", "accent_2": "#FF6FA5"},
        type={"display": "Baloo 2", "body": "Source Sans 3", "scale": "1.25 major third", "display_weight": 700},
        hero_treatment="pattern",
        signature_element="hand-drawn inline SVG accents — scribbled underlines under the headline, a squiggle divider between sections, doodle stars and steam lines beside the menu tiles — drawn in the accent colour, never emoji",
        layout_notes="rounded display face at large sizes, tiles with a 2px hand-drawn (slightly wobbly path) border instead of shadows, story as speech-bubble-shaped panel, generous 40px section spacing",
        motion="the scribbled underline under the hero headline draws itself once on load (stroke-dashoffset); nothing else",
        keywords=("doodle", "kartun", "cartoon", "lukisan", "comel", "cute"),
        image_cue="flat cartoon illustration of the dishes, thick outlines, cheerful colours",
    ),
    _d(
        key="mewah_cerah",
        name="Mewah Cerah",
        feel="bright, refined",
        audience="patisseries, tea rooms, hotel-style dining, boutiques that asked for luxury without a dark page",
        verticals=("food", "bakery", "salon", "general"),
        styles=("elegant",),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F6F1E9", "text": "#1E1E1E", "muted": "#5B5B5B", "accent": "#1F4D3A", "accent_2": "#B99B62"},
        type={"display": "Playfair Display", "body": "Manrope", "scale": "1.333 perfect fourth", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="a single thin gold rule (1px, accent_2) used once as the divider under the hero headline — the only gold on the page; everything else is white space and deep green",
        layout_notes="white page with a champagne surface for the menu block only, serif display at generous size, menu as an aligned price list with dotted leaders, story as two columns with wide margins",
        motion="the hero photo fades in over 900ms on load; nothing else",
        keywords=("mewah", "luxury", "premium", "eksklusif", "fine", "butik", "high tea", "tea room", "patisserie", "bridal", "pengantin", "makeup"),
        image_cue="an elegant plated dish on white porcelain, soft directional daylight",
    ),
    # ------------------------------------------------------------------ F&B dark
    _d(
        key="malam_bandar",
        name="Malam Bandar",
        feel="dark, dramatic",
        audience="steakhouses, western fine dining, lounges and night concepts",
        verticals=("food",),
        styles=("elegant", "classic"),
        theme="dark",
        palette={"bg": "#1B1F2A", "surface": "#242938", "text": "#F3EEE6", "muted": "#B7B0A4", "accent": "#C9A24D", "accent_2": "#8B2F2F"},
        type={"display": "Playfair Display", "body": "Manrope", "scale": "1.333 perfect fourth", "display_weight": 500},
        hero_treatment="photo-full-bleed",
        signature_element="a deep ink-navy page (not #111) with the gold accent used only three times: the price of the signature dish, the reservation button, and one hairline under the headline",
        layout_notes="full-bleed hero with a dark gradient scrim, serif display, menu as a two-column list with prices right-aligned, story as a photo beside text on the surface colour, contact strip with the address in large type",
        motion="the hero photo scales from 1.05 to 1 over 1.5s on load; nothing else",
        keywords=("steak", "steakhouse", "fine dining", "lounge", "wine", "cocktail", "night", "malam", "grill house", "bistro"),
        image_cue="a seared steak on a dark plate, low warm light, dramatic shadow",
    ),
    _d(
        key="api_malam",
        name="Api Malam",
        feel="bold, smoky",
        audience="night BBQ, ikan bakar at night, satay and grill stalls that asked for a dark page",
        verticals=("food",),
        styles=("bold",),
        theme="dark",
        palette={"bg": "#1F2326", "surface": "#2A2F33", "text": "#F4F1EC", "muted": "#B3B8BC", "accent": "#FF6A2B", "accent_2": "#F5C453"},
        type={"display": "Unbounded", "body": "Source Sans 3", "scale": "1.414 augmented fourth", "display_weight": 700},
        hero_treatment="photo-full-bleed",
        signature_element="an ember texture band (SVG grain, charcoal to flame gradient) behind the menu highlights, with the flame accent on prices only",
        layout_notes="charcoal page, poster-scale display type, menu as a tight 3-up photo grid, story as one wide paragraph in large type, contact strip in flame accent with dark text",
        motion="the hero headline slides up and the ember band fades in once on load; nothing else",
        keywords=("bbq", "bakar", "satay", "grill", "smoke", "asap", "arang", "night market", "pasar malam"),
        image_cue="satay and grilled seafood over glowing charcoal at night",
    ),
    _d(
        key="kopi_malam",
        name="Kopi Malam",
        feel="quiet, warm-dark",
        audience="night cafés, dessert bars, listening bars, late-night kopi",
        verticals=("food", "bakery"),
        styles=("minimal",),
        theme="dark",
        palette={"bg": "#2B211C", "surface": "#352A24", "text": "#F2E9E1", "muted": "#C3B5A9", "accent": "#D9A066", "accent_2": "#7C9A8A"},
        type={"display": "Instrument Serif", "body": "DM Sans", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="typographic",
        signature_element="a typographic hero on deep espresso brown — the name at display size and one line beneath, with the single photo arriving only in the second screen; no cards anywhere",
        layout_notes="wide margins, ruled lists for the menu, two-column story text, location as a single large line; the accent appears only on prices and the order link",
        motion="the hero lines fade up one after another on load; nothing else",
        keywords=("kopi", "coffee", "cafe", "kafe", "dessert bar", "malam", "night", "listening bar", "late night"),
        image_cue="a latte and a slice of cake on a dark wooden table, warm lamp light",
    ),
    _d(
        key="pesta_neon",
        name="Pesta Neon",
        feel="electric, playful",
        audience="dessert bars, bubble tea, pasar malam stalls and youth concepts that asked for a dark page",
        verticals=("food", "bakery", "general"),
        styles=("playful", "bold", "doodle"),
        theme="dark",
        palette={"bg": "#1E1240", "surface": "#2A1B57", "text": "#FBF8FF", "muted": "#C9BFE6", "accent": "#C6FF3D", "accent_2": "#FF4FA3"},
        type={"display": "Syne", "body": "Nunito", "scale": "1.414 augmented fourth", "display_weight": 800},
        hero_treatment="pattern",
        signature_element="neon sticker badges (SVG, rotated) carrying the real prices, and a dotted-grid pattern behind the hero in the surface colour",
        layout_notes="deep violet page, dense 2-up menu grid, story as a bold pull-paragraph, contact strip in the lime accent with dark text",
        motion="the sticker badges pop in with a 200ms scale on load; nothing else",
        keywords=("bubble tea", "boba", "dessert", "pasar malam", "neon", "youth", "trend", "viral", "tiktok"),
        image_cue="colourful desserts and drinks on a dark table under neon light",
    ),
    _d(
        key="doodle_malam",
        name="Doodle Malam",
        feel="chalkboard, hand-drawn",
        audience="any shop that asked for the doodle look AND a dark page",
        verticals=("food", "bakery", "general", "clothing"),
        styles=("doodle",),
        theme="dark",
        palette={"bg": "#1E2A26", "surface": "#27352F", "text": "#FBF7EE", "muted": "#C7C1B3", "accent": "#FFD447", "accent_2": "#7FD3C0"},
        type={"display": "Baloo 2", "body": "Source Sans 3", "scale": "1.25 major third", "display_weight": 700},
        hero_treatment="pattern",
        signature_element="chalk-style hand-drawn inline SVG accents (wobbly underlines, squiggle dividers, doodle stars) in chalk yellow on a slate-green chalkboard page — never emoji",
        layout_notes="rounded display face, tiles with a 2px wobbly chalk border and no shadow, story panel shaped like a speech bubble, 40px section spacing",
        motion="the chalk underline under the hero headline draws itself once on load; nothing else",
        keywords=("doodle", "kartun", "cartoon", "chalk", "kapur", "papan hitam"),
        image_cue="flat cartoon illustration of the dishes on a chalkboard, thick outlines",
    ),
    _d(
        key="warisan_malam",
        name="Warisan Malam",
        feel="heritage, dark-warm",
        audience="heritage restaurants and kenduri caterers that asked for a dark page",
        verticals=("food", "general"),
        styles=("classic",),
        theme="dark",
        palette={"bg": "#2C1E16", "surface": "#382920", "text": "#F5EBDD", "muted": "#C9B8A6", "accent": "#C8944B", "accent_2": "#6E8B5B"},
        type={"display": "Playfair Display", "body": "Source Sans 3", "scale": "1.25 major third", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="framed photographs — each story and menu photo sits inside a thin brass (accent) frame with an inner cream mat, like a family portrait wall",
        layout_notes="deep teak page, serif display, menu as framed photo tiles 3-up, story as framed photo beside two paragraphs, contact strip with a brass rule",
        motion="the hero photo frame fades in and the headline settles on load; nothing else",
        keywords=("warisan", "heritage", "tradisi", "traditional", "kenduri", "lama", "turun temurun"),
        cream_allowed=True,
        image_cue="a heritage Malay feast on brass trays, low warm light",
    ),
    # ------------------------------------------------------------------ Non-F&B bright
    _d(
        key="butik_runway",
        name="Butik Runway",
        feel="editorial, image-led",
        audience="boutiques, baju kurung, hijab, streetwear — the product photos do the work",
        verticals=("clothing",),
        styles=("elegant", "minimal"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F4F4F2", "text": "#111111", "muted": "#6E6E6E", "accent": "#111111", "accent_2": "#9C8A6E"},
        type={"display": "Instrument Serif", "body": "Inter", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="a large lookbook grid — the collection as full-height photo tiles with the item name and price set small beneath, in a 2/3 + 1/3 asymmetric rhythm",
        layout_notes="almost no colour: black text, white page, one warm neutral for size notes; wide serif display at one huge size; collection grid, then a plain 'Saiz & Penghantaran' two-column text block, then 'Cara Order' as three numbered lines",
        motion="the hero image fades in over 900ms on load; nothing else",
        keywords=("butik", "boutique", "baju", "kurung", "hijab", "tudung", "fesyen", "fashion", "streetwear", "pakaian", "apparel"),
        image_cue="a model in the garment against a plain studio backdrop, soft daylight",
    ),
    _d(
        key="salon_lembut",
        name="Salon Lembut",
        feel="soft, premium-calm",
        audience="hair salons, beauty, spa and nail studios",
        verticals=("salon",),
        styles=("elegant", "playful"),
        theme="bright",
        palette={"bg": "#FAF7F4", "surface": "#FFFFFF", "text": "#2A2523", "muted": "#6E6562", "accent": "#B8687A", "accent_2": "#8FA88F"},
        type={"display": "Fraunces", "body": "Manrope", "scale": "1.25 major third", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="a booking button that stays fixed at the bottom of the phone screen (and in the nav on desktop) in the blush accent, plus a services & prices list with dotted leaders",
        layout_notes="pale neutral page, one blush accent and one sage for hover, split hero with the salon photo, 'Servis & Harga' as a ruled price list, 'Tempah' as a calm booking band, 'Galeri kerja' only when work photos exist",
        motion="the hero photo fades in and the booking button rises once on load; nothing else",
        keywords=("salon", "rambut", "hair", "spa", "kecantikan", "beauty", "kuku", "nail", "facial", "makeup", "bridal"),
        image_cue="a bright salon interior with an empty styling chair, soft daylight",
    ),
    _d(
        key="barber_tegas",
        name="Barber Tegas",
        feel="bold, monochrome",
        audience="barbershops and men's grooming",
        verticals=("salon",),
        styles=("bold", "classic"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F2F2F2", "text": "#0F0F0F", "muted": "#555555", "accent": "#C8102E", "accent_2": "#0F0F0F"},
        type={"display": "Archivo Black", "body": "Source Sans 3", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="menu-first",
        signature_element="the price list IS the hero: cut / shave / kids in condensed display type with the real prices, on white with one red rule",
        layout_notes="black and white plus one red, price list first, then a photo band of the shop, then a booking/WhatsApp strip; no cards at all",
        motion="the price rows slide in from the left one after another on load; nothing else",
        keywords=("barber", "barbershop", "gunting", "rambut lelaki", "grooming", "shave", "fade"),
        image_cue="a barber chair and tools in a clean shop, hard daylight, monochrome feel",
    ),
    _d(
        key="bengkel_yakin",
        name="Bengkel Yakin",
        feel="trustworthy, direct",
        audience="workshops, plumbing, aircond, repair and home services",
        verticals=("services",),
        styles=("bold", "minimal"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#EEF3FA", "text": "#12233A", "muted": "#4A5A70", "accent": "#0B4F9C", "accent_2": "#F58220"},
        type={"display": "Rubik", "body": "Rubik", "scale": "1.25 major third", "display_weight": 800},
        hero_treatment="typographic",
        signature_element="phone number and WhatsApp button above the fold in the hero, set as large as the headline, with a service checklist (real SVG ticks) beside them",
        layout_notes="high contrast blue/orange, single family at two weights, 'Perkhidmatan' as a checklist grid, 'Kawasan liputan' as a plain list of areas, 'Hubungi' phone-first; testimonials only if supplied",
        motion="the phone button pulses once on load; nothing else",
        keywords=("bengkel", "workshop", "paip", "plumbing", "aircond", "air cond", "elektrik", "repair", "baiki", "servis", "renovation", "kontraktor", "pembersihan", "cleaning"),
        image_cue="a technician's tools laid out on a clean bench, bright daylight",
    ),
    _d(
        key="studio_fokus",
        name="Studio Fokus",
        feel="quiet, portfolio",
        audience="photographers, designers, freelancers and studios",
        verticals=("services", "general"),
        styles=("minimal",),
        theme="bright",
        palette={"bg": "#FCFCFB", "surface": "#F3F3F1", "text": "#161616", "muted": "#6B6B6B", "accent": "#161616", "accent_2": "#B5B5B0"},
        type={"display": "Familjen Grotesk", "body": "Familjen Grotesk", "scale": "1.333 perfect fourth", "display_weight": 600},
        hero_treatment="typographic",
        signature_element="a masonry portfolio grid (CSS columns) of the work photos with almost no UI chrome — no borders, no shadows, no labels beyond a small caption",
        layout_notes="near-white, wide margins (max-width 1200px), a single family, name and one sentence as the hero, portfolio grid, a short services list, one contact line",
        motion="the portfolio tiles fade in on load in reading order; nothing else",
        keywords=("studio", "fotografi", "photography", "photographer", "design", "grafik", "freelance", "videografi", "portfolio"),
        image_cue="a clean studio with a camera on a tripod, soft daylight",
    ),
    _d(
        key="kedai_bandar",
        name="Kedai Bandar",
        feel="clear, price-led",
        audience="retail shops, kedai runcit, phone shops, hardware — anything that sells products",
        verticals=("general", "clothing"),
        styles=("minimal", "classic"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F2F7F7", "text": "#132222", "muted": "#4F5F5F", "accent": "#0F7C7C", "accent_2": "#E0A100"},
        type={"display": "Outfit", "body": "Source Sans 3", "scale": "1.25 major third", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="a product grid with prices set large in the teal accent and a single 'Cara Order' band with three numbered steps",
        layout_notes="white page, one strong colour, product grid 3-up, 'Cara Order' band, contact strip; no decorative cards elsewhere",
        motion="the hero image fades in on load; nothing else",
        keywords=("kedai", "runcit", "shop", "retail", "telefon", "gadget", "hardware", "produk", "product", "borong", "online shop"),
        image_cue="the products arranged on a plain white surface, bright daylight",
    ),
    # ------------------------------------------------------------------ Non-F&B dark
    _d(
        key="runway_malam",
        name="Runway Malam",
        feel="editorial, night",
        audience="boutiques and streetwear labels that asked for a dark page",
        verticals=("clothing",),
        styles=("elegant", "minimal"),
        theme="dark",
        palette={"bg": "#1C1B1B", "surface": "#262424", "text": "#F5F3EF", "muted": "#B8B3AB", "accent": "#F5F3EF", "accent_2": "#B49A6C"},
        type={"display": "Instrument Serif", "body": "DM Sans", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="a lookbook grid of full-height photo tiles on a near-black page, item names set small in white beneath, in an asymmetric 2/3 + 1/3 rhythm",
        layout_notes="no colour beyond one warm neutral; huge serif display; collection grid, 'Saiz & Penghantaran' as two text columns, 'Cara Order' as three numbered lines",
        motion="the hero image fades in over 900ms on load; nothing else",
        keywords=("butik", "boutique", "streetwear", "fesyen", "fashion", "label", "malam"),
        image_cue="a model in the garment against a dark studio backdrop, one soft light",
    ),
    _d(
        key="salon_senja",
        name="Salon Senja",
        feel="plush, evening",
        audience="salons, spas and beauty studios that asked for a dark page",
        verticals=("salon",),
        styles=("elegant", "playful"),
        theme="dark",
        palette={"bg": "#2A1B2E", "surface": "#35243A", "text": "#F7EFF3", "muted": "#CDB9C6", "accent": "#E7A9B4", "accent_2": "#C7A46A"},
        type={"display": "Fraunces", "body": "Manrope", "scale": "1.25 major third", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="a fixed booking button in the blush accent at the bottom of the phone screen and a services & prices list with dotted leaders in the accent",
        layout_notes="deep plum page, split hero, 'Servis & Harga' ruled list, 'Tempah' booking band, 'Galeri kerja' only when work photos exist",
        motion="the hero photo fades in and the booking button rises once on load; nothing else",
        keywords=("salon", "spa", "beauty", "kecantikan", "makeup", "bridal", "malam", "evening"),
        image_cue="a salon interior at dusk with warm lamp light and an empty chair",
    ),
    _d(
        key="barber_malam",
        name="Barber Malam",
        feel="bold, black",
        audience="barbershops that asked for a dark page",
        verticals=("salon",),
        styles=("bold", "classic"),
        theme="dark",
        palette={"bg": "#151618", "surface": "#1F2124", "text": "#F7F7F7", "muted": "#B5B5B5", "accent": "#E4172F", "accent_2": "#F7F7F7"},
        type={"display": "Archivo Black", "body": "Source Sans 3", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="menu-first",
        signature_element="the price list as the hero in condensed white display type on black, one red rule under it",
        layout_notes="black, white and one red; price list first, photo band, booking/WhatsApp strip; no cards",
        motion="the price rows slide in from the left one after another on load; nothing else",
        keywords=("barber", "barbershop", "gunting", "grooming", "fade", "malam"),
        image_cue="a barber chair under a single warm light in a dark shop",
    ),
    _d(
        key="bengkel_malam",
        name="Bengkel Malam",
        feel="direct, navy",
        audience="workshops and home services that asked for a dark page (24-hour and emergency services)",
        verticals=("services",),
        styles=("bold", "minimal"),
        theme="dark",
        palette={"bg": "#0E1F33", "surface": "#162A44", "text": "#F2F6FB", "muted": "#B7C4D6", "accent": "#F58220", "accent_2": "#4DA3FF"},
        type={"display": "Rubik", "body": "Rubik", "scale": "1.25 major third", "display_weight": 800},
        hero_treatment="typographic",
        signature_element="phone number and WhatsApp button above the fold as large as the headline, in orange on navy, with a service checklist beside them",
        layout_notes="single family at two weights, 'Perkhidmatan' checklist grid, 'Kawasan liputan' plain list, 'Hubungi' phone-first; testimonials only if supplied",
        motion="the phone button pulses once on load; nothing else",
        keywords=("bengkel", "24 jam", "emergency", "kecemasan", "towing", "aircond", "plumbing", "elektrik"),
        image_cue="a technician's tools on a bench under workshop lights at night",
    ),
    _d(
        key="studio_malam",
        name="Studio Malam",
        feel="quiet, dark portfolio",
        audience="photographers, designers and studios that asked for a dark page",
        verticals=("services", "general"),
        styles=("minimal",),
        theme="dark",
        palette={"bg": "#161A1D", "surface": "#1F2429", "text": "#F1F2F3", "muted": "#AEB4BA", "accent": "#F1F2F3", "accent_2": "#8C949B"},
        type={"display": "Familjen Grotesk", "body": "Familjen Grotesk", "scale": "1.333 perfect fourth", "display_weight": 600},
        hero_treatment="typographic",
        signature_element="a masonry portfolio grid of the work photos on a near-black page with no chrome beyond a small caption",
        layout_notes="wide margins, a single family, name and one sentence as the hero, portfolio grid, short services list, one contact line",
        motion="the portfolio tiles fade in on load in reading order; nothing else",
        keywords=("studio", "photography", "fotografi", "design", "portfolio", "malam"),
        image_cue="a dark studio with one softbox lit, camera on a tripod",
    ),
)


# ============================================================================
# STUDIO DIRECTIONS
#
# Seventy-five directions drawn for the first seventeen studio looks (``LOOKS``;
# the sixty for the looks drawn in depth follow under DEPTH DIRECTIONS). They
# are the library's answer to "make it look like an agency built it": type at
# poster scale, one confident colour idea per page, a navigation pill
# instead of a bar, numbered sections, a band of the merchant's own words
# moving under the hero, a wordmark closing the footer. Each one also
# carries the house style tags it suits, so the six older picker styles
# can reach it too; the *Studio Premium* pick narrows the library to
# exactly these.
#
# The house rule "one load moment, nothing else moves" is deliberately
# relaxed here: these pages reveal their sections as they are scrolled to.
# Every moving part stops under ``prefers-reduced-motion``.
#
# Each direction is an original drawn in a style family (a hospitality
# site, a newspaper, a racing team, a brand book, a tasting-menu
# restaurant, a brutalist shop, a watch face, a museum catalogue, a film, a
# map, a timeline, an old desktop): none carries another brand's name, mark,
# artwork or exact palette.
# ============================================================================

_STUDIO_AVOID = (
    "italic or recoloured word inside a headline",
    "identical rounded cards with the same grey shadow on every section",
    "a drop shadow on anything",
    "more than one accent colour doing the same job",
    "middle-dot meta strings (A · B · C)",
    "centred text over a busy part of the photo",
)


#: The ``resort`` look centres its headline over the photograph on purpose
#: (under a deep, even shade), so that one house rule is not repeated there.
_RESORT_AVOID = tuple(a for a in _STUDIO_AVOID if not a.startswith("centred text")) + (
    "a headline set in a heavy weight",
    "rounded corners on a photograph",
)

#: The title card of a film is centred over the picture, under the same shade.
_CINEMA_AVOID = tuple(a for a in _STUDIO_AVOID if not a.startswith("centred text")) + (
    "an invented film title, date, rating or cast",
)

#: A window has a hard offset edge; a soft shadow is still out.
_WINDOW_AVOID = tuple(a for a in _STUDIO_AVOID if a != "a drop shadow on anything") + (
    "a soft or blurred shadow",
    "a real operating system's name, logo or icons",
)


def _s(**kw) -> Direction:
    kw.setdefault("avoid", _RESORT_AVOID if kw.get("look") == "resort" else _STUDIO_AVOID)
    return Direction(**kw)


STUDIO_DIRECTIONS: Tuple[Direction, ...] = (
    # ------------------------------------------------------------------ grand
    _s(
        key="gudang_sangai",
        look="grand",
        name="Gudang Sangai",
        feel="heritage roastery, poster-scale, warm",
        audience="coffee roasters, kopitiam brands, heritage food makers with a story to tell",
        verticals=("food", "bakery"),
        styles=("studio", "bold", "classic"),
        theme="bright",
        palette={"bg": "#FBF1E6", "surface": "#F3DFCB", "text": "#2B1B14", "muted": "#6B5446", "accent": "#C8201A", "accent_2": "#1F3A26"},
        type={"display": "Oswald", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 700},
        hero_treatment="photo-full-bleed",
        signature_element="condensed capitals at poster scale (the headline fills the width of the screen) over a full-screen photograph, with a band of the shop's own words running across the page right under it in the brand red",
        layout_notes="left-aligned; a floating navigation pill; pill buttons with a round arrow; sections change colour completely (cream, sand, one deep forest-green band) instead of sitting in cards; a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; sections rise into place as they are reached",
        keywords=("kopi", "coffee", "roastery", "roaster", "sangai", "biji kopi", "kopitiam", "warisan", "sejak", "heritage"),
        image_cue="sacks of coffee beans and a roasting drum in warm low light, close-up",
    ),
    _s(
        key="piza_poster",
        look="grand",
        name="Piza Poster",
        feel="loud, appetising, street-poster",
        audience="pizza, burgers, pasta, fried chicken and western kitchens with a young crowd",
        verticals=("food",),
        styles=("studio", "bold", "playful"),
        theme="bright",
        palette={"bg": "#FFF8EC", "surface": "#FFE9C7", "text": "#1A1512", "muted": "#5E5247", "accent": "#CB291E", "accent_2": "#1E6B3A"},
        type={"display": "Anton", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="a headline in tomato-red poster capitals across the whole first screen with the photo set wide underneath it, and a red word band (the menu's own categories) crossing the page",
        layout_notes="left-aligned; headline first and full width, photo under it; menu tiles with large prices; one basil-green band for the story; floating navigation pill; footer wordmark",
        motion="the headline rises word by word on load; the word band never stops; menu tiles rise as they are reached",
        keywords=("pizza", "piza", "pasta", "burger", "western", "italian", "wood fired", "fried chicken", "ayam goreng", "wings"),
        image_cue="a whole pizza on a wooden peel, overhead, hard daylight, bold shadows",
    ),
    _s(
        key="ais_ceria",
        look="grand",
        name="Ais Ceria",
        feel="sweet, colour-blocked, bouncy",
        audience="ice cream, gelato, froyo, waffles, bingsu and dessert kiosks",
        verticals=("food", "bakery"),
        styles=("studio", "playful"),
        theme="bright",
        palette={"bg": "#FFF7EC", "surface": "#FFE0EA", "text": "#1D1A39", "muted": "#5A5674", "accent": "#D81F5E", "accent_2": "#19A79A"},
        type={"display": "Bricolage Grotesque", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 800},
        hero_treatment="photo-split",
        signature_element="whole sections in flat sweet colours (vanilla, strawberry pink, mint) with a very large rounded headline in deep indigo and a band of the flavours' names sliding across the page",
        layout_notes="left-aligned; headline first and full width, photo under it with large rounded corners; pill buttons; flavours as photo tiles with the price large; floating navigation pill",
        motion="the headline rises word by word on load; the flavour band never stops; tiles rise as they are reached",
        keywords=("ais krim", "aiskrim", "ice cream", "gelato", "froyo", "waffle", "bingsu", "smoothie", "dessert", "manisan"),
        image_cue="scoops of ice cream in a cup against a plain pastel backdrop, bright even light",
    ),
    _s(
        key="sangai_malam",
        look="grand",
        name="Sangai Malam",
        feel="espresso-dark, cinematic, warm",
        audience="roasteries, steak and smoke houses, night cafés that asked for a dark page",
        verticals=("food",),
        styles=("studio", "bold", "classic"),
        theme="dark",
        palette={"bg": "#2B1B14", "surface": "#35221A", "text": "#F1DCCB", "muted": "#C9AE9B", "accent": "#F26B4F", "accent_2": "#EDD1BD"},
        type={"display": "Oswald", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 700},
        hero_treatment="photo-full-bleed",
        signature_element="cream condensed capitals at poster scale over a full-screen photograph on an espresso-brown page (never black), with a band of the shop's own words crossing under it",
        layout_notes="left-aligned; floating navigation pill; pill buttons with a round arrow; sections alternate espresso and a slightly lighter roast; a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; sections rise as they are reached",
        keywords=("kopi", "coffee", "roastery", "steak", "grill", "smokehouse", "bbq", "malam", "night", "brisket"),
        image_cue="an espresso being pulled in a dark café, warm rim light, steam",
    ),
    _s(
        key="dagang_hitam",
        look="grand",
        name="Dagang Hitam",
        feel="black, athletic, direct",
        audience="online shops, gyms, car detailing, printing and other product or performance brands that asked for a dark page",
        verticals=("general", "services", "clothing"),
        styles=("studio", "bold"),
        theme="dark",
        palette={"bg": "#0D0D0D", "surface": "#181818", "text": "#EDEAE7", "muted": "#A8A5A1", "accent": "#34D399", "accent_2": "#EDEAE7"},
        type={"display": "Barlow Condensed", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 700},
        hero_treatment="typographic",
        signature_element="one statement in white condensed capitals filling the first screen on near-black, the single green accent kept for the order button and the prices",
        layout_notes="left-aligned; floating navigation pill; products as dark panels with hairline borders; a word band of the product ranges; a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load; panels rise as they are reached",
        keywords=("e-dagang", "ecommerce", "online shop", "kedai online", "gym", "fitness", "detailing", "automotive", "percetakan", "printing", "3d"),
        image_cue="the product alone on a black surface, one hard side light",
    ),
    # ------------------------------------------------------------------ atelier
    _s(
        key="balang_kebun",
        look="atelier",
        name="Balang Kebun",
        feel="artisan, sun-warm, hand-made",
        audience="jams, sambal, kuih, kerepek, honey, cordials: small producers selling their own jars and packs",
        verticals=("food", "bakery", "general"),
        styles=("studio", "elegant", "classic"),
        theme="bright",
        palette={"bg": "#FDF3EB", "surface": "#FFFFFF", "text": "#5E1B26", "muted": "#8A4A52", "accent": "#C54119", "accent_2": "#6E2430"},
        type={"display": "Cormorant Garamond", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="the product photographed inside a tall arch on warm peach paper, with a round seal of the maker's own name turning slowly at its corner; maroon type, one orange accent",
        layout_notes="centred headings with a small ornament; arched photographs; outlined pill buttons; products as tiles on white; the story set large in the display serif; no shadows anywhere",
        motion="the seal turns continuously; the headline rises word by word on load; photographs unveil from the bottom as they are reached",
        keywords=("jem", "jam", "sambal", "kuih", "kerepek", "balang", "botol", "homemade", "buatan sendiri", "madu", "kordial", "rempah", "produk kampung"),
        image_cue="glass jars of preserves on a plain warm backdrop, soft daylight, slightly tilted",
    ),
    _s(
        key="roti_tepung",
        look="atelier",
        name="Roti Tepung",
        feel="rustic, floury, quiet craft",
        audience="artisan bakeries, sourdough, croissants, old-style ovens",
        verticals=("bakery", "food"),
        styles=("studio", "classic", "elegant"),
        theme="bright",
        palette={"bg": "#FAF6EF", "surface": "#F1E8DA", "text": "#2E211A", "muted": "#6B5A4D", "accent": "#A6502B", "accent_2": "#C9A45C"},
        type={"display": "Bodoni Moda", "body": "Hanken Grotesk", "scale": "1.5 perfect fifth", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="a loaf photographed inside a tall arch on flour-white paper, a round seal of the bakery's name at its corner, and the day's bakes as a ruled list in a high-contrast serif",
        layout_notes="centred headings with a small ornament; arched photographs; the menu as a ruled list with prices, tiles only for photographed bakes; flour and wheat tones, one crust-brown accent",
        motion="the seal turns continuously; the headline rises word by word on load; photographs unveil from the bottom as they are reached",
        keywords=("roti", "sourdough", "bakeri", "bakery", "artisan", "pastri", "croissant", "bagel", "focaccia", "oven", "tepung"),
        image_cue="a crusty sourdough loaf on a floured wooden board, raking daylight",
    ),
    _s(
        key="salon_seri",
        look="atelier",
        name="Salon Seri",
        feel="graceful, rosy, unhurried",
        audience="salons, bridal, makeup, facial, nail and lash studios, and soft feminine boutiques (tudung, modest wear)",
        verticals=("salon", "clothing"),
        styles=("studio", "elegant", "playful"),
        theme="bright",
        palette={"bg": "#FBF5F1", "surface": "#FFFFFF", "text": "#3A2228", "muted": "#7A5D63", "accent": "#A8455E", "accent_2": "#C9A27A"},
        type={"display": "Cormorant Garamond", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="the studio photographed inside a tall arch, a round seal of the salon's name turning at its corner, and the services as a ruled price list in the display serif",
        layout_notes="centred headings with a small ornament; arched photographs; outlined pill buttons; 'Servis & Harga' as a ruled list; the booking band in rose",
        motion="the seal turns continuously; the headline rises word by word on load; photographs unveil from the bottom as they are reached",
        keywords=("salon", "spa", "kecantikan", "beauty", "bridal", "pengantin", "makeup", "facial", "kuku", "nail", "lash", "rambut"),
        image_cue="a calm treatment room with fresh flowers, soft window light",
    ),
    _s(
        key="botol_malam",
        look="atelier",
        name="Botol Malam",
        feel="midnight, champagne, ceremonial",
        audience="premium chocolates, gift sets, dessert bars, cordials, fine dining and spas that asked for a dark page",
        verticals=("food", "bakery", "general", "salon"),
        styles=("studio", "elegant"),
        theme="dark",
        palette={"bg": "#151311", "surface": "#1F1C19", "text": "#F3EBDD", "muted": "#B9AE9C", "accent": "#D8B67A", "accent_2": "#8C5A3C"},
        type={"display": "Cormorant Garamond", "body": "Hanken Grotesk", "scale": "1.5 perfect fifth", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="the product inside a tall arch on a warm near-black page, a champagne-gold seal of the maker's name turning at its corner; the gold appears on the seal, the prices and one button only",
        layout_notes="centred headings with a small ornament; arched photographs; outlined pill buttons; products as a ruled list or dark tiles with a hairline; generous empty space",
        motion="the seal turns continuously; the headline rises word by word on load; photographs unveil from the bottom as they are reached",
        keywords=("premium", "mewah", "coklat", "chocolate", "dessert bar", "fine dining", "omakase", "mocktail", "hadiah", "gift", "hamper"),
        image_cue="a single bottle or box on dark stone, one warm spotlight, deep shadow",
    ),
    _s(
        key="koko_pistachio",
        look="atelier",
        name="Koko Pistachio",
        feel="indulgent, cocoa-dark, playful luxury",
        audience="chocolatiers, kunafa and pistachio desserts, brownies and viral sweet brands that asked for a dark page",
        verticals=("bakery", "food"),
        styles=("studio", "playful", "elegant"),
        theme="dark",
        palette={"bg": "#2A1710", "surface": "#371F16", "text": "#F7EBDD", "muted": "#D0B9A6", "accent": "#B9D26A", "accent_2": "#E8A0B4"},
        type={"display": "Bodoni Moda", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="a broken chocolate bar inside a tall arch on a cocoa-brown page, with pistachio green as the single accent and a seal of the brand's name turning at the corner",
        layout_notes="centred headings with a small ornament; arched photographs; products as tiles with a hairline; one pink detail (the seal's centre) and nothing else pink",
        motion="the seal turns continuously; the headline rises word by word on load; photographs unveil from the bottom as they are reached",
        keywords=("coklat", "chocolate", "pistachio", "kunafa", "dubai", "brownies", "dessert", "viral", "cookies"),
        image_cue="a chocolate bar snapped in half showing its filling, dark backdrop, soft top light",
    ),
    # ------------------------------------------------------------------ lab
    _s(
        key="klinik_tenang",
        look="lab",
        name="Klinik Tenang",
        feel="clinical calm, precise, reassuring",
        audience="clinics, dental, pharmacy, physiotherapy, wellness and care services",
        verticals=("services", "salon", "general"),
        styles=("studio", "minimal", "elegant"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#E6EFEF", "text": "#063B3A", "muted": "#4A6665", "accent": "#0B6B68", "accent_2": "#F2545B"},
        type={"display": "Newsreader", "body": "Hanken Grotesk", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="typographic",
        signature_element="a light display serif at large size in deep teal over a soft teal wash with two large translucent circles, and one coral button; services as hairline rows, each a small label over a clear line",
        layout_notes="left-aligned; a navigation pill with the contact button in coral; panels with large radius and no shadow; services and facts as ruled rows; small dot labels number the sections",
        motion="the headline rises word by word on load; the circles drift a few pixels with the page; panels rise as they are reached",
        keywords=("klinik", "clinic", "pergigian", "dental", "farmasi", "pharmacy", "kesihatan", "health", "fisioterapi", "wellness", "doktor", "rawatan"),
        image_cue="a bright, empty treatment room with clean equipment, soft daylight",
    ),
    _s(
        key="firma_jelas",
        look="lab",
        name="Firma Jelas",
        feel="clear, confident, modern office",
        audience="consultants, accountants, lawyers, trainers, agencies, insurance and property advisers",
        verticals=("services", "general"),
        styles=("studio", "minimal", "classic"),
        theme="bright",
        palette={"bg": "#F4F4F5", "surface": "#FFFFFF", "text": "#09090B", "muted": "#52525B", "accent": "#1D4ED8", "accent_2": "#09090B"},
        type={"display": "Geist", "body": "Geist", "scale": "1.414 augmented fourth", "display_weight": 500},
        hero_treatment="typographic",
        signature_element="one plain sentence in a tight medium grotesk at large size on a pale zinc page, white panels with large radius for everything else, and blue used only for the one action",
        layout_notes="left-aligned; a navigation pill; white panels on zinc; services as ruled rows with small dot labels; a single family at two weights",
        motion="the headline rises word by word on load; panels rise as they are reached",
        keywords=("perunding", "consultant", "akaun", "accounting", "audit", "guaman", "legal", "latihan", "training", "agensi", "agency", "insurans", "takaful", "hartanah"),
        image_cue="a tidy meeting table with documents and a laptop, even daylight",
    ),
    _s(
        key="klinik_dalam",
        look="lab",
        name="Klinik Dalam",
        feel="deep teal, hushed, premium care",
        audience="aesthetic clinics, wellness and spa brands that asked for a dark page",
        verticals=("services", "salon", "general"),
        styles=("studio", "elegant", "minimal"),
        theme="dark",
        palette={"bg": "#052E2D", "surface": "#0B3B3A", "text": "#EAF6F5", "muted": "#A9CBC8", "accent": "#86E3D8", "accent_2": "#FF8B7B"},
        type={"display": "Newsreader", "body": "Hanken Grotesk", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="typographic",
        signature_element="a light display serif in pale aqua on a deep teal page with two large translucent circles behind it, one coral button, services as hairline rows",
        layout_notes="left-aligned; a navigation pill; panels a shade lighter than the page with large radius; ruled rows; small dot labels number the sections",
        motion="the headline rises word by word on load; the circles drift a few pixels with the page; panels rise as they are reached",
        keywords=("klinik", "estetik", "aesthetic", "wellness", "spa", "rawatan", "kesihatan", "malam"),
        image_cue="a dim treatment room with a single lit lamp and clean towels",
    ),
    # ------------------------------------------------------------------ console
    _s(
        key="jentera_presisi",
        look="console",
        name="Jentera Presisi",
        feel="engineered, exact, industrial",
        audience="engineering, fabrication, machining, logistics, automation and industrial suppliers",
        verticals=("services", "general"),
        styles=("studio", "bold"),
        theme="bright",
        palette={"bg": "#F3F4F2", "surface": "#FFFFFF", "text": "#10161A", "muted": "#4D585F", "accent": "#BC3E0C", "accent_2": "#10161A"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.414 augmented fourth", "display_weight": 600},
        hero_treatment="typographic",
        signature_element="a drawing-sheet page: a fine ruled grid behind the first screen, bracketed section numbers in a label face, registration marks at the corners of every panel, and signal orange for the one action",
        layout_notes="left-aligned; a full-width ruled navigation bar; square panels with 1px borders; services as numbered rows; labels in the mono face, everything else in the grotesk",
        motion="the headline rises word by word on load; panels rise as they are reached",
        keywords=("kejuruteraan", "engineering", "mesin", "machine", "kilang", "factory", "fabrikasi", "logistik", "automasi", "cnc", "kimpalan", "industri"),
        image_cue="a precision machined metal part on a clean bench, cool even light",
    ),
    _s(
        key="siber_neon",
        look="console",
        name="Siber Neon",
        feel="terminal-dark, sharp, alive",
        audience="IT services, cyber security, software, computer and gadget shops, CCTV and networking",
        verticals=("services", "general"),
        styles=("studio", "bold", "minimal"),
        theme="dark",
        palette={"bg": "#0B191B", "surface": "#102427", "text": "#E6F4F1", "muted": "#9DBAB7", "accent": "#5EFF88", "accent_2": "#CDE4E7"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.414 augmented fourth", "display_weight": 500},
        hero_treatment="typographic",
        signature_element="a terminal page: blue-black with a fine ruled grid, one neon-green accent, bracketed section numbers in a label face and registration marks at the corners of every panel",
        layout_notes="left-aligned; a full-width ruled navigation bar; square panels with 1px borders; services as numbered rows; a slim ticker of the service names",
        motion="the headline rises word by word on load; the ticker never stops; panels rise as they are reached",
        keywords=("it", "siber", "cyber", "software", "komputer", "laptop", "gadget", "gaming", "rangkaian", "cctv", "website", "aplikasi", "ai"),
        image_cue="a laptop showing code on a dark desk, a green glow from the screen",
    ),
    _s(
        key="rangkaian_ungu",
        look="console",
        name="Rangkaian Ungu",
        feel="night-violet, digital, youthful",
        audience="fintech and digital start-ups, creators, e-sports, streaming and media studios",
        verticals=("services", "general", "clothing"),
        styles=("studio", "playful", "bold"),
        theme="dark",
        palette={"bg": "#0D0B1A", "surface": "#17132B", "text": "#F1EEFF", "muted": "#B5AEDA", "accent": "#B9A5FF", "accent_2": "#C6FF4D"},
        type={"display": "Geist", "body": "Geist", "scale": "1.414 augmented fourth", "display_weight": 600},
        hero_treatment="typographic",
        signature_element="a deep violet page with a fine ruled grid, soft violet for the type accents and one lime detail (the ticker's separators), bracketed section numbers in a label face",
        layout_notes="left-aligned; a full-width ruled navigation bar; square panels with 1px borders; offers as numbered rows; a slim ticker of the offer names",
        motion="the headline rises word by word on load; the ticker never stops; panels rise as they are reached",
        keywords=("kripto", "crypto", "web3", "fintech", "digital", "startup", "esports", "streaming", "kreator", "media", "podcast"),
        image_cue="an abstract glowing network of lines on a dark violet backdrop",
    ),
    # ------------------------------------------------------------------ index
    _s(
        key="teh_zen",
        look="index",
        name="Teh Zen",
        feel="still, pared-back, exact",
        audience="tea rooms, matcha bars, Japanese kitchens and minimalist cafés",
        verticals=("food", "bakery"),
        styles=("studio", "minimal"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F3F3EF", "text": "#141414", "muted": "#5C5C57", "accent": "#3F5B45", "accent_2": "#141414"},
        type={"display": "Geist", "body": "Geist", "scale": "1.5 perfect fifth", "display_weight": 500},
        hero_treatment="typographic",
        signature_element="one sentence in a tight medium grotesk across the whole first screen on white, numbered sections, and the menu as a plain ruled list with one moss-green accent on the prices",
        layout_notes="left-aligned; headline first and full width, the photo wide and square-cornered under it; numbered section headings; no cards, no shadows; a wordmark band of the shop's name",
        motion="the headline rises word by word on load; the wordmark band slides slowly; photographs unveil as they are reached",
        keywords=("teh", "tea", "matcha", "jepun", "japanese", "zen", "sushi", "ramen", "omakase", "minimalis"),
        image_cue="a bowl of whisked matcha on a pale wooden counter, soft even daylight",
    ),
    _s(
        key="arkitek_grid",
        look="index",
        name="Arkitek Grid",
        feel="measured, architectural, exact",
        audience="architects, interior designers, contractors, landscape and furniture makers",
        verticals=("services", "general"),
        styles=("studio", "minimal", "bold"),
        theme="bright",
        palette={"bg": "#F2F1ED", "surface": "#FFFFFF", "text": "#111111", "muted": "#5A5A55", "accent": "#BA331B", "accent_2": "#111111"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="the firm's statement set large and tight across the first screen on warm grey paper with the project photograph wide beneath it, sections numbered like drawing sheets, one brick-red accent",
        layout_notes="left-aligned; headline first and full width, the photo wide and square-cornered under it; numbered section headings; work as large square-cornered photographs; a wordmark band of the firm's name",
        motion="the headline rises word by word on load; the wordmark band slides slowly; photographs unveil as they are reached",
        keywords=("arkitek", "architect", "interior", "hiasan dalaman", "reka bentuk", "kontraktor", "renovation", "pembinaan", "landskap", "perabot"),
        image_cue="a finished interior with strong geometry, daylight, no people",
    ),
    _s(
        key="butik_indeks",
        look="index",
        name="Butik Indeks",
        feel="gallery-grey, curated, current",
        audience="boutiques, streetwear, sneakers, bags and accessories, limited drops",
        verticals=("clothing", "general"),
        styles=("studio", "minimal", "elegant"),
        theme="bright",
        palette={"bg": "#E8E6E1", "surface": "#F4F3EF", "text": "#1B1B1D", "muted": "#5B5A57", "accent": "#0C6B50", "accent_2": "#1B1B1D"},
        type={"display": "Geist", "body": "Geist", "scale": "1.5 perfect fifth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="the label's name sliding across the page as an oversized wordmark band on gallery grey, the collection as numbered square-cornered photographs, one emerald accent on the prices",
        layout_notes="left-aligned; headline first and full width, the photo wide under it; numbered section headings; collection grid with small captions; no cards, no shadows",
        motion="the headline rises word by word on load; the wordmark band slides slowly; photographs unveil as they are reached",
        keywords=("butik", "streetwear", "fesyen", "fashion", "koleksi", "drop", "kasut", "sneakers", "beg", "aksesori", "limited"),
        image_cue="the garment on a hanger against a plain grey wall, soft even light",
    ),
    _s(
        key="studio_arang",
        look="index",
        name="Studio Arang",
        feel="charcoal, considered, editorial",
        audience="branding and creative studios, photographers, advisers and barber or grooming studios that asked for a dark page",
        verticals=("services", "general", "salon"),
        styles=("studio", "elegant", "minimal"),
        theme="dark",
        palette={"bg": "#111110", "surface": "#1C1C1A", "text": "#F4F2EC", "muted": "#AFACA3", "accent": "#F4F2EC", "accent_2": "#C8B48A"},
        type={"display": "Newsreader", "body": "Hanken Grotesk", "scale": "1.5 perfect fifth", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="a light display serif at large size in warm white on charcoal, numbered sections, work as square-cornered photographs and one sand-coloured hairline as the only colour",
        layout_notes="left-aligned; headline first and full width, the photo wide under it; numbered section headings; services as ruled rows; a wordmark band of the studio's name",
        motion="the headline rises word by word on load; the wordmark band slides slowly; photographs unveil as they are reached",
        keywords=("agensi", "branding", "jenama", "studio", "fotografi", "perunding", "kreatif", "design", "malam"),
        image_cue="a designer's desk with printed proofs under a single lamp",
    ),
    # ------------------------------------------------------- grand (continued)
    _s(
        key="misi_angkasa",
        look="grand",
        name="Misi Angkasa",
        feel="deep-space dark, institutional, confident",
        audience="science and STEM centres, drone and robotics outfits, engineering firms and technical institutes that asked for a dark page",
        verticals=("services", "general"),
        styles=("studio", "bold", "minimal"),
        theme="dark",
        palette={"bg": "#07090F", "surface": "#111624", "text": "#F4F6FA", "muted": "#A8B0C0", "accent": "#FF5A3C", "accent_2": "#0B3D91"},
        type={"display": "Familjen Grotesk", "body": "Source Sans 3", "scale": "1.5 perfect fifth", "display_weight": 700},
        hero_treatment="photo-full-bleed",
        signature_element="a bold white grotesk headline at poster scale over a full-screen photograph on near-black, one signal-red word band crossing under it and the story told on a single deep-blue band",
        layout_notes="left-aligned; floating navigation pill; pill buttons with a round arrow; sections change colour completely (near-black, a slightly lifted night blue, one deep-blue band); a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; sections rise as they are reached",
        keywords=("sains", "science", "angkasa", "astronomi", "dron", "robotik", "robotics", "kejuruteraan", "engineering", "aeroangkasa", "institut", "planetarium"),
        image_cue="a technician working on equipment in a dim lab, one cool key light, deep shadows",
    ),
    # ----------------------------------------------------- atelier (continued)
    _s(
        key="baldu_malam",
        look="atelier",
        name="Baldu Malam",
        feel="velvet-dark, hushed, luxurious",
        audience="mattress and bedding brands, perfume and candle makers, jewellers and premium product shops that asked for a dark page",
        verticals=("general", "salon", "clothing"),
        styles=("studio", "elegant"),
        theme="dark",
        palette={"bg": "#140A0D", "surface": "#22121A", "text": "#F5EEE6", "muted": "#C2B2AE", "accent": "#F5EEE6", "accent_2": "#8E1B2E"},
        type={"display": "Instrument Serif", "body": "Hanken Grotesk", "scale": "1.5 perfect fifth", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="a light display serif in warm white, centred, on a wine-black page, a pale pill button, and a turning seal with the shop's initial on a velvet-burgundy disc",
        layout_notes="centred headings; floating navigation pill; arched photographs; a slow band of the shop's own words in italics between ornaments; a wordmark closes the footer",
        motion="the headline rises word by word on load; the seal turns slowly; photographs unveil as they are reached",
        keywords=("tilam", "mattress", "bantal", "cadar", "bedding", "tidur", "sleep", "perfume", "minyak wangi", "lilin wangi", "candle", "barang kemas", "jewellery"),
        image_cue="the product on dark draped velvet, one soft warm light from the side",
    ),
    # --------------------------------------------------------- lab (continued)
    _s(
        key="kota_pintar",
        look="lab",
        name="Kota Pintar",
        feel="airy, precise, quietly futuristic",
        audience="smart-building, parking and property technology, automation and IoT installers, co-working and fintech services",
        verticals=("services", "general"),
        styles=("studio", "minimal", "elegant"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F3F3FB", "text": "#17171F", "muted": "#5B5B6B", "accent": "#5B3DF5", "accent_2": "#B9B4FF"},
        type={"display": "Familjen Grotesk", "body": "Figtree", "scale": "1.414 augmented fourth", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="a regular-weight (never bold) sentence-case headline on white with one violet-indigo accent, fine concentric rings drifting behind the first screen, services in hairline panels",
        layout_notes="left-aligned; floating navigation pill; headline first and full width; alternate sections sit in a rounded pale-lavender panel; pill buttons with a round arrow; no band of words",
        motion="the headline rises word by word on load; two fine rings float slowly; panels rise as they are reached",
        keywords=("parkir", "parking", "hartanah", "property", "pengurusan bangunan", "smart home", "cctv", "automasi", "automation", "teknologi", "fintech", "co-working", "pejabat"),
        image_cue="a calm modern lobby in warm evening light, wide, no people in focus",
    ),
    _s(
        key="pulau_zamrud",
        look="lab",
        name="Pulau Zamrud",
        feel="jade-green, playful, optimistic",
        audience="academies, bootcamps and course providers, eco and sustainability projects, solar and recycling services that asked for a dark page",
        verticals=("services", "general"),
        styles=("studio", "playful", "minimal"),
        theme="dark",
        palette={"bg": "#0F3B33", "surface": "#154A40", "text": "#EAF7F0", "muted": "#A9CFC1", "accent": "#9BEF6B", "accent_2": "#F2E9C9"},
        type={"display": "Syne", "body": "Figtree", "scale": "1.414 augmented fourth", "display_weight": 700},
        hero_treatment="typographic",
        signature_element="a wide, friendly headline in pale mint on deep jade green (never black), a fresh leaf-green on the buttons and prices, fine rings drifting behind the first screen like ripples",
        layout_notes="left-aligned; floating navigation pill; headline first and full width; alternate sections sit in a rounded panel one shade lighter; pill buttons with a round arrow; no band of words",
        motion="the headline rises word by word on load; two fine rings float slowly; panels rise as they are reached",
        keywords=("akademi", "academy", "kursus", "bootcamp", "universiti", "sekolah", "pendidikan", "education", "kelestarian", "sustainability", "solar", "kitar semula", "recycle"),
        image_cue="a small green island seen from above in clear shallow water, bright daylight",
    ),
    # ----------------------------------------------------- console (continued)
    _s(
        key="makmal_nila",
        look="console",
        name="Makmal Nila",
        feel="clinical, navy, exact",
        audience="testing labs, pharmacies, dental and physiotherapy clinics, diagnostics and supplement brands",
        verticals=("services", "salon", "general"),
        styles=("studio", "minimal", "classic"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#EEF2F8", "text": "#16264A", "muted": "#52607C", "accent": "#0B6F78", "accent_2": "#16264A"},
        type={"display": "Outfit", "body": "Inter", "scale": "1.333 perfect fourth", "display_weight": 500},
        hero_treatment="typographic",
        signature_element="the page ruled like a lab report: a fine grid behind the first screen, bracketed section numbers in a label face, navy type on white with one teal for prices and links, corner marks on every panel",
        layout_notes="left-aligned; a ruled top bar (no pill); headline first and full width; square corners; services as ruled panels with corner marks; a thin line of the clinic's own words in the label face",
        motion="the headline rises word by word on load; the thin word line moves slowly; panels rise as they are reached",
        keywords=("makmal", "laboratory", "ujian darah", "saringan", "screening", "farmasi", "pharmacy", "klinik", "pergigian", "dental", "fisioterapi", "physio", "diagnostik", "supplement"),
        image_cue="a clean lab bench with a microscope and glassware, cool even light",
    ),
    _s(
        key="kraf_zaitun",
        look="console",
        name="Kraf Zaitun",
        feel="workbench-green, hand-made, measured",
        audience="makers of handmade goods: woodwork, pottery, leather, 3D printing, souvenirs and small-batch products that asked for a dark page",
        verticals=("general", "services", "clothing"),
        styles=("studio", "bold", "classic"),
        theme="dark",
        palette={"bg": "#2C3524", "surface": "#364030", "text": "#EFEAD9", "muted": "#B9BAA0", "accent": "#F0A35E", "accent_2": "#D9CDA9"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.414 augmented fourth", "display_weight": 600},
        hero_treatment="typographic",
        signature_element="a cutting-mat page: deep olive green ruled with a fine grid, bracketed section numbers in a label face, cork-orange on the prices and buttons, corner marks on every panel like a technical drawing",
        layout_notes="left-aligned; a ruled top bar (no pill); headline first and full width; square corners; products as ruled panels with corner marks; a thin line of the maker's own words in the label face",
        motion="the headline rises word by word on load; the thin word line moves slowly; panels rise as they are reached",
        keywords=("kraf", "kraftangan", "tembikar", "pottery", "ukiran", "leather", "barangan kulit", "3d print", "pertukangan", "cenderahati", "souvenir", "woodwork", "anyaman"),
        image_cue="a handmade object on a green cutting mat with a steel ruler, overhead, soft daylight",
    ),
    # ------------------------------------------------------- index (continued)
    _s(
        key="tapak_hitam",
        look="index",
        name="Tapak Hitam",
        feel="pure black and white, direct, assured",
        audience="web and digital freelancers, consultants, coaches, accountants and law practices that asked for a dark page",
        verticals=("services", "general"),
        styles=("studio", "minimal", "bold"),
        theme="dark",
        palette={"bg": "#050505", "surface": "#121212", "text": "#FAFAFA", "muted": "#A3A3A3", "accent": "#FAFAFA", "accent_2": "#FAFAFA"},
        type={"display": "Outfit", "body": "Inter", "scale": "1.5 perfect fifth", "display_weight": 500},
        hero_treatment="typographic",
        signature_element="one large medium-weight sentence in white on true black saying what the business does, numbered sections under hairlines, and no colour at all: the buttons are white",
        layout_notes="left-aligned; floating navigation pill; headline first and full width; numbered section headings; services as ruled rows; the name sliding across as an oversized wordmark band",
        motion="the headline rises word by word on load; the wordmark band slides slowly; rows rise as they are reached",
        keywords=("laman web", "website", "web design", "developer", "freelance", "pemasaran digital", "jurulatih", "coach", "perunding", "konsultan", "akauntan", "guaman"),
        image_cue="a laptop on a bare dark desk lit by its own screen",
    ),
    # ----------------------------------------------------------------- resort
    _s(
        key="rimba_tenang",
        look="resort",
        name="Rimba Tenang",
        feel="unhurried, natural, quietly luxurious",
        audience="eco stays and nature retreats, spas and massage, garden venues, guided tours",
        verticals=("services", "salon", "general"),
        styles=("studio", "elegant", "minimal"),
        theme="bright",
        palette={"bg": "#F5EEE9", "surface": "#EBE1D9", "text": "#2A2925", "muted": "#63605A", "accent": "#3D5A3B", "accent_2": "#7C8F6B"},
        type={"display": "Cormorant Garamond", "body": "Hanken Grotesk", "scale": "1.5 perfect fifth", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="thin, widely spaced capitals centred over a full-screen photograph, with a fine white line drawn just inside the edge of every photograph like a mount",
        layout_notes="centred; a quiet top bar with small spaced capitals; square outlined buttons in small capitals; section numbers in Roman numerals over a short vertical hairline; tall photographs; a slow thin line of the place's own words",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; photographs unveil as they are reached",
        keywords=("ekopelancongan", "eco-tourism", "eco resort", "day spa", "refleksologi", "retreat", "pelancongan", "resort", "rimba", "glamping", "taman negara", "safari", "lodge"),
        image_cue="a wooden deck among tall trees at first light, mist, no people",
    ),
    _s(
        key="ais_nilam",
        look="resort",
        name="Ais Nilam",
        feel="white and navy, expeditionary, precise",
        audience="travel and expedition organisers, dive and island trips, cruises, umrah and holiday packages",
        verticals=("services", "general"),
        styles=("studio", "minimal", "elegant"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F1F3F6", "text": "#1C2747", "muted": "#56607A", "accent": "#1C2747", "accent_2": "#9DB8D9"},
        type={"display": "Oswald", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 500},
        hero_treatment="photo-full-bleed",
        signature_element="tall navy capitals with open spacing, centred, on pure white, a full-screen photograph with a fine white line inside its edge, and the name in the same tall capitals across the whole foot of the page",
        layout_notes="centred; a quiet top bar with small spaced capitals; square outlined buttons in small capitals; section numbers in Roman numerals; packages as hairline cards; a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; photographs unveil as they are reached",
        keywords=("pelancongan", "travel", "ekspedisi", "expedition", "menyelam", "scuba", "diving", "cruise", "umrah", "percutian", "pakej percutian", "adventure", "snorkeling"),
        image_cue="a lone boat on calm blue water under a pale sky, wide, lots of empty space",
    ),
    _s(
        key="anjung_delima",
        look="resort",
        name="Anjung Delima",
        feel="pomegranate-dark, ceremonial, Mediterranean",
        audience="villas, homestays and residences, wedding venues and halls, fine-dining rooms that asked for a dark page",
        verticals=("services", "general", "food"),
        styles=("studio", "elegant", "classic"),
        theme="dark",
        palette={"bg": "#2E0F22", "surface": "#3A162C", "text": "#F3E7DC", "muted": "#CBB3B7", "accent": "#F0C9A8", "accent_2": "#C98A6B"},
        type={"display": "Bodoni Moda", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="tall high-contrast capitals in pale peach, centred, on a deep pomegranate page (never black), with a fine line drawn just inside the edge of every photograph",
        layout_notes="centred; a quiet top bar with small spaced capitals; square outlined buttons in small capitals; section numbers in Roman numerals over a short vertical hairline; tall photographs; a slow thin line of the place's own words",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; photographs unveil as they are reached",
        keywords=("villa", "homestay", "penginapan", "residensi", "hartanah", "perkahwinan", "wedding", "dewan majlis", "fine dining", "hotel", "chalet", "banquet"),
        image_cue="a white villa terrace with palms against a deep blue evening sky",
    ),
    _s(
        key="rimba_senja",
        look="resort",
        name="Rimba Senja",
        feel="ember-brown, highland, cinematic",
        audience="hill chalets and cabins, glamping and camp sites, highland cafés and retreats that asked for a dark page",
        verticals=("services", "general", "food"),
        styles=("studio", "bold", "classic"),
        theme="dark",
        palette={"bg": "#26211D", "surface": "#302A25", "text": "#E6D3B3", "muted": "#B9A68A", "accent": "#E2C38F", "accent_2": "#B4553A"},
        type={"display": "Unbounded", "body": "Figtree", "scale": "1.414 augmented fourth", "display_weight": 600},
        hero_treatment="photo-full-bleed",
        signature_element="wide sand-coloured capitals centred over a full-screen dusk photograph on a wood-brown page (never black), every photograph mounted inside a fine line, one ember-red mark in the word line",
        layout_notes="centred; a quiet top bar with small spaced capitals; square outlined buttons in small capitals; section numbers in Roman numerals; tall photographs; a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; photographs unveil as they are reached",
        keywords=("chalet", "kabin", "cabin", "glamping", "camping", "perkhemahan", "highland", "cameron", "tanah tinggi", "retreat", "unggun", "campsite"),
        image_cue="timber cabins on a forested hillside at sunset, warm windows lit",
    ),
    _s(
        key="istana_rempah",
        look="resort",
        name="Istana Rempah",
        feel="black and saffron, generous, classic",
        audience="banana-leaf and nasi kandar houses, Indian, Mughlai and Arab restaurants, briyani and mandy kitchens that asked for a dark page",
        verticals=("food",),
        styles=("studio", "elegant", "classic", "bold"),
        theme="dark",
        palette={"bg": "#0E0D0C", "surface": "#1A1816", "text": "#F4EFE8", "muted": "#B8AEA2", "accent": "#E0A052", "accent_2": "#9C2F1F"},
        type={"display": "Playfair Display", "body": "Hanken Grotesk", "scale": "1.5 perfect fifth", "display_weight": 500},
        hero_treatment="photo-full-bleed",
        signature_element="a classic high-contrast serif headline in warm white, centred over a full-screen photograph of the food on a near-black page, saffron on the prices and buttons, a fine line inside every photograph",
        layout_notes="centred; a quiet top bar with small spaced capitals; square outlined buttons in small capitals; section numbers in Roman numerals; dishes as hairline cards with the price in the serif; a slow thin line of the menu's own categories",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; dishes rise as they are reached",
        keywords=("nasi kandar", "banana leaf", "daun pisang", "indian", "tandoori", "briyani", "biryani", "mughlai", "nasi arab", "nasi mandy", "nasi mandi", "kari", "naan", "roti canai"),
        image_cue="a copper bowl of curry with rice and bread on a dark table, warm low light, close-up",
    ),
    # ---------------------------------------------------------------- gazette
    _s(
        key="akhbar_kertas",
        look="gazette",
        name="Akhbar Kertas",
        feel="newsprint, bold, witty",
        audience="writers and portfolios, bookshops and publishers, print shops, antique and vintage dealers, heritage kopitiams",
        verticals=("services", "general", "food"),
        styles=("studio", "classic", "bold"),
        theme="bright",
        palette={"bg": "#D9D1C5", "surface": "#CCC3B5", "text": "#1D1D1B", "muted": "#45423D", "accent": "#7E1A10", "accent_2": "#1D1D1B"},
        type={"display": "Playfair Display", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 800},
        hero_treatment="photo-split",
        signature_element="the page set as a newspaper on grey-beige newsprint: a heavy serif headline in capitals between a double rule and a single rule, a ticker of the shop's own words under it, and the closing band printed in solid ink",
        layout_notes="centred headings between double rules, each numbered No. 01, No. 02; a ruled top bar (no pill); square ink buttons; the story in two columns with a drop capital; hairline-ruled cards; one ink-red for prices",
        motion="the headline rises word by word on load; the ticker moves slowly; columns rise as they are reached",
        keywords=("portfolio", "penulis", "writer", "penerbitan", "publishing", "kedai buku", "bookstore", "majalah", "akhbar", "barang antik", "vintage", "kopitiam", "percetakan lama"),
        image_cue="a stack of old newspapers and a cup of black coffee on a wooden table, overhead",
    ),
    _s(
        key="edisi_malam",
        look="gazette",
        name="Edisi Malam",
        feel="night-blue, painterly, theatrical",
        audience="galleries and art sellers, illustrators and photographers, florists and perfume makers, creative events that asked for a dark page",
        verticals=("general", "services", "clothing"),
        styles=("studio", "elegant", "playful"),
        theme="dark",
        palette={"bg": "#10131F", "surface": "#1A1E2E", "text": "#EFE9DC", "muted": "#B2AEA6", "accent": "#FF7AC6", "accent_2": "#8E6BFF"},
        type={"display": "Instrument Serif", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="an evening edition: a large light serif headline in warm white on a night-blue page, section heads between double rules numbered No. 01, No. 02, and one bright pink on the prices like a sticker on an old painting",
        layout_notes="centred headings between double rules; a ruled top bar (no pill); square buttons; the story in two columns with a drop capital; hairline-ruled cards; a ticker of the shop's own words; the closing band printed in the page's light colour",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; the ticker moves slowly",
        keywords=("seni", "galeri", "gallery", "lukisan", "painting", "pameran", "exhibition", "ilustrasi", "illustration", "kedai bunga", "florist", "perfume", "minyak wangi"),
        image_cue="a classical still life of flowers and fruit against a dark painted backdrop",
    ),
    # ----------------------------------------------------------------- sprint
    _s(
        key="litar_limau",
        look="sprint",
        name="Litar Limau",
        feel="athletic, greige and neon lime, fast",
        audience="gyms and personal trainers, futsal and badminton courts, bicycle and running shops, jersey makers and athletes",
        verticals=("services", "clothing", "general"),
        styles=("studio", "bold", "playful"),
        theme="bright",
        palette={"bg": "#CFD1C6", "surface": "#BFC2B5", "text": "#1E2118", "muted": "#3F4337", "accent": "#23261D", "accent_2": "#D2FF00"},
        type={"display": "Oswald", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="slanted condensed capitals in dark olive on a warm grey page, a neon-lime band of the business's own words racing under the first screen, slanted buttons and a lime hazard stripe",
        layout_notes="left-aligned; a floating squared navigation bar; headline first and full width, the photo wide under it; section numbers in a label face; slanted (parallelogram) buttons; lime only as a fill, never as text",
        motion="the headline rises word by word on load; the lime band moves fast; blocks rise as they are reached",
        keywords=("gim", "gym", "fitness", "sukan", "sports", "futsal", "badminton", "basikal", "bicycle", "larian", "running", "jersi", "jersey", "atlet", "personal trainer"),
        image_cue="an athlete mid-movement against a plain light wall, hard daylight, cropped tight",
    ),
    _s(
        key="logistik_kilat",
        look="sprint",
        name="Logistik Kilat",
        feel="industrial black, lime signal, on schedule",
        audience="lorry transport and movers, couriers and fleet operators, warehouses and forklift services that asked for a dark page",
        verticals=("services", "general"),
        styles=("studio", "bold", "minimal"),
        theme="dark",
        palette={"bg": "#0C0D0C", "surface": "#171917", "text": "#F1F3EE", "muted": "#A9AEA4", "accent": "#B8F52E", "accent_2": "#B8F52E"},
        type={"display": "Barlow Condensed", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 700},
        hero_treatment="photo-full-bleed",
        signature_element="slanted condensed capitals in white over a full-screen photograph on near-black, a signal-lime band of the company's own words racing under it, slanted lime buttons and a hazard stripe",
        layout_notes="left-aligned; a floating squared navigation bar; section numbers in a label face; slanted (parallelogram) buttons; services as panels with a lime edge; a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; the lime band moves fast",
        keywords=("logistik", "sewa lori", "transport", "pengangkutan", "movers", "pindah rumah", "kurier", "courier", "gudang", "warehouse", "forklift", "kontena", "fleet"),
        image_cue="a lorry in silhouette against a dusk sky, low angle, wide",
    ),
    _s(
        key="pit_jingga",
        look="sprint",
        name="Pit Jingga",
        feel="pit-lane dark, papaya orange, precise",
        audience="car detailing and coating, tyre and rim shops, car and superbike workshops, karting and motorsport outfits that asked for a dark page",
        verticals=("services", "general"),
        styles=("studio", "bold"),
        theme="dark",
        palette={"bg": "#101216", "surface": "#1B1E24", "text": "#F2F2F0", "muted": "#A7ABB3", "accent": "#FF8A1F", "accent_2": "#FF8A1F"},
        type={"display": "Anton", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="heavy slanted capitals in white over a full-screen photograph on carbon grey-black, a papaya-orange band of the workshop's own words racing under it, slanted orange buttons and a hazard stripe",
        layout_notes="left-aligned; a floating squared navigation bar; section numbers in a label face; slanted (parallelogram) buttons; services as panels with an orange edge; a wordmark the width of the page closes the footer",
        motion="the headline rises word by word on load and the hero photo drifts slower than the page; the orange band moves fast",
        keywords=("kereta", "detailing", "coating", "tinted kereta", "bengkel", "tayar", "tyre", "sport rim", "aksesori kereta", "karting", "motorsport", "superbike", "servis kereta"),
        image_cue="the front wheel and wing of a car in a dark garage, one hard light, close-up",
    ),
    # ------------------------------------------------------------------ block
    _s(
        key="label_merah",
        look="block",
        name="Label Merah",
        feel="pantry label, red and mustard, appetising",
        audience="sambal, spice and sauce makers, kerepek and serunding brands, delis, frozen-food sellers and grocery shops",
        verticals=("food", "general"),
        styles=("studio", "bold", "playful"),
        theme="bright",
        palette={"bg": "#FBF5E7", "surface": "#F3EAD3", "text": "#26160F", "muted": "#62504A", "accent": "#C01E28", "accent_2": "#F5B21A"},
        type={"display": "Anton", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="the page built from rounded colour tiles like a tin label: a mustard-yellow first tile with poster capitals, a red tile for the story, and a round sticker of the shop's name turning on the corner of the photograph",
        layout_notes="left-aligned; floating navigation pill; every section is its own rounded tile with a thin gap between; headline first and full width, the photo under it; products as cream cards on a sand tile; a red word band",
        motion="the headline rises word by word on load; the sticker turns slowly; the word band never stops; tiles rise as they are reached",
        keywords=("sambal botol", "serbuk rempah", "kerepek", "serunding", "sos cili", "jeruk", "kedai runcit", "sejuk beku", "frozen", "ikan bilis", "produk makanan", "makanan tin", "pes masakan"),
        image_cue="jars and tins of the product on a checked cloth with ingredients around, overhead, bright",
    ),
    _s(
        key="kejiranan_cili",
        look="block",
        name="Kejiranan Cili",
        feel="neighbourhood, chilli red on pale lime, sociable",
        audience="neighbourhood cafés and kopitiams, brunch spots and bistros, boutique hotels and hostels",
        verticals=("food", "services", "general"),
        styles=("studio", "playful", "bold"),
        theme="bright",
        palette={"bg": "#F3FBD2", "surface": "#E7F2B8", "text": "#3A0D10", "muted": "#6B4A45", "accent": "#B8232B", "accent_2": "#D8362F"},
        type={"display": "Unbounded", "body": "Figtree", "scale": "1.414 augmented fourth", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="a chilli-red first tile with a wide white headline on a pale lime page, the story on a deeper red tile, and a round sticker of the place's name turning on the corner of the photograph",
        layout_notes="left-aligned; floating navigation pill; every section is its own rounded tile with a thin gap between; headline first and full width, the photo under it; the menu as pale cards on a lime tile; a red word band",
        motion="the headline rises word by word on load; the sticker turns slowly; the word band never stops; tiles rise as they are reached",
        keywords=("kopitiam", "kafe", "cafe", "brunch", "bistro", "hotel butik", "boutique hotel", "hostel", "kejiranan", "rooftop", "roti bakar", "kopi"),
        image_cue="the front of an old shophouse in bright morning light, straight on",
    ),
    _s(
        key="pasar_ceria",
        look="block",
        name="Pasar Ceria",
        feel="friendly, leaf green and blue, clear",
        audience="marketing and research agencies, tuition centres and kindergartens, trainers and consultants who want to look approachable",
        verticals=("services", "general"),
        styles=("studio", "playful", "minimal"),
        theme="bright",
        palette={"bg": "#F6F2E4", "surface": "#FFFFFF", "text": "#1F2A1C", "muted": "#55604F", "accent": "#145FD1", "accent_2": "#8FD860"},
        type={"display": "Outfit", "body": "Hanken Grotesk", "scale": "1.5 perfect fifth", "display_weight": 600},
        hero_treatment="typographic",
        signature_element="a leaf-green first tile with a large friendly sentence-case headline, white tiles on a cream page for the services, one clear blue for buttons and the story tile, and a round sticker of the name turning in the corner",
        layout_notes="left-aligned; floating navigation pill; every section is its own rounded tile with a thin gap between; headline first and full width; services as cream cards on white tiles; a blue word band",
        motion="the headline rises word by word on load; the sticker turns slowly; the word band never stops; tiles rise as they are reached",
        keywords=("agensi", "pemasaran", "marketing", "tuisyen", "tuition", "taska", "tadika", "kelas tambahan", "latihan", "perunding", "consultant", "survey", "kajian"),
        image_cue="a small team around a table with laptops and notes, bright even daylight",
    ),
    _s(
        key="petak_warna",
        look="block",
        name="Petak Warna",
        feel="brand-book, primary blue and yellow, systematic",
        audience="print shops and stationery sellers, design and branding studios, software and app makers",
        verticals=("services", "general", "clothing"),
        styles=("studio", "bold", "minimal"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F4F1EA", "text": "#1E1919", "muted": "#5C5757", "accent": "#0057E5", "accent_2": "#F6C12C"},
        type={"display": "Familjen Grotesk", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 700},
        hero_treatment="typographic",
        signature_element="the page laid out like a brand guideline: a yellow first tile with a bold blue-black headline, a solid blue tile for the story, warm grey tiles for the rest, and a round sticker of the name turning in the corner",
        layout_notes="left-aligned; floating navigation pill; every section is its own rounded tile with a thin gap between; numbered section headings in a round badge; services as white cards on warm grey tiles; a blue word band",
        motion="the headline rises word by word on load; the sticker turns slowly; the word band never stops; tiles rise as they are reached",
        keywords=("percetakan", "printing", "cetak", "alat tulis", "stationery", "reka bentuk", "grafik", "branding", "studio kreatif", "software", "apps", "saas"),
        image_cue="colour swatches, printed cards and a pencil laid out in a grid on a white desk, overhead",
    ),
    _s(
        key="arked_manis",
        look="block",
        name="Arked Manis",
        feel="arcade night, candy pink and yellow, cheeky",
        audience="chocolate and candy makers, brownies, cookies and donut sellers, boba and board-game cafés that asked for a dark page",
        verticals=("food", "bakery", "general"),
        styles=("studio", "playful", "bold"),
        theme="dark",
        palette={"bg": "#1F1830", "surface": "#2A2140", "text": "#FBF4E4", "muted": "#C4B8D4", "accent": "#FF7AD9", "accent_2": "#FFD23F"},
        type={"display": "Bricolage Grotesque", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 800},
        hero_treatment="photo-split",
        signature_element="rounded tiles on a deep aubergine page like an arcade cabinet: a bright yellow first tile with a chunky headline, a candy-pink tile for the story, and a round sticker of the shop's name turning on the corner of the photograph",
        layout_notes="left-aligned; floating navigation pill; every section is its own rounded tile with a thin gap between; headline first and full width, the photo under it; products as dark cards on a plum tile; a pink word band",
        motion="the headline rises word by word on load; the sticker turns slowly; the word band never stops; tiles rise as they are reached",
        keywords=("coklat", "chocolate", "gula-gula", "candy", "brownies", "cookies", "donut", "dessert", "manisan", "boba", "arcade", "board game", "permainan"),
        image_cue="chocolate bars and sweets on a bright plain backdrop, hard flash, playful",
    ),
    # ------------------------------------------------------------------ quiet
    _s(
        key="ruang_sunyi",
        look="quiet",
        name="Ruang Sunyi",
        feel="still, gallery-pale, considered",
        audience="furniture and home décor shops, ceramics and lighting makers, interior stylists and lifestyle stores",
        verticals=("general", "clothing", "services"),
        styles=("studio", "minimal", "elegant"),
        theme="bright",
        palette={"bg": "#F2EFEA", "surface": "#E9E5DE", "text": "#1C1C1A", "muted": "#5F5C56", "accent": "#1C1C1A", "accent_2": "#C4552D"},
        type={"display": "Familjen Grotesk", "body": "Figtree", "scale": "1.25 major third", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="small, calm type and a great deal of empty off-white space: a modest headline beside one photograph that does not fill the screen, hairlines between sections, and one terracotta dot as the only colour",
        layout_notes="left-aligned; a plain top bar with no rule; the headline is small (never poster scale); one ink button and underlined text links; products as photographs with a caption, no card chrome; no band of words and no wordmark",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("perabot", "furniture", "kerusi", "dekorasi", "decor", "seramik", "lampu", "interior", "hiasan dalaman", "lifestyle", "homeware", "langsir"),
        image_cue="a single chair against a pale wall with soft daylight and a long shadow",
    ),
    _s(
        key="dapur_nordik",
        look="quiet",
        name="Dapur Nordik",
        feel="white, exact, restrained",
        audience="tasting-menu and omakase restaurants, chef's tables and supper clubs, specialty coffee bars and artisan bakeries",
        verticals=("food", "bakery"),
        styles=("studio", "minimal", "elegant"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F5F5F3", "text": "#111111", "muted": "#5E5E5E", "accent": "#111111", "accent_2": "#111111"},
        type={"display": "Geist", "body": "Geist", "scale": "1.25 major third", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="black type at reading size on pure white and nothing else: a small headline beside one photograph of a single plate, the menu as a ruled list, and no colour anywhere on the page",
        layout_notes="left-aligned; a plain top bar with no rule; the headline is small (never poster scale); one black button and underlined text links; hairlines between sections; no band of words and no wordmark",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("omakase", "fine dining", "tasting menu", "degustation", "chef's table", "supper club", "specialty coffee", "kopi specialty", "artisan", "sourdough", "fermentasi", "bistro"),
        image_cue="one composed plate on a bare pale table, overhead, soft even daylight",
    ),
    _s(
        key="meja_putih",
        look="quiet",
        name="Meja Putih",
        feel="white-tablecloth, classical, gracious",
        audience="restaurants with reservations, private dining and catering, hi-tea rooms and patisseries",
        verticals=("food", "bakery", "services"),
        styles=("studio", "elegant", "classic"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F4F2EE", "text": "#1F1D1B", "muted": "#625E58", "accent": "#A8322A", "accent_2": "#1F1D1B"},
        type={"display": "Cormorant Garamond", "body": "Hanken Grotesk", "scale": "1.25 major third", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="a fine old-style serif at a modest size on white, one photograph of a single plate with generous margins, underlined text links, and one brick-red button for the booking",
        layout_notes="left-aligned; a plain top bar with no rule; the headline is small (never poster scale); hairlines between sections; the menu as a ruled list with prices in the serif; no band of words and no wordmark",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("private dining", "fine dining", "reservasi", "tempahan meja", "set menu", "hi-tea", "patisserie", "wine pairing", "degustasi", "steakhouse", "brasserie"),
        image_cue="a single plated dish on a white plate from directly above, pale tablecloth",
    ),
    _s(
        key="lumut_malam",
        look="quiet",
        name="Lumut Malam",
        feel="moss-dark, organic, thoughtful",
        audience="herbal, jamu and organic brands, natural skincare, wellness and therapy practices, research-led products that asked for a dark page",
        verticals=("services", "salon", "general"),
        styles=("studio", "minimal", "elegant"),
        theme="dark",
        palette={"bg": "#1B251C", "surface": "#243026", "text": "#EFEBE0", "muted": "#B5B9A8", "accent": "#D8E4B8", "accent_2": "#E8743B"},
        type={"display": "Familjen Grotesk", "body": "Figtree", "scale": "1.25 major third", "display_weight": 500},
        hero_treatment="photo-full-bleed",
        signature_element="small, calm type in warm white on deep moss green (never black), one photograph, hairlines between sections, a pale lichen-green button and a single orange dot as the only bright colour",
        layout_notes="left-aligned; a plain top bar with no rule; the headline is small (never poster scale); one button and underlined text links; products as photographs with a caption, no card chrome; no band of words and no wordmark",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("organik", "organic", "herba", "wellness", "kesihatan", "penyelidikan", "research", "skincare", "natural", "botani", "terapi", "aromaterapi"),
        image_cue="a picnic blanket on grass seen from directly above, dappled light",
    ),
    # -------------------------------------------------------------------- raw
    _s(
        key="rak_terang",
        look="raw",
        name="Rak Terang",
        feel="blunt, white, shop-first",
        audience="bag, sneaker and accessory drops, pre-order and limited-run sellers, gadget and phone shops that want no decoration",
        verticals=("clothing", "general"),
        styles=("studio", "bold", "minimal"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F2F2F2", "text": "#0A0A0A", "muted": "#555555", "accent": "#0000E0", "accent_2": "#00E05A"},
        type={"display": "Archivo Black", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="black capitals at full weight on white, every section boxed in a 2px ink line, links in plain hyperlink blue, one neon-green tag, and a black ticker of the shop's own words under the first screen",
        layout_notes="left-aligned; a ruled top bar with underlined links (no pill); headline first and full width, the photo boxed under it; square boxed buttons that invert on hover; section numbers in a black box; no rounded corner anywhere",
        motion="the headline rises word by word on load; the ticker moves steadily; blocks rise as they are reached",
        keywords=("handbag", "beg tangan", "kasut", "sneakers", "aksesori", "preorder", "pre-order", "limited edition", "kedai online", "online shop", "gadget", "telefon"),
        image_cue="one product on a plain white background, hard flash, straight on",
    ),
    _s(
        key="butik_grunge",
        look="raw",
        name="Butik Grunge",
        feel="black, loud, after-dark",
        audience="streetwear and thrift sellers, denim and vintage shops, band merchandise, tattoo and piercing studios that asked for a dark page",
        verticals=("clothing", "general", "salon"),
        styles=("studio", "bold"),
        theme="dark",
        palette={"bg": "#0B0B0B", "surface": "#171717", "text": "#F7F2EE", "muted": "#A8A29E", "accent": "#FF4545", "accent_2": "#F7F2EE"},
        type={"display": "Anton", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="heavy condensed capitals in off-white on black, every section boxed in a 2px off-white line, one hard red on the prices, and an off-white ticker of the shop's own words under the first screen",
        layout_notes="left-aligned; a ruled top bar with underlined links (no pill); headline first and full width, the photo boxed under it; square boxed buttons that invert on hover; section numbers in a box; no rounded corner anywhere",
        motion="the headline rises word by word on load; the ticker moves steadily; blocks rise as they are reached",
        keywords=("streetwear", "thrift", "bundle", "vintage", "denim", "fesyen", "fashion", "butik", "tattoo", "piercing", "merchandise", "capsule"),
        image_cue="a model in the garment against a grey wall, direct flash, cropped at the knee",
    ),
    # ------------------------------------------------------------------- dial
    _s(
        key="jam_porselin",
        look="dial",
        name="Jam Porselin",
        feel="precise, porcelain-white, jeweller-calm",
        audience="watch and jewellery shops, opticians, engravers, gold and gift counters",
        verticals=("clothing", "services", "general"),
        styles=("studio", "elegant", "classic"),
        theme="bright",
        palette={"bg": "#F7F8FA", "surface": "#FFFFFF", "text": "#14181F", "muted": "#565E6B", "accent": "#1F4B7A", "accent_2": "#A9B8C8"},
        type={"display": "Cormorant Garamond", "body": "Hanken Grotesk", "scale": "1.333 perfect fourth", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="one product photographed inside a white dial with steel-blue minute marks, and a single mark that goes round it once a minute",
        layout_notes="copy beside the photograph, which is always a circle inside a ring of minute marks; a plain top bar with a hairline; centred headings under a small numbered subdial; pill buttons with no arrow; the menu on hairlines with prices in the display face; the story photo round as well",
        motion="the headline rises word by word on load; one mark travels round the ring once a minute; photographs unveil as they are reached",
        keywords=("jam tangan", "watches", "watchmaker", "barang kemas", "jewellery", "jewelry", "cincin", "kedai emas", "cermin mata", "optometri", "engraving"),
        image_cue="one watch or ring lying on white stone, soft side light, centred",
    ),
    _s(
        key="mahogani_loyang",
        look="dial",
        name="Mahogani & Loyang",
        feel="mahogany, brass-lit, club-like",
        audience="leather goods, tailors and barbers with a lounge, premium gift makers and heritage dining that asked for a dark page",
        verticals=("clothing", "general", "services", "food", "salon"),
        styles=("studio", "elegant", "classic"),
        theme="dark",
        palette={"bg": "#241513", "surface": "#33201C", "text": "#F5EFE7", "muted": "#CBBAAB", "accent": "#DDB47A", "accent_2": "#8E3A34"},
        type={"display": "Bodoni Moda", "body": "Hanken Grotesk", "scale": "1.333 perfect fourth", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="a round photograph ringed in brass marks on deep mahogany, prices in the same brass, and the quiet of a members' lounge",
        layout_notes="copy beside the photograph, which is always a circle inside a ring of minute marks; a plain top bar with a hairline; centred headings under a small numbered subdial; pill buttons with no arrow; the menu on hairlines with prices in the display face; the story photo round as well",
        motion="the headline rises word by word on load; one mark travels round the ring once a minute; photographs unveil as they are reached",
        keywords=("barangan kulit", "leather", "tukang jahit", "tailor", "bespoke", "lounge", "premium gift", "hadiah korporat", "heritage dining", "sutera", "songket"),
        image_cue="a leather good or plated dish on dark wood, one warm lamp from the left",
    ),
    _s(
        key="lingkar_sage",
        look="dial",
        name="Lingkar Sage",
        feel="fresh, sage and clay, unhurried",
        audience="facial and nail studios, spas, postnatal care, yoga and physiotherapy rooms",
        verticals=("salon", "services", "general"),
        styles=("studio", "elegant", "minimal"),
        theme="bright",
        palette={"bg": "#F3F5F1", "surface": "#FFFFFF", "text": "#1D2620", "muted": "#55615A", "accent": "#3C6650", "accent_2": "#D09A84"},
        type={"display": "Newsreader", "body": "Hanken Grotesk", "scale": "1.25 major third", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="a round photograph of the treatment room ringed in clay-pink marks on pale sage, with the treatment list on hairlines beneath",
        layout_notes="copy beside the photograph, which is always a circle inside a ring of minute marks; a plain top bar with a hairline; centred headings under a small numbered subdial; pill buttons with no arrow; the menu on hairlines with prices in the display face; the story photo round as well",
        motion="the headline rises word by word on load; one mark travels round the ring once a minute; photographs unveil as they are reached",
        keywords=("facial", "manicure", "pedicure", "postnatal", "berpantang", "fisioterapi", "physiotherapy", "pilates", "rawatan wajah"),
        image_cue="folded towels, a leaf and a ceramic bowl on pale stone, daylight",
    ),
    _s(
        key="dulang_putih",
        look="dial",
        name="Dulang Putih",
        feel="clean, plate-shaped, appetising",
        audience="rice and noodle shops, cafes and cake counters whose food is best seen from above",
        verticals=("food", "bakery"),
        styles=("studio", "minimal", "playful", "classic"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F6F2EE", "text": "#231815", "muted": "#66564F", "accent": "#A63C18", "accent_2": "#F0A94B"},
        type={"display": "Bricolage Grotesque", "body": "Figtree", "scale": "1.333 perfect fourth", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="the best-selling dish seen from above in a perfect circle, the plate itself becoming a dial with orange marks round it",
        layout_notes="copy beside the photograph, which is always a circle inside a ring of minute marks; a plain top bar with a hairline; centred headings under a small numbered subdial; pill buttons with no arrow; the menu on hairlines with prices in the display face; the story photo round as well",
        motion="the headline rises word by word on load; one mark travels round the ring once a minute; photographs unveil as they are reached",
        keywords=("dulang", "nasi campur", "bubur", "mee kari", "rice bowl", "poke"),
        image_cue="one plated dish from directly above on a white table, bright daylight, the plate filling the frame",
    ),
    _s(
        key="pinggan_malam",
        look="dial",
        name="Pinggan Malam",
        feel="bottle-green, candle-gold, supper-time",
        audience="supper spots, grills and dessert bars that asked for a dark page",
        verticals=("food", "bakery"),
        styles=("studio", "bold", "elegant"),
        theme="dark",
        palette={"bg": "#0F1B17", "surface": "#192722", "text": "#EFF2EA", "muted": "#AEBBB2", "accent": "#EDB850", "accent_2": "#4B8C72"},
        type={"display": "Familjen Grotesk", "body": "Figtree", "scale": "1.333 perfect fourth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="one dish from above glowing in a round frame on bottle green, ringed with gold marks like a clock at supper hour",
        layout_notes="copy beside the photograph, which is always a circle inside a ring of minute marks; a plain top bar with a hairline; centred headings under a small numbered subdial; pill buttons with no arrow; the menu on hairlines with prices in the display face; the story photo round as well",
        motion="the headline rises word by word on load; one mark travels round the ring once a minute; photographs unveil as they are reached",
        keywords=("supper", "lewat malam", "panggang", "dessert bar", "satay", "char kuey teow", "claypot"),
        image_cue="one dish from directly above on a dark green table, low warm light",
    ),
    # ------------------------------------------------------------------ plate
    _s(
        key="herbarium",
        look="plate",
        name="Herbarium",
        feel="botanical, pressed-flower, patient",
        audience="plant nurseries, florists, herbal and jamu makers, natural soap and tea sellers",
        verticals=("general", "services", "salon", "food"),
        styles=("studio", "classic", "elegant", "minimal"),
        theme="bright",
        palette={"bg": "#F1F3EE", "surface": "#FFFFFF", "text": "#1E231C", "muted": "#586053", "accent": "#38603A", "accent_2": "#B9542F"},
        type={"display": "Newsreader", "body": "Hanken Grotesk", "scale": "1.25 major third", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="each photograph mounted on card with paper corners like a pressed plant, headings in the margin labelled Fig. 1, Fig. 2, one rust-red on the arrows",
        layout_notes="copy beside a mounted photograph with four paper corners; headings stay in the left margin on a wide screen while the content scrolls beside them; sections numbered Fig. 1, Fig. 2; the story runs down a dated line with a point per paragraph; square buttons; no band of words",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("nurseri", "nursery", "pokok", "tanaman", "bunga", "florist", "jamu", "herba", "herbal", "sabun", "teh herba"),
        image_cue="a single leaf or flower stem laid flat on off-white paper, soft shadow",
    ),
    _s(
        key="ruang_artifak",
        look="plate",
        name="Ruang Artifak",
        feel="gallery-grey, hand-made, attentive",
        audience="wood carvers, potters, batik and rattan makers, antique and souvenir sellers",
        verticals=("general", "clothing", "services"),
        styles=("studio", "classic", "minimal", "elegant"),
        theme="bright",
        palette={"bg": "#F5F5F3", "surface": "#E9E9E5", "text": "#1F1F1C", "muted": "#5C5C55", "accent": "#8A2F20", "accent_2": "#2F4C5E"},
        type={"display": "Instrument Serif", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="one hand-made object shown as a museum piece, mounted on grey card with ink-black corners, and the maker's story running down a dated line",
        layout_notes="copy beside a mounted photograph with four paper corners; headings stay in the left margin on a wide screen while the content scrolls beside them; sections numbered Fig. 1, Fig. 2; the story runs down a dated line with a point per paragraph; square buttons; no band of words",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("kraftangan", "handmade", "ukiran", "tembikar", "pottery", "ceramic", "perabot rotan", "barang antik", "cenderahati", "souvenir", "batik", "anyaman"),
        image_cue="one hand-made object on a grey plinth, plain grey wall, single soft light",
    ),
    _s(
        key="katalog_biru",
        look="plate",
        name="Katalog Biru",
        feel="orderly, white and cobalt, well-labelled",
        audience="stationery and book shops, hardware and spare-part counters, fashion basics, print shops",
        verticals=("general", "clothing", "services"),
        styles=("studio", "minimal", "bold"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F0F3F8", "text": "#10141C", "muted": "#535B69", "accent": "#1C3FAA", "accent_2": "#E4572E"},
        type={"display": "Geist", "body": "Geist", "scale": "1.25 major third", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="a reference catalogue: products mounted on pale blue card, headings standing in the margin, prices in a typewriter face",
        layout_notes="copy beside a mounted photograph with four paper corners; headings stay in the left margin on a wide screen while the content scrolls beside them; sections numbered Fig. 1, Fig. 2; the story runs down a dated line with a point per paragraph; square buttons; no band of words",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("alat tulis", "stationery", "kedai buku", "bookshop", "spare part", "alat ganti", "hardware", "percetakan", "printing", "katalog", "borong"),
        image_cue="one product laid flat on white with a clean edge shadow, straight from above",
    ),
    _s(
        key="resipi_pusaka",
        look="plate",
        name="Resipi Pusaka",
        feel="heirloom, hand-kept, homely",
        audience="family recipes, kuih and biscuit makers, home bakers, sambal and pickle jars",
        verticals=("food", "bakery"),
        styles=("studio", "classic", "elegant"),
        theme="bright",
        palette={"bg": "#FBF7F5", "surface": "#F1E9E5", "text": "#2A1C18", "muted": "#6A5650", "accent": "#A3341F", "accent_2": "#5B6B3E"},
        type={"display": "Fraunces", "body": "Hanken Grotesk", "scale": "1.333 perfect fourth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="the dish as a photograph kept in a family album, held by paper corners, with the family's story as points down a line",
        layout_notes="copy beside a mounted photograph with four paper corners; headings stay in the left margin on a wide screen while the content scrolls beside them; sections numbered Fig. 1, Fig. 2; the story runs down a dated line with a point per paragraph; square buttons; no band of words",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("resipi", "warisan", "kuih", "biskut raya", "homemade", "buatan sendiri", "turun temurun", "nenek", "buah jeruk", "kek lapis"),
        image_cue="a plate of kuih on an old wooden table, window light, slightly from above",
    ),
    _s(
        key="almari_malam",
        look="plate",
        name="Almari Malam",
        feel="velvet-dark, collected, intimate",
        audience="vintage and antique sellers, perfumers, batik and kebaya houses that asked for a dark page",
        verticals=("clothing", "general", "services"),
        styles=("studio", "elegant", "classic"),
        theme="dark",
        palette={"bg": "#1A1A23", "surface": "#262632", "text": "#EEE9DF", "muted": "#B5B1B0", "accent": "#E3BC90", "accent_2": "#7896B0"},
        type={"display": "Newsreader", "body": "Hanken Grotesk", "scale": "1.333 perfect fourth", "display_weight": 400},
        hero_treatment="photo-split",
        signature_element="an unlit cabinet: each piece mounted with pale corners on blue-black, headings in the margin, one apricot on the prices",
        layout_notes="copy beside a mounted photograph with four paper corners; headings stay in the left margin on a wide screen while the content scrolls beside them; sections numbered Fig. 1, Fig. 2; the story runs down a dated line with a point per paragraph; square buttons; no band of words",
        motion="the headline rises word by word on load; photographs unveil as they are reached; nothing else moves",
        keywords=("vintage", "barang antik", "antique", "kebaya", "batik", "minyak wangi", "perfume", "koleksi", "collectible", "heirloom"),
        image_cue="one garment or bottle on a dark blue cloth, single soft light from above",
    ),
    # ----------------------------------------------------------------- cinema
    _s(
        key="tayangan_perdana",
        look="cinema",
        name="Tayangan Perdana",
        feel="premiere-night, black and red, confident",
        audience="photographers, videographers and production houses, event crews, steak and burger houses that asked for a dark page",
        verticals=("services", "general", "food", "clothing"),
        styles=("studio", "bold", "elegant"),
        theme="dark",
        palette={"bg": "#0A0A0B", "surface": "#161618", "text": "#F3EFE6", "muted": "#ACA79E", "accent": "#F0575B", "accent_2": "#F3EFE6"},
        type={"display": "Oswald", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 600},
        hero_treatment="photo-full-bleed",
        signature_element="the business opens like a film: one photograph between two black bars with the headline as its title card, then a perforated strip of the shop's own words",
        layout_notes="centred; the hero photograph between black bars or on a perforated strip at 2.39:1; section numbers in a film-leader circle; prices and opening hours set as credits, label right-aligned against value; flat rectangular buttons; the strip carries the shop's own words",
        motion="the headline rises word by word on load; the strip runs slowly sideways; a full-bleed photo drifts slower than the page",
        avoid=_CINEMA_AVOID,
        keywords=("fotografi", "photography", "photographer", "videografi", "videography", "production house", "produksi", "filem", "pawagam", "rakaman", "drone"),
        image_cue="a wide cinematic scene of the work being done, low light, one strong backlight",
    ),
    _s(
        key="wayang_pacak",
        look="cinema",
        name="Wayang Pacak",
        feel="open-air, paper-white, nostalgic",
        audience="old-school eateries and snack stalls, popcorn and drinks sellers, community events, retro shops",
        verticals=("food", "general", "services"),
        styles=("studio", "classic", "playful", "bold"),
        theme="bright",
        palette={"bg": "#F5F1E8", "surface": "#FFFFFF", "text": "#1F1A17", "muted": "#5F564E", "accent": "#B3271E", "accent_2": "#1F7470"},
        type={"display": "Barlow Condensed", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="a village film night: a wide picture on a dark perforated strip, tall red-and-ink capitals, and the prices rolling as credits",
        layout_notes="centred; the hero photograph between black bars or on a perforated strip at 2.39:1; section numbers in a film-leader circle; prices and opening hours set as credits, label right-aligned against value; flat rectangular buttons; the strip carries the shop's own words",
        motion="the headline rises word by word on load; the strip runs slowly sideways; a full-bleed photo drifts slower than the page",
        avoid=_CINEMA_AVOID,
        keywords=("retro", "nostalgia", "zaman dulu", "popcorn", "kopitiam", "pasar malam", "jajan", "old school", "karnival", "fun fair"),
        image_cue="a busy stall front in the evening seen straight on and very wide",
    ),
    _s(
        key="layar_senja",
        look="cinema",
        name="Layar Senja",
        feel="deep teal, amber, wide-screen",
        audience="resort and homestay owners, boutique hotels, seaside dining, makeup artists that asked for a dark page",
        verticals=("services", "food", "salon", "clothing", "general"),
        styles=("studio", "elegant", "playful"),
        theme="dark",
        palette={"bg": "#0D2226", "surface": "#173237", "text": "#F2ECE0", "muted": "#B1BFBC", "accent": "#F4AD66", "accent_2": "#4C9A97"},
        type={"display": "Instrument Serif", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 400},
        hero_treatment="photo-full-bleed",
        signature_element="dusk on a wide screen: one photograph between black bars on deep teal, the headline in a large soft serif, amber on every price",
        layout_notes="centred; the hero photograph between black bars or on a perforated strip at 2.39:1; section numbers in a film-leader circle; prices and opening hours set as credits, label right-aligned against value; flat rectangular buttons; the strip carries the shop's own words",
        motion="the headline rises word by word on load; the strip runs slowly sideways; a full-bleed photo drifts slower than the page",
        avoid=_CINEMA_AVOID,
        keywords=("homestay", "chalet", "boutique hotel", "seaside", "tepi pantai", "sunset", "senja", "rooftop"),
        image_cue="a wide view at dusk with one warm light in it, horizon low in the frame",
    ),
    _s(
        key="tirai_putih",
        look="cinema",
        name="Tirai Putih",
        feel="bridal-white, wine-red, composed",
        audience="wedding planners, bridal and pelamin studios, florists, portrait photographers",
        verticals=("services", "salon", "clothing", "general"),
        styles=("studio", "elegant", "minimal", "classic"),
        theme="bright",
        palette={"bg": "#FAFAFA", "surface": "#F0EFEF", "text": "#161214", "muted": "#5E5659", "accent": "#7F1F40", "accent_2": "#D8A7B1"},
        type={"display": "Cormorant Garamond", "body": "Hanken Grotesk", "scale": "1.618 golden ratio", "display_weight": 500},
        hero_treatment="photo-split",
        signature_element="a wedding film's opening frame: one very wide photograph on a dark strip, a large serif title in ink, and the packages listed as credits",
        layout_notes="centred; the hero photograph between black bars or on a perforated strip at 2.39:1; section numbers in a film-leader circle; prices and opening hours set as credits, label right-aligned against value; flat rectangular buttons; the strip carries the shop's own words",
        motion="the headline rises word by word on load; the strip runs slowly sideways; a full-bleed photo drifts slower than the page",
        avoid=_CINEMA_AVOID,
        keywords=("perkahwinan", "wedding", "pengantin", "bridal", "pelamin", "nikah", "andaman", "kad kahwin", "pre-wedding", "hantaran"),
        image_cue="a couple or a decorated dais seen very wide, white fabric, even daylight",
    ),
    # ------------------------------------------------------------------ atlas
    _s(
        key="denai_hijau",
        look="atlas",
        name="Denai Hijau",
        feel="outdoorsy, forest-green, trail-marked",
        audience="tour guides, campsites, hiking and ATV operators, farm visits, team-building organisers",
        verticals=("services", "general"),
        styles=("studio", "playful", "bold"),
        theme="bright",
        palette={"bg": "#F3F6F0", "surface": "#FFFFFF", "text": "#17231B", "muted": "#52604F", "accent": "#24613F", "accent_2": "#F0803C"},
        type={"display": "Bricolage Grotesque", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="contour lines of a hill behind the headline, a photograph in a chequered map frame, and every section a numbered stop on a dotted trail",
        layout_notes="left-aligned under a floating pill bar; headline first and full width, the photograph under it in a chequered map frame; contour lines behind the first screen and the closing band; each section is a numbered stop on a dotted route",
        motion="the headline rises word by word on load; the route band moves slowly; blocks rise as they are reached",
        keywords=("hiking", "mendaki", "camping", "perkhemahan", "tapak khemah", "campsite", "glamping", "atv", "tour guide", "pelancongan", "team building", "air terjun", "waterfall"),
        image_cue="a trail or campsite in green hills, morning light, seen from slightly above",
    ),
    _s(
        key="carta_laut",
        look="atlas",
        name="Carta Laut",
        feel="sea-chart blue, breezy, trustworthy",
        audience="boat and island trips, fishing charters, diving schools, seafood restaurants by the water",
        verticals=("services", "food", "general"),
        styles=("studio", "classic", "minimal", "bold"),
        theme="bright",
        palette={"bg": "#F1F7FA", "surface": "#FFFFFF", "text": "#0E2A38", "muted": "#4A6170", "accent": "#0B5C7D", "accent_2": "#F4BC3F"},
        type={"display": "Familjen Grotesk", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="depth lines of a sea chart behind the headline, a photograph in a chequered chart border, and a yellow route band running under it",
        layout_notes="left-aligned under a floating pill bar; headline first and full width, the photograph under it in a chequered map frame; contour lines behind the first screen and the closing band; each section is a numbered stop on a dotted route",
        motion="the headline rises word by word on load; the route band moves slowly; blocks rise as they are reached",
        keywords=("sewa bot", "boat", "island hopping", "memancing", "fishing", "snorkeling", "diving", "scuba", "jeti", "jetty", "seafood", "ikan bakar", "makanan laut"),
        image_cue="a boat or a jetty on clear water seen from above, bright midday",
    ),
    _s(
        key="laluan_rasa",
        look="atlas",
        name="Laluan Rasa",
        feel="street-side, chilli-red, on the move",
        audience="food trucks, delivery kitchens, caterers and stalls that move from place to place",
        verticals=("food", "bakery"),
        styles=("studio", "playful", "bold"),
        theme="bright",
        palette={"bg": "#FFFAF3", "surface": "#FFFFFF", "text": "#2A1A12", "muted": "#6B574C", "accent": "#C2361C", "accent_2": "#23805F"},
        type={"display": "Rubik", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="a food crawl drawn as a map: the menu, the story and the address are numbered stops joined by a dotted line, with contour rings like steam behind the headline",
        layout_notes="left-aligned under a floating pill bar; headline first and full width, the photograph under it in a chequered map frame; contour lines behind the first screen and the closing band; each section is a numbered stop on a dotted route",
        motion="the headline rises word by word on load; the route band moves slowly; blocks rise as they are reached",
        keywords=("food truck", "trak makanan", "foodtruck", "katering", "catering", "gerai", "delivery area", "penghantaran", "roti john", "takoyaki"),
        image_cue="a food truck or stall window with a hand passing out a dish, daylight",
    ),
    _s(
        key="ekspedisi_malam",
        look="atlas",
        name="Ekspedisi Malam",
        feel="midnight-navy, star-yellow, adventurous",
        audience="travel and umrah agencies, outdoor gear, overlanding and motorcycle shops that asked for a dark page",
        verticals=("services", "general", "clothing"),
        styles=("studio", "bold", "minimal"),
        theme="dark",
        palette={"bg": "#0C1A2B", "surface": "#15283E", "text": "#EBF1F6", "muted": "#A9B8C6", "accent": "#FFCB5C", "accent_2": "#3B8F97"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.5 perfect fifth", "display_weight": 600},
        hero_treatment="photo-full-bleed",
        signature_element="a night chart: contour lines in pale blue on navy, a yellow dotted route, and numbered stops from the packages to the address",
        layout_notes="left-aligned under a floating pill bar; headline first and full width, the photograph under it in a chequered map frame; contour lines behind the first screen and the closing band; each section is a numbered stop on a dotted route",
        motion="the headline rises word by word on load; the route band moves slowly; blocks rise as they are reached",
        keywords=("travel", "umrah", "agensi pelancongan", "pakej percutian", "overland", "4x4", "motosikal", "outdoor gear", "ekspedisi", "adventure"),
        image_cue="mountains or a road under a clear night sky, one light in the distance",
    ),
    # ------------------------------------------------------------------ pulse
    _s(
        key="rentak_elektrik",
        look="pulse",
        name="Rentak Elektrik",
        feel="charcoal, coral and mint, switched-on",
        audience="app and web developers, event sound and lighting crews, DJs, motion studios, e-sports rooms",
        verticals=("services", "general", "clothing"),
        styles=("studio", "bold", "playful"),
        theme="dark",
        palette={"bg": "#151515", "surface": "#202020", "text": "#F5F2EC", "muted": "#ADA8A0", "accent": "#FF7461", "accent_2": "#5BE3C8"},
        type={"display": "Geist", "body": "Geist", "scale": "1.618 golden ratio", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="an instrument, not a brochure: a segmented mint-and-coral ring turning behind the headline and a playhead that travels a ruler as each section is read",
        layout_notes="left-aligned under a floating bar; headline first and full width, the photograph wide beneath it; a dot field and a segmented ring behind the first screen; every section opens on a ruler with a playhead; the closing band is a rounded block in the accent",
        motion="the ring turns slowly, the bars in the word band beat, and the playhead travels along each ruler as the section is scrolled",
        keywords=("web developer", "app developer", "pembangunan aplikasi", "sound system", "pa system", "lighting", "deejay", "motion graphic", "animasi", "animation", "esports", "e-sports"),
        image_cue="equipment with small coloured lights in a dark room, close and sharp",
    ),
    _s(
        key="rentak_siang",
        look="pulse",
        name="Rentak Siang",
        feel="bright, violet and orange, encouraging",
        audience="music, dance and coding classes, tuition centres, kindergartens, creative agencies",
        verticals=("services", "general"),
        styles=("studio", "playful", "bold", "minimal"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F5F4FA", "text": "#14131A", "muted": "#5A5866", "accent": "#4B32D6", "accent_2": "#FF8552"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="a violet-and-orange ring turning behind a very large headline, a dot field like graph paper, and the programme set out along a timeline",
        layout_notes="left-aligned under a floating bar; headline first and full width, the photograph wide beneath it; a dot field and a segmented ring behind the first screen; every section opens on a ruler with a playhead; the closing band is a rounded block in the accent",
        motion="the ring turns slowly, the bars in the word band beat, and the playhead travels along each ruler as the section is scrolled",
        keywords=("kelas muzik", "music class", "piano", "gitar", "kelas tarian", "dance class", "coding", "tuisyen", "tuition", "pusat tuisyen", "tadika", "bengkel seni"),
        image_cue="students or hands at an instrument or keyboard, bright room, plain wall",
    ),
    _s(
        key="rentak_buah",
        look="pulse",
        name="Rentak Buah",
        feel="juicy, berry and mango, quick",
        audience="boba, juice and smoothie bars, ice-cream and waffle counters, frozen snacks",
        verticals=("food", "bakery"),
        styles=("studio", "playful", "bold"),
        theme="bright",
        palette={"bg": "#FFF9F7", "surface": "#FFFFFF", "text": "#2A1018", "muted": "#6D505A", "accent": "#C4205A", "accent_2": "#FFB02E"},
        type={"display": "Outfit", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="a mango-and-berry ring turning like a blender behind a very large headline, with little beating bars between the shop's own words",
        layout_notes="left-aligned under a floating bar; headline first and full width, the photograph wide beneath it; a dot field and a segmented ring behind the first screen; every section opens on a ruler with a playhead; the closing band is a rounded block in the accent",
        motion="the ring turns slowly, the bars in the word band beat, and the playhead travels along each ruler as the section is scrolled",
        keywords=("boba", "bubble tea", "juice", "smoothie", "aiskrim", "ice cream", "waffle", "milkshake", "slurpee", "soft serve", "coconut shake"),
        image_cue="one tall colourful drink against a plain pale backdrop, hard bright light",
    ),
    _s(
        key="denyut_aktif",
        look="pulse",
        name="Denyut Aktif",
        feel="energetic, court-green and lime, clear",
        audience="gyms, personal trainers, badminton and futsal courts, physiotherapy and sports recovery",
        verticals=("services", "salon", "general"),
        styles=("studio", "bold", "minimal"),
        theme="bright",
        palette={"bg": "#F1F4F0", "surface": "#FFFFFF", "text": "#101814", "muted": "#505C55", "accent": "#0A6B4F", "accent_2": "#A8D81C"},
        type={"display": "Familjen Grotesk", "body": "Figtree", "scale": "1.618 golden ratio", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="a lime activity ring turning behind the headline, and each section opened by a ruler with a green playhead like an interval timer",
        layout_notes="left-aligned under a floating bar; headline first and full width, the photograph wide beneath it; a dot field and a segmented ring behind the first screen; every section opens on a ruler with a playhead; the closing band is a rounded block in the accent",
        motion="the ring turns slowly, the bars in the word band beat, and the playhead travels along each ruler as the section is scrolled",
        keywords=("gimnasium", "gymnasium", "fitness", "personal trainer", "senaman", "workout", "badminton", "futsal", "crossfit", "zumba", "pusat sukan", "sports recovery"),
        image_cue="an athlete mid-movement against a plain wall, bright side light",
    ),
    # ----------------------------------------------------------------- window
    _s(
        key="desktop_klasik",
        look="window",
        name="Desktop Klasik",
        feel="helpful, white and royal blue, familiar",
        audience="computer and phone repair, printing and photostat shops, CCTV and network installers, tuition by screen",
        verticals=("services", "general"),
        styles=("studio", "playful", "minimal", "classic"),
        theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F1F2F6", "text": "#111318", "muted": "#545966", "accent": "#1F3FD6", "accent_2": "#F5B921"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.333 perfect fourth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="the page as an old computer desktop: a headline window with a blue title bar, the photo in a yellow-barred window lying half over it",
        layout_notes="every section is a bordered window with a coloured, numbered title bar on a dotted desktop; the photo window lies half over the headline window; a ruled menu bar (no pill); boxed buttons with a hard edge; section headings left-aligned",
        motion="the headline rises word by word on load; the ticker moves steadily; windows' contents rise as they are reached; buttons press down when clicked",
        avoid=_WINDOW_AVOID,
        keywords=("komputer", "computer", "laptop", "repair pc", "format laptop", "photostat", "cctv", "pasang wifi", "networking", "software", "baiki telefon"),
        image_cue="a technician's hands opening a laptop on a clean white desk, from above",
    ),
    _s(
        key="tetingkap_gula",
        look="window",
        name="Tetingkap Gula",
        feel="sugary, pink and mint, cheeky",
        audience="cupcake and cookie sellers, nail artists, kids' clothes, stickers and handmade accessories",
        verticals=("bakery", "food", "salon", "clothing", "general"),
        styles=("studio", "playful"),
        theme="bright",
        palette={"bg": "#FFF9FB", "surface": "#FFEFF5", "text": "#2A1530", "muted": "#6B5270", "accent": "#B0307F", "accent_2": "#9BE3D0"},
        type={"display": "Fredoka", "body": "Figtree", "scale": "1.333 perfect fourth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="a candy-coloured desktop: pink title bars, a mint one on the photo window, and rounded headlines, like a game from childhood",
        layout_notes="every section is a bordered window with a coloured, numbered title bar on a dotted desktop; the photo window lies half over the headline window; a ruled menu bar (no pill); boxed buttons with a hard edge; section headings left-aligned",
        motion="the headline rises word by word on load; the ticker moves steadily; windows' contents rise as they are reached; buttons press down when clicked",
        avoid=_WINDOW_AVOID,
        keywords=("cupcake", "cookies", "macaron", "donut", "doughnut", "nail art", "kawaii", "sticker pack", "keychain", "baju kanak", "kids wear", "scrunchie"),
        image_cue="small sweets or accessories scattered on a pastel sheet, from above, flash",
    ),
    _s(
        key="kaunter_piksel",
        look="window",
        name="Kaunter Piksel",
        feel="sunny, tomato and sky, arcade-snack",
        audience="burger, fried chicken and ramen counters, board-game cafes, lunch-box sellers",
        verticals=("food", "general"),
        styles=("studio", "playful", "bold"),
        theme="bright",
        palette={"bg": "#FFFEF8", "surface": "#FFFFFF", "text": "#1D1712", "muted": "#62574D", "accent": "#C8321E", "accent_2": "#5BB8E0"},
        type={"display": "Bricolage Grotesque", "body": "Figtree", "scale": "1.333 perfect fourth", "display_weight": 800},
        hero_treatment="photo-split",
        signature_element="ordering lunch on an old computer: a tomato-red title bar on every window, the dish in a sky-blue one, and prices in a typewriter face",
        layout_notes="every section is a bordered window with a coloured, numbered title bar on a dotted desktop; the photo window lies half over the headline window; a ruled menu bar (no pill); boxed buttons with a hard edge; section headings left-aligned",
        motion="the headline rises word by word on load; the ticker moves steadily; windows' contents rise as they are reached; buttons press down when clicked",
        avoid=_WINDOW_AVOID,
        keywords=("burger", "fried chicken", "ramen", "board game", "bento", "lunch box", "hotdog", "korean food", "corndog", "game cafe"),
        image_cue="a burger or bento on a plain bright table, straight on, hard flash",
    ),
    _s(
        key="fosfor_hijau",
        look="window",
        name="Fosfor Hijau",
        feel="phosphor-green, after-hours, knowing",
        audience="PC builders, cyber cafes, data recovery, electronics hobby shops and coffee for night owls that asked for a dark page",
        verticals=("services", "general", "food"),
        styles=("studio", "bold", "minimal"),
        theme="dark",
        palette={"bg": "#08150D", "surface": "#102318", "text": "#DDF6E2", "muted": "#9DBDA6", "accent": "#56E584", "accent_2": "#FFBE5C"},
        type={"display": "Space Grotesk", "body": "Figtree", "scale": "1.333 perfect fourth", "display_weight": 600},
        hero_treatment="photo-split",
        signature_element="an old terminal after midnight: green-barred windows on near-black green, amber on the photo window, everything labelled in a typewriter face",
        layout_notes="every section is a bordered window with a coloured, numbered title bar on a dotted desktop; the photo window lies half over the headline window; a ruled menu bar (no pill); boxed buttons with a hard edge; section headings left-aligned",
        motion="the headline rises word by word on load; the ticker moves steadily; windows' contents rise as they are reached; buttons press down when clicked",
        avoid=_WINDOW_AVOID,
        keywords=("custom pc", "gaming pc", "cyber cafe", "siber kafe", "data recovery", "elektronik", "electronics", "arduino", "mechanical keyboard", "konsol"),
        image_cue="a computer or circuit board lit only by its own screen, dark room",
    ),
    _s(
        key="malam_vapor",
        look="window",
        name="Malam Vapor",
        feel="violet, cyan and pink, late-night",
        audience="thrift and streetwear drops, sneaker cleaners, toy and card collectors, dessert bars that asked for a dark page",
        verticals=("clothing", "general", "services", "food", "bakery"),
        styles=("studio", "playful", "bold"),
        theme="dark",
        palette={"bg": "#1B1436", "surface": "#281E4B", "text": "#F4F0FF", "muted": "#BBB2D6", "accent": "#7FE8F3", "accent_2": "#FF8ACD"},
        type={"display": "Rubik", "body": "Figtree", "scale": "1.333 perfect fourth", "display_weight": 700},
        hero_treatment="photo-split",
        signature_element="a violet desktop at two in the morning: cyan title bars, a pink one on the photo window, and hard-edged buttons that press down",
        layout_notes="every section is a bordered window with a coloured, numbered title bar on a dotted desktop; the photo window lies half over the headline window; a ruled menu bar (no pill); boxed buttons with a hard edge; section headings left-aligned",
        motion="the headline rises word by word on load; the ticker moves steadily; windows' contents rise as they are reached; buttons press down when clicked",
        avoid=_WINDOW_AVOID,
        keywords=("sneaker cleaning", "cuci kasut", "trading card", "kad pokemon", "mainan", "toys", "figurine", "streetwear", "baju bundle", "thrift", "y2k", "anime"),
        image_cue="one product under pink and blue light against a plain wall",
    ),
)


# ============================================================================
# DEPTH DIRECTIONS
#
# Directions drawn for the twenty studio looks that are built in depth
# (``sections/studio_depth.py``): perspective, layers at different
# distances that slide past each other as the pointer moves, tiles and
# slabs with a thickness, a picture that turns to face the reader as the
# page is scrolled. Each look is an original drawn in the manner of one
# kind of immersive, award-list site (a small world to explore, a sheet of
# ice, a turntable for one product, a temple, a night sky, a gallery wall):
# none carries another brand's name, mark, artwork or exact palette, and
# none needs a 3D engine: everything is a stylesheet and thirty lines of
# script, and stands still for a visitor who asked for less motion.
# ============================================================================

#: A tile, a block or a letter with a thickness has a hard edge; a soft
#: shadow is still out.
_EDGE_AVOID = tuple(a for a in _STUDIO_AVOID if a != "a drop shadow on anything") + (
    "a soft or blurred shadow",
)
#: A glow is the whole point of these; a grey drop shadow is still out.
_GLOW_AVOID = tuple(a for a in _STUDIO_AVOID if a != "a drop shadow on anything") + (
    "a grey drop shadow under a card",
    "more than one glow on a screen",
)

#: What every direction of a look shares: how the hero is built, the layout
#: note the composer reads, how the page moves, what it must not do.
_DEPTH_LOOK: Dict[str, Dict[str, object]] = {
    "orbit": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph is a round world beside the headline, a tilted orbit ring around it and a small moon going round; a floating pill navigation; round numbered section marks with their own orbit; a quiet band of the merchant's words; section headings left-aligned",
        "motion": "the headline rises word by word on load; the moon goes round its orbit; the world and its ring shift a little against each other with the pointer; sections rise as they are reached",
    },
    "frost": {
        "hero_treatment": "photo-split",
        "layout_notes": "headline first at full width on a sheet of ice with two cracks, the photograph wide beneath it with two corners cut off, a second block behind it and a frosted pane floating in front; cut corners on every card and button; labels in a typewriter face; section headings left-aligned",
        "motion": "the headline rises word by word on load; fine dust comes down behind it; the block, the pane and the picture turn a few degrees with the pointer, each at its own distance; sections rise as they are reached",
    },
    "fluid": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph sits in a slow-moving blob beside the headline, a filled blob behind it and an outlined one in front; a floating pill navigation; blob-shaped section numbers; a full-colour band of the merchant's words; section headings left-aligned",
        "motion": "the headline rises word by word on load; the three blobs change shape slowly and slide past each other with the pointer; the band moves steadily; sections rise as they are reached",
    },
    "expand": {
        "hero_treatment": "photo-split",
        "layout_notes": "headline first at poster scale, the photograph a wide rounded panel beneath it that lies back in perspective; plus-sign section numbers; every other section a rounded panel; a rounded closing block with a margin; section headings left-aligned",
        "motion": "the headline rises word by word on load; the photograph panel rises from lying back to upright and grows to full width as the page is scrolled; a card leans back a little under the pointer; sections rise as they are reached",
    },
    "iso": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph is the top tile of a stack of three seen from above and to one side, on a floor grid, beside the headline; cube section marks; ink-bordered cards and buttons with a hard thickness that press down; a full-colour band; section headings left-aligned",
        "motion": "the headline rises word by word on load; the tiles float up and down on the stack and the stack turns a little with the pointer; buttons press down when clicked; sections rise as they are reached",
        "avoid": _EDGE_AVOID,
    },
    "stage": {
        "hero_treatment": "photo-split",
        "layout_notes": "everything centred: the headline, then the photograph standing upright on a round podium of rings under a cone of light; a plain navigation bar; ruled section numbers; a thin band of small tracked capitals; section headings centred",
        "motion": "the headline rises word by word on load; the photograph turns slowly from side to side on its podium like a product on a turntable, and further with the pointer; sections rise as they are reached",
    },
    "hud": {
        "hero_treatment": "photo-split",
        "layout_notes": "headline first at full width on a fine grid, the photograph wide beneath it with two corners cut off, scan lines across it and two corner brackets floating in front; labels in a typewriter face; corner brackets on every card; cut-cornered buttons; section headings left-aligned",
        "motion": "the headline rises word by word on load and leaves a ghost in the second colour as the pointer moves; a beam of light runs down the grid; the frame tilts with the pointer and its brackets float above it; sections rise as they are reached",
    },
    "relic": {
        "hero_treatment": "photo-split",
        "layout_notes": "everything centred in tracked capitals: the headline, then the photograph between two fluted columns under a row of stepped battlements; roman-numeral section numbers; every band of the page crowned with battlements in its own colour; section headings centred",
        "motion": "the headline rises word by word on load; the columns stand nearer than the photograph and slide across it as the pointer moves; the band of capitals moves slowly; sections rise as they are reached",
    },
    "cosmos": {
        "hero_treatment": "photo-split",
        "layout_notes": "headline first at full width over three layers of stars, the photograph beneath it as the lit edge of a planet coming up over the bottom of the screen, a thin rim of light and a small moon above it; star-marked section numbers and labels in a typewriter face; a floating pill navigation; section headings left-aligned",
        "motion": "the headline rises word by word on load; the far stars drift, the near ones slide with the pointer; the planet rises into place as the page is scrolled; sections rise as they are reached",
    },
    "dune": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph is a round sun beside the headline, two ridges of hills in the page's colours crossing in front of it; a floating pill navigation; a rising-sun section mark; sections with a domed top edge that come up like the next ridge; section headings left-aligned",
        "motion": "the headline rises word by word on load; the two ridges slide past the sun at different speeds with the pointer; the sun sinks behind them as the page is scrolled; sections rise as they are reached",
    },
    "saga": {
        "hero_treatment": "photo-split",
        "layout_notes": "everything centred in tracked capitals: the headline, then the photograph in a pointed arch with two deeper arches behind it, mist lying over their feet; dagger-marked roman-numeral section numbers; double rules; section headings centred",
        "motion": "the headline rises word by word on load; the two arches behind the photograph slide at different speeds with the pointer; the mist drifts; sections rise as they are reached",
    },
    "thread": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph is the top piece of three swatches of cloth lying on each other beside the headline, each stitched round its edge; fine warp threads hang behind; a dashed thread runs down the margin through every section with a two-hole button at each heading; stitched cards and buttons; section headings left-aligned",
        "motion": "the headline rises word by word on load; the three swatches tilt with the pointer and fan apart; the band moves slowly; sections rise as they are reached",
    },
    "aura": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph floats beside the headline over a blurred, slowly turning glow in the page's colours, arcs of sound going out to both sides; a floating pill navigation; cards and section numbers with a fine gradient edge; a large band of the merchant's words; section headings left-aligned",
        "motion": "the headline rises word by word on load; the glow turns, the arcs pulse, the photograph rises and sinks and tilts with the pointer; sections rise as they are reached",
        "avoid": _GLOW_AVOID,
    },
    "gloss": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph is a tall capsule under a glass highlight beside the headline, a glossy bead in front of it and a larger one behind; a floating pill navigation; glossy round section numbers and buttons; section headings left-aligned",
        "motion": "the headline rises word by word on load; the capsule floats and turns a few degrees with the pointer while the two beads slide past it at different speeds; sections rise as they are reached",
        "avoid": _GLOW_AVOID,
    },
    "beam": {
        "hero_treatment": "photo-split",
        "layout_notes": "headline first at full width over a floor grid that runs to the horizon and slanted beams of light, the photograph wide beneath it under a lit top edge; labels in a typewriter face; a lit lamp before every section number; a ruled navigation bar; section headings left-aligned",
        "motion": "the headline rises word by word on load; the floor runs steadily towards the reader; the beams lean with the pointer; the photograph comes closer as the page is scrolled; sections rise as they are reached",
        "avoid": _GLOW_AVOID,
    },
    "wall": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph hangs framed and mounted on a gallery wall beside the headline, turned a little towards the reader, a wire above it and a small label beside it; a skirting board and a floor run under the first screen; a large numeral beside each section; no moving band; section headings left-aligned",
        "motion": "the headline rises word by word on load; the framed photograph turns on the wall with the pointer; menu cards turn a few degrees under the pointer; sections rise as they are reached",
    },
    "echo": {
        "hero_treatment": "photo-split",
        "layout_notes": "a very large headline first, its letters given a hard coloured side; the photograph wide beneath it as a thick slab with the same side; a floating pill navigation; buttons and cards that stand on a hard edge; a large extruded band of the merchant's words; section headings left-aligned",
        "motion": "the headline rises word by word on load; the sides of the letters and of the photograph swing round with the pointer; buttons and cards press down under it; sections rise as they are reached",
        "avoid": _EDGE_AVOID,
    },
    "prism": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph is a card with a gradient edge held at a slant beside the headline, a glass wedge behind it and a smaller one in front, faint rays fanning out behind; a floating pill navigation; gradient-edged cards; a large band between two gradient rules; section headings left-aligned",
        "motion": "the headline rises word by word on load; the card turns in the hand with the pointer while a sheen crosses it; the wedges slide at different speeds; menu cards turn under the pointer; sections rise as they are reached",
    },
    "slab": {
        "hero_treatment": "photo-split",
        "layout_notes": "the photograph stands beside the headline as a tall, narrow slab turned to show a coloured side, a soft shadow at its foot, six ruled columns behind the first screen; labels in a typewriter face; every section opens under a full rule with its number; no moving band; square corners; section headings left-aligned",
        "motion": "the headline rises word by word on load; the slab sways slowly on its axis and turns further with the pointer; sections rise as they are reached",
    },
    "tier": {
        "hero_treatment": "photo-split",
        "layout_notes": "everything centred in tracked capitals: the headline, then the photograph standing on two steps and a ground line; a stepped mark on the label and in the band; cards that stand on two narrowing steps; square corners; section headings centred",
        "motion": "the headline rises word by word on load; the photograph and each step under it slide with the pointer, each a little less than the one above; sections rise as they are reached",
        "avoid": _EDGE_AVOID,
    },
}


def _z(**kw) -> Direction:
    look = _DEPTH_LOOK[kw["look"]]
    display, body, weight = kw.pop("fonts")
    kw["type"] = {"display": display, "body": body, "scale": kw.pop("scale", "1.333 perfect fourth"), "display_weight": weight}
    for field in ("hero_treatment", "layout_notes", "motion"):
        kw.setdefault(field, look[field])
    kw.setdefault("avoid", look.get("avoid", _STUDIO_AVOID))
    return Direction(**kw)


DEPTH_DIRECTIONS: Tuple[Direction, ...] = (
    # ------------------------------------------------------------------ orbit
    _z(
        key="planet_kecil", look="orbit", name="Planet Kecil",
        feel="sky-blue, royal blue and tangerine, friendly, curious",
        audience="tuition and coding classes, kindergartens, toy and hobby shops, travel agents, app makers",
        verticals=("services", "general"),
        styles=("studio", "playful", "minimal"), theme="bright",
        palette={"bg": "#F4F8FF", "surface": "#FFFFFF", "text": "#1B2340", "muted": "#545C7A", "accent": "#2F55D4", "accent_2": "#FF9F43"},
        fonts=("Outfit", "Figtree", 600),
        signature_element="the photograph as a small round world with a tangerine moon going round it on a tilted orbit",
        keywords=("tuisyen", "tuition", "tadika", "kindergarten", "taska", "coding class", "kelas coding", "robotik", "robotics", "travel agent", "agensi pelancongan", "umrah"),
        image_cue="one cheerful subject centred with space around it, bright even light, plain background",
    ),
    _z(
        key="orbit_manis", look="orbit", name="Orbit Manis",
        feel="cream-pink, raspberry and honey, sweet, round",
        audience="doughnut and bagel shops, bubble tea, ice cream, cake pops, bento cakes",
        verticals=("bakery", "food"),
        styles=("studio", "playful", "elegant"), theme="bright",
        palette={"bg": "#FFF8F2", "surface": "#FFFFFF", "text": "#2B1A24", "muted": "#6A5560", "accent": "#B5335C", "accent_2": "#F5B83D"},
        fonts=("Fredoka", "Figtree", 600),
        signature_element="one round treat as a planet: a honey-coloured moon circles it on a tilted ring",
        keywords=("donat", "donut", "doughnut", "bagel", "bubble tea", "boba", "aiskrim", "ice cream", "gelato", "cake pop", "bento cake", "kek bento", "macaron"),
        image_cue="one round pastry or a scoop from directly above, centred on a plain pale surface",
    ),
    _z(
        key="orbit_malam", look="orbit", name="Orbit Malam",
        feel="midnight blue, starlight gold and comet cyan, wide-eyed",
        audience="stargazing and camping trips, planetarium-style cafes, night markets, game and hobby shops that asked for a dark page",
        verticals=("general", "services", "food", "bakery"),
        styles=("studio", "playful", "bold"), theme="dark",
        palette={"bg": "#101632", "surface": "#1A2147", "text": "#EEF1FF", "muted": "#AEB6DA", "accent": "#FFC857", "accent_2": "#7FD6E8"},
        fonts=("Outfit", "Figtree", 600),
        signature_element="a small world in the night: the photograph round, a comet-cyan moon circling it over a field of far stars",
        keywords=("camping", "perkhemahan", "glamping", "stargazing", "teleskop", "telescope", "night market", "pasar malam", "board game", "hobi", "astronomi"),
        image_cue="one subject lit warm against a deep blue dusk, centred, room around it",
    ),
    # ------------------------------------------------------------------ frost
    _z(
        key="kristal_sejuk", look="frost", name="Kristal Sejuk",
        feel="glacier white, deep teal-blue and ice, precise, clean",
        audience="air-conditioning and cold-room services, water filters, dental and skin clinics, laundries, car detailing",
        verticals=("services", "general", "salon"),
        styles=("studio", "minimal", "elegant"), theme="bright",
        palette={"bg": "#F3F8FB", "surface": "#FFFFFF", "text": "#0F2230", "muted": "#4C6170", "accent": "#0B6A99", "accent_2": "#6CC5E8"},
        fonts=("Space Grotesk", "Figtree", 600),
        signature_element="the photograph as a block of ice with two corners cut off, a frosted pane floating in front of it",
        keywords=("aircond", "air cond", "penghawa dingin", "cold room", "bilik sejuk", "penapis air", "water filter", "klinik gigi", "dental", "dobi", "laundry", "car detailing", "coating"),
        image_cue="one clean object or a spotless room in cool daylight, a lot of white",
    ),
    _z(
        key="beku_segar", look="frost", name="Beku Segar",
        feel="snow white, cobalt and berry, fresh from the freezer",
        audience="frozen food sellers, ice cream and ais kepal, seafood suppliers, cold-pressed juice, yoghurt bars",
        verticals=("food", "bakery", "general"),
        styles=("studio", "minimal", "bold"), theme="bright",
        palette={"bg": "#F6FAFD", "surface": "#FFFFFF", "text": "#14212B", "muted": "#51616E", "accent": "#1557A8", "accent_2": "#E84F6B"},
        fonts=("Familjen Grotesk", "Figtree", 700),
        signature_element="the dish under ice: a cut-cornered photograph, a berry-coloured block behind it and a frosted pane across one corner",
        keywords=("frozen", "sejuk beku", "makanan sejuk beku", "ais kepal", "ais krim", "seafood", "makanan laut", "cold pressed", "yogurt", "yoghurt", "popsicle", "aiskrim potong"),
        image_cue="one chilled product with frost or droplets on it, cool light, pale background",
    ),
    _z(
        key="glasier_malam", look="frost", name="Glasier Malam",
        feel="polar night, ice-blue and mint, silent, exact",
        audience="tech repair and data services, premium car care, clinics and studios that asked for a dark page",
        verticals=("services", "general", "salon", "clothing"),
        styles=("studio", "minimal", "bold"), theme="dark",
        palette={"bg": "#0A1620", "surface": "#122230", "text": "#E8F3FA", "muted": "#A3B8C6", "accent": "#7FD4FF", "accent_2": "#B8F1E0"},
        fonts=("Space Grotesk", "Figtree", 500),
        signature_element="a block of ice in the dark: the photograph cut at two corners, a pane of frosted glass floating over it, pale dust falling behind",
        keywords=("ceramic coating", "ppf", "tinted", "wrap kereta", "data centre", "server", "cctv", "baiki laptop", "laptop repair", "aesthetic clinic", "klinik estetik", "perfume", "minyak wangi"),
        image_cue="one object edge-lit in cold blue against black, sharp reflections",
    ),
    # ------------------------------------------------------------------ fluid
    _z(
        key="aliran_limau", look="fluid", name="Aliran Limau",
        feel="off-white, ink and electric lime, fast, fresh",
        audience="personal trainers, futsal and pickleball courts, bike and running shops, energy drinks, creators",
        verticals=("services", "general", "clothing"),
        styles=("studio", "bold", "playful"), theme="bright",
        palette={"bg": "#FBFCF4", "surface": "#FFFFFF", "text": "#14170F", "muted": "#555A4A", "accent": "#3D6B00", "accent_2": "#B4E61D"},
        fonts=("Unbounded", "Figtree", 700),
        signature_element="the photograph inside a slow-moving blob, a lime one sliding behind it and an ink outline drifting in front",
        keywords=("personal trainer", "jurulatih", "futsal", "pickleball", "badminton court", "basikal", "bicycle", "larian", "running shoes", "sportswear", "jersi", "jersey", "gym"),
        image_cue="one person or product mid-movement, cut close, bright flat background",
    ),
    _z(
        key="aliran_jus", look="fluid", name="Aliran Jus",
        feel="peach-white, burnt orange and mango, juicy, loud",
        audience="juice and smoothie bars, fruit sellers, sambal and sauce makers, burger and taco counters",
        verticals=("food", "bakery"),
        styles=("studio", "bold", "playful"), theme="bright",
        palette={"bg": "#FFF9F3", "surface": "#FFFFFF", "text": "#2A140F", "muted": "#6B554D", "accent": "#C2410C", "accent_2": "#FFC53D"},
        fonts=("Bricolage Grotesque", "Figtree", 800),
        signature_element="a splash: the dish inside a soft-edged blob that never holds still, a mango-yellow one behind it",
        keywords=("smoothie", "jus buah", "fresh juice", "buah potong", "fruit stall", "sos cili", "hot sauce", "taco", "burger", "kebab", "acai", "rojak buah", "air balang"),
        image_cue="one drink or dish with a splash or drip, saturated colour, plain background",
    ),
    _z(
        key="aliran_malam", look="fluid", name="Aliran Malam",
        feel="carbon, acid lime and ember, night race",
        audience="car workshops and accessories, motorsport and karting, e-sports, gyms and streetwear that asked for a dark page",
        verticals=("services", "general", "clothing", "food", "bakery", "salon"),
        styles=("studio", "bold", "playful"), theme="dark",
        palette={"bg": "#0F1110", "surface": "#191C1A", "text": "#F2F5EC", "muted": "#B1B8A8", "accent": "#D2FF3A", "accent_2": "#FF7A45"},
        fonts=("Unbounded", "Figtree", 600),
        signature_element="heat haze at night: the photograph in a shifting blob, an ember-orange one behind it, a pale outline in front",
        keywords=("go kart", "karting", "motorsport", "track day", "bengkel kereta", "car workshop", "aksesori kereta", "sport rim", "esports", "e-sports", "superbike", "motosikal"),
        image_cue="a car, a bike or an athlete in low light with one hard highlight",
    ),
    # ------------------------------------------------------------------ expand
    _z(
        key="layar_kembang", look="expand", name="Layar Kembang",
        feel="paper grey, ink, electric blue and vermilion, studio-made",
        audience="design and video studios, architects, software houses, event producers, photographers",
        verticals=("services", "general"),
        styles=("studio", "minimal", "bold"), theme="bright",
        palette={"bg": "#F5F5F2", "surface": "#FFFFFF", "text": "#111111", "muted": "#5A5A55", "accent": "#1A3CFF", "accent_2": "#FF5A36"},
        fonts=("Geist", "Geist", 600),
        signature_element="a screen that stands up: the photograph lies back under the headline and rises to full width as the page is scrolled",
        keywords=("studio reka", "design studio", "creative studio", "production house", "videographer", "videografi", "arkitek", "architect", "software house", "web developer", "motion graphic", "event production"),
        image_cue="one finished piece of work shot wide and level, plenty of margin",
    ),
    _z(
        key="pentas_rasa", look="expand", name="Pentas Rasa",
        feel="white, espresso, terracotta and herb green, chef's table",
        audience="modern restaurants, brunch cafes, private dining, caterers, specialty coffee",
        verticals=("food", "bakery"),
        styles=("studio", "minimal", "elegant"), theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F6F3EE", "text": "#1A1512", "muted": "#5F554D", "accent": "#A8431A", "accent_2": "#2E6B4F"},
        fonts=("Familjen Grotesk", "Figtree", 600),
        signature_element="the table comes to you: a wide photograph of the dish lying back, rising to face the reader as the page moves",
        keywords=("brunch", "private dining", "chef's table", "omakase", "fine dining", "specialty coffee", "kopi istimewa", "tasting menu", "katering", "catering", "bistro"),
        image_cue="a full table or one plate shot wide from a low angle, daylight",
    ),
    _z(
        key="layar_malam", look="expand", name="Layar Malam",
        feel="near-black, bone, periwinkle and coral, after-dark studio",
        audience="film and music studios, game makers, agencies, bars and supper clubs that asked for a dark page",
        verticals=("services", "general", "food", "bakery", "clothing", "salon"),
        styles=("studio", "minimal", "bold"), theme="dark",
        palette={"bg": "#0C0C0D", "surface": "#17171A", "text": "#F4F3EF", "muted": "#AAA8A2", "accent": "#9DB2FF", "accent_2": "#FF8A5C"},
        fonts=("Geist", "Geist", 500),
        signature_element="a cinema screen in a dark room: the photograph tilts up from the floor and fills the width as the page is scrolled",
        keywords=("film studio", "studio rakaman", "recording studio", "music studio", "game studio", "post production", "agensi kreatif", "creative agency", "supper club", "speakeasy", "cocktail"),
        image_cue="a still with one pool of light in a dark room, wide",
    ),
    # ------------------------------------------------------------------ iso
    _z(
        key="blok_riang", look="iso", name="Blok Riang",
        feel="warm paper, ink, teal and orange, toy-box",
        audience="toy and brick shops, tuition and STEM classes, printing and sticker shops, movers, handyman services",
        verticals=("general", "services"),
        styles=("studio", "playful", "bold"), theme="bright",
        palette={"bg": "#FFF6E9", "surface": "#FFFFFF", "text": "#2A1D12", "muted": "#66574A", "accent": "#0F766E", "accent_2": "#FF8A3D"},
        fonts=("Rubik", "Figtree", 700),
        signature_element="a toy model of the shop: the photograph is the top tile of a stack of three, seen from above on a floor grid",
        keywords=("lego", "bricks", "mainan", "toy shop", "kelas stem", "percetakan", "printing", "sticker", "pindah rumah", "movers", "lori sewa", "handyman", "tukang"),
        image_cue="one object on a plain coloured floor, shot from above at an angle",
    ),
    _z(
        key="dulang_iso", look="iso", name="Dulang Iso",
        feel="rice white, chilli red and turmeric, stacked high",
        audience="nasi lemak and bento sellers, burger stalls, kuih and dessert boxes, tiffin delivery",
        verticals=("food", "bakery"),
        styles=("studio", "playful", "bold"), theme="bright",
        palette={"bg": "#FFFDF5", "surface": "#FFFFFF", "text": "#2B1810", "muted": "#68564C", "accent": "#B4311A", "accent_2": "#F7B32B"},
        fonts=("Bricolage Grotesque", "Figtree", 800),
        signature_element="a stack of trays: the dish is the top tile of three, tilted like a game board, a red and a turmeric tile under it",
        keywords=("nasi lemak", "bento", "tiffin", "mangkuk tingkat", "kuih", "dessert box", "burger", "tapau", "lunch box", "nasi kotak", "set makan"),
        image_cue="one tray or box of food from directly above, square crop, bright",
    ),
    _z(
        key="blok_malam", look="iso", name="Blok Malam",
        feel="deep violet, amber and mint, arcade at night",
        audience="game cafes and arcades, PC and console shops, collectibles, night snack stalls that asked for a dark page",
        verticals=("general", "services", "food", "bakery", "clothing", "salon"),
        styles=("studio", "playful", "bold"), theme="dark",
        palette={"bg": "#1A1530", "surface": "#251E42", "text": "#F3EFFF", "muted": "#B9B1D6", "accent": "#FFB347", "accent_2": "#6EE7C8"},
        fonts=("Rubik", "Figtree", 700),
        signature_element="a game level: the photograph floats as the top tile over an amber and a mint one, pale-edged, on a violet grid",
        keywords=("arcade", "game cafe", "kafe permainan", "console", "playstation", "nintendo", "gunpla", "collectibles", "figura", "retro game", "claw machine"),
        image_cue="one product under coloured light on a dark floor, from above at an angle",
    ),
    # ------------------------------------------------------------------ stage
    _z(
        key="pentas_putih", look="stage", name="Pentas Putih",
        feel="porcelain, graphite, clay and sand, showroom-quiet",
        audience="single-product brands, ceramics and homeware, skincare, candles, watches, bags",
        verticals=("general", "clothing", "salon"),
        styles=("studio", "minimal", "elegant"), theme="bright",
        palette={"bg": "#F7F6F3", "surface": "#FFFFFF", "text": "#1C1B1A", "muted": "#5E5B57", "accent": "#8C4A2F", "accent_2": "#D9B48A"},
        fonts=("Familjen Grotesk", "Figtree", 500),
        signature_element="one product on a turntable: the photograph stands on a podium of rings and turns slowly under a cone of light",
        keywords=("seramik", "ceramic", "homeware", "skincare", "serum", "lilin wangi", "scented candle", "jam tangan", "wrist watch", "handbag", "beg tangan", "tumbler"),
        image_cue="one product standing upright on a plain backdrop, studio light, a lot of space",
    ),
    _z(
        key="pentas_manis", look="stage", name="Pentas Manis",
        feel="milk white, cocoa, pistachio and blush, patisserie window",
        audience="cake studios, single-recipe bakers, chocolate and cookie brands, premium durian and fruit sellers",
        verticals=("bakery", "food"),
        styles=("studio", "elegant", "minimal"), theme="bright",
        palette={"bg": "#FFFCF8", "surface": "#FFFFFF", "text": "#2A1C16", "muted": "#685850", "accent": "#55682A", "accent_2": "#E7A6A1"},
        fonts=("Instrument Serif", "Figtree", 400),
        signature_element="the cake on its stand: the photograph upright on a podium of rings, turning a little each way under a blush light",
        keywords=("kek kahwin", "wedding cake", "cake studio", "burnt cheesecake", "coklat", "chocolate", "praline", "cookies", "biskut raya", "musang king", "durian", "egg tart"),
        image_cue="one whole cake or a box of sweets standing on a plain surface, straight on, soft light",
    ),
    _z(
        key="pentas_gelap", look="stage", name="Pentas Gelap",
        feel="black velvet, ivory and warm brass light, a single spotlight",
        audience="perfume, watches, premium audio, knives and tools, whisky-style cafes that asked for a dark page",
        verticals=("general", "clothing", "salon", "food", "bakery", "services"),
        styles=("studio", "elegant", "minimal"), theme="dark",
        palette={"bg": "#0E0D0C", "surface": "#191715", "text": "#F3EEE6", "muted": "#B1A99D", "accent": "#E2B878", "accent_2": "#C98A4B"},
        fonts=("Familjen Grotesk", "Figtree", 500),
        signature_element="one object in a dark room: upright on a ringed podium, turning slowly in a cone of warm light",
        keywords=("perfume", "minyak wangi", "attar", "minyak oud", "headphone", "speaker", "audio", "pisau", "knife", "leather goods", "barang kulit", "cigar"),
        image_cue="one object lit from above against black, a hard highlight along one edge",
    ),
    # ------------------------------------------------------------------ hud
    _z(
        key="visor_siang", look="hud", name="Visor Siang",
        feel="drafting white, ink, signal orange and steel blue, instrument panel",
        audience="drone and survey services, engineering and fabrication shops, CCTV and network installers, 3D printing",
        verticals=("services", "general"),
        styles=("studio", "minimal", "bold"), theme="bright",
        palette={"bg": "#F4F6F7", "surface": "#FFFFFF", "text": "#12181D", "muted": "#51606B", "accent": "#B83A0E", "accent_2": "#3E7CB1"},
        fonts=("Space Grotesk", "Figtree", 600),
        signature_element="a target acquired: the photograph in a cut-cornered frame with scan lines across it and two brackets floating in front",
        keywords=("drone", "dron", "ukur tanah", "survey", "fabrication", "fabrikasi", "kejuruteraan", "engineering", "cctv", "networking", "3d printing", "cnc"),
        image_cue="a machine, a site or a part shot square-on in flat daylight",
    ),
    _z(
        key="visor_malam", look="hud", name="Visor Malam",
        feel="black-violet, magenta and electric cyan, mission control",
        audience="gaming teams and PC builders, cyber security, tech repair, e-sports cafes, streetwear drops that asked for a dark page",
        verticals=("services", "general", "clothing", "food", "bakery", "salon"),
        styles=("studio", "bold", "playful"), theme="dark",
        palette={"bg": "#0B0A14", "surface": "#151327", "text": "#ECEBFA", "muted": "#A9A6C8", "accent": "#5CE1E6", "accent_2": "#FF4FA3"},
        fonts=("Space Grotesk", "Figtree", 600),
        signature_element="a heads-up display: the photograph behind scan lines in a cut-cornered frame, magenta brackets floating over it, a beam running down the grid",
        keywords=("gaming pc", "custom pc", "pc builder", "cyber security", "keselamatan siber", "esports", "e-sports", "streaming", "virtual reality", "mechanical keyboard", "gaming gear", "cosplay"),
        image_cue="hardware or a person lit by coloured screens in a dark room",
    ),
    _z(
        key="visor_gurun", look="hud", name="Visor Gurun",
        feel="gunmetal, sand and amber, field kit",
        audience="4x4 and overlanding outfitters, tactical and outdoor gear, motorcycle workshops, security services that asked for a dark page",
        verticals=("services", "general", "clothing"),
        styles=("studio", "bold", "minimal"), theme="dark",
        palette={"bg": "#14161A", "surface": "#1E2127", "text": "#EFEAE0", "muted": "#B0AA9C", "accent": "#F2A93B", "accent_2": "#7FB8A6"},
        fonts=("Barlow Condensed", "Figtree", 700),
        signature_element="a field display: amber readouts, a cut-cornered picture under scan lines, sea-green brackets floating over it",
        keywords=("4x4", "overland", "offroad", "off-road", "tactical", "outdoor gear", "peralatan outdoor", "bengkel motosikal", "security guard", "pengawal keselamatan", "hiking gear"),
        image_cue="a vehicle or kit laid out on dusty ground, low sun",
    ),
    # ------------------------------------------------------------------ relic
    _z(
        key="batu_pasir", look="relic", name="Batu Pasir",
        feel="sandstone, umber, lapis blue and turquoise, museum-quiet",
        audience="heritage cafes and guesthouses, antique and craft sellers, calligraphers, tour guides, carpet and batik houses",
        verticals=("general", "services", "clothing"),
        styles=("studio", "elegant", "classic"), theme="bright",
        palette={"bg": "#F6F0E4", "surface": "#FDFAF3", "text": "#2A2118", "muted": "#655A4C", "accent": "#1F4E8C", "accent_2": "#3A9E8F"},
        fonts=("Cormorant Garamond", "Figtree", 600),
        signature_element="a gateway: the photograph between two fluted columns under a row of stepped battlements, the columns nearer than the picture",
        keywords=("heritage", "warisan", "antique shop", "barang antik", "kraf", "craft", "seni khat", "calligraphy", "pemandu pelancong", "tour guide", "permaidani", "carpet", "batik", "muzium"),
        image_cue="an old doorway, a crafted object or hands at work in warm side light",
    ),
    _z(
        key="batu_rempah", look="relic", name="Batu Rempah",
        feel="limewash, clove brown, saffron and pomegranate, old trade route",
        audience="Arabic, Persian and Indian restaurants, spice and date sellers, tea houses, traditional sweets",
        verticals=("food", "bakery"),
        styles=("studio", "elegant", "classic"), theme="bright",
        palette={"bg": "#FBF6EE", "surface": "#FFFFFF", "text": "#2C1B14", "muted": "#6A574C", "accent": "#9B2C2C", "accent_2": "#E0A030"},
        fonts=("Playfair Display", "Figtree", 600),
        signature_element="a feast in a colonnade: the dish between two fluted columns, a frieze of stepped battlements over it and over every band of the page",
        keywords=("nasi arab", "nasi mandy", "kabsah", "briyani", "biryani", "kurma", "medjool", "rempah", "spices", "baklava", "teh tarik", "shawarma", "kebab"),
        image_cue="a platter of rice and meat or a tray of sweets from above, warm light, patterned cloth",
    ),
    _z(
        key="batu_malam", look="relic", name="Batu Malam",
        feel="basalt, bone, torch gold and turquoise, a temple by night",
        audience="museums and galleries, jewellers, perfume houses, heritage hotels and restaurants that asked for a dark page",
        verticals=("general", "services", "clothing", "food", "bakery", "salon"),
        styles=("studio", "elegant", "classic"), theme="dark",
        palette={"bg": "#14110E", "surface": "#1E1A16", "text": "#F1E9DB", "muted": "#B3A897", "accent": "#E3B866", "accent_2": "#4FB3A6"},
        fonts=("Cormorant Garamond", "Figtree", 600),
        signature_element="torchlight on stone: gold capitals and battlements around the photograph, turquoise at the column bases, tracked capitals carved above",
        keywords=("galeri", "gallery", "barang kemas", "jewellery", "jewelry", "kedai emas", "goldsmith", "barang perak", "silverware", "heritage hotel", "hotel warisan", "keris", "ukiran"),
        image_cue="a carved or gilded object lit from one side against darkness",
    ),
    # ------------------------------------------------------------------ cosmos
    _z(
        key="langit_siang", look="cosmos", name="Langit Siang",
        feel="high-altitude white, navy, cobalt and solar orange, launch day",
        audience="startups and SaaS, logistics and courier services, solar installers, internet providers, education platforms",
        verticals=("services", "general"),
        styles=("studio", "minimal", "bold"), theme="bright",
        palette={"bg": "#F5F7FC", "surface": "#FFFFFF", "text": "#0E1530", "muted": "#4F5878", "accent": "#2340C9", "accent_2": "#F08A24"},
        fonts=("Space Grotesk", "Figtree", 600),
        signature_element="a planet coming up: the photograph is the lit edge of a world rising over the bottom of the first screen, a small orange moon above it",
        keywords=("startup", "saas", "logistik", "logistics", "kurier", "courier", "solar", "panel solar", "internet", "broadband", "platform", "e-learning", "fintech"),
        image_cue="a wide scene with a clear horizon or one object shot from below against sky",
    ),
    _z(
        key="angkasa_dalam", look="cosmos", name="Angkasa Dalam",
        feel="deep space navy, starlight, plasma violet and gold, vast",
        audience="game studios, crypto and web3 projects, sci-fi and collectibles shops, astronomy clubs, tech brands that asked for a dark page",
        verticals=("general", "services", "clothing"),
        styles=("studio", "bold", "playful"), theme="dark",
        palette={"bg": "#070A1C", "surface": "#10142C", "text": "#EDF0FF", "muted": "#A6ADD0", "accent": "#F5C451", "accent_2": "#8B7CFF"},
        fonts=("Space Grotesk", "Figtree", 600),
        signature_element="a world on the horizon: stars at three distances sliding past each other, the photograph rising as a planet's edge with a violet moon",
        keywords=("game studio", "web3", "crypto", "nft", "blockchain", "sci-fi", "collectibles", "astronomi", "astronomy", "metaverse", "angkasa", "roket"),
        image_cue="one subject rim-lit against a very dark sky, wide",
    ),
    _z(
        key="langit_senja", look="cosmos", name="Langit Senja",
        feel="dusk plum, peach, ember and moon cream, last light",
        audience="rooftop bars and night cafes, glamping and stargazing stays, dessert and supper spots that asked for a dark page",
        verticals=("food", "bakery", "salon", "general"),
        styles=("studio", "elegant", "bold"), theme="dark",
        palette={"bg": "#1A1024", "surface": "#261833", "text": "#FBEFE6", "muted": "#C3ADB8", "accent": "#FFB38A", "accent_2": "#FF6F61"},
        fonts=("Outfit", "Figtree", 600),
        signature_element="the sky just after sunset: a peach-lit world rising under the headline, first stars out, an ember moon",
        keywords=("rooftop", "sky bar", "night cafe", "kafe malam", "supper", "glamping", "stargazing", "dessert bar", "shisha", "lounge", "candle light dinner"),
        image_cue="a table or a view at dusk with warm lamps, wide",
    ),
    # ------------------------------------------------------------------ dune
    _z(
        key="bukit_pasir", look="dune", name="Bukit Pasir",
        feel="sand, deep indigo and burnt sienna, slow travel",
        audience="tour and trekking operators, homestays and chalets, outdoor outfitters, yoga retreats, travel photographers",
        verticals=("services", "general"),
        styles=("studio", "elegant", "minimal"), theme="bright",
        palette={"bg": "#FBF7F0", "surface": "#FFFFFF", "text": "#231A2E", "muted": "#62566B", "accent": "#3B2F7A", "accent_2": "#E08A4F"},
        fonts=("Fraunces", "Figtree", 600),
        signature_element="sundown over the dunes: the photograph is the sun, two ridges of hills in indigo and sienna cross in front of it",
        keywords=("trekking", "hiking", "mendaki", "homestay", "chalet", "resort", "retreat", "yoga", "island hopping", "pakej pelancongan", "tour package", "kayak"),
        image_cue="a landscape or a traveller small in a wide view, low golden light",
    ),
    _z(
        key="bukit_teh", look="dune", name="Bukit Teh",
        feel="morning mist, tea green, moss and marigold, highland calm",
        audience="tea and coffee growers, farm cafes, honey and produce sellers, kampung restaurants, plant nurseries",
        verticals=("food", "bakery", "general"),
        styles=("studio", "elegant", "classic"), theme="bright",
        palette={"bg": "#F5F8EF", "surface": "#FFFFFF", "text": "#1B2A1E", "muted": "#566557", "accent": "#2F6B3A", "accent_2": "#F0B33C"},
        fonts=("Newsreader", "Figtree", 500),
        signature_element="sunrise over the plantation: the dish or the cup as the sun, green hills rolling across the bottom of it",
        keywords=("ladang teh", "tea plantation", "kebun", "farm stay", "madu", "honey", "sayur organik", "organic", "nurseri", "nursery", "pokok hiasan", "kopi kampung", "highland"),
        image_cue="a cup, a basket of produce or a field in soft morning light",
    ),
    _z(
        key="bukit_malam", look="dune", name="Bukit Malam",
        feel="desert night, ink blue, moon cream and ember, still",
        audience="campsites and stargazing trips, night-drive cafes, adventure tours and boutique stays that asked for a dark page",
        verticals=("services", "general", "food", "bakery", "clothing", "salon"),
        styles=("studio", "elegant", "minimal"), theme="dark",
        palette={"bg": "#0F1424", "surface": "#181E33", "text": "#F4EDE0", "muted": "#B2AEB8", "accent": "#F0C98B", "accent_2": "#D9643A"},
        fonts=("Fraunces", "Figtree", 500),
        signature_element="a moon over the dunes: the photograph round and pale, an ember ridge and a moonlit one crossing in front of it",
        keywords=("campsite", "tapak perkhemahan", "camping", "stargazing", "night drive", "desert", "safari", "adventure", "boutique stay", "villa stay", "bonfire", "unggun api"),
        image_cue="a tent, a fire or a figure under a big night sky",
    ),
    # ------------------------------------------------------------------ saga
    _z(
        key="gerbang_kabut", look="saga", name="Gerbang Kabut",
        feel="parchment grey, ink, oxblood and moss, legend",
        audience="bookshops and publishers, tabletop and fantasy hobby shops, tattoo and leather workshops, theatre groups, heritage tours",
        verticals=("general", "services", "clothing"),
        styles=("studio", "classic", "elegant"), theme="bright",
        palette={"bg": "#F1EFEA", "surface": "#FAF9F6", "text": "#1F1C1A", "muted": "#5C5650", "accent": "#7A1F2B", "accent_2": "#6F8F6A"},
        fonts=("Cormorant Garamond", "Figtree", 700),
        signature_element="a gate in the mist: the photograph in a pointed arch, two deeper arches behind it, fog lying over their feet",
        keywords=("kedai buku", "bookshop", "bookstore", "penerbit", "publisher", "tabletop", "dungeons", "fantasy", "teater", "theatre", "kulit tangan", "leather craft", "pedang"),
        image_cue="one figure or object in fog or soft backlight, muted colour",
    ),
    _z(
        key="gerbang_madu", look="saga", name="Gerbang Madu",
        feel="oat white, walnut, heather purple and honey, a feast hall",
        audience="artisan bakeries, honey and jam makers, tea rooms, roast and grill houses, wedding caterers",
        verticals=("bakery", "food"),
        styles=("studio", "classic", "elegant"), theme="bright",
        palette={"bg": "#FAF7F2", "surface": "#FFFFFF", "text": "#2A1F1A", "muted": "#66584F", "accent": "#5B3A7A", "accent_2": "#E2A63B"},
        fonts=("Bodoni Moda", "Figtree", 600),
        signature_element="the loaf in a chapel window: a pointed arch for the photograph, a honey-gold arch and a pale one behind it",
        keywords=("sourdough", "roti artisan", "artisan bread", "jem buah", "fruit jam", "madu", "tea room", "scone", "kambing golek", "roast lamb", "grill", "katering kahwin", "wedding catering"),
        image_cue="bread, a pie or a roast on a wooden board, window light from one side",
    ),
    _z(
        key="gerbang_malam", look="saga", name="Gerbang Malam",
        feel="night forest, silver, ember gold and deep teal, an old tale",
        audience="escape rooms and haunted attractions, metal and rock merch, barbers, tattoo studios, themed cafes that asked for a dark page",
        verticals=("general", "services", "clothing", "salon", "food", "bakery"),
        styles=("studio", "classic", "bold"), theme="dark",
        palette={"bg": "#0F1413", "surface": "#18201E", "text": "#ECE8DE", "muted": "#A8ADA3", "accent": "#E0B15E", "accent_2": "#2F8F83"},
        fonts=("Cormorant Garamond", "Figtree", 700),
        signature_element="a lit doorway in the dark wood: the photograph in a pointed arch, a teal arch behind it, mist rising from the ground",
        keywords=("escape room", "rumah hantu", "haunted", "tattoo", "studio tatu", "barber", "kedai gunting", "merch band", "heavy metal", "themed cafe", "kafe tema", "medieval"),
        image_cue="a face, a blade or a doorway lit warm against a dark green night",
    ),
    # ------------------------------------------------------------------ thread
    _z(
        key="benang_linen", look="thread", name="Benang Linen",
        feel="linen white, indigo and madder red, hand-stitched",
        audience="tailors and alteration shops, batik and songket makers, quilters, tudung and telekung brands, embroidery services",
        verticals=("clothing", "services", "general"),
        styles=("studio", "elegant", "classic"), theme="bright",
        palette={"bg": "#F8F6F1", "surface": "#FFFFFF", "text": "#1E2233", "muted": "#575C6E", "accent": "#27408B", "accent_2": "#C8553D"},
        fonts=("Newsreader", "Figtree", 500),
        signature_element="three swatches on the cutting table: the photograph stitched round its edge on top of an indigo and a madder-red piece",
        keywords=("tailor", "tukang jahit", "jahit", "alteration", "songket", "tenun", "sulam", "embroidery", "telekung", "tudung", "kain ela", "quilt", "jahitan"),
        image_cue="folded cloth, a garment on a hanger or hands sewing, soft daylight",
    ),
    _z(
        key="benang_gula", look="thread", name="Benang Gula",
        feel="cream white, cocoa, rose and pistachio, a gift wrapped by hand",
        audience="gift hampers and door gifts, hand-made cookies and kuih, crochet and craft sellers, florists",
        verticals=("bakery", "food", "general"),
        styles=("studio", "playful", "elegant"), theme="bright",
        palette={"bg": "#FFFBF8", "surface": "#FFFFFF", "text": "#2D1F1C", "muted": "#6B5A55", "accent": "#A33B5E", "accent_2": "#9CC08A"},
        fonts=("Fraunces", "Figtree", 500),
        signature_element="wrapped and tied: the photograph as a stitched card on a rose and a pistachio one, a thread and a button leading down the page",
        keywords=("hamper", "door gift", "cenderahati", "gift box", "kait benang", "crochet", "handmade", "buatan tangan", "florist", "kedai bunga", "kuih raya", "biskut"),
        image_cue="a wrapped box, a bouquet or a tray of biscuits from above on a pale cloth",
    ),
    _z(
        key="benang_malam", look="thread", name="Benang Malam",
        feel="charcoal denim, chalk white, brass and rust, the workshop after hours",
        audience="denim and workwear makers, leather and canvas goods, bespoke tailors, upholsterers that asked for a dark page",
        verticals=("clothing", "services", "general", "salon", "food", "bakery"),
        styles=("studio", "classic", "minimal"), theme="dark",
        palette={"bg": "#15181D", "surface": "#1E2229", "text": "#F0EDE6", "muted": "#ACA9A2", "accent": "#E3B56B", "accent_2": "#C2573A"},
        fonts=("Newsreader", "Figtree", 500),
        signature_element="chalk on dark cloth: three swatches stitched in pale thread, a brass one and a rust one under the photograph",
        keywords=("denim", "jeans", "workwear", "selvedge", "canvas bag", "beg kanvas", "bespoke", "upholstery", "sarung kusyen", "kasut kulit", "cobbler"),
        image_cue="cloth, leather or tools on a dark bench under one lamp",
    ),
    # ------------------------------------------------------------------ aura
    _z(
        key="aura_pagi", look="aura", name="Aura Pagi",
        feel="pearl white, ink, violet and peach, a soft halo",
        audience="wellness and meditation studios, skincare and spa brands, audio and gadget launches, coaches",
        verticals=("salon", "services", "general"),
        styles=("studio", "elegant", "minimal"), theme="bright",
        palette={"bg": "#FAF9FD", "surface": "#FFFFFF", "text": "#1A1730", "muted": "#5A5770", "accent": "#5B3FD1", "accent_2": "#FF9E80"},
        fonts=("Outfit", "Figtree", 500),
        signature_element="a halo: the photograph floats over a soft glow of violet and peach that turns slowly, fine arcs going out from it",
        keywords=("meditation", "meditasi", "wellness", "day spa", "facial", "urutan badan", "massage", "sound healing", "earbuds", "gadget", "life coach", "aromaterapi", "aromatherapy"),
        image_cue="one product or a calm face in very soft light, pale background",
    ),
    _z(
        key="aura_gema", look="aura", name="Aura Gema",
        feel="black, ice white, electric violet and aqua, a sound you can see",
        audience="audio and earbud brands, DJs and music studios, AI and app launches, e-scooter and gadget shops that asked for a dark page",
        verticals=("general", "services", "clothing"),
        styles=("studio", "bold", "minimal"), theme="dark",
        palette={"bg": "#09090F", "surface": "#13131C", "text": "#F1F1FA", "muted": "#A6A6BD", "accent": "#A995FF", "accent_2": "#35D6C6"},
        fonts=("Geist", "Geist", 500),
        signature_element="a product launch in the dark: the photograph afloat over a turning glow of violet and aqua, rings of sound pulsing out",
        keywords=("earbuds", "headphone", "speaker", "disc jockey", "music studio", "studio muzik", "podcast", "artificial intelligence", "app launch", "smartwatch", "e-scooter", "gadget"),
        image_cue="one device floating against black with a coloured rim light",
    ),
    _z(
        key="aura_bara", look="aura", name="Aura Bara",
        feel="espresso black, cream, flame orange and magenta, warm afterglow",
        audience="cocktail and mocktail bars, dessert and coffee spots, hair and nail studios, perfume brands that asked for a dark page",
        verticals=("food", "bakery", "salon", "clothing", "general"),
        styles=("studio", "bold", "elegant"), theme="dark",
        palette={"bg": "#120C0C", "surface": "#1D1414", "text": "#FAF0E8", "muted": "#BBAAA2", "accent": "#FF9A5C", "accent_2": "#E0449B"},
        fonts=("Outfit", "Figtree", 600),
        signature_element="afterglow: the dish or the bottle floats over a slow ember-and-magenta glow",
        keywords=("mocktail", "cocktail", "dessert bar", "kopi malam", "nail studio", "hair studio", "salon rambut", "perfume", "lounge", "tapas", "wine bar"),
        image_cue="one glass or plate lit warm from behind against darkness",
    ),
    # ------------------------------------------------------------------ gloss
    _z(
        key="kilau_susu", look="gloss", name="Kilau Susu",
        feel="milk white, graphite, sky blue and coral, pocket-sized",
        audience="gadget and accessory shops, vitamins and supplements, pharmacies, contact lens and optical shops, baby products",
        verticals=("general", "services", "salon"),
        styles=("studio", "minimal", "playful"), theme="bright",
        palette={"bg": "#F7F8FA", "surface": "#FFFFFF", "text": "#16181D", "muted": "#555B66", "accent": "#1F5FBF", "accent_2": "#FF7E6B"},
        fonts=("Outfit", "Figtree", 600),
        signature_element="a capsule under glass: the photograph in a tall pill shape with a highlight across it, a coral bead in front and a blue one behind",
        keywords=("vitamin", "supplement", "suplemen", "farmasi", "pharmacy", "kanta lekap", "contact lens", "optical", "cermin mata", "baby products", "barangan bayi", "powerbank", "casing"),
        image_cue="one small product upright on white with a clean reflection",
    ),
    _z(
        key="kilau_gula", look="gloss", name="Kilau Gula",
        feel="sugar white, plum, cherry and butter yellow, candy-shop shine",
        audience="candy and jelly sellers, bubble tea, mochi and macaron makers, lip and nail brands",
        verticals=("bakery", "food", "salon"),
        styles=("studio", "playful", "elegant"), theme="bright",
        palette={"bg": "#FFF9FB", "surface": "#FFFFFF", "text": "#2B1630", "muted": "#695870", "accent": "#B0204F", "accent_2": "#F9C846"},
        fonts=("Fredoka", "Figtree", 600),
        signature_element="a sweet in its wrapper: the photograph as a glossy capsule, a butter-yellow bead in front and a cherry one behind",
        keywords=("candy", "gula-gula", "jelly", "agar-agar", "mochi", "macaron", "bubble tea", "boba", "lip tint", "lipstik", "nail polish", "pudding"),
        image_cue="shiny sweets or one glossy product close up on a pale pastel surface",
    ),
    _z(
        key="kilau_malam", look="gloss", name="Kilau Malam",
        feel="piano black, pearl, champagne and rose, lacquered",
        audience="premium beauty and fragrance, jewellery, phone and audio accessories, private clinics that asked for a dark page",
        verticals=("salon", "general", "clothing", "services", "food", "bakery"),
        styles=("studio", "elegant", "minimal"), theme="dark",
        palette={"bg": "#0D0D10", "surface": "#17171C", "text": "#F4F1EE", "muted": "#ADA9A6", "accent": "#EBCB98", "accent_2": "#D46A8C"},
        fonts=("Outfit", "Figtree", 500),
        signature_element="lacquer and pearl: a tall glossy capsule for the photograph in a dark room, a rose bead and a champagne one catching the light",
        keywords=("fragrance", "minyak wangi", "serum", "skincare premium", "barang kemas", "pearl necklace", "rantai mutiara", "aesthetic", "estetik", "lash lift", "bulu mata", "phone case"),
        image_cue="one polished object on black glass, a single soft highlight",
    ),
    # ------------------------------------------------------------------ beam
    _z(
        key="alur_siang", look="beam", name="Alur Siang",
        feel="server-room white, graphite, signal green and cyan, switched on",
        audience="IT and cloud services, internet and network installers, automation and solar firms, accounting software, training providers",
        verticals=("services", "general"),
        styles=("studio", "minimal", "bold"), theme="bright",
        palette={"bg": "#F6F8F8", "surface": "#FFFFFF", "text": "#10181A", "muted": "#4E5C60", "accent": "#0B6B4E", "accent_2": "#19B8C9"},
        fonts=("Geist", "Geist", 600),
        signature_element="a floor of light: a grid runs to the horizon under the headline, slanted beams over it, the photograph coming closer as the page moves",
        keywords=("it support", "cloud computing", "hosting", "rangkaian", "network", "fibre optic", "fiber optic", "automation", "automasi", "smart home", "perisian", "software", "data analytics"),
        image_cue="equipment, cables or a clean workspace in cool even light",
    ),
    _z(
        key="alur_data", look="beam", name="Alur Data",
        feel="midnight, fog white, ultramarine light and lime, deep in the machine",
        audience="AI and data companies, server and hosting providers, security firms, game servers and tech startups that asked for a dark page",
        verticals=("services", "general"),
        styles=("studio", "bold", "minimal"), theme="dark",
        palette={"bg": "#06080F", "surface": "#0F1320", "text": "#EAF0FF", "muted": "#9FAAC6", "accent": "#7CA2FF", "accent_2": "#B7F23E"},
        fonts=("Geist", "Geist", 500),
        signature_element="a journey into the machine: a grid floor rushing past, beams of blue light, the photograph approaching out of the dark",
        keywords=("data centre", "data center", "server", "kecerdasan buatan", "machine learning", "hosting", "cyber security", "keselamatan siber", "blockchain", "startup", "cloud server"),
        image_cue="rows of lit hardware or one glowing device in a dark room",
    ),
    _z(
        key="alur_neon", look="beam", name="Alur Neon",
        feel="asphalt black, hot pink and amber, a street at midnight",
        audience="night food streets and burger joints, karaoke and arcades, car meets and sneaker drops that asked for a dark page",
        verticals=("food", "bakery", "clothing", "general", "salon"),
        styles=("studio", "bold", "playful"), theme="dark",
        palette={"bg": "#0C0A10", "surface": "#17131D", "text": "#F8EEF2", "muted": "#B5A7B0", "accent": "#FFB23E", "accent_2": "#FF4D8D"},
        fonts=("Barlow Condensed", "Figtree", 700),
        signature_element="a neon street: a pink-lit grid runs away under the headline, amber beams lean across it, the photograph pulls up close",
        keywords=("burger malam", "street food", "food truck", "karaoke", "arcade", "car meet", "sneaker", "kasut", "bundle", "satay", "lok lok", "char kuey teow"),
        image_cue="food or a product under neon signs at night, wet reflections",
    ),
    # ------------------------------------------------------------------ wall
    _z(
        key="galeri_putih", look="wall", name="Galeri Putih",
        feel="gallery white, soft black and one cobalt mark, hung with care",
        audience="art galleries and framers, photographers, architects and interior designers, ceramic and print studios",
        verticals=("general", "services", "clothing"),
        styles=("studio", "minimal", "elegant"), theme="bright",
        palette={"bg": "#F7F7F5", "surface": "#FFFFFF", "text": "#161616", "muted": "#5A5A58", "accent": "#1F3FBF", "accent_2": "#E8B33A"},
        fonts=("Instrument Serif", "Hanken Grotesk", 400),
        signature_element="one picture on a white wall: framed, mounted, hung from a wire, a small label beside it and a floor beneath",
        keywords=("galeri", "gallery", "bingkai", "framing", "jurugambar", "photographer", "arkitek", "architect", "interior design", "hiasan dalaman", "seramik", "art print", "pameran"),
        image_cue="a single work, room or object photographed square-on with even light",
    ),
    _z(
        key="galeri_kedai", look="wall", name="Galeri Kedai",
        feel="warm white, espresso and brick red, a menu hung like a show",
        audience="specialty cafes, patisseries, plated dining, small-batch food makers who want the dish shown like a piece",
        verticals=("food", "bakery"),
        styles=("studio", "minimal", "elegant"), theme="bright",
        palette={"bg": "#FBF9F6", "surface": "#FFFFFF", "text": "#241A16", "muted": "#64564F", "accent": "#A2331F", "accent_2": "#3F7D6B"},
        fonts=("Newsreader", "Hanken Grotesk", 500),
        signature_element="the dish as an exhibit: framed and mounted on the wall, a label beside it, a large numeral for every course",
        keywords=("specialty coffee", "kopi specialty", "patisserie", "plated", "fine dining", "omakase", "degustation", "small batch", "chef table", "brunch"),
        image_cue="one plate or cup from directly above on a plain surface",
    ),
    _z(
        key="galeri_malam", look="wall", name="Galeri Malam",
        feel="charcoal wall, warm white, brass and a spotlight",
        audience="galleries, photographers, tattoo and design studios, plated dining and boutiques that asked for a dark page",
        verticals=("general", "services", "clothing", "salon", "food", "bakery"),
        styles=("studio", "minimal", "elegant"), theme="dark",
        palette={"bg": "#161618", "surface": "#202023", "text": "#F2EFEA", "muted": "#ABA8A3", "accent": "#E5C07B", "accent_2": "#C8553D"},
        fonts=("Instrument Serif", "Hanken Grotesk", 400),
        signature_element="a night opening: the picture framed in pale wood on a charcoal wall, brass numerals beside each room",
        keywords=("galeri malam", "exhibition", "pameran seni", "art studio", "studio seni", "design studio", "portfolio", "portfolio jurugambar", "private dining"),
        image_cue="one lit work or object against a dark wall",
    ),
    # ------------------------------------------------------------------ echo
    _z(
        key="gema_kuning", look="echo", name="Gema Kuning",
        feel="white, black, taxi yellow and royal blue, loud and solid",
        audience="creative and marketing agencies, print and signage shops, event crews, streetwear and sticker brands",
        verticals=("services", "general", "clothing"),
        styles=("studio", "bold", "playful"), theme="bright",
        palette={"bg": "#FFFFFF", "surface": "#F5F5F2", "text": "#111111", "muted": "#555555", "accent": "#1D3FD1", "accent_2": "#FFC400"},
        fonts=("Archivo Black", "Figtree", 400),
        signature_element="letters you could pick up: the headline has a thick yellow side that swings with the pointer, the photograph is a slab with a blue one",
        keywords=("agensi", "agency", "marketing", "branding", "percetakan", "printing", "signage", "papan tanda", "sticker", "pelekat", "event crew", "streetwear"),
        image_cue="a bold product or team shot with strong colour and hard light",
    ),
    _z(
        key="gema_sambal", look="echo", name="Gema Sambal",
        feel="cream white, black, chilli red and lime, shouted from the stall",
        audience="burger and fried chicken joints, spicy noodle and nasi lemak brands, snack and sambal sellers",
        verticals=("food", "bakery"),
        styles=("studio", "bold", "playful"), theme="bright",
        palette={"bg": "#FFFCF5", "surface": "#FFFFFF", "text": "#151210", "muted": "#5C544E", "accent": "#C81E1E", "accent_2": "#A6D930"},
        fonts=("Anton", "Figtree", 400),
        signature_element="a signboard in three dimensions: the name with a thick lime side, the dish on a red slab",
        keywords=("burger", "ayam gunting", "fried chicken", "mee pedas", "spicy", "sambal viral", "nasi lemak", "korean noodle", "keropok", "snack", "kerepek", "wings"),
        image_cue="the dish close and stacked high, saturated colour",
    ),
    _z(
        key="gema_malam", look="echo", name="Gema Malam",
        feel="black, white, electric lime and violet, a poster after dark",
        audience="gaming and esports brands, gyms and fight clubs, music events, agencies and streetwear that asked for a dark page",
        verticals=("general", "services", "clothing", "food", "bakery", "salon"),
        styles=("studio", "bold", "playful"), theme="dark",
        palette={"bg": "#0B0B0D", "surface": "#17171B", "text": "#F7F7F2", "muted": "#ADADB5", "accent": "#C6F135", "accent_2": "#7C4DFF"},
        fonts=("Unbounded", "Figtree", 700),
        signature_element="a headline cut from a block: white letters with a violet side on black, the photograph a slab with a lime one",
        keywords=("gaming", "esports", "muay thai", "boxing", "tinju", "crossfit", "konsert", "concert", "festival", "rave", "skate", "streetwear"),
        image_cue="action or product shot with hard flash on a dark ground",
    ),
    # ------------------------------------------------------------------ prism
    _z(
        key="prisma_pagi", look="prism", name="Prisma Pagi",
        feel="white, ink, violet, mint and a wash of lilac, light through glass",
        audience="digital agencies and app studios, cosmetics and nail brands, collectible card and toy shops, optical shops",
        verticals=("services", "general", "salon"),
        styles=("studio", "bold", "playful"), theme="bright",
        palette={"bg": "#FBFAFF", "surface": "#FFFFFF", "text": "#17142B", "muted": "#59566E", "accent": "#6A35D9", "accent_2": "#3BD6B4"},
        fonts=("Bricolage Grotesque", "Figtree", 700),
        signature_element="a card that catches the light: the photograph edged in a violet-to-mint gradient, turning in the hand, glass wedges either side",
        keywords=("digital agency", "agensi digital", "app studio", "web design", "kad koleksi", "trading card", "pokemon", "toy shop", "kosmetik", "cosmetics", "holographic", "nail art"),
        image_cue="one product or screen on a pale ground with a coloured reflection",
    ),
    _z(
        key="prisma_gula", look="prism", name="Prisma Gula",
        feel="white, plum, hot pink and sky blue, soda-pop bright",
        audience="dessert cafes and ice cream bars, bubble tea, cake studios, party and balloon shops",
        verticals=("bakery", "food", "general"),
        styles=("studio", "playful", "bold"), theme="bright",
        palette={"bg": "#FFFAFC", "surface": "#FFFFFF", "text": "#2A1230", "muted": "#68566E", "accent": "#C2187A", "accent_2": "#4FC3F7"},
        fonts=("Outfit", "Figtree", 700),
        signature_element="a sweet in a display case: the photograph on a tilted card edged pink to blue, a sheen crossing it",
        keywords=("ice cream", "aiskrim", "gelato", "dessert cafe", "kafe dessert", "bubble tea", "cake studio", "kek hari jadi", "birthday cake", "belon", "balloon", "party"),
        image_cue="a bright dessert or drink close up on a pastel surface",
    ),
    _z(
        key="prisma_malam", look="prism", name="Prisma Malam",
        feel="black, pearl, magenta and cyan, a hologram in the dark",
        audience="digital and motion studios, game and card shops, DJs and clubs, beauty and phone accessory brands that asked for a dark page",
        verticals=("general", "services", "salon", "clothing", "food", "bakery"),
        styles=("studio", "bold", "playful"), theme="dark",
        palette={"bg": "#0A0A12", "surface": "#141420", "text": "#F3F2FA", "muted": "#A8A7BD", "accent": "#FF7AD9", "accent_2": "#22D3EE"},
        fonts=("Bricolage Grotesque", "Figtree", 700),
        signature_element="a hologram card in the dark: magenta running to cyan round the photograph, wedges of the same light either side",
        keywords=("motion studio", "game shop", "kedai game", "card shop", "club", "kelab malam", "nightlife", "phone accessories", "aksesori telefon", "led", "neon sign"),
        image_cue="one object with magenta and cyan rim light against black",
    ),
    # ------------------------------------------------------------------ slab
    _z(
        key="tugu_kapur", look="slab", name="Tugu Kapur",
        feel="chalk white, black and one signal orange, measured",
        audience="architects and builders, engineering and fabrication firms, furniture makers, consultancies, type and design studios",
        verticals=("services", "general"),
        styles=("studio", "minimal", "bold"), theme="bright",
        palette={"bg": "#F4F4F1", "surface": "#FFFFFF", "text": "#111111", "muted": "#575755", "accent": "#B83A08", "accent_2": "#1F1F1F"},
        fonts=("Space Grotesk", "Figtree", 600),
        signature_element="a standing stone: the photograph as a tall slab turned to show an orange side, on a page ruled in six columns",
        keywords=("arkitek", "architect", "kontraktor", "contractor", "pembinaan", "construction", "kejuruteraan", "engineering", "fabrication", "perabot", "furniture", "consultancy", "konsultan"),
        image_cue="a building, a material or one made object, straight-on and precise",
    ),
    _z(
        key="tugu_hijau", look="slab", name="Tugu Hijau",
        feel="paper white, deep green and brass yellow, plain and sure",
        audience="tea and coffee roasters, grocers and delis, butchers and fishmongers, knife and kitchenware shops",
        verticals=("food", "bakery", "general"),
        styles=("studio", "minimal", "classic"), theme="bright",
        palette={"bg": "#F9F8F4", "surface": "#FFFFFF", "text": "#14201A", "muted": "#55605A", "accent": "#17603F", "accent_2": "#E0B030"},
        fonts=("Familjen Grotesk", "Figtree", 700),
        signature_element="the product as a monument: a tall slab of the photograph with a green side, a full rule and a number over every section",
        keywords=("roastery", "kopi roaster", "tea house", "kedai teh", "deli", "grocer", "kedai runcit", "butcher", "daging segar", "ikan segar", "kitchenware", "peralatan dapur"),
        image_cue="one product standing upright on a plain ground, daylight",
    ),
    _z(
        key="tugu_malam", look="slab", name="Tugu Malam",
        feel="near black, bone white and one red line, monolithic",
        audience="architects and fabricators, studios, watch and audio brands, barbers and bars that asked for a dark page",
        verticals=("services", "general", "clothing", "salon", "food", "bakery"),
        styles=("studio", "minimal", "bold"), theme="dark",
        palette={"bg": "#0E0E0F", "surface": "#18181A", "text": "#EFEDE8", "muted": "#A6A4A0", "accent": "#FF6B57", "accent_2": "#D9D4C7"},
        fonts=("Space Grotesk", "Figtree", 600),
        signature_element="a monolith in the dark: the photograph as a tall slab with a red side, hairlines ruling the black behind it",
        keywords=("studio reka bentuk", "design firm", "fabricator", "bengkel besi", "metalwork", "barbershop", "speakeasy", "whisky", "hi-fi", "turntable", "monolith"),
        image_cue="one object or structure lit from the side against black",
    ),
    # ------------------------------------------------------------------ tier
    _z(
        key="anjung_batu", look="tier", name="Anjung Batu",
        feel="limestone white, graphite, deep red and brass, built to last",
        audience="law and accounting firms, developers and property agents, schools and associations, memorial and stone masons",
        verticals=("services", "general"),
        styles=("studio", "classic", "elegant"), theme="bright",
        palette={"bg": "#F5F4F0", "surface": "#FFFFFF", "text": "#1B1B1D", "muted": "#5A5A5E", "accent": "#8C1C2C", "accent_2": "#C9A227"},
        fonts=("Familjen Grotesk", "Figtree", 700),
        signature_element="a monument: the photograph stands on a brass step and a stone one above a ground line, each moving a little less than the last",
        keywords=("guaman", "peguam", "law firm", "akauntan", "accounting", "audit", "pemaju", "developer", "hartanah", "property", "persatuan", "association", "batu nisan"),
        image_cue="a building front, a boardroom or one person, formal and symmetrical",
    ),
    _z(
        key="anjung_hidang", look="tier", name="Anjung Hidang",
        feel="ivory, cocoa, pandan green and rose, a tiered stand",
        audience="wedding cake makers, kuih and dessert tables, high tea, catering and hantaran services",
        verticals=("bakery", "food"),
        styles=("studio", "classic", "elegant"), theme="bright",
        palette={"bg": "#FDFBF7", "surface": "#FFFFFF", "text": "#2A1E18", "muted": "#66584F", "accent": "#2F6B45", "accent_2": "#E79AA8"},
        fonts=("Outfit", "Figtree", 600),
        signature_element="a cake stand: the photograph on a rose step and a pale one, every card on two steps of its own",
        keywords=("kek kahwin", "wedding cake", "kek bertingkat", "tiered cake", "dessert table", "high tea", "hantaran", "katering", "catering", "kuih talam", "pelamin"),
        image_cue="a cake or a tray of kuih photographed straight on, centred",
    ),
    _z(
        key="anjung_malam", look="tier", name="Anjung Malam",
        feel="obsidian, sand white, gold and jade, a temple at night",
        audience="firms, hotels and halls, jewellers, steakhouses and lounges that asked for a dark page",
        verticals=("services", "general", "food", "bakery", "clothing", "salon"),
        styles=("studio", "classic", "bold"), theme="dark",
        palette={"bg": "#0F1011", "surface": "#1A1B1D", "text": "#F1EDE4", "muted": "#AAA69D", "accent": "#E2BD6B", "accent_2": "#2E9C7E"},
        fonts=("Familjen Grotesk", "Figtree", 700),
        signature_element="steps lit from below: the photograph on a jade step and a dark one, gold capitals above",
        keywords=("dewan", "banquet hall", "hotel", "steakhouse", "lounge", "kedai emas", "jeweller", "law office", "firma guaman", "grand opening", "majlis rasmi"),
        image_cue="a facade, hall or plated dish lit warm against the night, centred",
    ),
)

STUDIO_DIRECTIONS = STUDIO_DIRECTIONS + DEPTH_DIRECTIONS

DIRECTIONS = DIRECTIONS + STUDIO_DIRECTIONS

DIRECTION_BY_KEY: Dict[str, Direction] = {d.key: d for d in DIRECTIONS}


def look_of(direction: Optional[str]) -> str:
    """The studio look a direction key is drawn for, or ``""``."""
    d = DIRECTION_BY_KEY.get(str(direction or "").strip().lower())
    return d.look if d else ""


# ============================================================================
# SECTION SETS PER VERTICAL (§3b)
# ============================================================================

#: Section ids the plan must build, per vertical. F&B keeps the Menu; the
#: others never get one. ``optional`` sections exist only when the merchant
#: supplied what they need (gallery photos, testimonials, address).
SECTION_SETS: Dict[str, Dict[str, List[str]]] = {
    "food": {"required": ["hero", "menu", "about", "location", "contact", "footer"], "optional": ["gallery"]},
    "bakery": {"required": ["hero", "menu", "about", "location", "contact", "footer"], "optional": ["gallery"]},
    "clothing": {"required": ["hero", "koleksi", "saiz_penghantaran", "cara_order", "contact", "footer"], "optional": ["gallery"]},
    "salon": {"required": ["hero", "servis_harga", "tempah", "about", "location", "footer"], "optional": ["galeri_kerja"]},
    "services": {"required": ["hero", "perkhidmatan", "kawasan_liputan", "hubungi", "footer"], "optional": ["testimoni", "about"]},
    "general": {"required": ["hero", "produk", "about", "cara_order", "contact", "footer"], "optional": ["gallery"]},
}

SECTION_TITLES: Dict[str, Dict[str, str]] = {
    "hero": {"ms": "Hero", "en": "Hero"},
    "menu": {"ms": "Menu", "en": "Menu"},
    "about": {"ms": "Tentang Kami", "en": "About"},
    "location": {"ms": "Lokasi & Waktu", "en": "Location & Hours"},
    "contact": {"ms": "Hubungi", "en": "Contact"},
    "footer": {"ms": "Footer", "en": "Footer"},
    "gallery": {"ms": "Galeri", "en": "Gallery"},
    "koleksi": {"ms": "Koleksi", "en": "Collection"},
    "saiz_penghantaran": {"ms": "Saiz & Penghantaran", "en": "Sizes & Delivery"},
    "cara_order": {"ms": "Cara Order", "en": "How to Order"},
    "servis_harga": {"ms": "Servis & Harga", "en": "Services & Prices"},
    "tempah": {"ms": "Tempah", "en": "Book"},
    "galeri_kerja": {"ms": "Galeri Kerja", "en": "Our Work"},
    "perkhidmatan": {"ms": "Perkhidmatan", "en": "Services"},
    "kawasan_liputan": {"ms": "Kawasan Liputan", "en": "Areas Served"},
    "hubungi": {"ms": "Hubungi", "en": "Contact"},
    "testimoni": {"ms": "Testimoni", "en": "Testimonials"},
    "produk": {"ms": "Produk", "en": "Products"},
}

FNB_VERTICALS = ("food", "bakery")


def section_set_for(vertical: str) -> Dict[str, List[str]]:
    key = vertical if vertical in SECTION_SETS else "general"
    return {"required": list(SECTION_SETS[key]["required"]), "optional": list(SECTION_SETS[key]["optional"])}


# ============================================================================
# SELECTION
# ============================================================================

def _norm_style(style: Optional[str]) -> Optional[str]:
    if not style:
        return None
    s = str(style).strip().lower()
    return s if s in STYLE_TAGS else None


def _norm_theme(theme: Optional[str]) -> Optional[str]:
    if not theme:
        return None
    t = str(theme).strip().lower()
    if t in ("dark", "gelap"):
        return "dark"
    if t in ("light", "bright", "cerah"):
        return "bright"
    return None


def candidate_directions(
    vertical: str,
    *,
    theme: Optional[str] = "bright",
    style: Optional[str] = None,
    exclude: Iterable[str] = (),
) -> List[Direction]:
    """The directions a plan may choose from, in library order.

    Filters in priority order — theme (merchant's Cerah/Gelap toggle is a
    hard wall), style (the picker), vertical (section set) — and widens the
    vertical filter when it leaves nothing, so a *Doodle Kartun* pick on a
    salon still has a doodle direction to reach for. Theme and style are
    never widened: those are the merchant's explicit choices.
    """
    theme = _norm_theme(theme) or "bright"
    style = _norm_style(style)
    excluded = {e for e in exclude if e}
    vertical = vertical if vertical in VERTICALS else "general"

    def _filter(check_vertical: bool) -> List[Direction]:
        out = []
        for d in DIRECTIONS:
            if d.theme != theme:
                continue
            if style and style not in d.styles:
                continue
            if check_vertical and vertical not in d.verticals:
                continue
            out.append(d)
        return out

    pool = _filter(True) or _filter(False)
    rotated = [d for d in pool if d.key not in excluded]
    # A rolling-history exclusion can only shrink the pool, never empty it:
    # when every candidate was used recently, the least-recent one is fair.
    return rotated or pool


def _keyword_score(direction: Direction, text: str) -> int:
    score = 0
    for kw in direction.keywords:
        if kw in text:
            score += 3 if " " in kw else 2
    return score


def rank_directions(
    candidates: Sequence[Direction],
    *,
    text: str,
    vertical: str,
    seed: str = "",
) -> List[Direction]:
    """Order candidates by fit: keyword hits on the merchant's own words
    first, then vertical match, then a stable per-business tie-break so two
    identical briefs still walk the library instead of always taking the
    first row."""
    lowered = (text or "").lower()
    digest = hashlib.sha1((seed or "").encode("utf-8")).hexdigest()
    tie = int(digest[:8], 16)

    def _key(item: Tuple[int, Direction]):
        idx, d = item
        kw = _keyword_score(d, lowered)
        vert = 1 if vertical in d.verticals else 0
        # Rotate the tie-break start point with the seed.
        rot = (idx + tie) % max(1, len(candidates))
        return (-kw, -vert, rot)

    return [d for _, d in sorted(enumerate(candidates), key=_key)]


def pick_direction(
    vertical: str,
    *,
    text: str,
    theme: Optional[str] = "bright",
    style: Optional[str] = None,
    exclude: Iterable[str] = (),
    seed: str = "",
) -> Direction:
    """Deterministic closest-fit direction (the fallback when the plan model
    is unavailable, and the anchor the model is asked to choose among)."""
    ranked = rank_directions(
        candidate_directions(vertical, theme=theme, style=style, exclude=exclude),
        text=text, vertical=vertical, seed=seed,
    )
    return ranked[0]


def coverage_matrix() -> Dict[Tuple[str, str], List[str]]:
    """style × theme -> direction keys. Used by the tests that guarantee
    every merchant pick has at least two directions to rotate between."""
    out: Dict[Tuple[str, str], List[str]] = {(s, t): [] for s in STYLE_TAGS for t in THEMES}
    for d in DIRECTIONS:
        for s in d.styles:
            out[(s, d.theme)].append(d.key)
    return out


def google_fonts_link(display: str, body: str) -> str:
    """The single Google Fonts <link> for a validated pairing."""
    families = []
    for name in dict.fromkeys([display, body]):
        meta = ALLOWED_FONTS[name]
        families.append(f"family={name.replace(' ', '+')}:wght@{meta['weights']}")
    return (
        '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
        f'<link href="https://fonts.googleapis.com/css2?{"&".join(families)}&display=swap" rel="stylesheet">'
    )
