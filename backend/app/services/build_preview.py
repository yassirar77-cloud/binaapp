"""The preview of a build that is still running, and what happens to the
pictures that arrive after it finished.

**Preview.** Kept in this process's memory, by job id, until the job
ends: the backend is one process on one instance, a preview is worth
nothing after a restart (the job is gone too), and no database change is
needed. ``GET /api/generate/status/{job}`` hands it out while the job is
still processing. It is never written to ``generation_jobs.html`` or to
``websites``: those hold finished pages only.

**Late pictures.** ``deliver_late_images`` puts them into the job's page,
the saved draft and, when the site was published meanwhile, the live
page in storage (see ``late_images.apply_late_images`` for what it will
and will not touch).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Dict, Optional

from loguru import logger

from app.services import late_images

PREVIEW_TTL_SECONDS = 3600.0
_previews: Dict[str, Dict[str, Any]] = {}


def put(job_id: str, html: str, info: Optional[Dict[str, Any]] = None) -> None:
    now = time.monotonic()
    for stale in [k for k, v in _previews.items() if now - v["at"] > PREVIEW_TTL_SECONDS]:
        _previews.pop(stale, None)
    _previews[job_id] = {"html": html, "info": dict(info or {}), "at": now}


def get(job_id: str) -> Optional[Dict[str, Any]]:
    entry = _previews.get(job_id)
    if entry and time.monotonic() - entry["at"] > PREVIEW_TTL_SECONDS:
        _previews.pop(job_id, None)
        return None
    return entry


def note_late(job_id: str, count: int) -> None:
    """The job finished with ``count`` picture(s) still being drawn."""
    entry = _previews.setdefault(job_id, {"html": None, "info": {}, "at": time.monotonic()})
    entry["html"] = None  # the finished page replaces the preview
    entry["info"]["images_late"] = int(count)


def drop(job_id: str) -> None:
    _previews.pop(job_id, None)


def status_fields(job_id: str, job_status: str) -> Dict[str, Any]:
    """What the status endpoint adds for this job."""
    entry = get(job_id)
    if not entry:
        return {}
    info = entry.get("info") or {}
    if job_status == "processing" and entry.get("html"):
        return {
            "preview_html": entry["html"],
            "preview": {
                "ready": True,
                "images_pending": int(info.get("images_total") or 0),
                "seconds": info.get("seconds"),
            },
        }
    if job_status == "completed" and "images_late" in info:
        # Pictures still being drawn for a finished page (0: the last one
        # has just been added). The page in ``html`` already carries the
        # ones that arrived.
        return {"images_late": int(info["images_late"])}
    return {}


# ── late pictures into the stored pages ──────────────────────────────────

LATE_TTL_SECONDS = 6 * 3600.0
_late_payloads: Dict[str, Dict[str, Any]] = {}


def remember_late(website_id: Optional[str], payload: Dict[str, Any]) -> None:
    """Keep what arrived late for this site, for a browser that still
    holds the page as it was when the build finished."""
    if not website_id or not payload.get("html"):
        return
    now = time.monotonic()
    for stale in [k for k, v in _late_payloads.items() if now - v["at"] > LATE_TTL_SECONDS]:
        _late_payloads.pop(stale, None)
    _late_payloads[str(website_id)] = {"payload": payload, "at": now}


def with_late_images(html: str, website_id: Optional[str]) -> str:
    """``html`` as a browser sends it to be published, with the pictures
    that arrived after that browser fetched it. Sections the merchant
    edited are left as sent."""
    entry = _late_payloads.get(str(website_id or ""))
    if not entry or not html or time.monotonic() - entry["at"] > LATE_TTL_SECONDS:
        return html
    payload = entry["payload"]
    try:
        out, report = late_images.apply_late_images(
            html, payload["html"], hero_from=payload.get("hero_from"), hero_to=payload.get("hero_to"),
        )
    except Exception as err:  # never in the way of publishing
        logger.warning(f"⏳ Late images: not added to the page being published: {err}")
        return html
    if report.changed:
        logger.info(f"⏳ Late images: added to the page being published ({website_id}): {report.updated}")
    return out


async def deliver_late_images(
    payload: Dict[str, Any],
    *,
    job_id: str,
    website_id: Optional[str],
    supabase: Any,
    storage_get: Optional[Callable[[str], Any]] = None,
    storage_put: Optional[Callable[[str, str], Any]] = None,
    recheck_after: float = 120.0,
) -> Dict[str, Any]:
    """Put the late pictures into the job's page, the draft and the live
    page. ``storage_get(path)`` / ``storage_put(path, html)`` are async
    and read / write the public site file. Returns what was done."""
    late_html = payload.get("html") or ""
    kwargs = {"hero_from": payload.get("hero_from"), "hero_to": payload.get("hero_to")}
    done: Dict[str, Any] = {"job": None, "draft": None, "live": None}
    remember_late(website_id, payload)
    if not supabase or not late_html:
        return done

    def _job():
        res = supabase.table("generation_jobs").select("html,status").eq("job_id", job_id).execute()
        row = (res.data or [None])[0]
        if not row or row.get("status") != "completed" or not row.get("html"):
            return None
        html, report = late_images.apply_late_images(row["html"], late_html, **kwargs)
        if report.changed:
            supabase.table("generation_jobs").update({"html": html}).eq("job_id", job_id).execute()
        return report.as_dict()

    def _site():
        res = supabase.table("websites").select("id,user_id,subdomain,status,html_content").eq("id", website_id).execute()
        row = (res.data or [None])[0]
        if not row or not row.get("html_content"):
            return None, None
        html, report = late_images.apply_late_images(row["html_content"], late_html, **kwargs)
        if report.changed:
            supabase.table("websites").update({"html_content": html}).eq("id", website_id).execute()
        return row, report.as_dict()

    try:
        done["job"] = await asyncio.to_thread(_job)
    except Exception as err:
        logger.warning(f"⏳ Late images: job page not updated ({job_id[:8]}): {err}")
    if not website_id:
        return done
    live_done = False

    async def _site_pass() -> None:
        nonlocal live_done
        row, report = await asyncio.to_thread(_site)
        if report is not None and done["draft"] is None:
            done["draft"] = report
        if not row or row.get("status") != "published" or live_done or not (storage_get and storage_put):
            return
        subdomain = str(row.get("subdomain") or "")
        if not subdomain or subdomain.startswith("draft-"):
            return
        paths = [f"{subdomain}/index.html"]
        if row.get("user_id"):
            paths.append(f"{row['user_id']}/{subdomain}/index.html")
        reports = []
        for path in paths:
            current = await storage_get(path)
            if not current:
                continue
            html, rep = late_images.apply_late_images(current, late_html, **kwargs)
            if rep.changed:
                await storage_put(path, html)
            reports.append({"path": path, **rep.as_dict()})
        live_done = True
        done["live"] = reports
        logger.info(f"⏳ Late images: live page {subdomain} updated: {reports}")

    try:
        await _site_pass()
        if not live_done and recheck_after > 0:
            # A payment that was publishing the draft at this very moment
            # may have read the page before the pictures went in: look once
            # more, and bring the live page up to date.
            await asyncio.sleep(recheck_after)
            await _site_pass()
    except Exception as err:
        logger.warning(f"⏳ Late images: site {website_id} not updated: {err}")
    logger.info(f"⏳ Late images delivered for job {job_id[:8]}: {done}")
    return done
