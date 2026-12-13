"""Design tokens: the approved fonts, and the step from a ``Theme`` to the
CSS custom properties every section is drawn with.

A theme names eight colour roles. Here they are contrast-repaired once
(body text on both page surfaces, the primary on the page, text on the
band) and every other colour a section needs - hairlines, tints, the text
that sits on the primary - is derived and written as plain hex. A section
therefore never checks its own colours, and no ``color-mix()`` reaches the
page (older Android WebViews do not paint it).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Tuple
from urllib.parse import quote_plus

from app.services.theme_patcher import contrast_ratio, relative_luminance

AA_TEXT = 4.5
AA_LARGE = 3.0

# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

_SANS = "system-ui, -apple-system, 'Segoe UI', Arial, sans-serif"
_SERIF = "Georgia, 'Times New Roman', serif"
_CONDENSED = "'Arial Narrow', 'Helvetica Neue', Arial, sans-serif"

#: The approved library. Every family is served by Google Fonts under the
#: SIL Open Font License 1.1 (see THIRD_PARTY_NOTICES.md). ``weights`` are
#: the ones the family really serves: asking for one it lacks returns an
#: error stylesheet and the page falls back to a system font.
#: ``display_weight`` is the weight headlines are set in.
FONTS: Dict[str, Dict] = {
    "Anton": {"roles": ("display",), "weights": (400,), "italic": False, "fallback": _CONDENSED, "display_weight": 400},
    "Big Shoulders Display": {"roles": ("display",), "weights": (600, 800, 900), "italic": False, "fallback": _CONDENSED, "display_weight": 800},
    "Bricolage Grotesque": {"roles": ("display",), "weights": (500, 700, 800), "italic": False, "fallback": _SANS, "display_weight": 800},
    "Fraunces": {"roles": ("display",), "weights": (400, 500, 600), "italic": True, "fallback": _SERIF, "display_weight": 500},
    "Instrument Serif": {"roles": ("display",), "weights": (400,), "italic": True, "fallback": _SERIF, "display_weight": 400},
    "Archivo": {"roles": ("display", "body"), "weights": (400, 500, 600, 700, 800), "italic": False, "fallback": _SANS, "display_weight": 800},
    "Plus Jakarta Sans": {"roles": ("display", "body"), "weights": (400, 500, 600, 700, 800), "italic": False, "fallback": _SANS, "display_weight": 800},
    "Figtree": {"roles": ("body",), "weights": (400, 500, 600, 700), "italic": False, "fallback": _SANS, "display_weight": 700},
    "DM Sans": {"roles": ("body",), "weights": (400, 500, 600, 700), "italic": False, "fallback": _SANS, "display_weight": 700},
    "Instrument Sans": {"roles": ("body",), "weights": (400, 500, 600, 700), "italic": False, "fallback": _SANS, "display_weight": 700},
}

_BODY_WEIGHTS = (400, 500, 600, 700)


def fonts_for(role: str) -> List[str]:
    return [name for name, meta in FONTS.items() if role in meta["roles"]]


def font_stack(name: str) -> str:
    return f"'{name}', {FONTS[name]['fallback']}"


def fonts_href(display: str, body: str) -> str:
    """One Google Fonts request for exactly the weights the page uses."""
    parts = []
    for name, wanted in ((display, None), (body, _BODY_WEIGHTS)):
        meta = FONTS[name]
        weights = sorted(set(meta["weights"]) & set(wanted)) if wanted else list(meta["weights"])
        if name == display and name == body:
            weights = list(meta["weights"])
        family = quote_plus(name)
        if meta["italic"] and name == display:
            axis = ";".join([f"0,{w}" for w in weights] + [f"1,{w}" for w in weights])
            spec = f"family={family}:ital,wght@{axis}"
        elif weights == [400]:
            spec = f"family={family}"
        else:
            spec = f"family={family}:wght@{';'.join(str(w) for w in weights)}"
        if spec not in parts:
            parts.append(spec)
    return "https://fonts.googleapis.com/css2?" + "&".join(parts) + "&display=swap"


# ---------------------------------------------------------------------------
# Colour arithmetic
# ---------------------------------------------------------------------------

def _rgb(colour: str) -> Tuple[int, int, int]:
    c = colour.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mix(a: str, b: str, share: float) -> str:
    """``share`` of ``b`` mixed into ``a``, as hex."""
    share = max(0.0, min(1.0, share))
    ra, rb = _rgb(a), _rgb(b)
    return "#" + "".join(f"{round(ra[i] + (rb[i] - ra[i]) * share):02X}" for i in range(3))


def is_dark(colour: str) -> bool:
    return relative_luminance(colour) < 0.2


def readable(fg: str, backgrounds: List[str], target: float = AA_TEXT) -> str:
    """``fg`` moved towards black or white until it reads on every
    background; unchanged when it already does."""
    if all(contrast_ratio(fg, bg) >= target for bg in backgrounds):
        return fg
    darkest = min(backgrounds, key=relative_luminance)
    pole = "#FFFFFF" if is_dark(darkest) and all(relative_luminance(b) < 0.4 for b in backgrounds) else "#000000"
    for step in range(1, 21):
        candidate = mix(fg, pole, step / 20)
        if all(contrast_ratio(candidate, bg) >= target for bg in backgrounds):
            return candidate
    return pole


def on_colour(colour: str) -> str:
    """Near-black or white, whichever reads better on ``colour``."""
    dark, light = "#14110F", "#FFFFFF"
    return dark if contrast_ratio(dark, colour) >= contrast_ratio(light, colour) else light


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

@dataclass
class ResolvedTheme:
    """Everything the stylesheet needs, already safe to paint."""
    css_vars: Dict[str, str]
    attrs: Dict[str, str]
    fonts_href: str
    theme_color: str
    repairs: List[str] = field(default_factory=list)


_SCALE = {
    # (hero headline clamp, section heading clamp, body size)
    "compact": ("clamp(2.3rem, 7.2vw, 4.4rem)", "clamp(1.6rem, 3.6vw, 2.5rem)", "1rem"),
    "regular": ("clamp(2.7rem, 9vw, 6rem)", "clamp(1.85rem, 4.4vw, 3.1rem)", "1.0625rem"),
    "dramatic": ("clamp(3.2rem, 13.5vw, 9.5rem)", "clamp(2.2rem, 6.4vw, 4.5rem)", "1.0625rem"),
}
_RADIUS = {"none": ("0px", "0px"), "soft": ("6px", "10px"), "round": ("14px", "22px")}
_RHYTHM = {"compact": ("clamp(2.5rem, 6vw, 4.25rem)", "1rem"), "regular": ("clamp(3.5rem, 8vw, 6.5rem)", "1.25rem"),
           "airy": ("clamp(4.5rem, 11vw, 9.5rem)", "1.5rem")}


def resolve(theme) -> ResolvedTheme:
    """A ``schema.Theme`` → CSS variables + body attributes, with every
    text/background pair brought to WCAG AA."""
    p = theme.palette
    repairs: List[str] = []

    def fix(name: str, colour: str, backgrounds: List[str], target: float = AA_TEXT) -> str:
        out = readable(colour, backgrounds, target)
        if out != colour:
            repairs.append(f"{name} {colour}->{out}")
        return out

    bg, surface, band = p.bg, p.surface, p.band
    ink = fix("ink", p.ink, [bg, surface])
    muted = fix("muted", p.muted, [bg, surface])
    on_band = fix("on_band", p.on_band, [band])
    primary = p.primary
    #: The primary as TEXT on the page (prices, links); the fill keeps the
    #: brand colour even when it is too light to read as text.
    primary_ink = fix("primary_ink", primary, [bg, surface])
    on_primary = on_colour(primary)
    accent = p.accent
    on_accent = on_colour(accent)
    #: The accent as text on the band (category heads on a menu board).
    accent_on_band = fix("accent_on_band", accent, [band], AA_LARGE)
    primary_on_band = fix("primary_on_band", primary, [band], AA_LARGE)
    muted_on_band = readable(mix(on_band, band, 0.32), [band])
    muted_on_accent = readable(mix(on_accent, accent, 0.28), [accent])
    line = mix(bg, ink, 0.14)
    line_strong = mix(bg, ink, 0.86) if theme.shape.border == "ink" else mix(bg, ink, 0.28)
    line_on_band = mix(band, on_band, 0.22)
    line_on_accent = mix(accent, on_accent, 0.3)
    band_raise = mix(band, on_band, 0.08)
    tint = mix(bg, primary, 0.08)
    tint_accent = mix(bg, accent, 0.16)
    wa = "#0E7A3F"  # WhatsApp green, darkened until white text reads on it

    meta_d, meta_b = FONTS[theme.typography.display], FONTS[theme.typography.body]
    hero_size, heading_size, body_size = _SCALE[theme.typography.scale]
    radius, radius_lg = _RADIUS[theme.shape.radius]
    section_gap, flow_gap = _RHYTHM[theme.rhythm]
    upper = theme.typography.display_case == "upper"
    shadow = {"none": "none", "hard": f"6px 6px 0 {ink}", "soft": "0 1px 2px rgba(20,17,15,.06), 0 12px 32px -12px rgba(20,17,15,.22)"}[theme.shape.shadow]
    border_w = {"none": "0px", "hairline": "1px", "ink": "2px"}[theme.shape.border]

    css_vars = {
        "--sd-bg": bg, "--sd-surface": surface, "--sd-ink": ink, "--sd-muted": muted,
        "--sd-primary": primary, "--sd-primary-ink": primary_ink, "--sd-on-primary": on_primary,
        "--sd-accent": accent, "--sd-on-accent": on_accent, "--sd-muted-on-accent": muted_on_accent,
        "--sd-line-on-accent": line_on_accent, "--sd-band-raise": band_raise,
        "--sd-band": band, "--sd-on-band": on_band, "--sd-muted-on-band": muted_on_band,
        "--sd-accent-on-band": accent_on_band, "--sd-primary-on-band": primary_on_band,
        "--sd-line": line, "--sd-line-strong": line_strong, "--sd-line-on-band": line_on_band,
        "--sd-tint": tint, "--sd-tint-accent": tint_accent, "--sd-wa": wa,
        "--sd-font-display": font_stack(theme.typography.display),
        "--sd-font-body": font_stack(theme.typography.body),
        "--sd-display-weight": str(meta_d["display_weight"]),
        "--sd-strong-weight": str(max(w for w in meta_b["weights"] if w <= 700)),
        "--sd-display-transform": "uppercase" if upper else "none",
        "--sd-display-tracking": "0.01em" if upper else "-0.022em",
        "--sd-display-leading": "0.96" if upper else "1.04",
        "--sd-hero-size": hero_size, "--sd-heading-size": heading_size, "--sd-body-size": body_size,
        "--sd-radius": radius, "--sd-radius-lg": radius_lg,
        "--sd-border-w": border_w, "--sd-shadow": shadow,
        "--sd-section-gap": section_gap, "--sd-flow": flow_gap,
    }
    attrs = {
        "data-world": theme.world, "data-direction": theme.direction, "data-radius": theme.shape.radius,
        "data-border": theme.shape.border, "data-shadow": theme.shape.shadow, "data-rhythm": theme.rhythm,
        "data-motif": theme.motif, "data-image": theme.image, "data-case": theme.typography.display_case,
    }
    return ResolvedTheme(
        css_vars=css_vars, attrs=attrs, fonts_href=fonts_href(theme.typography.display, theme.typography.body),
        theme_color=band if theme.motif == "checker" else bg, repairs=repairs,
    )
