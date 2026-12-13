"""Generation runs: the pipeline, its progress and what it saves.

``run_generation`` is the one place a generation's side effects happen:
progress written to ``site_generations``, each concept saved as a version
of the site, the brief kept on the site, one audit event. It never
raises - a failure ends the run with ``status = failed`` and a message
that is safe to show.
"""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from loguru import logger

from app.services.sitedoc import preview, store
from app.services.sitedoc.ai import TextProvider, get_provider
from app.services.sitedoc.content import IntakeError, SiteIntake
from app.services.sitedoc.generate import STAGES, generate_concepts
from app.services.sitedoc.render import render_document

#: Every stage a run reports, in order. ``previews`` is skipped (and says
#: so) when the server has no room for a browser.
RUN_STAGES = STAGES + ("previews", "saving")

DEFAULT_DAILY_CAPS = {"starter": 5, "free": 5, "basic": 15, "pro": 30, "default": 5}

_tasks: Set[asyncio.Task] = set()
_browser_lock = asyncio.Lock()


def enabled() -> bool:
    return (os.getenv("SITE_DOCUMENTS_ENABLED") or "true").strip().lower() not in ("0", "false", "off", "no")


def preview_checks_enabled() -> bool:
    return (os.getenv("SITEDOC_PREVIEW_CHECKS") or "true").strip().lower() not in ("0", "false", "off", "no")


def daily_cap(plan_name: str) -> int:
    """Concept generations a plan may start in 24 hours. Override with
    ``SITEDOC_DAILY_GENERATIONS="starter=5,pro=30,default=5"``."""
    caps = dict(DEFAULT_DAILY_CAPS)
    for part in (os.getenv("SITEDOC_DAILY_GENERATIONS") or "").split(","):
        name, _, value = part.partition("=")
        if name.strip() and value.strip().isdigit():
            caps[name.strip().lower()] = int(value)
    return caps.get((plan_name or "").lower(), caps["default"])


def asset_hosts() -> Set[str]:
    """Hosts an intake image may be served from: the app's own upload
    targets (Cloudinary, this project's Supabase storage) plus
    ``SITEDOC_ASSET_HOSTS``. A page never hot-links an arbitrary site."""
    from urllib.parse import urlparse
    hosts = {"res.cloudinary.com"}
    supabase_host = urlparse(os.getenv("SUPABASE_URL") or "").hostname
    if supabase_host:
        hosts.add(supabase_host)
    hosts.update(h.strip().lower() for h in (os.getenv("SITEDOC_ASSET_HOSTS") or "").split(",") if h.strip())
    return hosts


def foreign_assets(intake: SiteIntake) -> List[str]:
    """Image URLs in ``intake`` that are not on an allowed host."""
    from urllib.parse import urlparse
    allowed = asset_hosts()
    urls: List[str] = [intake.logo] if intake.logo else []
    for image in intake.uploaded_images:
        url = image.get("url") if isinstance(image, dict) else image
        if isinstance(url, str) and url:
            urls.append(url)
    for item in intake.menu_items:
        url = getattr(item, "image_url", None) or getattr(item, "image", None)
        if isinstance(url, str) and url:
            urls.append(url)
    bad = []
    for url in urls:
        parsed = urlparse(url)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in allowed:
            bad.append(url)
    return bad


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


async def run_generation(generation_id: str, site_id: str, user_id: str, intake: SiteIntake,
                         provider: Optional[TextProvider] = None, *, use_model: bool = True) -> Dict[str, Any]:
    """Run the pipeline for one site and save its concepts. Returns the
    final generation fields (also written to the store)."""
    stages: List[Dict[str, Any]] = []

    async def on_stage(stage: str, detail: Dict[str, Any]) -> None:
        stages.append({"key": stage, "at": _stamp()})
        await store.update_generation(generation_id, {"stage": stage, "stages": list(stages)})

    try:
        if provider is None and use_model:
            provider = get_provider("text")
        result = await generate_concepts(intake, provider, on_stage=on_stage, restaurant_id=intake.website_id)

        await on_stage("previews", {})
        browser_note = ""
        measured: Dict[str, Dict[str, Any]] = {}
        if preview_checks_enabled():
            async with _browser_lock:
                for concept in result.concepts:
                    shots = await preview.capture(render_document(concept.document), full_page=False)
                    if shots.error:
                        browser_note = shots.error
                        break
                    measured[concept.direction.key] = preview.measured_checks(
                        shots, expect_order=bool(result.content.restaurant.wa_digits)).as_dict()
        else:
            browser_note = "disabled"

        await on_stage("saving", {})
        concepts = []
        for concept in result.concepts:
            checks = {**concept.checks.as_dict(), "browser": measured.get(concept.direction.key), "build": concept.build.as_dict()}
            version = await store.save_version(site_id, user_id, concept.document, source="generate", checks=checks)
            concepts.append({
                "version_id": version["id"], "version_no": version["version_no"], "key": concept.direction.key,
                "name": concept.document.concept.name, "rationale": concept.document.concept.rationale,
                "direction": concept.direction.name, "source": concept.source, "checks": checks,
            })
        await store.update_site(site_id, user_id, {"name": result.content.restaurant.name[:120], "brief": result.brief.to_json()})
        final = {
            "status": "completed", "stage": "done", "stages": stages, "error": None,
            "result": {"concepts": concepts, "restaurant": result.content.restaurant.name, "menu_items": len(result.content.menu),
                       "browser_checks": browser_note or "ok"},
            "usage": result.usage,
        }
        await store.update_generation(generation_id, final)
        await store.record_event(site_id, user_id, "generation_completed", {
            "generation_id": generation_id, "concepts": [{"key": c["key"], "source": c["source"], "version_no": c["version_no"]} for c in concepts],
            "model_calls": len(result.usage), "tokens_out": sum(int(u.get("completion_tokens") or 0) for u in result.usage),
        })
        return final
    except IntakeError as err:
        final = {"status": "failed", "stage": "failed", "stages": stages, "error": {"code": err.code, "message": err.message}}
    except Exception as err:
        # Where it failed, without a traceback: a diagnosed traceback prints
        # local values, and those include the merchant's text.
        import traceback
        frame = traceback.extract_tb(err.__traceback__)[-1] if err.__traceback__ else None
        where = f"{os.path.basename(frame.filename)}:{frame.lineno}" if frame else "?"
        logger.error(f"sitedoc generation {generation_id} failed: {type(err).__name__} at {where}")
        final = {"status": "failed", "stage": "failed", "stages": stages,
                 "error": {"code": "generation_failed", "message": "Penjanaan tidak berjaya. Sila cuba lagi sebentar."}}
    await store.update_generation(generation_id, final)
    await store.record_event(site_id, user_id, "generation_failed", {"generation_id": generation_id, "code": final["error"]["code"]})
    return final


def schedule(coro) -> asyncio.Task:
    """Run ``coro`` in the background and keep a reference until it ends."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task
