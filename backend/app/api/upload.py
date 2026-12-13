"""
File Upload API
Image uploads to Cloudinary for the website builder.

Every route needs a signed-in user. What is accepted, how big, and how
often is decided by ``app.core.upload_safety`` from the file's contents,
not from what the browser says about it. Files are stored under the
uploader's own folder with a name generated here.
"""
from typing import Any, Dict, List, Mapping, Optional, Tuple

import logging
import os

import cloudinary
import cloudinary.uploader
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.core import upload_safety
from app.core.security import get_current_user
from app.core.upload_safety import UploadRejected

logger = logging.getLogger(__name__)

# Configure Cloudinary
CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME", "")
CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY", "")
CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET", "")

if CLOUDINARY_CLOUD_NAME and CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET:
    cloudinary.config(
        cloud_name=CLOUDINARY_CLOUD_NAME,
        api_key=CLOUDINARY_API_KEY,
        api_secret=CLOUDINARY_API_SECRET
    )
    logger.info("☁️ Cloudinary configured for uploads")
else:
    logger.warning("☁️ Cloudinary not configured - uploads will fail")

router = APIRouter()

UPLOAD_PATHS = frozenset({"/api/upload", "/api/upload-image", "/api/upload-images"})
MAX_FILES_PER_REQUEST = 10
# Room for multipart boundaries and part headers on top of the files.
MULTIPART_OVERHEAD = 64 * 1024

UPLOAD_FAILED_MESSAGE = "Muat naik gagal. Sila cuba lagi."


def early_refusal(method: str, path: str, headers: Mapping[str, str]) -> Optional[Tuple[int, str]]:
    """Refuse an upload before its body is read.

    FastAPI parses the multipart body before it runs a route's
    dependencies, so without this an anonymous caller could still make the
    server spool an arbitrarily large body to disk and only then be told
    401. Called from a middleware in ``app.main``; returns ``(status,
    message)`` to refuse, or None to let the request through to the route
    (which verifies the token and inspects each file).
    """
    if method.upper() != "POST" or path.rstrip("/") not in UPLOAD_PATHS:
        return None

    authorization = headers.get("authorization") or ""
    if not authorization.lower().startswith("bearer ") or not authorization[7:].strip():
        return 401, "Sila log masuk untuk memuat naik gambar."

    declared = headers.get("content-length")
    if declared is None:
        return 411, "Content-Length diperlukan."
    try:
        size = int(declared)
    except ValueError:
        return 400, "Content-Length tidak sah."
    allowed = upload_safety.max_bytes() * MAX_FILES_PER_REQUEST + MULTIPART_OVERHEAD
    if size > allowed:
        return 413, "Saiz muat naik terlalu besar."
    return None


def _user_id(current_user: Dict[str, Any]) -> str:
    user_id = current_user.get("sub") or current_user.get("id")
    if not user_id:
        raise HTTPException(status_code=401, detail="User ID not found in token")
    return str(user_id)


def _require_cloudinary() -> None:
    if not CLOUDINARY_CLOUD_NAME:
        raise HTTPException(status_code=503, detail="Cloudinary not configured")


def _refuse(rejected: UploadRejected) -> HTTPException:
    return HTTPException(status_code=rejected.status_code, detail=rejected.message)


async def _store(file: UploadFile, user_id: str, folder: str) -> Dict[str, Any]:
    """Validate one file and put it in the caller's Cloudinary folder.

    Raises ``UploadRejected`` for a file we will not take and
    ``HTTPException(502)`` when Cloudinary fails. Nothing from the client
    reaches the storage path: not the filename, not its extension.
    """
    data = await upload_safety.read_limited(file)
    info = upload_safety.inspect_image(data)
    upload_safety.ledger.check(user_id, files=1, size=info.size)

    name = upload_safety.random_name()
    target = f"{folder}/{upload_safety.safe_user_segment(user_id)}"
    try:
        result = await run_in_threadpool(
            cloudinary.uploader.upload,
            data,
            folder=target,
            public_id=name,
            resource_type="image",
            overwrite=False,
        )
    except Exception as e:
        logger.error(f"☁️ Cloudinary upload failed: {type(e).__name__}")
        raise HTTPException(status_code=502, detail=UPLOAD_FAILED_MESSAGE)

    url = (result or {}).get("secure_url")
    if not url:
        logger.error("☁️ Cloudinary upload returned no URL")
        raise HTTPException(status_code=502, detail=UPLOAD_FAILED_MESSAGE)

    upload_safety.ledger.record(user_id, info.size)
    logger.info(f"☁️ Uploaded {info.kind} {info.width}x{info.height} ({info.size} bytes) for user {user_id}")
    return {
        "url": url,
        "filename": f"{name}.{info.extension}",
        "public_id": result.get("public_id"),
    }


@router.post("/upload")
async def upload_files(
    files: List[UploadFile] = File(...),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Upload up to ten images to Cloudinary."""
    user_id = _user_id(current_user)
    _require_cloudinary()

    if len(files) > MAX_FILES_PER_REQUEST:
        raise HTTPException(
            status_code=400,
            detail=f"Maksimum {MAX_FILES_PER_REQUEST} fail bagi setiap muat naik.",
        )

    uploaded_urls = []
    for file in files:
        try:
            stored = await _store(file, user_id, "binaapp/menu_images")
        except UploadRejected as rejected:
            raise _refuse(rejected)
        uploaded_urls.append(stored["url"])

    return {
        "success": True,
        "files": uploaded_urls,
        "urls": uploaded_urls,  # Alias for compatibility
        "count": len(uploaded_urls)
    }


@router.post("/upload-image")
async def upload_single_image(
    file: UploadFile = File(...),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Upload a single image file to Cloudinary - returns secure URL"""
    user_id = _user_id(current_user)
    _require_cloudinary()

    try:
        stored = await _store(file, user_id, "binaapp/user_uploads")
    except UploadRejected as rejected:
        raise _refuse(rejected)

    return {
        "success": True,
        "url": stored["url"],
        "filename": stored["filename"],
        "cloudinary_public_id": stored["public_id"]
    }


@router.post("/upload-images")
async def upload_images(
    hero: UploadFile = File(None),
    gallery1: UploadFile = File(None),
    gallery2: UploadFile = File(None),
    gallery3: UploadFile = File(None),
    gallery4: UploadFile = File(None),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Upload user images to Cloudinary (hero + gallery images).

    As before, a file that cannot be taken is skipped rather than failing
    the whole request; ``skipped`` now says which and why.
    """
    user_id = _user_id(current_user)
    _require_cloudinary()

    uploaded_urls = {}
    skipped = {}

    files = {
        "hero": hero,
        "gallery1": gallery1,
        "gallery2": gallery2,
        "gallery3": gallery3,
        "gallery4": gallery4,
    }

    for key, file in files.items():
        if not (file and file.filename):
            continue
        try:
            stored = await _store(file, user_id, "binaapp/user_uploads")
        except UploadRejected as rejected:
            logger.warning(f"☁️ Skipping {key}: {rejected.code}")
            skipped[key] = rejected.code
            continue
        except HTTPException:
            logger.error(f"☁️ Upload failed for {key}")
            skipped[key] = "upload_failed"
            continue
        uploaded_urls[key] = stored["url"]

    return {
        "success": True,
        "uploaded_urls": uploaded_urls,
        "count": len(uploaded_urls),
        "skipped": skipped,
    }
