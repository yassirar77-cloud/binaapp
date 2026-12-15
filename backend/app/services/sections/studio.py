"""The studio looks: five complete dressings of the composed page.

The house variants (soft / outline / editorial) change how the same
layout is drawn: corners, borders, shadows. A studio look changes the
page's whole manner: type at poster scale, a navigation pill, a hero
that puts the headline first and the photograph under it, numbered
sections, a band of the merchant's own words under the hero, a wordmark
closing the footer, and sections that arrive as they are scrolled to.

    grand    poster-scale capitals, full-colour bands, a word band
    atelier  display serif, arched photographs, a turning seal
    lab      calm sentence-case display, a soft colour wash, hairline panels
    console  label face, ruled grid, bracketed numbers, sharp corners
    index    oversized grotesk, numbered sections, a wordmark band

Nothing here is written by a model and nothing is invented: the word
band, the seal and the wordmark are made of the business's own name, its
town and its own category names. Everything that moves stops under
``prefers-reduced-motion``, and a page whose script never runs shows
every section (the hidden-until-scrolled state is added by the script,
never by the stylesheet alone).
"""

from __future__ import annotations

from typing import Any, Dict, List

from app.services.sections.spec import SiteSpec

STUDIO_VARIANTS = ("grand", "atelier", "lab", "console", "index")

#: Looks whose section numbers and meta rows are set in the label face.
LABEL_FONT = "JetBrains Mono"
LABEL_FONT_WEIGHTS = (400, 500)
_LABEL_LOOKS = ("console", "index")

#: Heading alignment and closing-band tone belong to the look.
LOOK_ALIGN = {"grand": "left", "atelier": "center", "lab": "left", "console": "left", "index": "left"}
LOOK_TONE = {"grand": "bold", "atelier": "quiet", "lab": "quiet", "console": "bold", "index": "quiet"}

VARIANT_TOKENS: Dict[str, Dict[str, str]] = {
    "grand": {"radius": ".875rem", "radius_lg": "1.25rem", "btn_radius": "999px", "card_border": "1px solid var(--line)"},
    "atelier": {"radius": "1rem", "radius_lg": "1.25rem", "btn_radius": "999px", "card_border": "1px solid var(--line-strong)"},
    "lab": {"radius": "1.25rem", "radius_lg": "1.75rem", "btn_radius": "999px", "card_border": "1px solid var(--line)"},
    "console": {"radius": "2px", "radius_lg": "2px", "btn_radius": "2px", "card_border": "1px solid var(--line-strong)"},
    "index": {"radius": "0", "radius_lg": "0", "btn_radius": "999px", "card_border": "1px solid var(--line-strong)"},
}
for _tokens in VARIANT_TOKENS.values():
    _tokens.update({"card_shadow": "none", "card_shadow_hover": "none"})


def is_studio(variant: Any) -> bool:
    return str(variant or "") in STUDIO_VARIANTS


def label_font_for(variant: str) -> str:
    return LABEL_FONT if variant in _LABEL_LOOKS else ""


#: How tall a line of each display face is drawn, as a multiple of its font
#: size (ascent + descent, measured in Chromium). A tight display line is
#: shorter than this, so the face's own built-in leading spills above and
#: below the line: the visual gate counts that spill as text printed over
#: its neighbour, and the headings are given exactly that much clearance.
CONTENT_HEIGHT: Dict[str, float] = {
    "Fraunces": 1.24, "Playfair Display": 1.33, "Instrument Serif": 1.3, "Bricolage Grotesque": 1.2,
    "Syne": 1.21, "Unbounded": 1.25, "Archivo Black": 1.09, "Familjen Grotesk": 1.26, "Rubik": 1.19,
    "Outfit": 1.26, "Fredoka": 1.21, "Baloo 2": 1.6, "Oswald": 1.48, "Barlow Condensed": 1.2,
    "Anton": 1.51, "Cormorant Garamond": 1.21, "Newsreader": 1.01, "Bodoni Moda": 1.53,
    "Space Grotesk": 1.27, "Geist": 1.31,
}
_DEFAULT_CONTENT_HEIGHT = 1.35


def heading_spill(display_font: str, line_height: float) -> float:
    """How far (in em of the heading) a line's drawn height reaches past
    its line box on each side."""
    drawn = CONTENT_HEIGHT.get(display_font, _DEFAULT_CONTENT_HEIGHT)
    return max(0.0, round((drawn - line_height) / 2 + 0.01, 3))


def root_tokens(variant: str, display_class: str, label_stack: str, display_font: str = "") -> Dict[str, str]:
    """The type and rhythm custom properties of a look. ``display_class``
    is the display family's class (condensed / serif / grotesk / rounded):
    a condensed face carries far more characters per line, so it is set
    larger and in capitals."""
    condensed = display_class == "condensed"
    serif = display_class == "serif"
    if variant == "grand":
        if condensed:
            h1, h2, track, lh, case, long = "clamp(3.1rem,.5rem + 11vw,10rem)", "clamp(2.3rem,1rem + 5.4vw,5.25rem)", "-0.012em", ".92", "uppercase", ".6"
        else:
            h1, h2, track, lh, case, long = "clamp(2.5rem,.9rem + 7vw,6.5rem)", "clamp(2rem,1rem + 3.8vw,3.75rem)", "-0.035em", ".98", "none", ".7"
    elif variant == "atelier":
        h1, h2, track, lh, case, long = "clamp(2.7rem,1rem + 6.2vw,6.25rem)", "clamp(2rem,1.1rem + 3.6vw,3.9rem)", "-0.02em", "1", "none", ".74"
    elif variant == "lab":
        h1, h2, lh, case, long = "clamp(2.5rem,1rem + 5.4vw,5.5rem)", "clamp(1.9rem,1.1rem + 3vw,3.4rem)", "1.03", "none", ".78"
        track = "-0.025em" if serif else "-0.04em"
    elif variant == "console":
        h1, h2, track, lh, case, long = "clamp(2.3rem,1rem + 5vw,5rem)", "clamp(1.8rem,1.1rem + 2.8vw,3.2rem)", "-0.04em", "1.02", "none", ".8"
    else:  # index
        h1, h2, lh, case, long = "clamp(2.6rem,.8rem + 7.2vw,7.25rem)", "clamp(2rem,1rem + 4vw,4.25rem)", ".98", "none", ".68"
        track = "-0.03em" if serif else "-0.05em"
    return {
        "--h1": h1, "--h2": h2, "--track": track, "--h1-lh": lh, "--h-case": case, "--h1-long": long,
        "--font-label": label_stack, "--section": "clamp(4.5rem,10vw,9rem)",
        "--h-spill": f"{heading_spill(display_font, float(lh)):g}em",
    }


# ---------------------------------------------------------------------------
# CSS
# ---------------------------------------------------------------------------

#: A disc with an arrow cut out of it, used as a mask: the disc takes the
#: button's text colour and the arrow shows the button through.
_ARROW = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill-rule='evenodd' "
          "d='M12 0a12 12 0 1 0 0 24 12 12 0 0 0 0-24zm1.1 6.7 5.3 5.3-5.3 5.3-1.3-1.3 3.1-3.1H5.6v-1.8h9.3l-3.1-3.1z'/%3E%3C/svg%3E\")")

_SHARED_CSS = """
/* studio looks: shared furniture */
html{scroll-padding-top:6rem}
h1,h2{text-transform:var(--h-case)}
.bs-wrap{max-width:88rem}
.bs-h1{line-height:var(--h1-lh);max-width:none}
/* display type this large sits higher up the photograph than the house hero does, so the shade is deeper sooner */
.bs-hero-scrim{background:linear-gradient(180deg,rgba(0,0,0,.38) 0%,rgba(0,0,0,.6) 34%,rgba(0,0,0,.88) 100%)}
.bs-hero .bs-h1{margin-top:max(0px,calc(var(--h-spill) - .8rem));margin-bottom:var(--h-spill)}
.bs-hero .bs-h1.bs-h1-long{font-size:calc(var(--h1) * var(--h1-long));line-height:calc(var(--h1-lh) + .06);max-width:none}
.bs-hero.bs-hero-solid .bs-h1{max-width:none}
.bs-h2{line-height:calc(var(--h1-lh) + .06);margin-bottom:var(--h-spill)}
.bs-rule{display:none}
.bs-head{margin-bottom:clamp(2.5rem,5.5vw,4.5rem)}
.bs-lead{font-size:clamp(1.0625rem,1rem + .35vw,1.25rem);line-height:1.6}
.bs-sub{font-size:clamp(1.0625rem,1rem + .5vw,1.35rem);line-height:1.5;max-width:34rem}
.bs-brand{text-transform:var(--h-case)}
/* section numbers */
body{counter-reset:bs-sec}
.bs-section{counter-increment:bs-sec}
.bs-head::before,.bs-about-head::before{content:counter(bs-sec,decimal-leading-zero);display:block;margin-bottom:1.1rem;font-family:var(--font-label);font-size:.82rem;font-weight:500;line-height:1.2;letter-spacing:.08em;color:var(--text-muted)}
.bs-contact .bs-head::before{color:var(--band-muted)}
/* the kicker is a dot and a label */
.bs-kicker{font-family:var(--font-label);font-weight:500;font-size:.8rem;letter-spacing:.1em;justify-self:start}
.bs-kicker::before{width:.5rem;height:.5rem;border-radius:50%;background:var(--accent-fill)}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{background:currentColor}
/* buttons: a pill and a round arrow */
.bs-btn{min-height:3.25rem;font-weight:600;box-shadow:none}
.bs-btn-primary,.bs-btn-wa{padding:.5rem .55rem .5rem 1.3rem;box-shadow:none}
.bs-btn-primary::after,.bs-btn-wa::after{content:"";flex:0 0 auto;width:2.15rem;height:2.15rem;margin-left:.3rem;background:currentColor;-webkit-mask:__ARROW__ center/contain no-repeat;mask:__ARROW__ center/contain no-repeat;transition:transform .4s cubic-bezier(.2,.7,.2,1)}
.bs-nav .bs-btn{padding:.5rem 1.1rem}
.bs-nav .bs-btn::after{display:none}
.bs-hero .bs-btn-wa,.bs-promo .bs-btn-wa,.bs-contact .bs-btn-wa{box-shadow:none}
@media (hover:hover){.bs-btn:hover{transform:none}.bs-btn-primary:hover,.bs-btn-wa:hover{box-shadow:none}.bs-btn-primary:hover::after,.bs-btn-wa:hover::after{transform:rotate(-45deg)}}
/* hero: meta row under a rule */
.bs-hero-note{margin-top:2.25rem;padding-top:1rem;border-top:1px solid var(--line-strong);font-family:var(--font-label);font-size:.86rem;letter-spacing:.02em}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-hero-note{border-top-color:rgba(255,255,255,.38)}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-about .bs-wrap.bs-has-photo .bs-about-photo::before{display:none}
.bs-hero[data-hero="split"] .bs-hero-media,.bs-about-photo img{border:0;box-shadow:none}
/* menu */
#menu .binaapp-menu-block .bmf-cat h3{font-size:clamp(1.6rem,1.2rem + 2vw,2.75rem);line-height:1.05;text-transform:var(--h-case)}
#menu .binaapp-menu-block .bmf-card{box-shadow:none}
@media (hover:hover){#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover{transform:none;box-shadow:none}#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover img{transform:scale(1.06)}}
.bs-fact strong{font-size:clamp(2rem,1.4rem + 2.4vw,3.5rem)}
/* word band */
.bs-marquee{overflow:hidden;white-space:nowrap;padding:clamp(.9rem,2vw,1.5rem) 0;background:var(--bg-color);color:var(--text-color);border-top:1px solid var(--line-strong);border-bottom:1px solid var(--line-strong)}
.bs-marquee-track{display:inline-flex;align-items:center;gap:clamp(1.25rem,3vw,3rem);padding-right:clamp(1.25rem,3vw,3rem);animation:bs-marquee var(--marquee-s,40s) linear infinite;will-change:transform}
.bs-marquee span{font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(2.2rem,1rem + 5vw,5.5rem);line-height:1.05;letter-spacing:var(--track);text-transform:var(--h-case)}
.bs-marquee i{flex:0 0 auto;width:clamp(.7rem,1.4vw,1.2rem);height:clamp(.7rem,1.4vw,1.2rem);border-radius:50%;background:var(--accent-fill)}
@keyframes bs-marquee{to{transform:translate3d(-50%,0,0)}}
/* contact band */
.bs-contact{padding:clamp(5rem,12vw,10rem) 0}
.bs-contact .bs-h2{font-size:var(--h1);line-height:var(--h1-lh)}
/* footer wordmark */
.bs-footer-word{overflow:hidden;margin-top:clamp(2.5rem,6vw,5rem);padding:0 var(--gutter);user-select:none}
.bs-footer-word span{display:block;white-space:nowrap;font-family:var(--font-heading);font-weight:var(--hw);font-size:var(--fw,12vw);line-height:.86;letter-spacing:var(--track);text-transform:var(--h-case);color:#F5F0E8}
/* arriving as the page is scrolled: the hidden states exist only once the script has put bs-m on <html> */
@media (prefers-reduced-motion:no-preference){
html.bs-m .bs-r{opacity:0;transform:translate3d(0,2rem,0)}
html.bs-m .bs-r.bs-in{opacity:1;transform:none;transition:opacity .9s cubic-bezier(.2,.7,.2,1) var(--d,0ms),transform 1s cubic-bezier(.2,.7,.2,1) var(--d,0ms)}
html.bs-m .bs-rc{overflow:hidden}
html.bs-m .bs-rc img{clip-path:inset(0 0 100% 0);transform:scale(1.14)}
html.bs-m .bs-rc.bs-in img{clip-path:inset(0 0 0 0);transform:none;transition:clip-path 1.2s cubic-bezier(.65,0,.2,1) var(--d,0ms),transform 1.6s cubic-bezier(.2,.7,.2,1) var(--d,0ms)}
html.bs-m .bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-hero-media img{transform:scale(1.1);will-change:transform}
.bs-w{display:inline-block;overflow:hidden;vertical-align:top;padding:.1em 0 .16em;margin:-.1em 0 -.16em}
.bs-w > span{display:inline-block;transform:translate3d(0,112%,0);animation:bs-rise 1s cubic-bezier(.2,.7,.2,1) calc(var(--i) * 60ms + 80ms) forwards}
}
@keyframes bs-rise{to{transform:none}}
@keyframes bs-spin{to{transform:rotate(360deg)}}
""".replace("__ARROW__", _ARROW)

#: The navigation as a floating pill over the page (every look but console).
_PILL_NAV_CSS = """
.bs-nav{position:fixed;left:0;right:0;top:0;padding:.75rem var(--gutter) 0;background:transparent;border:0;-webkit-backdrop-filter:none;backdrop-filter:none;pointer-events:none;transition:transform .45s cubic-bezier(.2,.7,.2,1)}
.bs-nav .bs-wrap{pointer-events:auto;max-width:80rem;min-height:3.75rem;padding:.4rem .45rem .4rem 1.35rem;background:var(--nav-bg);-webkit-backdrop-filter:saturate(1.4) blur(14px);backdrop-filter:saturate(1.4) blur(14px);border:1px solid var(--line);border-radius:999px}
@media (max-width:639px){.bs-nav .bs-wrap{border-radius:1.6rem}.bs-nav .bs-brand{padding:.25rem 0}}
.bs-drawer summary{border-width:1px;border-radius:50%}
html.bs-nav-off .bs-nav{transform:translate3d(0,-140%,0)}
.bs-hero .bs-wrap{padding-top:8rem}
.bs-hero[data-hero="split"] .bs-wrap,.bs-hero.bs-hero-solid .bs-wrap{padding-top:calc(5rem + clamp(2rem,5vw,4.5rem))}
"""

#: The hero as headline first, full width; the supporting line and the
#: buttons share the row under it; the photograph (when the hero is not a
#: full-bleed cover) lies wide beneath. Every look but atelier.
_STACKED_HERO_CSS = """
.bs-hero[data-hero="split"] .bs-wrap{grid-template-columns:minmax(0,1fr);gap:clamp(2rem,4vw,3.5rem)}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/3}
.bs-hero.bs-hero-solid .bs-wrap.bs-has-card{grid-template-columns:minmax(0,1fr)}
.bs-hero-card{padding:0;background:transparent;border:0;border-top:1px solid var(--line-strong);border-radius:0}
.bs-hero-card-title{margin:1rem 0 0;font-family:var(--font-label);font-weight:500;letter-spacing:.08em}
.bs-hero-card li{border-bottom:1px solid var(--line)}
@media (min-width:900px){
.bs-hero[data-hero="split"] .bs-wrap{grid-template-columns:minmax(0,1fr)}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:21/9;max-height:78vh}
.bs-hero-copy{display:grid;grid-template-columns:minmax(0,7fr) minmax(0,5fr);column-gap:clamp(2rem,5vw,5rem);align-items:end}
.bs-hero-copy > .bs-kicker,.bs-hero-copy > .bs-h1,.bs-hero-copy > .bs-hero-note{grid-column:1 / -1}
.bs-hero-copy > .bs-sub{grid-column:1;margin-top:1.75rem}
.bs-hero-copy > .bs-cta-row{grid-column:2;justify-content:flex-end;margin-top:1.75rem}
.bs-hero-card ul{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));column-gap:clamp(1.5rem,3vw,3rem)}
.bs-hero-card li{flex-direction:column;align-items:flex-start;justify-content:flex-start;gap:.35rem;padding:1.1rem 0 1.2rem;border-bottom:0}
}
"""

_GRAND_CSS = """
/* grand: poster capitals, full-colour bands */
.bs-hero:not([data-hero]):not(.bs-hero-solid){min-height:min(100svh,62rem)}
.bs-head::before,.bs-about-head::before{content:"\\2014\\00a0\\00a0" counter(bs-sec,decimal-leading-zero)}
.bs-marquee{background:var(--primary-color);color:var(--on-primary);border:0}
.bs-marquee i{background:currentColor}
.bs-about{background:var(--accent-fill);color:var(--on-accent-fill);--text-color:var(--on-accent-fill);--text-muted:var(--on-accent-fill);--primary-color:var(--on-accent-fill);--line-strong:var(--on-accent-fill)}
.bs-about.bs-alt{background:var(--accent-fill)}
.bs-about-body p:first-child{font-size:clamp(1.3rem,1.05rem + 1.3vw,2.1rem);line-height:1.35}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .8)}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.35rem;letter-spacing:0}
"""

_ATELIER_CSS = """
/* atelier: display serif, arches, a seal */
.bs-head::before,.bs-about-head::before{content:"\\2726";font-family:var(--font-body);font-size:1rem;letter-spacing:0;color:var(--accent-fill)}
.bs-btn-ghost{border-width:1px}
.bs-hero[data-hero="split"] .bs-hero-figure{position:relative;width:100%;max-width:30rem;margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:none;border-radius:999px 999px var(--radius-lg) var(--radius-lg)}
.bs-hero[data-hero="split"] .bs-ai-label,.bs-about-photo .bs-ai-label{top:auto;right:auto;left:.7rem;bottom:.7rem}
.bs-about-photo{max-width:30rem;margin:0 auto;width:100%}
.bs-about-photo img{aspect-ratio:4/5;border-radius:999px 999px var(--radius-lg) var(--radius-lg)}
.bs-about-head .bs-h2{text-align:left}
.bs-about-body p:first-child{font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(1.45rem,1.1rem + 1.5vw,2.2rem);line-height:1.3;letter-spacing:var(--track)}
.bs-hero.bs-hero-solid{background:var(--bg-color)}
.bs-hero.bs-hero-solid::before{display:none}
.bs-marquee span{font-size:clamp(1.6rem,1rem + 2.6vw,3.25rem);font-style:italic}
.bs-marquee i{width:auto;height:auto;border-radius:0;background:none;font-style:normal;color:var(--accent-fill);font-size:clamp(1rem,2vw,1.6rem)}
.bs-marquee i::before{content:"\\2726"}
.bs-seal{position:absolute;z-index:3;width:clamp(6.75rem,13vw,10rem);aspect-ratio:1/1;color:var(--primary-color);pointer-events:none}
.bs-seal svg{display:block;width:100%;height:100%;overflow:visible}
.bs-seal-bg{fill:var(--bg-color)}
.bs-seal-core{fill:var(--accent-fill)}
.bs-seal-ring{transform-box:fill-box;transform-origin:center;animation:bs-spin 28s linear infinite}
.bs-seal-ring text{font-family:var(--font-body);font-weight:600;letter-spacing:.06em;text-transform:uppercase;fill:currentColor}
.bs-seal-initial{font-family:var(--font-heading);font-weight:var(--hw);font-size:44px;fill:var(--on-accent-fill)}
.bs-hero[data-hero="split"] .bs-seal{left:-.75rem;bottom:-1.5rem}
.bs-hero:not([data-hero]) > .bs-seal{right:var(--gutter);top:6.5rem}
.bs-hero.bs-hero-solid > .bs-seal{display:none}
@media (min-width:900px){
.bs-hero[data-hero="split"] .bs-seal{left:-3.5rem;bottom:2.5rem}
/* photo-free: an arch in the brand tint stands where the photograph would; the seal joins it only when no price card sits there */
.bs-hero.bs-hero-solid::before{display:block;top:auto;bottom:-1px;right:8%;width:min(28rem,60%);height:78%;background:var(--tint-2);background-image:none;border-radius:999px 999px 0 0;-webkit-mask-image:none;mask-image:none}
.bs-hero.bs-hero-solid:has(.bs-wrap:not(.bs-has-card)) > .bs-seal{display:block;top:auto;right:calc(8% + min(28rem,60%) - 5rem);bottom:58%}
.bs-hero.bs-hero-solid .bs-wrap.bs-has-card{grid-template-columns:minmax(0,1.2fr) minmax(0,.8fr)}
}
"""

_LAB_CSS = """
/* lab: a soft wash, hairline panels */
.bs-head::before,.bs-about-head::before{content:"\\25CF\\00a0\\00a0" counter(bs-sec,decimal-leading-zero);color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:linear-gradient(180deg,var(--tint) 0%,var(--bg-color) 100%)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";position:absolute;z-index:-1;top:-12rem;right:-9rem;width:min(46rem,95vw);height:min(46rem,95vw);border-radius:50%;border:1px solid var(--line-strong);background:radial-gradient(circle at 34% 30%,var(--bg-color) 0%,transparent 64%);background-size:auto;-webkit-mask-image:none;mask-image:none;animation:bs-float 16s ease-in-out infinite alternate}
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:-1;right:26%;top:42%;width:clamp(9rem,20vw,19rem);height:clamp(9rem,20vw,19rem);border-radius:50%;border:1px solid var(--line-strong);background:radial-gradient(circle at 38% 30%,var(--bg-color) 0%,transparent 70%);animation:bs-float 12s ease-in-out -4s infinite alternate}
@keyframes bs-float{to{transform:translate3d(0,-1.25rem,0)}}
.bs-nav .bs-btn-wa{background:var(--accent-fill);color:var(--on-accent-fill);border-color:var(--accent-fill)}
.bs-hero-card li,.bs-info-row{border-color:var(--line-strong)}
.bs-section.bs-alt{background:var(--bg-color)}
.bs-section.bs-alt > .bs-wrap{max-width:calc(88rem - 2 * var(--gutter));padding:clamp(2rem,5vw,4.5rem);background:var(--surface-color);border-radius:var(--radius-lg)}
@media (max-width:639px){.bs-section.bs-alt > .bs-wrap{margin:0 .6rem;width:auto;padding:2.25rem 1.1rem}}
.bs-alt .bs-cats{background:var(--surface-color)}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .86)}
"""

_CONSOLE_CSS = """
/* console: a ruled sheet, bracketed numbers, corner marks */
.bs-head::before,.bs-about-head::before{content:"[\\00a0" counter(bs-sec,decimal-leading-zero) "\\00a0]";color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-nav{border-bottom:1px solid var(--line-strong)}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-family:var(--font-label);font-size:.8rem;font-weight:500;letter-spacing:.06em;text-transform:uppercase}
.bs-btn{font-family:var(--font-label);font-size:.86rem;font-weight:500;letter-spacing:.04em;text-transform:uppercase}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{background-color:var(--bg-color);background-image:linear-gradient(var(--line) 1px,transparent 1px),linear-gradient(90deg,var(--line) 1px,transparent 1px);background-size:4rem 4rem;background-position:center top}
.bs-hero.bs-hero-solid::before{display:none}
.bs-hero[data-hero="split"] .bs-wrap,.bs-hero.bs-hero-solid .bs-wrap{padding-top:clamp(3rem,7vw,6rem)}
.bs-hero[data-hero="split"] .bs-hero-media{border:1px solid var(--line-strong)}
.bs-kicker::before{width:.55rem;height:.55rem;border-radius:0;background:var(--primary-color)}
.bs-info-card,.bs-banner,.bs-hero-card,.bs-quote,.bs-promo-card{position:relative}
.bs-info-card::after,.bs-banner::after,.bs-quote::after,.bs-promo-card::after{content:"";position:absolute;inset:-1px;pointer-events:none;--tk:var(--primary-color);background:linear-gradient(var(--tk),var(--tk)) 0 0/11px 1px,linear-gradient(var(--tk),var(--tk)) 0 0/1px 11px,linear-gradient(var(--tk),var(--tk)) 100% 0/11px 1px,linear-gradient(var(--tk),var(--tk)) 100% 0/1px 11px,linear-gradient(var(--tk),var(--tk)) 0 100%/11px 1px,linear-gradient(var(--tk),var(--tk)) 0 100%/1px 11px,linear-gradient(var(--tk),var(--tk)) 100% 100%/11px 1px,linear-gradient(var(--tk),var(--tk)) 100% 100%/1px 11px;background-repeat:no-repeat}
.bs-promo-card::after{--tk:var(--promo-fg)}
.bs-marquee{padding:.8rem 0}
.bs-marquee span{font-family:var(--font-label);font-weight:500;font-size:.86rem;letter-spacing:.1em;text-transform:uppercase}
.bs-marquee i{width:auto;height:auto;border-radius:0;background:none;font-style:normal;font-family:var(--font-label);font-size:.86rem;color:var(--primary-color)}
.bs-marquee i::before{content:"+"}
.bs-marquee-track{gap:1.5rem;padding-right:1.5rem;--marquee-s:55s}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price{font-family:var(--font-label);font-weight:500}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .86)}
"""

_INDEX_CSS = """
/* index: oversized grotesk, numbered, no chrome */
.bs-head::before,.bs-about-head::before{content:"(" counter(bs-sec,decimal-leading-zero) ")"}
.bs-nav-links a{font-size:.9rem}
.bs-section{border-top:1px solid var(--line-strong)}
.bs-section.bs-alt{background:var(--bg-color)}
.bs-contact{border-top:0}
.bs-marquee{border:0;padding:clamp(1rem,3vw,2.5rem) 0 0}
.bs-marquee span{font-size:clamp(4rem,1rem + 15vw,15rem);line-height:.9}
.bs-marquee i{width:clamp(1rem,2.4vw,2.2rem);height:clamp(1rem,2.4vw,2.2rem)}
.bs-marquee-track{--marquee-s:60s}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{background:transparent;border:0}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card .bmf-body{padding:1rem 0 1.25rem}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card img{border-bottom:0}
.bs-info-card,.bs-quote,.bs-banner{background:transparent;border:0;border-top:1px solid var(--line-strong);border-radius:0;padding-left:0;padding-right:0}
.bs-alt .bs-info-card,.bs-alt .bs-quote{background:transparent}
.bs-info-row strong,.bs-hero-card-title{font-family:var(--font-label);font-weight:500}
"""

_LOOK_CSS = {
    "grand": _PILL_NAV_CSS + _STACKED_HERO_CSS + _GRAND_CSS,
    "atelier": _PILL_NAV_CSS + _ATELIER_CSS,
    "lab": _PILL_NAV_CSS + _STACKED_HERO_CSS + _LAB_CSS,
    "console": _STACKED_HERO_CSS + _CONSOLE_CSS,
    "index": _PILL_NAV_CSS + _STACKED_HERO_CSS + _INDEX_CSS,
}


def css_for(variant: str) -> str:
    """The rules a studio look adds after the base stylesheet."""
    return _SHARED_CSS + _LOOK_CSS.get(variant, "") if is_studio(variant) else ""


# ---------------------------------------------------------------------------
# Markup: the word band, the seal, the footer wordmark
# ---------------------------------------------------------------------------

def _esc(text: Any) -> str:
    from app.services.sections.theme import esc
    return esc(text)


#: A band needs enough characters in each half to be wider than a wide
#: screen, or the loop shows a gap.
_BAND_MIN_CHARS = {"index": 26, "grand": 48, "atelier": 70, "console": 220}
_BAND_MAX_WORDS = 7
_BAND_WORD_MAX = 32


def band_words(spec: SiteSpec) -> List[str]:
    """What the word band says: the business's name, then its own category
    names. Never item names (each item appears once on the page, in the
    menu) and never anything the merchant did not write."""
    words: List[str] = []
    for raw in [spec.business_name] + [it.category for it in spec.items]:
        word = " ".join(str(raw or "").split())
        if word and len(word) <= _BAND_WORD_MAX and word.lower() not in (w.lower() for w in words):
            words.append(word)
        if len(words) >= _BAND_MAX_WORDS:
            break
    return words


def render_band(spec: SiteSpec, variant: str) -> str:
    """The band under the hero. ``index`` shows the name alone, as a
    wordmark; ``lab`` has no band."""
    if variant not in _BAND_MIN_CHARS:
        return ""
    words = band_words(spec)
    if variant == "index":
        words = words[:1]
    if not words:
        return ""
    half: List[str] = []
    while sum(len(w) + 2 for w in half) < _BAND_MIN_CHARS[variant] and len(half) < 60:
        half.extend(words)
    cells = "".join(f"<span>{_esc(w)}</span><i></i>" for w in half)
    return (
        '<div class="bs-marquee" aria-hidden="true" data-binaapp-not-item>'
        f'<div class="bs-marquee-track">{cells}{cells}</div></div>'
    )


_SEAL_MAX_CHARS = 44


def seal_text(spec: SiteSpec) -> str:
    """The seal's ring: the name (and the town, when it fits) repeated to
    go once round."""
    from app.services.sections.render import town_of
    name = " ".join(str(spec.business_name or "").upper().split())
    if len(name) > _SEAL_MAX_CHARS - 3:
        kept: List[str] = []
        for word in name.split():
            if len(" ".join(kept + [word])) > _SEAL_MAX_CHARS - 3:
                break
            kept.append(word)
        name = " ".join(kept) or name[: _SEAL_MAX_CHARS - 3]
    town = " ".join(town_of(spec.address).upper().split())
    unit = f"{name} • {town} • " if town and len(name) + len(town) + 6 <= _SEAL_MAX_CHARS else f"{name} • "
    text = unit
    while len(text) + len(unit) <= _SEAL_MAX_CHARS:
        text += unit
    return text


def render_seal(spec: SiteSpec) -> str:
    """A round seal: the business's name turning round its initial."""
    text = seal_text(spec)
    if not text.strip(" •"):
        return ""
    initial = next((ch for ch in spec.business_name if ch.isalnum()), "")
    size = max(10.0, min(15.0, 470.0 / (len(text) * 0.78)))
    return (
        '<div class="bs-seal" aria-hidden="true"><svg viewBox="0 0 200 200" focusable="false">'
        '<circle class="bs-seal-bg" cx="100" cy="100" r="99"/>'
        '<g class="bs-seal-ring"><path id="bs-seal-path" fill="none" d="M100 100m-78 0a78 78 0 1 1 156 0a78 78 0 1 1-156 0"/>'
        f'<text font-size="{size:.1f}"><textPath href="#bs-seal-path" textLength="484" lengthAdjust="spacing">{_esc(text)}</textPath></text></g>'
        '<circle class="bs-seal-core" cx="100" cy="100" r="40"/>'
        f'<text class="bs-seal-initial" x="100" y="100" text-anchor="middle" dominant-baseline="central">{_esc(initial.upper())}</text>'
        '</svg></div>'
    )


#: Average glyph width as a share of the font size, to size the wordmark
#: before the script measures it.
_GLYPH_EM = {"condensed": 0.47, "serif": 0.5, "grotesk": 0.56, "rounded": 0.58, "humanist": 0.54}


def render_wordmark(spec: SiteSpec, display_class: str) -> str:
    """The business's name across the full width of the footer."""
    name = " ".join(str(spec.business_name or "").split())
    if not name:
        return ""
    em = _GLYPH_EM.get(display_class, 0.56)
    size = max(3.0, min(26.0, 90.0 / (em * len(name))))
    return f'<div class="bs-footer-word" aria-hidden="true" style="--fw:{size:.2f}vw"><span>{_esc(name)}</span></div>'


#: The studio script. Fits the footer wordmark to the page; then, unless
#: the visitor asked for reduced motion: sets the headline rising word by
#: word (the words are put back as plain text when it has finished), hides
#: the blocks that are still below the screen and shows each as it is
#: reached, lets a cover photo drift slower than the page, and tucks the
#: navigation pill away while the visitor scrolls down. Any failure shows
#: everything.
STUDIO_SCRIPT = (
    '<script id="binaapp-studio-js">(function(){var d=document,w=window,root=d.documentElement;'
    'function showAll(){root.classList.remove("bs-m");var l=d.querySelectorAll(".bs-r,.bs-rc");for(var i=0;i<l.length;i++)l[i].classList.remove("bs-r","bs-rc","bs-in")}'
    'try{'
    'function fit(){var b=d.querySelector(".bs-footer-word");if(!b)return;var s=b.firstElementChild;if(!s)return;s.style.fontSize="";'
    'var cs=getComputedStyle(b),room=b.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight),need=s.scrollWidth;'
    'if(room>0&&need>0){s.style.fontSize=Math.min(parseFloat(getComputedStyle(s).fontSize)*room/need,w.innerWidth*.3)+"px"}}'
    'fit();w.addEventListener("resize",fit);if(d.fonts&&d.fonts.ready)d.fonts.ready.then(fit);'
    'if(!("IntersectionObserver" in w)||(w.matchMedia&&w.matchMedia("(prefers-reduced-motion: reduce)").matches))return;'
    'root.classList.add("bs-m");'
    'var h=d.querySelector(".bs-hero .bs-h1");'
    'if(h&&!h.children.length){var full=h.textContent,t=full.trim().split(/\\s+/);h.textContent="";'
    't.forEach(function(x,i){var o=d.createElement("span");o.className="bs-w";var n=d.createElement("span");n.style.setProperty("--i",i);'
    'n.textContent=x;o.appendChild(n);h.appendChild(o);if(i<t.length-1)h.appendChild(d.createTextNode(" "))});'
    'setTimeout(function(){h.textContent=full},t.length*60+1400)}'
    'var vh=w.innerHeight;'
    'var io=new IntersectionObserver(function(es){es.forEach(function(e){if(!e.isIntersecting)return;var el=e.target;io.unobserve(el);'
    'el.classList.add("bs-in");setTimeout(function(){el.classList.remove("bs-r","bs-rc","bs-in");el.style.removeProperty("--d")},2600)})},'
    '{rootMargin:"0px 0px -6% 0px",threshold:.01});'
    'function prep(sel,cls){var last=null,n=0,l=d.querySelectorAll(sel);for(var i=0;i<l.length;i++){var el=l[i],r=el.getBoundingClientRect();'
    'if(!r.height||r.top<vh*.95)continue;n=el.parentNode===last?n+1:0;last=el.parentNode;'
    'el.style.setProperty("--d",(n%4)*80+"ms");el.classList.add(cls);io.observe(el)}}'
    'prep(".bs-head,.bs-about-head,.bs-about-body,.bs-promo-card,.bs-banner,.bmf-cat,.bmf-card,.bs-menu-cta,.bs-soon-list,.bs-quote,'
    '.bs-faq-item,.bs-info-card,.bs-map,.bs-contact .bs-cta-row,.bs-footer-word","bs-r");'
    'prep(".bs-about-photo,.bs-gal-item","bs-rc");'
    'function whole(){if(w.innerHeight>=root.scrollHeight-4)showAll()}'
    'w.addEventListener("resize",whole);w.addEventListener("beforeprint",showAll);whole();'
    'var img=d.querySelector(".bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-hero-media img"),dr=d.querySelector(".bs-drawer"),last=0,q=0;'
    'w.addEventListener("scroll",function(){if(q)return;q=1;requestAnimationFrame(function(){q=0;var y=w.scrollY;'
    'if(img&&y<w.innerHeight*1.3)img.style.transform="translate3d(0,"+(y*.16).toFixed(1)+"px,0) scale(1.1)";'
    'if(y>last+6&&y>w.innerHeight*.6&&!(dr&&dr.open))root.classList.add("bs-nav-off");'
    'else if(y<last-6||y<120)root.classList.remove("bs-nav-off");last=y})},{passive:true});'
    '}catch(err){showAll()}})();</script>'
)
