#!/usr/bin/env python3
"""Interaction QA: use a built page the way a customer would.

For every built site (``<dir>/<name>/site.html``, the output of
``golden_run.py``) at 375, 390 and 430 px (touch phones) and 1440 px
(desktop), with the production chat button added as served pages have it:

    row_tap        tapping a menu row's NAME (not its button) opens WhatsApp
                   with that item in the message; each row holds exactly one
                   interactive element (nothing nested); row and button are
                   at least 44px tall, the button at least 44px wide
    row_keyboard   Tab reaches a menu row, its focus ring is drawn, Enter
                   opens WhatsApp
    wa_links       every WhatsApp link is https://wa.me/60..., opens in a new
                   tab with rel=noopener
    order_bar      phones: hidden on the first screen, shown in the menu,
                   the chat button hidden while it shows and back when it
                   goes, no flicker when scrolling slowly over the hero's
                   edge, the end of the page not covered, its button opens
                   WhatsApp; desktop: never shown
    form           when there is a booking form: reachable (a closed
                   disclosure opens), fillable, and submitting opens WhatsApp
                   with the name and message
    navigation     desktop nav links / phone drawer links bring their section
                   into view (and the drawer closes); category links bring
                   their category heading into view

    python scripts/interaction_qa.py --golden-dir OUT [--out DIR] [--only mamak salon]
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from urllib.parse import unquote

from design_qa import CHAT_STACK  # the production chat button, as design QA adds it

VIEWPORTS = {"m375": (375, 812, True), "m390": (390, 844, True), "m430": (430, 932, True), "d1440": (1440, 900, False)}


class Run:
    def __init__(self):
        self.checks = {}

    def ok(self, name, cond, detail=""):
        c = self.checks.setdefault(name, {"ok": True, "notes": []})
        if not cond:
            c["ok"] = False
            c["notes"].append(detail)
        return cond


def _goto(page, html):
    page.goto(html.resolve().as_uri(), wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("load", timeout=8000)
    except Exception:
        pass
    page.evaluate(CHAT_STACK)
    page.wait_for_timeout(400)


def _scroll(page, y):
    page.evaluate(f"window.scrollTo({{top: {int(y)}, behavior: 'instant'}})")
    page.wait_for_timeout(250)


def _top(page):
    """Scroll to the very top and make sure it stayed there."""
    for _ in range(3):
        _scroll(page, 0)
        if page.evaluate("scrollY") == 0:
            return
    raise AssertionError(f"could not stay at the top of the page (scrollY {page.evaluate('scrollY')})")


def _settle(page):
    """Let the float guard judge the floats where they are now (it re-checks
    on resize), and let their fade finish, before reading their state."""
    page.wait_for_timeout(400)
    page.evaluate("window.dispatchEvent(new Event('resize'))")
    page.wait_for_timeout(500)


def _popup_url(context, page, action):
    with context.expect_page(timeout=5000) as info:
        action()
    new = info.value
    try:
        new.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass
    url = new.url
    new.close()
    # the customer comes back from WhatsApp: the page is the front tab again
    # (a background tab gets no animation frames, which the float guard uses)
    page.bring_to_front()
    return url


def check_site(browser, html: Path, vp: str):
    w, h, phone = VIEWPORTS[vp]
    context = browser.new_context(viewport={"width": w, "height": h}, has_touch=phone, is_mobile=phone)
    context.route(re.compile(r"https://(wa\.me|api\.whatsapp\.com)/.*"), lambda r: r.fulfill(status=200, body="wa"))
    page = context.new_page()
    page.set_default_timeout(5000)
    page.on("dialog", lambda d: d.accept())
    run = Run()
    _goto(page, html)

    # ---- menu rows: structure, size, tap on the name ----
    rows = page.evaluate("""() => Array.from(document.querySelectorAll('.bmf-list .bmf-card')).map((c, i) => {
        const a = c.querySelector('.bmf-order'); const r = c.getBoundingClientRect(); const b = a ? a.getBoundingClientRect() : null;
        return {i, name: c.querySelector('.bmf-name').innerText.trim(), interactive: c.querySelectorAll('a,button,input,select,textarea,summary,[onclick]').length,
                rowH: r.height, btnW: b ? b.width : 0, btnH: b ? b.height : 0};
    })""")
    if rows:
        run.ok("row_tap", all(r["interactive"] == 1 for r in rows), "a row with nested or extra interactive elements")
        small = [r["name"] for r in rows if r["rowH"] < 44 or r["btnH"] < 44 or r["btnW"] < 44]
        run.ok("row_tap", not small, f"rows/buttons under 44px: {small[:3]}")
        for idx in sorted({0, len(rows) // 2, len(rows) - 1}):
            # Put the row mid-screen (clear of the sticky category strip and
            # the order bar), then tap where a finger would: on the NAME's
            # pixels. The row's own link covers the name by design, so the
            # element under the finger must be that row's link.
            pt = page.evaluate("""(i) => { const c = document.querySelectorAll('.bmf-list .bmf-card')[i];
                const n = c.querySelector('.bmf-name'); const r0 = n.getBoundingClientRect();
                window.scrollTo({top: r0.top + scrollY - innerHeight / 2, behavior: 'instant'});
                const r = n.getBoundingClientRect(); const x = r.left + Math.min(r.width / 2, 40), y = r.top + r.height / 2;
                const hit = document.elementFromPoint(x, y);
                return {x, y, own: !!hit && hit === c.querySelector('.bmf-order')}; }""", idx)
            page.wait_for_timeout(400)
            if not run.ok("row_tap", pt["own"], f"the name of '{rows[idx]['name']}' is not covered by its row's link"):
                continue
            act = (lambda: page.touchscreen.tap(pt["x"], pt["y"])) if phone else (lambda: page.mouse.click(pt["x"], pt["y"]))
            try:
                url = _popup_url(context, page, act)
            except Exception as e:
                run.ok("row_tap", False, f"tapping '{rows[idx]['name']}' opened nothing ({type(e).__name__})")
                continue
            msg = unquote(url.split("text=", 1)[-1]) if "text=" in url else ""
            run.ok("row_tap", "wa.me/60" in url and rows[idx]["name"] in msg, f"'{rows[idx]['name']}' opened {url[:90]}")
    else:
        run.ok("row_tap", True)

    # ---- keyboard: Tab to a menu row, focus ring, Enter ----
    if rows:
        _scroll(page, 0)
        page.evaluate("document.activeElement && document.activeElement.blur()")
        reached = False
        for _ in range(140):
            page.keyboard.press("Tab")
            if page.evaluate("!!(document.activeElement && document.activeElement.matches('.bmf-list .bmf-order'))"):
                reached = True
                break
        if run.ok("row_keyboard", reached, "Tab never reached a menu row"):
            ring = page.evaluate("""() => { const a = document.activeElement; const b = getComputedStyle(a, '::before');
                return (b.outlineStyle !== 'none' && parseFloat(b.outlineWidth) >= 2) || getComputedStyle(a).outlineStyle !== 'none'; }""")
            run.ok("row_keyboard", ring, "no visible focus ring on the focused row")
            try:
                url = _popup_url(context, page, lambda: page.keyboard.press("Enter"))
                run.ok("row_keyboard", "wa.me/60" in url, f"Enter opened {url[:80]}")
            except Exception:
                run.ok("row_keyboard", False, "Enter on the focused row opened nothing")
    else:
        run.ok("row_keyboard", True)

    # ---- every WhatsApp link ----
    links = page.evaluate("""() => Array.from(document.querySelectorAll('a[href*="wa.me"],a[href*="api.whatsapp.com"]'))
        .map(a => ({href: a.getAttribute('href'), target: a.target, rel: a.rel}))""")
    bad = [x["href"][:60] for x in links if not re.match(r"^https://wa\.me/60\d{8,10}(\?text=|$)", x["href"] or "")]
    run.ok("wa_links", not bad, f"malformed: {bad[:3]}")
    run.ok("wa_links", all(x["target"] == "_blank" and "noopener" in x["rel"] for x in links), "a WhatsApp link without target=_blank rel=noopener")
    run.ok("wa_links", len(links) > 0, "no WhatsApp link at all")

    # ---- the phone order bar ----
    state = """() => { const bar = document.getElementById('bs-orderbar'); const chat = document.getElementById('binaapp-chat-btn');
        const cs = bar ? getComputedStyle(bar) : null; const cc = chat ? getComputedStyle(chat) : null;
        return {exists: !!bar, on: document.documentElement.classList.contains('bs-bar-on'),
                barShown: !!cs && cs.display !== 'none' && cs.visibility === 'visible',
                chatShown: !!cc && cc.visibility !== 'hidden' && parseFloat(cc.opacity) > 0.5,
                chatAway: !!chat && chat.classList.contains('binaapp-float-away'),
                chat: !chat ? 'none' : (cc.visibility !== 'hidden' && parseFloat(cc.opacity) > 0.5) ? 'shown' : chat.classList.contains('binaapp-float-away') ? 'away' : 'hidden',
                barTop: bar ? bar.getBoundingClientRect().top : 0}; }"""
    has_bar = page.evaluate("!!document.getElementById('bs-orderbar')")
    if has_bar and phone:
        # start clean: no focused row from the keyboard check (focus can pull
        # the scroll position), back at the very top
        page.evaluate("document.activeElement && document.activeElement.blur()")
        _top(page)
        _settle(page)
        s = page.evaluate(state)
        first_chat = s["chat"]
        run.ok("order_bar", not s["barShown"] and not s["on"], "bar visible on the first screen")
        # On the first screen the chat is shown, unless the float guard steps
        # it aside for content under it (a price, a link): that is allowed.
        run.ok("order_bar", s["chatShown"] or s["chatAway"], "chat button hidden on the first screen")
        menu_y = page.evaluate("(() => { const e = document.querySelector('.bmf-list .bmf-card'); return e ? e.getBoundingClientRect().top + scrollY : 0 })()")
        if menu_y:
            _scroll(page, menu_y - 200)
            page.wait_for_timeout(300)
            s = page.evaluate(state)
            run.ok("order_bar", s["barShown"], "bar not shown in the menu")
            run.ok("order_bar", not s["chatShown"], "chat button still shown while the bar shows")
            try:
                url = _popup_url(context, page, lambda: page.locator("#bs-orderbar a").tap())
                run.ok("order_bar", "wa.me/60" in url, f"bar opened {url[:80]}")
            except Exception:
                run.ok("order_bar", False, "the bar's button opened nothing")
        # flicker: scroll slowly across the hero's edge and back
        edge = page.evaluate("(() => { const r = document.querySelector('.bs-hero .bs-cta-row'); return r ? r.getBoundingClientRect().bottom + scrollY : 0 })()")
        if edge:
            page.evaluate("window.__flips = 0; new MutationObserver(() => window.__flips++).observe(document.documentElement, {attributes: true, attributeFilter: ['class']})")
            for y in list(range(int(edge) - 60, int(edge) + 60, 3)) + list(range(int(edge) + 60, int(edge) - 60, -3)):
                page.evaluate(f"window.scrollTo({{top: {y}, behavior: 'instant'}})")
                page.wait_for_timeout(16)
            page.wait_for_timeout(300)
            flips = page.evaluate("window.__flips")
            run.ok("order_bar", flips <= 4, f"{flips} class changes on a slow scroll over the hero edge (flicker)")
        # the end of the page is not covered
        total = page.evaluate("document.documentElement.scrollHeight")
        _scroll(page, total)
        page.wait_for_timeout(300)
        s = page.evaluate(state)
        if s["barShown"]:
            last = page.evaluate("""() => { const f = document.querySelector('footer, .bs-footer'); const els = f ? f.querySelectorAll('a, p, li, span') : [];
                let m = 0; els.forEach(e => { const r = e.getBoundingClientRect(); if (r.height) m = Math.max(m, r.bottom); }); return m; }""")
            run.ok("order_bar", last <= s["barTop"] + 1, f"bar covers the end of the page ({last:.0f} > {s['barTop']:.0f})")
        _top(page)
        _settle(page)
        s = page.evaluate(state)
        # Back on the first screen, with no further scrolling: the chat is as
        # it was on arrival (shown, or stepping aside for the same content).
        run.ok("order_bar", not s["barShown"] and s["chat"] == first_chat,
               f"chat button not back after the bar went away ({s['chat']}, was {first_chat})")
    elif has_bar:
        _scroll(page, 1500)
        run.ok("order_bar", not page.evaluate(state)["barShown"], "bar shown on desktop")
    else:
        run.ok("order_bar", True)

    # ---- booking form ----
    if page.evaluate("!!document.getElementById('contact-form')"):
        _scroll(page, 0)
        summ = page.locator(".bs-form-more > summary")
        if summ.count():
            summ.scroll_into_view_if_needed()
            (summ.tap if phone else summ.click)()
            page.wait_for_timeout(200)
        form = page.locator("#contact-form")
        visible = form.is_visible()
        if run.ok("form", visible, "the form cannot be reached"):
            form.scroll_into_view_if_needed()
            form.locator("[name=name]").fill("Aminah Test")
            if form.locator("[name=phone]").count():
                form.locator("[name=phone]").fill("0123456789")
            if form.locator("[name=email]").count():
                form.locator("[name=email]").fill("test@example.com")
            form.locator("[name=message]").fill("Gunting rambut Sabtu 3 petang")
            try:
                url = _popup_url(context, page, lambda: form.locator("[type=submit]").click())
                msg = unquote(url.split("text=", 1)[-1])
                run.ok("form", "wa.me/60" in url and "Aminah Test" in msg and "Sabtu" in msg, f"submit opened {url[:90]}")
            except Exception:
                run.ok("form", False, "submitting the form opened nothing")
    else:
        run.ok("form", True)

    # ---- navigation ----
    _scroll(page, 0)
    in_view = "(id) => { const e = document.getElementById(id); if (!e) return false; const r = e.getBoundingClientRect(); return r.top < innerHeight * 0.6 && r.bottom > 0; }"
    if phone:
        drawer = page.locator(".bs-drawer > summary")
        if drawer.count():
            links = page.locator(".bs-drawer a[href^='#']")
            n = links.count()
            for i in range(min(n, 3)):
                _scroll(page, 0)
                drawer.tap()
                page.wait_for_timeout(250)
                target = links.nth(i).get_attribute("href")[1:]
                links.nth(i).tap()
                page.wait_for_timeout(900)
                run.ok("navigation", page.evaluate(in_view, target), f"drawer link #{target} did not bring it into view")
                run.ok("navigation", not page.evaluate("document.querySelector('.bs-drawer').open"), "drawer stayed open")
    else:
        links = page.locator(".bs-nav-links a[href^='#']")
        for i in range(min(links.count(), 4)):
            _scroll(page, 0)
            target = links.nth(i).get_attribute("href")[1:]
            links.nth(i).click()
            page.wait_for_timeout(900)
            run.ok("navigation", page.evaluate(in_view, target), f"nav link #{target} did not bring it into view")
    cats = page.locator(".bs-cats a[href^='#']")
    for i in range(min(cats.count(), 3)):
        target = cats.nth(i).get_attribute("href")[1:]
        cats.nth(i).scroll_into_view_if_needed()
        (cats.nth(i).tap if phone else cats.nth(i).click)()
        page.wait_for_timeout(900)
        run.ok("navigation", page.evaluate(in_view, target), f"category link #{target} did not bring it into view")
    run.ok("navigation", True)
    context.close()
    return run.checks


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--golden-dir", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    sites = [d for d in sorted(Path(a.golden_dir).iterdir()) if (d / "site.html").is_file() and (not a.only or d.name in a.only)]
    results = {}
    with sync_playwright() as p:
        exe = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        try:
            for d in sites:
                results[d.name] = {vp: check_site(browser, d / "site.html", vp) for vp in VIEWPORTS}
        finally:
            browser.close()
    names = ["row_tap", "row_keyboard", "wa_links", "order_bar", "form", "navigation"]
    lines = ["| site | viewport | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    fails = []
    for site, vps in results.items():
        for vp, checks in vps.items():
            lines.append(f"| {site} | {vp} | " + " | ".join("pass" if checks.get(n, {}).get("ok", True) else "**FAIL**" for n in names) + " |")
            for n in names:
                c = checks.get(n)
                if c and not c["ok"]:
                    fails.append(f"- {site} {vp} {n}: " + "; ".join(c["notes"][:3]))
    report = "\n".join(lines + ([""] + fails if fails else []))
    print(report)
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        (Path(a.out) / "interaction.json").write_text(json.dumps(results, indent=1))
        (Path(a.out) / "interaction.md").write_text("# Interaction QA\n\n" + report + "\n")
    print(f"\n{len(fails)} failing checks")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
