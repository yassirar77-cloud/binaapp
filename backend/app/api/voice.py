"""POST /api/voice/transcribe — a merchant's recording as text.

Called by the create page's "Cakap je" button (the shop's story) and the
editor's "Cakap untuk ubah" button (what to change). Takes one short recording
(multipart field ``audio``) and returns {"success", "available", "text"};
``available=false`` when no speech model is configured.
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import JSONResponse

from app.core.rate_limit import Limit, caller_key, enforce
from app.core.security import get_current_user
from app.services import voice_transcribe as V

logger = logging.getLogger(__name__)

router = APIRouter()

# Each call runs a paid speech model, so it belongs to a signed-in merchant
# and is paced per account.
voice_limit = Limit("voice", cap=30, window_seconds=600)
voice_daily_limit = Limit("voice-day", cap=150, window_seconds=86400)


def _refuse(status: int, error: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"success": False, "error": error})


@router.post("/voice/transcribe")
async def transcribe_voice(
    request: Request,
    audio: UploadFile = File(...),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    key = caller_key(request, current_user)
    enforce((voice_limit, key), (voice_daily_limit, key))
    data = await audio.read(V.MAX_AUDIO_BYTES + 1)
    if len(data) > V.MAX_AUDIO_BYTES:
        return _refuse(413, "recording_too_large")
    fmt = V.sniff_format(data)
    if fmt is None:
        return _refuse(400, "not_audio")
    try:
        text = await V.transcribe(data, fmt)
    except V.VoiceUnavailable:
        return {"success": True, "available": False, "text": ""}
    except V.VoiceError as exc:
        logger.warning("voice transcribe failed: %s", exc)
        return _refuse(502, "transcribe_failed")
    return {"success": True, "available": True, "text": text}
