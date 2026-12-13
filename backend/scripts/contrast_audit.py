#!/usr/bin/env python3
"""Contrast audit from pixels, not CSS.

The CSS-based contrast check (design_qa.py, visual_gate.py) reads colours
from computed styles. That misses what a person sees: text over a gradient
or photo, translucent layers, a colour that inherits from somewhere
unexpected. This audit screenshots each piece of text that matters and
measures the colours in the pixels:

    prices          .bmf-price, .bs-hero-card-price
    small labels    kicker, badges, chips, tags, AI labels, category links
    opening hours   hero notes, info rows
    descriptions    item descriptions, leads, sub-headlines, hints
    buttons         every .bs-btn, row order buttons, the form's submit
    footer          footer links, text and payment badges

For each element the background is the most common colour around the text
and the text colour is the one furthest from it among the colours that
cover a real share of the glyph pixels (so anti-aliased edges do not count).
Pass mark: WCAG 2.2 AA, 4.5:1 for normal text, 3:1 for large text (24px, or
18.66px bold).

    python scripts/contrast_audit.py --golden-dir OUT [--out DIR]
"""

from __future__ import annotations

import argparse
import io
import json
import os
from collections import Counter
from pathlib import Path

GROUPS = {
    "price": ".bmf-price, .bs-hero-card-price",
    "small_label": ".bs-kicker, .bmf-badge, .bs-chip, .bs-promo-tag, .bs-ai-label, .bmf-ai-label, .bs-cats a, "
                   ".bs-strip-title, .bs-hero-card-title, .bs-eyebrow",
    "hours": ".bs-hero-notes span, .bs-hero-notes li, .bs-info-row",
    "description": ".bmf-desc, .bs-lead, .bs-sub, .bs-menu-cta p, .bs-form-lead, .bs-promo-detail, .bs-faq-a, "
                   ".bs-testi-text, .bs-about-text p",
    "button": ".bs-btn, .bmf-order, #contact-form button[type=submit], .bs-form-more > summary",
    "footer": ".bs-footer a, .bs-footer p, .bs-footer li, .bs-footer-pay span",
}

COLLECT = r"""
(sel) => {
  const out = [];
  const vis = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 4 && r.height > 6 && cs.visibility !== 'hidden' && cs.display !== 'none' && parseFloat(cs.opacity) > 0.5; };
  for (const el of document.querySelectorAll(sel)) {
    if (!vis(el)) continue;
    if (el.closest('#bs-orderbar, #binaapp-chat-btn, #whatsapp-button')) continue;
    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
    if (!t) continue;
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    out.push({ text: t.slice(0, 40), x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height,
               size: parseFloat(cs.fontSize), weight: parseInt(cs.fontWeight) || 400 });
  }
  return out;
}
"""


def lum(c):
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def ratio(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def measure(png: bytes):
    """(text colour, background colour, ratio) from a clip of one element."""
    from PIL import Image

    im = Image.open(io.BytesIO(png)).convert("RGB")
    # quantise lightly so anti-aliasing noise collapses onto real colours
    px = [(r // 4 * 4, g // 4 * 4, b // 4 * 4) for r, g, b in im.getdata()]
    counts = Counter(px)
    bg = counts.most_common(1)[0][0]
    others = [(c, n) for c, n in counts.items() if ratio(c, bg) > 1.15]
    total = sum(n for _, n in others)
    if not total:
        return None
    # glyph colours: those covering at least 6% of the non-background pixels
    solid = [c for c, n in others if n >= 0.06 * total] or [max(others, key=lambda x: x[1])[0]]
    text = max(solid, key=lambda c: ratio(c, bg))
    return text, bg, ratio(text, bg)


def audit_site(browser, name: str, html: Path, widths=(390, 1440)):
    rows = []
    for w in widths:
        page = browser.new_page(viewport={"width": w, "height": 900}, device_scale_factor=2)
        page.goto(html.resolve().as_uri(), wait_until="load")
        page.wait_for_timeout(500)
        # open every disclosure so the form and FAQ answers are measured too
        page.evaluate("document.querySelectorAll('details').forEach(d => { if (!d.classList.contains('bs-drawer')) d.open = true })")
        page.wait_for_timeout(200)
        total = page.evaluate("document.documentElement.scrollHeight")
        page.set_viewport_size({"width": w, "height": min(total, 16000)})
        page.wait_for_timeout(300)
        for group, sel in GROUPS.items():
            for el in page.evaluate(COLLECT, sel):
                clip = {"x": max(0, el["x"]), "y": max(0, el["y"]), "width": min(el["w"], w), "height": el["h"]}
                try:
                    m = measure(page.screenshot(clip=clip))
                except Exception:
                    continue
                if not m:
                    continue
                text, bg, r = m
                large = el["size"] >= 24 or (el["size"] >= 18.66 and el["weight"] >= 700)
                need = 3.0 if large else 4.5
                rows.append({"site": name, "width": w, "group": group, "text": el["text"], "ratio": round(r, 2),
                             "need": need, "ok": r >= need, "fg": "#%02x%02x%02x" % text, "bg": "#%02x%02x%02x" % bg,
                             "size": el["size"]})
        page.close()
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--golden-dir", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    sites = [d for d in sorted(Path(a.golden_dir).iterdir()) if (d / "site.html").is_file() and (not a.only or d.name in a.only)]
    rows = []
    with sync_playwright() as p:
        exe = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        try:
            for d in sites:
                rows += audit_site(browser, d.name, d / "site.html")
        finally:
            browser.close()
    fails = [r for r in rows if not r["ok"]]
    summary = {}
    for r in rows:
        k = (r["site"], r["group"])
        s = summary.setdefault(k, {"n": 0, "fail": 0, "min": 99.0})
        s["n"] += 1
        s["fail"] += 0 if r["ok"] else 1
        s["min"] = min(s["min"], r["ratio"])
    lines = ["| site | group | elements | below AA | lowest ratio |", "|---|---|---|---|---|"]
    for (site, group), s in sorted(summary.items()):
        lines.append(f"| {site} | {group} | {s['n']} | {s['fail']} | {s['min']:.2f}:1 |")
    if fails:
        lines += ["", "Below AA:", ""] + [f"- {f['site']} {f['width']}px {f['group']}: \"{f['text']}\" "
                                          f"{f['ratio']}:1 (needs {f['need']}) {f['fg']} on {f['bg']}" for f in fails]
    report = "\n".join(lines)
    print(report)
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        (Path(a.out) / "contrast.json").write_text(json.dumps(rows, indent=1))
        (Path(a.out) / "contrast.md").write_text("# Contrast audit (pixels)\n\n" + report + "\n")
    print(f"\n{len(rows)} text elements measured, {len(fails)} below AA")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
