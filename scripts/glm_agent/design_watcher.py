#!/usr/bin/env python3
"""BinaApp design watcher: a senior-designer review of the sites BinaApp builds.

It looks at rendered sites the way a demanding design director would, one by
one, then steps back and asks the question that matters for the product:
"what is the GENERATOR doing wrong, across sites?" A flaw on one page is a
page problem; the same flaw on three pages is a BinaApp problem.

Inputs (any mix):
    --golden-dir DIR   output of backend/scripts/golden_run.py
                       (DIR/<name>/mobile.png, desktop.png)
    --url URL          a public page to screenshot (repeatable; needs Playwright)

Outputs in --out:
    design-review.md   the full report (per-site reviews + systemic findings)
    design-review.json the same, structured
    design-focus.txt   the top systemic finding, phrased as a task for the
                       improvement agent (agent.py --focus "$(cat ...)")

    ZAI_API_KEY=... python scripts/glm_agent/design_watcher.py \
        --golden-dir backend/golden-out --out agent-output
"""

from __future__ import annotations

import argparse
import base64
import datetime as _dt
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = os.getenv("ZAI_BASE_URL", "https://api.z.ai/api/paas/v4").rstrip("/")
MODEL = os.getenv("GLM_WATCHER_MODEL", os.getenv("GLM_AGENT_MODEL", "glm-5.4"))
EFFORT = os.getenv("GLM_WATCHER_EFFORT", "high")
TILE_HEIGHT = {"mobile": 1700, "desktop": 1400}
MAX_TILES = {"mobile": 5, "desktop": 4}

CRITERIA = (
    ("first_impression", "The first screen: would a customer trust and want this business within 3 seconds?"),
    ("hierarchy", "Is the primary action (order / book / WhatsApp / menu) unmistakable, with a clear reading order?"),
    ("typography", "Type scale, pairing, line length, weight contrast, Malay text setting; nothing cramped or shouting."),
    ("colour", "Palette fits the business, enough contrast to read, restrained accents, no muddy or clashing tones."),
    ("layout_rhythm", "Spacing system, alignment, section variety and pacing; not a stack of identical cards."),
    ("imagery", "Photos: relevant, appetising / flattering, well cropped, consistent treatment; no obvious stock or AI tells."),
    ("content_design", "Copy is specific to this business, scannable, honest; prices and facts easy to find."),
    ("mobile_craft", "On a phone: thumb-sized targets, no overflow, sticky actions sensible, nothing broken or clipped."),
    ("distinctiveness", "Feels designed for this business, not the same template in a new colour."),
    ("polish", "Details: icon consistency, borders/shadows, empty states, footer, alignment slips, leftover placeholders."),
)

REVIEWER_PROMPT = """You are a design director with a doctorate in visual communication and twenty \
years of shipping brand and web work, reviewing a website that BinaApp generated automatically for \
a Malaysian small business. Customers are everyday Malaysians on phones; most text is Bahasa Malaysia.

You are shown full-page screenshots, top to bottom: first the mobile page (390 px wide), then the \
desktop page (1280 px), each cut into consecutive tiles.

Be exacting and concrete. Judge what you can SEE. Name the section and say what is wrong and what \
a top designer would do instead, in terms a developer can act on (sizes, spacing, contrast, order, \
component choice). No generic advice, no praise padding. Do not judge facts you cannot verify.

Score each criterion 1-10 where 5 = acceptable template work, 7 = good agency work, \
9 = award-level. Most generated sites deserve 4-7; be honest.

Criteria:
{criteria}

Reply with ONLY a JSON object:
{{
  "business_read": "one sentence: what this business is and who the page is for",
  "scores": {{{score_keys}}},
  "verdict": "two sentences: the overall design quality and the single biggest thing holding it back",
  "strengths": ["up to 3 things that genuinely work"],
  "issues": [
    {{"severity": "high|medium|low", "area": "criterion key", "where": "section / viewport",
      "problem": "what is wrong", "fix": "what to do instead"}}
  ]
}}
List the 5-8 most important issues, most severe first."""

SYNTH_PROMPT = """You are the same design director. Below are your reviews of {n} different websites, \
all produced by the same automatic generator (BinaApp). Your job now is to improve the GENERATOR, \
not the individual pages.

Find the systemic patterns: problems that recur across sites or that clearly come from how the \
generator composes pages (its templates, type scale, spacing, colour logic, image handling, section \
order, copy patterns). Ignore one-off content accidents.

Reply with ONLY a JSON object:
{{
  "overall": "three sentences: where BinaApp's design stands today and what would move it up a class",
  "average_level": "e.g. 'solid template (5-6/10)'",
  "findings": [
    {{"rank": 1, "title": "short name",
      "seen_on": ["site names"],
      "problem": "what the generator does wrong and why it hurts conversion or trust",
      "recommendation": "the specific change to the generator's design rules or templates",
      "impact": "high|medium|low", "effort": "small|medium|large"}}
  ],
  "keep_doing": ["up to 3 things the generator gets right and must not lose"]
}}
Give 4-7 findings, ranked by (impact / effort): the first one should be the best next thing to fix.

REVIEWS:
{reviews}"""


SCROLL = False  # set from --scroll-shots
CONTEXT_NOTE = ""  # set from --context: facts about how these pages were built


def log(msg: str) -> None:
    print(f"[design-watcher {time.strftime('%H:%M:%S')}] {msg}", flush=True)


# ─────────────────────────── images ───────────────────────────

def tiles(png: bytes, kind: str) -> list[str]:
    """Cut a full-page screenshot into consecutive tiles (base64 JPEG)."""
    from PIL import Image

    im = Image.open(io.BytesIO(png)).convert("RGB")
    base = 390 if kind == "mobile" else 1280
    cap = round(base * 1.5) if kind == "mobile" else base  # tame 2x screenshots
    if im.width > cap:
        im = im.resize((cap, round(im.height * cap / im.width)))
    h = round(TILE_HEIGHT[kind] * im.width / base)
    out = []
    for i in range(MAX_TILES[kind]):
        top = i * h
        if top >= im.height:
            break
        buf = io.BytesIO()
        im.crop((0, top, im.width, min(im.height, top + h))).save(buf, "JPEG", quality=82)
        out.append(base64.b64encode(buf.getvalue()).decode())
    return out


def whole_jpeg(png: bytes) -> str:
    """One viewport screenshot, uncut, as base64 JPEG."""
    from PIL import Image

    buf = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(buf, "JPEG", quality=82)
    return base64.b64encode(buf.getvalue()).decode()


def screenshot_url(url: str) -> dict[str, bytes]:
    from playwright.sync_api import sync_playwright

    shots = {}
    with sync_playwright() as p:
        exe = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        for kind, (w, h) in {"mobile": (390, 844), "desktop": (1280, 800)}.items():
            page = browser.new_page(viewport={"width": w, "height": h})
            page.goto(url, wait_until="networkidle", timeout=45_000)
            page.wait_for_timeout(800)
            shots[kind] = page.screenshot(full_page=True)
            page.close()
        browser.close()
    return shots


#: What production adds at serve time: the chat button owns bottom:24 and
#: the WhatsApp float moves above it (as backend/scripts/design_qa.py does).
CHAT_STACK_JS = """(() => { if (document.getElementById('binaapp-chat-btn')) return;
  const b = document.createElement('button'); b.id = 'binaapp-chat-btn'; b.setAttribute('aria-label', 'Chat');
  b.style.cssText = 'position:fixed;bottom:24px;right:24px;width:56px;height:56px;border-radius:50%;background:#16233F;border:0;z-index:9998;display:flex;align-items:center;justify-content:center;box-shadow:0 10px 24px rgba(15,23,42,.3)';
  b.innerHTML = '<svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path></svg>';
  document.body.appendChild(b); const st = document.createElement('style');
  st.textContent = '#whatsapp-button{bottom:96px!important;right:24px!important}'; document.head.appendChild(st); })();"""
SCROLL_POINTS = (0.35, 0.65)


def scroll_shots(html_path: Path) -> list[bytes]:
    """Phone viewport screenshots part-way down the page. A full-page
    screenshot is taken from the top, so anything fixed that appears only
    while scrolling (a sticky order bar, floating buttons stepping aside)
    is invisible in it; these show the page as a visitor scrolling sees it."""
    from playwright.sync_api import sync_playwright

    out = []
    with sync_playwright() as p:
        exe = os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
        browser = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(html_path.resolve().as_uri(), wait_until="load")
            page.evaluate(CHAT_STACK_JS)
            total = page.evaluate("document.documentElement.scrollHeight")
            for frac in SCROLL_POINTS:
                page.evaluate(f"window.scrollTo({{top: {int(total * frac)}, behavior: 'instant'}})")
                page.wait_for_timeout(700)
                out.append(page.screenshot())
        finally:
            browser.close()
    return out


def collect(golden_dir: str, urls: list[str]) -> list[tuple[str, dict[str, bytes]]]:
    sites = []
    if golden_dir:
        for d in sorted(Path(golden_dir).iterdir()):
            shots = {k: (d / f"{k}.png").read_bytes() for k in ("mobile", "desktop") if (d / f"{k}.png").is_file()}
            if d.is_dir() and shots:
                if SCROLL and (d / "site.html").is_file():
                    try:
                        shots["scroll"] = scroll_shots(d / "site.html")
                    except Exception as e:  # the full-page review still runs
                        log(f"{d.name}: no scroll screenshots ({e})")
                sites.append((d.name, shots))
    for url in urls:
        name = re.sub(r"^https?://|/$", "", url)
        try:
            sites.append((name, screenshot_url(url)))
        except Exception as e:  # one unreachable site must not sink the review
            log(f"could not screenshot {url}: {e}")
    return sites


# ─────────────────────────── model ───────────────────────────

def chat(content, max_tokens: int = 6000) -> str:
    key = os.getenv("ZAI_API_KEY", "")
    if not key:
        raise SystemExit("ZAI_API_KEY is not set")
    body = {"model": MODEL, "messages": [{"role": "user", "content": content}],
            "temperature": 0.3, "max_tokens": max_tokens,
            "thinking": {"type": "enabled"}, "reasoning_effort": EFFORT}
    for attempt in range(5):
        req = urllib.request.Request(
            f"{BASE_URL}/chat/completions", data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(r.read())["choices"][0]["message"].get("content") or ""
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:400]
            if e.code == 400 and "thinking" in detail.lower() and "thinking" in body:
                body.pop("thinking"), body.pop("reasoning_effort")
                continue
            if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(10 * 2 ** attempt)
                continue
            raise RuntimeError(f"model HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 4:
                raise RuntimeError(f"model unreachable: {e}") from e
            time.sleep(10 * 2 ** attempt)
    raise RuntimeError("model call failed")


def parse_json(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def review_site(name: str, shots: dict[str, bytes]) -> dict | None:
    prompt = REVIEWER_PROMPT.format(
        criteria="\n".join(f"- {k}: {d}" for k, d in CRITERIA),
        score_keys=", ".join(f'"{k}": n' for k, _ in CRITERIA))
    content = [{"type": "text", "text": prompt + CONTEXT_NOTE + f"\n\nSite under review: {name}"}]
    for kind in ("mobile", "desktop"):
        if kind not in shots:
            continue
        parts = tiles(shots[kind], kind)
        content.append({"type": "text", "text": f"{kind.upper()} page, {len(parts)} tiles top to bottom:"})
        content += [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in parts]
    if shots.get("scroll"):
        content.append({"type": "text", "text": (
            "MOBILE while scrolling: 390x844 phone viewport screenshots at about "
            + " and ".join(f"{round(f * 100)}%" for f in SCROLL_POINTS)
            + " of the way down, with the fixed buttons exactly as a visitor scrolling sees them "
            "(the full-page tiles above are taken from the top and cannot show this):")})
        for png in shots["scroll"]:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{whole_jpeg(png)}"}})
    for attempt in range(2):
        data = parse_json(chat(content))
        if data and isinstance(data.get("scores"), dict):
            scores = [v for v in data["scores"].values() if isinstance(v, (int, float))]
            data["average"] = round(sum(scores) / len(scores), 1) if scores else None
            data["site"] = name
            return data
        log(f"{name}: unreadable review (attempt {attempt + 1})")
    return None


# ─────────────────────────── report ───────────────────────────

def render_report(reviews: list[dict], synth: dict) -> str:
    L = [f"# BinaApp design watch — {_dt.date.today().isoformat()}", "",
         f"Reviewed {len(reviews)} generated sites with `{MODEL}` acting as design director.", ""]
    if synth:
        L += [f"**Where the design stands:** {synth.get('overall', '')}", "",
              f"**Level today:** {synth.get('average_level', 'n/a')}", "",
              "## What BinaApp should improve (ranked)", ""]
        for f in synth.get("findings", []):
            L += [f"### {f.get('rank', '')}. {f.get('title', '')}  "
                  f"_(impact: {f.get('impact')}, effort: {f.get('effort')})_",
                  f"- **Seen on:** {', '.join(f.get('seen_on', []))}",
                  f"- **Problem:** {f.get('problem', '')}",
                  f"- **Do this:** {f.get('recommendation', '')}", ""]
        if synth.get("keep_doing"):
            L += ["## Keep doing", ""] + [f"- {k}" for k in synth["keep_doing"]] + [""]
    L += ["## Scores per site", "", "| Site | Avg | " + " | ".join(k for k, _ in CRITERIA) + " |",
          "|---|---|" + "---|" * len(CRITERIA)]
    for r in reviews:
        s = r.get("scores", {})
        L.append(f"| {r['site']} | **{r.get('average')}** | " + " | ".join(str(s.get(k, "–")) for k, _ in CRITERIA) + " |")
    L.append("")
    for r in reviews:
        L += [f"## {r['site']} — {r.get('average')}/10", "", r.get("verdict", ""), ""]
        if r.get("strengths"):
            L += ["**Works:** " + "; ".join(r["strengths"]), ""]
        for i in r.get("issues", []):
            L.append(f"- **[{i.get('severity')}] {i.get('where', '')}** — {i.get('problem', '')} "
                     f"→ _{i.get('fix', '')}_")
        L.append("")
    return "\n".join(L)


def focus_text(synth: dict) -> str:
    f = (synth.get("findings") or [{}])[0]
    if not f.get("title"):
        return ""
    return (f"Design improvement for the website generator, from the design watcher's review of "
            f"generated sites. Finding: {f['title']}. Problem: {f.get('problem', '')} "
            f"Recommended change: {f.get('recommendation', '')} "
            f"Find where the generator (backend/app/services) decides this and fix it there, "
            f"with a test; keep the visual gate and golden checks passing.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--golden-dir", default="")
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--out", default="agent-output")
    ap.add_argument("--context", default="", help="how the pages were built, e.g. 'offline build: no photos'")
    ap.add_argument("--scroll-shots", action="store_true",
                    help="also show the reviewer phone screenshots taken part-way down each golden site "
                         "(needs site.html and Playwright), so fixed elements that appear on scroll are seen")
    a = ap.parse_args()
    global CONTEXT_NOTE, SCROLL
    SCROLL = a.scroll_shots
    if a.context:
        CONTEXT_NOTE = ("\n\nContext about how these pages were built (do not report what it explains "
                        f"as a design flaw): {a.context}")

    sites = collect(a.golden_dir, a.url)
    if not sites:
        log("no sites to review (give --golden-dir and/or --url)")
        return 1
    reviews = []
    for name, shots in sites:
        log(f"reviewing {name} ({', '.join(shots)})")
        r = review_site(name, shots)
        if r:
            log(f"  {name}: {r.get('average')}/10 — {str(r.get('verdict', ''))[:140]}")
            reviews.append(r)
    if not reviews:
        log("no site could be reviewed")
        return 1

    log("synthesising systemic findings")
    slim = [{k: r.get(k) for k in ("site", "business_read", "scores", "verdict", "issues")} for r in reviews]
    synth = parse_json(chat(SYNTH_PROMPT.format(n=len(reviews), reviews=json.dumps(slim, ensure_ascii=False)) + CONTEXT_NOTE,
                            max_tokens=5000)) or {}

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "design-review.md").write_text(render_report(reviews, synth), encoding="utf-8")
    (out / "design-review.json").write_text(
        json.dumps({"date": _dt.date.today().isoformat(), "model": MODEL, "synthesis": synth, "sites": reviews},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "design-focus.txt").write_text(focus_text(synth), encoding="utf-8")
    log(f"report written to {out / 'design-review.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
