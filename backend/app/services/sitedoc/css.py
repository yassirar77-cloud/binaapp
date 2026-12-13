"""The stylesheet every rendered site carries.

One file, no framework, no build step: published sites ship this inline
and nothing else. Sections read the theme through ``--sd-*`` custom
properties (written by ``tokens.resolve``) and through the token
attributes on ``<body>`` (``data-motif``, ``data-case``, ``data-shadow``
...), so a direction changes composition by changing tokens and variants,
not by forking the CSS.

``--t-*`` are the *tone* variables: each section sits on one of the
theme's four surfaces (page, surface, band, accent) and the tone block
points text, lines and marks at colours that were contrast-checked for
that surface.

Mobile first: the unprefixed rules are the phone layout.
"""

BASE_CSS = r"""
*,*::before,*::after{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;text-size-adjust:100%;scroll-padding-top:5.5rem}
@media (prefers-reduced-motion:no-preference){html{scroll-behavior:smooth}}
body.sd{margin:0;background:var(--sd-bg);color:var(--sd-ink);font-family:var(--sd-font-body);font-size:var(--sd-body-size);line-height:1.6;-webkit-font-smoothing:antialiased;overflow-wrap:break-word}
:where(.sd) img{max-width:100%;display:block}
:where(.sd) a{color:inherit}
:where(.sd) :where(ul,ol){margin:0;padding:0;list-style:none}
:where(.sd) p{margin:0}
:where(.sd) :where(h1,h2,h3){margin:0;font-weight:inherit}
:where(.sd) address{font-style:normal}
.sd :focus-visible{outline:3px solid var(--t-focus);outline-offset:3px;border-radius:2px}
.sd-skip{position:absolute;left:1rem;top:-4rem;z-index:100;background:var(--sd-ink);color:var(--sd-bg);padding:.75rem 1rem;font-weight:700;text-decoration:none}
.sd-skip:focus{top:1rem}
.sd-wrap{width:min(100% - 2.5rem,73rem);margin-inline:auto}
.sd-ico{display:inline-grid;place-items:center;width:1.15em;height:1.15em;flex:none}
.sd-ico svg{width:100%;height:100%;fill:currentColor}

/* tones */
.sd,[data-tone="page"]{--t-bg:var(--sd-bg);--t-ink:var(--sd-ink);--t-muted:var(--sd-muted);--t-line:var(--sd-line);--t-strong:var(--sd-line-strong);--t-mark:var(--sd-primary-ink);--t-card:var(--sd-surface);--t-focus:var(--sd-ink)}
[data-tone="surface"]{--t-bg:var(--sd-surface);--t-ink:var(--sd-ink);--t-muted:var(--sd-muted);--t-line:var(--sd-line);--t-strong:var(--sd-line-strong);--t-mark:var(--sd-primary-ink);--t-card:var(--sd-bg);--t-focus:var(--sd-ink)}
[data-tone="band"]{--t-bg:var(--sd-band);--t-ink:var(--sd-on-band);--t-muted:var(--sd-muted-on-band);--t-line:var(--sd-line-on-band);--t-strong:var(--sd-on-band);--t-mark:var(--sd-accent-on-band);--t-card:var(--sd-band-raise);--t-focus:var(--sd-on-band)}
[data-tone="accent"],.sd-promo--ticket .sd-promo__card{--t-bg:var(--sd-accent);--t-ink:var(--sd-on-accent);--t-muted:var(--sd-muted-on-accent);--t-line:var(--sd-line-on-accent);--t-strong:var(--sd-on-accent);--t-mark:var(--sd-on-accent);--t-card:var(--sd-surface);--t-focus:var(--sd-on-accent)}
.sd-sec{background:var(--t-bg);color:var(--t-ink);position:relative}
main>.sd-sec{padding-block:var(--sd-section-gap)}
main>.sd-sec[data-spacing="compact"]{padding-block:clamp(2rem,5vw,3.5rem)}
main>.sd-sec[data-spacing="airy"]{padding-block:clamp(4.5rem,11vw,9.5rem)}

/* type */
.sd-h2,.sd-hero__title,.sd-cta__title,.sd-hours__big,.sd-brand__name,.sd-pull,.sd-tile__name,.sd-tile__n,.sd-ledger__name,.sd-cat__title,.sd-promo__text,.sd-footer__name,.sd-index__name,.sd-step__n{font-family:var(--sd-font-display);font-weight:var(--sd-display-weight);text-transform:var(--sd-display-transform);letter-spacing:var(--sd-display-tracking);line-height:var(--sd-display-leading)}
.sd-h2{font-size:var(--sd-heading-size);text-wrap:balance}
.sd-head{display:grid;gap:.9rem;margin-bottom:clamp(1.75rem,4vw,3rem);max-width:46rem}
.sd-lead{font-size:1.125rem;color:var(--t-muted);max-width:38rem}
.sd-kicker,.sd-eyebrow,.sd-board__label{display:flex;align-items:center;gap:.5rem;font-size:.78rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--t-mark)}
[data-motif="rule"] .sd-kicker::before,[data-motif="rule"] .sd-eyebrow::before{content:"";width:2.25rem;height:1px;background:currentColor;flex:none}
.sd-price{font-variant-numeric:tabular-nums;font-weight:800;white-space:nowrap}
.sd-price__cur{font-size:.66em;font-weight:700;letter-spacing:.04em;margin-right:.14em;vertical-align:.1em}
.sd-price__unit{font-size:.7em;font-weight:600}
.sd-tag{display:inline-block;margin-left:.5rem;padding:.1rem .45rem;font-family:var(--sd-font-body);font-size:.66rem;font-weight:700;letter-spacing:.08em;text-transform:uppercase;line-height:1.5;background:var(--sd-accent);color:var(--sd-on-accent);border-radius:var(--sd-radius);vertical-align:.15em}
.sd-link{display:inline-flex;align-items:center;gap:.4rem;min-height:44px;font-weight:700;text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:.3em}
.sd-link .sd-ico,.sd-row__go .sd-ico,.sd-dish__order .sd-ico{transition:transform .18s ease}
.sd-link:hover .sd-ico,.sd-row:hover .sd-row__go .sd-ico,.sd-dish__order:hover .sd-ico{transform:translateX(3px)}

/* buttons */
.sd-btn{display:inline-flex;align-items:center;justify-content:center;gap:.6rem;min-height:3.25rem;padding:.7rem 1.4rem;border:var(--sd-border-w) solid transparent;border-radius:var(--sd-radius);font-family:var(--sd-font-body);font-weight:700;font-size:1rem;line-height:1.2;text-decoration:none;text-align:center;transition:transform .15s ease,box-shadow .15s ease,background-color .15s ease}
.sd-btn--primary{background:var(--sd-primary);color:var(--sd-on-primary);border-color:var(--sd-primary)}
.sd-btn--invert{background:var(--t-ink);color:var(--t-bg);border-color:var(--t-ink)}
.sd-btn--ghost{background:transparent;color:var(--t-ink);border:max(1px,var(--sd-border-w)) solid var(--t-ink)}
[data-shadow="hard"] .sd-btn--primary,[data-shadow="hard"] .sd-btn--invert{border-color:var(--t-strong);box-shadow:4px 4px 0 var(--t-strong)}
[data-shadow="hard"] .sd-btn:hover{transform:translate(-2px,-2px)}
[data-shadow="hard"] .sd-btn--primary:hover,[data-shadow="hard"] .sd-btn--invert:hover{box-shadow:6px 6px 0 var(--t-strong)}
[data-shadow="soft"] .sd-btn--primary{box-shadow:0 10px 24px -12px var(--sd-primary)}
[data-shadow="soft"] .sd-btn:hover,[data-shadow="none"] .sd-btn:hover{transform:translateY(-2px)}
[data-case="upper"] .sd-btn{text-transform:uppercase;letter-spacing:.06em;font-size:.94rem}
.sd-cta-row{display:flex;flex-wrap:wrap;gap:.75rem}
.sd-cta-row .sd-btn{flex:1 1 auto}
@media (min-width:600px){.sd-cta-row .sd-btn{flex:0 0 auto}}

/* media */
.sd-figure{display:block;position:relative;overflow:hidden;background:var(--sd-tint)}
.sd-figure img{width:100%;height:100%;object-fit:cover}
.sd-figure[data-failed]{display:none}
.sd-figure__note{position:absolute;left:.5rem;bottom:.5rem;padding:.15rem .5rem;font-size:.68rem;font-weight:600;background:rgba(20,17,15,.72);color:#fff;border-radius:3px}
[data-image="frame"] .sd-hero__photo,[data-image="frame"] .sd-story__photo{border:2px solid var(--sd-ink);box-shadow:8px 8px 0 var(--sd-accent)}
[data-image="arch"] .sd-hero__photo{border-radius:999px 999px 0 0}
[data-image="plain"] .sd-hero__photo,[data-image="plain"] .sd-story__photo{border-radius:var(--sd-radius-lg)}

/* header */
.sd-header{z-index:40}
.sd-header__bar{display:flex;align-items:center;gap:.75rem;min-height:4.25rem;padding-block:.5rem}
.sd-brand{display:inline-flex;align-items:center;gap:.6rem;min-height:44px;min-width:0;text-decoration:none}
.sd-brand__logo{width:40px;height:40px;object-fit:cover;border-radius:var(--sd-radius);flex:none}
.sd-brand__name{font-size:clamp(1.1rem,4.6vw,1.5rem);line-height:1.05}
.sd-nav{display:none}
.sd-nav ul{display:flex;gap:1.75rem}
.sd-nav a{display:inline-block;padding:.8rem 0;font-weight:600;font-size:.95rem;text-decoration:none;border-bottom:2px solid transparent}
.sd-nav a:hover{border-bottom-color:currentColor}
.sd-header__end{display:flex;align-items:center;gap:.5rem;margin-left:auto}
.sd-header__end .sd-btn{min-height:2.75rem;padding:.45rem 1rem;font-size:.92rem;box-shadow:none}
.sd-drawer{position:relative}
.sd-drawer summary{width:2.75rem;height:2.75rem;display:grid;place-items:center;cursor:pointer;list-style:none;border:max(1px,var(--sd-border-w)) solid var(--t-strong);border-radius:var(--sd-radius);font-size:1.25rem}
.sd-drawer summary::-webkit-details-marker{display:none}
.sd-drawer__panel{position:absolute;right:0;top:calc(100% + .6rem);width:min(19rem,calc(100vw - 2.5rem));padding:.5rem;background:var(--sd-surface);color:var(--sd-ink);border:max(1px,var(--sd-border-w)) solid var(--sd-line-strong);border-radius:var(--sd-radius-lg);box-shadow:0 18px 40px -16px rgba(20,17,15,.45);--t-ink:var(--sd-ink);--t-bg:var(--sd-surface);--t-strong:var(--sd-line-strong);--t-focus:var(--sd-ink)}
.sd-drawer__panel li a:not(.sd-btn){display:block;padding:.85rem .9rem;font-weight:600;text-decoration:none}
.sd-drawer__panel li a:not(.sd-btn):hover{background:var(--sd-tint)}
.sd-drawer__panel .sd-btn{width:100%;margin-top:.4rem;min-height:3rem}
.sd-chip{display:inline-flex;align-items:center;gap:.4rem;padding:.3rem .7rem;font-size:.8rem;font-weight:700;line-height:1.3;background:var(--sd-tint-accent);color:var(--sd-ink);border-radius:999px}
@media (min-width:900px){.sd-nav{display:block;margin-left:auto}.sd-nav+.sd-header__end{margin-left:1.25rem}.sd-drawer{display:none}}
/* marquee: a signboard strip of facts over a coloured bar */
.sd-ticker{display:flex;flex-wrap:wrap;justify-content:center;gap:.1rem 1.4rem;padding:.5rem 1.25rem;background:var(--sd-accent);color:var(--sd-on-accent);font-size:.74rem;font-weight:800;letter-spacing:.12em;text-transform:uppercase;line-height:1.4}
.sd-ticker li+li::before{content:"\25C6";margin-right:1.4rem;font-size:.6em;vertical-align:.2em}
.sd-ticker li:nth-child(n+3){display:none}
@media (min-width:640px){.sd-ticker li:nth-child(n+3){display:list-item}}
.sd-header--marquee .sd-header__end .sd-btn{display:none}
@media (min-width:520px){.sd-header--marquee .sd-header__end .sd-btn{display:inline-flex}}
/* masthead: a centred wordmark between rules */
.sd-masthead__meta{display:flex;justify-content:space-between;gap:1rem;padding:.75rem 0;font-size:.72rem;font-weight:600;letter-spacing:.14em;text-transform:uppercase;color:var(--t-muted);border-bottom:1px solid var(--t-line)}
.sd-masthead__row{position:relative;display:flex;justify-content:center;align-items:center;padding:1.1rem 3.5rem}
.sd-header--masthead .sd-brand{justify-content:center;text-align:center}
.sd-header--masthead .sd-brand__name{font-size:clamp(1.55rem,6.4vw,2.7rem)}
.sd-header--masthead .sd-header__end{position:absolute;right:0;top:50%;transform:translateY(-50%);margin:0}
.sd-header--masthead .sd-header__end .sd-btn{display:none}
.sd-header--masthead .sd-nav{border-block:1px solid var(--t-line)}
.sd-header--masthead .sd-nav ul{justify-content:center;gap:2.75rem}
.sd-header--masthead .sd-nav a{font-size:.76rem;letter-spacing:.16em;text-transform:uppercase;padding:.95rem 0}
@media (min-width:900px){.sd-header--masthead .sd-nav{display:block;margin:0}.sd-header--masthead .sd-header__end .sd-btn{display:inline-flex}.sd-masthead__row{padding-inline:12rem}}
/* orderbar: stays with the customer */
.sd-header--orderbar{position:sticky;top:0;border-bottom:1px solid var(--t-line)}
.sd-header--orderbar .sd-header__bar{min-height:4rem}
.sd-header--orderbar .sd-chip{display:none}
@media (min-width:720px){.sd-header--orderbar .sd-chip{display:inline-flex}}

/* hero */
.sd-hero{overflow:hidden}
main>.sd-hero{padding-block:clamp(2.25rem,6vw,5rem) var(--sd-section-gap)}
.sd-hero__title{font-size:var(--sd-hero-size);text-wrap:balance}
.sd-hero__title[data-len="medium"]{font-size:calc(var(--sd-hero-size)*.8)}
.sd-hero__title[data-len="long"]{font-size:calc(var(--sd-hero-size)*.64)}
.sd-hero__sub{font-size:clamp(1.08rem,2.3vw,1.3rem);line-height:1.5;max-width:34rem}
.sd-hero__grid{display:grid;gap:2.25rem}
.sd-hero__copy{display:grid;gap:1.4rem;align-content:start;min-width:0}
.sd-hero__side{min-width:0}
.sd-hero__photo{aspect-ratio:4/3}
.sd-eyebrow{margin-bottom:1rem}
.sd-hero__copy .sd-eyebrow{margin-bottom:0}
.sd-board{background:var(--sd-surface);color:var(--sd-ink);padding:1.25rem 1.25rem .75rem;border:max(1px,var(--sd-border-w)) solid var(--sd-ink);border-radius:var(--sd-radius-lg);--t-mark:var(--sd-primary-ink);--t-focus:var(--sd-ink)}
.sd-board__label{margin-bottom:.4rem}
.sd-leader{display:flex;align-items:baseline;gap:.6rem;padding:.6rem 0;font-weight:700;border-bottom:1px solid var(--sd-line)}
.sd-leader__dots,.sd-row__dots{flex:1;min-width:1rem;border-bottom:2px dotted currentColor;opacity:.35;transform:translateY(-.28em)}
.sd-board .sd-price{color:var(--sd-primary-ink)}
.sd-board .sd-link{margin-top:.25rem;font-size:.95rem}
.sd-motif{display:none}
[data-motif="checker"] .sd-motif{display:block;position:absolute;inset:auto 0 0 0;height:24px;background:repeating-conic-gradient(var(--sd-accent) 0 25%,var(--sd-band) 0 50%) 0 0/24px 24px}
/* signboard: the headline is the sign */
.sd-hero--signboard .sd-hero__title{color:var(--t-mark)}
.sd-hero--signboard .sd-hero__grid{margin-top:1.75rem}
.sd-hero--signboard .sd-hero__side{display:grid;gap:1.5rem}
.sd-hero--signboard .sd-board{box-shadow:7px 7px 0 var(--sd-accent)}
[data-motif="checker"] main>.sd-hero--signboard{padding-bottom:calc(var(--sd-section-gap) + 24px)}
@media (min-width:900px){.sd-hero--signboard .sd-hero__grid{grid-template-columns:minmax(0,1fr) minmax(0,25rem);gap:4rem;align-items:start;margin-top:2.5rem}.sd-hero--signboard .sd-board{transform:rotate(-1.4deg)}}
/* editorial: copy beside an arch or the menu index */
.sd-hero--editorial .sd-hero__sub{color:var(--t-muted)}
.sd-index{border-top:1px solid var(--t-strong)}
.sd-index .sd-board__label{padding:1rem 0 .25rem}
.sd-index ol{counter-reset:idx}
.sd-index li{display:flex;align-items:baseline;gap:1rem;padding:.95rem 0;border-bottom:1px solid var(--t-line)}
.sd-index li::before{counter-increment:idx;content:counter(idx,decimal-leading-zero);font-size:.72rem;font-weight:600;letter-spacing:.1em;color:var(--t-muted)}
.sd-index__name{font-size:clamp(1.4rem,3.4vw,1.9rem);flex:1}
.sd-index__n{font-size:.8rem;color:var(--t-muted);white-space:nowrap}
.sd-hero__facts{display:grid;gap:.6rem;margin-top:clamp(2rem,5vw,3.5rem);padding-top:1.25rem;border-top:1px solid var(--t-line);font-size:.95rem}
.sd-hero__facts li{display:flex;align-items:center;gap:.6rem}
.sd-hero__facts .sd-ico{color:var(--t-mark)}
.sd-hero--editorial .sd-hero__photo{aspect-ratio:4/5}
@media (min-width:900px){.sd-hero--editorial .sd-hero__grid{grid-template-columns:minmax(0,1.2fr) minmax(0,.8fr);gap:clamp(3rem,7vw,6rem);align-items:center}.sd-hero__facts{grid-template-columns:repeat(3,1fr)}}
/* counter: the dishes are in the first screen */
.sd-chips{display:flex;flex-wrap:wrap;gap:.5rem}
.sd-hero--counter .sd-hero__copy{gap:1.1rem}
.sd-hero--counter .sd-hero__sub{color:var(--t-muted)}
.sd-hero--counter .sd-board__label{margin-bottom:.75rem;color:var(--t-muted)}
@media (min-width:900px){.sd-hero--counter.sd-sec .sd-hero__grid,.sd-hero--counter .sd-hero__grid{grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:3.5rem;align-items:center}.sd-hero--counter .sd-rail{grid-auto-flow:row;grid-template-columns:1fr 1fr;overflow:visible;margin:0;padding:0}}

/* dish cards and the rail */
.sd-rail{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(13.5rem,74%);gap:.85rem;overflow-x:auto;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch;margin-inline:-1.25rem;padding:.25rem 1.25rem 1rem;scrollbar-width:thin}
.sd-dish{display:flex;flex-direction:column;min-width:0;background:var(--sd-bg);color:var(--sd-ink);border:max(1px,var(--sd-border-w)) solid var(--sd-line);border-radius:var(--sd-radius-lg);overflow:hidden;scroll-snap-align:start;--t-focus:var(--sd-ink)}
[data-tone="page"] .sd-dish{background:var(--sd-surface)}
[data-border="ink"] .sd-dish{border-color:var(--sd-ink)}
[data-shadow="soft"] .sd-dish{box-shadow:0 1px 2px rgba(20,17,15,.05),0 10px 26px -18px rgba(20,17,15,.35)}
.sd-dish__photo{aspect-ratio:4/3}
.sd-dish__body{display:flex;flex-direction:column;gap:.2rem;flex:1;padding:1rem 1rem .25rem;min-width:0}
.sd-dish__cat{font-size:.7rem;font-weight:700;letter-spacing:.1em;text-transform:uppercase;color:var(--sd-muted)}
.sd-dish__name{font-weight:700;font-size:1.06rem;line-height:1.25}
.sd-dish__desc{font-size:.9rem;line-height:1.45;color:var(--sd-muted)}
.sd-dish__foot{display:flex;align-items:center;justify-content:space-between;gap:.75rem;padding:.5rem .6rem .6rem 1rem}
.sd-dish .sd-price{font-size:1.1rem}
.sd-dish__order{display:inline-flex;align-items:center;gap:.35rem;min-height:2.75rem;padding:0 .95rem;margin-left:auto;background:var(--sd-primary);color:var(--sd-on-primary);border-radius:var(--sd-radius);font-weight:700;font-size:.9rem;text-decoration:none}
@media (min-width:900px){.sd-rail{grid-auto-columns:minmax(15rem,1fr)}}

/* featured */
.sd-wrap--bleed{overflow:visible}
.sd-tiles{display:grid;gap:1.25rem}
.sd-tile{display:grid;gap:.6rem;align-content:start;padding:1.5rem;background:var(--sd-surface);color:var(--sd-ink);border:max(1px,var(--sd-border-w)) solid var(--sd-line-strong);border-radius:var(--sd-radius-lg);box-shadow:var(--sd-shadow);--t-focus:var(--sd-ink)}
.sd-tile__n{font-size:2.6rem;color:var(--sd-primary-ink);line-height:1}
.sd-tile__name{font-size:clamp(1.5rem,3.4vw,2rem)}
.sd-tile__desc{color:var(--sd-muted);font-size:.96rem}
.sd-tile__foot{display:flex;align-items:center;justify-content:space-between;gap:1rem;margin-top:.4rem;padding-top:.6rem;border-top:1px solid var(--sd-line)}
.sd-tile__foot .sd-price{font-size:1.3rem}
.sd-tile__photo{aspect-ratio:4/3;margin:-1.5rem -1.5rem .5rem}
@media (min-width:760px){.sd-tiles{grid-template-columns:repeat(3,1fr)}.sd-tiles[data-count="2"],.sd-tiles[data-count="4"]{grid-template-columns:repeat(2,1fr)}}
.sd-ledger{border-top:1px solid var(--t-strong)}
.sd-ledger__row{display:grid;gap:.5rem;padding:1.4rem 0;border-bottom:1px solid var(--t-line)}
.sd-ledger__name{display:block;font-size:clamp(1.6rem,4.4vw,2.5rem)}
.sd-ledger__desc{display:block;margin-top:.4rem;color:var(--t-muted);max-width:36rem}
.sd-ledger__end{display:flex;align-items:center;justify-content:space-between;gap:1.5rem}
.sd-ledger__end .sd-price{font-size:1.25rem;color:var(--t-mark)}
@media (min-width:760px){.sd-ledger__row{grid-template-columns:1fr auto;align-items:end;gap:2rem}.sd-ledger__end{justify-content:flex-end}}

/* menu */
.sd-cats ul{display:flex;gap:.5rem;overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none;padding:.15rem 0}
.sd-cats ul::-webkit-scrollbar{display:none}
.sd-cats a{display:inline-flex;align-items:center;min-height:2.75rem;padding:0 1.05rem;white-space:nowrap;font-weight:700;font-size:.92rem;text-decoration:none;border:max(1px,var(--sd-border-w)) solid var(--t-line);border-radius:var(--sd-radius)}
[data-radius="round"] .sd-cats a{border-radius:999px}
.sd-cats a:hover{border-color:var(--t-ink)}
.sd-cats a[aria-current="true"]{background:var(--t-ink);color:var(--t-bg);border-color:var(--t-ink)}
.sd-menu .sd-wrap>.sd-cats{margin-bottom:2rem}
.sd-cat__title{display:flex;align-items:baseline;justify-content:space-between;gap:1rem}
.sd-cat__n{font-family:var(--sd-font-body);font-size:.76rem;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--t-muted);white-space:nowrap}
.sd-row{display:flex;align-items:baseline;gap:.6rem;min-height:3.25rem;padding:.8rem 0;color:inherit;text-decoration:none}
.sd-row__main{display:flex;flex-direction:column;gap:.15rem;min-width:0;max-width:75%}
.sd-row__name{font-weight:700;line-height:1.3}
.sd-row__desc{font-size:.9rem;line-height:1.45;color:var(--t-muted)}
.sd-row .sd-price{color:var(--t-mark);font-size:1.05rem}
.sd-row__go{display:inline-flex;align-self:center;color:var(--t-muted)}
a.sd-row:hover .sd-row__name{text-decoration:underline;text-decoration-thickness:2px;text-underline-offset:.2em}
.sd-menu__foot{display:flex;justify-content:center;margin-top:clamp(2rem,5vw,3.5rem)}
.sd-menu__foot .sd-btn{width:100%}
@media (min-width:600px){.sd-menu__foot .sd-btn{width:auto}}
/* board: the price board over the counter */
.sd-menu--board .sd-menu__body{display:grid;gap:2.25rem}
.sd-menu--board .sd-cat__title{font-size:clamp(1.7rem,4.6vw,2.3rem);color:var(--t-mark);padding-bottom:.5rem;border-bottom:3px solid var(--t-mark)}
.sd-menu--board .sd-rows li+li .sd-row{border-top:1px dashed var(--t-line)}
@media (min-width:860px){.sd-menu--board .sd-menu__body{display:block;columns:2;column-gap:4rem}.sd-menu--board .sd-cat{break-inside:avoid;margin-bottom:2.75rem}}
/* editorial: a printed, numbered menu */
.sd-menu--editorial .sd-cat{display:grid;gap:.75rem;padding:1.75rem 0;border-top:1px solid var(--t-strong)}
.sd-menu--editorial .sd-cat__side{display:flex;align-items:baseline;gap:.9rem}
.sd-menu--editorial .sd-cat__num{font-size:.76rem;font-weight:600;letter-spacing:.12em;color:var(--t-muted)}
.sd-menu--editorial .sd-cat__title{display:block;font-size:clamp(1.7rem,4vw,2.3rem);flex:1}
.sd-menu--editorial .sd-row__dots{border:0}
.sd-menu--editorial .sd-rows li+li .sd-row{border-top:1px solid var(--t-line)}
.sd-menu--editorial .sd-row__name{font-size:1.08rem;font-weight:600}
.sd-menu--editorial .sd-row .sd-price{font-family:var(--sd-font-display);font-weight:var(--sd-display-weight);font-size:1.3rem;color:var(--t-ink)}
@media (min-width:860px){.sd-menu--editorial .sd-cat{grid-template-columns:15rem minmax(0,1fr);gap:3.5rem;padding:2.5rem 0}.sd-menu--editorial .sd-cat__side{display:grid;gap:.5rem;align-content:start;position:sticky;top:2rem;align-self:start}}
/* cards: an order button on every dish */
.sd-menu--cards .sd-cats{position:sticky;top:var(--sd-sticky-top,0px);z-index:20;background:var(--t-bg);border-block:1px solid var(--t-line);margin-bottom:1.5rem}
.sd-menu--cards .sd-cats ul{padding:.6rem 1.25rem;width:min(100%,75.5rem);margin-inline:auto}
[data-header="orderbar"] .sd-menu--cards .sd-cats{--sd-sticky-top:4rem}
.sd-menu--cards .sd-cat{scroll-margin-top:8.5rem}
.sd-menu--cards .sd-cat+.sd-cat{margin-top:2.25rem}
.sd-menu--cards .sd-cat__title{font-size:clamp(1.4rem,3.4vw,1.8rem);margin-bottom:.9rem;justify-content:flex-start}
.sd-cards{display:grid;gap:.7rem}
.sd-cards .sd-dish:not(.has-photo){flex-direction:row;align-items:center}
.sd-cards .sd-dish:not(.has-photo) .sd-dish__body{padding:.9rem 0 .9rem 1rem}
.sd-cards .sd-dish:not(.has-photo) .sd-dish__foot{gap:.75rem;padding:.55rem .6rem .55rem .5rem}
.sd-cards .sd-dish__cat{display:none}
@media (min-width:680px){.sd-cards{grid-template-columns:repeat(2,1fr);gap:.9rem}}
@media (min-width:1080px){.sd-cards{grid-template-columns:repeat(3,1fr)}}

/* promo */
main>.sd-promo{padding-block:1.6rem}
.sd-promo__card{display:grid;gap:.9rem;align-items:center}
.sd-promo__label{display:inline-flex;align-items:center;gap:.5rem;font-size:.78rem;font-weight:800;letter-spacing:.14em;text-transform:uppercase}
.sd-promo__text{font-size:clamp(1.3rem,3.2vw,1.9rem);line-height:1.15;text-wrap:balance}
[data-case="upper"] .sd-promo__text{line-height:1.02}
.sd-promo__detail{margin-top:.35rem;color:var(--t-muted);font-size:.95rem}
@media (min-width:860px){.sd-promo__card{grid-template-columns:auto minmax(0,1fr) auto;gap:2rem}}
main>.sd-promo--ticket{padding-block:clamp(2rem,5vw,3.5rem)}
.sd-promo--ticket .sd-promo__card{position:relative;padding:1.5rem 1.75rem;background:var(--t-bg);color:var(--t-ink);border:2px dashed var(--t-ink);border-radius:var(--sd-radius-lg)}
.sd-promo--ticket .sd-promo__card::before,.sd-promo--ticket .sd-promo__card::after{content:"";position:absolute;top:50%;width:26px;height:26px;margin-top:-13px;border-radius:50%;background:var(--sd-bg);border:2px dashed var(--sd-on-accent)}
.sd-promo--ticket .sd-promo__card::before{left:-14px}
.sd-promo--ticket .sd-promo__card::after{right:-14px}

/* story */
.sd-story__grid{display:grid;gap:1.75rem}
.sd-story__grid .sd-head{margin-bottom:0}
.sd-story__body{display:grid;gap:var(--sd-flow);max-width:40rem;font-size:1.08rem}
.sd-story__body p:first-child{font-size:1.2rem;line-height:1.55}
.sd-story__photo{aspect-ratio:4/3}
.sd-pull{font-size:clamp(1.7rem,4.6vw,3rem);line-height:1.12;text-wrap:balance;margin-top:1.1rem}
[data-case="normal"] .sd-pull{line-height:1.15}
.sd-story__lead{min-width:0}
@media (min-width:900px){.sd-story__grid{grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:clamp(3rem,7vw,6rem);align-items:start}.sd-story--columns .sd-story__photo{grid-column:1/-1}}

/* gallery */
.sd-gallery__grid{display:grid;grid-template-columns:repeat(2,1fr);gap:.6rem}
.sd-gallery__grid .sd-figure{aspect-ratio:1;border-radius:var(--sd-radius)}
.sd-gallery__grid li:first-child{grid-column:span 2}
.sd-gallery__grid li:first-child .sd-figure{aspect-ratio:16/10}
@media (min-width:760px){.sd-gallery__grid{grid-template-columns:repeat(4,1fr);gap:.9rem}.sd-gallery__grid li:first-child{grid-row:span 2}.sd-gallery__grid li:first-child .sd-figure{aspect-ratio:auto;height:100%}}
.sd-gallery--strip .sd-gallery__grid{grid-auto-flow:column;grid-auto-columns:minmax(14rem,70%);grid-template-columns:none;overflow-x:auto;scroll-snap-type:x mandatory;padding-bottom:.75rem}
.sd-gallery--strip .sd-gallery__grid li{grid-column:auto;grid-row:auto;scroll-snap-align:start}
.sd-gallery--strip .sd-gallery__grid .sd-figure,.sd-gallery--strip .sd-gallery__grid li:first-child .sd-figure{aspect-ratio:4/5;height:auto}
@media (min-width:760px){.sd-gallery--strip .sd-gallery__grid{grid-auto-columns:minmax(16rem,1fr)}}

/* reviews */
.sd-reviews__list{display:grid;gap:1.25rem}
.sd-review{margin:0;display:grid;gap:.75rem;align-content:start;height:100%}
.sd-review blockquote{margin:0;font-size:1.1rem;line-height:1.5}
.sd-review__by{font-weight:700;font-size:.92rem}
.sd-review__by::before{content:"\2014\00a0"}
.sd-review__mark{width:2rem;height:2rem;color:var(--t-mark)}
.sd-review__mark svg{width:100%;height:100%;fill:currentColor}
.sd-stars{display:flex;gap:.15rem;color:var(--t-mark);font-size:1rem}
.sd-stars .is-off{opacity:.25}
@media (min-width:820px){.sd-reviews__list{grid-template-columns:repeat(3,1fr);gap:2rem}.sd-reviews__list[data-count="1"]{grid-template-columns:minmax(0,40rem)}.sd-reviews__list[data-count="2"],.sd-reviews__list[data-count="4"]{grid-template-columns:repeat(2,1fr)}}
.sd-reviews--quotes .sd-review{padding-top:1.25rem;border-top:1px solid var(--t-strong)}
[data-case="normal"] .sd-reviews--quotes blockquote{font-family:var(--sd-font-display);font-weight:500;font-size:clamp(1.2rem,2.4vw,1.45rem);line-height:1.35;letter-spacing:-.01em}
.sd-reviews--wall .sd-review{padding:1.4rem;background:var(--sd-surface);color:var(--sd-ink);border:2px solid var(--sd-ink);box-shadow:6px 6px 0 var(--sd-ink);border-radius:var(--sd-radius-lg);--t-mark:var(--sd-primary-ink)}
@media (min-width:820px){.sd-reviews--wall li:nth-child(odd) .sd-review{transform:rotate(-1deg)}.sd-reviews--wall li:nth-child(even) .sd-review{transform:rotate(.8deg) translateY(.6rem)}}

/* hours */
.sd-hours__row{display:grid;gap:.75rem;justify-items:start}
.sd-hours__big{font-size:calc(var(--sd-heading-size)*1.45);text-wrap:balance}
.sd-hours__big[data-len="medium"]{font-size:calc(var(--sd-heading-size)*1.05)}
.sd-hours__big[data-len="long"]{font-size:calc(var(--sd-heading-size)*.78);line-height:1.15}
.sd-hours__note{color:var(--t-muted)}
.sd-hours--plaque .sd-hours__row{justify-items:center;text-align:center}
[data-motif="checker"] .sd-hours--plaque{border-block:12px solid transparent;border-image:repeating-linear-gradient(90deg,var(--sd-accent) 0 12px,var(--sd-band) 0 24px) 12}
main>.sd-hours--inline{padding-block:0}
.sd-hours--inline .sd-hours__row{padding-block:1.5rem;border-block:1px solid var(--t-line)}
.sd-hours--inline .sd-hours__big,.sd-hours--inline .sd-hours__big[data-len]{font-size:clamp(1.4rem,3.4vw,2rem)}
@media (min-width:760px){.sd-hours--inline .sd-hours__row{grid-template-columns:auto 1fr auto;align-items:baseline;gap:2rem}}

/* location */
.sd-location__grid{display:grid;gap:2rem}
.sd-location__info{display:grid;gap:1.1rem;align-content:center;min-width:0}
.sd-location__info .sd-head{margin-bottom:0}
.sd-location__address{display:grid;font-size:clamp(1.2rem,2.6vw,1.5rem);font-weight:600;line-height:1.4}
.sd-location__note{color:var(--t-muted)}
.sd-location__hours,.sd-location__phone{display:flex;align-items:center;gap:.6rem;font-weight:600;min-height:44px;text-decoration:none}
.sd-location__phone:hover{text-decoration:underline}
.sd-location__map{min-height:20rem;border:max(1px,var(--sd-border-w)) solid var(--t-strong);border-radius:var(--sd-radius-lg);overflow:hidden;background:var(--sd-tint);box-shadow:var(--sd-shadow)}
.sd-location__map iframe{display:block;width:100%;height:100%;min-height:20rem;border:0}
.sd-location__grid.is-card .sd-location__address{font-family:var(--sd-font-display);font-weight:var(--sd-display-weight);font-size:clamp(1.5rem,4vw,2.4rem);line-height:1.2;letter-spacing:var(--sd-display-tracking)}
@media (min-width:900px){.sd-location__grid{grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:clamp(2.5rem,6vw,5rem)}.sd-location__grid.is-card{grid-template-columns:1fr}.is-card .sd-location__info{grid-template-columns:minmax(0,5fr) minmax(0,7fr);column-gap:clamp(2.5rem,6vw,5rem);align-content:start}.is-card .sd-location__info>.sd-head{grid-row:1/span 6}.is-card .sd-location__info>:not(.sd-head){grid-column:2}}

/* delivery and how to order */
.sd-delivery__row{display:grid;gap:1.25rem;align-items:center}
.sd-delivery__text{margin-top:.5rem;font-size:clamp(1.15rem,2.6vw,1.45rem);font-weight:700;line-height:1.35;max-width:40rem}
.sd-delivery__note{display:flex;align-items:center;gap:.6rem;margin-top:1.5rem;font-weight:600}
main>.sd-delivery--band{padding-block:clamp(2rem,5vw,3.25rem)}
@media (min-width:760px){.sd-delivery__row{grid-template-columns:1fr auto;gap:3rem}}
.sd-steps{display:grid;gap:1rem;counter-reset:none}
.sd-step{display:grid;gap:.35rem;padding:1.25rem;background:var(--t-card);border:max(1px,var(--sd-border-w)) solid var(--t-line);border-radius:var(--sd-radius-lg)}
.sd-step__n{width:2.5rem;height:2.5rem;display:grid;place-items:center;margin-bottom:.4rem;font-size:1.2rem;background:var(--sd-primary);color:var(--sd-on-primary);border-radius:var(--sd-radius)}
[data-radius="round"] .sd-step__n{border-radius:50%}
.sd-step h3{font-weight:700;font-size:1.1rem}
.sd-step p{color:var(--t-muted);font-size:.96rem}
@media (min-width:760px){.sd-steps{grid-template-columns:repeat(3,1fr)}}

/* questions */
.sd-faq__grid{display:grid;gap:1rem}
.sd-faq__list{min-width:0}
details.sd-qa{border-bottom:1px solid var(--t-line)}
details.sd-qa:first-child{border-top:1px solid var(--t-strong)}
details.sd-qa summary{display:flex;align-items:center;justify-content:space-between;gap:1rem;min-height:3.5rem;padding:.9rem 0;font-weight:700;font-size:1.06rem;cursor:pointer;list-style:none}
details.sd-qa summary::-webkit-details-marker{display:none}
details.sd-qa summary .sd-ico{transition:transform .2s ease;color:var(--t-mark)}
details.sd-qa[open] summary .sd-ico{transform:rotate(180deg)}
details.sd-qa p{padding:0 2.5rem 1.2rem 0;color:var(--t-muted);max-width:42rem}
dl.sd-faq__list{display:grid;gap:1.75rem;margin:0}
div.sd-qa{padding-top:1.1rem;border-top:1px solid var(--t-strong)}
div.sd-qa dt{font-weight:700;font-size:1.1rem;line-height:1.35}
div.sd-qa dd{margin:.5rem 0 0;color:var(--t-muted)}
@media (min-width:900px){.sd-faq__grid{grid-template-columns:minmax(0,4fr) minmax(0,8fr);gap:clamp(2.5rem,6vw,5rem);align-items:start}.sd-faq__grid .sd-head{position:sticky;top:6rem}dl.sd-faq__list{grid-template-columns:repeat(2,1fr);gap:2.25rem 3rem}}

/* closing call to order */
.sd-cta__grid{display:grid;gap:1.75rem;align-items:end}
.sd-cta__title{font-size:calc(var(--sd-heading-size)*1.3);text-wrap:balance}
.sd-cta__title[data-len="long"]{font-size:var(--sd-heading-size)}
.sd-cta__body{margin-top:.9rem;font-size:1.15rem;max-width:34rem}
.sd-cta--split .sd-cta__grid{padding-block:.5rem}
@media (min-width:900px){.sd-cta__grid{grid-template-columns:minmax(0,1fr) auto;gap:4rem}.sd-cta__grid .sd-cta-row{justify-content:flex-end}}

/* footer */
.sd-footer{padding-block:clamp(2.75rem,6vw,4.5rem) 2rem;font-size:.95rem}
.sd-footer__top{display:grid;gap:2.25rem}
.sd-footer__name{font-size:clamp(1.6rem,4.4vw,2.3rem)}
.sd-footer__line{margin-top:.75rem;color:var(--t-muted);max-width:26rem}
.sd-footer__col h2{margin-bottom:.5rem;font-size:.74rem;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:var(--t-muted)}
.sd-footer__col li{padding:.3rem 0;max-width:22rem}
.sd-footer__col a{display:inline-block;padding:.35rem 0;text-decoration:none}
.sd-footer__col a:hover{text-decoration:underline}
.sd-footer__pay{display:flex;flex-wrap:wrap;gap:.4rem}
.sd-footer__pay li{padding:.25rem .65rem;border:1px solid var(--t-line);border-radius:var(--sd-radius);font-size:.82rem;font-weight:600}
.sd-footer__social{display:flex;gap:.5rem;margin-top:1.1rem}
.sd-footer__social a{display:grid;place-items:center;width:2.75rem;height:2.75rem;border:1px solid var(--t-line);border-radius:var(--sd-radius);font-size:1.15rem}
.sd-footer__legal{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.5rem 1.5rem;margin-top:2.5rem;padding-top:1.25rem;border-top:1px solid var(--t-line);font-size:.84rem;color:var(--t-muted)}
.sd-footer__legal a{display:inline-flex;align-items:center;min-height:44px;text-underline-offset:.25em}
.sd-footer__legal>span{display:block;padding-block:.7rem}
[data-fab="bar"] .sd-footer{padding-bottom:6.5rem}
@media (min-width:820px){.sd-footer__top{grid-template-columns:minmax(0,1.5fr) repeat(3,minmax(0,1fr));gap:3rem}[data-fab="bar"] .sd-footer{padding-bottom:2rem}}
.sd-footer--minimal .sd-footer__top{justify-items:center;text-align:center;grid-template-columns:1fr}
.sd-footer--minimal .sd-footer__brand{display:grid;justify-items:center}
.sd-footer--minimal .sd-footer__col ul{display:flex;flex-wrap:wrap;justify-content:center;gap:.25rem 1.5rem}
.sd-footer--minimal .sd-footer__col li{max-width:none}
.sd-footer--minimal{border-top:1px solid var(--t-line)}
.sd-footer--minimal .sd-footer__legal{justify-content:center;text-align:center}

/* the WhatsApp action that follows the customer */
.sd-fab{position:fixed;z-index:50;background:transparent;padding:0;right:max(.75rem,env(safe-area-inset-right));bottom:max(.75rem,env(safe-area-inset-bottom));transition:transform .25s ease,opacity .25s ease}
.sd-fab__btn{display:inline-flex;align-items:center;justify-content:center;gap:.6rem;min-height:3.5rem;padding:0 1.4rem;background:var(--sd-primary);color:var(--sd-on-primary);border-radius:var(--sd-radius);font-weight:800;text-decoration:none;box-shadow:0 12px 30px -10px rgba(20,17,15,.55);--t-focus:var(--sd-ink)}
.sd-fab__btn .sd-ico{font-size:1.35rem}
[data-shadow="hard"] .sd-fab__btn{border:2px solid var(--sd-ink);box-shadow:4px 4px 0 var(--sd-ink)}
[data-case="upper"] .sd-fab__btn{text-transform:uppercase;letter-spacing:.06em;font-size:.94rem}
[data-radius="round"] .sd-fab__btn{border-radius:999px}
.sd-fab--bar{left:max(.75rem,env(safe-area-inset-left))}
.sd-fab--bar .sd-fab__btn{width:100%}
.sd-fab--bar[data-rest]{transform:translateY(160%);opacity:0;pointer-events:none}
@media (min-width:820px){.sd-fab--bar{left:auto}.sd-fab--bar .sd-fab__btn{width:auto}.sd-fab--bar[data-rest]{transform:none;opacity:1;pointer-events:auto}}
.sd-fab--bubble .sd-fab__btn{width:3.75rem;height:3.75rem;min-height:0;padding:0;border-radius:50%;background:var(--sd-wa);color:#fff}
.sd-fab--bubble .sd-fab__btn .sd-ico{font-size:1.75rem}
.sd-fab--bubble .sd-fab__label{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}

@media (prefers-reduced-motion:reduce){.sd *,.sd *::before,.sd *::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
@media print{.sd-fab,.sd-drawer,.sd-cats{display:none!important}}
"""
