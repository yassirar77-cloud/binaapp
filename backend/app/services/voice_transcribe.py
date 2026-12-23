"""Speech to text for the voice buttons ("Cakap je" on the create page,
"Cakap untuk ubah" in the editor).

A merchant records up to two minutes and the speech model (Qwen-Audio
ASR on DashScope) returns it as text for the story field or the
editor's prompt box. The recording is sent to the model and not stored anywhere.

Pure apart from the injected HTTP call.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from typing import Any, Awaitable, Callable, Dict, Optional

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "qwen-audio-3.1-asr-flash"
#: Two minutes of phone audio is under 1 MB in webm and about 2 MB in mp4.
MAX_AUDIO_BYTES = 6 * 1024 * 1024
MAX_TEXT_CHARS = 3000
TIMEOUT_SECONDS = 45.0

_MIME = {"webm": "audio/webm", "ogg": "audio/ogg", "mp4": "audio/mp4", "wav": "audio/wav", "mp3": "audio/mpeg"}


class VoiceUnavailable(Exception):
    """No speech model is configured."""


class VoiceError(Exception):
    """The speech model could not transcribe the recording."""


def model_name() -> str:
    return (os.getenv("VOICE_ASR_MODEL") or "").strip() or DEFAULT_MODEL


def api_key() -> Optional[str]:
    for name in ("DASHSCOPE_API_KEY", "QWEN_API_KEY"):
        value = (os.getenv(name) or "").strip()
        if value:
            return value
    return None


def endpoint() -> str:
    base = (os.getenv("DASHSCOPE_API_URL") or "https://dashscope-intl.aliyuncs.com/api/v1").rstrip("/")
    return f"{base}/services/aigc/multimodal-generation/generation"


def sniff_format(data: bytes) -> Optional[str]:
    """The container, read from the file's first bytes (what a browser says
    about a recording is not reliable). None when it is not audio we accept."""
    head = data[:16]
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if head.startswith(b"OggS"):
        return "ogg"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mp3"
    return None


def build_body(audio: bytes, fmt: str) -> Dict[str, Any]:
    data_uri = f"data:{_MIME[fmt]};base64,{base64.b64encode(audio).decode('ascii')}"
    return {
        "model": model_name(),
        "input": {"messages": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {"data": data_uri}}]}]},
        # Merchants speak Malay, English, or both in one sentence.
        "parameters": {"format": fmt, "language_hints": ["ms", "en"]},
    }


def parse_text(payload: Any) -> str:
    """The transcript out of the model's reply; "" when there is none."""
    if not isinstance(payload, dict):
        return ""
    output = payload.get("output")
    if not isinstance(output, dict):
        return ""
    text = output.get("text")
    if not isinstance(text, str) or not text.strip():
        sentence = output.get("sentence")
        text = sentence.get("text") if isinstance(sentence, dict) else ""
    if not isinstance(text, str):
        return ""
    return re.sub(r"\s+", " ", text).strip()[:MAX_TEXT_CHARS]


async def _post(url: str, headers: Dict[str, str], body: Dict[str, Any]) -> Any:
    import httpx

    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
        response = await client.post(url, headers=headers, json=body)
    if response.status_code != 200:
        raise VoiceError(f"speech model answered {response.status_code}: {response.text[:200]}")
    return response.json()


async def transcribe(
    audio: bytes,
    fmt: str,
    *,
    post: Optional[Callable[[str, Dict[str, str], Dict[str, Any]], Awaitable[Any]]] = None,
) -> str:
    """The recording as text ("" when nothing was said)."""
    key = api_key()
    if not key:
        raise VoiceUnavailable("no speech model key")
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "X-DashScope-SSE": "disable"}
    try:
        payload = await (post or _post)(endpoint(), headers, build_body(audio, fmt))
    except VoiceError:
        raise
    except Exception as exc:  # network errors, timeouts, bad JSON
        raise VoiceError(f"speech model call failed: {type(exc).__name__}") from exc
    return parse_text(payload)
