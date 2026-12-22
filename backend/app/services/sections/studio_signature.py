"""Six studio looks built round one device each (see ``studio.py``).

    dial     a watch face: round photographs inside a ring of minute marks
    plate    a museum catalogue: mounted photographs, headings in the margin
    cinema   a film: letterboxed picture, perforated strip, credits
    atlas    a map: contour lines, a dotted route from stop to stop
    pulse    a timeline: ruler, playhead, dot field, a turning ring
    window   an old desktop: every section is a window with a title bar

Only stylesheets and type tokens live here. They follow the rules
``studio.py`` sets for every look: nothing is written that the merchant
did not say (the devices carry numbers, never words), nothing is hidden
by the stylesheet alone, and everything that moves stops under
``prefers-reduced-motion``.
"""

from __future__ import annotations

from typing import Dict, Tuple

#: The base sheet gives the hero's button a soft glow (these looks are
#: flat), and ends the offer and notice cards right on the next section's
#: edge (these looks draw a line, a stop or a ruler there).
_COMMON = '.bs-hero[data-hero="split"] .bs-btn-wa,.bs-hero.bs-hero-solid .bs-btn-wa{box-shadow:none}\n' \
    '.bs-promo:has(+ .bs-section),.bs-banners:has(+ .bs-section){padding-bottom:2.5rem}\n'

SIGNATURE_LOOKS = ("dial", "plate", "cinema", "atlas", "pulse", "window")

SIGNATURE_VARIANT_TOKENS: Dict[str, Dict[str, str]] = {
    "dial": {"radius": "1rem", "radius_lg": "1.25rem", "btn_radius": "999px", "card_border": "1px solid var(--line)"},
    "plate": {"radius": "0", "radius_lg": "0", "btn_radius": "0", "card_border": "1px solid var(--line-strong)"},
    "cinema": {"radius": "0", "radius_lg": "0", "btn_radius": "2px", "card_border": "1px solid var(--line-strong)"},
    "atlas": {"radius": ".5rem", "radius_lg": ".75rem", "btn_radius": "999px", "card_border": "1px solid var(--line-strong)"},
    "pulse": {"radius": ".875rem", "radius_lg": "1.25rem", "btn_radius": ".7rem", "card_border": "1px solid var(--line)"},
    "window": {"radius": ".5rem", "radius_lg": ".625rem", "btn_radius": ".4rem", "card_border": "2px solid var(--text-color)"},
}

#: look -> display class -> (h1, h2, tracking, line height, case, share of
#: h1 a long headline is set at). ``wide`` is for the faces far wider than
#: a grotesk; ``""`` is everything not listed.
_TYPE: Dict[str, Dict[str, Tuple[str, str, str, str, str, str]]] = {
    "dial": {
        "condensed": ("clamp(2.5rem,.8rem + 5.6vw,5.5rem)", "clamp(1.9rem,1rem + 3.4vw,3.6rem)", ".03em", "1.02", "uppercase", ".74"),
        "serif": ("clamp(2.4rem,1rem + 4.4vw,5rem)", "clamp(1.8rem,1.1rem + 2.6vw,3.2rem)", "-0.015em", "1.06", "none", ".8"),
        "wide": ("clamp(1.8rem,.9rem + 3.1vw,3.6rem)", "clamp(1.4rem,1rem + 1.7vw,2.4rem)", "-0.01em", "1.14", "none", ".82"),
        "": ("clamp(2.2rem,1rem + 4vw,4.6rem)", "clamp(1.7rem,1.1rem + 2.3vw,2.9rem)", "-0.03em", "1.06", "none", ".8"),
    },
    "plate": {
        "condensed": ("clamp(2.3rem,.9rem + 4.6vw,4.8rem)", "clamp(1.6rem,1.2rem + 1.3vw,2.4rem)", ".005em", "1.04", "uppercase", ".78"),
        "wide": ("clamp(1.7rem,.9rem + 2.7vw,3.2rem)", "clamp(1.2rem,1rem + .5vw,1.5rem)", "-0.01em", "1.16", "none", ".84"),
        "": ("clamp(2.1rem,1rem + 3.7vw,4.25rem)", "clamp(1.55rem,1.2rem + 1vw,2.05rem)", "-0.015em", "1.08", "none", ".82"),
    },
    "cinema": {
        "condensed": ("clamp(2.7rem,.6rem + 8.4vw,7.75rem)", "clamp(2rem,1rem + 4.2vw,4.25rem)", ".03em", "1", "uppercase", ".62"),
        "serif": ("clamp(2.4rem,.9rem + 5.4vw,5.6rem)", "clamp(1.9rem,1.1rem + 3vw,3.4rem)", "-0.01em", "1.05", "none", ".76"),
        "wide": ("clamp(1.8rem,.7rem + 4vw,4.2rem)", "clamp(1.4rem,1rem + 2vw,2.6rem)", ".01em", "1.12", "uppercase", ".76"),
        "": ("clamp(2.1rem,.8rem + 5vw,5rem)", "clamp(1.7rem,1rem + 2.7vw,3.1rem)", "0", "1.05", "uppercase", ".74"),
    },
    "atlas": {
        "condensed": ("clamp(2.9rem,.6rem + 9vw,8rem)", "clamp(2.1rem,1rem + 4.4vw,4.4rem)", "-0.005em", "1", "uppercase", ".62"),
        "wide": ("clamp(1.9rem,.8rem + 4.2vw,4.3rem)", "clamp(1.5rem,1rem + 2.1vw,2.7rem)", "-0.02em", "1.1", "none", ".76"),
        "": ("clamp(2.4rem,.9rem + 5.8vw,5.75rem)", "clamp(1.9rem,1.1rem + 3vw,3.4rem)", "-0.03em", "1.02", "none", ".74"),
    },
    "pulse": {
        "condensed": ("clamp(2.9rem,.6rem + 9.4vw,8.5rem)", "clamp(2.2rem,1rem + 4.6vw,4.5rem)", "-0.01em", "1", "uppercase", ".62"),
        "wide": ("clamp(1.95rem,.8rem + 4.6vw,4.6rem)", "clamp(1.5rem,1rem + 2.3vw,2.8rem)", "-0.03em", "1.08", "none", ".76"),
        "": ("clamp(2.4rem,.8rem + 6.4vw,6.4rem)", "clamp(1.9rem,1rem + 3.4vw,3.6rem)", "-0.045em", "1", "none", ".72"),
    },
    "window": {
        "condensed": ("clamp(2.5rem,.8rem + 6vw,5.75rem)", "clamp(1.9rem,1rem + 3.2vw,3.4rem)", "0", "1.02", "uppercase", ".7"),
        "wide": ("clamp(1.7rem,.8rem + 3.3vw,3.5rem)", "clamp(1.35rem,1rem + 1.5vw,2.2rem)", "-0.02em", "1.14", "none", ".8"),
        "": ("clamp(2.1rem,.9rem + 4.6vw,4.75rem)", "clamp(1.6rem,1.1rem + 2vw,2.7rem)", "-0.03em", "1.05", "none", ".76"),
    },
}


def signature_type(variant: str, display_class: str, wide: bool) -> Tuple[str, str, str, str, str, str]:
    table = _TYPE[variant]
    return table.get("wide" if wide else display_class) or table[""]


# ---------------------------------------------------------------------------
# dial
# ---------------------------------------------------------------------------

#: A ring of minute marks with a longer mark every five: two conic layers
#: under a mask that keeps only the rim.
_RING = (
    "border-radius:50%;background:repeating-conic-gradient(from -.7deg,var(--accent-fill) 0 1.4deg,transparent 1.4deg 30deg),"
    "repeating-conic-gradient(from -.25deg,var(--text-muted) 0 .5deg,transparent .5deg 6deg);"
    "-webkit-mask-image:radial-gradient(closest-side,transparent 94.5%,#000 95%);mask-image:radial-gradient(closest-side,transparent 94.5%,#000 95%)"
)

DIAL_CSS = """
/* dial: round photographs inside a ring of minute marks */
__COMMON__.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-size:.88rem;font-weight:500;letter-spacing:.02em}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-size:.92rem;font-weight:600;letter-spacing:.02em}
.bs-btn-primary,.bs-btn-wa{padding:.8rem 1.6rem}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-kicker{font-family:var(--font-body)}
.bs-kicker::before{width:.55rem;height:.55rem;background:none;border:1px solid currentColor}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{background:none}
.bs-hero:not([data-hero]):not(.bs-hero-solid){min-height:min(94svh,56rem)}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(3rem,7vw,6.5rem);padding-top:clamp(2.5rem,6vw,5rem);padding-bottom:clamp(4rem,8vw,6.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(36rem,86%);margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:1/1;max-height:none;border-radius:50%}
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;inset:-7.5%;width:auto;height:auto;__RING__}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:2;inset:-4%;border-radius:50%;pointer-events:none;background:radial-gradient(circle,var(--accent-fill) 0 .34rem,transparent .38rem) 50% 0/.8rem .8rem no-repeat;transform:rotate(48deg)}
.bs-hero[data-hero="split"] .bs-ai-label,.bs-about-photo .bs-ai-label{top:auto;right:auto;left:50%;bottom:9%;transform:translateX(-50%);white-space:nowrap}
.bs-hero.bs-hero-solid::before{top:calc(50% - min(21rem,48vw));right:max(-14rem,-34vw);width:min(42rem,96vw);height:min(42rem,96vw);background-size:auto;__RING__}
.bs-hero-card{background:var(--bg-color);border-radius:var(--radius-lg)}
@media (min-width:900px){
.bs-hero.bs-hero-solid::before{right:max(-3rem,calc(50% - 46rem))}
}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-figure::after{animation:bs-hand 60s linear infinite}
}
@keyframes bs-hand{from{transform:rotate(48deg)}to{transform:rotate(408deg)}}
/* the section number is a small subdial, its mark at twelve */
.bs-head::before,.bs-about-head::before{display:flex;align-items:center;justify-content:center;width:3.4rem;height:3.4rem;margin:0 auto 1.4rem;border:1px solid var(--line-strong);border-radius:50%;background:linear-gradient(var(--accent-fill),var(--accent-fill)) 50% 0/2px .5rem no-repeat;font-family:var(--font-heading);font-weight:var(--hw);font-size:1rem;letter-spacing:0;color:var(--text-color)}
.bs-about-head::before{margin-left:0}
.bs-contact .bs-head::before{border-color:var(--band-line);color:var(--band-fg)}
.bs-about-photo{width:100%;max-width:30rem;margin:0 auto}
.bs-about-photo img{aspect-ratio:1/1;border-radius:50%}
.bs-about-body p:first-child{font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(1.35rem,1.1rem + 1.1vw,1.95rem);line-height:1.35;letter-spacing:var(--track)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{background:transparent}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price{font-family:var(--font-heading);font-weight:var(--hw)}
#menu .binaapp-menu-block .bmf-price{font-size:1.25rem}
.bs-marquee{padding:1.05rem 0;border-color:var(--line)}
.bs-marquee span{font-family:var(--font-body);font-weight:500;font-size:.86rem;line-height:1.4;letter-spacing:.06em;text-transform:none}
.bs-marquee i{width:.7rem;height:.7rem;background:none;border:1px solid var(--accent-fill)}
.bs-marquee-track{gap:2rem;padding-right:2rem;--marquee-s:70s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .86)}
""".replace("__RING__", _RING)

# ---------------------------------------------------------------------------
# plate
# ---------------------------------------------------------------------------

#: Four photo corners, as an old album holds a print.
_CORNERS = (
    "background:linear-gradient(135deg,var(--text-color) 50%,transparent 51%) 0 0/1.15rem 1.15rem no-repeat,"
    "linear-gradient(225deg,var(--text-color) 50%,transparent 51%) 100% 0/1.15rem 1.15rem no-repeat,"
    "linear-gradient(45deg,var(--text-color) 50%,transparent 51%) 0 100%/1.15rem 1.15rem no-repeat,"
    "linear-gradient(315deg,var(--text-color) 50%,transparent 51%) 100% 100%/1.15rem 1.15rem no-repeat"
)

PLATE_CSS = """
/* plate: mounted photographs, headings in the margin */
__COMMON__.bs-nav{border-bottom:1px solid var(--line-strong)}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-size:.88rem;font-weight:500}
@media (hover:hover){.bs-nav-links a:hover{background:transparent;text-decoration:underline;text-underline-offset:.35em}}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-size:.92rem;font-weight:600}
.bs-btn-primary,.bs-btn-wa{padding:.75rem 1.35rem}
__ARROW_RULE__.bs-kicker{font-family:var(--font-label);font-weight:500;font-size:.78rem;letter-spacing:.02em;text-transform:none}
.bs-kicker::before{width:1.75rem;height:1px;border-radius:0}
.bs-hero.bs-hero-solid{background:var(--bg-color)}
.bs-hero.bs-hero-solid::before{display:none}
.bs-hero-card{padding:0;background:transparent;border:0;border-top:1px solid var(--text-color);border-radius:0}
.bs-hero-card-title{margin:1rem 0 0;font-family:var(--font-label);font-weight:500;letter-spacing:.02em;text-transform:none}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:5/4;border-radius:0}
.bs-hero[data-hero="split"] .bs-hero-figure,.bs-about-photo{padding:clamp(.8rem,1.6vw,1.35rem);background:var(--surface-color);border:1px solid var(--line-strong)}
.bs-hero[data-hero="split"] .bs-hero-figure::after,.bs-about-photo::after{content:"";position:absolute;z-index:2;inset:clamp(.45rem,1.1vw,.95rem);pointer-events:none;__CORNERS__}
.bs-about-photo img{aspect-ratio:4/5}
@media (min-width:900px){
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:38rem}
}
.bs-section{border-top:1px solid var(--line-strong)}
.bs-section.bs-alt{background:var(--bg-color)}
.bs-head::before,.bs-about-head::before{content:"Fig. " counter(bs-sec);margin-bottom:.8rem;font-size:.8rem;letter-spacing:0;color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
@media (min-width:1100px){
.bs-section:not(.bs-about):not(.bs-contact) > .bs-wrap{display:grid;grid-template-columns:minmax(0,15.5rem) minmax(0,1fr);column-gap:clamp(2.5rem,5vw,5rem);align-items:start}
.bs-section:not(.bs-about):not(.bs-contact) > .bs-wrap > *{grid-column:2;min-width:0}
.bs-section:not(.bs-about):not(.bs-contact) > .bs-wrap > .bs-head{display:block;grid-column:1;grid-row:1 / span 6;position:sticky;top:6.5rem;margin:0}
.bs-section:not(.bs-about):not(.bs-contact) .bs-head .bs-lead{margin-top:1rem;font-size:1rem}
.bs-about .bs-wrap:not(.bs-has-photo) .bs-about-text{grid-template-columns:minmax(0,15.5rem) minmax(0,1fr);column-gap:clamp(2.5rem,5vw,5rem)}
}
/* the story runs down a dated line, one point to a paragraph */
.bs-about-body p{margin:0;padding:0 0 1.5rem 1.75rem;border-left:1px solid var(--line-strong);position:relative;max-width:44rem}
.bs-about-body p:last-of-type{padding-bottom:0}
.bs-about-body p::before{content:"";position:absolute;left:-.3rem;top:.62em;width:.55rem;height:.55rem;border-radius:50%;background:var(--bg-color);border:1px solid var(--text-color)}
.bs-about-body p:first-child::before{background:var(--primary-color);border-color:var(--primary-color)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{padding:.6rem;background:var(--surface-color)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card img{border-bottom:0}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card .bmf-body{padding:1rem .4rem .5rem}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price{font-family:var(--font-label);font-weight:500}
#menu .binaapp-menu-block .bmf-price{font-size:1rem}
.bs-gal-item{padding:.5rem;background:var(--surface-color)}
.bs-gal-item img{inset:.5rem;width:calc(100% - 1rem);height:calc(100% - 1rem)}
.bs-info-card,.bs-quote,.bs-banner,.bs-alt .bs-info-card,.bs-alt .bs-quote{background:transparent;border:0;border-top:1px solid var(--text-color);padding-left:0;padding-right:0}
.bs-info-row strong{font-family:var(--font-label);font-weight:500;letter-spacing:.02em;text-transform:none}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__CORNERS__", _CORNERS)

# ---------------------------------------------------------------------------
# cinema
# ---------------------------------------------------------------------------

#: The two rows of perforations of a strip printed in the page's ink.
_PERFORATED = (
    "background-color:var(--text-color);"
    "background-image:repeating-linear-gradient(90deg,var(--bg-color) 0 .62rem,transparent .62rem 1.4rem),"
    "repeating-linear-gradient(90deg,var(--bg-color) 0 .62rem,transparent .62rem 1.4rem);"
    "background-repeat:repeat-x;background-size:auto .5rem;background-position:.35rem .4rem,.35rem calc(100% - .4rem)"
)

CINEMA_CSS = """
/* cinema: a letterboxed picture, a perforated strip, credits */
__COMMON__.bs-nav{border-bottom:0}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-size:.8rem;font-weight:500;letter-spacing:.1em;text-transform:uppercase}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-size:.84rem;font-weight:600;letter-spacing:.09em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{padding:.8rem 1.5rem}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-kicker{font-family:var(--font-body);letter-spacing:.2em;text-align:center}
.bs-kicker::before{display:none}
.bs-hero-copy{text-align:center}
.bs-hero .bs-h1,.bs-hero .bs-h1.bs-h1-long,.bs-hero.bs-hero-solid .bs-h1{max-width:18ch;margin-left:auto;margin-right:auto}
.bs-hero .bs-h1.bs-h1-long{max-width:26ch}
.bs-sub{margin-left:auto;margin-right:auto}
.bs-hero .bs-cta-row,.bs-hero-note{justify-content:center}
.bs-hero-note{max-width:46rem;margin-left:auto;margin-right:auto;font-family:var(--font-body)}
/* the full picture runs between two black bars */
.bs-hero:not([data-hero]):not(.bs-hero-solid){min-height:min(100svh,60rem);justify-content:center}
.bs-hero:not([data-hero]):not(.bs-hero-solid)::before,.bs-hero:not([data-hero]):not(.bs-hero-solid)::after{content:"";position:absolute;z-index:0;left:0;right:0;height:clamp(1.75rem,7vh,4rem);background:#000}
.bs-hero:not([data-hero]):not(.bs-hero-solid)::before{top:0}
.bs-hero:not([data-hero]):not(.bs-hero-solid)::after{bottom:0}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-wrap{padding-top:clamp(5rem,12vh,8rem);padding-bottom:clamp(6rem,14vh,9rem)}
.bs-hero-scrim{background:linear-gradient(180deg,rgba(0,0,0,.58) 0%,rgba(0,0,0,.64) 50%,rgba(0,0,0,.84) 100%)}
.bs-hero.bs-hero-solid{background:var(--bg-color)}
.bs-hero.bs-hero-solid::before{top:auto;bottom:0;left:0;right:0;width:auto;height:1.3rem;-webkit-mask-image:none;mask-image:none;background:repeating-linear-gradient(90deg,var(--line-strong) 0 .62rem,transparent .62rem 1.4rem) .35rem 0/auto .5rem repeat-x}
.bs-hero.bs-hero-solid .bs-wrap{padding-top:clamp(4rem,9vw,8rem);padding-bottom:clamp(4rem,9vw,8rem)}
.bs-hero.bs-hero-solid .bs-wrap.bs-has-card,.bs-hero[data-hero="split"] .bs-wrap{grid-template-columns:minmax(0,1fr)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(2.25rem,4.5vw,4rem);padding-top:clamp(3rem,7vw,6rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{padding:1.3rem 0;__PERFORATED__}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:16/10;border-radius:0}
@media (min-width:900px){.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:2.39/1;max-height:76vh}}
/* the price card is set as credits: who on the left, how much on the right */
.bs-hero-card{width:100%;max-width:44rem;margin:0 auto;padding:0;background:transparent;border:0}
.bs-hero-card-title{text-align:center;letter-spacing:.2em}
.bs-hero-card li{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:1.5rem;padding:.55rem 0;border:0}
.bs-hero-card-name{text-align:right;font-size:1rem}
.bs-hero-card-price{text-align:left}
.bs-name-long + .bs-hero-card-price{margin-left:0}
.bs-hero-card-more{display:flex;justify-content:center}
/* the section number sits in a film leader */
.bs-section.bs-alt{background:var(--bg-color)}
.bs-section + .bs-section:not(.bs-contact){border-top:1px solid var(--line)}
.bs-head::before,.bs-about-head::before{display:flex;align-items:center;justify-content:center;width:4.25rem;height:4.25rem;margin:0 auto 1.4rem;border:1px solid var(--text-muted);border-radius:50%;--ld:var(--bg-color);--ll:var(--text-muted);background:radial-gradient(circle,var(--ld) 0 1.15rem,transparent 1.2rem),linear-gradient(var(--ll),var(--ll)) 50% 0/1px 100% no-repeat,linear-gradient(var(--ll),var(--ll)) 0 50%/100% 1px no-repeat;font-family:var(--font-heading);font-weight:var(--hw);content:counter(bs-sec);font-size:1.35rem;letter-spacing:0;color:var(--text-color)}
.bs-about-head::before{margin-left:0}
.bs-contact .bs-head::before{border-color:var(--band-line);--ld:var(--band-bg);--ll:var(--band-line);color:var(--band-fg)}
.bs-about-photo{padding:1.15rem 0;__PERFORATED__}
.bs-about-photo img{aspect-ratio:4/3}
.bs-about-body p:first-child{font-size:clamp(1.3rem,1.05rem + 1.2vw,1.9rem);line-height:1.4}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{background:transparent;border:0}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card img{aspect-ratio:16/9;border-bottom:0}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card .bmf-body{padding:1rem 0 1.25rem}
/* where and when, set as credits */
.bs-info-card,.bs-alt .bs-info-card{background:transparent;border:0;padding:0}
.bs-info-row{border:0;padding:.7rem 0}
.bs-info-row svg{display:none}
.bs-info-row > div{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,3fr);gap:1.5rem;width:100%;align-items:baseline}
.bs-info-row strong{margin:0;text-align:right;font-weight:500}
.bs-marquee{padding:1.55rem 0;border:0;color:var(--bg-color);__PERFORATED__}
.bs-marquee span{font-size:clamp(1.35rem,1rem + 1.7vw,2.5rem);line-height:1.15}
.bs-marquee i{width:1px;height:2.2rem;border-radius:0;background:currentColor}
.bs-marquee-track{--marquee-s:48s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .82)}
""".replace("__PERFORATED__", _PERFORATED)

# ---------------------------------------------------------------------------
# atlas
# ---------------------------------------------------------------------------

#: Contour lines round a summit: nine nested loops, drawn for this look and
#: used as a mask so they take whatever line colour the palette has.
_CONTOUR_PATH = (
    "M480 300C481 306 471 316 464 321C457 325 445 326 436 326C428 326 419 326 412 323C404 320 396 316 392 310C389 304 387 296 390 289C3"
    "92 283 399 274 407 271C415 269 429 271 436 274C444 276 446 282 453 286C460 290 478 294 480 300zM531 302C534 314 510 335 495 344C48"
    "0 353 458 354 440 355C422 356 404 355 389 350C374 344 358 334 350 322C342 311 338 293 343 280C348 267 364 248 380 243C396 238 424 "
    "245 440 249C456 254 460 264 475 273C490 281 527 290 531 302zM583 304C587 322 548 352 525 366C502 379 470 382 443 384C417 386 389 3"
    "85 366 377C343 369 319 353 307 335C296 317 288 290 296 270C303 250 329 223 354 215C378 208 419 219 443 226C467 234 476 245 499 258"
    "C522 271 578 286 583 304zM636 306C641 330 585 369 553 387C522 405 482 411 447 414C412 417 373 416 343 405C312 394 281 372 265 347C"
    "249 323 237 286 247 260C257 233 295 198 328 188C361 179 413 196 446 205C478 214 493 226 525 242C557 259 631 282 636 306zM689 308C6"
    "94 338 620 384 580 407C540 429 494 439 451 443C407 448 357 447 319 433C281 419 243 390 223 360C202 329 184 282 197 249C210 217 261"
    " 173 303 162C344 151 406 173 448 184C490 194 512 205 553 226C593 246 685 278 689 308zM742 310C746 346 653 399 605 426C557 453 506 "
    "468 455 473C403 479 342 477 296 460C250 444 205 409 180 372C155 335 130 278 146 239C163 200 228 150 278 138C329 125 400 152 450 16"
    "4C501 175 534 183 582 208C631 232 739 274 742 310zM795 312C797 355 685 412 629 444C573 476 518 497 458 504C399 511 326 508 272 488"
    "C219 468 167 428 137 385C107 341 75 273 94 228C114 183 196 128 255 114C315 100 393 132 453 144C512 156 557 160 614 188C671 216 793"
    " 269 795 312zM846 314C847 363 715 425 651 462C587 499 530 527 463 536C396 545 310 539 249 516C187 493 128 448 94 398C59 348 18 267"
    " 42 217C65 166 164 108 233 92C302 77 386 112 455 124C524 137 583 136 648 168C714 199 846 265 846 314zM897 316C895 372 744 437 673 "
    "479C601 521 541 557 467 568C392 578 295 570 226 544C156 517 89 467 49 411C10 354 -39 262 -12 205C16 149 134 89 213 72C291 55 379 9"
    "2 457 104C536 116 611 110 685 146C758 181 898 260 897 316z"
)
_CONTOURS = (
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 860 620'%3E%3Cpath fill='none' stroke='%23000' "
    "stroke-width='1.6' d='" + _CONTOUR_PATH + "'/%3E%3C/svg%3E\")"
)
_CONTOUR_FILL = (
    "background:var(--ct,var(--line-strong));-webkit-mask:" + _CONTOURS + " center/cover no-repeat;mask:" + _CONTOURS + " center/cover no-repeat"
)
#: The chequered edge of a printed map, on the four sides of a frame.
_NEATLINE = (
    "background:repeating-linear-gradient(90deg,var(--text-color) 0 1.75rem,transparent 1.75rem 3.5rem) 0 0/100% .34rem no-repeat,"
    "repeating-linear-gradient(90deg,transparent 0 1.75rem,var(--text-color) 1.75rem 3.5rem) 0 100%/100% .34rem no-repeat,"
    "repeating-linear-gradient(180deg,var(--text-color) 0 1.75rem,transparent 1.75rem 3.5rem) 0 0/.34rem 100% no-repeat,"
    "repeating-linear-gradient(180deg,transparent 0 1.75rem,var(--text-color) 1.75rem 3.5rem) 100% 0/.34rem 100% no-repeat;"
    "outline:1px solid var(--text-color);outline-offset:-1px"
)

ATLAS_CSS = """
/* atlas: contour lines, a dotted route from stop to stop */
__COMMON__.bs-kicker::before{width:.7rem;height:.7rem;border-radius:50% 50% 50% 0;transform:rotate(-45deg)}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--tint)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;top:-14rem;right:-22rem;left:auto;bottom:auto;width:54rem;height:auto;aspect-ratio:860/620;__CONTOUR_FILL__}
.bs-hero[data-hero="split"] .bs-hero-figure,.bs-about-photo{padding:.7rem;background-color:var(--bg-color);__NEATLINE__}
.bs-hero[data-hero="split"] .bs-hero-media,.bs-about-photo img{border-radius:0}
.bs-about-photo img{aspect-ratio:4/5}
/* each section is a stop on the route */
.bs-section,.bs-section.bs-alt{position:relative;background:var(--bg-color)}
.bs-section{border-top:2px dotted var(--text-muted)}
.bs-section::before{content:counter(bs-sec);position:absolute;z-index:1;top:-1.45rem;left:max(var(--gutter),calc(50% - 44rem + var(--gutter)));display:flex;align-items:center;justify-content:center;width:2.8rem;height:2.8rem;border:.3rem solid var(--bg-color);border-radius:50%;background:var(--primary-color);color:var(--on-primary);font-family:var(--font-label);font-weight:500;font-size:.88rem;line-height:1}
/* right under the band of words the stop sits inside its section, clear of the words */
.bs-marquee + .bs-section::before{top:1rem}
.bs-head::before,.bs-about-head::before,.bs-contact .bs-head::before{content:none;display:none}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1vw,1.75rem);line-height:1.45}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price{font-family:var(--font-label);font-weight:500}
.bs-info-row strong,.bs-hero-card-title{font-family:var(--font-label);font-weight:500}
.bs-marquee{padding:1rem 0;border:0;background:var(--accent-fill);color:var(--on-accent-fill)}
.bs-marquee span{font-size:clamp(1.3rem,1rem + 1.4vw,2.1rem);line-height:1.2}
.bs-marquee i{width:clamp(2.5rem,5vw,4.5rem);height:0;border-radius:0;background:none;border-top:3px dotted currentColor}
.bs-marquee-track{--marquee-s:46s}
.bs-section.bs-contact{isolation:isolate;overflow:visible;border-top-color:transparent;background:var(--band-bg)}
.bs-contact::before{border-color:var(--bg-color)}
.bs-contact::after{content:"";position:absolute;z-index:-1;inset:0;--ct:var(--band-line);opacity:.35;__CONTOUR_FILL__}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .84)}
""".replace("__CONTOUR_FILL__", _CONTOUR_FILL).replace("__NEATLINE__", _NEATLINE)

# ---------------------------------------------------------------------------
# pulse
# ---------------------------------------------------------------------------

PULSE_CSS = """
/* pulse: a ruler, a playhead, a dot field, a turning ring */
__COMMON__.bs-nav .bs-wrap{border-radius:1rem}
@media (max-width:639px){.bs-nav .bs-wrap{border-radius:1rem}}
.bs-drawer summary{border-radius:.7rem}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-size:.9rem;font-weight:500}
.bs-btn-primary,.bs-btn-wa{padding:.75rem 1.3rem}
__ARROW_RULE__.bs-kicker::before{width:1.35rem;height:.7rem;border-radius:0;background:linear-gradient(currentColor,currentColor) 0 100%/.24rem 40% no-repeat,linear-gradient(currentColor,currentColor) 33% 100%/.24rem 100% no-repeat,linear-gradient(currentColor,currentColor) 67% 100%/.24rem 65% no-repeat,linear-gradient(currentColor,currentColor) 100% 100%/.24rem 30% no-repeat}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{background-color:transparent}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-2;inset:0;width:auto;height:auto;background:radial-gradient(var(--line-strong) 1.4px,transparent 1.7px) 0 0/1.4rem 1.4rem;-webkit-mask-image:radial-gradient(60rem 40rem at 88% 18%,#000 0%,transparent 78%);mask-image:radial-gradient(60rem 40rem at 88% 18%,#000 0%,transparent 78%)}
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:-1;top:max(-11rem,-40vw);right:max(-10rem,-36vw);width:min(28rem,88vw);aspect-ratio:1/1;border-radius:50%;background:conic-gradient(from 210deg,transparent 0 6%,var(--accent-fill) 6% 40%,transparent 40% 44%,var(--primary-color) 44% 71%,transparent 71% 75%,var(--line-strong) 75% 100%);-webkit-mask-image:radial-gradient(closest-side,transparent 95.6%,#000 96%);mask-image:radial-gradient(closest-side,transparent 95.6%,#000 96%)}
@media (prefers-reduced-motion:no-preference){
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{animation:bs-spin 36s linear infinite}
.bs-marquee i{animation:bs-beat 1.1s steps(4,end) infinite alternate}
}
@keyframes bs-beat{from{background-size:.28rem 35%,.28rem 100%,.28rem 55%,.28rem 80%}to{background-size:.28rem 90%,.28rem 40%,.28rem 100%,.28rem 30%}}
/* each section opens on a ruler; the playhead moves on with every section, and follows the scroll where the browser can */
.bs-section,.bs-section.bs-alt{position:relative;overflow:clip;background:var(--bg-color)}
.bs-section:not(.bs-contact)::before{content:"";position:absolute;left:0;right:0;top:0;height:1rem;border-top:1px solid var(--line-strong);background:repeating-linear-gradient(90deg,var(--text-muted) 0 1px,transparent 1px 5rem) 0 0/100% .95rem no-repeat,repeating-linear-gradient(90deg,var(--line-strong) 0 1px,transparent 1px 1rem) 0 0/100% .5rem no-repeat}
.bs-section:not(.bs-contact)::after{content:"";position:absolute;top:0;left:calc(var(--ph,8) * 1%);width:.95rem;height:1.35rem;background:var(--primary-color);clip-path:polygon(0 0,100% 0,100% 60%,50% 100%,0 60%)}
.bs-section:nth-of-type(3){--ph:22}.bs-section:nth-of-type(4){--ph:36}.bs-section:nth-of-type(5){--ph:50}.bs-section:nth-of-type(6){--ph:64}.bs-section:nth-of-type(n+7){--ph:78}
@supports (animation-timeline:view()){@media (prefers-reduced-motion:no-preference){
.bs-section:not(.bs-contact)::after{animation:bs-play linear both;animation-timeline:view()}
}}
@keyframes bs-play{from{left:2%}to{left:96%}}
.bs-head::before,.bs-about-head::before{color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-about-body p:first-child{font-size:clamp(1.3rem,1.05rem + 1.3vw,2rem);line-height:1.38;letter-spacing:-.01em}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price{font-family:var(--font-label);font-weight:500}
.bs-info-row strong,.bs-hero-card-title{font-family:var(--font-label);font-weight:500}
.bs-marquee{border:0;padding:clamp(1.1rem,2.4vw,2rem) 0}
.bs-marquee span{font-size:clamp(2rem,1rem + 4.2vw,4.75rem)}
.bs-marquee i{width:clamp(1.9rem,3.6vw,3rem);height:clamp(1.3rem,2.8vw,2.4rem);border-radius:0;background:linear-gradient(var(--accent-fill),var(--accent-fill)) 0 100%/.28rem 35% no-repeat,linear-gradient(var(--accent-fill),var(--accent-fill)) 33% 100%/.28rem 100% no-repeat,linear-gradient(var(--accent-fill),var(--accent-fill)) 67% 100%/.28rem 55% no-repeat,linear-gradient(var(--accent-fill),var(--accent-fill)) 100% 100%/.28rem 80% no-repeat}
.bs-section.bs-contact{margin:0 var(--gutter);background:var(--band-bg);border-radius:var(--radius-lg)}
.bs-contact + .bs-footer,.bs-contact ~ .bs-footer{margin-top:var(--gutter)}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .8)}
"""

# ---------------------------------------------------------------------------
# window
# ---------------------------------------------------------------------------

#: The controls on a title bar: a line, a box, and a filled square.
_CONTROLS = (
    "background-image:linear-gradient(currentColor,currentColor),linear-gradient(currentColor,currentColor),"
    "linear-gradient(var(--bar),var(--bar)),linear-gradient(currentColor,currentColor);"
    "background-size:.8rem 2px,.8rem .8rem,calc(.8rem - 4px) calc(.8rem - 4px),.8rem .8rem;"
    "background-position:right 3.6rem top calc(50% + .3rem),right .9rem center,right calc(2.25rem + 2px) center,right 2.25rem center;"
    "background-repeat:no-repeat"
)

WINDOW_CSS = """
/* window: every section is a window with a title bar */
__WINDOW_COMMON__body{--wg:clamp(.75rem,2vw,1.5rem);--tb:2.5rem;--wb:2px solid var(--text-color)}
.bs-nav{background:var(--bg-color);border-bottom:var(--wb);-webkit-backdrop-filter:none;backdrop-filter:none}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-family:var(--font-label);font-size:.84rem;font-weight:500}
@media (hover:hover){.bs-nav-links a:hover{background:var(--text-color);color:var(--bg-color)}}
.bs-drawer summary{border:var(--wb)}
.bs-btn{border:var(--wb);font-weight:700}
.bs-btn-primary,.bs-btn-wa{padding:.75rem 1.35rem;border-color:var(--text-color);box-shadow:3px 3px 0 var(--text-color)}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-btn-ghost{background:var(--bg-color);border-color:var(--text-color)}
.bs-hero .bs-btn-wa{border-color:#fff;box-shadow:none}
.bs-hero .bs-btn-ghost.bs-on-dark{border-color:#fff;background:rgba(0,0,0,.4)}
.bs-hero[data-hero="split"] .bs-btn-wa,.bs-hero.bs-hero-solid .bs-btn-wa{border-color:var(--text-color);box-shadow:3px 3px 0 var(--text-color)}
.bs-hero.bs-hero-solid .bs-btn-ghost.bs-on-dark,.bs-hero[data-hero="split"] .bs-btn-ghost.bs-on-dark{border-color:var(--text-color);background:var(--bg-color)}
.bs-nav .bs-btn{box-shadow:none}
.bs-contact .bs-btn-wa,.bs-contact .bs-chat-open,.bs-contact .bs-btn-ghost{border-color:var(--band-fg);box-shadow:none}
.bs-contact .bs-btn-ghost{background:transparent}
.bs-promo .bs-btn-wa{border-color:var(--promo-fg);box-shadow:none}
.bs-btn:active{transform:translate(3px,3px);box-shadow:none}
.bs-kicker{padding:.35rem .7rem;border:var(--wb);border-radius:var(--btn-radius);background:var(--bg-color);letter-spacing:.02em;text-transform:none}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker{background:rgba(0,0,0,.5);border-color:#fff}
.bs-hero[data-hero="split"] .bs-kicker,.bs-hero.bs-hero-solid .bs-kicker{color:var(--text-color)}
.bs-kicker::before{border-radius:0;background:var(--accent-fill)}
/* the desktop behind the windows */
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"],.bs-section:not(.bs-contact),.bs-section.bs-alt:not(.bs-contact){background:radial-gradient(var(--line-strong) 1px,transparent 1.3px) 0 0/1rem 1rem var(--tint)}
.bs-hero.bs-hero-solid::before{display:none}
.bs-hero.bs-hero-solid .bs-hero-copy,.bs-hero[data-hero="split"] .bs-hero-copy,.bs-hero[data-hero="split"] .bs-hero-figure,.bs-hero-card,.bs-section:not(.bs-contact) > .bs-wrap{position:relative;padding-top:calc(var(--tb) + clamp(1.5rem,3.5vw,3rem));background:var(--bg-color);border:var(--wb);border-radius:var(--radius-lg);box-shadow:.4rem .4rem 0 var(--text-color)}
.bs-hero.bs-hero-solid .bs-hero-copy,.bs-hero[data-hero="split"] .bs-hero-copy{padding-left:clamp(1.15rem,3vw,2.75rem);padding-right:clamp(1.15rem,3vw,2.75rem);padding-bottom:clamp(1.5rem,3.5vw,3rem)}
.bs-hero.bs-hero-solid .bs-hero-copy::before,.bs-hero[data-hero="split"] .bs-hero-copy::before,.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero-card::before,.bs-section:not(.bs-contact) > .bs-wrap::before{content:"";display:flex;align-items:center;position:absolute;z-index:0;left:0;right:0;top:0;bottom:auto;width:auto;height:var(--tb);padding:0 1rem;--bar:var(--primary-color);background-color:var(--bar);color:var(--on-primary);border-bottom:var(--wb);border-radius:calc(var(--radius-lg) - 2px) calc(var(--radius-lg) - 2px) 0 0;font-family:var(--font-label);font-weight:500;font-size:.84rem;line-height:1;__CONTROLS__}
.bs-section:not(.bs-contact) > .bs-wrap::before{content:counter(bs-sec,decimal-leading-zero)}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero-card::before{--bar:var(--promo-bg);color:var(--promo-fg)}
.bs-hero[data-hero="split"] .bs-hero-figure{padding-top:var(--tb)}
.bs-hero[data-hero="split"] .bs-hero-media{border-radius:0 0 calc(var(--radius-lg) - 2px) calc(var(--radius-lg) - 2px)}
.bs-hero-card{padding-top:calc(var(--tb) + 1.1rem)}
.bs-hero-card-title{font-family:var(--font-label);font-weight:500;letter-spacing:.02em;text-transform:none}
.bs-hero[data-hero="split"] .bs-wrap,.bs-hero.bs-hero-solid .bs-wrap{gap:clamp(1.5rem,3vw,2.25rem);padding-top:clamp(1.5rem,4vw,3.5rem);padding-bottom:clamp(2rem,4vw,3.5rem)}
@media (min-width:900px){
.bs-hero[data-hero="split"] .bs-wrap{grid-template-columns:minmax(0,1.2fr) minmax(0,.8fr)}
/* the picture window lies half over the first one, a step lower */
.bs-hero[data-hero="split"] .bs-hero-figure{margin-left:-3.5rem;margin-top:5rem;z-index:2}
.bs-hero[data-hero="split"] .bs-hero-copy{padding-right:5rem}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:34rem}
}
.bs-section:not(.bs-contact){padding:var(--wg) 0}
.bs-section:not(.bs-contact) > .bs-wrap{width:auto;max-width:calc(88rem - 2 * var(--gutter));margin:0 calc(var(--wg) + .4rem) 0 var(--wg);padding-left:clamp(1rem,3.5vw,3.5rem);padding-right:clamp(1rem,3.5vw,3.5rem);padding-bottom:clamp(2rem,5vw,4.5rem)}
@media (min-width:1400px){.bs-section:not(.bs-contact) > .bs-wrap{margin-left:auto;margin-right:auto}}
.bs-head::before,.bs-about-head::before{content:none;display:none}
.bs-contact{margin-top:var(--wg);border-top:var(--wb)}
.bs-cats a,.bs-soon-list li{border-width:2px;border-color:var(--text-color)}
@media (max-width:879px){.bs-cats{margin-left:-1rem;margin-right:-1rem;padding-left:1rem;padding-right:1rem}}
.bs-strip{border-top:var(--wb);border-bottom:var(--wb)}
.bs-info-card,.bs-quote,.bs-banner,.bs-alt .bs-info-card,.bs-alt .bs-quote{background:var(--surface-color)}
.bs-promo-card,.bs-gal-item,.bs-about-photo img{border:var(--wb)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card img{border-bottom:var(--wb)}
#menu .binaapp-menu-block .bmf-cat .bmf-rule{height:2px;background:var(--text-color)}
#menu .binaapp-menu-block .bmf-list .bmf-card,#menu .binaapp-menu-block .bmf-list .bmf-card.bmf-signature{border:0;border-bottom:2px dotted var(--text-muted)}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price,.bs-info-row strong{font-family:var(--font-label);font-weight:500}
.bs-info-row strong{letter-spacing:.02em;text-transform:none}
.bs-faq-list{border-top:var(--wb)}
.bs-faq-item{border-bottom:var(--wb)}
.bs-marquee{padding:.65rem 0;background:var(--accent-fill);color:var(--on-accent-fill);border-top:var(--wb);border-bottom:var(--wb)}
.bs-marquee span{font-family:var(--font-label);font-weight:500;font-size:.92rem;line-height:1.4;letter-spacing:0;text-transform:none}
.bs-marquee i{width:.6rem;height:.6rem;border-radius:0;background:currentColor}
.bs-marquee-track{gap:1.5rem;padding-right:1.5rem;--marquee-s:44s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__CONTROLS__", _CONTROLS).replace("__WINDOW_COMMON__", _COMMON)

DIAL_CSS, PLATE_CSS, CINEMA_CSS, ATLAS_CSS, PULSE_CSS = (
    css.replace("__COMMON__", _COMMON) for css in (DIAL_CSS, PLATE_CSS, CINEMA_CSS, ATLAS_CSS, PULSE_CSS)
)
