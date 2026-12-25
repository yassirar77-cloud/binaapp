"""Assemble a full document from the spec, theme and copy."""

from __future__ import annotations

from typing import Dict, List, Optional

from app.services.sections.copy import Copy
from app.services.sections.render import (
    DRAWER_SCRIPT, render_about, render_order_bar, render_banners, render_coming_soon, render_contact, render_faq, render_footer,
    render_gallery, render_hero, render_location, render_menu_section, render_nav, render_options_strip, render_promo,
    render_testimonials,
)
from app.services.sections import studio
from app.services.sections.spec import SiteSpec
from app.services.sections.theme import Theme, esc, font_class, render_css

COMPOSER_MARKER = "binaapp-composer"
COMPOSER_VERSION = "2"

FONT_AWESOME = '<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">'

#: The sections that take turns between the page colour and the surface
#: colour, so two neighbours never share a background.
_BANDED = ("menu", "coming_soon", "about", "gallery", "testimonials", "faq", "location")


def section_order(spec: SiteSpec) -> List[str]:
    """Which sections, in which order, for this vertical."""
    order = ["nav", "hero"]
    if spec.is_food:
        order += ["options", "promo", "banners", "menu", "coming_soon", "about", "gallery", "testimonials"]
    else:
        order += ["promo", "banners", "menu", "about", "gallery", "testimonials", "coming_soon"]
    # Questions sit right above the address they point to ("the map is below").
    order += ["faq", "location", "contact", "footer"]
    return order


def section_bands(spec: SiteSpec) -> Dict[str, bool]:
    """``{section: on_surface}`` for the banded sections this page really
    has, alternating from the page colour."""
    present = {
        "menu": spec.has_menu, "coming_soon": bool(spec.coming_soon), "about": True, "gallery": bool(spec.gallery),
        "testimonials": bool(spec.testimonials), "faq": bool(spec.faqs), "location": bool(spec.address),
    }
    bands: Dict[str, bool] = {}
    alt = False
    for name in section_order(spec):
        if name in _BANDED and present.get(name):
            bands[name] = alt
            alt = not alt
    return bands


def compose_page(spec: SiteSpec, theme: Theme, copy: Copy, *, description: Optional[str] = None) -> str:
    bands = section_bands(spec)
    # A studio look adds its own furniture to the same sections: a seal on
    # the hero (atelier, block), a band of the merchant's words under it, a
    # wordmark in the footer, and the script that sets the page in motion.
    look = theme.variant if studio.is_studio(theme.variant) else ""
    seal = studio.render_seal(spec) if studio.has_seal(look) else ""
    wordmark = studio.render_wordmark(spec, font_class(theme.display_font)) if studio.has_wordmark(look) else ""
    renderers = {
        "nav": lambda: render_nav(spec),
        "hero": lambda: render_hero(spec, copy, theme.hero, seal, studio.hero_frame(look)),
        "options": lambda: render_options_strip(spec),
        "promo": lambda: render_promo(spec),
        "banners": lambda: render_banners(spec),
        "menu": lambda: render_menu_section(spec, copy, alt=bands.get("menu", False)),
        "coming_soon": lambda: render_coming_soon(spec, alt=bands.get("coming_soon", False)),
        "about": lambda: render_about(spec, copy, alt=bands.get("about", False)),
        "gallery": lambda: render_gallery(spec, alt=bands.get("gallery", False)),
        "testimonials": lambda: render_testimonials(spec, alt=bands.get("testimonials", False)),
        "faq": lambda: render_faq(spec, alt=bands.get("faq", False)),
        "location": lambda: render_location(spec, alt=bands.get("location", False)),
        "contact": lambda: render_contact(spec, copy),
        "footer": lambda: render_footer(spec, copy, wordmark),
    }
    parts = []
    for name in section_order(spec):
        parts.append(renderers[name]())
        if name == "hero" and look:
            parts.append(studio.render_band(spec, look))
    body = "\n".join(p for p in parts if p)
    # Ends at a sentence or a whole word, never mid-word ("...Biji kop").
    from app.services.seo_metadata import meta_description as _meta_description
    meta_desc = _meta_description(description or copy.subheadline or spec.business_name)
    lang = "en" if spec.lang == "en" else "ms"
    return (
        f'<!DOCTYPE html>\n<html lang="{lang}">\n<head>\n<meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{esc(spec.business_name)}</title>\n"
        f'<meta name="description" content="{esc(meta_desc)}">\n'
        f'<meta name="theme-color" content="{esc(theme.primary)}">\n'
        f'<meta name="generator" content="{COMPOSER_MARKER} v{COMPOSER_VERSION}" data-variant="{esc(theme.variant)}" '
        f'data-hero="{esc(theme.hero)}" data-align="{esc(theme.align)}" data-tone="{esc(theme.tone)}">\n'
        '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
        '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
        f'<link href="{esc(theme.fonts_href)}" rel="stylesheet">\n'
        f"{FONT_AWESOME}\n{render_css(theme)}\n</head>\n<body>\n{body}\n{render_order_bar(spec)}\n{DRAWER_SCRIPT}\n"
        f"{studio.scripts_for(look) + chr(10) if look else ''}</body>\n</html>\n"
    )


def is_composed(html: str) -> bool:
    return bool(html) and COMPOSER_MARKER in html[:4000]
