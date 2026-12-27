"""Aisha Voice Order API (no BinaApp login).

    GET  /api/v1/aisha/plans                      prices, and whether the checkout is open
    POST /api/v1/aisha/checkout                   new subscription -> ToyyibPay payment link,
                                                  or (trial) a free first month while slots are left
    POST /api/v1/aisha/resend-link                the setup link again, to the owner's own e-mail
    GET  /api/v1/aisha/setup/{token}              the owner's setup page (advances the subscription)
    POST /api/v1/aisha/setup/{token}/read-menu    a menu photo -> rows to check (nothing is saved)
    POST /api/v1/aisha/setup/{token}/menu         the checked menu -> Aisha goes live
    POST /api/v1/aisha/setup/{token}/renew        a renewal bill -> ToyyibPay payment link

The token is the secret in the link e-mailed to the owner. See services/aisha_voice.py.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from app.services import aisha_voice as A

router = APIRouter()

PHOTO_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}

_hits: Dict[str, Deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _limited(key: str, cap: int, window_seconds: float) -> bool:
    """True when ``key`` has used its allowance. In memory: the backend is one process."""
    now = time.monotonic()
    hits = _hits[key]
    while hits and now - hits[0] > window_seconds:
        hits.popleft()
    if len(hits) >= cap:
        return True
    hits.append(now)
    if len(_hits) > 5000:
        for stale in [k for k, v in _hits.items() if not v or now - v[-1] > 86400]:
            _hits.pop(stale, None)
    return False


async def _sub(token: str) -> Dict[str, Any]:
    sub = await A.get_by_token(token)
    if not sub or sub["status"] == "cancelled":
        raise HTTPException(404, "Pautan ini tidak sah.")
    return sub


@router.get("/aisha/plans")
async def plans():
    return {**A.plans_public(), "free_trial": await A.trial_offer()}


class CheckoutRequest(BaseModel):
    restaurant_name: str = Field(..., max_length=120)
    table_count: int
    owner_name: str = Field(..., max_length=120)
    email: str = Field(..., max_length=200)
    phone: str = Field(..., max_length=40)
    plan: str = "monthly"
    consent: bool = False
    # The page showed the free first month and the owner asked for it.
    trial: bool = False


@router.post("/aisha/checkout")
async def checkout(body: CheckoutRequest, request: Request):
    if not A.checkout_open():
        raise HTTPException(503, "Langganan Aisha belum dibuka. Sila cuba lagi kemudian.")
    restaurant = A.clean_text(body.restaurant_name, 60)
    owner = A.clean_text(body.owner_name, 60)
    email = (body.email or "").strip().lower()
    phone = A.clean_phone(body.phone)
    if len(restaurant) < 2:
        raise HTTPException(400, "Sila isi nama restoran.")
    if len(owner) < 2:
        raise HTTPException(400, "Sila isi nama anda.")
    if not A.EMAIL_RE.match(email):
        raise HTTPException(400, "Alamat e-mel tidak sah.")
    if not phone:
        raise HTTPException(400, "Nombor telefon tidak sah. Contoh: 0123456789")
    if not 1 <= body.table_count <= A.MAX_TABLES:
        raise HTTPException(400, f"Bilangan meja mesti antara 1 dan {A.MAX_TABLES}.")
    if body.plan not in A.PLANS:
        raise HTTPException(400, "Pelan tidak sah.")
    if not body.consent:
        raise HTTPException(400, "Sila setuju dengan terma perkhidmatan dan polisi privasi.")
    if body.trial:
        # No payment stands in the way of a free month, so it is paced harder.
        if _limited("trial:" + _client_ip(request), 3, 86400):
            raise HTTPException(429, "Terlalu banyak cubaan. Sila cuba lagi esok.")
        out = await A.create_trial(restaurant, body.table_count, owner, email, phone)
        if out.get("error") == "none_left":
            raise HTTPException(409, "Tawaran percuma sudah habis. Anda masih boleh melanggan seperti biasa.")
        if out.get("error") == "had_before":
            raise HTTPException(409, "E-mel atau nombor telefon ini sudah pernah menggunakan Aisha. "
                                     "Tawaran percuma hanya untuk restoran baharu.")
        if not out.get("setup_url"):
            raise HTTPException(502, "Pendaftaran tidak dapat dibuat sekarang. Sila cuba lagi sebentar.")
        return {"free": True, "setup_url": out["setup_url"]}
    # Each accepted request makes a ToyyibPay bill, so those are what is paced.
    if _limited("checkout:" + _client_ip(request), 6, 3600):
        raise HTTPException(429, "Terlalu banyak cubaan. Sila cuba lagi sejam lagi.")
    result = await A.create_checkout(restaurant, body.table_count, owner, email, phone, body.plan)
    if not result or not result.get("payment_url"):
        raise HTTPException(502, "Bil bayaran tidak dapat dibuat sekarang. Sila cuba lagi sebentar.")
    return result


class ResendRequest(BaseModel):
    email: str = Field(..., max_length=200)


@router.post("/aisha/resend-link")
async def resend_link(body: ResendRequest, request: Request):
    """Always the same answer, so nobody learns from it whether an address subscribes."""
    email = (body.email or "").strip().lower()
    if not A.EMAIL_RE.match(email):
        raise HTTPException(400, "Alamat e-mel tidak sah.")
    if _limited("resend:" + _client_ip(request), 5, 3600) or _limited("resend-to:" + email, 3, 3600):
        raise HTTPException(429, "Terlalu banyak cubaan. Sila cuba lagi sejam lagi.")
    await A.resend_links(email)
    return {"ok": True}


@router.get("/aisha/setup/{token}")
async def setup_status(token: str):
    return await A.status_for(await _sub(token))


@router.post("/aisha/setup/{token}/read-menu")
async def read_menu(token: str, photo: UploadFile = File(...)):
    sub = await _sub(token)
    if sub["status"] not in ("awaiting_menu", "live"):
        raise HTTPException(409, "Langganan ini belum sedia untuk menu.")
    if _limited(f"photo:{sub['id']}", 30, 86400):
        raise HTTPException(429, "Terlalu banyak gambar hari ini. Sila taip menu, atau cuba lagi esok.")
    content_type = (photo.content_type or "").lower()
    if content_type not in PHOTO_TYPES:
        raise HTTPException(400, "Sila guna gambar JPG, PNG atau WebP.")
    data = await photo.read(A.MAX_PHOTO_BYTES + 1)
    if not data or len(data) > A.MAX_PHOTO_BYTES:
        raise HTTPException(400, "Gambar terlalu besar (had 6 MB).")
    return await A.read_menu_photo(data, "image/jpeg" if content_type == "image/jpg" else content_type)


class MenuRow(BaseModel):
    name: str = Field("", max_length=200)
    price: Optional[Any] = None
    category: str = Field("", max_length=120)


class MenuRequest(BaseModel):
    items: List[MenuRow] = Field(..., max_length=600)


@router.post("/aisha/setup/{token}/menu")
async def save_menu(token: str, body: MenuRequest):
    sub = await _sub(token)
    if _limited(f"menu:{sub['id']}", 40, 3600):
        raise HTTPException(429, "Terlalu banyak cubaan. Sila cuba lagi sebentar.")
    result = await A.save_menu(sub, [row.model_dump() for row in body.items])
    if not result["ok"]:
        raise HTTPException(400, result["error"])
    return result


class RenewRequest(BaseModel):
    plan: Optional[str] = None


@router.post("/aisha/setup/{token}/renew")
async def renew(token: str, body: RenewRequest):
    sub = await _sub(token)
    if not A.checkout_open():
        raise HTTPException(503, "Bayaran belum dibuka. Sila cuba lagi kemudian.")
    if _limited(f"renew:{sub['id']}", 6, 3600):
        raise HTTPException(429, "Terlalu banyak cubaan. Sila cuba lagi sebentar.")
    bill = await A.create_renewal(sub, body.plan)
    if not bill or not bill.get("payment_url"):
        raise HTTPException(502, "Bil bayaran tidak dapat dibuat sekarang. Sila cuba lagi sebentar.")
    return {"payment_url": bill["payment_url"]}
