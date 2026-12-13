"""The theme the AI chose, as a fixed set of tokens the sections render with.

A ``Theme`` is the ONLY thing the design plan contributes to a composed
page: six colours, two font families, a type scale, a style variant and
three layout choices (hero composition, heading alignment, tone). Every
token is contrast-repaired here, once, so a section never has to check its
own colours: ``text`` reads on ``bg`` and ``surface``, ``primary`` reads
as text on both surfaces, ``on_primary`` reads on ``primary``. The agp
site shipped mustard prices on a chilli-red brand because
``--primary-color`` pointed at the darkened SECONDARY colour; a theme has
one primary and it is the plan's accent.

Every derived colour (hairlines, tints, the footer ink, the contact band)
is mixed HERE and written as plain hex. ``color-mix()`` computes to
``color(srgb …)``, which the visual gate's contrast check cannot read and
older Android WebViews do not paint at all.
"""

from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.services.theme_patcher import contrast_ratio, normalize_hex, relative_luminance

AA_TEXT = 4.5

#: Style variants: how the fixed section layouts are dressed.
#:   soft      – rounded cards, soft shadows (default)
#:   outline   – square corners, ink borders, hard offset shadows
#:   editorial – hairline rules, serif-friendly, no card chrome
VARIANTS = ("soft", "outline", "editorial")

#: What a hero WITH a photo looks like. ``cover`` = full-bleed photo under
#: a scrim, copy bottom-left. ``split`` = copy on the page colour beside a
#: framed photo. A hero without a photo is always the solid hero.
HERO_LAYOUTS = ("cover", "split")
#: Section headings: centred over the content, or flush left with the
#: lead beside them.
ALIGNMENTS = ("center", "left")
#: ``bold`` = the closing contact band is filled with the primary colour;
#: ``quiet`` = it is a tinted band.
TONES = ("bold", "quiet")

_OUTLINE_DIRECTIONS = ("coret_ceria", "doodle_malam", "pesta_neon", "halal_street", "barber_tegas", "bengkel_yakin", "api_malam")
_EDITORIAL_DIRECTIONS = ("mewah_cerah", "warisan_malam", "butik_runway", "runway_malam", "studio_fokus", "studio_malam", "kedai_kek")

_FALLBACK_LIGHT = {"bg": "#FFFBF5", "surface": "#FFFFFF", "text": "#1C1917", "muted": "#57534E", "accent": "#B91C1C", "accent_2": "#1C1917"}
_FALLBACK_DARK = {"bg": "#141210", "surface": "#1F1B17", "text": "#F5F0E8", "muted": "#C7BFB3", "accent": "#F59E0B", "accent_2": "#F5F0E8"}

_SYSTEM_FALLBACK = "system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif"
_SERIF_FALLBACK = "Georgia, 'Times New Roman', serif"
_ROUNDED_FALLBACK = "'Trebuchet MS', system-ui, -apple-system, 'Segoe UI', sans-serif"

_DEFAULT_DISPLAY = "Plus Jakarta Sans"
_DEFAULT_BODY = "Inter"
#: Weights requested for a family that is not on the curated allowlist.
_UNLISTED_WEIGHTS = (400, 500, 600, 700, 800)
_BODY_WEIGHTS = (400, 500, 600, 700)


def _font_meta(name: str) -> Optional[Dict[str, str]]:
    try:
        from app.services.design_directions import ALLOWED_FONTS
        return ALLOWED_FONTS.get(name)
    except Exception:
        return None


def served_weights(name: str) -> List[int]:
    """The weights Google Fonts serves for ``name``. Asking for a weight a
    family does not have drops the WHOLE family from the stylesheet: seven
    library directions (Archivo Black, Instrument Serif) were shipping
    their headlines in the system font because the link always asked for
    600;700;800."""
    meta = _font_meta(name)
    if not meta:
        return list(_UNLISTED_WEIGHTS)
    out = [int(w) for w in str(meta.get("weights") or "").split(";") if w.strip().isdigit()]
    return out or [400]


def nearest_weight(name: str, wanted: Any, default: int = 700) -> int:
    try:
        target = int(wanted)
    except (TypeError, ValueError):
        target = default
    return min(served_weights(name), key=lambda w: (abs(w - target), -w))


def font_class(name: str) -> str:
    meta = _font_meta(name)
    return str(meta.get("class")) if meta else "grotesk"


@dataclass
class Theme:
    bg: str
    surface: str
    text: str
    muted: str
    primary: str
    on_primary: str
    accent: str
    display_font: str = "Inter"
    body_font: str = "Inter"
    variant: str = "soft"
    dark: bool = False
    radius: str = "1rem"
    source: str = "plan"
    repairs: List[str] = field(default_factory=list)
    #: Layout choices (see HERO_LAYOUTS / ALIGNMENTS / TONES).
    hero: str = "cover"
    align: str = "center"
    tone: str = "bold"
    #: Typography: the display weight the family really serves, and the
    #: modular scale ratio that sizes H1 and H2.
    display_weight: int = 700
    scale: float = 1.25
    direction: str = ""
    #: The accent as the plan gave it, for FILLS only (the heading rule,
    #: badges, the signature frame). ``accent`` is darkened until it reads
    #: at 3:1 on the page, which turns a signboard yellow into mustard; a
    #: fill carries its own text colour, so it can stay the brand colour.
    accent_fill: str = ""

    @property
    def fonts_href(self) -> str:
        display_weights = sorted({self.display_weight, nearest_weight(self.display_font, 700)})
        families: Dict[str, List[int]] = {}
        if self.display_font:
            families[self.display_font] = list(display_weights)
        if self.body_font:
            body = [w for w in _BODY_WEIGHTS if w in served_weights(self.body_font)] or served_weights(self.body_font)[:1]
            families[self.body_font] = sorted(set(families.get(self.body_font, [])) | set(body))
        parts = [f"family={name.replace(' ', '+')}:wght@{';'.join(str(w) for w in weights)}" for name, weights in families.items()]
        return "https://fonts.googleapis.com/css2?" + "&".join(parts) + "&display=swap"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "bg": self.bg, "surface": self.surface, "text": self.text, "muted": self.muted,
            "primary": self.primary, "on_primary": self.on_primary, "accent": self.accent,
            "display_font": self.display_font, "body_font": self.body_font, "variant": self.variant,
            "dark": self.dark, "radius": self.radius, "source": self.source, "repairs": list(self.repairs),
            "hero": self.hero, "align": self.align, "tone": self.tone,
            "display_weight": self.display_weight, "scale": self.scale, "direction": self.direction,
            "accent_fill": self.accent_fill or self.accent,
        }

    #: The tokens the rest of the pipeline reads (extract_theme_tokens, widgets).
    def tokens(self) -> Dict[str, str]:
        return {
            "primary": self.primary, "secondary": self.accent, "accent": self.accent,
            "background": self.bg, "surface": self.surface, "text": self.text, "text_muted": self.muted,
        }


# ---------------------------------------------------------------------------
# Colour
# ---------------------------------------------------------------------------

def _hex(value: Optional[str], default: str) -> str:
    return normalize_hex(value or "") or default


def _rgb(colour: str) -> tuple:
    h = (normalize_hex(colour) or "#000000").lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def mix(a: str, b: str, share: float) -> str:
    """``share`` of ``a`` over ``b`` as hex: mix("#000", "#fff", .25) is a
    light grey. The plain-hex stand-in for ``color-mix()``."""
    share = max(0.0, min(1.0, float(share)))
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    return "#{:02X}{:02X}{:02X}".format(
        round(ra * share + rb * (1 - share)), round(ga * share + gb * (1 - share)), round(ba * share + bb * (1 - share)),
    )


def rgba(colour: str, alpha: float) -> str:
    r, g, b = _rgb(colour)
    return f"rgba({r},{g},{b},{alpha:g})"


def _readable(fg: str, backgrounds: List[str], target: float = AA_TEXT) -> str:
    """``fg`` nudged within its own hue until it reads on every background;
    black or white when no shade of that hue can."""
    from app.services.contrast_guard import adjust_for_contrast
    fixed = adjust_for_contrast(fg, backgrounds, target)
    if fixed:
        return fixed
    dark_ok = all(contrast_ratio("#111111", bg) >= target for bg in backgrounds)
    return "#111111" if dark_ok else "#FFFFFF"


def _on(colour: str) -> str:
    """Text colour for a solid ``colour`` fill: white or near-black.

    White wins whenever it clears AA on the fill, even where near-black
    would score higher: on a saturated mid-tone (a brand red, an orange,
    a green) dark text measures well and reads muddy, and white is what a
    designer would set. Near-black is for fills too light for white."""
    white = contrast_ratio("#FFFFFF", colour)
    if white >= AA_TEXT:
        return "#FFFFFF"
    return "#FFFFFF" if white >= contrast_ratio("#111111", colour) else "#111111"


#: A fill fainter than this against the page is not a visible shape.
MIN_FILL_CONTRAST = 1.3


def repair_contrast(theme: Theme) -> Theme:
    surfaces = [theme.bg, theme.surface]
    given_accent = theme.accent
    text = _readable(theme.text, surfaces)
    if text != theme.text:
        theme.repairs.append(f"text {theme.text}->{text}")
        theme.text = text
    muted = _readable(theme.muted, surfaces)
    if muted != theme.muted:
        theme.repairs.append(f"muted {theme.muted}->{muted}")
        theme.muted = muted
    # The primary is used as TEXT (prices, links) on both surfaces and as a
    # FILL under on_primary. The fill may stay the brand colour; the text
    # use is what has to read.
    primary_text = _readable(theme.primary, surfaces)
    if primary_text != theme.primary:
        theme.repairs.append(f"primary {theme.primary}->{primary_text}")
        theme.primary = primary_text
    theme.on_primary = _on(theme.primary)
    accent = _readable(theme.accent, surfaces, 3.0)  # accent is decorative: rules, badges
    if accent != theme.accent:
        theme.repairs.append(f"accent {theme.accent}->{accent}")
        theme.accent = accent
    visible = all(contrast_ratio(given_accent, s) >= MIN_FILL_CONTRAST for s in surfaces)
    theme.accent_fill = given_accent if visible else theme.accent
    return theme


def derived_colours(theme: Theme) -> Dict[str, str]:
    """Every colour the stylesheet uses beyond the seven theme tokens, as
    hex (or rgba for shadows and glass). Text placed on a derived fill is
    checked here: a tint that would drop the body text, the muted text or
    the primary below AA is lightened until it does not."""
    bg, text, primary = theme.bg, theme.text, theme.primary
    tint = bg
    for share in (0.07, 0.05, 0.03):
        candidate = mix(primary, bg, share)
        if all(contrast_ratio(c, candidate) >= AA_TEXT for c in (text, theme.muted, primary)):
            tint = candidate
            break
    tint_2 = mix(primary, bg, 0.13)
    # The quiet order pill: primary text on a primary tint, or the filled
    # button when that pairing would be faint.
    if contrast_ratio(primary, tint_2) >= AA_TEXT:
        pill_bg, pill_fg = tint_2, primary
    else:
        pill_bg, pill_fg = primary, theme.on_primary
    # A brand button over a photograph must not sink into the scrim.
    if contrast_ratio(primary, "#1E1E1E") >= 2.6:
        cta_dark_bg, cta_dark_fg = primary, theme.on_primary
    else:
        cta_dark_bg = "#FFFFFF"
        cta_dark_fg = primary if contrast_ratio(primary, "#FFFFFF") >= AA_TEXT else "#111111"
    if theme.tone == "bold":
        band_bg, band_fg = primary, theme.on_primary
        band_muted = mix(band_fg, band_bg, 0.84)
        if contrast_ratio(band_muted, band_bg) < AA_TEXT:
            band_muted = band_fg
        band_btn_bg, band_btn_fg = band_fg, primary
        band_line = mix(band_fg, band_bg, 0.42)
        band_rule = band_fg
    else:
        band_bg = tint if tint != bg else theme.surface
        band_fg = text
        band_muted = theme.muted if contrast_ratio(theme.muted, band_bg) >= AA_TEXT else text
        band_btn_bg, band_btn_fg = primary, theme.on_primary
        band_line = mix(text, band_bg, 0.26)
        band_rule = theme.accent_fill or theme.accent
    # The promotion band: the accent as a fill, shifted a shade when
    # neither white nor near-black text would be readable on it.
    promo_bg = theme.accent_fill or theme.accent
    promo_fg = _on(promo_bg)
    away = "#FFFFFF" if promo_fg == "#111111" else "#000000"
    for share in (0.06, 0.12, 0.18, 0.26, 0.36):
        if contrast_ratio(promo_fg, promo_bg) >= AA_TEXT:
            break
        promo_bg = mix(away, theme.accent_fill or theme.accent, share)
    if theme.dark:
        ink = mix(bg, "#000000", 0.55)
    else:
        ink = mix(text, "#000000", 0.5) if relative_luminance(text) < 0.08 else "#0E0C0A"
    return {
        "line": mix(text, bg, 0.12),
        "line_strong": mix(text, bg, 0.26),
        "tint": tint,
        "tint_2": tint_2,
        "pill_bg": pill_bg,
        "pill_fg": pill_fg,
        "cta_dark_bg": cta_dark_bg,
        "cta_dark_fg": cta_dark_fg,
        "cta_glow": rgba(primary, 0.38),
        "band_bg": band_bg,
        "band_fg": band_fg,
        "band_muted": band_muted,
        "band_btn_bg": band_btn_bg,
        "band_btn_fg": band_btn_fg,
        "band_line": band_line,
        "band_rule": band_rule,
        "promo_bg": promo_bg,
        "promo_fg": promo_fg,
        "ink": ink,
        "nav_bg": rgba(bg, 0.9),
        "accent_soft": rgba(theme.accent_fill or theme.accent, 0.22),
        "dot": rgba(theme.accent, 0.35),
    }


# ---------------------------------------------------------------------------
# Building a theme
# ---------------------------------------------------------------------------

def variant_for(direction: str = "", design_style: Optional[str] = None, surface: Optional[str] = None) -> str:
    """The merchant's style chip decides first, then the direction's own
    look, then the plan's ``layout.surface`` (a custom direction has no
    entry in the lists), then soft."""
    style = (design_style or "").strip().lower()
    if style in ("bold", "doodle", "playful"):
        return "outline"
    if style in ("elegant", "classic"):
        return "editorial"
    key = (direction or "").lower()
    if any(k in key for k in _OUTLINE_DIRECTIONS):
        return "outline"
    if any(k in key for k in _EDITORIAL_DIRECTIONS):
        return "editorial"
    wanted = (surface or "").strip().lower()
    return wanted if wanted in VARIANTS else "soft"


def hero_for(treatment: Optional[str]) -> str:
    """Plan hero treatment → the composed hero used when there is a photo.
    Only an explicit full-bleed plan gets the cover hero; every other
    treatment keeps the copy on the page colour beside the photo."""
    key = str(treatment or "").strip().lower().replace("_", "-").replace(" ", "-")
    if not key or key == "photo-full-bleed":
        return "cover"
    return "split"


def align_for(variant: str, wanted: Optional[str] = None, layout_notes: str = "") -> str:
    key = (wanted or "").strip().lower()
    if key in ("centre", "centered", "centred"):
        key = "center"
    if key in ALIGNMENTS:
        return key
    notes = (layout_notes or "").lower()
    if "left-aligned" in notes or "flush left" in notes or "left aligned" in notes:
        return "left"
    if "centred" in notes or "centered" in notes:
        return "center"
    return "center" if variant == "soft" else "left"


def tone_for(variant: str, wanted: Optional[str] = None, design_style: Optional[str] = None) -> str:
    key = (wanted or "").strip().lower()
    if key in TONES:
        return key
    style = (design_style or "").strip().lower()
    if style in ("elegant", "minimal", "classic"):
        return "quiet"
    if style in ("bold", "playful", "doodle"):
        return "bold"
    return "quiet" if variant == "editorial" else "bold"


def scale_ratio(value: Any, default: float = 1.25) -> float:
    """"1.333 perfect fourth" → 1.333, clamped to the scales the library names."""
    m = re.search(r"\d(?:\.\d+)?", str(value if value is not None else ""))
    try:
        ratio = float(m.group(0)) if m else default
    except ValueError:
        ratio = default
    return max(1.2, min(1.618, ratio))


def default_theme(dark: bool = False, design_style: Optional[str] = None) -> Theme:
    pal = _FALLBACK_DARK if dark else _FALLBACK_LIGHT
    variant = variant_for("", design_style)
    theme = Theme(
        bg=pal["bg"], surface=pal["surface"], text=pal["text"], muted=pal["muted"],
        primary=pal["accent"], on_primary="#FFFFFF", accent=pal["accent_2"],
        display_font=_DEFAULT_DISPLAY, body_font=_DEFAULT_BODY, variant=variant,
        dark=dark, source="fallback", hero="cover", align=align_for(variant),
        tone=tone_for(variant, design_style=design_style), display_weight=800, scale=1.25,
    )
    return repair_contrast(theme)


def theme_from_plan(plan: Any, *, color_mode: str = "light", design_style: Optional[str] = None,
                    brand_colors: Optional[Dict[str, str]] = None) -> Theme:
    """A repaired ``Theme`` from a design plan (``DesignPlan`` or its
    ``as_dict()``). Missing or malformed plan → the fallback theme."""
    dark = str(color_mode or "").lower() == "dark"
    if plan is None:
        return default_theme(dark, design_style)
    data = plan.as_dict() if hasattr(plan, "as_dict") else (plan if isinstance(plan, dict) else {})
    palette = data.get("palette") if isinstance(data.get("palette"), dict) else {}
    typ = data.get("type") if isinstance(data.get("type"), dict) else {}
    layout = data.get("layout") if isinstance(data.get("layout"), dict) else {}
    if str(data.get("theme") or "").lower() == "dark":
        dark = True
    fallback = _FALLBACK_DARK if dark else _FALLBACK_LIGHT
    primary = _hex(palette.get("accent"), fallback["accent"])
    if brand_colors and normalize_hex(str(brand_colors.get("primary") or "")):
        primary = normalize_hex(str(brand_colors["primary"]))
    direction = str(data.get("direction") or "")
    variant = variant_for(direction, design_style, layout.get("surface"))
    display_font = str(typ.get("display") or _DEFAULT_DISPLAY).strip() or _DEFAULT_DISPLAY
    body_font = str(typ.get("body") or _DEFAULT_BODY).strip() or _DEFAULT_BODY
    theme = Theme(
        bg=_hex(palette.get("bg"), fallback["bg"]),
        surface=_hex(palette.get("surface"), fallback["surface"]),
        text=_hex(palette.get("text"), fallback["text"]),
        muted=_hex(palette.get("muted"), fallback["muted"]),
        primary=primary,
        on_primary="#FFFFFF",
        accent=_hex(palette.get("accent_2"), fallback["accent_2"]),
        display_font=display_font,
        body_font=body_font,
        variant=variant,
        dark=dark,
        source=str(data.get("source") or "plan"),
        hero=hero_for(data.get("hero_treatment")),
        align=align_for(variant, layout.get("align"), str(data.get("layout_notes") or "")),
        tone=tone_for(variant, layout.get("tone"), design_style),
        display_weight=nearest_weight(display_font, typ.get("display_weight"), 700),
        scale=scale_ratio(typ.get("scale")),
        direction=direction,
    )
    # The background must agree with the mode: a plan that answered "dark"
    # with a cream page is repainted to the fallback neutrals.
    if dark and relative_luminance(theme.bg) > 0.3:
        theme.bg, theme.surface, theme.text, theme.muted = fallback["bg"], fallback["surface"], fallback["text"], fallback["muted"]
        theme.repairs.append("dark mode: neutrals replaced")
    if not dark and relative_luminance(theme.bg) < 0.4:
        theme.bg, theme.surface, theme.text, theme.muted = fallback["bg"], fallback["surface"], fallback["text"], fallback["muted"]
        theme.repairs.append("light mode: neutrals replaced")
    return repair_contrast(theme)


# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------

def _font_stack(name: str) -> str:
    safe = name.replace("'", "")
    fallback = {"serif": _SERIF_FALLBACK, "rounded": _ROUNDED_FALLBACK}.get(font_class(name), _SYSTEM_FALLBACK)
    return f"'{safe}', {fallback}"


def _type_tokens(theme: Theme) -> Dict[str, str]:
    """H1/H2 sizes from the plan's modular scale. The scale sets the
    DESKTOP ceiling; the phone floor is fixed so a dramatic ratio never
    pushes a headline off a 390px screen."""
    ratio = theme.scale
    h1_max = max(3.1, min(5.0, ratio ** 6))
    h2_max = max(2.0, min(3.1, ratio ** 4))
    klass = font_class(theme.display_font)
    wide = theme.display_font in ("Unbounded", "Syne", "Archivo Black")
    if wide:
        h1_max, h2_max = min(h1_max, 3.6), min(h2_max, 2.4)
    if theme.variant == "outline":
        track = "0"
    elif klass == "serif":
        track = "-0.012em"
    else:
        track = "-0.022em"
    return {
        "h1": f"clamp({'2.05rem' if wide else '2.4rem'},1.3rem + {'4.2' if wide else '5'}vw,{h1_max:.2f}rem)",
        "h2": f"clamp({'1.6rem' if wide else '1.8rem'},1.2rem + 2.6vw,{h2_max:.2f}rem)",
        "track": track,
    }


_VARIANT_TOKENS = {
    "soft": {
        "radius": "1.125rem", "radius_lg": "1.75rem", "btn_radius": "999px",
        "card_border": "1px solid var(--line)",
        "card_shadow": "0 1px 2px rgba(20,14,8,.05),0 14px 34px -14px rgba(20,14,8,.16)",
        "card_shadow_hover": "0 2px 6px rgba(20,14,8,.06),0 28px 54px -18px rgba(20,14,8,.26)",
    },
    "outline": {
        "radius": "0", "radius_lg": "0", "btn_radius": "0",
        "card_border": "2px solid var(--text-color)",
        "card_shadow": "5px 5px 0 var(--text-color)",
        "card_shadow_hover": "8px 8px 0 var(--text-color)",
    },
    "editorial": {
        "radius": "0.25rem", "radius_lg": "0.375rem", "btn_radius": "0.25rem",
        "card_border": "1px solid var(--line-strong)",
        "card_shadow": "none",
        "card_shadow_hover": "0 18px 40px -22px rgba(20,14,8,.3)",
    },
}

_BASE_CSS = """
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-behavior:smooth;scroll-padding-top:5rem}
body{margin:0;background:var(--bg-color);color:var(--text-color);font-family:var(--font-body);line-height:1.6;overflow-x:hidden;overflow-wrap:anywhere;-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale}
img,video,iframe{max-width:100%}
h1,h2,h3,h4{font-family:var(--font-heading);font-weight:var(--hw);line-height:1.12;letter-spacing:var(--track);margin:0;color:var(--text-color);text-wrap:balance}
p{margin:0}
a{color:inherit}
::selection{background:var(--primary-color);color:var(--on-primary)}
.bs-wrap{width:100%;max-width:76rem;margin:0 auto;padding:0 var(--gutter)}
.bs-section{padding:var(--section) 0;scroll-margin-top:4rem}
.bs-section.bs-alt{background:var(--surface-color)}
/* section heading */
.bs-head{max-width:44rem;margin:0 auto clamp(2rem,4.5vw,3.25rem);text-align:center}
.bs-h2{font-size:var(--h2);margin:0}
.bs-rule{width:3rem;height:3px;background:var(--accent-fill);margin:1.1rem auto 0;border-radius:var(--btn-radius)}
.bs-lead{color:var(--text-muted);font-size:1.0625rem;line-height:1.65;max-width:38rem;margin:1.1rem auto 0}
/* buttons: always icon + label, never wider than the viewport */
.bs-btn{display:inline-flex;align-items:center;justify-content:center;gap:.6rem;min-height:3.125rem;padding:.8rem 1.5rem;border-radius:var(--btn-radius);font-family:var(--font-body);font-weight:700;font-size:1rem;line-height:1.2;text-decoration:none;max-width:100%;white-space:normal;text-align:left;border:2px solid transparent;cursor:pointer;transition:transform .18s ease,box-shadow .18s ease,background-color .18s ease,border-color .18s ease,color .18s ease}
.bs-btn svg{width:1.25rem;height:1.25rem;flex:0 0 auto;fill:currentColor}
.bs-btn-primary,.bs-btn-wa{background:var(--primary-color);color:var(--on-primary);border-color:var(--primary-color);box-shadow:0 10px 24px -12px var(--cta-glow)}
.bs-btn-ghost{background:transparent;color:var(--text-color);border-color:var(--line-strong)}
.bs-btn-ghost.bs-on-dark{color:#fff;border-color:rgba(255,255,255,.72);background:rgba(255,255,255,.1)}
@media (hover:hover){.bs-btn:hover{transform:translateY(-2px)}.bs-btn-primary:hover,.bs-btn-wa:hover{box-shadow:0 16px 30px -12px var(--cta-glow)}.bs-btn-ghost:hover{border-color:var(--text-color)}.bs-btn-ghost.bs-on-dark:hover{border-color:#fff;background:rgba(255,255,255,.2)}}
.bs-btn:active{transform:translateY(0)}
/* nav */
.bs-nav{position:sticky;top:0;z-index:50;background:var(--nav-bg);-webkit-backdrop-filter:saturate(1.4) blur(12px);backdrop-filter:saturate(1.4) blur(12px);border-bottom:1px solid var(--line)}
.bs-nav .bs-wrap{display:flex;align-items:center;justify-content:space-between;gap:1rem;min-height:4.25rem}
.bs-brand{display:flex;align-items:center;gap:.65rem;font-family:var(--font-heading);font-weight:var(--hw);font-size:1.15rem;letter-spacing:var(--track);text-decoration:none;min-width:0;color:var(--text-color)}
.bs-brand img{height:2.5rem;width:auto;max-width:8rem;object-fit:contain}
.bs-brand span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@media (max-width:639px){.bs-nav .bs-brand{font-size:1.02rem;padding:.5rem 0}.bs-nav .bs-brand span{white-space:normal;overflow:visible;text-overflow:clip;line-height:1.15;overflow-wrap:anywhere}}
.bs-nav-links{display:none;gap:.25rem;list-style:none;margin:0;padding:0;font-weight:600;font-size:.95rem}
.bs-nav-links a{display:inline-flex;align-items:center;min-height:2.5rem;padding:.4rem .9rem;border-radius:var(--btn-radius);text-decoration:none;color:var(--text-color);transition:background-color .15s ease}
@media (hover:hover){.bs-nav-links a:hover{background:var(--tint-2)}}
.bs-nav-end{display:flex;align-items:center;gap:.5rem;flex:0 0 auto}
.bs-nav .bs-btn{min-height:2.75rem;padding:.5rem 1.1rem;font-size:.92rem;box-shadow:none}
.bs-nav .bs-btn .bs-btn-text{display:none}
@media (max-width:879px){.bs-nav-end > .bs-btn-wa{display:none}}
.bs-drawer{position:relative}
.bs-drawer summary{list-style:none;display:inline-flex;align-items:center;justify-content:center;width:2.75rem;height:2.75rem;border:2px solid var(--line-strong);border-radius:var(--btn-radius);cursor:pointer;color:var(--text-color)}
.bs-drawer summary::-webkit-details-marker{display:none}
.bs-drawer summary svg{width:1.35rem;height:1.35rem;fill:currentColor}
.bs-drawer[open] summary{background:var(--text-color);color:var(--bg-color);border-color:var(--text-color)}
.bs-drawer-panel{position:absolute;right:0;top:calc(100% + .7rem);width:min(19rem,calc(100vw - 2.5rem));display:grid;gap:.15rem;padding:.6rem;background:var(--bg-color);border:var(--card-border);border-radius:var(--radius);box-shadow:0 26px 60px -16px rgba(0,0,0,.34)}
.bs-drawer-panel a.bs-drawer-link{display:flex;align-items:center;min-height:2.9rem;padding:.6rem .9rem;border-radius:var(--btn-radius);text-decoration:none;font-weight:600;color:var(--text-color)}
.bs-drawer-panel .bs-btn{margin-top:.4rem;width:100%}
.bs-drawer-panel .bs-btn .bs-btn-text{display:inline}
@media (min-width:880px){.bs-nav-links{display:flex}.bs-nav .bs-btn .bs-btn-text{display:inline}.bs-drawer{display:none}}
/* hero: photo cover (default) */
.bs-hero{position:relative;display:flex;flex-direction:column;justify-content:flex-end;min-height:min(88vh,48rem);color:#fff;isolation:isolate;overflow:hidden}
.bs-hero-media{position:absolute;inset:0;z-index:-2}
.bs-hero-media img{width:100%;height:100%;object-fit:cover;display:block}
.bs-hero-scrim{position:absolute;inset:0;z-index:-1;background:linear-gradient(180deg,rgba(0,0,0,.24) 0%,rgba(0,0,0,.4) 42%,rgba(0,0,0,.84) 100%)}
.bs-hero .bs-wrap{padding-top:5rem;padding-bottom:6.5rem;position:relative;z-index:1}
@media (min-width:768px){.bs-hero .bs-wrap{padding-bottom:clamp(3rem,6vw,4.5rem)}}
.bs-hero-copy{min-width:0}
.bs-kicker{display:inline-flex;align-items:center;gap:.7rem;max-width:100%;margin-bottom:1.1rem;font-weight:700;font-size:.8rem;line-height:1.3;letter-spacing:.14em;text-transform:uppercase;color:inherit}
.bs-kicker::before{content:"";flex:0 0 auto;width:2rem;height:2px;background:currentColor}
.bs-h1{font-size:var(--h1);line-height:1.04;max-width:17ch;color:inherit}
.bs-sub{margin-top:1.25rem;font-size:clamp(1.0625rem,.98rem + .5vw,1.3rem);line-height:1.55;max-width:36rem;color:inherit}
.bs-cta-row{display:flex;flex-wrap:wrap;gap:.75rem;margin-top:1.9rem}
.bs-cta-row .bs-btn{flex:1 1 auto}
@media (min-width:640px){.bs-cta-row .bs-btn{flex:0 0 auto}}
.bs-hero-note{margin-top:1.5rem;display:flex;flex-wrap:wrap;gap:.55rem 1.5rem;font-size:.95rem;font-weight:500;line-height:1.4}
.bs-hero-note span{display:inline-flex;align-items:center;gap:.5rem;min-width:0}
.bs-hero-note svg{width:1.05rem;height:1.05rem;flex:0 0 auto;fill:currentColor}
.bs-hero .bs-btn-wa{background:var(--cta-dark-bg);color:var(--cta-dark-fg);border-color:var(--cta-dark-bg);box-shadow:0 14px 30px -14px rgba(0,0,0,.6)}
.bs-ai-label{position:absolute;right:.6rem;top:.6rem;z-index:1;padding:.15rem .45rem;border-radius:4px;background:rgba(0,0,0,.6);color:#fff;font-size:.68rem;font-weight:600;pointer-events:none}
/* hero: copy beside a framed photo */
.bs-hero[data-hero="split"]{display:block;min-height:0;overflow:visible;color:var(--text-color);background:var(--bg-color)}
.bs-hero[data-hero="split"] .bs-wrap{display:grid;grid-template-columns:minmax(0,1fr);align-items:center;gap:clamp(2rem,5vw,4.5rem);padding-top:clamp(2.5rem,6vw,5rem);padding-bottom:clamp(3rem,6vw,5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{position:relative;min-width:0}
.bs-hero[data-hero="split"] .bs-hero-media{position:relative;inset:auto;z-index:1;aspect-ratio:4/3;overflow:hidden;border-radius:var(--radius-lg);border:var(--card-border);box-shadow:var(--card-shadow)}
.bs-hero[data-hero="split"] .bs-hero-scrim{display:none}
.bs-hero[data-hero="split"] .bs-kicker{color:var(--primary-color)}
.bs-hero[data-hero="split"] .bs-sub{color:var(--text-muted)}
.bs-hero[data-hero="split"] .bs-hero-note{color:var(--text-muted)}
.bs-hero[data-hero="split"] .bs-hero-note svg{fill:var(--primary-color)}
.bs-hero[data-hero="split"] .bs-btn-wa{background:var(--primary-color);color:var(--on-primary);border-color:var(--primary-color);box-shadow:0 10px 24px -12px var(--cta-glow)}
@media (min-width:900px){
.bs-hero[data-hero="split"] .bs-wrap{grid-template-columns:minmax(0,1.05fr) minmax(0,.95fr)}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:38rem;width:100%}
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";position:absolute;z-index:0;right:-1.25rem;bottom:-1.25rem;width:62%;height:62%;background:var(--tint-2);border-radius:var(--radius-lg)}
}
/* hero: no photo */
.bs-hero.bs-hero-solid{display:block;min-height:0;overflow:hidden;color:var(--text-color);background:var(--tint)}
.bs-hero.bs-hero-solid::before{content:"";position:absolute;z-index:-1;top:0;right:0;width:min(46rem,70%);height:100%;background-image:radial-gradient(var(--dot) 1.5px,transparent 1.6px);background-size:22px 22px;-webkit-mask-image:linear-gradient(250deg,#000 0%,transparent 72%);mask-image:linear-gradient(250deg,#000 0%,transparent 72%)}
.bs-hero.bs-hero-solid .bs-wrap{display:grid;grid-template-columns:minmax(0,1fr);align-items:center;gap:clamp(2rem,5vw,4rem);padding-top:clamp(3rem,7vw,6rem);padding-bottom:clamp(3rem,7vw,6rem)}
.bs-hero.bs-hero-solid .bs-hero-figure{display:none}
.bs-hero.bs-hero-solid .bs-kicker{color:var(--primary-color)}
.bs-hero.bs-hero-solid .bs-h1{max-width:18ch}
.bs-hero .bs-h1.bs-h1-long{font-size:calc(var(--h1) * .84);line-height:1.08;max-width:23ch}
.bs-hero.bs-hero-solid .bs-sub{color:var(--text-muted)}
.bs-hero.bs-hero-solid .bs-hero-note{color:var(--text-muted)}
.bs-hero.bs-hero-solid .bs-hero-note svg{fill:var(--primary-color)}
.bs-hero.bs-hero-solid .bs-btn-wa{background:var(--primary-color);color:var(--on-primary);border-color:var(--primary-color);box-shadow:0 10px 24px -12px var(--cta-glow)}
.bs-hero.bs-hero-solid .bs-btn-ghost.bs-on-dark,.bs-hero[data-hero="split"] .bs-btn-ghost.bs-on-dark{color:var(--text-color);border-color:var(--line-strong);background:transparent}
/* The page-wide safety CSS gives every photo-less #home a 60vh floor and 6rem of top padding (for the fixed header of model-written pages). This header is sticky, so both are dead space here; the doubled class only raises specificity above that rule. */
section[id="home"].bs-hero.bs-hero-solid.bs-hero-solid{min-height:0!important;padding-top:0!important}
@media (min-width:900px){.bs-hero.bs-hero-solid .bs-wrap.bs-has-card{grid-template-columns:minmax(0,1.15fr) minmax(0,.85fr)}}
.bs-hero-card{min-width:0;padding:clamp(1.25rem,2.5vw,1.9rem);background:var(--bg-color);border:var(--card-border);border-radius:var(--radius-lg);box-shadow:var(--card-shadow)}
.bs-hero-card-title{display:block;font-size:.78rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--text-muted);margin-bottom:.4rem}
.bs-hero-card ul{list-style:none;margin:0;padding:0}
.bs-hero-card li{display:flex;align-items:baseline;justify-content:space-between;gap:1rem;padding:.95rem 0;border-bottom:1px solid var(--line)}
.bs-hero-card li:last-child{border-bottom:0;padding-bottom:.2rem}
.bs-hero-card-name{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.1rem;line-height:1.3;letter-spacing:var(--track);min-width:0;text-wrap:balance}
.bs-hero-card-name.bs-name-long{font-size:.98rem}
@media (max-width:479px){.bs-hero-card li:has(.bs-name-long){flex-wrap:wrap;row-gap:.3rem}.bs-hero-card-name.bs-name-long{flex:1 1 100%}.bs-name-long + .bs-hero-card-price{margin-left:auto}}
.bs-hero-card-price{flex:0 0 auto;font-weight:700;color:var(--primary-color);font-variant-numeric:tabular-nums;white-space:nowrap}
.bs-hero-card-more{display:inline-flex;align-items:center;gap:.45rem;min-height:2.75rem;margin-top:.6rem;font-weight:700;font-size:.95rem;color:var(--primary-color);text-decoration:none}
.bs-hero-card-more svg{width:1.1rem;height:1.1rem;flex:0 0 auto;fill:currentColor;transition:transform .18s ease}
@media (hover:hover){.bs-hero-card-more:hover svg{transform:translateX(4px)}}
/* options strip (spice levels etc.) */
.bs-strip{background:var(--surface-color);border-bottom:1px solid var(--line);padding:1.1rem 0}
.bs-strip .bs-wrap{display:flex;flex-wrap:wrap;align-items:center;justify-content:center;gap:.6rem}
.bs-strip-title{font-weight:700;font-size:.8rem;letter-spacing:.12em;text-transform:uppercase;color:var(--text-muted);margin-right:.5rem;white-space:nowrap}
.bs-chip{display:inline-flex;align-items:center;gap:.35rem;padding:.3rem .7rem;border-radius:.4rem;background:var(--tint-2);color:var(--text-color);font-weight:600;font-size:.85rem;white-space:nowrap;cursor:default}
.bs-chip svg{width:1rem;height:1rem;fill:currentColor}
/* info banners */
.bs-banners{padding:clamp(1.5rem,4vw,2.5rem) 0 0}
.bs-banners .bs-wrap{display:grid;gap:1rem;grid-template-columns:minmax(0,1fr)}
@media (min-width:768px){.bs-banners .bs-wrap{grid-template-columns:repeat(auto-fit,minmax(16rem,1fr))}}
.bs-banner{display:flex;gap:1rem;align-items:flex-start;padding:1.15rem 1.25rem;background:var(--surface-color);border:var(--card-border);border-radius:var(--radius);box-shadow:var(--card-shadow)}
.bs-banner svg{box-sizing:content-box;width:1.3rem;height:1.3rem;flex:0 0 auto;padding:.65rem;border-radius:var(--btn-radius);background:var(--pill-bg);fill:var(--pill-fg)}
.bs-banner strong{display:block;font-family:var(--font-heading);font-weight:var(--hw);font-size:1.05rem;letter-spacing:var(--track);margin-bottom:.15rem}
.bs-banner p{color:var(--text-muted);font-size:.95rem;line-height:1.55}
/* promotion band: the merchant's own offer, on the accent */
.bs-promo{padding:clamp(1.5rem,4vw,2.5rem) 0 0}
.bs-promo-card{position:relative;isolation:isolate;overflow:hidden;display:flex;flex-direction:column;gap:1.4rem;padding:clamp(1.5rem,3.5vw,2.4rem) clamp(1.25rem,3.5vw,2.6rem);background:var(--promo-bg);color:var(--promo-fg);border-radius:var(--radius-lg)}
.bs-promo-card::before{content:"";position:absolute;z-index:-1;top:0;right:0;width:min(30rem,75%);height:100%;opacity:.16;background-image:radial-gradient(currentColor 1.5px,transparent 1.6px);background-size:20px 20px;-webkit-mask-image:linear-gradient(250deg,#000 0%,transparent 78%);mask-image:linear-gradient(250deg,#000 0%,transparent 78%)}
.bs-promo-body{min-width:0}
.bs-promo-tag{display:inline-flex;align-items:center;gap:.5rem;font-weight:700;font-size:.78rem;line-height:1.3;letter-spacing:.14em;text-transform:uppercase}
.bs-promo-tag svg{width:1rem;height:1rem;flex:0 0 auto;fill:currentColor}
.bs-promo-text{margin-top:.65rem;font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(1.35rem,1.1rem + 1.4vw,2.1rem);line-height:1.2;letter-spacing:var(--track);max-width:32ch;text-wrap:balance}
.bs-promo-text.bs-promo-long{font-size:clamp(1.12rem,1rem + .7vw,1.45rem);line-height:1.38;max-width:50ch}
.bs-promo-detail{margin-top:.65rem;font-size:.95rem;line-height:1.5;max-width:50ch}
.bs-promo-cta{flex:0 0 auto;min-width:0}
.bs-promo .bs-btn-wa{width:100%;background:var(--promo-fg);color:var(--promo-bg);border-color:var(--promo-fg);box-shadow:0 14px 30px -16px rgba(0,0,0,.45)}
@media (min-width:768px){.bs-promo-card{flex-direction:row;align-items:center;justify-content:space-between;gap:2.5rem}.bs-promo .bs-btn-wa{width:auto}}
/* category jump links */
.bs-cats{display:flex;flex-wrap:wrap;justify-content:center;gap:.5rem;margin:0 0 clamp(2rem,4vw,3rem)}
.bs-cats a{display:inline-flex;align-items:center;min-height:2.6rem;padding:.45rem 1.05rem;border:1px solid var(--line-strong);border-radius:var(--btn-radius);font-size:.92rem;font-weight:600;text-decoration:none;color:var(--text-color);transition:background-color .15s ease,border-color .15s ease,color .15s ease}
.bs-cats a[aria-current="true"]{background:var(--text-color);border-color:var(--text-color);color:var(--bg-color)}
@media (hover:hover){.bs-cats a:hover{background:var(--text-color);border-color:var(--text-color);color:var(--bg-color)}}
@media (max-width:879px){.bs-cats{position:sticky;top:4.25rem;z-index:30;flex-wrap:nowrap;justify-content:flex-start;overflow-x:auto;overscroll-behavior-x:contain;scrollbar-width:none;-webkit-overflow-scrolling:touch;margin:0 calc(var(--gutter) * -1) clamp(1.5rem,4vw,2.5rem);padding:.6rem var(--gutter);background:var(--bg-color);border-bottom:1px solid var(--line)}.bs-cats::-webkit-scrollbar{display:none}.bs-cats a{flex:0 0 auto;white-space:nowrap}.bs-alt .bs-cats{background:var(--surface-color)}#menu .binaapp-menu-block .bmf-cat{scroll-margin-top:9.5rem}}
/* the menu block, dressed for this page */
#menu .binaapp-menu-block .bmf-cat{display:flex;align-items:center;gap:1.1rem;margin:clamp(2.75rem,5vw,4rem) 0 1.5rem;text-align:left;scroll-margin-top:5.5rem}
#menu .binaapp-menu-block .bmf-cat:first-child{margin-top:0}
#menu .binaapp-menu-block .bmf-cat h3{flex:0 1 auto;min-width:0;font-size:clamp(1.3rem,1.1rem + 1vw,1.7rem);font-weight:var(--hw);letter-spacing:var(--track);line-height:1.2;color:var(--text-color)}
#menu .binaapp-menu-block .bmf-cat .bmf-rule{flex:1 1 2rem;width:auto;height:1px;margin:0;border-radius:0;background:var(--line-strong)}
#menu .binaapp-menu-block .bmf-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,18.5rem),1fr));gap:clamp(1rem,2vw,1.5rem);justify-content:start}
#menu .binaapp-menu-block .bmf-card{width:auto;max-width:none;min-height:0;background:var(--surface-color);color:var(--text-color);border:var(--card-border);border-radius:var(--radius);box-shadow:var(--card-shadow);transition:transform .25s ease,box-shadow .25s ease}
#menu .binaapp-menu-block .bmf-card img{aspect-ratio:4/3;transition:transform .6s cubic-bezier(.2,.7,.2,1)}
@media (hover:hover){#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover{transform:translateY(-4px);box-shadow:var(--card-shadow-hover)}#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover img{transform:scale(1.045)}}
#menu .binaapp-menu-block .bmf-media{overflow:hidden}
#menu .binaapp-menu-block .bmf-body{gap:.4rem;padding:1.1rem 1.2rem 1.2rem}
#menu .binaapp-menu-block .bmf-card.bmf-text-only .bmf-body{padding-top:1.2rem;border-top:0}
#menu .binaapp-menu-block .bmf-name{font-family:var(--font-body);font-size:1.06rem;font-weight:600;letter-spacing:0;line-height:1.3;color:var(--text-color);text-wrap:balance}
#menu .binaapp-menu-block .bmf-desc{font-size:.92rem;line-height:1.55;color:var(--text-muted)}
#menu .binaapp-menu-block .bmf-foot{padding-top:.75rem}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-body);font-size:1.08rem;font-weight:700;color:var(--primary-color);font-variant-numeric:tabular-nums}
#menu .binaapp-menu-block .bmf-order{justify-content:center;min-height:2.75rem;padding:.45rem 1.05rem;border:0;border-radius:var(--btn-radius);background:var(--pill-bg);color:var(--pill-fg);font-size:.85rem;font-weight:700;transition:background-color .15s ease,color .15s ease,transform .15s ease}
#menu .binaapp-menu-block .bmf-badge{border-radius:var(--btn-radius);background:var(--accent-fill);color:var(--on-accent-fill);border:0}
#menu .binaapp-menu-block .bmf-card.bmf-signature{border:2px solid var(--accent-fill);background:var(--surface-color);box-shadow:0 0 0 4px var(--accent-soft),var(--card-shadow)}
/* a long photo menu on a phone: thumbnail beside the text, so 20 dishes are not 20 screens */
@media (max-width:639px){
#menu .binaapp-menu-block .bmf-grid.bmf-compact{gap:.75rem}
#menu .binaapp-menu-block .bmf-compact .bmf-card{flex-direction:row}
#menu .binaapp-menu-block .bmf-compact .bmf-card > img{flex:0 0 9rem;width:9rem;height:auto;min-height:9rem;aspect-ratio:auto;align-self:stretch;border-bottom:0}
#menu .binaapp-menu-block .bmf-compact .bmf-media{flex:0 0 9rem;min-height:9rem;align-self:stretch}
#menu .binaapp-menu-block .bmf-compact .bmf-media img{position:absolute;inset:0;width:100%;height:100%;aspect-ratio:auto;border-bottom:0}
#menu .binaapp-menu-block .bmf-compact .bmf-ai-label{left:.35rem;right:auto;bottom:.35rem;font-size:.62rem}
#menu .binaapp-menu-block .bmf-compact .bmf-body{min-width:0;padding:.85rem .95rem}
#menu .binaapp-menu-block .bmf-compact .bmf-badge{position:static;align-self:flex-start;box-shadow:none}
#menu .binaapp-menu-block .bmf-compact .bmf-name{font-size:1rem}
#menu .binaapp-menu-block .bmf-compact .bmf-foot{flex-wrap:wrap;gap:.4rem .6rem}
}
/* items without a photo: a typographic price list, two columns on desktop */
#menu .binaapp-menu-block .bmf-grid.bmf-list{grid-template-columns:minmax(0,1fr);gap:0 clamp(2rem,5vw,4.5rem)}
#menu .binaapp-menu-block .bmf-grid + .bmf-grid.bmf-list{margin-top:1.25rem}
@media (min-width:880px){#menu .binaapp-menu-block .bmf-grid.bmf-list{grid-template-columns:repeat(2,minmax(0,1fr))}}
#menu .binaapp-menu-block .bmf-list .bmf-card,#menu .binaapp-menu-block .bmf-list .bmf-card.bmf-signature{background:transparent;border:0;border-bottom:1px solid var(--line);border-radius:0;box-shadow:none;overflow:visible}
#menu .binaapp-menu-block .bmf-list .bmf-card{position:relative}
#menu .binaapp-menu-block .bmf-list .bmf-body{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;align-content:center;gap:0 1rem;min-height:4.5rem;padding:.95rem 0}
#menu .binaapp-menu-block .bmf-list .bmf-badge{position:static;grid-column:1;justify-self:start;margin:0 0 .15rem;box-shadow:none}
/* Item names are read, not displayed: the body face at a firm weight. The
   display face stays on the headings. Name, description and price stack on
   the left; the order action is an outlined button on the right (a filled
   one on every row would leave no button that reads as the main one). The
   one link per row stretches over the whole row (::before), so the row is
   the tap target and nothing interactive is nested in anything else. */
#menu .binaapp-menu-block .bmf-list .bmf-name{grid-column:1;font-family:var(--font-body);font-size:1.03rem;font-weight:600;letter-spacing:0;line-height:1.35;text-wrap:balance}
#menu .binaapp-menu-block .bmf-list .bmf-desc{grid-column:1;margin-top:.25rem;font-size:.9rem;line-height:1.5}
#menu .binaapp-menu-block .bmf-list .bmf-foot{display:contents}
#menu .binaapp-menu-block .bmf-list .bmf-price{grid-column:1;margin-top:.35rem;font-size:1rem;line-height:1.3}
#menu .binaapp-menu-block .bmf-list .bmf-order{grid-column:2;grid-row:1 / span 4;align-self:center;justify-content:center;min-width:2.75rem;min-height:2.75rem;padding:0 1rem;border:1.5px solid var(--primary-color);border-radius:var(--btn-radius);background:transparent;color:var(--primary-color);font-size:.88rem;font-weight:700;gap:.45rem;box-shadow:none;-webkit-tap-highlight-color:transparent;transition:background-color .15s ease,color .15s ease,transform .1s ease}
/* the whole row is the tap target (at least 56px tall) */
#menu .binaapp-menu-block .bmf-list .bmf-order::before{content:"";position:absolute;inset:0}
/* ...and the row's text is not a tap target of its own. A phone adjusts a
   tap to the nearest node that looks tappable; left in hit-testing, the name
   can win that and swallow the click (seen in Chromium touch emulation). */
#menu .binaapp-menu-block .bmf-list .bmf-card:has(.bmf-order) .bmf-body > :not(.bmf-foot),#menu .binaapp-menu-block .bmf-list .bmf-card:has(.bmf-order) .bmf-price{pointer-events:none}
#menu .binaapp-menu-block .bmf-list .bmf-order::after{content:"";order:-1;flex:0 0 auto;width:1.05rem;height:1.05rem;background:currentColor;-webkit-mask:url('data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"%3E%3Cpath d="M17.5 14.4c-.3-.1-1.8-.9-2-1-.3-.1-.5-.1-.7.1-.2.3-.8 1-.9 1.2-.2.2-.3.2-.6.1-.3-.1-1.3-.5-2.4-1.5-.9-.8-1.5-1.8-1.7-2.1-.2-.3 0-.5.1-.6l.4-.5.3-.5c.1-.2 0-.4 0-.5l-.9-2.2c-.2-.6-.5-.5-.7-.5h-.6c-.2 0-.5.1-.8.4-.3.3-1 1-1 2.5s1.1 2.9 1.2 3.1c.1.2 2.1 3.2 5.1 4.5 2.5 1 3 .8 3.6.7.6-.1 1.8-.7 2-1.4.2-.7.2-1.3.2-1.4-.1-.2-.3-.3-.6-.4zM12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2zm0 18.2c-1.5 0-3-.4-4.3-1.2l-.3-.2-3 .8.8-2.9-.2-.3A8.2 8.2 0 1 1 12 20.2z"/%3E%3C/svg%3E') center/contain no-repeat;mask:url('data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"%3E%3Cpath d="M17.5 14.4c-.3-.1-1.8-.9-2-1-.3-.1-.5-.1-.7.1-.2.3-.8 1-.9 1.2-.2.2-.3.2-.6.1-.3-.1-1.3-.5-2.4-1.5-.9-.8-1.5-1.8-1.7-2.1-.2-.3 0-.5.1-.6l.4-.5.3-.5c.1-.2 0-.4 0-.5l-.9-2.2c-.2-.6-.5-.5-.7-.5h-.6c-.2 0-.5.1-.8.4-.3.3-1 1-1 2.5s1.1 2.9 1.2 3.1c.1.2 2.1 3.2 5.1 4.5 2.5 1 3 .8 3.6.7.6-.1 1.8-.7 2-1.4.2-.7.2-1.3.2-1.4-.1-.2-.3-.3-.6-.4zM12 2a10 10 0 0 0-8.6 15.1L2 22l5-1.3A10 10 0 1 0 12 2zm0 18.2c-1.5 0-3-.4-4.3-1.2l-.3-.2-3 .8.8-2.9-.2-.3A8.2 8.2 0 1 1 12 20.2z"/%3E%3C/svg%3E') center/contain no-repeat}
#menu .binaapp-menu-block .bmf-list .bmf-order:focus-visible{outline:0}
#menu .binaapp-menu-block .bmf-list .bmf-order:focus-visible::before{inset:0 -.6rem;outline:2px solid var(--primary-color);outline-offset:2px;border-radius:.35rem}
/* pressed and focused: the button fills, the row tints */
#menu .binaapp-menu-block .bmf-list .bmf-order:focus-visible,#menu .binaapp-menu-block .bmf-list .bmf-order:active{background:var(--primary-color);color:var(--on-primary)}
/* no transform and no filter on the link, in any state: either makes the
   link the containing block of its own ::before, so the row-wide overlay
   would shrink to the button the moment a finger lands (a tap sets :hover
   and :active) and the click would hit the row's text instead. Found by
   scripts/interaction_qa.py; the base menu CSS brightens on :hover. */
#menu .binaapp-menu-block .bmf-list .bmf-order,#menu .binaapp-menu-block .bmf-list .bmf-order:hover,#menu .binaapp-menu-block .bmf-list .bmf-order:active,#menu .binaapp-menu-block .bmf-list .bmf-order:focus-visible{transform:none;filter:none}
#menu .binaapp-menu-block .bmf-list .bmf-card:has(.bmf-order:active){background:var(--tint-2);box-shadow:0 0 0 .5rem var(--tint-2)}
#menu .binaapp-menu-block .bmf-list .bmf-card.bmf-signature .bmf-name{color:var(--primary-color)}
#menu .binaapp-menu-block .bmf-name.bmf-name-long{font-size:.95rem;line-height:1.3}
/* small phones: a little tighter, the verb always shown */
@media (max-width:399px){#menu .binaapp-menu-block .bmf-list .bmf-order{padding:0 .8rem;font-size:.84rem;gap:.35rem}}
@media (hover:hover){#menu .binaapp-menu-block .bmf-order:hover{filter:none;transform:translateY(-1px)}#menu .binaapp-menu-block .bmf-list .bmf-order:hover{transform:none}#menu .binaapp-menu-block .bmf-list .bmf-card:hover .bmf-name{color:var(--primary-color)}#menu .binaapp-menu-block .bmf-list .bmf-card:hover .bmf-order{background:var(--primary-color);color:var(--on-primary)}}
/* the one filled button of the section sits under the list */
.bs-menu-cta{display:flex;flex-direction:column;align-items:center;gap:.75rem;margin-top:clamp(2rem,4vw,3rem);text-align:center}
.bs-menu-cta p{margin:0;font-size:.92rem;color:var(--text-muted)}
.bs-menu-cta .bs-btn{width:100%;max-width:24rem}
/* phone order bar: hidden until the hero button has scrolled away (script sets html.bs-bar-on) */
.bs-orderbar{display:none}
@media (max-width:767px){.bs-orderbar{display:block;position:fixed;left:0;right:0;bottom:0;z-index:60;padding:.6rem var(--gutter) calc(.6rem + env(safe-area-inset-bottom,0px));background:var(--bg-color);border-top:1px solid var(--line);box-shadow:0 -12px 28px -20px rgba(0,0,0,.45);visibility:hidden;transform:translateY(110%);transition:transform .25s ease,visibility 0s linear .25s}.bs-orderbar .bs-btn{width:100%;justify-content:center;box-shadow:none}body:has(> .bs-orderbar){padding-bottom:calc(4.75rem + env(safe-area-inset-bottom,0px))}html.bs-bar-on .bs-orderbar{visibility:visible;transform:none;transition:transform .25s ease,visibility 0s}html.bs-bar-on #whatsapp-button{visibility:hidden!important;pointer-events:none!important}html.bs-bar-on:not(.binaapp-chat-open) #binaapp-chat-btn{visibility:hidden!important;opacity:0!important;pointer-events:none!important;transform:scale(.7)!important;transition:opacity .2s ease,transform .2s ease,visibility 0s linear .2s!important}html.binaapp-chat-open .bs-orderbar{visibility:hidden;transform:translateY(110%)}}
@media (prefers-reduced-motion:reduce){.bs-orderbar,html.bs-bar-on .bs-orderbar{transition:none}}
/* coming soon */
.bs-soon-list{display:flex;flex-wrap:wrap;justify-content:center;gap:.6rem;list-style:none;margin:0;padding:0}
.bs-soon-list li{padding:.6rem 1.1rem;border-radius:var(--btn-radius);background:var(--bg-color);border:1px dashed var(--line-strong);font-weight:600;font-size:.95rem}
.bs-section:not(.bs-alt) .bs-soon-list li{background:var(--surface-color)}
/* about */
.bs-about .bs-wrap{display:grid;grid-template-columns:minmax(0,1fr);gap:clamp(2rem,5vw,4.5rem);align-items:center}
.bs-about-text{min-width:0}
.bs-about-head .bs-h2{text-align:left}
.bs-about-head .bs-rule{margin-left:0}
.bs-about-body{margin-top:1.75rem}
.bs-about-body p{color:var(--text-muted);font-size:1.0625rem;line-height:1.75;margin-bottom:1.1rem;max-width:40rem}
.bs-about-body p:first-child{color:var(--text-color);font-size:clamp(1.15rem,1.05rem + .5vw,1.35rem);line-height:1.6}
.bs-about-body p:last-of-type{margin-bottom:0}
.bs-about-photo{position:relative;min-width:0}
.bs-about-photo img{position:relative;z-index:1;display:block;width:100%;height:auto;aspect-ratio:4/3;object-fit:cover;border-radius:var(--radius-lg);border:var(--card-border);box-shadow:var(--card-shadow)}
.bs-about-photo .bs-ai-label{z-index:2}
.bs-about-facts{display:flex;flex-wrap:wrap;gap:1.25rem 2.5rem;margin-top:2rem;padding-top:1.5rem;border-top:1px solid var(--line-strong)}
.bs-fact{min-width:0}
.bs-fact strong{display:block;font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(1.6rem,1.3rem + 1.2vw,2.2rem);line-height:1.1;letter-spacing:var(--track);color:var(--primary-color)}
.bs-fact span{display:block;margin-top:.3rem;font-size:.9rem;color:var(--text-muted)}
@media (min-width:900px){
.bs-about .bs-wrap.bs-has-photo{grid-template-columns:minmax(0,1.05fr) minmax(0,.95fr)}
.bs-about .bs-wrap.bs-has-photo .bs-about-photo::before{content:"";position:absolute;z-index:0;left:-1.25rem;top:-1.25rem;width:55%;height:55%;background:var(--tint-2);border-radius:var(--radius-lg)}
.bs-about .bs-wrap:not(.bs-has-photo) .bs-about-text{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);column-gap:clamp(2.5rem,6vw,5rem);align-items:start}
.bs-about .bs-wrap:not(.bs-has-photo) .bs-about-body{margin-top:.35rem}
}
/* gallery: the merchant's photos, a grid drawn for their count */
.bs-gal{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:clamp(.5rem,1.2vw,1rem)}
.bs-gal-item{position:relative;margin:0;min-width:0;overflow:hidden;aspect-ratio:1/1;background:var(--tint-2);border:var(--card-border);border-radius:var(--radius)}
.bs-gal-item img{position:absolute;inset:0;display:block;width:100%;height:100%;object-fit:cover;transition:transform .6s cubic-bezier(.2,.7,.2,1)}
@media (hover:hover){.bs-gal-item:hover img{transform:scale(1.045)}}
/* an odd count leads with one wide photo, so the last row is never short */
.bs-gal-3 .bs-gal-item:first-child,.bs-gal-5 .bs-gal-item:first-child{grid-column:1 / -1;aspect-ratio:16/10}
@media (min-width:768px){
.bs-gal-2 .bs-gal-item{aspect-ratio:4/3}
.bs-gal-3{grid-template-columns:minmax(0,2fr) minmax(0,1fr)}
.bs-gal-3 .bs-gal-item{aspect-ratio:4/3}
.bs-gal-3 .bs-gal-item:first-child{grid-column:1;grid-row:1 / span 2;aspect-ratio:auto}
.bs-gal-4{grid-template-columns:repeat(4,minmax(0,1fr))}
.bs-gal-4 .bs-gal-item{aspect-ratio:4/5}
.bs-gal-5{grid-template-columns:repeat(4,minmax(0,1fr))}
.bs-gal-5 .bs-gal-item:first-child{grid-column:1 / span 2;grid-row:1 / span 2;aspect-ratio:auto}
.bs-gal-6{grid-template-columns:repeat(3,minmax(0,1fr))}
.bs-gal-6 .bs-gal-item{aspect-ratio:4/3}
.bs-gal-8{grid-template-columns:repeat(4,minmax(0,1fr))}
}
/* testimonials: the customer's words, as supplied */
.bs-quotes{display:grid;grid-template-columns:minmax(0,1fr);gap:clamp(1rem,2vw,1.5rem)}
@media (min-width:768px){.bs-quotes-2,.bs-quotes-3{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (min-width:768px) and (max-width:1023px){.bs-quotes-3 .bs-quote:last-child:nth-child(odd){grid-column:1 / -1}}
@media (min-width:1024px){.bs-quotes-3{grid-template-columns:repeat(6,minmax(0,1fr))}.bs-quotes-3 .bs-quote{grid-column:span 2}.bs-quotes-3.bs-quotes-5 .bs-quote:nth-child(n+4){grid-column:span 3}}
.bs-quote{position:relative;display:flex;flex-direction:column;gap:1rem;margin:0;min-width:0;padding:clamp(1.4rem,2.5vw,2rem);background:var(--surface-color);border:var(--card-border);border-radius:var(--radius);box-shadow:var(--card-shadow)}
.bs-alt .bs-quote{background:var(--bg-color)}
.bs-quote-mark svg{display:block;width:2rem;height:2rem;fill:var(--accent-fill)}
.bs-stars{display:flex;gap:.15rem}
.bs-star svg{display:block;width:1.05rem;height:1.05rem;fill:var(--accent-fill)}
.bs-star.bs-star-off svg{fill:var(--line-strong)}
.bs-quote blockquote{flex:1 1 auto;margin:0}
.bs-quote blockquote p{font-size:1.0625rem;line-height:1.65;color:var(--text-color)}
.bs-quote-who{display:flex;align-items:center;gap:.75rem;padding-top:1rem;border-top:1px solid var(--line)}
.bs-quote-initial{display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;width:2.5rem;height:2.5rem;border-radius:var(--btn-radius);background:var(--pill-bg);color:var(--pill-fg);font-family:var(--font-heading);font-weight:var(--hw);font-size:1rem;line-height:1}
.bs-quote-name{min-width:0;font-weight:700;line-height:1.3}
/* one quote alone is set large, without the card */
.bs-quotes-1{max-width:46rem;margin:0 auto}
.bs-quotes-1 .bs-quote{align-items:center;text-align:center;padding:0;background:transparent;border:0;box-shadow:none}
.bs-quotes-1 .bs-quote blockquote p{font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(1.3rem,1.1rem + 1.1vw,1.9rem);line-height:1.4;letter-spacing:var(--track)}
.bs-quotes-1 .bs-quote-who{justify-content:center;padding-top:.25rem;border-top:0}
/* questions: native disclosure rows */
.bs-faq-body{max-width:50rem;margin:0 auto}
.bs-faq-list{border-top:1px solid var(--line-strong)}
.bs-faq-item{border-bottom:1px solid var(--line-strong)}
.bs-faq-item summary{list-style:none;display:flex;align-items:center;justify-content:space-between;gap:1.25rem;min-height:3.75rem;padding:1.05rem 0;cursor:pointer;font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(1.05rem,1rem + .3vw,1.2rem);line-height:1.35;letter-spacing:var(--track);color:var(--text-color)}
.bs-faq-item summary::-webkit-details-marker{display:none}
.bs-faq-item summary span{min-width:0}
.bs-faq-item summary svg{box-sizing:content-box;flex:0 0 auto;width:1.1rem;height:1.1rem;padding:.45rem;border-radius:var(--btn-radius);background:var(--pill-bg);fill:var(--pill-fg);transition:transform .2s ease}
.bs-faq-item[open] summary svg{transform:rotate(180deg)}
.bs-faq-answer{padding:0 3.25rem 1.4rem 0}
.bs-faq-answer p{color:var(--text-muted);font-size:1.0625rem;line-height:1.7;max-width:42rem}
.bs-faq-more{display:flex;flex-wrap:wrap;align-items:center;gap:.2rem .6rem;margin-top:1.5rem;color:var(--text-muted)}
.bs-faq-more a{display:inline-flex;align-items:center;gap:.45rem;min-height:2.75rem;font-weight:700;color:var(--primary-color);text-decoration:none}
.bs-faq-more a svg{width:1.15rem;height:1.15rem;flex:0 0 auto;fill:currentColor}
@media (hover:hover){.bs-faq-more a:hover{text-decoration:underline;text-underline-offset:.2em}}
/* location */
.bs-location .bs-grid{display:grid;gap:clamp(1.5rem,3vw,2.5rem);grid-template-columns:minmax(0,1fr)}
@media (min-width:900px){.bs-location .bs-grid{grid-template-columns:minmax(0,5fr) minmax(0,7fr);align-items:start}}
.bs-location .bs-grid.bs-solo{grid-template-columns:minmax(0,1fr)}
@media (min-width:900px){.bs-location .bs-grid.bs-solo .bs-info-card{display:grid;grid-template-columns:repeat(auto-fit,minmax(13rem,1fr));gap:0 2rem;padding:.75rem 1.75rem}.bs-location .bs-grid.bs-solo .bs-info-row{border-bottom:0}}
.bs-info-card{padding:.5rem 1.5rem;background:var(--surface-color);border:var(--card-border);border-radius:var(--radius);box-shadow:var(--card-shadow)}
.bs-alt .bs-info-card{background:var(--bg-color)}
.bs-info-row{display:flex;gap:1rem;align-items:flex-start;padding:1.1rem 0;border-bottom:1px solid var(--line)}
.bs-info-row:last-child{border-bottom:0}
.bs-info-row svg{box-sizing:content-box;width:1.15rem;height:1.15rem;flex:0 0 auto;padding:.6rem;border-radius:var(--btn-radius);background:var(--pill-bg);fill:var(--pill-fg)}
.bs-info-row div{min-width:0}
.bs-info-row strong{display:block;font-size:.76rem;letter-spacing:.12em;text-transform:uppercase;color:var(--text-muted);margin-bottom:.2rem}
.bs-info-row span{display:block;line-height:1.55}
.bs-info-row a{display:inline-flex;align-items:center;min-height:2.75rem;margin:-.6rem 0;text-decoration:none;color:var(--primary-color);font-weight:700}
.bs-map{border-radius:var(--radius);overflow:visible;min-height:1px}
.bs-map iframe{width:100%;aspect-ratio:16/10;border:0;border-radius:var(--radius);display:block}
.bs-map .binaapp-map-widget{padding:0!important}
/* contact band */
.bs-contact{background:var(--band-bg);color:var(--band-fg)}
.bs-contact .bs-head{margin-bottom:0}
.bs-contact .bs-h2{color:var(--band-fg)}
.bs-contact .bs-rule{background:var(--band-rule)}
.bs-contact .bs-lead{color:var(--band-muted)}
.bs-contact .bs-cta-row{justify-content:center;margin-top:2rem}
.bs-contact .bs-btn-wa{background:var(--band-btn-bg);color:var(--band-btn-fg);border-color:var(--band-btn-bg);box-shadow:0 14px 30px -16px rgba(0,0,0,.45)}
.bs-contact .bs-btn-ghost{color:var(--band-fg);border-color:var(--band-line)}
@media (hover:hover){.bs-contact .bs-btn-ghost:hover{border-color:var(--band-fg)}}
.bs-contact .bs-info-card{max-width:38rem;margin:2.5rem auto 0;background:var(--bg-color);color:var(--text-color);text-align:left}
#binaapp-contact-slot{max-width:38rem;margin:0 auto}
/* contact hierarchy: the form as the main route (salon, quotes) or behind a disclosure (ordering trades) */
.bs-form-main{max-width:38rem;margin:2rem auto 0}
.bs-form-main #binaapp-contact-slot:not(:empty){margin-top:1rem}
.bs-form-lead{margin:0;text-align:center;color:var(--band-fg);font-size:.98rem;line-height:1.55}
.bs-form-main + .bs-cta-row{margin-top:1.75rem}
.bs-form-more{max-width:38rem;margin:1.75rem auto 0;text-align:center}
.bs-form-more > summary{display:inline-flex;align-items:center;gap:.5rem;min-height:2.75rem;padding:.4rem .9rem;border-radius:var(--btn-radius);color:var(--band-fg);font-weight:600;text-decoration:underline;text-underline-offset:.2em;cursor:pointer;list-style:none}
.bs-form-more > summary::-webkit-details-marker{display:none}
.bs-form-more > summary::after{content:"";width:.45rem;height:.45rem;border-right:2px solid currentColor;border-bottom:2px solid currentColor;transform:rotate(45deg) translateY(-2px);transition:transform .15s ease}
.bs-form-more[open] > summary::after{transform:rotate(-135deg) translateY(-2px)}
.bs-form-more > summary:focus-visible{outline:2px solid var(--band-fg);outline-offset:2px}
.bs-form-more #binaapp-contact-slot:not(:empty){margin-top:1rem}

#binaapp-contact-slot:not(:empty){margin-top:2.5rem;padding:clamp(1.25rem,3vw,2rem);background:var(--bg-color);color:var(--text-color);border:var(--card-border);border-radius:var(--radius-lg);box-shadow:var(--card-shadow);text-align:left}
#binaapp-contact-slot form{max-width:none!important}
#binaapp-contact-slot label{font-size:.9rem;opacity:1!important;color:var(--text-color)!important}
#binaapp-contact-slot input,#binaapp-contact-slot textarea,#binaapp-contact-slot select{min-height:3rem;border:1px solid var(--line-strong)!important;border-radius:calc(var(--radius) * .5)!important;background:var(--surface-color)!important;color:var(--text-color)!important;transition:border-color .15s ease,box-shadow .15s ease}
#binaapp-contact-slot input:focus,#binaapp-contact-slot textarea:focus,#binaapp-contact-slot select:focus{outline:0;border-color:var(--primary-color)!important;box-shadow:0 0 0 3px var(--cta-glow)}
#binaapp-contact-slot button[type="submit"]{min-height:3.125rem;background:var(--primary-color)!important;color:var(--on-primary)!important;border-radius:var(--btn-radius)!important;font-family:var(--font-body);font-size:1rem!important;font-weight:700!important;transition:transform .18s ease,box-shadow .18s ease}
@media (hover:hover){#binaapp-contact-slot button[type="submit"]:hover{transform:translateY(-2px);box-shadow:0 14px 28px -12px var(--cta-glow)}}
/* footer */
.bs-footer{background:var(--ink);color:#F5F0E8;padding:clamp(3rem,6vw,4.5rem) 0 6.5rem}
.bs-footer-grid{display:grid;gap:2.5rem;grid-template-columns:minmax(0,1fr)}
@media (min-width:768px){.bs-footer-grid{grid-template-columns:minmax(0,2fr) minmax(0,1fr) minmax(0,1.4fr);gap:3rem}}
.bs-footer h4{font-family:var(--font-body);font-weight:700;color:#B8AFA3;font-size:.76rem;letter-spacing:.14em;text-transform:uppercase;margin-bottom:1rem}
.bs-footer p,.bs-footer li{color:#D6CFC4;font-size:.95rem;line-height:1.6}
.bs-footer ul{list-style:none;margin:0;padding:0;display:grid;gap:0}
.bs-footer a{color:#F5F0E8;text-decoration:none}
/* every footer link is a 44px tap target; the rows keep their rhythm */
.bs-footer li > a{display:inline-flex;align-items:center;min-height:2.75rem}
@media (hover:hover){.bs-footer a:hover{text-decoration:underline;text-underline-offset:.2em}}
.bs-footer .bs-brand{color:#F5F0E8;font-size:1.3rem;margin-bottom:.9rem}
.bs-footer-tag{max-width:26rem}
.bs-footer-pay{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:1.25rem}
.bs-footer-pay span{padding:.35rem .75rem;border:1px solid rgba(255,255,255,.28);border-radius:var(--btn-radius);font-size:.8rem;color:#F5F0E8}
.bs-footer-social{display:flex;flex-wrap:wrap;gap:.6rem;margin-top:1.25rem}
.bs-footer-social a{display:inline-flex;align-items:center;justify-content:center;width:2.75rem;height:2.75rem;border:1px solid rgba(255,255,255,.28);border-radius:var(--btn-radius);transition:background-color .15s ease,color .15s ease}
.bs-footer-social svg{width:1.15rem;height:1.15rem;fill:currentColor}
@media (hover:hover){.bs-footer-social a:hover{background:#F5F0E8;color:#141210}}
.bs-footer-end{position:relative;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:1.5rem 2rem;margin-top:clamp(2.5rem,5vw,3.5rem);padding-top:1.5rem}
.bs-footer-end::before{content:"";position:absolute;top:0;left:var(--gutter);right:var(--gutter);height:1px;background:rgba(255,255,255,.14)}
.bs-footer-end .bs-footer-bottom{margin:0;font-size:.85rem;color:#B8AFA3}
.bs-footer-end > div{display:flex!important;align-items:center;gap:.9rem;padding:0!important;text-align:left!important}
.bs-footer-end > div > p{margin:0!important;font-size:.85rem!important;font-weight:600!important;color:#D6CFC4!important;max-width:9rem;line-height:1.35}
.bs-footer-end > div > img{flex:0 0 auto;margin:0!important;width:5.5rem!important;height:5.5rem!important;padding:.3rem!important;border-radius:.5rem!important;box-shadow:none!important}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}html{scroll-behavior:auto}}
"""

_ALIGN_LEFT_CSS = """
/* headings flush left, lead beside them */
.bs-head{max-width:none;margin-left:0;margin-right:0;text-align:left}
.bs-head .bs-rule{margin-left:0}
.bs-head .bs-lead{margin-left:0}
@media (min-width:900px){.bs-head{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);column-gap:clamp(2rem,5vw,4rem);align-items:end}.bs-head > .bs-h2,.bs-head > .bs-rule{grid-column:1}.bs-head > .bs-lead{grid-column:2;grid-row:1 / span 2;margin:0;justify-self:end}}
.bs-cats{justify-content:flex-start}
.bs-soon-list{justify-content:flex-start}
.bs-strip .bs-wrap{justify-content:flex-start}
.bs-quotes-1{margin-left:0}
.bs-quotes-1 .bs-quote{align-items:flex-start;text-align:left}
.bs-quotes-1 .bs-quote-who{justify-content:flex-start}
.bs-faq-body{margin-left:0}
@media (min-width:900px){.bs-faq .bs-wrap{display:grid;grid-template-columns:minmax(0,4fr) minmax(0,7fr);column-gap:clamp(2rem,5vw,4.5rem);align-items:start}.bs-faq .bs-head{display:block;margin-bottom:0;position:sticky;top:6rem}.bs-faq-body{max-width:none;margin:0}}
.bs-contact .bs-head{display:block;max-width:44rem;margin-left:auto;margin-right:auto;text-align:center}
.bs-contact .bs-head .bs-rule,.bs-contact .bs-head .bs-lead{margin-left:auto;margin-right:auto}
"""

_OUTLINE_CSS = """
/* outline: ink borders, hard shadows, loud type */
h1,h2,h3,h4{text-transform:uppercase}
.bs-brand{text-transform:uppercase}
.bs-rule{height:6px;width:4rem}
.bs-btn{border-color:var(--text-color);box-shadow:4px 4px 0 var(--text-color)}
.bs-btn-primary,.bs-btn-wa{border-color:var(--text-color);box-shadow:4px 4px 0 var(--text-color)}
.bs-btn-ghost{border-color:var(--text-color);background:var(--bg-color)}
.bs-nav .bs-btn{box-shadow:3px 3px 0 var(--text-color)}
.bs-nav{border-bottom:2px solid var(--text-color)}
.bs-hero .bs-btn-wa{border-color:#fff;box-shadow:4px 4px 0 #fff}
.bs-hero .bs-btn-ghost.bs-on-dark{box-shadow:4px 4px 0 #fff;border-color:#fff;background:rgba(0,0,0,.35)}
.bs-hero[data-hero="split"] .bs-btn-wa,.bs-hero.bs-hero-solid .bs-btn-wa{border-color:var(--text-color);box-shadow:4px 4px 0 var(--text-color)}
.bs-hero.bs-hero-solid .bs-btn-ghost.bs-on-dark,.bs-hero[data-hero="split"] .bs-btn-ghost.bs-on-dark{box-shadow:4px 4px 0 var(--text-color);border-color:var(--text-color);background:var(--bg-color)}
.bs-kicker{padding:.35rem .7rem;background:var(--primary-color);color:var(--on-primary);border:2px solid var(--text-color)}
.bs-hero[data-hero="split"] .bs-kicker,.bs-hero.bs-hero-solid .bs-kicker{color:var(--on-primary)}
.bs-kicker::before{display:none}
.bs-strip{border-bottom:2px solid var(--text-color)}
.bs-cats a{border:2px solid var(--text-color)}
.bs-soon-list li{border:2px dashed var(--text-color)}
.bs-banner svg,.bs-info-row svg{border:2px solid var(--text-color)}
#menu .binaapp-menu-block .bmf-cat .bmf-rule{height:3px;background:var(--text-color)}
#menu .binaapp-menu-block .bmf-name{text-transform:none}
#menu .binaapp-menu-block .bmf-card img{border-bottom:2px solid var(--text-color)}
#menu .binaapp-menu-block .bmf-order,#menu .binaapp-menu-block .bmf-badge{border:2px solid var(--text-color)}
#menu .binaapp-menu-block .bmf-card.bmf-signature{border:3px solid var(--text-color);box-shadow:6px 6px 0 var(--accent-fill)}
#menu .binaapp-menu-block .bmf-list .bmf-card,#menu .binaapp-menu-block .bmf-list .bmf-card.bmf-signature{border:0;border-bottom:2px solid var(--text-color);box-shadow:none}
.bs-about-facts{border-top:2px solid var(--text-color)}
.bs-promo-card{border:2px solid var(--text-color);box-shadow:5px 5px 0 var(--text-color)}
.bs-promo .bs-btn-wa{border-color:var(--promo-fg);box-shadow:none}
.bs-quote-initial,.bs-faq-item summary svg{border:2px solid var(--text-color)}
.bs-faq-list{border-top:2px solid var(--text-color)}
.bs-faq-item{border-bottom:2px solid var(--text-color)}
.bs-contact .bs-btn-wa,.bs-contact .bs-btn-ghost{border-color:var(--band-fg);box-shadow:4px 4px 0 var(--band-fg)}
.bs-contact .bs-btn-ghost{background:transparent}
@media (hover:hover){.bs-btn:hover{transform:translate(-2px,-2px)}}
"""

_EDITORIAL_CSS = """
/* editorial: hairlines, air, no card chrome */
.bs-rule{height:1px;width:4.5rem;background:var(--text-color)}
.bs-contact .bs-rule{background:var(--band-fg)}
.bs-btn{letter-spacing:.01em}
.bs-banner{box-shadow:none}
.bs-info-card{box-shadow:none}
.bs-quote{box-shadow:none}
.bs-quote-mark svg,.bs-star svg{fill:var(--text-color)}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-about .bs-wrap.bs-has-photo .bs-about-photo::before{background:transparent;border:1px solid var(--accent-color)}
"""


def colour_tokens(theme: Theme) -> Dict[str, str]:
    """Every colour custom property of the stylesheet: the theme's own
    tokens and everything derived from them. The one place that list
    lives, so a repaint (``refresh_colour_tokens``) rewrites exactly what
    a fresh build writes."""
    d = derived_colours(theme)
    fill = theme.accent_fill or theme.accent
    return {
        "--bg-color": theme.bg, "--surface-color": theme.surface, "--text-color": theme.text,
        "--text-muted": theme.muted, "--primary-color": theme.primary, "--on-primary": theme.on_primary,
        "--accent-color": theme.accent, "--on-accent": _on(theme.accent), "--secondary-color": theme.accent,
        "--accent-fill": fill, "--on-accent-fill": _on(fill),
        "--line": d["line"], "--line-strong": d["line_strong"], "--tint": d["tint"], "--tint-2": d["tint_2"],
        "--pill-bg": d["pill_bg"], "--pill-fg": d["pill_fg"],
        "--cta-dark-bg": d["cta_dark_bg"], "--cta-dark-fg": d["cta_dark_fg"], "--cta-glow": d["cta_glow"],
        "--band-bg": d["band_bg"], "--band-fg": d["band_fg"], "--band-muted": d["band_muted"],
        "--band-btn-bg": d["band_btn_bg"], "--band-btn-fg": d["band_btn_fg"], "--band-line": d["band_line"],
        "--band-rule": d["band_rule"], "--promo-bg": d["promo_bg"], "--promo-fg": d["promo_fg"],
        "--ink": d["ink"], "--nav-bg": d["nav_bg"],
        "--accent-soft": d["accent_soft"], "--dot": d["dot"],
    }


#: A build accepts a dark page up to luminance 0.3 and a light one from
#: 0.4; a repainted page is read back as dark below the midpoint.
DARK_PAGE_BELOW = 0.35

_ROOT_BLOCK_RE = re.compile(r'(<style id="binaapp-sections-css">\s*:root\{)([^}]*)(\})')
_META_TONE_RE = re.compile(r'<meta name="generator"[^>]*\bdata-tone="([a-z]+)"')


def _root_declarations(html: str) -> Optional[Dict[str, str]]:
    m = _ROOT_BLOCK_RE.search(html or "")
    if not m:
        return None
    out: Dict[str, str] = {}
    for pair in m.group(2).split(";"):
        name, sep, value = pair.partition(":")
        if sep and name.strip().startswith("--"):
            out[name.strip()] = value.strip()
    return out


def refresh_colour_tokens(html: str, previous_html: Optional[str] = None) -> str:
    """Recompute a composed page's derived colours from its base tokens.

    The stylesheet carries tints, lines, the order pill, the contact band
    and the footer ink as precomputed hexes. A repaint (Design Studio, the
    light/dark guard) rewrites only the base tokens, which would leave the
    new palette sitting on the old palette's tints, or light text on a
    light tint after a switch to dark. Called after such a rewrite, this
    reads the base tokens as they now stand, repairs them for contrast the
    way a fresh build does, and rewrites every colour token to match.

    ``previous_html`` (the page before the repaint) tells whether the
    accent itself changed: if it did not, the brand accent kept for fills
    stays. Pages without the v2 stylesheet are returned untouched.
    """
    decl = _root_declarations(html)
    if not decl or "--tint" not in decl:
        return html
    base = {key: normalize_hex(decl.get(name, "")) for key, name in (
        ("bg", "--bg-color"), ("surface", "--surface-color"), ("text", "--text-color"), ("muted", "--text-muted"),
        ("primary", "--primary-color"), ("accent", "--accent-color"),
    )}
    if not all(base.values()):
        return html
    before = _root_declarations(previous_html) if previous_html else None
    accent_unchanged = bool(before) and normalize_hex(before.get("--accent-color", "")) == base["accent"]
    kept_fill = normalize_hex(decl.get("--accent-fill", "")) if accent_unchanged else None
    tone = _META_TONE_RE.search(html[:4000])
    theme = Theme(
        bg=base["bg"], surface=base["surface"], text=base["text"], muted=base["muted"], primary=base["primary"],
        on_primary="#FFFFFF", accent=base["accent"], dark=relative_luminance(base["bg"]) < DARK_PAGE_BELOW,
        tone=tone.group(1) if tone and tone.group(1) in TONES else "bold",
    )
    theme = repair_contrast(theme)
    if kept_fill and all(contrast_ratio(kept_fill, s) >= MIN_FILL_CONTRAST for s in (theme.bg, theme.surface)):
        theme.accent_fill = kept_fill
    decl.update(colour_tokens(theme))
    root = "".join(f"{name}:{value};" for name, value in decl.items())
    return _ROOT_BLOCK_RE.sub(lambda m: m.group(1) + root + m.group(3), html, count=1)


def render_css(theme: Theme) -> str:
    """One stylesheet for every section. Mobile-first; nothing in it can
    exceed the viewport (every row wraps, every image is max-width:100%,
    every grid track is minmax(0,…), long words break). The variant, the
    alignment and the tone only add rules on top of the same layout."""
    variant = theme.variant if theme.variant in _VARIANT_TOKENS else "soft"
    vt = _VARIANT_TOKENS[variant]
    tt = _type_tokens(theme)
    root = {
        **colour_tokens(theme),
        "--font-heading": _font_stack(theme.display_font), "--font-body": _font_stack(theme.body_font),
        "--hw": str(theme.display_weight), "--track": tt["track"], "--h1": tt["h1"], "--h2": tt["h2"],
        "--radius": vt["radius"], "--radius-lg": vt["radius_lg"], "--btn-radius": vt["btn_radius"],
        "--card-border": vt["card_border"], "--card-shadow": vt["card_shadow"],
        "--card-shadow-hover": vt["card_shadow_hover"],
        "--gutter": "clamp(1.25rem,4.5vw,2.5rem)", "--section": "clamp(3.75rem,8.5vw,7rem)",
    }
    css = ":root{" + "".join(f"{k}:{v};" for k, v in root.items()) + "}" + _BASE_CSS
    if theme.align == "left":
        css += _ALIGN_LEFT_CSS
    if variant == "outline":
        css += _OUTLINE_CSS
    elif variant == "editorial":
        css += _EDITORIAL_CSS
    return f'<style id="binaapp-sections-css">\n{css.strip()}\n</style>'


def esc(text: Any) -> str:
    return _html.escape(str(text if text is not None else ""), quote=True)
