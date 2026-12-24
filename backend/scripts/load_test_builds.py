"""Load test of the build pipeline with a MOCKED image provider.

Nothing here calls Z.ai, a text model, the vision model, Cloudinary or
the database: every outbound HTTP request is refused, so the run costs
nothing. What is real: the build code itself (image slots, the shared
image queue, the vision-check retries, the early preview, the deadline,
late pictures, the page composer). What is simulated, with the numbers
measured in production on 24 Dec 2026:

    one image at the provider    47-79 s (most often ~55 s)
    design plan                  12-27 s
    copy                         3-5 s
    vision check of one image    2-4 s, refusing 15% of first attempts
    provider failure             3% of images
    images in flight at once     ZAI_IMAGE_CONCURRENCY (3 in production)

Time is compressed: ``--scale 30`` runs 30 simulated seconds per real
second. The page composer's own CPU time is real and therefore counts 30
times over in the simulated numbers; with many users on one core that
inflates them a little (the run says how much CPU it used).

    python scripts/load_test_builds.py                 # 1, 5, 20, 50 users, new flow
    python scripts/load_test_builds.py --flow old      # the flow before this change
    python scripts/load_test_builds.py --users 20 --json out.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "scripts"))

for _k, _v in {
    "SUPABASE_URL": "https://test.supabase.co", "SUPABASE_ANON_KEY": "x", "SUPABASE_SERVICE_ROLE_KEY": "x",
    "JWT_SECRET_KEY": "x", "BINAAPP_PAGE_MODE": "deterministic", "VISUAL_GATE_MODE": "off",
    "IMAGE_CHECK_ENABLED": "true",
}.items():
    os.environ.setdefault(_k, _v)


def _outside_pictures(html: str) -> str:
    """The page with its picture sections cut out, hero URL aside."""
    import re
    from app.services import late_images
    for sid in ("home", "menu", "gallery", "about"):
        span = late_images.section_span(html, sid)
        if span:
            html = html[:span[0]] + f"[[{sid}]]" + html[span[1]:]
    return re.sub(r"https://(res\.cloudinary\.com|images\.unsplash\.com)/[^\"'\s)]+", "[[picture]]", html)


def _pct(values: List[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return round(ordered[idx], 1)


async def run_round(users: int, *, flow: str, scale: float, seed: int, spread: float, quiet: bool = True) -> Dict[str, Any]:
    """``users`` builds started within ``spread`` simulated seconds."""
    import httpx
    from loguru import logger
    if quiet:
        logger.remove()
        logger.add(sys.stderr, level="CRITICAL")
    from app.services import image_queue, image_vision_check

    rng = random.Random(seed)
    sim = lambda seconds: asyncio.sleep(max(0.0, seconds) / scale)  # noqa: E731

    # Every real request is refused: the run cannot spend anything.
    async def _no_network(self, *a, **k):
        raise httpx.ConnectError("load test: no network")

    _env = {
        "ZAI_IMAGE_REQUEST_DELAY_SECONDS": str(1.0 / scale),
        "ZAI_IMAGE_HARD_LIMIT_SECONDS": str(180.0 / scale),
        "IMAGE_PHASE_WALL_SECONDS": "0" if flow == "old" else str(150.0 / scale),
        "BINAAPP_PAGE_MODE": "deterministic", "IMAGE_CHECK_ENABLED": "true",
    }
    _saved_env = {k: os.environ.get(k) for k in _env}
    _saved = (httpx.AsyncClient.send, image_vision_check.check_image)
    httpx.AsyncClient.send = _no_network  # type: ignore[assignment]
    os.environ.update(_env)
    image_queue.reset_queues()
    try:
        return await _round(users, flow=flow, scale=scale, spread=spread, rng=rng, sim=sim)
    finally:
        httpx.AsyncClient.send, image_vision_check.check_image = _saved  # type: ignore[assignment]
        for k, v in _saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        image_queue.reset_queues()


async def _round(users: int, *, flow: str, scale: float, spread: float, rng: random.Random, sim) -> Dict[str, Any]:
    import golden_run
    from app.models.schemas import WebsiteGenerationRequest
    from app.services import ai_service as svc
    from app.services import image_vision_check, late_images

    service = svc.AIService()
    service.deepseek_api_key = service.qwen_api_key = ""
    service.zai_api_key = "mock"
    stats = {"in_flight": 0, "max_in_flight": 0, "images": 0, "image_failures": 0, "checks": 0, "refused": 0}

    async def _mock_image(prompt: str) -> Optional[str]:
        stats["in_flight"] += 1
        stats["max_in_flight"] = max(stats["max_in_flight"], stats["in_flight"])
        try:
            await sim(rng.triangular(47, 79, 55))
            stats["images"] += 1
            if rng.random() < 0.03:
                stats["image_failures"] += 1
                return None
            return f"https://res.cloudinary.com/mock/image/upload/v1/{stats['images']}.jpg"
        finally:
            stats["in_flight"] -= 1

    seen: set = set()

    async def _mock_check(url, label, call_model=None, note=""):
        await sim(rng.uniform(2, 4))
        stats["checks"] += 1
        first = url not in seen
        seen.add(url)
        if first and "mock" in str(url) and rng.random() < 0.15:
            stats["refused"] += 1
            return image_vision_check.VisionVerdict(has_text=True, has_food=False, has_face=False, matches_category=True, reason="mock: text")
        return image_vision_check.VisionVerdict(has_text=False, has_food=None, has_face=False, matches_category=True, reason="mock: ok")

    service._generate_image_zai = _mock_image  # type: ignore[assignment]
    image_vision_check.check_image = _mock_check  # type: ignore[assignment]
    _plan, _copy = service._direct_design_plan, service._write_copy

    async def _slow_plan(*a, **k):
        await sim(rng.uniform(12, 27))
        return await _plan(*a, **k)

    async def _slow_copy(*a, **k):
        await sim(rng.uniform(3, 5))
        return await _copy(*a, **k)

    service._direct_design_plan = _slow_plan  # type: ignore[assignment]
    service._write_copy = _slow_copy  # type: ignore[assignment]

    fixtures = golden_run.list_fixtures()
    results: List[Dict[str, Any]] = []
    late_objects: List[Any] = []

    async def _user(n: int) -> None:
        await sim(rng.uniform(0, spread))
        fx = fixtures[n % len(fixtures)]
        body = {**fx["request"], "subdomain": f"load-{n}", "uploaded_images": []}
        req = WebsiteGenerationRequest(**body)
        t0 = time.monotonic()
        row: Dict[str, Any] = {"user": n, "fixture": fx.get("name")}
        results.append(row)

        async def _preview(html: str, info: Dict[str, Any]) -> None:
            row["preview"] = (time.monotonic() - t0) * scale
            row["preview_has_placeholders"] = late_images.has_pending_images(html)

        delivered: Dict[str, Any] = {}

        async def _deliver(payload: Dict[str, Any]) -> None:
            now = (time.monotonic() - t0) * scale
            delivered.setdefault("first", now)
            delivered["at"] = now
            before = row.get("_html") or ""
            _html, rep = late_images.apply_late_images(before, payload["html"], hero_from=payload.get("hero_from"), hero_to=payload.get("hero_to"))
            delivered.setdefault("patched", []).extend(rep.updated)
            delivered.setdefault("skipped", []).extend(rep.skipped)
            delivered["count"] = delivered.get("count", 0) + 1
            # Nothing but the picture sections may differ from the page as built.
            if _outside_pictures(_html) != _outside_pictures(before):
                delivered["touched_outside"] = True
            if rep.changed:
                row["_html"] = _html
            delivered["placeholders"] = late_images.has_pending_images(_html)

        late = late_images.LateImages(deliver=_deliver, wait_seconds=svc.late_image_wait_seconds() / scale, batch_seconds=15.0 / scale)
        late_objects.append((row, late, delivered))
        try:
            kwargs: Dict[str, Any] = {} if flow == "old" else {"preview_callback": _preview, "late_images": late}
            resp = await service.generate_website(req, image_choice="ai", **kwargs)
            row["done"] = (time.monotonic() - t0) * scale
            row["_html"] = resp.html_content
            row["placeholders_in_final"] = late_images.has_pending_images(resp.html_content)
            row["images_on_page"] = resp.html_content.count("res.cloudinary.com/mock")
            outcome = (resp.image_bundle or {}).get("image_outcome") or {}
            row["late"] = int(outcome.get("late") or 0)
            row["no_picture"] = bool(outcome.get("none_on_page"))
            row["metrics"] = dict(getattr(resp, "image_metrics", None) or {})
            late.page_saved()
        except Exception as err:  # a failed build is a result, not a crash
            row["error"] = f"{type(err).__name__}: {err}"[:200]
            late.cancel()

    cpu0, wall0 = time.process_time(), time.monotonic()
    await asyncio.gather(*[_user(n) for n in range(users)])
    for row, late, delivered in late_objects:
        if row.get("late"):
            await late.wait()
            row["late_delivered"] = delivered.get("at")
            row["late_first"] = delivered.get("first")
            row["late_patched"] = sorted(set(delivered.get("patched") or []))
            row["late_skipped"] = sorted(set(delivered.get("skipped") or []))
            row["late_touched_outside"] = bool(delivered.get("touched_outside"))
            row["late_outcome"] = dict(late.outcome)
            row["late_deliveries"] = delivered.get("count", 0)
            row["images_on_page_after_late"] = (row.get("_html") or "").count("res.cloudinary.com/mock")
            row["late_placeholders"] = delivered.get("placeholders")
    cpu, wall = time.process_time() - cpu0, time.monotonic() - wall0

    ok = [r for r in results if "done" in r]
    failed = [r for r in results if "error" in r]
    previews = [r["preview"] for r in ok if "preview" in r] or [r["done"] for r in ok]
    dones = [r["done"] for r in ok]
    all_pictures = [max(r["done"], r.get("late_delivered") or 0) for r in ok]
    waits = [r["metrics"].get("img_queue_wait_avg", 0) * scale for r in ok if r.get("metrics")]
    summary = {
        "flow": flow, "users": users, "scale": scale,
        "builds_failed": len(failed), "failure_rate_pct": round(100 * len(failed) / max(1, users), 1),
        "errors": sorted({r["error"] for r in failed})[:3],
        "builds_with_no_picture": sum(1 for r in ok if r.get("no_picture")),
        "preview_p50": _pct(previews, 0.5), "preview_p90": _pct(previews, 0.9), "preview_max": _pct(previews, 1.0),
        "ready_to_publish_p50": _pct(dones, 0.5), "ready_to_publish_p90": _pct(dones, 0.9), "ready_to_publish_max": _pct(dones, 1.0),
        "all_pictures_p50": _pct(all_pictures, 0.5), "all_pictures_p90": _pct(all_pictures, 0.9), "all_pictures_max": _pct(all_pictures, 1.0),
        "builds_with_late_pictures": sum(1 for r in ok if r.get("late")),
        "late_pictures": sum(r.get("late", 0) for r in ok),
        "late_pictures_arrived": sum((r.get("late_outcome") or {}).get("arrived", 0) for r in ok),
        "late_pictures_given_up": sum((r.get("late_outcome") or {}).get("gave_up", 0) for r in ok),
        "first_late_picture_p50": _pct([r["late_first"] for r in ok if r.get("late_first")], 0.5),
        "late_sections_skipped": sorted({x for r in ok for x in (r.get("late_skipped") or [])}),
        "late_touched_outside_picture_sections": any(r.get("late_touched_outside") for r in ok),
        "ai_pictures_on_page_at_ready_avg": round(statistics.mean([r.get("images_on_page", 0) for r in ok]), 1) if ok else None,
        "ai_pictures_on_page_in_the_end_avg": round(statistics.mean([r.get("images_on_page_after_late", r.get("images_on_page", 0)) for r in ok]), 1) if ok else None,
        "queue_wait_avg_per_image": round(statistics.mean(waits), 1) if waits else None,
        "placeholders_in_any_finished_page": any(r.get("placeholders_in_final") or r.get("late_placeholders") for r in ok),
        "images_requested": stats["images"], "image_provider_failures": stats["image_failures"],
        "image_failure_rate_pct": round(100 * stats["image_failures"] / max(1, stats["images"]), 1),
        "images_refused_by_check": stats["refused"],
        "max_images_in_flight": stats["max_in_flight"], "limit": svc.zai_image_concurrency(),
        "real_seconds": round(wall, 1), "cpu_seconds": round(cpu, 1),
        "cpu_share_of_run_pct": round(100 * cpu / max(wall, 1e-6), 1),
    }
    return {"summary": summary, "rows": [{k: v for k, v in r.items() if not k.startswith("_")} for r in results]}


def _table(rounds: List[Dict[str, Any]]) -> str:
    head = ("users", "failed", "preview p50", "preview p90", "ready p50", "ready p90", "all pictures p50", "all pictures p90", "late pictures", "max in flight")
    lines = [" | ".join(head), " | ".join("---" for _ in head)]
    for r in rounds:
        s = r["summary"]
        lines.append(" | ".join(str(x) for x in (
            s["users"], f'{s["builds_failed"]} ({s["failure_rate_pct"]}%)', s["preview_p50"], s["preview_p90"],
            s["ready_to_publish_p50"], s["ready_to_publish_p90"], s["all_pictures_p50"], s["all_pictures_p90"],
            s["late_pictures"], f'{s["max_images_in_flight"]}/{s["limit"]}',
        )))
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--users", type=int, nargs="*", default=[1, 5, 20, 50])
    ap.add_argument("--flow", choices=("new", "old"), default="new")
    ap.add_argument("--scale", type=float, default=30.0, help="simulated seconds per real second")
    ap.add_argument("--spread", type=float, default=30.0, help="the users start within this many simulated seconds")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--json", type=str, default="")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    rounds = []
    for n in args.users:
        rounds.append(asyncio.run(run_round(n, flow=args.flow, scale=args.scale, seed=args.seed, spread=args.spread, quiet=not args.verbose)))
        print(json.dumps(rounds[-1]["summary"]), flush=True)
    print(f"\nflow={args.flow} (seconds are simulated; image provider mocked)\n" + _table(rounds))
    if args.json:
        Path(args.json).write_text(json.dumps(rounds, indent=1))
    bad = any(
        r["summary"]["max_images_in_flight"] > r["summary"]["limit"]
        or r["summary"]["placeholders_in_any_finished_page"]
        or r["summary"]["late_touched_outside_picture_sections"]
        for r in rounds
    )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
