"""Free Hari Raya cards API (no login, no contact details).

    GET  /api/v1/raya/check-name?slug=   is the link name free?
    POST /api/v1/raya                    make a card (multipart)
    GET  /api/v1/raya/{id}?t=TOKEN       the sender's view (advances a video)
    POST /api/v1/raya/{id}/video?t=      buy the video extra -> payment page
    POST /api/v1/raya/{id}/delete?t=     remove the card and its photos
    POST /api/v1/raya/card/{slug}/salam  a visitor's "salam"

See services/raya_cards.py.
"""

from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from loguru import logger

from app.api.v1.endpoints import wishes as wish_api
from app.services import raya_cards as R
from app.services import wishes as W

router = APIRouter()

#: Per address and hour. Generous: a kampung may share one mobile address.
_CREATE_LIMIT = 15
_SALAM_LIMIT = 20
_NAME_TAKEN = "Nama pautan ini sudah digunakan. Cuba nama lain."
_MISSING = "Kad tidak dijumpai."


@router.get("/raya/check-name")
async def check_name(slug: str = ""):
    slug = (slug or "").strip().lower()
    problem = R.name_problem(slug)
    if problem:
        return {"slug": slug, "available": False, "problem": problem}
    existing = await W.get_by_slug(slug)
    if existing and not (
        existing.get("status") == "awaiting_payment"
        and W._older_than(existing.get("created_at"), W.UNPAID_SLUG_HOLD)
    ):
        return {"slug": slug, "available": False, "problem": _NAME_TAKEN}
    return {"slug": slug, "available": True}


@router.post("/raya")
async def create_card(
    request: Request,
    slug: str = Form(...),
    name: str = Form(...),
    message: str = Form(...),
    consent: str = Form(""),
    photos: List[UploadFile] = File(default=[]),
):
    if not R.offer_open():
        raise HTTPException(410, "Kad raya percuma sudah ditutup untuk tahun ini. Jumpa lagi Raya akan datang!")
    slug = (slug or "").strip().lower()
    problem = R.name_problem(slug)
    if problem:
        raise HTTPException(400, problem)
    name = W.clean_text(name, W.MAX_NAME_CHARS)
    text = W.clean_text(message, R.MAX_MESSAGE_CHARS)
    if not name:
        raise HTTPException(400, "Isi nama anda atau nama keluarga.")
    if len(text) < 5:
        raise HTTPException(400, "Tulis ucapan raya anda.")
    problem = R.text_problem(name, text)
    if problem:
        raise HTTPException(400, problem)
    files = [f for f in (photos or []) if f and f.filename][: R.MAX_PHOTOS]
    if files and consent.lower() not in ("1", "true", "yes", "on"):
        raise HTTPException(400, "Sila sahkan anda dibenarkan menggunakan gambar ini.")

    await W.delete_stale_unpaid(slug)
    if await W.get_by_slug(slug):
        raise HTTPException(409, _NAME_TAKEN)
    # Counted only once the form is right, so typing mistakes cost nothing.
    if wish_api._public_limited("raya-create", wish_api._client_ip(request), "-", _CREATE_LIMIT):
        raise HTTPException(429, "Terlalu banyak kad dari sambungan ini. Cuba lagi sejam lagi.")
    if not R.take_daily_slot():
        raise HTTPException(429, "Kad percuma untuk hari ini sudah habis. Cuba lagi esok.")

    photo_urls = await wish_api.store_photos(files, slug) if files else []
    token = W.new_token()
    row = await W.insert({
        "slug": slug,
        "status": "ready",
        "package": R.PACKAGE,
        "occasion": "raya",
        "sender_name": name,
        "recipient_name": "Semua",
        "message": text,
        "music_style": "acoustic",
        "photo_urls": photo_urls,
        "payer_email": "",
        "payer_phone": "",
        "edit_token_hash": W.hash_token(token),
        "amount_rm": 0,
        "video_seconds": W.package_seconds(W.PACKAGE_BASE),
    })
    if not row:
        raise HTTPException(409, "Kad tidak dapat disimpan. Cuba nama pautan lain, atau cuba sebentar lagi.")
    logger.info(f"🌙 card {slug} created ({len(photo_urls)} photos)")
    return {"id": row["id"], "url": W.wish_url(slug), "manage_url": R.manage_url(row["id"], token)}


async def _own_card(card_id: str, token: str) -> dict:
    try:
        uuid.UUID(card_id)
    except ValueError:
        raise HTTPException(404, _MISSING)
    row = await W.get_by_id(card_id)
    if not row or not R.is_card(row) or not W.token_matches(row, token):
        raise HTTPException(404, _MISSING)
    return row


@router.get("/raya/{card_id}")
async def card_status(card_id: str, t: str = ""):
    return R.manage_view(await R.advance(await _own_card(card_id, t)))


@router.post("/raya/{card_id}/video")
async def card_video(card_id: str, request: Request, t: str = ""):
    row = await _own_card(card_id, t)
    if row.get("paid_at"):
        raise HTTPException(409, "Video untuk kad ini sudah dibayar.")
    if R.is_closed(row):
        raise HTTPException(410, "Kad ini sudah ditutup.")
    if not row.get("photo_urls"):
        raise HTTPException(400, "Kad ini tiada gambar. Video dibuat daripada gambar anda.")
    body = await wish_api._json_body(request)
    email = str(body.get("email") or "").strip().lower()
    phone = W.clean_phone(str(body.get("phone") or ""))
    if not W.EMAIL_RE.match(email):
        raise HTTPException(400, "Alamat emel tidak sah.")
    if not phone:
        raise HTTPException(400, "Nombor telefon tidak sah. Contoh: 0123456789")
    url = await R.start_video_bill(row, t, email, phone)
    if not url:
        raise HTTPException(502, "Gagal membuka pembayaran. Sila cuba sebentar lagi.")
    return {"payment_url": url}


@router.post("/raya/{card_id}/delete")
async def card_delete(card_id: str, t: str = ""):
    row = await _own_card(card_id, t)
    if row.get("status") in ("paid", "generating", "storing"):
        raise HTTPException(409, "Video sedang dibuat. Padam kad selepas video siap.")
    if not await R.delete_card(row):
        raise HTTPException(503, "Kad tidak dapat dipadam sekarang. Cuba lagi sebentar.")
    return {"ok": True}


@router.post("/raya/card/{slug}/salam")
async def card_salam(slug: str, request: Request):
    row = await W.get_by_slug((slug or "").lower())
    if not row or not R.is_card(row) or R.is_closed(row):
        raise HTTPException(404, _MISSING)
    if wish_api._public_limited("raya-salam", wish_api._client_ip(request), row["slug"], _SALAM_LIMIT):
        return {"salam": int(row.get("heart_count") or 0)}
    return {"salam": await W.add_hearts(row, 1)}
