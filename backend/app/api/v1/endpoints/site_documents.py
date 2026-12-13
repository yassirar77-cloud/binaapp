"""
Site documents: structured restaurant sites (services/sitedoc/).

    POST /site-documents/generate                        start three concepts
    GET  /site-documents/generations/{id}                progress + result
    GET  /site-documents                                 my sites
    GET  /site-documents/{site_id}                       site + versions
    GET  /site-documents/{site_id}/versions/{vid}        the SiteDocument
    GET  /site-documents/{site_id}/versions/{vid}/preview  rendered page
    POST /site-documents/{site_id}/select                choose a version

Every route needs a signed-in merchant, and every read and write is
filtered on that merchant's id in the store: someone else's site, version
or generation answers 404, never 403, so ids cannot be probed.

Nothing here publishes, charges or touches orders. Model calls happen on
the server only; the response never carries a provider key, a prompt or a
model's raw output.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse
from loguru import logger
from pydantic import BaseModel, Field

from app.core.security import get_current_user
from app.services import generation_access
from app.services.sitedoc import service, store
from app.services.sitedoc.content import SiteIntake
from app.services.sitedoc.render import render_document
from app.services.sitedoc.worlds import DEFAULT_WORLD, directions
from app.services.supabase_client import supabase_service

router = APIRouter()

PREVIEW_HEADERS = {
    # A preview is a merchant's private draft: not cached, not indexed, and
    # only ever framed by our own app.
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
}


class SelectRequest(BaseModel):
    version_id: str = Field(min_length=8, max_length=64)


def _require_enabled() -> None:
    if not service.enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


def _user_id(current_user: Dict[str, Any]) -> str:
    user_id = current_user.get("sub") or current_user.get("id")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
    return str(user_id)


def _not_found(what: str = "Site") -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _unavailable(err: Exception) -> HTTPException:
    logger.warning(f"[site-documents] store unavailable: {type(err).__name__}")
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"error": "site_documents_unavailable", "message": "Perkhidmatan reka bentuk tidak tersedia sekarang. Sila cuba lagi."},
    )


async def _plan_name(user_id: str) -> str:
    try:
        from app.services.subscription_service import subscription_service
        info = await subscription_service.get_subscription_status(user_id)
        return str(info.get("plan_name") or "starter")
    except Exception:
        return "starter"


async def _is_admin(current_user: Dict[str, Any]) -> bool:
    try:
        from app.core.admin import admin_emails
        return (current_user.get("email") or "").strip().lower() in admin_emails()
    except Exception:
        return False


@router.get("/directions")
async def list_directions(current_user: Dict[str, Any] = Depends(get_current_user)):
    """The concept directions a generation produces (names and stance)."""
    _require_enabled()
    return {"world": DEFAULT_WORLD, "directions": [
        {"key": d.key, "name": d.name, "angle": d.angle, "rationale": d.rationale} for d in directions(DEFAULT_WORLD)
    ], "stages": list(service.RUN_STAGES)}


@router.post("/generate", status_code=status.HTTP_202_ACCEPTED)
async def start_generation(intake: SiteIntake, request: Request, current_user: Dict[str, Any] = Depends(get_current_user)):
    """Start three concepts for one restaurant description."""
    _require_enabled()
    user_id = _user_id(current_user)
    admin = await _is_admin(current_user)

    # Ownership: a site may only be attached to the caller's own website.
    if intake.website_id:
        website = await supabase_service.get_website(intake.website_id)
        if not website or website.get("user_id") != user_id:
            raise _not_found("Website")

    # Images must be the merchant's own uploads (our storage), never a
    # hot-linked file from somewhere else.
    if service.foreign_assets(intake):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail={
            "error": "asset_not_allowed", "message": "Sila muat naik gambar melalui BinaApp; pautan gambar dari laman lain tidak diterima."})

    identity = generation_access.Identity(user_id=user_id, email=str(current_user.get("email") or ""))
    ip = generation_access.client_ip(request.headers, request.client.host if request.client else None)
    decision = generation_access.check_rate(identity, ip, is_admin=admin)
    if not decision.allowed:
        return JSONResponse(status_code=decision.status, content=decision.response_content(), headers={"Retry-After": str(decision.retry_after)})

    try:
        if not admin:
            if await store.count_running(user_id) >= 1:
                return JSONResponse(status_code=409, content={
                    "success": False, "error": "generation_in_progress",
                    "message": "Satu penjanaan sedang berjalan. Sila tunggu sehingga ia selesai."})
            plan = await _plan_name(user_id)
            cap = service.daily_cap(plan)
            if await store.count_generations_since(user_id, 24) >= cap:
                return JSONResponse(status_code=429, content={
                    "success": False, "error": "plan_limit_reached", "limit": cap, "plan": plan,
                    "message": f"Had {cap} penjanaan konsep sehari untuk pelan anda telah dicapai. Cuba lagi esok atau naik taraf pelan."},
                    headers={"Retry-After": "3600"})
        site = await store.create_site(user_id, (intake.business_name or "Restoran")[:120], website_id=intake.website_id,
                                       intake=intake.model_dump(exclude={"uploaded_images", "logo"}))
        generation = await store.create_generation(user_id, site["id"])
    except store.StoreError as err:
        raise _unavailable(err)

    generation_access.record_start(identity, ip)
    await store.record_event(site["id"], user_id, "generation_started", {"generation_id": generation["id"]})
    service.schedule(service.run_generation(generation["id"], site["id"], user_id, intake))
    return {"success": True, "site_id": site["id"], "generation_id": generation["id"], "stages": list(service.RUN_STAGES)}


@router.get("/generations/{generation_id}")
async def generation_status(generation_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    _require_enabled()
    try:
        row = await store.get_generation(generation_id, _user_id(current_user))
    except store.NotFound:
        raise _not_found("Generation")
    except store.StoreError as err:
        raise _unavailable(err)
    return {
        "id": row["id"], "site_id": row.get("site_id"), "status": row.get("status"), "stage": row.get("stage"),
        "stages": row.get("stages") or [], "all_stages": list(service.RUN_STAGES), "error": row.get("error"),
        "result": row.get("result"),
    }


@router.get("")
async def my_sites(current_user: Dict[str, Any] = Depends(get_current_user)):
    _require_enabled()
    try:
        return {"sites": await store.list_sites(_user_id(current_user))}
    except store.StoreError as err:
        raise _unavailable(err)


@router.get("/{site_id}")
async def get_site(site_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    _require_enabled()
    user_id = _user_id(current_user)
    try:
        site = await store.get_site(site_id, user_id)
        versions = await store.list_versions(site_id, user_id)
    except store.NotFound:
        raise _not_found()
    except store.StoreError as err:
        raise _unavailable(err)
    return {"site": site, "versions": versions}


async def _version(site_id: str, version_id: str, user_id: str) -> Dict[str, Any]:
    try:
        return await store.get_version(site_id, version_id, user_id)
    except store.NotFound:
        raise _not_found("Version")
    except store.StoreError as err:
        raise _unavailable(err)
    except ValueError:
        # A stored document the current schema refuses: never rendered.
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail={"error": "document_invalid", "message": "Versi ini tidak dapat dibuka."})


@router.get("/{site_id}/versions/{version_id}")
async def get_version(site_id: str, version_id: str, current_user: Dict[str, Any] = Depends(get_current_user)):
    _require_enabled()
    version = await _version(site_id, version_id, _user_id(current_user))
    return {**{k: v for k, v in version.items() if k != "document"}, "document": version["document"].to_json()}


@router.get("/{site_id}/versions/{version_id}/preview")
async def preview_version(site_id: str, version_id: str, as_html: bool = Query(False, alias="html"),
                          current_user: Dict[str, Any] = Depends(get_current_user)):
    """The page rendered from a version by the application's own
    components. JSON by default (for an iframe ``srcDoc``); ``?html=1``
    returns the document itself."""
    _require_enabled()
    version = await _version(site_id, version_id, _user_id(current_user))
    html = render_document(version["document"], mode="preview")
    if as_html:
        # Opened directly, the draft runs in an opaque origin: it cannot read
        # this API's cookies or storage.
        return HTMLResponse(content=html, headers={**PREVIEW_HEADERS, "Content-Security-Policy": "sandbox allow-scripts allow-popups"})
    return JSONResponse(content={"version_id": version_id, "html": html}, headers=PREVIEW_HEADERS)


@router.post("/{site_id}/select")
async def select_version(site_id: str, body: SelectRequest, current_user: Dict[str, Any] = Depends(get_current_user)):
    """Choose one concept as the site's design. No re-generation."""
    _require_enabled()
    try:
        site = await store.select_version(site_id, body.version_id, _user_id(current_user))
    except store.NotFound:
        raise _not_found("Version")
    except store.StoreError as err:
        raise _unavailable(err)
    return {"success": True, "site": site}
