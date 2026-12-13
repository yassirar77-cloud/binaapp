"""What an uploaded file must be before BinaApp stores it.

The upload routes used to trust the browser: the ``Content-Type`` header
decided whether a file was an image, the client's filename supplied the
extension, and the whole body was read into memory before its size was
looked at. Anything could be labelled ``image/png``; SVG (which carries
script) and PDF were accepted outright.

Here the bytes decide:

- the body is read in chunks and refused the moment it passes the limit;
- the first bytes must be a JPEG, PNG or WebP signature (the formats the
  builder offers: nothing else is accepted, whatever the header says);
- Pillow must agree it is that format and be able to verify it, and the
  pixel count is capped so a tiny file cannot decompress into gigabytes;
- the stored name is generated here, never taken from the client, so
  there is nothing for a ``../`` or a ``.php`` to ride in on.

``UploadLedger`` holds the per-user limits. Like the generation limits it
is in-process memory (Render runs one worker); a restart forgets it,
which errs towards letting a merchant through.
"""

from __future__ import annotations

import io
import os
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Deque, Dict, Optional, Tuple

from fastapi import UploadFile

CHUNK = 64 * 1024

# kind -> (canonical MIME type, extension, Pillow's format name)
IMAGE_KINDS: Dict[str, Tuple[str, str, str]] = {
    "jpeg": ("image/jpeg", "jpg", "JPEG"),
    "png": ("image/png", "png", "PNG"),
    "webp": ("image/webp", "webp", "WEBP"),
}


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def max_bytes() -> int:
    return _env_int("UPLOAD_MAX_BYTES", 10 * 1024 * 1024)


def max_pixels() -> int:
    return _env_int("UPLOAD_MAX_PIXELS", 40_000_000)


class UploadRejected(Exception):
    """An upload we will not store. ``message`` is safe to show the user."""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ImageInfo:
    kind: str
    mime: str
    extension: str
    width: int
    height: int
    size: int


def sniff(data: bytes) -> Optional[str]:
    """The image kind named by the file's own signature, or None."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


async def read_limited(file: UploadFile, limit: Optional[int] = None) -> bytes:
    """Read an upload, refusing it as soon as it exceeds ``limit`` bytes."""
    limit = max_bytes() if limit is None else limit
    chunks = []
    total = 0
    while True:
        chunk = await file.read(CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise UploadRejected(
                "file_too_large",
                f"Saiz fail melebihi {limit // (1024 * 1024)}MB.",
                413,
            )
        chunks.append(chunk)
    return b"".join(chunks)


def inspect_image(data: bytes) -> ImageInfo:
    """Confirm ``data`` is a JPEG, PNG or WebP image, from its contents."""
    if not data:
        raise UploadRejected("empty_file", "Fail kosong.")

    kind = sniff(data)
    if kind is None:
        raise UploadRejected(
            "unsupported_type",
            "Format tidak disokong. Gunakan JPG, PNG atau WebP.",
            415,
        )
    mime, extension, pil_format = IMAGE_KINDS[kind]

    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as probe:
            actual_format = probe.format
            width, height = probe.size
            if width <= 0 or height <= 0 or width * height > max_pixels():
                raise UploadRejected(
                    "image_too_large",
                    "Dimensi gambar terlalu besar.",
                    413,
                )
            probe.verify()
    except UploadRejected:
        raise
    except Exception:
        # Truncated, corrupt, a decompression bomb, or not an image at all
        # behind a forged signature. The reason is not the uploader's to see.
        raise UploadRejected("invalid_image", "Fail ini bukan gambar yang sah.")

    if actual_format != pil_format:
        raise UploadRejected("invalid_image", "Fail ini bukan gambar yang sah.")

    return ImageInfo(kind, mime, extension, width, height, len(data))


def random_name() -> str:
    """A storage name that owes nothing to the client's filename."""
    return uuid.uuid4().hex


def safe_user_segment(user_id: str) -> str:
    """The user's id as one harmless path segment (ids are UUIDs)."""
    cleaned = "".join(c for c in str(user_id) if c.isalnum() or c == "-")[:64]
    return cleaned or "unknown"


# ---------------------------------------------------------------------------
# Per-user limits
# ---------------------------------------------------------------------------

def limits() -> Dict[str, int]:
    return {
        "files_per_10min": _env_int("UPLOAD_RATE_FILES_PER_10MIN", 60),
        "files_per_day": _env_int("UPLOAD_QUOTA_FILES_PER_DAY", 300),
        "bytes_per_day": _env_int("UPLOAD_QUOTA_BYTES_PER_DAY", 500 * 1024 * 1024),
    }


class UploadLedger:
    """Who uploaded how much, and when, for the last 24 hours."""

    DAY = 86400.0
    BURST = 600.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: Dict[str, Deque[Tuple[float, int]]] = defaultdict(deque)

    def _recent(self, user_id: str, now: float) -> Deque[Tuple[float, int]]:
        events = self._events[user_id]
        while events and now - events[0][0] > self.DAY:
            events.popleft()
        return events

    def check(self, user_id: str, files: int = 1, size: int = 0, *, now: Optional[float] = None) -> None:
        """Raise ``UploadRejected`` (429) if this upload would pass a limit."""
        now = time.time() if now is None else now
        lim = limits()
        with self._lock:
            events = self._recent(user_id, now)
            in_burst = sum(1 for ts, _ in events if now - ts <= self.BURST)
            if lim["files_per_10min"] and in_burst + files > lim["files_per_10min"]:
                raise UploadRejected(
                    "rate_limited",
                    "Terlalu banyak muat naik dalam masa singkat. Sila cuba sebentar lagi.",
                    429,
                )
            if lim["files_per_day"] and len(events) + files > lim["files_per_day"]:
                raise UploadRejected(
                    "quota_exceeded",
                    "Had muat naik harian telah dicapai. Sila cuba lagi esok.",
                    429,
                )
            used = sum(sz for _, sz in events)
            if lim["bytes_per_day"] and used + size > lim["bytes_per_day"]:
                raise UploadRejected(
                    "quota_exceeded",
                    "Had saiz muat naik harian telah dicapai. Sila cuba lagi esok.",
                    429,
                )

    def record(self, user_id: str, size: int, *, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            self._recent(user_id, now).append((now, int(size)))

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


ledger = UploadLedger()
