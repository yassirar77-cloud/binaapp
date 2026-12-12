# BinaApp design review v3

Date: 2026-12-12 · Branch: `claude/determined-brown-jfkwth`

## Summary

This round fixed the measurable defects in BinaApp's composed pages (the
default `BINAAPP_PAGE_MODE=deterministic` path). The floating WhatsApp button
covered prices. The first screen held four or five WhatsApp buttons. Names
wrapped onto three lines, and tap targets were under 24px. Every site used
the same "Pesan" label. The "about" section padded itself with counts of the
page's own menu. All of these are now fixed and checked by a new automated
design QA.

**The design score did not move.** The same reviewer (GLM-5.4 acting as
design director), with the same ten criteria and the same build context,
averages **5.9/10 before and 5.9/10 after**. The target of 8–9/10 was not
reached. Section 3 explains why: the reviewer's remaining complaints are
about page structure (no persistent mobile action, no image slots when
photos are missing), not about the defects fixed here.

## 1. Scores, before and after (same criteria, same reviewer, same context)

Reviewer: `scripts/glm_agent/design_watcher.py`, model `glm-5.4`. Sites:
the five golden fixtures, built offline (no photos, fallback copy) with
`backend/scripts/golden_run.py`. Context given to the reviewer, both runs:
*"Fixture sites were built OFFLINE: no AI or merchant photos, fallback copy,
and map embeds may not load in the screenshot. Missing photos and blank maps
on these are build artefacts, not generator flaws."*

| site | first impr. | hierarchy | type | colour | rhythm | imagery | content | mobile | distinct | polish | **avg** |
|---|---|---|---|---|---|---|---|---|---|---|---|
| agp before | 6 | 7 | 5 | 7 | 6 | 3 | 7 | 5 | 7 | 6 | **5.9** |
| agp after | 7 | 7 | 7 | 7 | 6 | 5 | 7 | 6 | 8 | 6 | **6.6** |
| kedai_telefon before | 6 | 7 | 6 | 6 | 6 | 3 | 5 | 5 | 4 | 5 | **5.3** |
| kedai_telefon after | 5 | 6 | 6 | 5 | 6 | 2 | 4 | 5 | 3 | 5 | **4.7** |
| kek before | 6 | 7 | 7 | 7 | 6 | 5 | 6 | 6 | 5 | 6 | **6.1** |
| kek after | 6 | 7 | 7 | 6 | 6 | 3 | 7 | 6 | 5 | 6 | **5.9** |
| mamak before | 7 | 7 | 7 | 7 | 6 | 4 | 7 | 6 | 6 | 6 | **6.3** |
| mamak after | 7 | 7 | 7 | 7 | 6 | 4 | 8 | 6 | 7 | 6 | **6.5** |
| salon before | 6 | 7 | 6 | 6 | 6 | 4 | 7 | 6 | 5 | 6 | **5.9** |
| salon after | 5 | 7 | 6 | 6 | 5 | 3 | 7 | 6 | 5 | 6 | **5.6** |
| **mean before** | 6.2 | 7.0 | 6.2 | 6.6 | 6.0 | 3.8 | 6.4 | 5.6 | 5.4 | 5.8 | **5.9** |
| **mean after** | 6.0 | 6.8 | 6.6 | 6.2 | 5.8 | 3.4 | 6.6 | 5.8 | 5.6 | 5.8 | **5.9** |

The reviewer's scores move by ±1 between runs on unchanged details (imagery
on kek fell from 5 to 3 with no image change), so differences under a point
per site are noise. Full reviews: [before](design-review-v3/glm-review-before.md),
[after](design-review-v3/glm-review-after.md).

## 2. Measured results (design QA)

New tool: `backend/scripts/design_qa.py`. It opens each built page at 375,
390 and 430px (phone) and 1440px (desktop), scrolls top to bottom with the
production float stack (chat button + WhatsApp float) added, and measures.
Full tables: [before](design-review-v3/design-qa-before.md),
[after](design-review-v3/design-qa-after.md).

At 390px (phone) unless noted:

| check | before (5 sites) | after (5 sites + boutique) |
|---|---|---|
| Floating button on a price, link or button, any scroll position | 9–30 per site | **0** on all sites and all 4 widths |
| WhatsApp buttons visible on the first screen | 5 (phone), 4–5 (desktop) | **2**; mamak desktop **3** (see §5) |
| Item names set on 3+ lines | agp: 6 | **0** |
| Tap targets under 24px (WCAG 2.2 AA 2.5.8) | 8–9 per site | **0** |
| Tap targets under 44px (advisory) | 22–47 per site | 5–8 per site |
| Text below 4.5:1 contrast (WCAG 2.2 AA) | 0 | 0 |
| Horizontal overflow | 0 | 0 |
| Overall | 0/5 pass | 5/6 pass (mamak desktop button count) |

### Floating WhatsApp button

Rule now: the WhatsApp float and the chat button step aside (fade out, stop
taking taps) when they would cover a price, link, button or form field, or
when another WhatsApp button is already on screen. They come back when the
space is clear. The pulsing animation is gone. The rule is added at serve
time too (`middleware/subdomain.py`), so already-published sites get it
without being regenerated.

## 3. Why the score did not move, and what would move it

Reading the "after" reviews, the reviewer's main complaints are:

1. **No persistent mobile order action (all five sites, ranked #1).** The
   order button scrolls away after the hero. This round made it worse in
   one way: the floating WhatsApp button now steps aside instead of covering
   prices, and in the menu, where every row ends in an order link, it is
   aside most of the time. Each menu row is itself a WhatsApp order link
   (whole row tappable), but the reviewer reads the missing float as no
   action. **Proposed next step:** a fixed bottom action bar on phones
   (one full-width button labelled for the trade). It shows once the hero
   button has scrolled away, hides when the closing button is on screen, and
   reserves body padding so it never covers content. This touches the
   WhatsApp float, the production chat widget (`binaapp-chat-btn`) and the
   delivery button (`binaapp-delivery-btn`, bottom-left). Because those are
   live features, I have not made this change without your go-ahead.
2. **Imagery (lowest category, 2–5/10).** The reviewer marks the sample
   pages down for having no photos, despite being told they were built
   offline. Real composed pages do place photos. The live Kopi Senja page
   uses the merchant's own Cloudinary photos in hero, about and menu cards
   (9 images, all load), and AI-made images carry the "Gambar hiasan"
   label (7 labels on that page). No stock photo is presented as the
   business. When a merchant has no photos, the hero is typographic on
   purpose: an empty grey box would be worse. A fair imagery score needs a
   live build with photos, which spends generation quota and so was not run
   (see §7).
3. Smaller notes, not changed: kek's hero card repeats the first three menu
   items; salon's dark theme reads as "night restaurant" to the reviewer;
   salon's two-column service list leaves a gap on desktop.

## 4. Images (Phase 3)

No code change was needed. Verified on the live composed page
nasi-kandar-majid (Kopi Senja): 9 of 9 images load (the grey boxes in a
full-page screenshot were lazy loading, not broken images). They are the
merchant's own uploads, AI-made images are labelled "Gambar hiasan", and no
stock imagery stands in for the business. No new paid image-generation calls
were added.

## 5. Category-specific design (Phase 4)

Each vertical keeps its own theme, typeface and colours (see the fold
screenshots: mamak warm orange/sans, kek cream and green serif, salon dark
with coral, phone shop monochrome, agp neo-brutalist red). What changed per
category is wording and behaviour:

| business | main button | item link | WhatsApp message |
|---|---|---|---|
| Restaurant / mamak / bakery | Pesan di WhatsApp | Pesan | order sentence (unchanged) |
| Salon | Tempah Temujanji / Book an Appointment | Tempah | booking sentence |
| Services / repair | Dapatkan Sebut Harga / Get a Quote | Tanya harga | quote sentence |
| Boutique (clothing) | Beli di WhatsApp | Beli | purchase sentence |
| Other shop | WhatsApp Kami / WhatsApp us | Tanya / Enquire | enquiry sentence |

Two choices that differ from the brief. Restaurants keep "Pesan di WhatsApp"
rather than "Pesan Sekarang", because the label then says where the tap goes
(the reviewer separately criticised buttons that hide that they open
WhatsApp). On bakery pages "Lihat menu" is the second hero button, beside the
order button, not a replacement for it.

A shop the merchant filed as "general" whose price list is mostly repairs
(two or more repair items) gets the quote wording. The merchant's own
business type and its theme are not changed. A boutique sample
(`butik`, general retail, not in the golden suite) was built and passes the
gate and design QA.

## 6. Other fixes found while testing

* **Booking form button contrast.** The submit button faded from the brand
  colour to the accent colour (near-white #F7F7F7 on the salon) under white
  text. It is now the solid brand colour with whichever text colour passes
  4.5:1. The accent colour stays as the button's bottom edge.
* **Menu reconcile removed the closing button.** The menu checker counted
  the new closing WhatsApp button as a stray menu card and deleted it. Fixed
  with a `data-binaapp-not-item` marker.
* **Price alignment.** In list rows, the price sat lower than the item name.
  It now shares the name's first line (measured offset 0px).
* **Promotion button.** It said "Pesan di WhatsApp" a third time. It now
  says "Tuntut Promosi" / "Claim this Offer", and its message names the
  offer.
* **About facts.** "12 pilihan dalam menu / 4 kategori" counted the page's
  own content. Removed. The section only shows facts the merchant gave
  (24h, delivery).
* **Footer** no longer repeats the hero sub-headline as its tagline.

## 7. Tests

| check | result |
|---|---|
| Backend test suite (`pytest tests`) | **3601 passed, 1 skipped** |
| Backend lint (`ruff check .`) | clean |
| Golden suite, offline, visual gate enforced | **5/5 pass** |
| Gate calibration (planted defects) | **22/22 caught, 13/13 repaired, 0 false failures** |
| Design QA (4 widths, 6 sites) | **5/6 pass** (mamak desktop: 3 WhatsApp buttons on first screen) |
| Frontend type-check (`tsc --noEmit`) | clean (frontend unchanged) |
| Frontend tests (`vitest run`) | **419 passed** |
| Frontend lint (`next lint`) | warnings only (existing `<img>` advice) |
| Frontend build (`next build`) | success |

Not run: a live generation with photos (spends merchant quota; needs your
approval).

## 8. Remaining issues

1. No persistent mobile order action (§3.1). This is the biggest remaining
   lever, and it needs your decision because it touches the chat and
   delivery widgets.
2. mamak desktop: 3 WhatsApp buttons on the first screen when a promotion
   sits right under the hero (nav + hero + "Tuntut Promosi"). They now say
   different things, but the QA threshold of 2 was kept as it was.
3. In menus on phones, the floating WhatsApp button is hidden most of the
   time because each row's order link reaches the right edge.
4. Imagery can only be judged on a live build with photos.
5. The production chat button (dark circle) still sits over the hero card's
   edge on phones. It doesn't cover text or links, so it is allowed.
6. Older freeform (non-composed) published sites, e.g. agp in production,
   get only the float rule, not the composed-page fixes.

## 9. Before / after screenshots (390px phone unless noted)

| site | first screen | menu |
|---|---|---|
| agp | ![](design-review-v3/agp-mobile-fold.png) | ![](design-review-v3/agp-mobile-menu.png) |
| kedai_telefon | ![](design-review-v3/kedai_telefon-mobile-fold.png) | ![](design-review-v3/kedai_telefon-mobile-menu.png) |
| kek | ![](design-review-v3/kek-mobile-fold.png) | ![](design-review-v3/kek-mobile-menu.png) |
| mamak | ![](design-review-v3/mamak-mobile-fold.png) | ![](design-review-v3/mamak-mobile-menu.png) |
| salon | ![](design-review-v3/salon-mobile-fold.png) | ![](design-review-v3/salon-mobile-menu.png) |

mamak desktop (1440px): ![](design-review-v3/mamak-desktop-fold.png)

Boutique sample, after only: ![](design-review-v3/butik-mobile-fold-after.png)

## 10. Files changed

Composed page:
* `backend/app/services/sections/render.py`: per-trade CTA labels
  (`wa_cta_label`, `item_cta_label`, `cta_vertical`), promotion button,
  closing menu CTA, about facts, footer tagline, long hero-card names,
  category-bar script
* `backend/app/services/sections/theme.py`: menu rows (whole-row tap, 44px
  targets, price alignment), sticky category bar, nav WhatsApp hidden on
  phones, info/footer link targets, text colour on buttons
* `backend/app/services/site_strings.py`: new labels and hints (ms/en)
* `backend/app/services/whatsapp_prefill.py`: per-trade item messages
* `backend/app/services/menu_fidelity.py`: long-name class, not-an-item marker
* `backend/app/services/ai_service.py`: passes per-trade label and message
  to the menu block

Floating buttons, forms and serving:
* `backend/app/services/templates.py`: float guard (CSS + JS), no pulse,
  booking-form button colours
* `backend/app/middleware/subdomain.py`: adds the float guard to every served
  site

QA:
* `backend/app/services/visual_gate.py`: treats an in-scroller text and a
  stepped-aside float correctly
* `backend/scripts/design_qa.py` (new)
* `backend/scripts/gate_calibration.py`: icon defect targets the hero button

Tests: `test_composer_v2.py`, `test_sections_compose.py`,
`test_optional_sections.py`, `test_booking_form.py`.

Not touched: payments, billing, credits, subscriptions, auth, database
schema, secrets, deployment configuration, AI providers.
