"""POST /api/menu/read-image — read a menu board photo into item rows.

Called by the create page's "Baca menu dari gambar" so the merchant can
review the rows before generating. Returns {"success", "is_menu", "items",
"available"}; ``available=false`` when no vision model is configured.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.outbound_safety import UnsafeUrl, check_url
from app.core.rate_limit import Limit, caller_key, enforce
from app.core.security import get_current_user
from app.services.menu_ocr import read_menu_from_image

router = APIRouter()

# Both routes run a vision model on the caller's behalf, so they belong to
# a signed-in merchant (the create page, which calls them, already is one)
# and are paced per account.
vision_limit = Limit("menu-vision", cap=30, window_seconds=600)
vision_daily_limit = Limit("menu-vision-day", cap=200, window_seconds=86400)


def _checked_image_url(raw: str):
    """The URL, or a 400 response when it is not a plain public web
    address. The same wording as before for a non-http(s) value."""
    url = raw.strip()
    if not url.lower().startswith(("http://", "https://")):
        return None, JSONResponse(status_code=400, content={"success": False, "error": "image_url must be an http(s) URL"})
    try:
        check_url(url)
    except UnsafeUrl:
        return None, JSONResponse(status_code=400, content={"success": False, "error": "image_url is not allowed"})
    return url, None


class ReadMenuImageRequest(BaseModel):
    image_url: str = Field(..., min_length=8, max_length=1000)


@router.post("/menu/read-image")
async def read_menu_image(
    body: ReadMenuImageRequest,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    from app.services.ai_service import ai_service

    url, refusal = _checked_image_url(body.image_url)
    if refusal is not None:
        return refusal
    key = caller_key(request, current_user)
    enforce((vision_limit, key), (vision_daily_limit, key))
    if not (ai_service.qwen_api_key or ai_service.zai_api_key):
        return JSONResponse(status_code=200, content={"success": True, "available": False, "is_menu": False, "items": []})
    result = await read_menu_from_image(url, call_model=ai_service._call_image_check_model)
    return {"success": True, "available": True, "is_menu": result["is_menu"], "items": result["items"]}


class ImageRoleRequest(BaseModel):
    image_url: str = Field(..., min_length=8, max_length=1000)


@router.post("/image/role")
async def image_role(
    body: ImageRoleRequest,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """POST /api/image/role — is this upload a poster / menu board?

    The create page asks right after a hero upload: a portrait image, or
    one the vision model reports as text-heavy, is a poster (a menu board,
    a promo flyer) and makes a bad hero. Returns {"success", "poster",
    "portrait", "text_heavy", "width", "height", "text_checked"}; the
    shape probe always runs, the text check only when a vision model is
    configured.
    """
    from app.services import image_roles
    from app.services.ai_service import ai_service

    url, refusal = _checked_image_url(body.image_url)
    if refusal is not None:
        return refusal
    key = caller_key(request, current_user)
    enforce((vision_limit, key), (vision_daily_limit, key))
    shape = await image_roles.probe_shape(url)
    text_checked = False
    if not shape.portrait and (ai_service.qwen_api_key or ai_service.zai_api_key):
        try:
            from app.services import image_vision_check
            verdict = await image_vision_check.check_image(
                url, "a photo for a business website", call_model=ai_service._call_image_check_model,
            )
            text_checked = bool(getattr(verdict, "checked", True))
            shape.text_heavy = bool(verdict.has_text)
        except Exception:
            text_checked = False
    return {
        "success": True, "poster": shape.poster, "portrait": shape.portrait, "text_heavy": shape.text_heavy,
        "width": shape.width, "height": shape.height, "text_checked": text_checked,
    }
