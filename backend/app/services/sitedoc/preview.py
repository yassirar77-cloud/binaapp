"""Render a document in a real browser and measure it.

Screenshots at the three widths the design is judged at (phone 390,
tablet 768, desktop 1440) plus measured checks that only a browser can
answer: does anything overflow sideways, is a tap target too small to
hit, did an image fail, did the page log an error, is the order button
on the first screen.

Chromium is the same one the existing visual gate uses, launched with
its arguments and under its memory budget (``browser_budget.can_launch``):
on a container without room for a browser this returns an ``error`` and
the caller keeps the deterministic checks only. Nothing here is required
for a generation to succeed.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.sitedoc.checks import CheckReport

VIEWPORTS: Dict[str, Tuple[int, int]] = {"mobile": (390, 844), "tablet": (768, 1024), "desktop": (1440, 900)}
DEFAULT_VIEWPORTS = ("mobile", "desktop")
RENDER_TIMEOUT_SECONDS = float(os.getenv("SITEDOC_PREVIEW_TIMEOUT_SECONDS", "45"))
MIN_TAP = 40          # CSS px; WCAG 2.2 target size (minimum) is 24, comfortable is 44

_MEASURE_JS = r"""
async (minTap) => {
  if (document.fonts && document.fonts.ready) { try { await document.fonts.ready; } catch (e) {} }
  const W = document.documentElement.clientWidth;
  const visible = (el) => { const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const offenders = [];
  for (const el of document.querySelectorAll('body *')) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.right > W + 1 || r.left < -1) {
      // content inside a horizontal scroller is allowed to run past the edge
      let p = el.parentElement, scroller = false;
      while (p && p !== document.body) { const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll' || o === 'hidden') { scroller = true; break; } p = p.parentElement; }
      if (!scroller) offenders.push((el.className && String(el.className).slice(0, 60)) || el.tagName.toLowerCase());
    }
    if (offenders.length >= 5) break;
  }
  const small = [];
  for (const el of document.querySelectorAll('a[href], button, summary, input, select')) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.height < minTap && r.width < minTap * 3 && !el.closest('p, li p, address')) {
      if (r.height < 24 || r.width < 24) small.push((el.textContent || el.getAttribute('aria-label') || '').trim().slice(0, 40));
    }
  }
  const images = Array.from(document.images).filter(visible);
  const broken = images.filter(i => i.complete && i.naturalWidth === 0).map(i => (i.currentSrc || i.src || '').slice(0, 120));
  const order = Array.from(document.querySelectorAll('a[href^="https://wa.me/"]')).filter(visible)
    .some(a => { const r = a.getBoundingClientRect(); return r.top < window.innerHeight && r.bottom > 0; });
  const h1 = document.querySelector('h1');
  const fonts = document.fonts ? Array.from(document.fonts).filter(f => f.status === 'loaded').map(f => f.family.replace(/"/g, '')) : [];
  return {
    width: W, scrollWidth: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight,
    offenders, smallTargets: small.slice(0, 8), brokenImages: broken.slice(0, 8), orderOnFirstScreen: order,
    h1InFirstScreen: !!h1 && h1.getBoundingClientRect().top < window.innerHeight,
    fonts: Array.from(new Set(fonts)), sections: document.querySelectorAll('[data-sd-section]').length,
  };
}
"""


@dataclass
class Shot:
    viewport: str
    width: int
    height: int
    png: Optional[bytes] = None
    measured: Dict[str, Any] = field(default_factory=dict)
    console_errors: List[str] = field(default_factory=list)


@dataclass
class PreviewResult:
    shots: List[Shot] = field(default_factory=list)
    error: str = ""

    def shot(self, viewport: str) -> Optional[Shot]:
        return next((s for s in self.shots if s.viewport == viewport), None)


def available() -> Tuple[bool, str]:
    try:
        import playwright  # noqa: F401
    except Exception:
        return False, "playwright not installed"
    try:
        from app.services.browser_budget import can_launch
        return can_launch()
    except Exception:
        return True, ""


async def capture(html: str, viewports: Sequence[str] = DEFAULT_VIEWPORTS, *, full_page: bool = True,
                  timeout: float = RENDER_TIMEOUT_SECONDS) -> PreviewResult:
    """Screenshots and measurements of ``html`` at each viewport."""
    ok, why = available()
    if not ok:
        return PreviewResult(error=why or "browser unavailable")
    result = PreviewResult()

    async def run() -> None:
        from playwright.async_api import async_playwright
        from app.services.visual_gate import launch_args
        async with async_playwright() as pw:
            kwargs: Dict[str, Any] = {"headless": True, "args": launch_args()}
            exe = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE")
            if exe:
                kwargs["executable_path"] = exe
            browser = await pw.chromium.launch(**kwargs)
            try:
                for name in viewports:
                    width, height = VIEWPORTS[name]
                    page = await browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
                    shot = Shot(viewport=name, width=width, height=height)
                    page.on("console", lambda m, s=shot: s.console_errors.append(m.text[:200]) if m.type == "error" else None)
                    page.on("pageerror", lambda e, s=shot: s.console_errors.append(str(e)[:200]))
                    await page.set_content(html, wait_until="domcontentloaded", timeout=int(timeout * 1000))
                    try:
                        await page.wait_for_load_state("networkidle", timeout=6000)
                    except Exception:
                        pass
                    shot.measured = await page.evaluate(_MEASURE_JS, MIN_TAP)
                    shot.png = await page.screenshot(full_page=full_page, type="png")
                    result.shots.append(shot)
                    await page.close()
            finally:
                await browser.close()

    try:
        await asyncio.wait_for(run(), timeout=timeout * max(1, len(viewports)))
    except asyncio.TimeoutError:
        result.error = "preview timed out"
    except Exception as err:
        result.error = f"preview failed: {type(err).__name__}"
    return result


def measured_checks(preview: PreviewResult, *, expect_order: bool = True) -> CheckReport:
    """The browser's findings as the same kind of report the deterministic
    checks produce. A page that scrolls sideways or has a broken image is
    an error; a small tap target or a console error is a warning."""
    report = CheckReport()
    if preview.error:
        report.add("preview_unavailable", preview.error, "warning")
        return report
    for shot in preview.shots:
        m, where = shot.measured, shot.viewport
        if m.get("scrollWidth", 0) > m.get("width", 0) + 1:
            names = ", ".join(m.get("offenders") or []) or "unknown element"
            report.add("horizontal_overflow", f"{where}: the page scrolls sideways ({names}).")
        elif m.get("offenders"):
            report.add("clipped_content", f"{where}: content runs past the edge ({', '.join(m['offenders'])}).", "warning")
        if m.get("brokenImages"):
            report.add("broken_image", f"{where}: {len(m['brokenImages'])} image(s) failed to load.")
        if m.get("smallTargets"):
            report.add("small_tap_target", f"{where}: small tap target(s): {', '.join(t or '?' for t in m['smallTargets'][:3])}.", "warning")
        if shot.console_errors:
            report.add("console_error", f"{where}: {shot.console_errors[0]}", "warning")
        if not m.get("h1InFirstScreen", True):
            report.add("headline_below_fold", f"{where}: the headline is not on the first screen.", "warning")
        if expect_order and where == "mobile" and not m.get("orderOnFirstScreen", True):
            report.add("order_below_fold", "mobile: no order button on the first screen.", "warning")
    return report
