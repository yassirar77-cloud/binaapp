"""Twenty studio looks drawn in depth (see ``studio.py``).

The older looks are flat sheets. These give the page a third dimension
with what a stylesheet can do: perspective, layers that sit at different
distances and slide past each other as the pointer moves, tiles and slabs
with a thickness, a picture that turns to face the reader as the page is
scrolled. Each is an original drawn in the manner of one kind of
immersive site; none carries another brand's name, mark, artwork or
exact palette.

    orbit    a small round world, a tilted orbit, a moon going round
    frost    ice: cut corners, a frosted pane floating over the picture
    fluid    the picture in a slow-moving blob, outlines at other depths
    expand   the picture lies back and rises as the page is scrolled
    iso      the picture as the top tile of a stack seen from above
    stage    the picture turning on a round podium under a light
    hud      a cut-cornered frame, scan lines, brackets floating in front
    relic    stepped battlements, fluted columns, carved capitals
    cosmos   three layers of stars at three distances, a planet's edge
    dune     the picture as a sun going down behind layered ridges
    saga     a pointed arch inside deeper arches, mist along the ground
    thread   a swatch of cloth, stitched, one thread running down the page
    aura     the picture afloat over a turning glow, rings of sound
    gloss    a capsule under glass, glossy beads at three depths
    beam     a floor grid running to the horizon, beams of light
    wall     the picture framed and hung on a wall that turns, a floor under it
    echo     letters and a picture with a side that swings with the pointer
    prism    a card that tilts in the hand, a sheen sliding across it
    slab     the picture as the face of a standing slab with a side
    tier     the picture on a flight of steps that shift as the eye moves

They follow the rules ``studio.py`` sets for every look: nothing is
written that the merchant did not say (the devices carry numbers, never
words), colours come from the page's palette, nothing is hidden by the
stylesheet alone, and everything that moves stops under
``prefers-reduced-motion``. Depth is an enhancement too: a page whose
script never runs shows the same composition standing still.
"""

from __future__ import annotations

from typing import Dict, Tuple

DEPTH_LOOKS = (
    "orbit", "frost", "fluid", "expand", "iso",
    "stage", "hud", "relic", "cosmos", "dune",
    "saga", "thread", "aura", "gloss", "beam",
    "wall", "echo", "prism", "slab", "tier",
)

_PILL = {"radius": "1.25rem", "radius_lg": "1.75rem", "btn_radius": "999px", "card_border": "1px solid var(--line)"}
_SHARP = {"radius": "0", "radius_lg": "0", "btn_radius": "0", "card_border": "1px solid var(--line-strong)"}

DEPTH_VARIANT_TOKENS: Dict[str, Dict[str, str]] = {
    "orbit": dict(_PILL),
    "frost": dict(_SHARP),
    "fluid": {**_PILL, "radius": "1.5rem", "radius_lg": "2rem"},
    "expand": dict(_PILL),
    "iso": {"radius": ".75rem", "radius_lg": "1rem", "btn_radius": ".7rem", "card_border": "2px solid var(--text-color)"},
    "stage": {**_PILL, "radius": "1rem", "radius_lg": "1.25rem"},
    "hud": {**_SHARP, "card_border": "1px solid var(--line)"},
    "relic": dict(_SHARP),
    "cosmos": {**_PILL, "radius": "1rem", "radius_lg": "1.25rem"},
    "dune": {**_PILL, "radius": "1.25rem", "radius_lg": "1.5rem"},
    "saga": {**_SHARP, "btn_radius": "2px"},
    "thread": {"radius": ".5rem", "radius_lg": ".75rem", "btn_radius": ".5rem", "card_border": "1px solid var(--line)"},
    "aura": {**_PILL, "radius": "1.25rem", "radius_lg": "1.5rem"},
    "gloss": {**_PILL, "radius": "1.5rem", "radius_lg": "2rem"},
    "beam": {"radius": "2px", "radius_lg": "2px", "btn_radius": "2px", "card_border": "1px solid var(--line-strong)"},
    "wall": {**_SHARP, "card_border": "1px solid var(--line)"},
    "echo": {"radius": ".5rem", "radius_lg": ".75rem", "btn_radius": ".5rem", "card_border": "2px solid var(--text-color)"},
    "prism": {**_PILL, "radius": "1.25rem", "radius_lg": "1.5rem", "card_border": "1px solid var(--line-strong)"},
    "slab": dict(_SHARP),
    "tier": dict(_SHARP),
}

_CENTRED = ("stage", "relic", "saga", "tier")
_BOLD = ("fluid", "expand", "iso", "hud", "cosmos", "saga", "aura", "beam", "echo", "prism", "slab", "tier")
DEPTH_ALIGN = {look: "center" if look in _CENTRED else "left" for look in DEPTH_LOOKS}
DEPTH_TONE = {look: "bold" if look in _BOLD else "quiet" for look in DEPTH_LOOKS}

#: Looks whose section numbers and meta rows are set in the label face.
DEPTH_LABEL_LOOKS = ("frost", "hud", "cosmos", "beam", "slab")
#: Looks with the floating navigation pill, and looks whose hero puts the
#: headline first and the photograph wide beneath it.
DEPTH_PILL_LOOKS = ("orbit", "frost", "fluid", "expand", "iso", "cosmos", "dune", "aura", "gloss", "echo", "prism")
DEPTH_STACKED_LOOKS = ("frost", "expand", "hud", "cosmos", "beam", "echo")
#: Looks that end their buttons in a text arrow (the glyph).
DEPTH_TEXT_ARROW = {"frost": "\\2192", "hud": "\\00BB", "beam": "\\2192", "slab": "\\2197"}
#: How many characters half a band needs to be wider than a wide screen.
#: A look that is not listed has no band.
DEPTH_BAND_MIN_CHARS = {
    "orbit": 120, "frost": 200, "fluid": 56, "expand": 52, "iso": 80,
    "stage": 200, "hud": 210, "relic": 200, "cosmos": 200, "dune": 120,
    "saga": 190, "thread": 190, "aura": 60, "gloss": 110, "beam": 210,
    "echo": 52, "prism": 56, "tier": 190,
}

# ---------------------------------------------------------------------------
# Type
# ---------------------------------------------------------------------------

#: (h1, h2, tracking, line height, case, share of h1 a long headline is
#: set at), per display class. ``wide`` is for the faces far wider than a
#: grotesk; ``""`` is everything not listed.
_SIDE = {  # the headline shares the first screen with the picture
    "condensed": ("clamp(2.5rem,.8rem + 6vw,5.75rem)", "clamp(1.9rem,1rem + 3.2vw,3.4rem)", "0", "1.02", "uppercase", ".7"),
    "serif": ("clamp(2.3rem,1rem + 4.4vw,4.9rem)", "clamp(1.8rem,1.1rem + 2.6vw,3.2rem)", "-0.015em", "1.06", "none", ".8"),
    "wide": ("clamp(1.7rem,.8rem + 3.3vw,3.5rem)", "clamp(1.35rem,1rem + 1.5vw,2.2rem)", "-0.02em", "1.14", "none", ".8"),
    "": ("clamp(2.1rem,.9rem + 4.6vw,4.75rem)", "clamp(1.6rem,1.1rem + 2vw,2.7rem)", "-0.03em", "1.05", "none", ".76"),
}
_STACK = {  # the headline has the full width
    "condensed": ("clamp(2.9rem,.6rem + 9vw,8rem)", "clamp(2.1rem,1rem + 4.4vw,4.4rem)", "-0.005em", "1", "uppercase", ".62"),
    "serif": ("clamp(2.4rem,.9rem + 5.4vw,5.6rem)", "clamp(1.9rem,1.1rem + 3vw,3.4rem)", "-0.015em", "1.05", "none", ".76"),
    "wide": ("clamp(1.9rem,.8rem + 4.2vw,4.3rem)", "clamp(1.5rem,1rem + 2.1vw,2.7rem)", "-0.02em", "1.1", "none", ".76"),
    "": ("clamp(2.4rem,.9rem + 5.8vw,5.75rem)", "clamp(1.9rem,1.1rem + 3vw,3.4rem)", "-0.03em", "1.02", "none", ".74"),
}
_POSTER = {  # the headline is the first screen
    "condensed": ("clamp(2.9rem,.6rem + 9.4vw,8.5rem)", "clamp(2.2rem,1rem + 4.6vw,4.5rem)", "-0.01em", "1", "uppercase", ".62"),
    "serif": ("clamp(2.5rem,.9rem + 5.8vw,6rem)", "clamp(1.9rem,1.1rem + 3.2vw,3.6rem)", "-0.02em", "1.04", "none", ".74"),
    "wide": ("clamp(1.95rem,.8rem + 4.6vw,4.6rem)", "clamp(1.5rem,1rem + 2.3vw,2.8rem)", "-0.03em", "1.08", "none", ".76"),
    "": ("clamp(2.4rem,.8rem + 6.4vw,6.4rem)", "clamp(1.9rem,1rem + 3.4vw,3.6rem)", "-0.045em", "1", "none", ".72"),
}
_CAPS = {  # tracked capitals, carved rather than shouted
    "condensed": ("clamp(2.4rem,.8rem + 5.6vw,5.5rem)", "clamp(1.9rem,1rem + 3.2vw,3.4rem)", ".04em", "1.04", "uppercase", ".72"),
    "wide": ("clamp(1.5rem,.8rem + 2.6vw,3rem)", "clamp(1.25rem,.95rem + 1.3vw,2rem)", ".02em", "1.16", "uppercase", ".8"),
    "": ("clamp(1.9rem,.9rem + 3.6vw,4.1rem)", "clamp(1.5rem,1rem + 2vw,2.7rem)", ".05em", "1.12", "uppercase", ".76"),
}

_TYPE: Dict[str, Dict[str, Tuple[str, str, str, str, str, str]]] = {
    "orbit": _SIDE, "frost": _STACK, "fluid": _SIDE, "expand": _POSTER, "iso": _SIDE,
    "stage": _SIDE, "hud": _STACK, "relic": _CAPS, "cosmos": _STACK, "dune": _SIDE,
    "saga": _CAPS, "thread": _SIDE, "aura": _SIDE, "gloss": _SIDE, "beam": _STACK,
    "wall": _SIDE, "echo": _POSTER, "prism": _SIDE, "slab": _SIDE, "tier": _CAPS,
}


def depth_type(variant: str, display_class: str, wide: bool) -> Tuple[str, str, str, str, str, str]:
    table = _TYPE[variant]
    return table.get("wide" if wide else display_class) or table[""]


# ---------------------------------------------------------------------------
# Shared
# ---------------------------------------------------------------------------

#: The base sheet gives the hero's button a soft glow and ends the offer
#: and notice cards right on the next section's edge. ``--mx`` and ``--my``
#: are where the pointer is (-1 to 1 across the screen) and ``--sy`` how
#: far the first screen has been scrolled (0 to 1): the script sets them
#: on the hero, and at rest they are 0.
_KIT = (
    '.bs-hero[data-hero="split"] .bs-btn-wa,.bs-hero.bs-hero-solid .bs-btn-wa{box-shadow:none}\n'
    ".bs-promo:has(+ .bs-section),.bs-banners:has(+ .bs-section){padding-bottom:2.5rem}\n"
    ".bs-hero{--mx:0;--my:0;--sy:0}\n"
    '.bs-hero[data-hero="split"]{overflow:clip}\n'
)

#: Cut corners, top right and bottom left.
_CUT = "polygon(0 0,calc(100% - var(--cut)) 0,100% var(--cut),100% 100%,var(--cut) 100%,0 calc(100% - var(--cut)))"
#: A cube seen from a corner: six sides, three faces.
_HEX = "polygon(50% 0,100% 25%,100% 75%,50% 100%,0 75%,0 25%)"
#: The thickness of a tile lying flat and turned a quarter: a stack of hard
#: edges along the direction that reads as straight down.
_TILE_EDGE = ",".join(f"-{n}px {n}px 0 var(--edge)" for n in range(1, 13))

# ---------------------------------------------------------------------------
# orbit
# ---------------------------------------------------------------------------

#: The orbit: a ring and the moon on it, drawn in one box that is then
#: flattened and leaned over. The moon is drawn tall so that flattening
#: makes it round.
_ORBIT = (
    "background:radial-gradient(ellipse .5rem 1.6rem at calc(50% + 44% * cos(var(--bs-a))) calc(50% + 44% * sin(var(--bs-a))),"
    "var(--accent-fill) 0 92%,transparent 100%),"
    "radial-gradient(closest-side,transparent calc(88% - 1.5px),var(--ring) calc(88% - 1px) calc(88% + 1px),transparent calc(88% + 1.5px))"
)

ORBIT_CSS = """
/* orbit: a small round world, a tilted orbit, a moon going round */
@property --bs-a{syntax:"<angle>";inherits:false;initial-value:60deg}
.bs-kicker::before{width:.55rem;height:.55rem;border-radius:50%;background:var(--accent-fill);outline:1px solid currentColor;outline-offset:.2rem}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{background:currentColor}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;--ring:var(--text-muted);background:radial-gradient(var(--line-strong) 1px,transparent 1.5px) 0 0/5.5rem 5.5rem,radial-gradient(var(--line-strong) 1.3px,transparent 1.8px) 2.2rem 3.1rem/7.5rem 7.5rem,linear-gradient(180deg,var(--tint) 0%,var(--bg-color) 100%)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(4.5rem,9vw,7rem);padding-bottom:clamp(5.5rem,10vw,8rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(29rem,72%);margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:1/1;max-height:none;border-radius:50%;border:0;transform:translate3d(calc(var(--mx) * -10px),calc(var(--my) * -8px),0)}
.bs-hero[data-hero="split"] .bs-hero-media::after{content:"";position:absolute;inset:0;border-radius:50%;pointer-events:none;background:radial-gradient(circle at 30% 24%,rgba(255,255,255,.3) 0,transparent 42%),radial-gradient(circle at 74% 80%,transparent 44%,rgba(0,0,0,.5) 100%)}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";display:block;position:absolute;inset:-21%;width:auto;height:auto;border-radius:0;pointer-events:none;__ORBIT__;transform:rotate(-16deg) scaleY(calc(.3 + var(--my) * .06))}
.bs-hero[data-hero="split"] .bs-hero-figure::before{z-index:0}
.bs-hero[data-hero="split"] .bs-hero-figure::after{z-index:2;clip-path:inset(50% 0 0 0)}
.bs-hero[data-hero="split"] .bs-ai-label,.bs-about-photo .bs-ai-label{top:auto;right:auto;left:50%;bottom:9%;transform:translateX(-50%);white-space:nowrap;z-index:3}
/* without a photograph the world is drawn in the page's own colours */
.bs-hero.bs-hero-solid::before{top:auto;bottom:-9rem;right:-7rem;width:19rem;height:19rem;border-radius:50%;-webkit-mask-image:none;mask-image:none;background:radial-gradient(circle at 30% 24%,var(--bg-color) 0,transparent 46%),radial-gradient(circle at 74% 80%,transparent 40%,var(--line-strong) 100%),var(--tint-2);background-size:auto}
.bs-hero.bs-hero-solid::after{content:"";position:absolute;z-index:-1;bottom:-13.5rem;right:-11.5rem;width:28rem;height:28rem;pointer-events:none;__ORBIT__;transform:rotate(-16deg) scaleY(.3)}
@media (min-width:900px){
.bs-hero.bs-hero-solid::before{bottom:auto;top:calc(50% - 11rem);right:max(2rem,calc(50% - 40rem));width:22rem;height:22rem}
.bs-hero.bs-hero-solid::after{bottom:auto;top:calc(50% - 16.5rem);right:max(-3.5rem,calc(50% - 45.5rem));width:33rem;height:33rem}
.bs-hero.bs-hero-solid:has(.bs-has-card)::before,.bs-hero.bs-hero-solid:has(.bs-has-card)::after{display:none}
}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero[data-hero="split"] .bs-hero-figure::after,.bs-hero.bs-hero-solid::after{animation:bs-orbit 22s linear infinite}
}
@keyframes bs-orbit{to{--bs-a:420deg}}
/* the section number is a small world with its own orbit */
.bs-head::before,.bs-about-head::before{display:flex;align-items:center;justify-content:center;width:2.4rem;height:2.4rem;margin:.4rem 0 1.7rem .4rem;border-radius:50%;background:var(--primary-color);color:var(--on-primary);outline:1px solid var(--line-strong);outline-offset:.4rem;font-family:var(--font-body);font-weight:700;font-size:.88rem;letter-spacing:0;content:counter(bs-sec)}
.bs-contact .bs-head::before{margin-left:auto;margin-right:auto;background:var(--band-fg);color:var(--band-bg);outline-color:var(--band-line)}
.bs-about-photo{width:100%;max-width:28rem;margin:0 auto}
.bs-about-photo img{aspect-ratio:1/1;border-radius:50%}
.bs-about-photo::after{content:"";position:absolute;z-index:0;inset:-5%;border-radius:50%;border:1px dashed var(--text-muted);pointer-events:none}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1vw,1.8rem);line-height:1.42}
.bs-marquee{padding:1.1rem 0;border-color:var(--line)}
.bs-marquee span{font-size:clamp(1.3rem,1rem + 1.4vw,2.1rem);line-height:1.2}
.bs-marquee i{width:.7rem;height:.7rem;background:var(--accent-fill);outline:1px solid var(--text-muted);outline-offset:.25rem}
.bs-marquee-track{gap:2.25rem;padding-right:2.25rem;--marquee-s:52s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__ORBIT__", _ORBIT)

# ---------------------------------------------------------------------------
# frost
# ---------------------------------------------------------------------------

FROST_CSS = """
/* frost: cut corners, a frosted pane floating over the picture, cold light */
body{--cut:1rem}
.bs-nav .bs-wrap{border-radius:.5rem}
@media (max-width:639px){.bs-nav .bs-wrap{border-radius:.5rem}}
.bs-drawer summary{border-radius:.3rem}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-family:var(--font-label);font-size:.78rem;font-weight:500;letter-spacing:.06em;text-transform:uppercase}
.bs-nav-links a{border-radius:.3rem}
.bs-btn{border-width:1px;font-family:var(--font-label);font-size:.84rem;font-weight:500;letter-spacing:.05em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{--cut:.7rem;padding:.8rem 1.5rem;border:0;clip-path:__CUT__}
.bs-btn-primary:focus-visible,.bs-btn-wa:focus-visible{clip-path:none;outline:2px solid currentColor;outline-offset:2px}
.bs-nav .bs-btn{padding:.5rem 1.2rem}
__ARROW_RULE__.bs-kicker::before{width:.55rem;height:.55rem;border-radius:0;transform:rotate(45deg)}
/* the sheet of ice behind the first screen: two cracks and a cold wash, fine dust coming down */
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:linear-gradient(118deg,transparent 0 61.92%,var(--line-strong) 62% 62.1%,transparent 62.18%),linear-gradient(64deg,transparent 0 73.92%,var(--line) 74% 74.1%,transparent 74.18%),linear-gradient(152deg,var(--tint-2) 0%,var(--bg-color) 44%,var(--tint) 100%)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;inset:0;width:auto;height:auto;pointer-events:none;-webkit-mask-image:linear-gradient(180deg,#000 0%,transparent 88%);mask-image:linear-gradient(180deg,#000 0%,transparent 88%);background:radial-gradient(var(--line-strong) 1.2px,transparent 1.7px) 0 0/9rem 9rem,radial-gradient(var(--text-muted) 1.1px,transparent 1.6px) 3rem 5rem/13rem 13rem}
@media (prefers-reduced-motion:no-preference){
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{animation:bs-dust 26s linear infinite}
}
@keyframes bs-dust{to{background-position:0 9rem,3rem 18rem}}
/* the picture is a block of ice: a second block behind it, a frosted pane in front */
.bs-hero[data-hero="split"] .bs-hero-figure{perspective:1400px}
.bs-hero[data-hero="split"] .bs-hero-media{--cut:clamp(1.5rem,4vw,3rem);border:0;border-radius:0;clip-path:__CUT__;transform:rotateX(calc(var(--my) * -3deg)) rotateY(calc(var(--mx) * 4deg))}
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;inset:clamp(1rem,2.6vw,2.25rem) calc(-1 * clamp(.6rem,1.4vw,1.25rem)) calc(-1 * clamp(1rem,2.6vw,2.25rem)) clamp(1rem,2.6vw,2.25rem);width:auto;height:auto;--cut:clamp(1.5rem,4vw,3rem);border-radius:0;background:var(--accent-fill);clip-path:__CUT__;transform:translateZ(-30px) rotateX(calc(var(--my) * -3deg)) rotateY(calc(var(--mx) * 4deg))}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:2;left:calc(-1 * clamp(.5rem,1.2vw,1rem));bottom:calc(-1 * clamp(.5rem,1.2vw,1rem));width:min(42%,22rem);height:44%;--cut:clamp(.9rem,2vw,1.5rem);pointer-events:none;background:linear-gradient(135deg,rgba(255,255,255,.42),rgba(255,255,255,.14));box-shadow:inset 0 0 0 1px rgba(255,255,255,.55);-webkit-backdrop-filter:blur(12px) saturate(1.3);backdrop-filter:blur(12px) saturate(1.3);clip-path:__CUT__;transform:translateZ(70px) rotateX(calc(var(--my) * -3deg)) rotateY(calc(var(--mx) * 4deg))}
.bs-hero[data-hero="split"] .bs-ai-label{z-index:3}
.bs-hero.bs-hero-solid .bs-btn-ghost.bs-on-dark,.bs-hero[data-hero="split"] .bs-btn-ghost.bs-on-dark{background:var(--bg-color)}
.bs-hero-card{--cut:1.1rem;padding:.4rem 1.5rem 1.2rem;background:var(--bg-color);border:0;clip-path:__CUT__}
.bs-hero.bs-hero-solid .bs-wrap.bs-has-card{grid-template-columns:minmax(0,1fr)}
.bs-hero-card-title{font-family:var(--font-label);font-weight:500;letter-spacing:.08em}
.bs-head::before,.bs-about-head::before{display:flex;align-items:center;width:max-content;padding-right:3.7rem;color:var(--primary-color);background:linear-gradient(var(--line-strong),var(--line-strong)) right center/3rem 1px no-repeat}
.bs-contact .bs-head::before{margin-left:auto;margin-right:auto;padding-left:3.7rem;color:var(--band-fg);background:linear-gradient(var(--band-line),var(--band-line)) right center/3rem 1px no-repeat,linear-gradient(var(--band-line),var(--band-line)) left center/3rem 1px no-repeat}
.bs-info-card,.bs-quote,.bs-banner,.bs-promo-card,#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{border:0;clip-path:__CUT__}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card,.bs-info-card,.bs-quote,.bs-banner{background:var(--surface-color)}
.bs-alt .bs-info-card,.bs-alt .bs-quote,.bs-alt #menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card,#menu.bs-alt .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{background:var(--bg-color)}
.bs-section:not(.bs-alt):not(.bs-contact) .bs-info-card,.bs-section:not(.bs-alt):not(.bs-contact) .bs-quote,#menu:not(.bs-alt) .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card,.bs-banner{background:var(--tint)}
.bs-about-photo img{--cut:clamp(1.25rem,3vw,2.25rem);border:0;border-radius:0;clip-path:__CUT__}
.bs-gal-item{clip-path:__CUT__}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price,.bs-info-row strong{font-family:var(--font-label);font-weight:500}
.bs-marquee{padding:.9rem 0;background:var(--tint);border-color:var(--line)}
.bs-marquee span{font-family:var(--font-label);font-weight:500;font-size:.84rem;line-height:1.4;letter-spacing:.12em;text-transform:uppercase}
.bs-marquee i{width:.45rem;height:.45rem;border-radius:0;transform:rotate(45deg);background:var(--primary-color)}
.bs-marquee-track{gap:1.75rem;padding-right:1.75rem;--marquee-s:64s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .84)}
""".replace("__CUT__", _CUT)

# ---------------------------------------------------------------------------
# fluid
# ---------------------------------------------------------------------------

_BLOB_A = "58% 42% 39% 61%/47% 56% 44% 53%"
_BLOB_B = "41% 59% 62% 38%/55% 43% 57% 45%"
_BLOB_C = "52% 48% 44% 56%/42% 58% 42% 58%"

FLUID_CSS = """
/* fluid: the picture in a slow-moving blob, a filled one behind and an outline in front */
.bs-kicker::before{width:1rem;height:.72rem;border-radius:60% 40% 55% 45%/55% 45% 60% 40%}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(3.5rem,7vw,6rem);padding-bottom:clamp(4.5rem,8vw,6.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(33rem,84%);margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:1/1;max-height:none;border:0;border-radius:__BLOB_A__;transform:translate3d(calc(var(--mx) * -8px),calc(var(--my) * -6px),0)}
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;inset:-8% -6% -5% -10%;width:auto;height:auto;background:var(--accent-fill);border-radius:__BLOB_B__;transform:translate3d(calc(var(--mx) * 18px),calc(var(--my) * 14px),0) rotate(8deg)}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:2;inset:-5%;pointer-events:none;border:2px solid var(--text-color);border-radius:__BLOB_C__;transform:translate3d(calc(var(--mx) * -26px),calc(var(--my) * -20px),0) rotate(-6deg)}
.bs-hero[data-hero="split"] .bs-ai-label,.bs-about-photo .bs-ai-label{top:auto;right:auto;left:50%;bottom:10%;transform:translateX(-50%);white-space:nowrap;z-index:3}
.bs-hero.bs-hero-solid::before{top:auto;bottom:-8rem;right:-7rem;width:20rem;height:19rem;-webkit-mask-image:none;mask-image:none;background:none;border:2px solid var(--line-strong);border-radius:__BLOB_B__}
@media (min-width:900px){
.bs-hero.bs-hero-solid::before{bottom:auto;top:calc(50% - 13rem);right:max(1rem,calc(50% - 41rem));width:27rem;height:26rem;border:0;background:var(--accent-fill)}
.bs-hero.bs-hero-solid::after{content:"";position:absolute;z-index:-1;top:calc(50% - 14rem);right:max(0rem,calc(50% - 42rem));width:28rem;height:27rem;pointer-events:none;border:2px solid var(--text-color);border-radius:__BLOB_C__;transform:translate3d(calc(var(--mx) * -22px),calc(var(--my) * -16px),0) rotate(-6deg)}
.bs-hero.bs-hero-solid:has(.bs-has-card)::before,.bs-hero.bs-hero-solid:has(.bs-has-card)::after{display:none}
}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-media{animation:bs-blob-a 16s ease-in-out infinite alternate}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero.bs-hero-solid::before{animation:bs-blob-b 21s ease-in-out infinite alternate}
.bs-hero[data-hero="split"] .bs-hero-figure::after,.bs-hero.bs-hero-solid::after{animation:bs-blob-c 13s ease-in-out infinite alternate}
}
@keyframes bs-blob-a{to{border-radius:42% 58% 60% 40%/58% 42% 56% 44%}}
@keyframes bs-blob-b{to{border-radius:60% 40% 42% 58%/44% 58% 42% 56%}}
@keyframes bs-blob-c{to{border-radius:44% 56% 58% 42%/56% 44% 58% 44%}}
.bs-head::before,.bs-about-head::before{display:inline-flex;align-items:center;justify-content:center;width:max-content;min-width:3rem;height:2.5rem;padding:0 .85rem;border-radius:58% 42% 45% 55%/52% 56% 44% 48%;background:var(--primary-color);color:var(--on-primary);font-family:var(--font-body);font-weight:700;font-size:.9rem;letter-spacing:0}
.bs-contact .bs-head::before{background:var(--band-fg);color:var(--band-bg)}
.bs-about-photo{width:100%;max-width:30rem;margin:0 auto}
.bs-about-photo img{aspect-ratio:1/1;border:0;border-radius:__BLOB_B__}
.bs-about-photo::after{content:"";position:absolute;z-index:2;inset:-4%;pointer-events:none;border:2px solid var(--text-color);border-radius:__BLOB_A__;transform:rotate(5deg)}
.bs-about-body p:first-child{font-size:clamp(1.3rem,1.05rem + 1.2vw,1.95rem);line-height:1.38}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.25rem;letter-spacing:0}
.bs-marquee{background:var(--accent-fill);color:var(--on-accent-fill);border:0}
.bs-marquee span{font-size:clamp(1.9rem,1rem + 3.6vw,4.25rem)}
.bs-marquee i{width:clamp(1.3rem,2.6vw,2.2rem);height:clamp(1rem,2vw,1.7rem);border-radius:60% 40% 55% 45%/55% 45% 60% 40%;background:currentColor}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__BLOB_A__", _BLOB_A).replace("__BLOB_B__", _BLOB_B).replace("__BLOB_C__", _BLOB_C)

# ---------------------------------------------------------------------------
# expand
# ---------------------------------------------------------------------------

_PLUS = (
    "linear-gradient(var(--pc),var(--pc)) 50% 0/var(--pw) 100% no-repeat,linear-gradient(var(--pc),var(--pc)) 0 50%/100% var(--pw) no-repeat"
)

EXPAND_CSS = """
/* expand: the picture lies back and rises to meet the reader as the page is scrolled */
.bs-nav .bs-wrap{border-radius:1.25rem}
@media (max-width:639px){.bs-nav .bs-wrap{border-radius:1.25rem}}
.bs-drawer summary{border-radius:.9rem}
.bs-kicker::before{width:.7rem;height:.7rem;border-radius:0;--pc:currentColor;--pw:2px;background:__PLUS__}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{background:__PLUS__}
.bs-head::before,.bs-about-head::before{content:"+\\00a0\\00a0" counter(bs-sec,decimal-leading-zero);color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{background:var(--bg-color)}
.bs-hero.bs-hero-solid::before{display:none}
/* a cover photograph is a panel with a margin, never the full bleed */
.bs-hero:not([data-hero]):not(.bs-hero-solid){margin:.6rem;border-radius:clamp(1.25rem,3vw,2.25rem);min-height:min(calc(100svh - 1.2rem),60rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{perspective:1500px;perspective-origin:50% 0%}
.bs-hero[data-hero="split"] .bs-hero-media{border:0;border-radius:clamp(1.25rem,3vw,2.5rem);transform-origin:50% 100%}
html.bs-d .bs-hero[data-hero="split"] .bs-hero-media{transform:rotateX(calc((1 - var(--sy)) * 24deg)) scale(calc(.84 + var(--sy) * .16));will-change:transform}
.bs-hero-card{padding:0;background:transparent;border:0;border-top:1px solid var(--line-strong);border-radius:0}
.bs-section.bs-alt{background:var(--bg-color)}
.bs-section.bs-alt > .bs-wrap{max-width:calc(88rem - 2 * var(--gutter));padding-top:clamp(2rem,5vw,4.5rem);padding-bottom:clamp(2rem,5vw,4.5rem);background:var(--surface-color);border-radius:clamp(1.25rem,3vw,2.25rem)}
@media (max-width:639px){.bs-section.bs-alt > .bs-wrap{margin:0 .6rem;width:auto;padding:2.25rem 1.1rem}}
.bs-alt .bs-cats{background:var(--surface-color)}
.bs-alt .bs-info-card,.bs-alt .bs-quote,.bs-alt #menu .binaapp-menu-block .bmf-card,#menu.bs-alt .binaapp-menu-block .bmf-card{background:var(--bg-color)}
.bs-about-photo img{border:0;border-radius:clamp(1.25rem,3vw,2.25rem)}
.bs-about-body p:first-child{font-size:clamp(1.3rem,1.05rem + 1.3vw,2rem);line-height:1.38;letter-spacing:-.01em}
/* a card leans back a little under the pointer */
@media (hover:hover) and (prefers-reduced-motion:no-preference){
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{transition:transform .5s cubic-bezier(.2,.7,.2,1)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover{transform:perspective(900px) rotateX(5deg) translate3d(0,-6px,0)}
}
.bs-marquee{border:0;padding:clamp(1rem,2.4vw,2rem) 0}
.bs-marquee span{font-size:clamp(2rem,1rem + 4.4vw,5rem)}
.bs-marquee i{width:clamp(1.1rem,2.2vw,1.9rem);height:clamp(1.1rem,2.2vw,1.9rem);border-radius:0;--pc:var(--accent-fill);--pw:3px;background:__PLUS__}
.bs-section.bs-contact{margin:0 var(--gutter);border-radius:clamp(1.25rem,3vw,2.25rem)}
.bs-contact ~ .bs-footer{margin-top:var(--gutter)}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .8)}
""".replace("__PLUS__", _PLUS)

# ---------------------------------------------------------------------------
# iso
# ---------------------------------------------------------------------------

_CUBE = "conic-gradient(from -60deg at 50% 50%,var(--c1) 0 120deg,var(--c2) 120deg 240deg,var(--c3) 240deg 360deg)"

ISO_CSS = """
/* iso: the picture as the top tile of a stack, seen from above and to one side */
body{--edge:var(--text-color)}
.bs-drawer summary{border:2px solid var(--text-color)}
.bs-btn{border:2px solid var(--text-color);font-weight:700}
.bs-btn-primary,.bs-btn-wa{padding:.7rem 1.4rem;border-color:var(--text-color);box-shadow:0 .3rem 0 var(--text-color)}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-btn-ghost{background:var(--bg-color);border-color:var(--text-color)}
.bs-hero .bs-btn-wa{border-color:#fff;box-shadow:none}
.bs-hero .bs-btn-ghost.bs-on-dark{border-color:#fff;background:rgba(0,0,0,.4)}
.bs-hero[data-hero="split"] .bs-btn-wa,.bs-hero.bs-hero-solid .bs-btn-wa{border-color:var(--text-color);box-shadow:0 .3rem 0 var(--text-color)}
.bs-hero.bs-hero-solid .bs-btn-ghost.bs-on-dark,.bs-hero[data-hero="split"] .bs-btn-ghost.bs-on-dark{border-color:var(--text-color);background:var(--bg-color)}
.bs-nav .bs-btn{box-shadow:none}
.bs-contact .bs-btn-wa,.bs-contact .bs-chat-open,.bs-contact .bs-btn-ghost{border-color:var(--band-fg);box-shadow:none}
.bs-contact .bs-btn-ghost{background:transparent}
.bs-promo .bs-btn-wa{border-color:var(--promo-fg);box-shadow:none}
.bs-btn-primary:active,.bs-btn-wa:active{transform:translateY(.3rem);box-shadow:none}
.bs-kicker::before{width:.8rem;height:.92rem;border-radius:0;clip-path:__HEX__;--c1:var(--accent-fill);--c2:var(--text-color);--c3:var(--primary-color);background:__CUBE__}
/* the floor: a grid of sixty-degree lines, fading towards the words */
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:linear-gradient(180deg,var(--tint) 0%,var(--bg-color) 100%)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;inset:0;width:auto;height:auto;pointer-events:none;background:repeating-linear-gradient(30deg,var(--line-strong) 0 1px,transparent 1px 3.25rem),repeating-linear-gradient(150deg,var(--line-strong) 0 1px,transparent 1px 3.25rem);-webkit-mask-image:linear-gradient(290deg,#000 0%,transparent 62%);mask-image:linear-gradient(290deg,#000 0%,transparent 62%)}
.bs-hero[data-hero="split"] .bs-wrap{gap:0}
.bs-hero[data-hero="split"] .bs-hero-figure{width:min(21rem,58vw);aspect-ratio:1/1;margin:clamp(4.5rem,15vw,6.5rem) auto clamp(3.5rem,11vw,5rem);transform-style:preserve-3d;transform:rotateX(55deg) rotateZ(calc(-45deg + var(--mx) * 6deg))}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:1/1;max-height:none;width:100%;border:2px solid var(--text-color);border-radius:1.1rem;box-shadow:__TILE_EDGE__;transform:translateZ(6.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";display:block;position:absolute;inset:0;width:auto;height:auto;border:2px solid var(--text-color);border-radius:1.1rem;box-shadow:__TILE_EDGE__}
.bs-hero[data-hero="split"] .bs-hero-figure::before{background:var(--primary-color);transform:translateZ(0)}
.bs-hero[data-hero="split"] .bs-hero-figure::after{background:var(--accent-fill);transform:translateZ(3.25rem)}
.bs-hero[data-hero="split"] .bs-ai-label{top:auto;right:auto;left:.6rem;bottom:.6rem;font-size:.95rem}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-media{animation:bs-tile-a 5s ease-in-out infinite alternate}
.bs-hero[data-hero="split"] .bs-hero-figure::after{animation:bs-tile-b 5s ease-in-out -1.6s infinite alternate}
}
@keyframes bs-tile-a{to{transform:translateZ(8rem)}}
@keyframes bs-tile-b{to{transform:translateZ(4rem)}}
.bs-hero-card{border:2px solid var(--text-color);box-shadow:0 .4rem 0 var(--text-color);background:var(--bg-color)}
/* the section mark is a cube seen from a corner */
.bs-head::before,.bs-about-head::before{content:"";width:2.1rem;height:2.42rem;margin-bottom:1.2rem;clip-path:__HEX__;--c1:var(--accent-fill);--c2:var(--text-color);--c3:var(--primary-color);background:__CUBE__}
.bs-contact .bs-head::before{margin-left:auto;margin-right:auto;--c1:var(--band-fg);--c2:var(--band-line);--c3:var(--band-muted)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card,.bs-info-card,.bs-quote,.bs-banner,.bs-promo-card{border:2px solid var(--text-color);box-shadow:0 .4rem 0 var(--text-color)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card img{border-bottom:2px solid var(--text-color)}
@media (hover:hover){#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover{box-shadow:0 .4rem 0 var(--text-color)}}
.bs-about-photo img,.bs-gal-item{border:2px solid var(--text-color)}
.bs-about-photo img{box-shadow:0 .5rem 0 var(--text-color)}
.bs-cats a,.bs-soon-list li{border-width:2px;border-color:var(--text-color)}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.25rem;letter-spacing:0}
.bs-marquee{padding:clamp(.7rem,1.6vw,1.1rem) 0;background:var(--primary-color);color:var(--on-primary);border-top:2px solid var(--text-color);border-bottom:2px solid var(--text-color)}
.bs-marquee span{font-size:clamp(1.5rem,1rem + 2.4vw,3rem);line-height:1.1}
.bs-marquee i{width:clamp(1.2rem,2.2vw,1.8rem);height:clamp(1.38rem,2.53vw,2.07rem);border-radius:0;clip-path:__HEX__;background:currentColor}
.bs-contact{border-top:2px solid var(--text-color)}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__HEX__", _HEX).replace("__CUBE__", _CUBE).replace("__TILE_EDGE__", _TILE_EDGE)


#: The hero of a centred look: one column, the words in the middle, the
#: picture beneath them.
_CENTRED_HERO = (
    '.bs-hero[data-hero="split"] .bs-wrap{grid-template-columns:minmax(0,1fr);justify-items:center;gap:clamp(3rem,6vw,4.5rem)}\n'
    ".bs-hero-copy{text-align:center}\n"
    ".bs-hero .bs-h1,.bs-hero .bs-h1.bs-h1-long,.bs-hero.bs-hero-solid .bs-h1{max-width:20ch;margin-left:auto;margin-right:auto}\n"
    ".bs-hero .bs-h1.bs-h1-long{max-width:28ch}\n"
    ".bs-sub{margin-left:auto;margin-right:auto}\n"
    ".bs-hero .bs-cta-row,.bs-hero-note{justify-content:center}\n"
    ".bs-hero.bs-hero-solid .bs-wrap.bs-has-card{grid-template-columns:minmax(0,1fr);justify-items:center}\n"
    ".bs-hero-card{width:100%;max-width:34rem;text-align:left}\n"
)
#: Cut corners, top left and bottom right.
_CUT2 = "polygon(var(--cut) 0,100% 0,100% calc(100% - var(--cut)),calc(100% - var(--cut)) 100%,0 100%,0 var(--cut))"
#: A stepped pyramid, and a four-pointed star.
_STEP = "polygon(33% 0,67% 0,67% 33%,83% 33%,83% 67%,100% 67%,100% 100%,0 100%,0 67%,17% 67%,17% 33%,33% 33%)"
_STAR = "polygon(50% 0,61% 39%,100% 50%,61% 61%,50% 100%,39% 61%,0 50%,39% 39%)"

# ---------------------------------------------------------------------------
# stage
# ---------------------------------------------------------------------------

#: A podium seen from the front: a disc and three rings, flattened by the
#: box they are drawn in.
_RINGS = (
    "radial-gradient(closest-side,var(--tint-2) 0 44%,transparent 44.6%),"
    "radial-gradient(closest-side,transparent 0 61%,var(--line-strong) 61.6% 62.6%,transparent 63.2%),"
    "radial-gradient(closest-side,transparent 0 79%,var(--line-strong) 79.6% 80.2%,transparent 80.8%),"
    "radial-gradient(closest-side,transparent 0 97%,var(--line) 97.6% 98.6%,transparent 99.2%)"
)

STAGE_CSS = """
/* stage: the picture turning on a round podium under a light */
__CENTRED__.bs-nav{border-bottom:0}
.bs-kicker::before{width:1.5rem;height:.55rem;border-radius:50%;background:none;border:1.5px solid currentColor}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{background:none}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:radial-gradient(ellipse 70% 55% at 50% 0%,var(--tint-2) 0%,transparent 70%),var(--bg-color)}
.bs-hero[data-hero="split"] .bs-wrap{padding-bottom:clamp(6.5rem,12vw,9rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:min(20rem,62vw)}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:none;border:0;border-radius:var(--radius-lg);transform:perspective(1100px) rotateY(calc(var(--mx) * -9deg))}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:0;left:50%;bottom:-3.6rem;width:240%;height:8.5rem;transform:translateX(-50%);pointer-events:none;background:__RINGS__}
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;left:50%;right:auto;top:-70%;bottom:-1rem;width:260%;height:auto;border-radius:0;transform:translateX(-50%);pointer-events:none;opacity:.3;background:conic-gradient(from 158deg at 50% 0%,transparent 0deg,var(--accent-fill) 8deg 36deg,transparent 44deg);-webkit-mask-image:linear-gradient(180deg,transparent 0%,#000 40%,#000 82%,transparent 100%);mask-image:linear-gradient(180deg,transparent 0%,#000 40%,#000 82%,transparent 100%)}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-media{animation:bs-turn 7s ease-in-out infinite alternate}
}
@keyframes bs-turn{from{transform:perspective(1100px) rotateY(calc(var(--mx) * -9deg - 9deg))}to{transform:perspective(1100px) rotateY(calc(var(--mx) * -9deg + 9deg))}}
.bs-hero.bs-hero-solid .bs-wrap{padding-bottom:clamp(8rem,14vw,11rem)}
/* a card of dishes stands on the podium the photograph would have had */
.bs-hero.bs-hero-solid .bs-wrap.bs-has-card{padding-bottom:3.4rem}
.bs-hero.bs-hero-solid::before{top:auto;bottom:-3.2rem;left:50%;right:auto;width:min(48rem,130%);height:9rem;transform:translateX(-50%);-webkit-mask-image:none;mask-image:none;background:__RINGS__;background-size:auto}
.bs-head::before,.bs-about-head::before{content:"\\2014\\00a0\\00a0" counter(bs-sec,decimal-leading-zero) "\\00a0\\00a0\\2014";font-family:var(--font-body);letter-spacing:.2em}
.bs-about-body p:first-child{font-size:clamp(1.2rem,1.05rem + .9vw,1.7rem);line-height:1.45}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:0}
.bs-marquee{padding:.95rem 0;border-color:var(--line)}
.bs-marquee span{font-family:var(--font-body);font-weight:500;font-size:.82rem;line-height:1.4;letter-spacing:.22em;text-transform:uppercase}
.bs-marquee i{width:1.3rem;height:.5rem;background:none;border:1.5px solid var(--primary-color)}
.bs-marquee-track{gap:1.75rem;padding-right:1.75rem;--marquee-s:70s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__CENTRED__", _CENTRED_HERO).replace("__RINGS__", _RINGS)

# ---------------------------------------------------------------------------
# hud
# ---------------------------------------------------------------------------

#: Four corner brackets drawn on a box's own background.
_BRACKETS = ",".join(
    f"linear-gradient(var(--bk),var(--bk)) {x} {y}/{w} no-repeat"
    for x in ("0", "100%") for y in ("0", "100%") for w in ("var(--bl) 2px", "2px var(--bl)")
)

HUD_CSS = """
/* hud: a cut-cornered frame, scan lines, brackets floating in front */
body{--cut:1.1rem;--bk:var(--primary-color);--bl:.9rem}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-family:var(--font-label);font-size:.76rem;font-weight:500;letter-spacing:.1em;text-transform:uppercase}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-family:var(--font-label);font-size:.82rem;font-weight:500;letter-spacing:.08em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{--cut:.75rem;padding:.8rem 1.4rem;border:0;clip-path:__CUT2__}
.bs-btn-primary:focus-visible,.bs-btn-wa:focus-visible{clip-path:none;outline:2px solid currentColor;outline-offset:2px}
.bs-nav .bs-btn{padding:.5rem 1.2rem}
__ARROW_RULE__.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:.8rem;height:.8rem;border-radius:0;background:linear-gradient(currentColor,currentColor) 0 0/100% 2px no-repeat,linear-gradient(currentColor,currentColor) 0 0/2px 100% no-repeat}
/* the screen: a fine grid, a beam of light going down it */
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:linear-gradient(var(--line) 1px,transparent 1px) 0 0/100% 3.5rem,linear-gradient(90deg,var(--line) 1px,transparent 1px) 0 0/3.5rem 100%,var(--bg-color)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;left:0;right:0;top:-30%;bottom:auto;width:auto;height:30%;pointer-events:none;background:var(--accent-fill);-webkit-mask-image:linear-gradient(180deg,transparent 0%,rgba(0,0,0,.16) calc(100% - 1px),#000 calc(100% - 1px));mask-image:linear-gradient(180deg,transparent 0%,rgba(0,0,0,.16) calc(100% - 1px),#000 calc(100% - 1px))}
@media (prefers-reduced-motion:no-preference){
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{animation:bs-scan 8s linear infinite}
}
@keyframes bs-scan{to{transform:translate3d(0,440%,0)}}
/* the headline leaves a ghost in the second colour as the pointer moves */
.bs-hero[data-hero="split"] .bs-h1,.bs-hero.bs-hero-solid .bs-h1{text-shadow:calc(var(--mx) * -.05em) 0 0 var(--accent-fill)}
.bs-hero[data-hero="split"] .bs-hero-figure{transform-style:preserve-3d;transform:perspective(1400px) rotateX(calc(var(--my) * -4deg)) rotateY(calc(var(--mx) * 5deg))}
.bs-hero[data-hero="split"] .bs-hero-media{--cut:clamp(1.25rem,3vw,2.5rem);border:0;border-radius:0;clip-path:__CUT2__}
.bs-hero[data-hero="split"] .bs-hero-media::after{content:"";position:absolute;inset:0;pointer-events:none;background:repeating-linear-gradient(0deg,rgba(0,0,0,.18) 0 1px,transparent 1px 4px)}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";display:block;position:absolute;z-index:2;width:clamp(2.5rem,7vw,5rem);height:clamp(2.5rem,7vw,5rem);border-radius:0;background:none;pointer-events:none;border:2px solid var(--accent-fill);transform:translateZ(70px)}
.bs-hero[data-hero="split"] .bs-hero-figure::before{left:-.8rem;top:-.8rem;right:auto;bottom:auto;border-right:0;border-bottom:0}
.bs-hero[data-hero="split"] .bs-hero-figure::after{right:-.8rem;bottom:-.8rem;border-left:0;border-top:0}
.bs-hero[data-hero="split"] .bs-ai-label{z-index:3}
.bs-hero-card-title{font-family:var(--font-label);font-weight:500;letter-spacing:.08em}
.bs-head::before,.bs-about-head::before{content:"//\\00a0" counter(bs-sec,decimal-leading-zero);color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-info-card,.bs-quote,.bs-banner{--cb:var(--tint);border:0;border-radius:0;background:__BRACKETS__,var(--cb)}
.bs-alt .bs-info-card,.bs-alt .bs-quote{--cb:var(--bg-color)}
.bs-quotes-1 .bs-quote{background:transparent}
.bs-about-photo img{--cut:clamp(1.1rem,2.6vw,2rem);border:0;border-radius:0;clip-path:__CUT2__}
.bs-gal-item{--cut:.9rem;clip-path:__CUT2__}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price,.bs-info-row strong{font-family:var(--font-label);font-weight:500}
.bs-marquee{padding:.85rem 0;border-color:var(--line-strong)}
.bs-marquee span{font-family:var(--font-label);font-weight:500;font-size:.84rem;line-height:1.4;letter-spacing:.14em;text-transform:uppercase}
.bs-marquee i{width:.6rem;height:.6rem;border-radius:0;background:linear-gradient(var(--accent-fill),var(--accent-fill)) 0 0/100% 2px no-repeat,linear-gradient(var(--accent-fill),var(--accent-fill)) 0 0/2px 100% no-repeat}
.bs-marquee-track{gap:1.6rem;padding-right:1.6rem;--marquee-s:60s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .84)}
""".replace("__CUT2__", _CUT2).replace("__BRACKETS__", _BRACKETS)

# ---------------------------------------------------------------------------
# relic
# ---------------------------------------------------------------------------

#: A row of stepped battlements over a solid course, in ``--c``.
_FRIEZE = (
    "linear-gradient(90deg,transparent 0 33.3%,var(--c) 33.3% 66.6%,transparent 66.6%) 0 0/2.4rem .4rem repeat-x,"
    "linear-gradient(90deg,transparent 0 16.6%,var(--c) 16.6% 83.3%,transparent 83.3%) 0 .4rem/2.4rem .4rem repeat-x,"
    "linear-gradient(var(--c),var(--c)) 0 .8rem/100% .45rem no-repeat"
)
#: Two fluted columns, one at each side of the box, each with a capital
#: and a base.
_COLUMNS = (
    "linear-gradient(var(--k),var(--k)) 0 0/calc(var(--cw) + .6rem) .7rem no-repeat,"
    "linear-gradient(var(--k),var(--k)) 0 100%/calc(var(--cw) + .6rem) .7rem no-repeat,"
    "linear-gradient(var(--k),var(--k)) 100% 0/calc(var(--cw) + .6rem) .7rem no-repeat,"
    "linear-gradient(var(--k),var(--k)) 100% 100%/calc(var(--cw) + .6rem) .7rem no-repeat,"
    "repeating-linear-gradient(90deg,var(--f1) 0 15%,var(--f2) 15% 20%) .3rem 0/var(--cw) 100% no-repeat,"
    "repeating-linear-gradient(90deg,var(--f1) 0 15%,var(--f2) 15% 20%) calc(100% - .3rem) 0/var(--cw) 100% no-repeat"
)

RELIC_CSS = """
/* relic: stepped battlements, fluted columns, carved capitals */
__CENTRED__.bs-nav{border-bottom:0}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-size:.76rem;font-weight:500;letter-spacing:.16em;text-transform:uppercase}
.bs-brand{letter-spacing:.08em}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-size:.82rem;font-weight:600;letter-spacing:.14em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{padding:.85rem 1.6rem}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-kicker{font-family:var(--font-body);letter-spacing:.22em}
.bs-kicker::before{width:.95rem;height:.8rem;border-radius:0;clip-path:__STEP__}
.bs-hero-note{font-family:var(--font-body)}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:linear-gradient(180deg,var(--tint) 0%,var(--bg-color) 100%)}
.bs-hero.bs-hero-solid::before{display:none}
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:-1;left:0;right:0;bottom:0;height:1.25rem;pointer-events:none;--c:var(--line-strong);background:__FRIEZE__}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(4.5rem,8vw,6rem);padding-bottom:clamp(5rem,9vw,7rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{--cw:clamp(1.5rem,4.4vw,2.8rem);width:min(100%,46rem);padding:0 calc(var(--cw) + 1.1rem)}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/3;max-height:none;border:0;border-radius:0;transform:translate3d(calc(var(--mx) * 7px),0,0)}
/* nearer than the picture, so they move the other way */
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:2;inset:-1.5rem 0;width:auto;height:auto;border-radius:0;pointer-events:none;--k:var(--primary-color);--f1:var(--tint-2);--f2:var(--line-strong);background:__COLUMNS__;transform:translate3d(calc(var(--mx) * -12px),0,0)}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:2;left:0;right:0;top:-2.75rem;height:1.25rem;pointer-events:none;--c:var(--primary-color);background:__FRIEZE__;transform:translate3d(calc(var(--mx) * -12px),0,0)}
.bs-head::before,.bs-about-head::before{content:"\\2014\\00a0\\00a0" counter(bs-sec,upper-roman) "\\00a0\\00a0\\2014";font-family:var(--font-heading);font-size:1rem;letter-spacing:.2em;color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
/* every band of the page is crowned with battlements in its own colour */
.bs-section.bs-alt,.bs-contact{position:relative}
.bs-section.bs-alt::before,.bs-contact::before{content:"";position:absolute;left:0;right:0;top:-.8rem;height:1.25rem;pointer-events:none;--c:var(--surface-color);background:__FRIEZE__}
.bs-contact::before{--c:var(--band-bg)}
.bs-about-body p:first-child{font-size:clamp(1.2rem,1.05rem + .9vw,1.7rem);line-height:1.5}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:.02em}
.bs-marquee{padding:.95rem 0;background:var(--tint);border-color:var(--line-strong)}
.bs-marquee span{font-family:var(--font-body);font-weight:500;font-size:.8rem;line-height:1.4;letter-spacing:.26em;text-transform:uppercase}
.bs-marquee i{width:.95rem;height:.8rem;border-radius:0;clip-path:__STEP__;background:var(--primary-color)}
.bs-marquee-track{gap:1.9rem;padding-right:1.9rem;--marquee-s:74s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__CENTRED__", _CENTRED_HERO).replace("__STEP__", _STEP).replace("__FRIEZE__", _FRIEZE).replace("__COLUMNS__", _COLUMNS)

# ---------------------------------------------------------------------------
# cosmos
# ---------------------------------------------------------------------------

_LIMB = "50% 50% 0 0/62% 62% 0 0"

COSMOS_CSS = """
/* cosmos: three layers of stars at three distances, a planet's edge coming up */
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-family:var(--font-label);font-size:.76rem;font-weight:500;letter-spacing:.08em;text-transform:uppercase}
.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:.85rem;height:.85rem;border-radius:0;clip-path:__STAR__}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:radial-gradient(ellipse 80% 60% at 72% 112%,var(--tint-2) 0%,transparent 70%),var(--bg-color)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;inset:0;width:auto;height:auto;pointer-events:none;-webkit-mask-image:none;mask-image:none;background:radial-gradient(var(--text-muted) .8px,transparent 1.3px) 0 0/7rem 7rem,radial-gradient(var(--line-strong) 1.1px,transparent 1.6px) 2.3rem 3.7rem/11rem 11rem}
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:-1;inset:-2rem;pointer-events:none;background:radial-gradient(var(--text-color) 1.3px,transparent 1.9px) 1rem 2rem/17rem 13rem,radial-gradient(var(--accent-fill) 1.7px,transparent 2.3px) 9rem 7rem/23rem 19rem;transform:translate3d(calc(var(--mx) * -26px),calc(var(--my) * -18px),0)}
@media (prefers-reduced-motion:no-preference){
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{animation:bs-stars 80s linear infinite}
}
@keyframes bs-stars{to{background-position:-7rem 7rem,-8.7rem 14.7rem}}
.bs-hero[data-hero="split"] .bs-wrap{padding-bottom:0;gap:clamp(3rem,6vw,5rem)}
.bs-hero[data-hero="split"] .bs-hero-media{border:0;border-radius:__LIMB__;box-shadow:inset 0 2px 0 rgba(255,255,255,.4)}
.bs-hero[data-hero="split"] .bs-hero-media::after{content:"";position:absolute;inset:0;pointer-events:none;background:linear-gradient(180deg,rgba(255,255,255,.16) 0%,transparent 26%,transparent 55%,rgba(0,0,0,.45) 100%)}
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;inset:-.9rem -.9rem 0 -.9rem;width:auto;height:auto;background:none;border:1px solid var(--accent-fill);border-bottom:0;border-radius:__LIMB__;pointer-events:none}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:2;right:13%;top:-2.4rem;width:1.15rem;height:1.15rem;border-radius:50%;background:var(--accent-fill);pointer-events:none;transform:translate3d(calc(var(--mx) * -16px),calc(var(--my) * -10px),0)}
html.bs-d .bs-hero[data-hero="split"] .bs-hero-media{transform:translate3d(0,calc((1 - var(--sy)) * 2.5rem),0)}
.bs-hero[data-hero="split"] .bs-ai-label{top:auto;bottom:.6rem}
.bs-head::before,.bs-about-head::before{content:"\\2726\\00a0\\00a0" counter(bs-sec,decimal-leading-zero);color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-about-photo img{border:0;border-radius:__LIMB__}
.bs-about-photo .bs-ai-label{top:auto;bottom:.6rem}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1.1vw,1.85rem);line-height:1.42}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price,.bs-info-row strong{font-family:var(--font-label);font-weight:500}
.bs-marquee{padding:.9rem 0;border-color:var(--line)}
.bs-marquee span{font-family:var(--font-label);font-weight:500;font-size:.84rem;line-height:1.4;letter-spacing:.14em;text-transform:uppercase}
.bs-marquee i{width:.8rem;height:.8rem;border-radius:0;clip-path:__STAR__;background:var(--accent-fill)}
.bs-marquee-track{gap:1.75rem;padding-right:1.75rem;--marquee-s:66s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .84)}
""".replace("__STAR__", _STAR).replace("__LIMB__", _LIMB)

# ---------------------------------------------------------------------------
# dune
# ---------------------------------------------------------------------------

DUNE_CSS = """
/* dune: the picture as a sun going down behind layered ridges */
.bs-kicker::before{width:1.1rem;height:.55rem;border-radius:1.1rem 1.1rem 0 0}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:linear-gradient(180deg,var(--tint-2) 0%,var(--tint) 46%,var(--bg-color) 100%)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(2.5rem,6vw,5rem);padding-bottom:clamp(5.5rem,11vw,8.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(27rem,74%);margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:1/1;max-height:none;border:0;border-radius:50%;transform:translate3d(calc(var(--mx) * 6px),calc(2rem + var(--sy) * 4rem),0)}
/* two ridges across the bottom of the first screen, in front of it: the nearer one moves further */
.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:2;left:-5%;right:-5%;top:auto;bottom:0;width:auto;height:clamp(7rem,15vw,12rem);pointer-events:none;background:radial-gradient(ellipse 34% 100% at 62% 100%,var(--accent-fill) 0 99.4%,transparent 100%),radial-gradient(ellipse 30% 70% at 96% 100%,var(--accent-fill) 0 99.4%,transparent 100%);transform:translate3d(calc(var(--mx) * -10px),0,0)}
.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:3;left:-5%;right:-5%;bottom:0;height:clamp(5rem,11vw,8.5rem);pointer-events:none;background:radial-gradient(ellipse 38% 100% at 86% 100%,var(--primary-color) 0 99.4%,transparent 100%),radial-gradient(ellipse 46% 52% at 42% 100%,var(--primary-color) 0 99.4%,transparent 100%),linear-gradient(var(--primary-color),var(--primary-color)) 0 100%/100% 1.25rem no-repeat;transform:translate3d(calc(var(--mx) * -24px),0,0)}
.bs-hero[data-hero="split"] .bs-ai-label{top:12%;right:auto;left:50%;transform:translateX(-50%);white-space:nowrap}
.bs-hero.bs-hero-solid .bs-wrap{padding-bottom:clamp(8rem,13vw,10.5rem)}
.bs-hero.bs-hero-solid::before{top:auto;bottom:0;left:0;right:0;width:auto;height:8.5rem;-webkit-mask-image:none;mask-image:none;background:radial-gradient(ellipse 36% 78% at 96% 100%,var(--primary-color) 0 99.4%,transparent 100%),radial-gradient(ellipse 40% 100% at 66% 100%,var(--accent-fill) 0 99.4%,transparent 100%);background-size:auto}
/* the section mark is a sun on the horizon */
.bs-head::before,.bs-about-head::before{width:max-content;min-width:3.4rem;padding-top:1.75rem;font-family:var(--font-body);font-weight:600;letter-spacing:.08em;background:radial-gradient(circle at 50% 100%,var(--accent-fill) 0 1.05rem,transparent 1.1rem) 0 0/3.4rem 1.2rem no-repeat,linear-gradient(var(--line-strong),var(--line-strong)) 0 1.2rem/3.4rem 1px no-repeat}
.bs-contact .bs-head::before{margin-left:auto;margin-right:auto;background:radial-gradient(circle at 50% 100%,var(--band-fg) 0 1.05rem,transparent 1.1rem) 50% 0/3.4rem 1.2rem no-repeat,linear-gradient(var(--band-line),var(--band-line)) 50% 1.2rem/3.4rem 1px no-repeat}
/* a section comes up over the last one like the next ridge */
.bs-section.bs-alt,.bs-contact{border-radius:50% 50% 0 0/clamp(1.5rem,4vw,3.5rem) clamp(1.5rem,4vw,3.5rem) 0 0}
.bs-about-photo{width:100%;max-width:27rem;margin:0 auto}
.bs-about-photo img{aspect-ratio:1/1;border:0;border-radius:50%}
.bs-about-photo .bs-ai-label{top:auto;right:auto;left:50%;bottom:9%;transform:translateX(-50%);white-space:nowrap}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1vw,1.8rem);line-height:1.42}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:0}
.bs-marquee{padding:1rem 0;border:0;background:var(--primary-color);color:var(--on-primary)}
.bs-marquee span{font-size:clamp(1.2rem,1rem + 1.2vw,1.9rem);line-height:1.2}
.bs-marquee i{width:1.3rem;height:.65rem;border-radius:1.3rem 1.3rem 0 0;background:currentColor}
.bs-marquee-track{gap:2rem;padding-right:2rem;--marquee-s:56s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
"""


# ---------------------------------------------------------------------------
# saga
# ---------------------------------------------------------------------------

#: A pointed arch, as a mask.
_ARCH = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100' preserveAspectRatio='none'%3E"
         "%3Cpath d='M0 100V44Q0 14 50 0Q100 14 100 44V100Z'/%3E%3C/svg%3E\") center/100% 100% no-repeat")

SAGA_CSS = """
/* saga: a pointed arch inside deeper arches, mist along the ground */
__CENTRED__.bs-nav{border-bottom:0}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-size:.76rem;font-weight:500;letter-spacing:.16em;text-transform:uppercase}
.bs-brand{letter-spacing:.08em}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-size:.82rem;font-weight:600;letter-spacing:.14em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{padding:.85rem 1.6rem}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-kicker{font-family:var(--font-body);letter-spacing:.22em}
.bs-kicker::before{width:.6rem;height:.6rem;border-radius:0;transform:rotate(45deg)}
.bs-hero-note{font-family:var(--font-body)}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:radial-gradient(ellipse 62% 70% at 50% 100%,var(--tint-2) 0%,transparent 76%),var(--bg-color)}
.bs-hero.bs-hero-solid::before{display:none}
/* the mist: it lies over the foot of the arches and moves a little */
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:2;left:-10%;right:-10%;bottom:0;height:clamp(6rem,14vw,10rem);pointer-events:none;background:radial-gradient(ellipse 34% 90% at 24% 100%,var(--bg-color) 0%,transparent 72%),radial-gradient(ellipse 40% 100% at 74% 100%,var(--bg-color) 0%,transparent 72%),linear-gradient(0deg,var(--bg-color) 0%,transparent 78%)}
@media (prefers-reduced-motion:no-preference){
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{animation:bs-mist 16s ease-in-out infinite alternate}
}
@keyframes bs-mist{to{transform:translate3d(6%,0,0)}}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(4.5rem,8vw,6rem);padding-bottom:clamp(2rem,4vw,3rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:min(21rem,62vw)}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:3/4;max-height:none;border:0;border-radius:0;-webkit-mask:__ARCH__;mask:__ARCH__}
/* two deeper arches behind it: the further one moves further */
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";display:block;position:absolute;z-index:0;width:auto;height:auto;border-radius:0;pointer-events:none;-webkit-mask:__ARCH__;mask:__ARCH__}
.bs-hero[data-hero="split"] .bs-hero-figure::before{inset:-3rem -2.6rem 0;background:var(--tint-2);transform:translate3d(calc(var(--mx) * 18px),0,0)}
.bs-hero[data-hero="split"] .bs-hero-figure::after{inset:-1.3rem -1.2rem 0;background:var(--accent-fill);transform:translate3d(calc(var(--mx) * 8px),0,0)}
.bs-hero[data-hero="split"] .bs-ai-label{top:auto;right:auto;left:50%;bottom:22%;transform:translateX(-50%);white-space:nowrap}
.bs-head::before,.bs-about-head::before{content:"\\2020\\00a0\\00a0" counter(bs-sec,upper-roman) "\\00a0\\00a0\\2020";font-family:var(--font-heading);font-size:1rem;letter-spacing:.2em;color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-section.bs-alt{border-top:3px double var(--line-strong);border-bottom:3px double var(--line-strong)}
.bs-about-photo{width:100%;max-width:24rem;margin:0 auto}
.bs-about-photo img{aspect-ratio:3/4;border:0;border-radius:0;-webkit-mask:__ARCH__;mask:__ARCH__}
.bs-about-photo .bs-ai-label{top:auto;right:auto;left:50%;bottom:.8rem;transform:translateX(-50%);white-space:nowrap}
.bs-about-body p:first-child{font-size:clamp(1.2rem,1.05rem + .9vw,1.7rem);line-height:1.5}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:.02em}
.bs-marquee{padding:.95rem 0;border-top:3px double var(--line-strong);border-bottom:3px double var(--line-strong)}
.bs-marquee span{font-family:var(--font-heading);font-weight:var(--hw);font-size:.95rem;line-height:1.4;letter-spacing:.24em;text-transform:uppercase}
.bs-marquee i{width:.5rem;height:.5rem;border-radius:0;transform:rotate(45deg);background:var(--primary-color)}
.bs-marquee-track{gap:1.9rem;padding-right:1.9rem;--marquee-s:74s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__CENTRED__", _CENTRED_HERO).replace("__ARCH__", _ARCH)

# ---------------------------------------------------------------------------
# thread
# ---------------------------------------------------------------------------

#: A two-hole button.
_BUTTON = (
    "radial-gradient(circle at 36% 50%,var(--bt) 0 1.6px,transparent 2.1px),"
    "radial-gradient(circle at 64% 50%,var(--bt) 0 1.6px,transparent 2.1px),"
    "radial-gradient(circle,transparent 0 58%,var(--bt) 60% 68%,transparent 70%)"
)

THREAD_CSS = """
/* thread: a swatch of cloth, stitched, one thread running down the page */
.bs-nav{border-bottom:2px dashed var(--line-strong)}
.bs-drawer summary{border-width:1px}
.bs-btn{font-weight:600}
.bs-btn-primary,.bs-btn-wa{padding:.75rem 1.5rem;outline:1px dashed var(--on-primary);outline-offset:-.32rem}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-btn:focus-visible{outline:2px solid currentColor;outline-offset:2px}
.bs-contact .bs-btn-wa,.bs-contact .bs-chat-open,.bs-promo .bs-btn-wa{outline-color:currentColor}
.bs-nav .bs-btn{padding:.5rem 1.1rem}
.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:1.1rem;height:1.1rem;border-radius:0;--bt:currentColor;background:__BUTTON__}
/* the warp: fine threads hanging behind the first screen */
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;inset:0 0 0 auto;width:min(48rem,64%);height:auto;pointer-events:none;background:repeating-linear-gradient(90deg,var(--line-strong) 0 1px,transparent 1px .9rem);-webkit-mask-image:linear-gradient(270deg,#000 0%,transparent 92%);mask-image:linear-gradient(270deg,#000 0%,transparent 92%)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(3.5rem,7vw,6rem);padding-bottom:clamp(4.5rem,8vw,6.5rem)}
/* three pieces of cloth lying on each other: the picture on top */
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(27rem,82%);margin:0 auto;transform-style:preserve-3d;transform:perspective(1200px) rotateX(calc(var(--my) * -4deg)) rotateY(calc(var(--mx) * 6deg))}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:none;border:0;border-radius:var(--radius);outline:2px dashed #fff;outline-offset:-.8rem}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";display:block;position:absolute;z-index:0;inset:0;width:auto;height:auto;border-radius:var(--radius);pointer-events:none;outline:2px dashed var(--bg-color);outline-offset:-.8rem}
.bs-hero[data-hero="split"] .bs-hero-figure::before{background:var(--primary-color);transform:translateZ(-70px) rotate(calc(-8deg + var(--mx) * -3deg))}
.bs-hero[data-hero="split"] .bs-hero-figure::after{background:var(--accent-fill);transform:translateZ(-35px) rotate(calc(5deg + var(--mx) * 3deg))}
.bs-hero[data-hero="split"] .bs-ai-label{right:1.2rem;top:1.2rem}
/* no photograph: the card of items is the top piece of cloth, the two coloured ones under it */
.bs-hero-card{position:relative;background:var(--surface-color);border:0;border-radius:var(--radius);padding:.6rem 1.6rem 1.3rem;outline:1.5px dashed var(--line-strong);outline-offset:-.45rem;transform-style:preserve-3d;transform:perspective(1200px) rotateX(calc(var(--my) * -3deg)) rotateY(calc(var(--mx) * 5deg))}
.bs-hero-card::before,.bs-hero-card::after{content:"";display:block;position:absolute;inset:0;border-radius:var(--radius);pointer-events:none;outline:2px dashed var(--bg-color);outline-offset:-.8rem}
.bs-hero-card::before{background:var(--primary-color);transform:translateZ(-70px) translate(-1.1rem,1.5rem) rotate(calc(-4deg + var(--mx) * -2deg))}
.bs-hero-card::after{background:var(--accent-fill);transform:translateZ(-35px) translate(1.2rem,-1.1rem) rotate(calc(3deg + var(--mx) * 2deg))}
.bs-hero.bs-hero-solid .bs-wrap.bs-has-card{padding-bottom:clamp(4.5rem,8vw,6rem)}
.bs-hero.bs-hero-solid .bs-hero-card{margin-top:1.6rem}
/* the thread comes down the margin from one section to the next, a button at every heading */
.bs-section{position:relative}
.bs-section::before{content:"";position:absolute;left:calc(var(--gutter) * .42);top:0;bottom:0;border-left:2px dashed var(--line-strong);pointer-events:none}
.bs-contact::before{border-left-color:var(--band-line)}
.bs-head::before,.bs-about-head::before{display:flex;align-items:center;width:max-content;min-height:1.7rem;padding-left:2.3rem;font-family:var(--font-body);font-weight:600;letter-spacing:.1em;color:var(--primary-color);--bt:var(--primary-color);background:__BUTTON__;background-size:1.7rem 1.7rem;background-repeat:no-repeat;background-position:0 50%}
.bs-contact .bs-head::before{margin-left:auto;margin-right:auto;color:var(--band-fg);--bt:var(--band-fg)}
.bs-info-card,.bs-quote,.bs-banner,#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{outline:1.5px dashed var(--line-strong);outline-offset:-.42rem}
.bs-quotes-1 .bs-quote{outline:0}
.bs-about-photo img{border:0;outline:2px dashed #fff;outline-offset:-.8rem}
.bs-about-photo .bs-ai-label{right:1.2rem;top:1.2rem}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1vw,1.8rem);line-height:1.45}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:0}
.bs-marquee{padding:1rem 0;border-top:2px dashed var(--line-strong);border-bottom:2px dashed var(--line-strong)}
.bs-marquee span{font-size:clamp(1.2rem,1rem + 1.1vw,1.8rem);line-height:1.25}
.bs-marquee i{width:1.3rem;height:1.3rem;border-radius:0;--bt:var(--primary-color);background:__BUTTON__}
.bs-marquee-track{gap:2rem;padding-right:2rem;--marquee-s:58s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__BUTTON__", _BUTTON)

# ---------------------------------------------------------------------------
# aura
# ---------------------------------------------------------------------------

_AURA = "conic-gradient(from 0deg,var(--accent-fill),var(--primary-color),var(--tint-2),var(--accent-fill))"
_GRADIENT_EDGE = (
    "linear-gradient(var(--ge),var(--ge)) padding-box,"
    "linear-gradient(135deg,var(--accent-fill),var(--line) 45%,var(--primary-color)) border-box"
)

AURA_CSS = """
/* aura: the picture afloat over a slowly turning glow, rings of sound going out from it */
.bs-kicker::before{width:.6rem;height:.6rem;box-shadow:0 0 .7rem .15rem var(--accent-fill)}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{box-shadow:none}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(4rem,8vw,7rem);padding-bottom:clamp(5rem,9vw,7.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(25rem,74%);margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:none;border:0;border-radius:clamp(1.5rem,4vw,2.5rem);transform:perspective(1000px) rotateX(calc(var(--my) * -6deg)) rotateY(calc(var(--mx) * 8deg))}
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;inset:-14%;width:auto;height:auto;border-radius:50%;pointer-events:none;background:__AURA__;filter:blur(clamp(28px,5vw,52px));opacity:.8}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:0;inset:-34% -46%;pointer-events:none;background:repeating-radial-gradient(circle at 50% 50%,transparent 0 1.55rem,var(--line-strong) 1.55rem calc(1.55rem + 1px));-webkit-mask-image:conic-gradient(from 55deg,#000 0 70deg,transparent 70deg 180deg,#000 180deg 250deg,transparent 250deg);mask-image:conic-gradient(from 55deg,#000 0 70deg,transparent 70deg 180deg,#000 180deg 250deg,transparent 250deg)}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-figure{animation:bs-float 6s ease-in-out infinite alternate}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero.bs-hero-solid::before{animation:bs-spin 18s linear infinite}
.bs-hero[data-hero="split"] .bs-hero-figure::after{animation:bs-pulse 3.2s ease-in-out infinite alternate}
}
@keyframes bs-float{to{transform:translate3d(0,-.9rem,0)}}
@keyframes bs-pulse{to{transform:scale(1.06)}}
.bs-hero.bs-hero-solid::before{top:auto;bottom:-9rem;right:-7rem;width:22rem;height:22rem;border-radius:50%;-webkit-mask-image:none;mask-image:none;background:__AURA__;background-size:auto;filter:blur(44px);opacity:.7}
@media (min-width:900px){
.bs-hero.bs-hero-solid::before{bottom:auto;top:calc(50% - 13rem);right:max(2rem,calc(50% - 40rem));width:26rem;height:26rem}
.bs-hero.bs-hero-solid:has(.bs-has-card)::before{right:-8rem}
}
.bs-hero-card{--ge:var(--bg-color);border:1px solid transparent;background:__EDGE__}
.bs-head::before,.bs-about-head::before{display:inline-flex;align-items:center;width:max-content;padding:.3rem .85rem;--ge:var(--bg-color);border:1px solid transparent;border-radius:999px;background:__EDGE__;font-family:var(--font-body);font-weight:600;letter-spacing:.08em;color:var(--text-color)}
.bs-alt .bs-head::before,.bs-alt .bs-about-head::before{--ge:var(--surface-color)}
.bs-contact .bs-head::before{background:none;border-color:var(--band-line);color:var(--band-fg)}
.bs-info-card,.bs-quote,.bs-banner,#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{--ge:var(--surface-color);border:1px solid transparent;background:__EDGE__}
.bs-alt .bs-info-card,.bs-alt .bs-quote,.bs-alt #menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card,#menu.bs-alt .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{--ge:var(--bg-color)}
.bs-quotes-1 .bs-quote{background:transparent;border:0}
.bs-about-photo img{border:0;border-radius:clamp(1.5rem,4vw,2.5rem)}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1.1vw,1.85rem);line-height:1.4}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:0}
.bs-marquee{border-color:var(--line)}
.bs-marquee span{font-size:clamp(1.8rem,1rem + 3.2vw,3.75rem)}
.bs-marquee i{width:.7rem;height:.7rem;background:var(--accent-fill);box-shadow:0 0 1.1rem .3rem var(--accent-fill)}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__AURA__", _AURA).replace("__EDGE__", _GRADIENT_EDGE)

# ---------------------------------------------------------------------------
# gloss
# ---------------------------------------------------------------------------

#: A glossy bead in ``--bd``: a highlight, a body that darkens to its rim.
_BEAD = (
    "radial-gradient(circle at 32% 26%,rgba(255,255,255,.92) 0 5%,rgba(255,255,255,0) 24%),"
    "radial-gradient(circle at 50% 45%,rgba(0,0,0,0) 0 52%,rgba(0,0,0,.38) 100%),"
    "linear-gradient(var(--bd),var(--bd))"
)

GLOSS_CSS = """
/* gloss: a capsule under glass, glossy beads at three depths */
.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:.75rem;height:.75rem;--bd:var(--accent-fill);background:__BEAD__}
.bs-btn-primary,.bs-btn-wa,.bs-nav .bs-btn{background-image:linear-gradient(180deg,rgba(255,255,255,.28) 0%,rgba(255,255,255,0) 52%)}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:radial-gradient(ellipse 60% 70% at 76% 40%,var(--tint-2) 0%,transparent 72%),var(--bg-color)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(3.5rem,7vw,6rem);padding-bottom:clamp(4.5rem,8vw,6.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(21rem,64%);margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:3/5;max-height:none;border:0;border-radius:999px;transform:perspective(1000px) rotateY(calc(var(--mx) * 7deg)) rotateX(calc(var(--my) * -4deg))}
.bs-hero[data-hero="split"] .bs-hero-media::after{content:"";position:absolute;inset:0;border-radius:999px;pointer-events:none;background:linear-gradient(112deg,rgba(255,255,255,.5) 0%,rgba(255,255,255,.12) 22%,rgba(255,255,255,0) 40%);box-shadow:inset 0 0 0 1px rgba(255,255,255,.5),inset 0 -2.5rem 3rem -1rem rgba(0,0,0,.35)}
/* one bead nearer than the capsule, one further away */
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;right:-34%;left:auto;bottom:6%;top:auto;width:52%;height:auto;aspect-ratio:1/1;border-radius:50%;pointer-events:none;--bd:var(--primary-color);background:__BEAD__;transform:translate3d(calc(var(--mx) * 12px),calc(var(--my) * 8px),0)}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:2;left:-30%;top:10%;width:38%;aspect-ratio:1/1;border-radius:50%;pointer-events:none;--bd:var(--accent-fill);background:__BEAD__;transform:translate3d(calc(var(--mx) * -26px),calc(var(--my) * -18px),0)}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-figure{animation:bs-float 7s ease-in-out infinite alternate}
}
@keyframes bs-float{to{transform:translate3d(0,-.8rem,0)}}
.bs-hero[data-hero="split"] .bs-ai-label{top:auto;right:auto;left:50%;bottom:8%;transform:translateX(-50%);white-space:nowrap}
.bs-hero.bs-hero-solid::before{top:auto;bottom:-6rem;right:-4rem;width:15rem;height:15rem;border-radius:50%;-webkit-mask-image:none;mask-image:none;--bd:var(--accent-fill);background:__BEAD__;background-size:auto}
@media (min-width:900px){
.bs-hero.bs-hero-solid::before{bottom:auto;top:calc(50% - 9rem);right:max(4rem,calc(50% - 36rem));width:18rem;height:18rem}
.bs-hero.bs-hero-solid:has(.bs-has-card)::before{display:none}
}
.bs-head::before,.bs-about-head::before{display:flex;align-items:center;justify-content:center;width:2.7rem;height:2.7rem;border-radius:50%;--bd:var(--primary-color);background:__BEAD__;color:var(--on-primary);font-family:var(--font-body);font-weight:700;font-size:.86rem;letter-spacing:0}
.bs-contact .bs-head::before{margin-left:auto;margin-right:auto;--bd:var(--band-fg);color:var(--band-bg)}
.bs-about-photo{width:100%;max-width:22rem;margin:0 auto}
.bs-about-photo img{aspect-ratio:3/5;border:0;border-radius:999px}
.bs-about-photo .bs-ai-label{top:auto;right:auto;left:50%;bottom:8%;transform:translateX(-50%);white-space:nowrap}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1vw,1.8rem);line-height:1.42}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:0}
.bs-marquee{padding:1.1rem 0;border-color:var(--line)}
.bs-marquee span{font-size:clamp(1.3rem,1rem + 1.4vw,2.1rem);line-height:1.2}
.bs-marquee i{width:1.1rem;height:1.1rem;--bd:var(--accent-fill);background:__BEAD__}
.bs-marquee-track{gap:2rem;padding-right:2rem;--marquee-s:54s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__BEAD__", _BEAD)

# ---------------------------------------------------------------------------
# beam
# ---------------------------------------------------------------------------

BEAM_CSS = """
/* beam: a floor grid running to the horizon, beams of light, the picture coming closer */
.bs-nav{border-bottom:1px solid var(--line-strong)}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-family:var(--font-label);font-size:.76rem;font-weight:500;letter-spacing:.1em;text-transform:uppercase}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-family:var(--font-label);font-size:.82rem;font-weight:500;letter-spacing:.08em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{padding:.8rem 1.4rem}
.bs-nav .bs-btn{padding:.5rem 1.2rem}
__ARROW_RULE__.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:.5rem;height:.5rem;box-shadow:0 0 .6rem .12rem var(--accent-fill)}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{box-shadow:none}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
/* the floor */
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;left:-60%;right:-60%;top:auto;bottom:0;width:auto;height:min(62%,34rem);pointer-events:none;background:linear-gradient(var(--line-strong) 1px,transparent 1px) 0 0/100% 3.5rem,linear-gradient(90deg,var(--line-strong) 1px,transparent 1px) 50% 0/3.5rem 100%;transform:perspective(26rem) rotateX(66deg);transform-origin:50% 100%;-webkit-mask-image:linear-gradient(0deg,#000 10%,transparent 92%);mask-image:linear-gradient(0deg,#000 10%,transparent 92%)}
/* the beams */
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:-1;inset:0;pointer-events:none;opacity:.28;background:linear-gradient(90deg,transparent 0%,var(--accent-fill) 50%,transparent 100%) 72% 0/9rem 100% no-repeat,linear-gradient(90deg,transparent 0%,var(--primary-color) 50%,transparent 100%) 88% 0/4rem 100% no-repeat,linear-gradient(90deg,transparent 0%,var(--accent-fill) 50%,transparent 100%) 18% 0/3rem 100% no-repeat;-webkit-mask-image:linear-gradient(180deg,#000 0%,transparent 88%);mask-image:linear-gradient(180deg,#000 0%,transparent 88%);transform:skewX(-14deg) translate3d(calc(var(--mx) * -30px),0,0)}
@media (prefers-reduced-motion:no-preference){
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{animation:bs-floor 2.6s linear infinite}
}
@keyframes bs-floor{to{background-position:0 3.5rem,50% 0}}
.bs-hero.bs-hero-solid .bs-wrap{padding-bottom:clamp(9rem,18vw,14rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{perspective:1200px}
.bs-hero[data-hero="split"] .bs-hero-media{border:0;border-top:2px solid var(--accent-fill);border-radius:2px}
html.bs-d .bs-hero[data-hero="split"] .bs-hero-media{transform:translateZ(calc((1 - var(--sy)) * -170px));will-change:transform}
.bs-hero-card-title{font-family:var(--font-label);font-weight:500;letter-spacing:.08em}
/* the section mark is a lit lamp and a number */
.bs-head::before,.bs-about-head::before{width:max-content;padding-left:1.2rem;color:var(--primary-color);background:radial-gradient(circle,var(--accent-fill) 0 .2rem,transparent .28rem) 0 50%/.6rem .6rem no-repeat}
.bs-contact .bs-head::before{margin-left:auto;margin-right:auto;color:var(--band-fg);background:radial-gradient(circle,var(--band-fg) 0 .2rem,transparent .28rem) 0 50%/.6rem .6rem no-repeat}
.bs-info-card,.bs-quote,.bs-banner,#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{border-top:2px solid var(--primary-color)}
.bs-quotes-1 .bs-quote{border-top:0}
.bs-about-photo img{border:0;border-top:2px solid var(--accent-fill);border-radius:2px}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1.1vw,1.85rem);line-height:1.42}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price,.bs-info-row strong{font-family:var(--font-label);font-weight:500}
.bs-marquee{padding:.85rem 0;border-color:var(--line-strong)}
.bs-marquee span{font-family:var(--font-label);font-weight:500;font-size:.84rem;line-height:1.4;letter-spacing:.14em;text-transform:uppercase}
.bs-marquee i{width:2px;height:1rem;border-radius:0;background:var(--accent-fill)}
.bs-marquee-track{gap:1.6rem;padding-right:1.6rem;--marquee-s:60s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .84)}
"""


# ---------------------------------------------------------------------------
# wall
# ---------------------------------------------------------------------------

WALL_CSS = """
/* wall: a framed picture hung on a gallery wall that turns towards the reader, a floor under it */
.bs-nav{border-bottom:1px solid var(--line)}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-weight:500}
.bs-btn-primary,.bs-btn-wa{padding:.8rem 1.5rem}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:1.6rem;height:1px;border-radius:0}
/* the wall, a skirting board, the floor */
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:linear-gradient(180deg,var(--bg-color) 0,var(--bg-color) calc(100% - 4.6rem),var(--line-strong) calc(100% - 4.6rem),var(--line-strong) calc(100% - 4.6rem + 1px),var(--surface-color) calc(100% - 4.6rem + 1px),var(--surface-color) calc(100% - 3.4rem),var(--line-strong) calc(100% - 3.4rem),var(--line-strong) calc(100% - 3.4rem + 1px),var(--tint-2) calc(100% - 3.4rem + 1px),var(--tint) 100%)}
.bs-hero.bs-hero-solid::before{display:none}
.bs-hero.bs-hero-solid .bs-wrap,.bs-hero[data-hero="split"] .bs-wrap{padding-bottom:clamp(8rem,13vw,11rem)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(4.5rem,8vw,6rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(24rem,78%);margin:0 auto;transform:perspective(1300px) rotateY(calc(-15deg + var(--mx) * 6deg)) rotateX(calc(var(--my) * -3deg))}
/* frame and mount */
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:none;padding:clamp(.9rem,2.4vw,1.6rem);background:var(--surface-color);border:.55rem solid var(--text-color);border-radius:0}
/* the wire and the nail it hangs from */
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;left:calc(50% - 4rem);top:-2.6rem;width:8rem;height:8rem;border-radius:0;pointer-events:none;background:radial-gradient(circle at 0 0,var(--text-color) 0 .22rem,transparent .28rem);border-left:1px solid var(--text-muted);border-top:1px solid var(--text-muted);transform:scaleY(.42) rotate(45deg);transform-origin:50% 0}
/* the label beside the frame */
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:1;right:-4.6rem;bottom:1.4rem;width:3.4rem;height:2.2rem;pointer-events:none;background:linear-gradient(var(--text-color),var(--text-color)) .4rem .5rem/1.6rem 2px no-repeat,linear-gradient(var(--line-strong),var(--line-strong)) .4rem 1rem/2.4rem 1px no-repeat,linear-gradient(var(--line-strong),var(--line-strong)) .4rem 1.4rem/2rem 1px no-repeat,var(--surface-color);border:1px solid var(--line)}
@media (max-width:639px){.bs-hero[data-hero="split"] .bs-hero-figure::after{right:-3.9rem;bottom:.6rem}}
.bs-hero[data-hero="split"] .bs-ai-label{right:calc(clamp(.9rem,2.4vw,1.6rem) + .5rem);top:calc(clamp(.9rem,2.4vw,1.6rem) + .5rem)}
/* a large numeral on the wall beside each room */
.bs-head::before,.bs-about-head::before{margin-bottom:.6rem;font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(2.75rem,1.6rem + 4.4vw,5rem);line-height:.95;letter-spacing:-.02em;color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-section.bs-alt{border-top:1px solid var(--line-strong);border-bottom:1px solid var(--line-strong)}
.bs-about-photo img{padding:clamp(.8rem,2vw,1.3rem);background:var(--surface-color);border:.5rem solid var(--text-color);border-radius:0}
.bs-alt .bs-about-photo img{background:var(--bg-color)}
.bs-about-photo .bs-ai-label{right:calc(clamp(.8rem,2vw,1.3rem) + .9rem);top:calc(clamp(.8rem,2vw,1.3rem) + .9rem)}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1vw,1.8rem);line-height:1.45}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{padding:.55rem;background:var(--surface-color)}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:0}
@media (hover:hover) and (prefers-reduced-motion:no-preference){
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{transition:transform .5s cubic-bezier(.2,.7,.2,1)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover{transform:perspective(900px) rotateY(-6deg)}
}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
"""

# ---------------------------------------------------------------------------
# echo
# ---------------------------------------------------------------------------

#: Letters with a side: nine hard shadows, one step apart along (--ex, --ey).
_EXTRUDE = ",".join(f"calc(var(--ex) * {n}) calc(var(--ey) * {n}) 0 var(--ec)" for n in range(1, 10))
#: The same for a box, in pixels.
_SLAB_EDGE = ",".join(f"calc(var(--bx) * {n}) calc(var(--by) * {n}) 0 var(--ec)" for n in range(1, 15))

ECHO_CSS = """
/* echo: letters and the picture have a side, and the side turns with the pointer */
.bs-hero{--ex:calc((.55 - var(--mx)) * .011em);--ey:calc((.75 - var(--my)) * .011em);--bx:calc((.6 - var(--mx)) * 1px);--by:calc((.8 - var(--my)) * 1px)}
.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:.7rem;height:.7rem;border-radius:0;box-shadow:2px 2px 0 var(--text-color)}
.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{box-shadow:none}
.bs-btn{border-width:2px;font-weight:700}
.bs-btn-primary,.bs-btn-wa{box-shadow:0 .28rem 0 var(--text-color)}
.bs-contact .bs-btn-wa,.bs-contact .bs-chat-open,.bs-promo .bs-btn-wa,.bs-nav .bs-btn{box-shadow:none}
@media (hover:hover) and (prefers-reduced-motion:no-preference){
.bs-hero .bs-btn-primary,.bs-hero .bs-btn-wa{transition:transform .2s ease,box-shadow .2s ease}
.bs-hero .bs-btn-primary:hover,.bs-hero .bs-btn-wa:hover{transform:translate3d(0,.2rem,0);box-shadow:0 .08rem 0 var(--text-color)}
}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{background:var(--bg-color)}
.bs-hero.bs-hero-solid::before{display:none}
.bs-hero.bs-hero-solid .bs-h1,.bs-hero[data-hero="split"] .bs-h1{--ec:var(--accent-fill);text-shadow:__EXTRUDE__}
.bs-hero[data-hero="split"] .bs-wrap{padding-bottom:clamp(3.5rem,7vw,5.5rem)}
.bs-hero[data-hero="split"] .bs-hero-media{--ec:var(--primary-color);border:2px solid var(--text-color);border-radius:var(--radius-lg);box-shadow:__SLAB__}
.bs-hero-card{--ec:var(--accent-fill);--bx:.5px;--by:.5px;padding:1.25rem 1.4rem;background:var(--surface-color);border:2px solid var(--text-color);border-radius:var(--radius-lg);box-shadow:__SLAB__}
.bs-hero-card-title{margin-top:0}
/* the section number stands up from the page */
.bs-head::before,.bs-about-head::before{--ex:.045em;--ey:.045em;--ec:var(--accent-fill);font-family:var(--font-heading);font-weight:var(--hw);font-size:clamp(2.2rem,1.5rem + 2.6vw,3.6rem);line-height:1;letter-spacing:0;color:var(--text-color);text-shadow:calc(var(--ex) * 1) calc(var(--ey) * 1) 0 var(--ec),calc(var(--ex) * 2) calc(var(--ey) * 2) 0 var(--ec)}
.bs-contact .bs-head::before{color:var(--band-fg);--ec:var(--band-line)}
.bs-info-card,.bs-quote,.bs-banner,#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{box-shadow:0 .4rem 0 var(--text-color)}
.bs-quotes-1 .bs-quote{box-shadow:none}
@media (hover:hover) and (prefers-reduced-motion:no-preference){
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{transition:transform .25s ease,box-shadow .25s ease}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover{transform:translate3d(0,.25rem,0);box-shadow:0 .15rem 0 var(--text-color)}
}
.bs-about-photo img{border:2px solid var(--text-color);border-radius:var(--radius-lg);box-shadow:.5rem .5rem 0 var(--accent-fill)}
.bs-about-body p:first-child{font-size:clamp(1.3rem,1.05rem + 1.3vw,2rem);line-height:1.36;letter-spacing:-.01em}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.25rem;letter-spacing:0}
.bs-marquee{padding:clamp(1.1rem,2.6vw,2.1rem) 0;border-top:2px solid var(--text-color);border-bottom:2px solid var(--text-color)}
.bs-marquee span{--ex:.03em;--ey:.03em;--ec:var(--accent-fill);font-size:clamp(2.1rem,1rem + 4.6vw,5.25rem);text-shadow:calc(var(--ex) * 1) calc(var(--ey) * 1) 0 var(--ec),calc(var(--ex) * 2) calc(var(--ey) * 2) 0 var(--ec),calc(var(--ex) * 3) calc(var(--ey) * 3) 0 var(--ec)}
.bs-marquee i{width:clamp(1rem,2vw,1.7rem);height:clamp(1rem,2vw,1.7rem);border-radius:0;background:var(--primary-color);box-shadow:3px 3px 0 var(--text-color);transform:rotate(45deg)}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .8)}
""".replace("__EXTRUDE__", _EXTRUDE).replace("__SLAB__", _SLAB_EDGE)

# ---------------------------------------------------------------------------
# prism
# ---------------------------------------------------------------------------

_HOLO = "linear-gradient(115deg,var(--accent-fill) 0%,var(--primary-color) 34%,var(--tint-2) 52%,var(--accent-fill) 74%,var(--primary-color) 100%)"
_FACET = "polygon(50% 0,100% 100%,0 100%)"

PRISM_CSS = """
/* prism: a card that turns in the hand and catches the light, glass wedges around it */
.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:.8rem;height:.75rem;border-radius:0;background:__HOLO__;-webkit-clip-path:__FACET__;clip-path:__FACET__}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:conic-gradient(from 200deg at 78% 46%,var(--tint) 0deg,transparent 28deg,var(--tint-2) 56deg,transparent 84deg,var(--tint) 120deg,transparent 150deg,transparent 360deg),var(--bg-color)}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(4rem,8vw,7rem);padding-bottom:clamp(4.5rem,8vw,6.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(24rem,72%);margin:0 auto}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:5/7;max-height:none;border:5px solid transparent;border-radius:clamp(1.1rem,3vw,1.6rem);background:__HOLO__ border-box;transform:perspective(900px) rotateY(calc(var(--mx) * 16deg)) rotateX(calc(var(--my) * -11deg)) rotate(-4deg)}
.bs-hero[data-hero="split"] .bs-hero-media img{border-radius:clamp(.8rem,2.4vw,1.25rem)}
/* the sheen crosses the card and follows the pointer */
.bs-hero[data-hero="split"] .bs-hero-media::after{content:"";position:absolute;inset:0 -70%;pointer-events:none;background:linear-gradient(105deg,rgba(255,255,255,0) 38%,rgba(255,255,255,.5) 49%,rgba(255,255,255,.12) 54%,rgba(255,255,255,0) 62%);transform:translate3d(calc(var(--mx) * 34%),0,0)}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-media::after{animation:bs-sheen 5.5s ease-in-out infinite alternate}
}
@keyframes bs-sheen{from{background-position:-12rem 0}to{background-position:12rem 0}}
/* a wedge behind the card and a smaller one in front */
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;left:-34%;top:auto;bottom:-9%;width:74%;height:auto;aspect-ratio:1/1;border-radius:0;pointer-events:none;background:linear-gradient(160deg,var(--accent-fill) 0%,var(--tint-2) 100%);-webkit-clip-path:__FACET__;clip-path:__FACET__;transform:translate3d(calc(var(--mx) * 12px),calc(var(--my) * 8px),0) rotate(-14deg)}
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:2;right:-22%;top:6%;width:34%;aspect-ratio:1/1;pointer-events:none;background:linear-gradient(200deg,var(--primary-color) 0%,var(--accent-fill) 100%);-webkit-clip-path:__FACET__;clip-path:__FACET__;transform:translate3d(calc(var(--mx) * -26px),calc(var(--my) * -18px),0) rotate(22deg)}
.bs-hero[data-hero="split"] .bs-ai-label{top:auto;right:auto;left:50%;bottom:.9rem;transform:translateX(-50%);white-space:nowrap}
.bs-hero.bs-hero-solid::before{top:auto;bottom:-5rem;right:-3rem;width:15rem;height:15rem;border-radius:0;-webkit-mask-image:none;mask-image:none;background:__HOLO__;background-size:auto;-webkit-clip-path:__FACET__;clip-path:__FACET__;transform:rotate(-14deg)}
@media (min-width:900px){
.bs-hero.bs-hero-solid::before{bottom:auto;top:calc(50% - 10rem);right:max(4rem,calc(50% - 36rem));width:20rem;height:20rem}
.bs-hero.bs-hero-solid:has(.bs-has-card)::before{display:none}
}
.bs-hero-card{--ge:var(--surface-color);border:2px solid transparent;background:linear-gradient(var(--ge),var(--ge)) padding-box,__HOLO__ border-box}
.bs-head::before,.bs-about-head::before{content:"\\25B2\\00a0\\00a0" counter(bs-sec,decimal-leading-zero);font-family:var(--font-body);font-weight:600;color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-info-card,.bs-quote,.bs-banner,#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{--ge:var(--surface-color);border:2px solid transparent;background:linear-gradient(var(--ge),var(--ge)) padding-box,__HOLO__ border-box}
.bs-alt .bs-info-card,.bs-alt .bs-quote,.bs-alt #menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card,#menu.bs-alt .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{--ge:var(--bg-color)}
.bs-quotes-1 .bs-quote{background:transparent;border:0}
@media (hover:hover) and (prefers-reduced-motion:no-preference){
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{transition:transform .5s cubic-bezier(.2,.7,.2,1)}
#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card:hover{transform:perspective(800px) rotateY(7deg) rotateX(4deg)}
}
.bs-about-photo img{border:5px solid transparent;border-radius:clamp(1.1rem,3vw,1.6rem);background:__HOLO__ border-box}
.bs-about-body p:first-child{font-size:clamp(1.25rem,1.05rem + 1.1vw,1.85rem);line-height:1.4}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.2rem;letter-spacing:0}
.bs-marquee{padding:clamp(1rem,2.4vw,1.9rem) 0;border-top:4px solid;border-bottom:4px solid;border-image:__HOLO__ 1}
.bs-marquee span{font-size:clamp(1.9rem,1rem + 3.8vw,4.4rem)}
.bs-marquee i{width:clamp(1rem,2vw,1.6rem);height:clamp(.95rem,1.9vw,1.5rem);border-radius:0;background:__HOLO__;-webkit-clip-path:__FACET__;clip-path:__FACET__}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__HOLO__", _HOLO).replace("__FACET__", _FACET)

# ---------------------------------------------------------------------------
# slab
# ---------------------------------------------------------------------------

SLAB_CSS = """
/* slab: the picture is a standing stone with a side to it, on a ruled grid */
.bs-nav{border-bottom:1px solid var(--line-strong)}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-family:var(--font-label);font-size:.76rem;font-weight:500;letter-spacing:.08em;text-transform:uppercase}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-family:var(--font-label);font-size:.82rem;font-weight:500;letter-spacing:.06em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{padding:.85rem 1.4rem}
.bs-nav .bs-btn{padding:.5rem 1.2rem}
__ARROW_RULE__.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:.55rem;height:.55rem;border-radius:0}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
/* six ruled columns behind the first screen */
.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{content:"";display:block;position:absolute;z-index:-1;inset:0 var(--gutter);width:auto;height:auto;border-radius:0;pointer-events:none;-webkit-mask-image:none;mask-image:none;background:linear-gradient(90deg,var(--line) 1px,transparent 1px) 0 0/calc(100% / 6) 100%;border-right:1px solid var(--line)}
@media (max-width:639px){.bs-hero.bs-hero-solid::before,.bs-hero[data-hero="split"]::before{background-size:calc(100% / 3) 100%}}
.bs-hero[data-hero="split"] .bs-wrap{gap:clamp(4rem,8vw,6rem);padding-bottom:clamp(5rem,9vw,7.5rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:100%;max-width:min(23rem,74%);margin:0 auto;transform-style:preserve-3d;transform:perspective(1500px) rotateY(calc(-26deg + var(--mx) * 10deg)) rotateX(calc(var(--my) * -3deg))}
@media (prefers-reduced-motion:no-preference){
.bs-hero[data-hero="split"] .bs-hero-figure{animation:bs-sway 9s ease-in-out infinite alternate}
}
@keyframes bs-sway{from{transform:perspective(1500px) rotateY(calc(-30deg + var(--mx) * 10deg)) rotateX(calc(var(--my) * -3deg))}to{transform:perspective(1500px) rotateY(calc(-18deg + var(--mx) * 10deg)) rotateX(calc(var(--my) * -3deg))}}
/* 3/4, not 9/16: at 9/16 and half the column the photo was a 171px strip on a phone */
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:3/4;max-height:none;border:0;border-radius:0}
/* its side: hinged on the near edge, running back */
.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";position:absolute;z-index:1;top:0;bottom:0;right:0;width:clamp(2.6rem,6vw,4.2rem);pointer-events:none;background:linear-gradient(90deg,rgba(0,0,0,.24) 0%,rgba(0,0,0,0) 100%),var(--primary-color);transform-origin:100% 50%;transform:rotateY(-90deg)}
/* and the shadow it stands in */
.bs-hero[data-hero="split"] .bs-hero-figure::before{content:"";display:block;position:absolute;z-index:0;left:-30%;right:-46%;top:auto;bottom:-1.4rem;width:auto;height:2.8rem;border-radius:50%;pointer-events:none;background:radial-gradient(closest-side,var(--line-strong) 0%,transparent 100%);transform:translateZ(-2px)}
.bs-hero-card-title{font-family:var(--font-label);font-weight:500;letter-spacing:.08em}
.bs-head,.bs-about-head{padding-top:1rem;border-top:1px solid var(--text-color)}
.bs-contact .bs-head{border-top-color:var(--band-line)}
.bs-head::before,.bs-about-head::before{color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
.bs-about-photo img{border:0;border-radius:0;box-shadow:.75rem 0 0 var(--primary-color)}
.bs-about-body p:first-child{font-size:clamp(1.3rem,1.05rem + 1.3vw,2rem);line-height:1.36;letter-spacing:-.01em}
#menu .binaapp-menu-block .bmf-price,.bs-hero-card-price,.bs-info-row strong{font-family:var(--font-label);font-weight:500}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .86)}
"""

# ---------------------------------------------------------------------------
# tier
# ---------------------------------------------------------------------------

TIER_CSS = """
/* tier: the picture on a flight of steps, each step moving a little less than the one above */
__CENTRED__.bs-nav{border-bottom:1px solid var(--line-strong)}
.bs-nav-links a,.bs-drawer-panel a.bs-drawer-link{font-size:.76rem;font-weight:600;letter-spacing:.16em;text-transform:uppercase}
.bs-brand{letter-spacing:.1em;text-transform:uppercase}
.bs-drawer summary{border-width:1px}
.bs-btn{border-width:1px;font-size:.82rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
.bs-btn-primary,.bs-btn-wa{padding:.9rem 1.6rem}
.bs-btn-primary::after,.bs-btn-wa::after{display:none}
.bs-kicker{letter-spacing:.22em}
.bs-kicker::before,.bs-hero:not([data-hero]):not(.bs-hero-solid) .bs-kicker::before{width:1.05rem;height:1.05rem;border-radius:0;-webkit-clip-path:__STEP__;clip-path:__STEP__}
.bs-hero.bs-hero-solid,.bs-hero[data-hero="split"]{overflow:hidden;background:var(--bg-color)}
.bs-hero.bs-hero-solid::before{display:none}
/* the ground the steps stand on */
.bs-hero.bs-hero-solid::after,.bs-hero[data-hero="split"]::after{content:"";position:absolute;z-index:-1;left:0;right:0;bottom:0;height:clamp(2.5rem,5vw,4rem);pointer-events:none;background:var(--tint);border-top:1px solid var(--line-strong)}
.bs-hero.bs-hero-solid .bs-wrap{padding-bottom:clamp(6rem,11vw,9rem)}
.bs-hero[data-hero="split"] .bs-wrap{padding-bottom:clamp(2.5rem,5vw,4rem)}
.bs-hero[data-hero="split"] .bs-hero-figure{width:min(20rem,54vw);padding-bottom:3.6rem}
.bs-hero[data-hero="split"] .bs-hero-media{aspect-ratio:4/5;max-height:none;border:0;border-radius:0;transform:translate3d(calc(var(--mx) * 16px),0,0)}
.bs-hero[data-hero="split"] .bs-hero-figure::before,.bs-hero[data-hero="split"] .bs-hero-figure::after{content:"";display:block;position:absolute;z-index:0;top:auto;width:auto;height:1.8rem;border-radius:0;pointer-events:none;border-top:1px solid var(--line-strong)}
.bs-hero[data-hero="split"] .bs-hero-figure::after{left:-14%;right:-14%;bottom:1.8rem;background:var(--accent-fill);transform:translate3d(calc(var(--mx) * 10px),0,0)}
.bs-hero[data-hero="split"] .bs-hero-figure::before{left:-30%;right:-30%;bottom:0;background:var(--tint-2);transform:translate3d(calc(var(--mx) * 5px),0,0)}
.bs-head::before,.bs-about-head::before{content:"\\2014\\00a0\\00a0" counter(bs-sec,decimal-leading-zero) "\\00a0\\00a0\\2014";font-family:var(--font-body);font-weight:700;letter-spacing:.24em;color:var(--primary-color)}
.bs-contact .bs-head::before{color:var(--band-fg)}
/* every card stands on two steps of its own */
.bs-info-card,.bs-quote,.bs-banner,#menu .binaapp-menu-block .bmf-grid:not(.bmf-list) .bmf-card{box-shadow:0 .5rem 0 -.25rem var(--tint-2),0 1rem 0 -.5rem var(--line-strong)}
.bs-quotes-1 .bs-quote{box-shadow:none}
.bs-section.bs-alt{border-top:1px solid var(--line-strong);border-bottom:1px solid var(--line-strong)}
.bs-about-photo img{border:0;border-radius:0;box-shadow:0 .6rem 0 -.3rem var(--accent-fill),0 1.2rem 0 -.6rem var(--tint-2)}
.bs-about-body p:first-child{font-size:clamp(1.2rem,1.05rem + .9vw,1.7rem);line-height:1.5}
#menu .binaapp-menu-block .bmf-price{font-family:var(--font-heading);font-weight:var(--hw);font-size:1.15rem;letter-spacing:.03em}
.bs-marquee{padding:.95rem 0;border-top:1px solid var(--line-strong);border-bottom:1px solid var(--line-strong)}
.bs-marquee span{font-family:var(--font-heading);font-weight:var(--hw);font-size:.95rem;line-height:1.4;letter-spacing:.26em;text-transform:uppercase}
.bs-marquee i{width:1rem;height:1rem;border-radius:0;background:var(--primary-color);-webkit-clip-path:__STEP__;clip-path:__STEP__}
.bs-marquee-track{gap:1.9rem;padding-right:1.9rem;--marquee-s:74s}
.bs-contact .bs-h2{font-size:calc(var(--h1) * .9)}
""".replace("__CENTRED__", _CENTRED_HERO).replace("__STEP__", _STEP)


_RAW_CSS: Dict[str, str] = {
    "orbit": ORBIT_CSS, "frost": FROST_CSS, "fluid": FLUID_CSS, "expand": EXPAND_CSS, "iso": ISO_CSS,
    "stage": STAGE_CSS, "hud": HUD_CSS, "relic": RELIC_CSS, "cosmos": COSMOS_CSS, "dune": DUNE_CSS,
    "saga": SAGA_CSS, "thread": THREAD_CSS, "aura": AURA_CSS, "gloss": GLOSS_CSS, "beam": BEAM_CSS,
    "wall": WALL_CSS, "echo": ECHO_CSS, "prism": PRISM_CSS, "slab": SLAB_CSS, "tier": TIER_CSS,
}
DEPTH_CSS: Dict[str, str] = {look: "\n/* depth looks: shared */\n" + _KIT + _RAW_CSS[look].lstrip("\n") for look in DEPTH_LOOKS}


#: The depth script. Tells the hero where the pointer is and how far the
#: first screen has been scrolled, as custom properties the stylesheet
#: reads; ``bs-d`` on <html> says that it is running. It does nothing for a
#: visitor who asked for reduced motion, and a failure leaves the page as
#: the stylesheet draws it at rest.
DEPTH_SCRIPT = (
    '<script id="binaapp-depth-js">(function(){var d=document,w=window,root=d.documentElement;try{'
    'var h=d.querySelector(".bs-hero");'
    'if(!h||(w.matchMedia&&w.matchMedia("(prefers-reduced-motion: reduce)").matches))return;'
    'var x=0,y=0,q=0,s=0;'
    'function sy(){s=0;h.style.setProperty("--sy",Math.max(0,Math.min(1,w.scrollY/(w.innerHeight*.55))).toFixed(3))}'
    'sy();root.classList.add("bs-d");'
    'w.addEventListener("scroll",function(){if(s)return;s=1;requestAnimationFrame(sy)},{passive:true});'
    'if(w.matchMedia&&w.matchMedia("(hover: hover) and (pointer: fine)").matches)'
    'w.addEventListener("pointermove",function(e){x=e.clientX/w.innerWidth*2-1;y=e.clientY/w.innerHeight*2-1;if(q)return;q=1;'
    'requestAnimationFrame(function(){q=0;h.style.setProperty("--mx",x.toFixed(3));h.style.setProperty("--my",y.toFixed(3))})},{passive:true});'
    '}catch(err){root.classList.remove("bs-d")}})();</script>'
)
