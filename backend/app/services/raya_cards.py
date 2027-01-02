"""Free Hari Raya cards: https://<name>.mysyg.com, made at raya.mysyg.com.

One public page for a whole family group: a greeting, up to three photos and
a "salam" counter. No account, no email, no phone, no payment and, unlike a
wish, no video: a card costs nothing to make, so it can be given away.

A card is a row in ``wishes`` (``package = 'raya'``) so that link names are
shared with the surprise wishes and no migration is needed. It is stored as
``ready`` straight away. What differs from a wish lives here:

* **Closing.** A card closes two months after it was made, and never before
  the season ends (``season_end``). A closed card shows nothing it held, and
  a month later the daily job deletes the row and its photos.
* **Video as an extra.** From the card's private page the sender may buy the
  base video. The card stays public while the bill is unpaid; the paid bill
  moves it ``ready -> paid`` once (guarded by ``paid_at``) and the ordinary
  wish pipeline takes over. A card with a paid video does not close.
* **Text.** Anyone can make one of these without leaving a contact, so links
  and phone / account numbers are refused, as are bank and agency names in
  the address.
"""

from __future__ import annotations

import asyncio
import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from loguru import logger

from app.services import wishes as W
from app.services.supabase_client import supabase_service
from app.services.wish_direction import blocked

PACKAGE = "raya"
HOST_SUB = "raya"
MAX_PHOTOS = 3
MAX_MESSAGE_CHARS = 500
OPEN_FOR = timedelta(days=60)
#: A closed card keeps its row this long (so the link can say "closed").
KEEP_CLOSED_FOR = timedelta(days=30)
MYT = timezone(timedelta(hours=8))

#: Aidilfitri 2027 is expected on 10 March; the season runs a month past it.
#: The offer ends on this day and no card closes before it. Set
#: RAYA_SEASON_END (YYYY-MM-DD) to move it for the next Raya.
_SEASON_END = date(2027, 4, 10)

IDEAS: List[str] = [
    "Selamat Hari Raya Aidilfitri, maaf zahir dan batin. Semoga Syawal ini membawa kita lebih rapat.",
    "Jauh di mata, dekat di hati. Selamat Hari Raya kepada semua saudara dan sahabat. Maaf atas segala salah dan silap kami sekeluarga.",
    "Dari dapur yang penuh rendang dan ruang tamu yang penuh tawa: Selamat Hari Raya! Jemput datang beraya ke rumah kami.",
]

#: Names nobody should be able to imitate with an anonymous page.
_PROTECTED_NAMES = re.compile(
    # brands and agencies, anywhere in the name
    r"maybank|cimb|publicbank|hongleong|ambank|bankislam|bankrakyat|touchngo|shopee|lazada|"
    r"toyyib|lhdn|kwsp|perkeso|pdrm|kerajaan|"
    # words that are also parts of people's names: only on their own
    r"(?:^|-)(?:bank|rhb|bsn|tng|epf|socso|jpj|polis|hasil|bantuan|sumbangan|tebus|menang|hadiah|claim)(?:-|$)"
)
_LINK = re.compile(
    r"[Hh][Tt][Tt][Pp][Ss]?:|[Ww]{3}\.|\b[A-Za-z0-9-]+\.(?:com|my|net|org|info|link|xyz|site|online|shop|store|app|me|ly|co|io|top)\b|\.(?:COM|MY)\b",
)
_LONG_NUMBER = re.compile(r"(?:\d[\s-]?){8,}")


def season_end() -> date:
    try:
        return date.fromisoformat((os.getenv("RAYA_SEASON_END") or "").strip())
    except ValueError:
        return _SEASON_END


def _end_of(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=MYT)


def offer_open(now: Optional[datetime] = None) -> bool:
    return (now or W._utcnow()) <= _end_of(season_end())


def is_card(row: Optional[Dict[str, Any]]) -> bool:
    return (row or {}).get("package") == PACKAGE


def closes_at(row: Dict[str, Any]) -> Optional[datetime]:
    """When the card closes, or None if it stays (its video was paid for)."""
    if row.get("paid_at"):
        return None
    created = W._parse_ts(row.get("created_at")) or W._utcnow()
    return max(_end_of((created + OPEN_FOR).astimezone(MYT).date()), _end_of(season_end()))


def is_closed(row: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    if not is_card(row):
        return False
    closing = closes_at(row)
    return closing is not None and (now or W._utcnow()) > closing


def name_problem(slug: str) -> Optional[str]:
    problem = W.slug_problem(slug)
    if problem:
        return problem
    if _PROTECTED_NAMES.search(slug):
        return "Nama pautan ini tidak dibenarkan. Cuba nama keluarga anda."
    return None


def text_problem(*texts: str) -> Optional[str]:
    joined = "\n".join(t or "" for t in texts)
    if _LINK.search(joined) or _LONG_NUMBER.search(joined):
        return "Kad raya tidak boleh ada pautan, nombor telefon atau nombor akaun."
    if blocked(joined):
        return "Ada perkataan yang tidak sesuai untuk kad raya. Ubah ucapan anda."
    return None


# ---------------------------------------------------------------------------
# A cap on the whole offer, so an anonymous free form has a worst case
# ---------------------------------------------------------------------------

_today = {"day": None, "count": 0}


def daily_limit() -> int:
    try:
        return max(0, int(os.getenv("RAYA_DAILY_LIMIT", "1000")))
    except ValueError:
        return 1000


def take_daily_slot() -> bool:
    day = datetime.now(MYT).date()
    if _today["day"] != day:
        _today.update(day=day, count=0)
    if _today["count"] >= daily_limit():
        return False
    _today["count"] += 1
    return True


# ---------------------------------------------------------------------------
# Addresses and public shapes
# ---------------------------------------------------------------------------


def creator_url() -> str:
    return f"https://{HOST_SUB}.{W.wish_domain()}/"


def manage_url(card_id: str, token: str) -> str:
    return f"https://{HOST_SUB}.{W.wish_domain()}/k/{card_id}?t={token}"


def share_image(row: Dict[str, Any]) -> str:
    """The link preview: the family's own photo, cropped for WhatsApp."""
    photos = row.get("photo_urls") or []
    if photos and "/image/upload/" in photos[0]:
        return photos[0].replace(
            "/image/upload/", "/image/upload/c_fill,g_auto,w_1200,h_630,q_auto/", 1
        )
    return f"https://{HOST_SUB}.{W.wish_domain()}/raya.png"


def public_view(row: Dict[str, Any]) -> Dict[str, Any]:
    ready = row.get("status") == "ready"
    return {
        "slug": row.get("slug"),
        "name": row.get("sender_name"),
        "message": row.get("message"),
        "photo_urls": row.get("photo_urls") or [],
        "video_url": row.get("video_url") if ready else None,
        "poster_url": row.get("poster_url") if ready else None,
        "salam": int(row.get("heart_count") or 0),
        "url": W.wish_url(row["slug"]),
    }


def manage_view(row: Dict[str, Any]) -> Dict[str, Any]:
    closing = closes_at(row)
    status = row.get("status")
    if status == "ready" and row.get("video_url"):
        video = "ready"
    elif row.get("paid_at"):
        video = "failed" if status == "video_failed" else "making"
    elif row.get("bill_code"):
        video = "unpaid"
    else:
        video = "none"
    return {
        "name": row.get("sender_name"),
        "url": W.wish_url(row["slug"]),
        "views": int(row.get("view_count") or 0),
        "salam": int(row.get("heart_count") or 0),
        "closes_on": closing.astimezone(MYT).date().isoformat() if closing else None,
        "closed": is_closed(row),
        "has_photo": bool(row.get("photo_urls")),
        "video": video,
        "payment_url": W.payment_page_url(row.get("bill_code")) if video == "unpaid" else None,
    }


# ---------------------------------------------------------------------------
# The video extra
# ---------------------------------------------------------------------------


async def start_video_bill(
    row: Dict[str, Any], token: str, email: str, phone: str
) -> Optional[str]:
    """The payment page for this card's video, or None if it cannot be
    opened. One bill per card: asking again returns the same one, so a card
    can never be paid for twice."""
    if row.get("bill_code"):
        return W.payment_page_url(row["bill_code"])
    price = W.package_price_rm(W.PACKAGE_BASE)
    bill = await W.create_bill(
        {**row, "payer_email": email, "payer_phone": phone, "amount_rm": price},
        token, return_url=manage_url(row["id"], token),
    )
    if not bill.get("success"):
        logger.error(f"🌙 card {row['slug']} bill failed: {bill.get('error')}")
        return None
    saved = await W._patch(
        row["id"],
        {"bill_code": bill["bill_code"], "payer_email": email, "payer_phone": phone},
        {"bill_code": "is.null"},
    )
    if not saved:
        # Another tap stored its bill first (or the save failed): never send
        # anyone to a bill we could not match to this card afterwards.
        fresh = await W.get_by_id(row["id"])
        return W.payment_page_url((fresh or {}).get("bill_code"))
    logger.info(f"🌙 card {row['slug']} video bill {bill['bill_code']}")
    return bill["payment_url"]


async def mark_video_paid(
    row: Dict[str, Any], tp_transaction_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """ready -> paid, once. ``paid_at`` is the guard: a card is ``ready``
    both before the video and after it, so the status alone is not enough."""
    now = W._utcnow().isoformat()
    updated = await W._patch(
        row["id"],
        {
            "status": "paid", "paid_at": now, "updated_at": now,
            "amount_rm": W.package_price_rm(W.PACKAGE_BASE),
            "toyyibpay_transaction_id": tp_transaction_id,
        },
        {"status": "eq.ready", "paid_at": "is.null"},
    )
    if updated:
        logger.info(f"🌙 card {row['slug']} video paid (bill={row.get('bill_code')})")
    return updated


async def advance(row: Dict[str, Any]) -> Dict[str, Any]:
    """One step forward: a lost payment callback, then the video itself."""
    if row.get("status") == "ready":
        if not row.get("bill_code") or row.get("paid_at"):
            return row
        if not W._older_than(row.get("last_polled_at"), W.PAYMENT_CHECK_INTERVAL):
            return row
        try:
            await W._patch(row["id"], {"last_polled_at": W._utcnow().isoformat()})
            paid, invoice = await W.bill_is_paid(row["bill_code"])
            updated = await mark_video_paid(row, invoice) if paid else None
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"🌙 card {row.get('slug')} payment check failed: {exc}")
            return row
        if not updated:
            return row
        row = updated
    return await W.advance(row)


# ---------------------------------------------------------------------------
# Deleting
# ---------------------------------------------------------------------------


def _public_id(url: str) -> Optional[str]:
    match = re.search(r"/(mysyg/wishes/[^/?]+?)\.\w+(?:\?|$)", url or "")
    return match.group(1) if match else None


def _destroy_photos_sync(urls: List[str]) -> None:
    import cloudinary.uploader

    for url in urls:
        public_id = _public_id(url)
        if public_id:
            cloudinary.uploader.destroy(public_id, resource_type="image", invalidate=True)


async def delete_card(row: Dict[str, Any]) -> bool:
    """Photos first: if they cannot be removed the row stays, so the card
    can be deleted again instead of leaving photos nobody can find."""
    if not is_card(row):
        return False
    try:
        await asyncio.to_thread(_destroy_photos_sync, list(row.get("photo_urls") or []))
        async with supabase_service._client() as client:
            resp = await client.delete(
                W._url(), headers=supabase_service.headers,
                params={"id": f"eq.{row['id']}", "package": f"eq.{PACKAGE}"},
            )
        if resp.status_code in (200, 204):
            logger.info(f"🌙 card {row.get('slug')} deleted")
            return True
        logger.error(f"🌙 card {row.get('slug')} delete failed: {resp.status_code} {resp.text[:200]}")
    except Exception as exc:  # noqa: BLE001
        logger.error(f"🌙 card {row.get('slug')} delete error: {exc}")
    return False


async def purge_closed(limit: int = 200) -> int:
    """Delete cards that closed over ``KEEP_CLOSED_FOR`` ago (daily job)."""
    now = W._utcnow()
    if now - KEEP_CLOSED_FOR <= _end_of(season_end()):
        return 0  # no card can have closed that long ago yet
    cutoff = (now - OPEN_FOR - KEEP_CLOSED_FOR).isoformat()
    async with supabase_service._client() as client:
        resp = await client.get(
            W._url(), headers=supabase_service.headers,
            params={"package": f"eq.{PACKAGE}", "paid_at": "is.null",
                    "created_at": f"lt.{cutoff}", "order": "created_at", "limit": str(limit)},
        )
    if resp.status_code != 200:
        logger.warning(f"🌙 closed cards could not be listed: {resp.status_code} {resp.text[:200]}")
        return 0
    removed = 0
    for row in resp.json():
        if is_closed(row, now - KEEP_CLOSED_FOR) and await delete_card(row):
            removed += 1
    return removed
