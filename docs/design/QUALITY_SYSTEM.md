# Quality system for generated sites

A week of one-off fixes on agp.binaapp.my (mustard prices on a red brand, a
spice strip covering the hero CTA, map buttons clipped out of sight, a
call link rendered as bare text, three full-width level blocks on a phone)
had one cause: the model writes the layout, and every layout bug is found
by a human looking at a screenshot. This document is the plan to replace
that with a system: code owns layout, a gate owns "does it render right",
a golden suite owns "did we regress", and the create page owns "did the
merchant give us what a good site needs".

## Stage 1 — Deterministic sections (`app/services/sections/`)

**What.** Every structural section is rendered by code from the merchant's
data: nav, hero (photo or solid), options strip (spice levels), info
banners (free refill, charges), menu slot (filled by the existing
`menu_fidelity` block), coming soon, about, and when the merchant supplied
them a promotion band, a photo gallery, testimonials and questions (see
"Optional sections" below), location (address card + the
`binaapp-maps-slot` the worker fills), contact (CTAs + `binaapp-contact-slot`),
footer. The model contributes exactly two things:

- **Theme** — through the existing design plan (Pass 1): palette, display
  and body fonts, and a style variant (`soft`, `outline`, `editorial`)
  derived from the plan's direction or the merchant's style chip.
  `sections/theme.py` repairs every token for contrast once (text and the
  primary read on both surfaces, `on_primary` reads on the primary) and
  emits one stylesheet. The primary is the plan's accent, never the
  darkened secondary.
- **Copy** — one small JSON call (`sections/copy.py`): kicker, headline,
  sub-headline, menu lead, about title + 1–3 paragraphs, tagline, contact
  lead. Hard length caps, tags stripped, and any field that carries a fact
  the brief does not (an RM amount, a phone number, a founding year, a
  rating) falls back to deterministic copy built from the merchant's own
  sentences.

**Composer v2 (2026-12).** The sections are the same; what the code can
now carry out of the plan is much wider, so two merchants in the same
vertical no longer get the same page in different colours:

- *The plan decides the layout.* A validated `layout` block
  (`align: left|center`, `tone: bold|quiet`, `surface: soft|outline|editorial`)
  plus `hero_treatment`, `type.scale` and `type.display_weight` reach the
  page (`theme_from_plan`). Unknown values fall back to what the direction
  implies; the merchant's style chip still outranks the plan's surface.
- *Three heroes.* `cover` (copy over a scrimmed photo), `split` (copy on
  the page colour, the photo framed beside it) and the photo-less solid
  hero, which shows up to three of the merchant's own items and prices in
  a card. No photo always means the solid hero.
- *Every colour is precomputed.* `derived_colours()` mixes tints, lines,
  the order pill, the contact band and the footer ink in Python and checks
  each text/fill pair for AA. No `color-mix()`: the gate reads rgb only.
  A brand colour too light for text (signboard yellow) is still used for
  fills through `--accent-fill`.
- *A repaint stays coherent.* Because those colours are precomputed,
  `theme_patcher.apply_theme` (Design Studio, the light/dark guard) calls
  `refresh_colour_tokens` after it rewrites the base tokens: the derived
  ones are recomputed and contrast-checked exactly as a fresh build would
  write them. Without it a new palette would sit on the old palette's tints.
- *Fonts load.* The Google Fonts link asks only for weights the family
  serves (`served_weights`); single-weight display faces (Archivo Black,
  Instrument Serif) used to be requested at 700/800 and silently fell back
  to a system font.
- *Phone navigation.* A `<details>` drawer with every page link; the
  WhatsApp button stays in the bar, and a long shop name wraps instead of
  being cut with "…".
- *The menu reads like a menu.* `render_menu_block(layout="smart")`:
  photographed items are cards, the rest a two-column price list, long
  photo menus become thumbnail rows on a phone, and menus with three or
  more categories get jump links. Every item still appears exactly once.
  The default layout (freeform pages, already-published sites) is unchanged.
- *Rhythm.* Menu, coming-soon, about, gallery, testimonials, questions and
  location alternate between the page colour and the surface colour; the contact section is a full-width
  band in the plan's tone; the footer closes on its own row.
- *Copy.* A stricter brief (a headline is a promise, not the shop's name;
  no filler openers), headings are never cut with "…" (kept whole within
  30% of the limit, else the fallback), and the footer line is always a
  finished sentence.

Pages carry `<meta name="generator" content="binaapp-composer v2"
data-variant data-hero data-align data-tone>`. Existing published sites
are not rewritten; they take the new design when regenerated. The gate's
photo-free hero repair handles all three compositions, and the gate's own
calibration page (`scripts/gate_calibration.py`) is now built by the
composer with real photo slots instead of being patched together.
Pinned by `tests/test_composer_v2.py`.

**Studio looks (2026-12).** Thirty-seven complete page dressings on top of the
same sections (`sections/studio.py`, `sections/studio_signature.py`, `sections/studio_depth.py`), for the feel of an agency-built
site: display type at poster scale, a floating navigation pill, pill
buttons with a round arrow, numbered sections, whole-colour bands, a band
of the merchant's words under the hero, a wordmark the width of the page
in the footer, and motion as the page is scrolled. Each look takes the
pieces that suit it (`quiet` takes almost none).

| Look | Feel | Furniture of its own |
|---|---|---|
| `grand` | heritage roastery, poster | condensed capitals, cover photo that drifts slower than the page, brand-colour word band, about band in the second colour |
| `atelier` | orchard, patisserie, salon | centred display serif, arched photos, a turning seal with the shop's initial |
| `lab` | clinic, firm | light serif or grotesk, a soft wash with two rings, panels instead of cards, no word band |
| `console` | security, industry, tech | ruled grid, mono labels, bracketed numbers, registration marks, a mono ticker |
| `index` | studio, gallery, boutique | grey paper, hairlines, tiny mono labels, the name alone as a giant running band |
| `resort` | lodge, residence, fine dining | headline centred over the photograph, a hairline frame inset on every photo, small tracked buttons, Roman-numeral sections |
| `gazette` | newspaper, edition, storyteller | double-rule masthead, headline between rules, heads numbered "No. 01", two-column story with a drop cap, an ink contact band |
| `sprint` | racing, logistics, sport | slanted capitals, parallelogram buttons, hazard stripes, a fast accent band, `//` section numbers in the label face |
| `block` | street food, neighbourhood, brand kit | every section a rounded colour tile, hero and contact in the second colour, round number badges, a sticker seal |
| `quiet` | Nordic kitchen, perfumer, lab | small type, wide margins, hairlines between sections, text-link second button, no band, no wordmark |
| `raw` | streetwear, record shop, zine | 2px ink borders on everything, label-face capitals, boxed numbers, buttons that invert, an ink ticker |
| `dial` | watches, jewellery, spa, plated food | round photographs in a ring of minute marks, one mark that goes round in a minute, subdial section numbers |
| `plate` | crafts, plants, heirloom recipes | mounted photographs with paper corners, headings in the left margin, "Fig. 1" numbers, the story down a dated line, no band |
| `cinema` | photographers, weddings, retro eateries | black bars round a full photograph or a perforated strip at 2.39:1, film-leader numbers, prices and hours as credits |
| `atlas` | tours, boats, food trucks | contour lines, a map-framed photograph, sections as numbered stops on a dotted route |
| `pulse` | gyms, classes, juice bars, developers | a dot field and a turning ring, a ruler with a playhead on every section, beating bars in the band |
| `window` | computer repair, sweets, streetwear | every section a window with a title bar on a dotted desktop, the photo window lying over the headline window |

Twenty more are **drawn in depth** (`sections/studio_depth.py`): the first
screen has perspective, layers at different distances that slide past
each other with the pointer, and pieces with a thickness. All of it is
CSS 3D (`perspective`, `rotateX/Y`, `translateZ`, layered parallax): no
WebGL, no 3D model, no extra request.

| Look | Feel | The depth in it |
|---|---|---|
| `orbit` | classes, toys, travel, apps | the photo as a small round world, a tilted orbit ring, a moon that goes round it |
| `frost` | laundries, aircon, dental, detailing | cut corners, a frosted pane floating in front of the photo, a colour block behind it, drifting flecks |
| `fluid` | sportswear, juice, sauces | the photo inside a slowly changing blob, outlined blobs at two other depths |
| `expand` | studios, launches, showrooms | the photo lies back in perspective and rises upright as the page is scrolled |
| `iso` | toys, bento, kits | the photo as the top tile of a stack seen from above, tiles with a real edge |
| `stage` | one hero product: skincare, watches, cakes | the photo turning a few degrees on a round podium with rings under a light |
| `hud` | drones, CCTV, gaming, 4x4 | a cut-cornered frame, scan lines, brackets floating in front of the photo |
| `relic` | crafts, heritage food, gold | carved capitals, a stepped frieze, fluted columns either side of the photo |
| `cosmos` | SaaS, solar, web3 | three layers of stars at three distances, a planet's lit edge under the photo |
| `dune` | retreats, farms, villas | the photo as a sun setting behind two ridges that move at different speeds |
| `saga` | bookshops, themed venues, artisan bakers | the photo in a pointed arch, two deeper arches behind it, mist over their feet |
| `thread` | tailors, batik, gifts | three stitched swatches that fan apart with the pointer, a thread and a button down the page |
| `aura` | wellness, audio, lounges | the photo afloat over a blurred turning glow, arcs of sound either side |
| `gloss` | supplements, sweets, beauty | the photo in a glossy capsule, one bead in front of it and one behind |
| `beam` | IT, data, night food streets | a floor grid running to the horizon, slanted beams, the photo coming closer on scroll |
| `wall` | galleries, photographers, plated food | the photo framed, mounted and hung on a wall that turns with the pointer, a floor beneath, no band |
| `echo` | agencies, print shops, burger joints | letters and the photo with a hard coloured side that swings round with the pointer |
| `prism` | digital studios, dessert bars, card shops | a gradient-edged card that tilts in the hand, a sheen crossing it, glass wedges either side |
| `slab` | architects, roasters, makers | the photo as a tall standing slab with a visible side, swaying on a six-column ruled grid, no band |
| `tier` | firms, halls, tiered cakes | the photo on a flight of steps that each shift a little less than the one above |

- *How the depth is driven.* A second small script (`#binaapp-depth-js`,
  added to these looks only) writes the pointer position (`--mx`, `--my`,
  -1…1) and the scroll progress of the first screen (`--sy`, 0…1) onto
  `.bs-hero`. All three rest at 0 in the stylesheet, so a page whose
  script never runs shows the same composition standing still. A picture
  the scroll brings upright or closer starts that way unless the script
  has set `html.bs-d`. The pointer is followed only on
  `(hover: hover) and (pointer: fine)`; a phone gets the composition and
  the slow keyframe motion. Nothing moves under `prefers-reduced-motion`.

- *How a page gets one.* 135 studio directions (`STUDIO_DIRECTIONS`, each
  with a `look`) join the library, so Auto can pick them and they answer
  to the existing style chips through their tags. The new **Studio
  Premium** chip (`design_style: "studio"`) narrows the plan to them. A
  plan may also name a look as its `layout.surface`. `variant_for`:
  the direction's look, else (under Studio Premium) the plan's surface,
  else `index`. A look fixes its own alignment and tone.
- *Drawn from references, not copied.* The directions were drawn while
  studying four batches of award-level reference sites (the fourth, twenty
  immersive 3D sites, gave the looks drawn in depth). Each
  is an original in a style family: no direction carries another brand's
  name, mark, artwork or exact palette, and the WebGL scenes, 3D models
  and game-like navigation those sites are built around are outside what
  a composed page does: the depth looks are their CSS-only relatives.
- *Only the merchant's words.* The word band repeats the business name and
  the menu's category names, never an item name (the item-integrity check
  counts those) and is `aria-hidden` + `data-binaapp-not-item`. The seal
  prints the name and the town. Nothing here is written by a model.
- *Motion is an enhancement.* The hidden "before" states exist only under
  `html.bs-m`, a class the page's own script (`#binaapp-studio-js`) sets
  after checking `prefers-reduced-motion` and `IntersectionObserver`;
  any script error, a print, or a page shorter than the screen shows
  everything. The headline is split into words for its rise and given
  back as plain text afterwards. The box that is observed is never the
  one that is clipped (a fully clipped box never intersects).
- *The gate sees the settled page.* `visual_gate.render` and the critique
  render with `reduced_motion="reduce"`. The decorative word band is the
  one thing the two text walkers skip (it clips its own text and runs off
  both edges by design).
- *Tight display type and the overlap check.* A display line set tighter
  than the face's drawn height spills past its line box, and the gate
  counts that spill as text printed over its neighbour. `CONTENT_HEIGHT`
  holds each display face's measured height; `--h-spill` gives headings
  exactly that much clearance. A new display font needs an entry there.
- *A house page is byte-for-byte unchanged* (golden baselines hold).

Pinned by `tests/test_studio_looks.py`.

**Optional sections (2026-12).** Four more sections, each present only
when the merchant gave the material for it and each showing that material
as given (amounts are written like every other price on the page:
`reformat_prices` turns "RM5" into "RM5.00"). No model writes any of them,
so the page mode's rule holds: nothing on the page is invented.

| Section | Appears when | Source |
|---|---|---|
| Promotion band (`#promo`, under the hero) | the merchant typed a promotion, or their story states one | `promo_text` on the request, else `brief_facts.extract_promos(description)` (first offer, with the "sah sehingga…" sentence that follows it). The design brief is never read for facts. |
| Gallery (`#gallery`) | 2 or more uploaded photos that nothing else uses | `gallery_photos`: uploads minus the hero, the about photo, the logo, item photos (attached or named after an item), posters, and every generated image. Shown for the counts the grids are drawn for (2, 3, 4, 5, 6, 8; seven uploads show six). |
| Testimonials (`#testimonials`) | the merchant supplied at least one | `testimonials` on the request (create form, MCP), then quotes in the story in the explicit `Testimoni: "…" - Nama` form. At most 6. A quote is shown whole or not at all; stars only when a rating was given; a name only when one was given. Praise elsewhere in the story is never promoted to a testimonial. |
| Questions (`#faq`, above the location) | 3 or more real answers exist | `faqs_for`: the merchant's own `S:/J:` (or `Q:/A:`) pairs first, then how to order (WhatsApp number), hours, address, payment methods, delivery, and the charge / refill / spice-level sentences from the brief. A fact that was not given has no question. Native `<details>` rows, no script. |

Layout follows the page's surface, alignment, tone and colour mode like
every other section. The gallery, testimonials and questions join the
alternating bands. The desktop bar keeps its four links; the phone drawer
and the footer list every section. The promotion band has its own
contrast-checked pair (`--promo-bg`, `--promo-fg`: the accent, shifted a
shade when neither white nor near-black text would read on it), and it is
recomputed on a repaint with the other derived colours.

Where the merchant fills these in: the create page has an optional
"Promosi & testimoni" card (`frontend/src/lib/socialProof.ts` builds the
request fields); the MCP tool `start_website_generation` takes
`testimonials` and `promotion`; gallery photos are uploads left without an
item name. `POST /api/generate/start` accepts `testimonials`
(`[{text, name?, rating?}]`) and `promo_text`, and both are kept in the
job's `input_payload`. Pinned by `tests/test_optional_sections.py`.

**Who writes the plan and the copy.** glm-5.4 first whenever a Z.ai key is
set (the plan at `reasoning_effort: high`, the copy at `low`), each under
its own time limit that never exceeds 60% of the step, then DeepSeek, then
the library plan / fallback copy. A request for several plans in one reply
(the style previews) reasons at `low` inside a longer step: three plans at
`high` ran past 40s when measured, 16-37s at `low`. glm-5.4's contract is
`thinking: {type: "enabled"}` plus a separate `reasoning_effort`
(`low|high|max`); the older `thinking.type` values are rejected with a 400.

**Flag.** `BINAAPP_PAGE_MODE=deterministic` (default) composes;
`BINAAPP_PAGE_MODE=freeform` runs the previous model-writes-everything
pipeline with all its guards, untouched. Multi-style previews are composed
too: one copy call, then each plan's theme on the same sections, so the
preview the merchant picks is what the final build renders.

**What it removes.** For composed pages none of the layout guards run
(hero-strip docking, spice-level compaction, call-link styling, map-slot
unclipping, w-full margin fixes, hierarchy repairs, nav-contrast JS):
there is no model-written layout to repair. The validator still runs
(validate only, never a model "repair" rewrite); brief-fact, branding,
SEO and quality-floor passes still run as safety nets.

**Modules.** `spec.py` (SiteSpec from the request + brief facts),
`theme.py` (tokens + CSS), `copy.py` (prompt, parse, fallback),
`render.py` (section renderers; every CTA is icon + label), `compose.py`
(document assembly, section order per vertical). Wired in
`ai_service.generate_website` (`_generate_composed`) and
`generate_plan_variants`.

## Stage 2 — Visual QA gate (`app/services/visual_gate.py`)

**What.** Before a page reaches the merchant, render it in Playwright at
390 px and 1280 px with the floating WhatsApp button and widgets injected
(the gate sees the page the customer sees), screenshot both, and check:

- no horizontal overflow (`scrollWidth > innerWidth`) at either width;
- no element overlapping the hero CTAs, and nothing overlapping the
  floating WhatsApp button (viewport rects at scroll 0 and at the CTA);
- no clipped text (`scrollWidth > clientWidth` on text elements with
  `overflow: hidden`, or text wider than its box);
- contrast ≥ 4.5:1 on every text node (computed colour vs. the effective
  background, images counted as dark);
- every `<img>` loads. The page is walked a screen at a time, every image
  is made eager, awaited (up to `VISUAL_GATE_IMAGE_WAIT_MS`) and
  **decoded** before the screenshot: the first live agp screenshot showed
  every menu card as an empty box, because a `decoding="async"` image had
  loaded but not been drawn. A download that failed is broken (dropped);
  one still arriving is slow (`images_drawn`, soft — never dropped);
- every CTA button has an icon and a label;
- the map iframe is visible with both buttons when an address was given.

Then `qwen3-vl-plus` answers three questions at once:

1. **The page**, as overlapping slices of the mobile screenshot (1400 px
   tall, 250 px shared with the next, up to 10 slices — a 10,000 px page is
   covered to the end): overlapping, tilted, cut-off or unreadable elements.
   A cut-off, an overlap or unreadable text fails the gate only when the
   browser measured the same kind of problem too (see "The numbers overrule
   the picture" below). Back-to-back slices cut mamak's menu cards in two
   and the model failed a good page for "cut off at the bottom edge".
2. **Each menu card's own photo** (one crop per card, after its name)
   against its own name. A mismatch drops that photo. On the full page the
   model blamed agp's burger hero on all seven cards ("same burger photo
   used") and seven good photos were dropped.
3. **The hero photo against the business** (name, type, brief, items). A
   mismatch swaps in the photo-free hero (`bs-hero-solid` for a composed
   page; a freeform hero loses its photo and takes the primary colour).

A deterministic check always wins over the model's opinion where they
disagree.

**On failure.** Auto-fix through the existing guards (contrast guard,
broken-image fix, overflow fixes, strip docking) and re-render once; if
still failing, regenerate once — with the first build's images
(`generate_website(reuse_images=response.image_bundle)`: a composed page
redoes only plan, copy and composition, ~20 s instead of the 4–5 minute
image phase), its progress reported in the 93–98 % band; if still failing, the job fails with a merchant-facing
"Sila cuba lagi" and a `VISUAL_GATE_FAIL` log line carrying the check
names. `VISUAL_GATE_MODE=enforce|warn|off` (default `enforce`; `warn` for
sandboxes with no network). Never ship a page that fails the gate.

**Outputs.** Gate report on `generation_jobs.validation.visual_gate`; the
mobile screenshot uploaded (Cloudinary) and its URL on the job row, for
the create page's preview step (stage 4) and the golden suite (stage 3).

### Gate audit: what the gate did not measure (2026-11-10)

`scripts/gate_calibration.py` plants **22 known design defects**, one at a
time, on a good page (composed agp with a hero photo, card photos and the
widgets) and runs the gate on each. Before the audit the gate caught **7 of
22**. It now catches 22 of 22, repairs the 13 it has a fix for, and raises
nothing on the clean page. The script runs in the golden CI workflow and in
`tests/test_gate_calibration.py`: a check that stops firing fails the job,
and `test_every_check_has_a_planted_defect` fails when a check is added
without a planted defect.

| check | tier | planted defect | fix |
|---|---|---|---|
| `hero_text_legible` | hard | white hero text on a pale photo, no scrim | darker scrim (composed) or a backing on the text |
| `text_readable_size` | hard | a paragraph at 9px | 12.5px on that element |
| `tap_targets` | hard | order buttons 13px tall (phone) | 40px minimum on that element |
| `no_overlapping_text` | hard | two lines printed on each other | the later one back in flow |
| `images_not_distorted` | hard | card photos squashed, not cropped | `object-fit:cover` |
| `no_empty_sections` | hard | a heading with nothing under it | the section is hidden |
| `no_junk_text` | hard | `RMundefined`, `{{placeholder}}` | none (regenerate) |
| `hero_cta_unobstructed`, `contrast_aa` | hard | covered / faint on **desktop only** | as on the phone |
| `no_duplicate_photos` | soft | one photo on three dishes | first card keeps it |
| `links_work` | soft | "Lihat menu" → a section that is not there | reported |
| `no_blank_bands` | soft | 1100px of nothing mid-page | reported |
| `images_sharp` | soft | a 48px image across a card | reported |
| `heading_structure` | soft | a second H1 | reported |
| `primary_action_above_fold` | soft | headline and buttons below the first screen | reported |

The calibration also checks the **repairs**: after `auto_fix` the planted
defect's check must pass and no other check may get worse. Its first run
found the contrast fix writing `p{color:#757575}` (one faint line turned
every paragraph grey, white hero text included) and the tap-target fix
covering 20 of 32 buttons. Every targeted rule now uses a selector that
matches only the element that failed.

Hard = broken, and the gate can fix it (or nobody should ever see it).
Soft = reported and fixed where possible, never a reason to fail a build.
`VISUAL_GATE_SOFT_CHECKS=name,name` demotes any check to soft without a
deploy: the valve for a check that starts failing good pages.

**One reviewer opinion never fails a build.** Each high-severity issue from
the page review gets a second look at its own slice
(`CONFIRM_RUBRIC`) and counts only when that look confirms it; an issue
with no slice named, or no second answer, is not confirmed. Measured checks
are unaffected.

**The numbers overrule the picture.** Today's gate was re-run over the five
real production pages of 2026-11-08 (real models, real AI photos). Four
passed. On Ayam Gepuk Panglima the reviewer reported that the spice-level
tags overlapped the cards below and that the form labels were too faint
(“approx. 2.8:1”), and confirmed both on its second look. Neither was true:
the tags sit clear of the cards and the labels are dark on cream; every
measured check passed. A second opinion from the same model is not
independent evidence. So for the three kinds of report the browser can
measure, the measurement decides (`MEASURED_FOR_KIND`):

| reviewer says | counts only when one of these measured checks failed too |
|---|---|
| cut-off | `no_clipped_text`, `no_horizontal_overflow` |
| overlap | `no_overlapping_text`, `hero_cta_unobstructed`, `floating_button_unobstructed` |
| unreadable / low contrast | `contrast_aa`, `hero_text_legible`, `text_readable_size` |

A report the measurements do not back is kept in the report as low severity
with a note, logged, and never fails the build. "Tilted" and "other" have no
measurement and stay with the reviewer and its second look. After the
change all five real pages pass.

**Design score.** The page review also returns `design.score` (1–10: visual
hierarchy, spacing, consistency, completeness) and the weakest point. It is
stored on the job, logged, averaged in the weekly summary, and never gates.

**Pages rebuilt outside the create flow.** `/api/v1/websites/generate` and
`/{id}/regenerate` (the make-good rebuild) shipped pages the gate never
saw. They now run `gate_and_repair`: gate → auto-fix → re-gate, the better
page is saved, and nothing is blocked (the merchant already has a page). A
page that still fails is logged (`VISUAL_GATE_FAIL path=… shipped=yes`) and
alerts the operator (`gate_warning`).

**The merchant's own changes.** An editor save (`PUT /websites/{id}`) and a
design-studio theme change publish straight to the live site. Both now
start `watch_page` in the background: the measured checks only (no
reviewer), one browser at a time, at most one run per site per minute
(`VISUAL_GATE_WATCH_INTERVAL_SECONDS`). The page is never changed and the
save never waits; a hard failure is logged (`VISUAL_GATE_WATCH`) and alerts
the operator (`gate_watch`). Not covered: hero-video patches (a
deterministic swap of the hero media).

## Stage 3 — Golden suite (`backend/tests/golden/`, `scripts/golden_run.py`)

Five fixture merchants: ayam gepuk (agp), mamak, kek, salon, kedai
telefon. `golden_run.py` generates each end to end (job worker semantics:
compose/generate → widgets → gate), writes `site.html`, both screenshots,
the gate report and the `verify_site_menu` checks, and diffs the mobile
screenshot against the stored baseline (pixel diff image kept as a CI
artifact; the diff is for eyes, the gate and the structural checks are
pass/fail, because copy varies between runs).

Workflow `.github/workflows/golden.yml`: nightly (live when the repository's
Actions secrets hold the model keys: `QWEN_API_KEY`, `DEEPSEEK_API_KEY`, and
`ZAI_API_KEY` or `STABILITY_API_KEY`; otherwise offline with a warning on
the run, because until 2026-11-11 a "live" run with no keys built offline
pages and reported success; a live run started by hand with no keys now
refuses to start) and on every PR that touches `backend/app/services/**`,
`backend/scripts/**`, `backend/tests/golden/**` (offline: no keys, library
theme + fallback copy — still the exact composed layout, still the full
gate). A failing golden job blocks merge once `golden` is added to the
branch protection's required checks (a repo setting, not code).

## Stage 4 — Create-page guards (`frontend/src/app/create/`)

- Multi-line paste into the business-name box routes to the bulk menu
  parser (the name box keeps the first line only when it is not a menu).
- Subdomain auto-suggested from the business name (slug), checked live
  against `GET /api/subdomain/check/{sub}`, with the existing typo warning.
- Hero upload that looks like a poster or menu board (portrait, or the
  server's text-heavy check via a new `POST /api/image/role`) gets a
  warning and a one-tap "use as menu board instead".
- Generate is blocked, not confirmed, for Restoran/Bakeri with 0 named
  menu items (inline message + scroll to the menu rows).
- "Preview before publish": the publish modal shows the mobile screenshot
  from the gate (job row) and the gate summary before the Publish button
  enables.

## How the stages catch this week's agp bugs

| Bug (commit) | Caught by |
|---|---|
| Mustard `--primary-color` from the darkened secondary (78b3e48) | S1 theme (primary = plan accent, contrast-repaired); S2 contrast check; S3 golden agp |
| Spice strip pinned over the hero CTA on mobile (78b3e48) | S1 options strip is in flow; S2 CTA-overlap check |
| Three full-width level blocks on a phone (260ae5f) | S1 chips row; S2 vision review ("unreadable/cut-off") |
| Map slot clipped, both buttons hidden (4f42ee5) | S1 map box never clips; S2 map-visible check; S3 verify_map |
| Call button rendered as bare text (78b3e48, d2fb3fa) | S1 contact CTA is a styled button; S2 icon+label check |
| Footer "Telefon" on a stray line with a dot (5205a6e) | S1 footer renders contact list deterministically |
| Mobile CTA `w-full ml-4` overflow (65cc5c8) | S1 CSS; S2 overflow check; S3 |
| Brand palette locked to yellow from a descriptive mention (4a37803) | S1 theme from plan only; S3 golden agp baseline colours |
| Outline detection missed near-black borders (dd5659a) | S1 variant is chosen, not detected |
| Brief facts (levels, refill, caj, coming soon) dropped with the menu slot (bf3d72e) | S1 renders them as sections; S3 golden checks |
| Menu photo reused in Tentang Kami (4078b4d) | S1 about photo excludes item photos |
| Missing "Gambar hiasan" label (4078b4d) | S1 hero/about label; S2 vision review |
| Set-meal photo as a whole roast chicken / live roosters (3fa99a3, db0c0ee) | S2 vision review photo-vs-name rubric (removes the photo) |
| Signature card without a badge (3b0554d) | S1 (menu block, unchanged); S3 golden agp |
| Image text check silently "pass (unchecked)" on a 404 model (e941c0e) | S2 logs a model failure as a gate warning; S3 nightly fails if the vision step never answers |
| Burger-and-fries hero on agp (first live build, Standard) | hero prompt from the merchant's dishes, not the direction's example; S2 hero-vs-business check → photo-free hero; S3 `hero_prompt_on_subject` + the burger-hero browser test |
| Seven good agp card photos dropped for the hero's burger | S2 judges each card's own crop against its own name |
| mamak failed for menu cards "cut off" at slice edges | S2 overlapping slices; a cut-off needs the measurements to agree |
| Reviewer failed a good agp page for an overlap and faint labels that were not there, twice | S2 measurements decide cut-off, overlap and readability; the reviewer only reports them |
| "Live" nightly golden run had no model keys and passed on offline pages | S3 live run refuses to start without keys; the nightly says when it is offline |
| Card photos blank in the gate screenshot | S2 waits for every image to load and decode; slow ≠ broken |
| Place name used as the map address (6dd0e9a) | S1 spec uses the resolved address; S3 golden checks the full address |
| Interrupted job left hanging (bff1081) | not a design bug; out of scope |

## Build time

Live agp build on Standard, 2026-11-08 (`TIMING BREAKDOWN`): 362 s of
generation, of which **352 s were images** (8 Z.ai images, one at a time,
~40 s each, the last one cut over to Stability by the 300 s budget), 6 s the
plan, 3 s the copy, 0.01 s the composition; then 47 s in the gate (two
renders and two reviews). mamak: 242 s + a gate regeneration that redid the
whole image phase (304 s). The progress bar's drop from 93 % to 25 % during
that regeneration looked like a worker restart; the logs show one instance,
no restart, memory flat at 185–231 MB of 2 GB.

| step | before | now |
|---|---|---|
| images (8) | 250–352 s (Z.ai serial) | ~80–100 s: two on Z.ai, the rest on Stability in parallel (`IMAGE_PHASE_TARGET_SECONDS`) |
| image checks | ~2 s each, one after another | in parallel (~3 s) |
| plan + copy + compose | ~10 s | ~10 s |
| gate | 30–80 s | ~30–60 s (three reviews at once) |
| gate regeneration | full rebuild, 270–300 s | images reused: plan + copy + compose + gate, ~40–60 s |
| **total** | **7–10 min** | **~2.5–3.5 min** |

## Effort

| Stage | Size | Notes |
|---|---|---|
| 1 Deterministic sections | ~2 days | done in this PR; theme/copy/renderers/compose + wiring + 23 tests |
| 2 Visual gate | ~2 days | Playwright measurement JS, vision call, auto-fix loop, job persistence |
| 3 Golden suite | ~1 day | fixtures, runner, workflow, baselines |
| 4 Create-page guards | ~1.5 days | five guards + preview step + tests |

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `BINAAPP_PAGE_MODE` | `deterministic` | `deterministic` composes pages from data; `freeform` runs the model-writes-everything pipeline and its guards |
| `AI_COPY_TIMEOUT_SECONDS` / `AI_COPY_MAX_TOKENS` / `AI_COPY_TEMPERATURE` | `45` / `900` / `0.7` | the copy step (GLM → DeepSeek flash → Qwen); on timeout the fallback copy ships |
| `AI_COPY_USE_GLM` | `true` | GLM writes the copy first when `ZAI_API_KEY` is set; `false` = DeepSeek first |
| `AI_COPY_GLM_TIMEOUT_SECONDS` / `AI_COPY_GLM_MAX_TOKENS` / `AI_COPY_REASONING_EFFORT` | `25` / `3000` / `low` | GLM's turn inside the copy step (reasoning tokens count against the cap) |
| `AI_DESIGN_PLAN_USE_GLM` | `true` | GLM writes the design plan first when `ZAI_API_KEY` is set; `false` = DeepSeek first |
| `AI_DESIGN_PLAN_GLM_TIMEOUT_SECONDS` / `AI_DESIGN_PLAN_GLM_MAX_TOKENS` / `AI_DESIGN_PLAN_REASONING_EFFORT` | `40` / `6000` / `high` | GLM's turn inside the plan step |
| `AI_DESIGN_PLAN_MULTI_TIMEOUT_SECONDS` / `AI_DESIGN_PLAN_MULTI_GLM_TIMEOUT_SECONDS` / `AI_DESIGN_PLAN_MULTI_REASONING_EFFORT` | `100` / `60` / `low` | the same, when several plans are asked for in one reply (style previews) |
| `GLM_EFFORT_MODELS` / `GLM_REASONING_EFFORT` | `glm-5.4` / `low` | model-name prefixes that take `thinking: enabled` + `reasoning_effort`, and the level used when a call names none |
| `VISUAL_GATE_MODE` | `enforce` | `enforce`: a failing page never ships (auto-fix → regenerate once → fail the job); `warn`: report only; `off`: no browser |
| `VISUAL_GATE_VISION_MODEL` | `qwen3-vl-plus` | the reviewer on DashScope (`QWEN_API_KEY`); GLM-4.5V on Z.ai is the fallback |
| `VISUAL_GATE_RENDER_TIMEOUT_SECONDS` / `VISUAL_GATE_VISION_TIMEOUT_SECONDS` | `40` / `60` | per-render and per-review caps |
| `VISUAL_GATE_VISION_TILES` | `10` | how many slices of the mobile screenshot the reviewer sees |
| `VISUAL_GATE_TILE_HEIGHT` / `VISUAL_GATE_TILE_OVERLAP` | `1400` / `250` | slice height and the part each slice shares with the next |
| `VISUAL_GATE_CARD_PHOTOS` | `16` | menu cards whose photo is judged on its own |
| `VISUAL_GATE_SOFT_CHECKS` | unset | comma-separated check names demoted to soft (reported, never failing a build) |
| `VISUAL_GATE_HERO_TEXT_RATIO` | `3.0` | minimum contrast of hero text against the photo behind it (25th percentile of the pixels) |
| `VISUAL_GATE_VISION_CONFIRM_LIMIT` | `3` | how many high-severity reviewer issues get a second look; the rest are not counted |
| `VISUAL_GATE_NETWORK_IDLE_MS` | `6000` | wait for the network to go quiet before measuring |
| `VISUAL_GATE_IMAGE_WAIT_MS` | `15000` | how long one image may take to arrive before the screenshot |
| `IMAGE_PHASE_TARGET_SECONDS` | `100` | the image phase's target: an image whose turn in the one-at-a-time Z.ai queue would end later goes to Stability at once (parallel, ~5–10 s). `0` = every image waits for Z.ai (the old behaviour; agp's 8 images took 352 s) |
| `ZAI_IMAGE_EXPECTED_SECONDS` | `40` | first guess at one Z.ai image; the build's own measured mean replaces it |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_ALERT_CHAT_ID` | unset | operator alerts (`services/ops_alerts.py`): a build the gate blocked, a start refused with the location question, and a Monday 08:23 MYT weekly summary. Unset = alerts are only logged (`OPS_ALERT …`) |
| `OPS_ALERT_IGNORE_USERS` | unset | comma-separated user ids / emails left out of alerts and the weekly summary (test accounts) |
| `PLAYWRIGHT_CHROMIUM_EXECUTABLE` | unset | a Chromium binary for the gate when Playwright's own download is unavailable |
| `PLAYWRIGHT_BROWSERS_PATH` | Render: `/opt/render/project/src/backend/.playwright-browsers` | where `build.sh` installs the Chromium headless shell. It must be inside the project folder: Render discards anything else between the build and the running service |
| `BROWSER_MIN_FREE_MB` | `450` | free container memory required before Chromium is launched; below it the gate is skipped (`VISUAL_GATE_SKIPPED_MEMORY`) instead of risking an out-of-memory restart |
| `VISUAL_GATE_CHROMIUM_ARGS` | unset | extra Chromium flags, appended to the low-memory set |

**Memory.** The Playwright driver plus the Chromium headless shell peak at
roughly 340–410 MB on the agp page (measured as PSS; the desktop capture is
viewport-only in production, the mobile capture full-page for the vision
review). The Render backend's Starter instance has 512 MB and the app uses
160–255 MB of it, so on Starter the guard skips the gate. Every build logs
`GATE_SELFTEST chromium=… gate=… peak_mb=…` (one gate run on the agp page on
Render's build machine) and every boot logs `VISUAL_GATE_BOOT … -> gate WILL
RUN | will be SKIPPED`.

The gate's verdict lives on `generation_jobs.validation.visual_gate` (checks,
vision verdict, fixes, attempt, `preview_mobile_url` of the mobile
screenshot on Cloudinary) and is returned by `GET /api/generate/status/{job}`
as `visual_gate` + `preview_mobile_url`. A `VISUAL_GATE_FAIL` log line
carries the failing check names; `VISUAL_GATE_UNAVAILABLE` means no browser
could render (the page ships, loudly).
