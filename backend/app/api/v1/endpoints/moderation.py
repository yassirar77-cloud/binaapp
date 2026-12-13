"""
Image Moderation API Endpoints
Created: 2026-02-06
Purpose: Provide moderation endpoints that can be called before/after upload

``/check-image`` stays open to callers without an account: the customer
chat checks a photo with it before sending. Because every call runs a
vision model, it is paced per account (or per address for anonymous
callers), the body is read under a size limit, and the bytes must really
be an image before the model is asked anything.

``/check-url`` has no page calling it. It is kept for signed-in accounts
only, and the URL must be a plain public web address.
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from loguru import logger

from app.core import upload_safety
from app.core.outbound_safety import UnsafeUrl, check_url
from app.core.rate_limit import Limit, caller_key, enforce
from app.core.security import get_current_user, get_optional_current_user
from app.services.image_moderation_service import moderate_uploaded_image, check_image_safety, UNAVAILABLE_MESSAGE

router = APIRouter(prefix="/moderation", tags=["moderation"])

check_limit = Limit("moderation", cap=30, window_seconds=600)
check_daily_limit = Limit("moderation-day", cap=300, window_seconds=86400)

GENERIC_ERROR = "Ralat moderasi. Sila cuba lagi."


@router.post("/check-image")
async def check_image_moderation(
    request: Request,
    file: UploadFile = File(...),
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    """
    Check if an image is safe before uploading

    Use this endpoint to pre-check images before uploading to storage.

    Returns:
        - allowed: True if image is safe
        - message: Malay message explaining result
    """
    key = caller_key(request, current_user)
    enforce((check_limit, key), (check_daily_limit, key))
    try:
        # Read under the limit (max 10MB), then make sure it is an image.
        try:
            file_content = await upload_safety.read_limited(file)
        except upload_safety.UploadRejected:
            raise HTTPException(
                status_code=400,
                detail="Fail terlalu besar. Maksimum 10MB."
            )
        if upload_safety.sniff(file_content) is None and not file_content.startswith((b"GIF87a", b"GIF89a")):
            raise HTTPException(
                status_code=400,
                detail="Jenis fail tidak disokong. Gunakan JPEG, PNG, WebP atau GIF."
            )

        # Run moderation
        result = await moderate_uploaded_image(file_content, upload_safety.random_name())

        if result.get("unavailable"):
            raise HTTPException(status_code=503, detail=result["message"])

        if not result["allowed"]:
            raise HTTPException(
                status_code=400,
                detail=result["message"]
            )

        return {
            "success": True,
            "allowed": True,
            "message": result["message"]
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[MODERATION] Endpoint error: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail=GENERIC_ERROR)


@router.post("/check-url")
async def check_image_url_moderation(
    image_url: str,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """
    Check if an image URL contains safe content

    Use this for images already uploaded to check them.
    """
    try:
        check_url(image_url, schemes=("https",))
    except UnsafeUrl as refused:
        raise HTTPException(status_code=400, detail=str(refused))
    key = caller_key(request, current_user)
    enforce((check_limit, key), (check_daily_limit, key))
    try:
        result = await check_image_safety(image_url=image_url)

        if result.get("unavailable"):
            raise HTTPException(status_code=503, detail=UNAVAILABLE_MESSAGE)

        return {
            "is_safe": result["is_safe"],
            "reason": result["reason"],
            "confidence": result["confidence"],
            "detected_categories": result.get("detected_categories", [])
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[MODERATION] URL check error: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail=GENERIC_ERROR)
