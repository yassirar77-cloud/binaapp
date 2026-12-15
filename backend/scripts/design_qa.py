#!/usr/bin/env python3
"""Design QA: measure what a design review would otherwise eyeball.

For every built site (the output of ``golden_run.py``: ``<dir>/<name>/site.html``)
the page is opened at four widths (375, 390 and 430 px phones, 1440 px
desktop), scrolled from top to bottom, and measured:

    horizontal_overflow   the page is wider than the screen
    float_overlap         a floating button sits on a price, link, button or
                          form field at any scroll position
    wa_buttons_first_view WhatsApp buttons visible at once on the first screen
    name_wrap             an item name set on three or more lines
    price_visibility      a price that is hidden, tiny or below 4.5:1
    contrast              text below WCAG 2.2 AA (4.5:1, 3:1 for large text)
    images                an image that failed to load; an empty image box
    empty_sections        a section with nothing in it
    tap_targets           something to tap smaller than 24 px (WCAG 2.2 AA)

Production serves each page with a chat button stacked under the WhatsApp
float (``middleware/subdomain.py``); ``--chat-stack`` (the default) adds the
same stack so the worst case is the one measured.

    python scripts/design_qa.py --golden-dir golden-out --out design-qa
    python scripts/design_qa.py --golden-dir golden-out --out design-qa --shots

Exit code 1 when any site fails a hard check (everything above except
``tap_targets`` below 44 px, which is reported only).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

VIEWPORTS = [("m375", 375, 812), ("m390", 390, 844), ("m430", 430, 932), ("d1440", 1440, 900)]
HARD_CHECKS = ("horizontal_overflow", "float_overlap", "name_wrap", "price_visibility", "contrast", "images",
               "empty_sections", "tap_targets")
MAX_WA_FIRST_VIEW = 2

# What production adds at serve time when the chat widget is on: the chat
# button owns bottom:24, the WhatsApp float moves above it.
CHAT_STACK = """
(() => {
  if (document.getElementById('binaapp-chat-btn')) return;
  const b = document.createElement('button');
  b.id = 'binaapp-chat-btn'; b.setAttribute('aria-label', 'Chat');
  b.style.cssText = 'position:fixed;bottom:24px;right:24px;width:56px;height:56px;border-radius:50%;background:#16233F;border:0;z-index:9998;display:flex;align-items:center;justify-content:center;box-shadow:0 10px 24px rgba(15,23,42,.3)';
  b.innerHTML = '<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path></svg>';
  document.body.appendChild(b);
  const st = document.createElement('style');
  st.textContent = '#whatsapp-button{bottom:96px!important;right:24px!important}';
  document.head.appendChild(st);
})();
"""

MEASURE_STATIC = r"""
() => {
  const W = window.innerWidth;
  const out = {};
  const shown = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0.05; };
  const txt = (el) => (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim();
  const parse = (s) => { const m = (s || '').match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(',').map(parseFloat); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const blend = (fg, bg) => ({ r: fg.r * fg.a + bg.r * (1 - fg.a), g: fg.g * fg.a + bg.g * (1 - fg.a), b: fg.b * fg.a + bg.b * (1 - fg.a), a: 1 });
  const ratio = (a, b) => { const l1 = lum(a), l2 = lum(b); return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05); };
  // Background under an element: composite solid colours up the tree. A
  // photo or gradient behind the text cannot be judged from CSS: null.
  const bgOf = (el) => { let acc = null;
    for (let e = el; e; e = e.parentElement) { const cs = getComputedStyle(e);
      if (cs.backgroundImage && cs.backgroundImage !== 'none') return null;
      if (e !== el && Array.from(e.children).some(ch => ch !== el && !ch.contains(el) && getComputedStyle(ch).position === 'absolute' && (ch.tagName === 'IMG' || ch.querySelector('img,video')))) return null;
      const c = parse(cs.backgroundColor);
      if (c && c.a > 0) { acc = acc ? blend(acc, c) : c; if (acc.a >= 1) return acc; }
    }
    return acc ? blend(acc, { r: 255, g: 255, b: 255, a: 1 }) : { r: 255, g: 255, b: 255, a: 1 }; };
  const contrastOf = (el) => { const cs = getComputedStyle(el); const fg = parse(cs.color); const bg = bgOf(el);
    if (!fg || !bg) return null; return ratio(fg.a < 1 ? blend(fg, bg) : fg, bg); };

  out.horizontal_overflow = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - W;

  // item names on 3+ lines
  out.name_wrap = [];
  for (const el of document.querySelectorAll('.bmf-name, .bs-hero-card-name')) {
    if (!shown(el)) continue;
    const lh = parseFloat(getComputedStyle(el).lineHeight) || 1;
    const lines = Math.round(el.getBoundingClientRect().height / lh);
    if (lines >= 3) out.name_wrap.push({ text: txt(el).slice(0, 50), lines });
  }

  // prices: present, big enough, readable
  out.prices = 0; out.price_visibility = [];
  for (const el of document.querySelectorAll('.bmf-price, .bs-hero-card-price')) {
    out.prices++;
    const size = parseFloat(getComputedStyle(el).fontSize);
    const c = contrastOf(el);
    if (!shown(el)) out.price_visibility.push({ text: txt(el), why: 'hidden' });
    else if (size < 14) out.price_visibility.push({ text: txt(el), why: `only ${size}px` });
    else if (c !== null && c < 4.5) out.price_visibility.push({ text: txt(el), why: `contrast ${c.toFixed(2)}:1` });
  }

  // text contrast, WCAG 2.2 AA
  out.contrast = []; out.text_checked = 0; const seen = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement; const t = (n.nodeValue || '').trim();
    if (!el || t.length < 2 || seen.has(el)) continue; seen.add(el);
    if (el.closest('script,style,noscript,svg,iframe,#whatsapp-button,#binaapp-chat-btn') || !shown(el)) continue;
    const r = el.getBoundingClientRect(); if (r.width < 2) continue;
    const cs = getComputedStyle(el); const size = parseFloat(cs.fontSize); if (!size) continue;
    const c = contrastOf(el); if (c === null) continue;
    out.text_checked++;
    const large = size >= 24 || (size >= 18.66 && parseInt(cs.fontWeight, 10) >= 700);
    const need = large ? 3 : 4.5;
    if (c < need - 0.01) out.contrast.push({ text: t.slice(0, 40), ratio: +c.toFixed(2), need, size: Math.round(size), color: cs.color });
  }
  out.contrast.sort((a, b) => a.ratio - b.ratio);

  // images
  out.images = [];
  out.image_count = 0;
  for (const img of document.querySelectorAll('img')) {
    if (img.closest('#whatsapp-button')) continue; out.image_count++;
    if (!img.complete || img.naturalWidth === 0) out.images.push({ src: (img.currentSrc || img.src || '').slice(0, 90), why: 'did not load' });
  }
  for (const box of document.querySelectorAll('.bs-hero-media, .bs-about-photo, .bmf-media, .bs-gal-item')) {
    if (!box.querySelector('img,video')) out.images.push({ src: box.className, why: 'empty image box' });
  }

  // sections with nothing in them
  out.empty_sections = [];
  for (const sec of document.querySelectorAll('section, [id$="-slot"]')) {
    const r = sec.getBoundingClientRect(); if (getComputedStyle(sec).display === 'none') continue;
    const hasMedia = !!sec.querySelector('img,video,iframe,form,svg');
    if (sec.tagName === 'SECTION' && r.height > 0 && txt(sec).length < 3 && !hasMedia) out.empty_sections.push({ id: sec.id || sec.className, height: Math.round(r.height) });
    if (sec.tagName !== 'SECTION' && r.height >= 80 && txt(sec).length < 3 && !hasMedia) out.empty_sections.push({ id: sec.id, height: Math.round(r.height) });
  }

  // tap targets (the effective target: an ::before / ::after that stretches the link counts)
  out.tap_targets = []; out.tap_under_44 = 0;
  const targetBox = (el) => { let r = el.getBoundingClientRect(); let w = r.width, h = r.height;
    for (const pseudo of ['::before', '::after']) { const cs = getComputedStyle(el, pseudo);
      if (cs.content && cs.content !== 'none' && cs.position === 'absolute') {
        let host = el.offsetParent || el; const hr = host.getBoundingClientRect(); w = Math.max(w, hr.width); h = Math.max(h, hr.height); } }
    return [w, h]; };
  for (const el of document.querySelectorAll('a[href], button, summary, input:not([type=hidden]), select, textarea, [role=button]')) {
    if (!shown(el)) continue; const r = el.getBoundingClientRect(); if (r.right < 2 || r.left > W - 2) continue;
    const cs = getComputedStyle(el);
    // WCAG 2.5.8 exempts links inside a sentence
    if (el.tagName === 'A' && cs.display === 'inline' && el.parentElement && txt(el.parentElement).length > txt(el).length + 12) continue;
    const [w, h] = targetBox(el); const m = Math.min(w, h);
    if (m < 44) out.tap_under_44++;
    if (m < 24) out.tap_targets.push({ text: (txt(el) || el.getAttribute('aria-label') || el.tagName).slice(0, 30), size: [Math.round(w), Math.round(h)] });
  }
  out.page_height = document.documentElement.scrollHeight;
  return out;
}
"""

# At the current scroll position: which floats are showing, what they sit on,
# and how many WhatsApp buttons are on screen.
MEASURE_SCROLL = r"""
() => {
  const vw = window.innerWidth, vh = window.innerHeight;
  const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 1 && r.height > 1 && cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0.3 && r.bottom > 0 && r.top < vh && r.right > 0 && r.left < vw; };
  const floats = Array.from(document.querySelectorAll('#whatsapp-button, #binaapp-chat-btn, .binaapp-order-button')).filter(el => getComputedStyle(el).position === 'fixed' && vis(el));
  const protectedEls = Array.from(document.querySelectorAll('.bmf-price, .bs-hero-card-price, a[href], button, summary, input, select, textarea'))
    .filter(el => !floats.includes(el) && !el.closest('#whatsapp-button, #binaapp-chat-btn, .binaapp-order-button') && vis(el));
  // prices in free text too
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) { if (/RM\s?\d/.test(n.nodeValue || '') && n.parentElement && vis(n.parentElement) && !protectedEls.includes(n.parentElement)) protectedEls.push(n.parentElement); }
  const hits = [];
  for (const f of floats) { const a = f.getBoundingClientRect();
    for (const el of protectedEls) {
      // the visible box: a link's stretched ::before is its tap area, not its ink
      const b = el.getBoundingClientRect();
      const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left), oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
      if (ox > 2 && oy > 2) {
        // only what is actually under the float in paint order
        const cx = Math.max(a.left, b.left) + ox / 2, cy = Math.max(a.top, b.top) + oy / 2;
        const stack = document.elementsFromPoint(cx, cy);
        if (stack.some(s => s === el || el.contains(s))) hits.push({ float: f.id || f.className, on: ((el.innerText || el.getAttribute('aria-label') || el.tagName) + '').replace(/\s+/g, ' ').trim().slice(0, 40), y: Math.round(window.scrollY) });
      }
    }
  }
  const wa = Array.from(document.querySelectorAll('a[href*="wa.me"], a[href*="api.whatsapp.com"]')).filter(vis)
    .filter(el => { const r = el.getBoundingClientRect(); const cy = (r.top + r.bottom) / 2; return cy > 0 && cy < vh; });
  const labelled = wa.filter(el => !el.classList.contains('bmf-order'));
  return { hits, floats: floats.map(f => f.id || f.className), wa_buttons: labelled.length };
}
"""


def check_site(browser, name: str, html_path: Path, out_dir: Path, *, chat_stack: bool, shots: bool) -> Dict[str, Any]:
    site: Dict[str, Any] = {"site": name, "viewports": {}, "failures": []}
    for vp_name, w, h in VIEWPORTS:
        ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1,
                                  is_mobile=w < 800, has_touch=w < 800, reduced_motion="reduce")
        page = ctx.new_page()
        page.goto(html_path.resolve().as_uri(), wait_until="load")
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        if chat_stack:
            page.evaluate(CHAT_STACK)
        page.wait_for_timeout(500)
        res: Dict[str, Any] = {"float_overlap": [], "wa_buttons_first_view": 0}
        if shots and vp_name in ("m390", "d1440"):
            (out_dir / name).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(out_dir / name / f"{vp_name}-fold.png"))
        total = page.evaluate("document.documentElement.scrollHeight")
        y, step, first = 0, int(h * 0.45), True
        max_wa = 0
        while True:
            page.evaluate(f"window.scrollTo({{top: {y}, behavior: 'instant'}})")
            page.wait_for_timeout(330)  # the guard runs on the next frame; the fade is 200ms
            m = page.evaluate(MEASURE_SCROLL)
            res["float_overlap"].extend(m["hits"])
            if first:
                res["wa_buttons_first_view"] = m["wa_buttons"] + (1 if "whatsapp-button" in m["floats"] else 0)
                first = False
            max_wa = max(max_wa, m["wa_buttons"])
            if shots and vp_name == "m390" and total * 0.28 <= y < total * 0.28 + step:
                page.screenshot(path=str(out_dir / name / "m390-menu.png"))
            if y + h >= total:
                break
            y += step
        page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
        page.wait_for_timeout(250)
        res.update(page.evaluate(MEASURE_STATIC))
        if shots and vp_name in ("m390", "d1440"):
            page.screenshot(path=str(out_dir / name / f"{vp_name}-full.png"), full_page=True)
        site["viewports"][vp_name] = res
        fails = []
        if res["horizontal_overflow"] > 1:
            fails.append(f"horizontal_overflow: {res['horizontal_overflow']}px")
        for key in ("float_overlap", "name_wrap", "price_visibility", "contrast", "images", "empty_sections", "tap_targets"):
            if res[key]:
                fails.append(f"{key}: {len(res[key])} ({json.dumps(res[key][0], ensure_ascii=False)[:140]})")
        if res["wa_buttons_first_view"] > MAX_WA_FIRST_VIEW:
            fails.append(f"wa_buttons_first_view: {res['wa_buttons_first_view']}")
        site["failures"] += [f"{vp_name} {f}" for f in fails]
        ctx.close()
    site["passed"] = not site["failures"]
    return site


def render_md(results: List[Dict[str, Any]]) -> str:
    cols = ["overflow", "float overlap", "WA first view", "3-line names", "prices", "contrast", "images", "empty", "tap <24", "tap <44"]
    L = ["# Design QA", "", "Measured at 375, 390, 430 and 1440 px, scrolling top to bottom with the production float stack "
         "(chat button + WhatsApp float).", ""]
    L += ["| site | viewport | " + " | ".join(cols) + " |", "|---|---|" + "---|" * len(cols)]
    for r in results:
        for vp, v in r["viewports"].items():
            cells = [f"{max(0, v['horizontal_overflow'])}px", len(v["float_overlap"]), v["wa_buttons_first_view"], len(v["name_wrap"]),
                     f"{v['prices'] - len(v['price_visibility'])}/{v['prices']} ok", f"{len(v['contrast'])} of {v['text_checked']}",
                     f"{len(v['images'])} of {v['image_count']}", len(v["empty_sections"]), len(v["tap_targets"]), v["tap_under_44"]]
            L.append(f"| {r['site']} | {vp} | " + " | ".join(str(c) for c in cells) + " |")
    L.append("")
    bad = [r for r in results if not r["passed"]]
    L.append(f"**{len(results) - len(bad)}/{len(results)} sites pass every hard check.**")
    for r in bad:
        L += ["", f"### {r['site']}"] + [f"- {f}" for f in r["failures"]]
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--golden-dir", required=True)
    ap.add_argument("--out", default="design-qa")
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--shots", action="store_true", help="save fold, menu and full-page screenshots")
    ap.add_argument("--no-chat-stack", action="store_true")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sites = [d for d in sorted(Path(a.golden_dir).iterdir()) if (d / "site.html").is_file() and (not a.only or d.name in a.only)]
    if not sites:
        print("no built sites found")
        return 1
    results = []
    with sync_playwright() as p:
        exe = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        for d in sites:
            r = check_site(browser, d.name, d / "site.html", out, chat_stack=not a.no_chat_stack, shots=a.shots)
            print(f"{'PASS' if r['passed'] else 'FAIL'} {d.name}" + ("" if r["passed"] else f": {'; '.join(r['failures'][:3])}"), flush=True)
            results.append(r)
        browser.close()
    (out / "qa.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "qa.md").write_text(render_md(results), encoding="utf-8")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
