# BinaApp UX round 2

Date: 2026-12-13 · Branch: `claude/ux-round-2` · Base: `main` at `5f08834` (#880)

## Summary

This round changes how the composed pages (`BINAAPP_PAGE_MODE=deterministic`)
behave when used, not just how they look:

- menu rows are one clear tap target;
- the chat bubble gives way to the phone order bar;
- each trade gets one main way to make contact.

It also adds two audits that test the built pages in a real browser:

- `backend/scripts/interaction_qa.py` taps, types, scrolls and submits on
  every page at 375, 390, 430 and 1440 px;
- `backend/scripts/contrast_audit.py` measures text contrast from rendered
  pixels.

The interaction audit found **two real bugs**. Neither would have shown in a
screenshot:

1. **On phones, tapping a menu item's name did nothing.** This bug is
   **live in production since #880.**
   - The row link stretches over the whole row with `::before`.
   - The base menu CSS gives the link `filter:brightness(1.08)` on `:hover`,
     and a tap sets `:hover`.
   - A filter (or a transform) makes the link the containing block of its
     own `::before`. The moment the finger lands, the row-wide overlay
     shrinks to the small button, and the click hits the item's text.
   - Reproduced on the #880 build: the click lands on `.bmf-name` and no
     WhatsApp tab opens.
   - Fixed: no transform or filter on the row link in any state. A test
     pins this.
2. **After the order bar slid away, the chat bubble could stay hidden**
   until the next scroll.
   - The float guard saw the bar's own button under the chat and marked
     the chat "away".
   - It then re-checked only on scroll, and the bar was still mid-slide at
     that moment.
   - Fixed: the guard ignores the bar, and re-checks 320 ms after any
     page-state change (bar up/down, chat open/closed).

**The design score did not move in any meaningful way.**
- Reviewer: GLM-5.4, same ten criteria, same context.
- Five-site average: **5.96 before, 6.14 after (+0.18)**.
- That is inside the reviewer's run-to-run noise of about ±0.5, so it is
  not claimed as an improvement. The improvements claimed here are the
  functional ones, each verified in a browser.

## 1. What changed

| Area | Change | Files |
|---|---|---|
| Menu rows | Grid layout: name, description and price on the left; one outlined "Pesan / Tempah / Get a Quote" button with the WhatsApp mark on the right, at least 44×44 px. The single link stretches over the whole row (≥ 56 px tall). Pressed and focused states fill the button and tint the row. Keyboard focus draws a ring round the whole row. The row's text is taken out of hit-testing, and no transform or filter is allowed on the link (bug 1). | `app/services/sections/theme.py` |
| Floating actions | The chat bubble is hidden while the phone order bar is up, unless the chat is open, and comes back when the bar goes. The WhatsApp float was already hidden under the bar. Safe-area insets are kept on the bar and the float. | `theme.py` |
| Float guard | Ignores the order bar. Re-checks after page-state changes (bug 2). Is versioned: serving a page that was stored with an older guard swaps it for the current one, so already-published sites get the fix without regenerating. | `app/services/templates.py` |
| Order bar | Counts the contact section's WhatsApp ghost button, the form's submit button and the form disclosure as "main actions on screen" (the bar hides while one shows). Only counts elements clear of the header and the bar. Hysteresis at the hero's edge, so a slow scroll does not flicker it. | `app/services/sections/render.py` |
| Contact hierarchy | **Salon and services with a booking form:** the form comes first, with a one-line lead; WhatsApp stays as a secondary (ghost) button. **Restaurant, bakery, shop:** WhatsApp order stays the main action; the booking form stays one tap away behind "Atau isi borang tempahan" / "Or use the booking form". **Phone repair** (no form): WhatsApp "Get a Quote" stays the main action. Nothing was removed: every page keeps every way to make contact it had. | `render.py`, `app/services/site_strings.py` |
| Tests | `tests/test_ux_round2.py` (new, 6 tests). `tests/test_composer_v2.py` counts the form disclosure in the well-formed check. | |
| Audits | `scripts/interaction_qa.py` and `scripts/contrast_audit.py` (both new). | |

Not touched: payments, billing, subscriptions, credits, authentication, AI
integrations, database migrations, deployment configuration.

## 2. Before and after

Before is the #880 build (what production serves); after is this branch.
Both builds are offline (no photos, fallback copy). The production chat
button is added the same way production adds it.

| | |
|---|---|
| Menu at 390 px: rows, bar, floats | ![](mamak-menu-phone.png) |
| Menu row with keyboard focus | ![](mamak-menu-focus.png) |
| Salon contact: booking first | ![](salon-contact-phone.png) |
| Bakery contact: WhatsApp first, form one tap away | ![](kek-contact-phone.png) |
| Menu at 1440 px | ![](mamak-menu-desktop.png) |

## 3. Interaction test results

`backend/scripts/interaction_qa.py` ran on 9 sites at 4 widths:
- the 5 golden fixtures;
- 3 dark-mode variants;
- a boutique.

375, 390 and 430 px run as touch phones; 1440 px runs as desktop.
**Result: 0 failing checks.** Full table: [interaction.md](interaction.md).

| Check | What is done in the browser |
|---|---|
| row_tap | Each row has exactly one interactive element. Row and button are at least 44 px. A finger tap (phones) or click (desktop) on the item's **name** opens `wa.me/60…` with that item in the message. |
| row_keyboard | Tab reaches a menu row, a focus ring is drawn, and Enter opens WhatsApp. |
| wa_links | Every WhatsApp link is `https://wa.me/60…`, opens in a new tab, and has `rel=noopener`. |
| order_bar | Phones: hidden on the first screen. Shown in the menu, with the chat bubble hidden. Its button opens WhatsApp. No flicker on a slow scroll over the hero's edge (≤ 4 class changes). The end of the page is not covered. Back at the top, the chat is as it was on arrival. Desktop: never shown. |
| form | A closed disclosure opens, the form fills in, and submitting opens WhatsApp with the name and message. |
| navigation | Desktop nav links and phone drawer links bring their section into view (the drawer closes). Category chips bring their heading into view. |

The existing design QA (`scripts/design_qa.py`) on the same 9 builds:
- 8 pass;
- mamak (light and dark) fails one check, `wa_buttons_first_view: 3` at
  1440 px. This is pre-existing: the #880 build fails it identically (see
  section 6).

Mobile scrolling is covered by order_bar (slow scroll, page end, top again)
and navigation.

## 4. Contrast results

`backend/scripts/contrast_audit.py` measures text contrast from rendered
pixels:
- 9 variants: 6 light and 3 dark themes;
- at 390 and 1440 px;
- device pixel ratio 2.

For each text element it compares the text's own colour against the colour
behind it. The threshold is 4.5:1, or 3:1 for large text.
**Result: 1262 text elements, 0 below AA.** Full table:
[contrast.md](contrast.md).

The lowest values are all above 4.5:1:

| Site | Group | Contrast |
|---|---|---|
| mamak | small labels | 4.56 |
| butik | descriptions | 4.61 |
| kedai_telefon | descriptions | 4.70 |
| salon | small labels | 4.81 |
| agp | prices / buttons / labels | 4.85 |

Before this audit was trusted, it was checked against planted failures, and
it read them within 0.06 of their true ratios:
- 2.55 measured vs 2.55 true;
- 2.65 vs 2.62;
- 3.48 vs 3.54.

The reviewer wrote that kedai_telefon's body grey is "roughly #9a9a9a" and
too light. The measured lowest description contrast there is 4.70:1, which
passes AA. The reviewer estimates from a compressed screenshot.

## 5. Design scores (GLM-5.4, same ten criteria, same context, same session)

| site | first impr. | hierarchy | type | colour | rhythm | imagery | content | mobile | distinct | polish | **avg** |
|---|---|---|---|---|---|---|---|---|---|---|---|
| agp before | 6 | 7 | 6 | 7 | 5 | 4 | 7 | 6 | 6 | 6 | **6.0** |
| agp after | 6 | 7 | 7 | 7 | 6 | 4 | 8 | 7 | 8 | 6 | **6.6** |
| kedai_telefon before | 6 | 6 | 7 | 6 | 5 | 4 | 6 | 5 | 4 | 5 | **5.4** |
| kedai_telefon after | 6 | 6 | 6 | 5 | 5 | 5 | 7 | 4 | 4 | 5 | **5.3** |
| kek before | 6 | 8 | 7 | 7 | 7 | 3 | 7 | 7 | 6 | 6 | **6.4** |
| kek after | 6 | 7 | 7 | 7 | 6 | 4 | 7 | 6 | 6 | 6 | **6.2** |
| mamak before | 6 | 7 | 7 | 7 | 6 | 3 | 8 | 6 | 6 | 6 | **6.2** |
| mamak after | 7 | 7 | 7 | 7 | 6 | 5 | 7 | 6 | 6 | 6 | **6.4** |
| salon before | 6 | 7 | 6 | 6 | 6 | 3 | 7 | 6 | 5 | 6 | **5.8** |
| salon after | 7 | 7 | 7 | 6 | 6 | 3 | 8 | 7 | 5 | 6 | **6.2** |
| **average** | | | | | | | | | | | **5.96 → 6.14** |

**Scope of the reviews:**
- Reviewer: `scripts/glm_agent/design_watcher.py --scroll-shots`, run on the
  #880 build and this branch's build in the same session.
- The after-review saw an intermediate build of this branch. It differs
  from the final build only in the pressed-state CSS and the focus-ring
  padding, and neither shows in a static screenshot.
- Full reviews: [review-before.md](review-before.md) and
  [review-after.md](review-after.md).

**Reading the scores:**
- Every per-site change is within ±0.6, and the average moved by +0.18.
- The reviewer's own noise is about that size. The previous round reviewed
  a near-identical #880 build (just before #880's last small fixes). Its
  per-site averages differ from this round's "before" by up to 0.5:
  - mamak: 6.7 vs 6.2;
  - salon: 5.3 vs 5.8;
  - agp: 6.4 vs 6.0.

  So these numbers do not show a visual improvement, and none is claimed.
- The reviewer is judging still screenshots. The fixes in this round are
  about what happens when a page is tapped and scrolled, which screenshots
  do not show.

## 6. Remaining issues

**Found by the reviewer and still open** (some are its claims checked against
the pages):

- **No image slots in the layouts.** Imagery scores 3–5 on every site.
  This is a layout-system change (hero media slot, row thumbnails, gallery),
  out of scope for a UX round.
- **Repeated row buttons.** 9–18 identical "Pesan" / "Tempah" / "Get a
  Quote" buttons per page read as noise to the reviewer.
  - They are now visually secondary (outlined), and the page keeps one
    filled main action.
  - Dropping the per-row button would remove the "make the action visible"
    requirement of this round, so it was kept. Worth a design decision.
- **The floats can sit over body text.**
  - The guard steps aside only for links, buttons, fields and prices.
  - On kedai_telefon at 35% scroll, the WhatsApp and chat bubbles sit over
    a testimonial sentence. The text scrolls clear.
  - The reviewer's "four fixed layers at once" is **not** what the page
    does: the bar and the two bubbles are never shown together. Reproduced
    frame by frame.
- **A sticky bar overlaps content above it mid-scroll** (e.g. kedai_telefon's
  Waze button at 65% scroll). Every element can be scrolled clear of it:
  the end of the page is never covered (tested).
- **Three WhatsApp buttons on mamak's first screen at 1440 px.**
  - The nav, the hero and the promo band's own button are all visible;
    the design-QA limit is 2.
  - This is pre-existing: the #880 build fails the same check the same
    way. Every other site and width passes.
  - The promo button carries the promotion's own order message, so it was
    not removed. Options: make the promo's button secondary, or move the
    promo below the fold on desktop.
- **The reviewer's colour notes** (kedai_telefon monochrome, salon's large
  coral contact block) are brand decisions and were not changed. The
  measured contrast passes.

**Limits of this verification:**
- Taps are Chromium touch emulation (Playwright), not physical iOS or
  Android devices. Bug 1 follows from CSS containing-block rules, which
  every engine applies, but it has not been reproduced on a real phone.
- All builds are offline fixtures (no AI copy, no photos).
- No live merchant site was regenerated: that spends merchant quota.
  Already-published pages get the new float guard when served, because the
  guard upgrade runs at serve time. They get the new row and contact CSS
  only when regenerated.

## 7. How to reproduce

```bash
cd backend
export PLAYWRIGHT_CHROMIUM_EXECUTABLE=/opt/pw-browsers/chromium
BINAAPP_PAGE_MODE=deterministic VISUAL_GATE_MODE=enforce python scripts/golden_run.py --mode offline --out /tmp/g
cd scripts && python interaction_qa.py --golden-dir /tmp/g --out /tmp/iqa && cd ..
python scripts/contrast_audit.py --golden-dir /tmp/g --out /tmp/contrast
python -m pytest -q tests
```
