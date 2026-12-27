"""Aisha Voice Order: sold from binaapp.my/aisha, set up by this agent.

Aisha is the voice waiter of the Khulafa voice-order app (a separate server):
a diner scans the table QR, orders by voice, and the order rings on the
restaurant's cashier app. Any restaurant can subscribe here without a BinaApp
account. Nobody at BinaApp does anything by hand:

    checkout  -> ToyyibPay bill                          (create_checkout)
    paid      -> the shop is made in the voice app,      (handle_paid_bill,
                 the owner gets the setup link by e-mail   provision)
    menu      -> the owner sends the menu on the setup   (read_menu_photo,
                 page (photo or typed); Aisha goes live    save_menu)
                 and the owner gets code, PIN, app and
                 table QR codes by e-mail
    renewal   -> reminder e-mails with a pay link;       (send_reminders,
                 each paid bill moves paid_until on        create_renewal)

The voice app stops taking orders by itself a few days after paid_until, and
starts again as soon as a renewal is paid.

Environment:
    AISHA_VOICE_URL          the voice app's address (https://...)
    AISHA_ADMIN_KEY          the same value as the voice app's SHOPS_ADMIN_KEY
    AISHA_PRICE_MONTHLY_RM   default 99
    AISHA_PRICE_YEARLY_RM    default 990
Without the first two, or without ToyyibPay, the checkout is closed: nobody
can pay for something that cannot be delivered.

Database: migration 080 (service role only).
"""

from __future__ import annotations

import asyncio
import base64
import calendar
import html as _html
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx
from loguru import logger

from app.core.config import settings
from app.core.pii import mask_email
from app.services.supabase_client import supabase_service

SUBS = "aisha_subscriptions"
PAYMENTS = "aisha_payments"
PLANS = ("monthly", "yearly")
MAX_TABLES = 90
# A free first month is an aisha_payments row of RM0 whose bill code starts with
# this; it goes through the same path as a paid bill, so nothing else is special.
FREE_BILL_PREFIX = "FREE-"
FREE_TRIALS_DEFAULT = 20
MAX_ITEMS = 300
MAX_PHOTO_BYTES = 6 * 1024 * 1024
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MYT = timezone(timedelta(hours=8))
REMIND_DAYS_BEFORE = 5
PAYMENT_CHECK_INTERVAL = timedelta(seconds=20)
VOICE_TIMEOUT = httpx.Timeout(90.0, connect=20.0)      # the voice app may be waking up


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def voice_url() -> str:
    return (os.getenv("AISHA_VOICE_URL") or "").strip().rstrip("/")


def _admin_key() -> str:
    return (os.getenv("AISHA_ADMIN_KEY") or "").strip()


def _price(env: str, default: float) -> float:
    try:
        value = float(os.getenv(env, str(default)))
    except ValueError:
        value = default
    return round(value, 2) if value > 0 else default


def price_rm(plan: str) -> float:
    if plan == "yearly":
        return _price("AISHA_PRICE_YEARLY_RM", 990.0)
    return _price("AISHA_PRICE_MONTHLY_RM", 99.0)


def checkout_open() -> bool:
    """Everything needed to deliver what is sold is configured."""
    return bool(voice_url() and _admin_key() and settings.TOYYIBPAY_SECRET_KEY and settings.TOYYIBPAY_CATEGORY_CODE)


def plans_public() -> Dict[str, Any]:
    return {
        "available": checkout_open(),
        "plans": [
            {"key": "monthly", "price_rm": price_rm("monthly"), "label": "Bulanan"},
            {"key": "yearly", "price_rm": price_rm("yearly"), "label": "Tahunan"},
        ],
        "max_tables": MAX_TABLES,
    }


def trial_slots() -> int:
    """How many restaurants may start with a free first month (AISHA_FREE_TRIALS, 0 = no offer)."""
    try:
        value = int(os.getenv("AISHA_FREE_TRIALS", str(FREE_TRIALS_DEFAULT)))
    except ValueError:
        value = FREE_TRIALS_DEFAULT
    return max(0, min(value, 1000))


def setup_url(token: str) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/aisha/setup/{token}"


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def clean_text(value: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def clean_phone(phone: Any) -> Optional[str]:
    digits = re.sub(r"\D", "", str(phone or ""))
    if digits.startswith("60"):
        digits = "0" + digits[2:]
    return digits if 9 <= len(digits) <= 12 and digits.startswith("0") else None


def today_myt() -> date:
    return datetime.now(MYT).date()


def add_period(start: date, plan: str) -> date:
    """One month (or one year) later; the 31st becomes the month's last day."""
    months = 12 if plan == "yearly" else 1
    index = start.month - 1 + months
    year, month = start.year + index // 12, index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def next_paid_until(current: Optional[str], plan: str, today: Optional[date] = None) -> date:
    """A renewal paid early adds to what is left; one paid late starts today."""
    today = today or today_myt()
    try:
        base = date.fromisoformat(str(current)[:10]) if current else today
    except ValueError:
        base = today
    return add_period(max(base, today), plan)


_DRINK = re.compile(
    r"\b(teh|kopi|milo|nescafe|neslo|sirap|jus|juice|air|ais|limau|bandung|cincau|soya|laici|longan|barli|horlicks|"
    r"coffee|latte|cappuccino|americano|mocha|espresso|tea|drink|smoothie|shake|frappe|soda|coke|cola|pepsi|sprite|"
    r"100 ?plus|mineral|lassi|susu|yogurt|minuman)\b"
)
_RICE = re.compile(r"\b(nasi|rice|bubur|briyani|biryani|beriani)\b")
_NOODLE = re.compile(
    r"\b(mee|mi|mihun|bihun|meehoon|kuey ?teow|kue ?tiau|koay ?teow|maggi|laksa|spaghetti|pasta|ramen|udon|noodle|"
    r"noodles|char ?kuey|loh ?mee|pan ?mee|yee ?mee)\b"
)
_BREAD = re.compile(r"\b(roti|tosai|thosai|dosa|capati|chapati|naan|nan|murtabak|bread|toast|bun|sandwich|burger|pau)\b")
_LAUK = re.compile(
    r"\b(ayam|daging|ikan|kambing|sotong|udang|telur|ketam|kerang|chicken|beef|fish|lamb|mutton|prawn|squid|egg|"
    r"sayur|kangkung|taugeh|tomyam|tom ?yam|sup|soup|kari|curry|rendang|sambal)\b"
)


def category_for(name: str, heading: str = "") -> str:
    """The voice app's own category of a menu line (it decides how Aisha talks
    about it: a drink is "minum sini", has a take-away size, and so on)."""
    n, h = name.lower(), (heading or "").lower()
    if _RICE.search(n):
        return "rice"
    if _NOODLE.search(n):
        return "noodle"
    if _BREAD.search(n):
        return "bread"
    if _DRINK.search(h) or re.search(r"\b(beverage|beverages|drinks)\b", h):
        return "drink"
    if _DRINK.search(n) and not _LAUK.search(n):
        return "drink"
    if _LAUK.search(n):
        return "lauk"
    return "other"


def clean_menu(items: Any) -> List[Dict[str, Any]]:
    """Rows from the setup page -> [{name, price, category}] for the voice app.
    A row without a name or a price above zero is left out; a name twice keeps the first."""
    out: List[Dict[str, Any]] = []
    seen = set()
    for row in items if isinstance(items, list) else []:
        if not isinstance(row, dict):
            continue
        name = clean_text(row.get("name"), 60)
        raw = str(row.get("price") or "").lower().replace("rm", "").replace(",", ".").strip()
        try:
            price = round(float(raw), 2)
        except ValueError:
            continue
        key = name.lower()
        if len(name) < 2 or key in seen or not 0 < price < 10000:
            continue
        seen.add(key)
        out.append({"name": name, "price": price, "category": category_for(name, clean_text(row.get("category"), 60))})
        if len(out) >= MAX_ITEMS:
            break
    return out


# ---------------------------------------------------------------------------
# Database (service role, PostgREST)
# ---------------------------------------------------------------------------


def _url(table: str) -> str:
    return f"{supabase_service.url}/rest/v1/{table}"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _select(table: str, params: Dict[str, str]) -> List[Dict[str, Any]]:
    try:
        async with supabase_service._client() as client:
            resp = await client.get(_url(table), headers=supabase_service.headers, params=params)
        if resp.status_code == 200:
            return resp.json()
        logger.error(f"🎙️ aisha select {table} failed: {resp.status_code} {resp.text[:200]}")
    except Exception as exc:  # noqa: BLE001
        logger.error(f"🎙️ aisha select {table} error: {exc}")
    return []


async def _select_strict(table: str, params: Dict[str, str]) -> Optional[List[Dict[str, Any]]]:
    """Like _select, but None when the read failed, for callers that must not
    take "could not read" for "no rows" (the free-month count)."""
    try:
        async with supabase_service._client() as client:
            resp = await client.get(_url(table), headers=supabase_service.headers, params=params)
        if resp.status_code == 200:
            return resp.json()
        logger.error(f"🎙️ aisha select {table} failed: {resp.status_code} {resp.text[:200]}")
    except Exception as exc:  # noqa: BLE001
        logger.error(f"🎙️ aisha select {table} error: {exc}")
    return None


async def _insert(table: str, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    headers = {**supabase_service.headers, "Prefer": "return=representation"}
    try:
        async with supabase_service._client() as client:
            resp = await client.post(_url(table), headers=headers, json=row)
        if resp.status_code in (200, 201) and resp.json():
            return resp.json()[0]
        logger.error(f"🎙️ aisha insert {table} failed: {resp.status_code} {resp.text[:300]}")
    except Exception as exc:  # noqa: BLE001
        logger.error(f"🎙️ aisha insert {table} error: {exc}")
    return None


async def _patch(table: str, filters: Dict[str, str], data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """PATCH the rows the filters match. Returns the first updated row, or
    None when nothing matched (somebody else won the race) or on an error."""
    headers = {**supabase_service.headers, "Prefer": "return=representation"}
    try:
        async with supabase_service._client() as client:
            resp = await client.patch(_url(table), headers=headers, params=filters, json=data)
        if resp.status_code == 200 and resp.json():
            return resp.json()[0]
        if resp.status_code != 200:
            logger.error(f"🎙️ aisha patch {table} failed: {resp.status_code} {resp.text[:300]}")
    except Exception as exc:  # noqa: BLE001
        logger.error(f"🎙️ aisha patch {table} error: {exc}")
    return None


async def _patch_sub(sub_id: str, data: Dict[str, Any], extra: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
    return await _patch(SUBS, {"id": f"eq.{sub_id}", **(extra or {})}, {**data, "updated_at": _utcnow().isoformat()})


async def get_by_token(token: str) -> Optional[Dict[str, Any]]:
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,80}", token or ""):
        return None
    rows = await _select(SUBS, {"setup_token": f"eq.{token}", "limit": "1"})
    return rows[0] if rows else None


async def get_sub(sub_id: str) -> Optional[Dict[str, Any]]:
    rows = await _select(SUBS, {"id": f"eq.{sub_id}", "limit": "1"})
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# The voice app (its /api/admin/shops, see shops.py there)
# ---------------------------------------------------------------------------


class VoiceAppError(Exception):
    pass


async def _voice(method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not voice_url() or not _admin_key():
        raise VoiceAppError("the voice app is not configured (AISHA_VOICE_URL, AISHA_ADMIN_KEY)")
    try:
        async with httpx.AsyncClient(timeout=VOICE_TIMEOUT) as client:
            resp = await client.request(method, f"{voice_url()}{path}", json=body, headers={"X-Admin-Key": _admin_key()})
    except Exception as exc:  # noqa: BLE001
        raise VoiceAppError(f"the voice app did not answer: {exc}") from exc
    if resp.status_code != 200:
        raise VoiceAppError(f"the voice app answered {resp.status_code}: {resp.text[:200]}")
    return resp.json()


async def voice_shop(sub: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The shop as the voice app has it now (code, PIN, links), or None."""
    if not sub.get("shop_code"):
        return None
    try:
        return await _voice("GET", f"/api/admin/shops/{sub['shop_code']}")
    except VoiceAppError as exc:
        logger.warning(f"🎙️ aisha {sub['id']}: {exc}")
        return None


# ---------------------------------------------------------------------------
# E-mails
# ---------------------------------------------------------------------------


def _shell(heading: str, body_html: str, button_label: str = "", button_url: str = "") -> str:
    button = (
        f'<p style="margin:26px 0 0"><a href="{_html.escape(button_url)}" style="display:inline-block;padding:13px 22px;'
        f'border-radius:12px;background:#0f766e;color:#ffffff;text-decoration:none;font-weight:600">{_html.escape(button_label)}</a></p>'
        if button_url else ""
    )
    return f"""<div style="margin:0;padding:32px 16px;background:#0f172a;font-family:Helvetica,Arial,sans-serif">
<div style="max-width:520px;margin:0 auto;background:#ffffff;border-radius:16px;padding:32px 28px;color:#0f172a">
<p style="margin:0 0 20px;font-size:13px;letter-spacing:.14em;text-transform:uppercase;color:#0f766e">Aisha Voice Order · BinaApp</p>
<h1 style="margin:0 0 14px;font-size:22px;line-height:1.3;font-weight:600">{_html.escape(heading)}</h1>
{body_html}{button}
<p style="margin:28px 0 0;font-size:13px;line-height:1.6;color:#64748b">Ada soalan? Balas sahaja e-mel ini.</p>
</div></div>"""


def _p(text: str) -> str:
    return f'<p style="margin:0 0 12px;font-size:16px;line-height:1.6">{text}</p>'


def _row(label: str, value: str) -> str:
    return (
        f'<tr><td style="padding:8px 12px 8px 0;color:#64748b;font-size:14px;white-space:nowrap">{_html.escape(label)}</td>'
        f'<td style="padding:8px 0;font-size:16px;font-weight:600">{value}</td></tr>'
    )


def _fmt_day(value: Any) -> str:
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        return str(value or "")
    months = ["Januari", "Februari", "Mac", "April", "Mei", "Jun", "Julai", "Ogos", "September", "Oktober", "November", "Disember"]
    return f"{d.day} {months[d.month - 1]} {d.year}"


async def _send(sub: Dict[str, Any], subject: str, html_body: str) -> bool:
    try:
        from app.services.email_service import email_service

        if not email_service._is_configured() or not sub.get("email"):
            logger.warning(f"🎙️ aisha {sub.get('id')}: e-mail not sent (mail is not configured)")
            return False
        return bool(await email_service._send_email(
            to_email=sub["email"], subject=subject, html_content=html_body,
            from_name="Aisha Voice Order", reply_to=settings.SUPPORT_EMAIL,
        ))
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"🎙️ aisha {sub.get('id')}: e-mail to {mask_email(sub.get('email') or '')} failed: {exc}")
        return False


async def _tell_owner(subject: str, message: str, details: Dict[str, Any]) -> None:
    """A short note to BinaApp's own admin inbox: a sale, or something that needs a look."""
    try:
        from app.services.email_service import email_service

        if email_service._is_configured():
            await email_service.send_admin_notification(subject=subject, message=message, details=details)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"🎙️ aisha admin note failed: {exc}")


async def email_welcome(sub: Dict[str, Any]) -> bool:
    name = _html.escape(sub["restaurant_name"])
    trial = await is_trial(sub)
    first = (
        f"Selamat datang! Percubaan percuma 1 bulan untuk <b>{name}</b> telah bermula. Percuma hingga <b>{_fmt_day(sub.get('paid_until'))}</b>; "
        "tiada bayaran diperlukan sekarang, dan tiada caj automatik selepas itu."
        if trial else
        f"Terima kasih! Bayaran untuk <b>{name}</b> telah diterima. Langganan aktif hingga <b>{_fmt_day(sub.get('paid_until'))}</b>."
    )
    body = (
        _p(first)
        + _p("Tinggal satu langkah: hantar menu restoran anda. Ambil gambar menu (atau taip), semak harga, dan tekan Sahkan. "
             "Ia mengambil masa beberapa minit sahaja.")
        + _p("Sebaik menu disahkan, anda akan terima e-mel berisi kod restoran, PIN staf, aplikasi cashier dan kod QR untuk setiap meja.")
    )
    subject, heading = (("Percubaan percuma bermula", "Percubaan percuma bermula. Jom hantar menu.") if trial
                        else ("Bayaran diterima", "Bayaran diterima. Jom hantar menu."))
    return await _send(sub, f"{subject}: hantar menu {sub['restaurant_name']}",
                       _shell(heading, body, "Hantar menu sekarang", setup_url(sub["setup_token"])))


async def email_live(sub: Dict[str, Any], shop: Dict[str, Any]) -> bool:
    links = shop.get("links") or {}
    code = _html.escape(str(shop.get("code") or ""))
    name = _html.escape(sub["restaurant_name"])
    table = (
        '<table style="border-collapse:collapse;margin:6px 0 18px">'
        + _row("Kod restoran", f'<span style="font-family:monospace;font-size:20px">{code}</span>')
        + _row("PIN staf", f'<span style="font-family:monospace;font-size:20px">{_html.escape(str(shop.get("pin") or ""))}</span>')
        + _row("Bilangan meja", str(shop.get("tables") or sub.get("table_count")))
        + _row("Menu", f'{shop.get("items_count") or 0} item')
        + _row("Aktif hingga", _fmt_day(sub.get("paid_until")))
        + "</table>"
    )

    def link(url: str, text: str) -> str:
        return f'<a href="{_html.escape(url)}" style="color:#0f766e;font-weight:600">{_html.escape(text)}</a>'

    steps = (
        '<ol style="margin:0 0 12px;padding-left:20px;font-size:16px;line-height:1.7">'
        f'<li><b>Pasang aplikasi Aisha Cashier</b> pada tablet atau telefon Android di kaunter: '
        f'{link(links.get("apk", ""), "muat turun aplikasi")}. Buka, masukkan kod restoran <b>{code}</b>, kemudian PIN staf. '
        f'Aplikasi ini berbunyi walaupun aplikasi lain sedang dibuka.</li>'
        f'<li style="list-style:none;font-size:14px;color:#475569">iPhone, iPad atau komputer (atau jika mahu ikon bernama {name}): '
        f'{link(links.get("install") or links.get("cashier", ""), "buka skrin cashier")} dalam Chrome atau Safari dan tekan <b>Pasang app</b>.</li>'
        f'<li><b>Cetak kod QR meja</b>: {link(links.get("qr_sheet", ""), "buka halaman QR")} dan tekan Cetak. Tampal satu pada setiap meja.</li>'
        "<li><b>Cuba sendiri</b>: imbas kod QR meja dengan telefon, sebut pesanan, dan sahkan. "
        "Pesanan akan berbunyi pada aplikasi cashier untuk dimasukkan ke POS anda.</li>"
        "</ol>"
    )
    body = (
        _p(f"Aisha kini sedia mengambil pesanan suara di <b>{_html.escape(sub['restaurant_name'])}</b>.")
        + table + steps
        + _p("Simpan e-mel ini. Untuk tukar menu atau harga pada bila-bila masa, guna butang di bawah.")
    )
    return await _send(sub, f"Aisha sudah sedia di {sub['restaurant_name']}",
                       _shell("Aisha sudah sedia. Ini kod, aplikasi dan QR anda.", body, "Urus menu & langganan", setup_url(sub["setup_token"])))


async def email_renewed(sub: Dict[str, Any]) -> bool:
    body = _p(
        f"Terima kasih! Bayaran langganan untuk <b>{_html.escape(sub['restaurant_name'])}</b> telah diterima. "
        f"Aisha aktif hingga <b>{_fmt_day(sub.get('paid_until'))}</b>."
    )
    return await _send(sub, f"Langganan Aisha disambung hingga {_fmt_day(sub.get('paid_until'))}",
                       _shell("Langganan disambung", body, "Urus menu & langganan", setup_url(sub["setup_token"])))


async def email_reminder(sub: Dict[str, Any], due: bool) -> bool:
    name = _html.escape(sub["restaurant_name"])
    day = _fmt_day(sub.get("paid_until"))
    if due:
        heading = "Langganan Aisha tamat hari ini"
        body = _p(f"Langganan Aisha untuk <b>{name}</b> tamat pada <b>{day}</b>. Jika tidak disambung dalam beberapa hari, "
                  "pesanan suara di meja akan berhenti sehingga bayaran dibuat. Kod QR, menu dan aplikasi anda kekal.")
    else:
        heading = "Langganan Aisha hampir tamat"
        body = _p(f"Langganan Aisha untuk <b>{name}</b> aktif hingga <b>{day}</b>. Sambung sekarang supaya pesanan suara di meja tidak terganggu.")
    return await _send(sub, f"{heading}: {sub['restaurant_name']}",
                       _shell(heading, body, "Sambung langganan", setup_url(sub["setup_token"]) + "?renew=1"))


async def resend_links(email: str) -> int:
    """The owner lost the e-mails: send the setup link of every paid subscription under this
    address, to that address only. Returns how many were sent (the caller never tells)."""
    rows = await _select(SUBS, {"email": f"eq.{email}", "status": "in.(paid,awaiting_menu,live)", "limit": "10"})
    sent = 0
    for sub in rows:
        body = _p(f"Ini pautan tetapan untuk <b>{_html.escape(sub['restaurant_name'])}</b>. Guna pautan ini untuk hantar atau tukar menu, "
                  "lihat kod restoran dan PIN staf, dan sambung langganan.") + _p("Jangan kongsi pautan ini: sesiapa yang memilikinya boleh menukar menu anda.")
        if await _send(sub, f"Pautan tetapan Aisha: {sub['restaurant_name']}",
                       _shell("Pautan tetapan anda", body, "Buka tetapan restoran", setup_url(sub["setup_token"]))):
            sent += 1
    return sent


# ---------------------------------------------------------------------------
# Checkout and payment
# ---------------------------------------------------------------------------


async def _create_bill(sub: Dict[str, Any], plan: str, amount: float, renewal: bool) -> Dict[str, Any]:
    from app.services.toyyibpay_service import toyyibpay_service

    period = "tahunan" if plan == "yearly" else "bulanan"
    return await asyncio.to_thread(
        toyyibpay_service.create_bill,
        bill_name="Aisha Voice Order",
        bill_description=f"{'Sambung langganan' if renewal else 'Langganan'} {period} Aisha Voice Order: {sub['restaurant_name']}"[:100],
        bill_amount=amount,
        bill_email=sub["email"],
        bill_phone=sub["phone"],
        bill_name_customer=sub["owner_name"],
        bill_external_reference_no=f"AISHA_{str(sub['id'])[:8]}"[:30],
        return_url=setup_url(sub["setup_token"]),
    )


async def _bill_for(sub: Dict[str, Any], plan: str, renewal: bool) -> Optional[Dict[str, Any]]:
    """One aisha_payments row with a ToyyibPay bill. Returns {payment_url, bill_code} or None."""
    amount = price_rm(plan)
    bill = await _create_bill(sub, plan, amount, renewal)
    if not bill.get("success") or not bill.get("bill_code"):
        logger.error(f"🎙️ aisha {sub['id']}: bill not created: {bill.get('error')}")
        return None
    row = await _insert(PAYMENTS, {
        "subscription_id": sub["id"], "plan": plan, "amount_rm": amount, "bill_code": bill["bill_code"],
    })
    if not row:
        return None
    return {"payment_url": bill.get("payment_url"), "bill_code": bill["bill_code"]}


async def create_checkout(restaurant_name: str, table_count: int, owner_name: str, email: str, phone: str, plan: str) -> Optional[Dict[str, Any]]:
    """A new subscription waiting for its first payment. Inputs are already validated."""
    token = secrets.token_urlsafe(32)
    sub = await _insert(SUBS, {
        "restaurant_name": restaurant_name, "table_count": table_count, "owner_name": owner_name,
        "email": email, "phone": phone, "plan": plan, "setup_token": token,
    })
    if not sub:
        return None
    bill = await _bill_for(sub, plan, renewal=False)
    if not bill:
        await _patch_sub(sub["id"], {"status": "cancelled"}, {"status": "eq.awaiting_payment"})
        return None
    logger.info(f"🎙️ aisha checkout {sub['id']} ({plan}) for {mask_email(email)}")
    return {"payment_url": bill["payment_url"], "setup_url": setup_url(token)}


# ---------------------------------------------------------------------------
# The free first month (the first AISHA_FREE_TRIALS restaurants)
# ---------------------------------------------------------------------------

_trial_lock = asyncio.Lock()          # the backend is one process: one sign-up takes a slot at a time


async def is_trial(sub: Dict[str, Any]) -> bool:
    """True while everything this subscription has "paid" is its free month."""
    rows = await _select(PAYMENTS, {"subscription_id": f"eq.{sub['id']}", "status": "eq.paid", "limit": "50"})
    return bool(rows) and all(str(r.get("bill_code") or "").startswith(FREE_BILL_PREFIX) for r in rows)


async def trials_used() -> Optional[int]:
    rows = await _select_strict(PAYMENTS, {"select": "id", "bill_code": f"like.{FREE_BILL_PREFIX}*", "limit": "2000"})
    return None if rows is None else len(rows)


async def trial_offer() -> Dict[str, int]:
    """What the sales page shows. Nothing is left when the count cannot be read."""
    total = trial_slots()
    used = await trials_used() if total and checkout_open() else None
    return {"total": total, "left": 0 if used is None else max(0, total - used), "months": 1}


async def _subscribed_before(email: str, phone: str) -> bool:
    """An e-mail or phone that already had Aisha (paid or free) gets no free month."""
    for column, value in (("email", email), ("phone", phone)):
        rows = await _select_strict(SUBS, {
            "select": "id", column: f"eq.{value}", "status": "in.(paid,awaiting_menu,live)", "limit": "1"})
        if rows is None or rows:
            return True
    return False


async def create_trial(restaurant_name: str, table_count: int, owner_name: str, email: str, phone: str) -> Dict[str, Any]:
    """A new subscription that starts with one free month, if a slot is left.
    Returns {setup_url} or {error: "none_left" | "had_before" | "failed"}."""
    async with _trial_lock:
        if (await trial_offer())["left"] < 1:
            return {"error": "none_left"}
        if await _subscribed_before(email, phone):
            return {"error": "had_before"}
        token = secrets.token_urlsafe(32)
        sub = await _insert(SUBS, {
            "restaurant_name": restaurant_name, "table_count": table_count, "owner_name": owner_name,
            "email": email, "phone": phone, "plan": "monthly", "setup_token": token,
        })
        if not sub:
            return {"error": "failed"}
        payment = await _insert(PAYMENTS, {
            "subscription_id": sub["id"], "plan": "monthly", "amount_rm": 0,
            "bill_code": FREE_BILL_PREFIX + secrets.token_hex(8),
        })
        if not payment:
            await _patch_sub(sub["id"], {"status": "cancelled"}, {"status": "eq.awaiting_payment"})
            return {"error": "failed"}
    logger.info(f"🎙️ aisha free month {sub['id']} for {mask_email(email)}")
    await _apply_payment(payment, None)          # same path as a paid bill: dates, shop, welcome e-mail
    return {"setup_url": setup_url(token)}


async def create_renewal(sub: Dict[str, Any], plan: Optional[str] = None) -> Optional[Dict[str, Any]]:
    plan = plan if plan in PLANS else sub["plan"]
    return await _bill_for(sub, plan, renewal=sub["status"] != "awaiting_payment")


async def provision(sub: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """paid -> awaiting_menu: make the shop in the voice app (asking twice makes one shop:
    the subscription id is its reference there) and send the setup link. Returns the
    updated subscription, or None if the voice app could not be reached (tried again later)."""
    try:
        shop = await _voice("POST", "/api/admin/shops", {
            "name": sub["restaurant_name"], "tables": sub["table_count"], "email": sub["email"],
            "phone": sub["phone"], "paid_until": sub.get("paid_until"), "ref": str(sub["id"]),
        })
    except VoiceAppError as exc:
        logger.error(f"🎙️ aisha {sub['id']}: shop not made yet: {exc}")
        return None
    updated = await _patch_sub(sub["id"], {"status": "awaiting_menu", "shop_code": shop["code"]}, {"status": "eq.paid"})
    if not updated:
        return None                                   # another caller got here first and sends the e-mail
    await email_welcome(updated)
    trial = await is_trial(updated)
    asyncio.create_task(_tell_owner(
        "Percubaan percuma baru: Aisha Voice Order" if trial else "Jualan baru: Aisha Voice Order",
        f"{updated['restaurant_name']} telah {'memulakan percubaan percuma 1 bulan' if trial else 'melanggan'} Aisha Voice Order.",
        {"Restoran": updated["restaurant_name"], "Pelan": updated["plan"], "Meja": updated["table_count"],
         "Kod kedai": shop["code"], "Aktif hingga": updated.get("paid_until")},
    ))
    return updated


async def _apply_payment(payment: Dict[str, Any], tp_transaction_id: Optional[str]) -> None:
    """A bill was paid. Only the caller that marks it paid goes on, so a callback and a
    status check arriving together move paid_until once."""
    won = await _patch(PAYMENTS, {"id": f"eq.{payment['id']}", "status": "eq.awaiting_payment"}, {
        "status": "paid", "paid_at": _utcnow().isoformat(), "toyyibpay_transaction_id": tp_transaction_id,
    })
    if not won:
        return
    sub = await get_sub(payment["subscription_id"])
    if not sub:
        logger.error(f"🎙️ aisha payment {payment['id']} paid but its subscription is gone")
        return
    paid_until = next_paid_until(sub.get("paid_until"), payment["plan"]).isoformat()
    first = sub["status"] in ("awaiting_payment", "cancelled")
    data: Dict[str, Any] = {"paid_until": paid_until, "plan": payment["plan"]}
    if first:
        data["status"] = "paid"
    sub = await _patch_sub(sub["id"], data) or {**sub, **data}
    logger.info(f"🎙️ aisha {sub['id']} paid (bill={payment.get('bill_code')}), until {paid_until}")
    if first or not sub.get("shop_code"):
        await provision(sub)
        return
    try:
        await _voice("PUT", f"/api/admin/shops/{sub['shop_code']}", {"paid_until": paid_until, "paused": False})
    except VoiceAppError as exc:
        # The date is in our table; sync_voice_dates() pushes it again on the next sweep.
        logger.error(f"🎙️ aisha {sub['id']}: renewal not passed on yet: {exc}")
    await email_renewed(sub)


async def handle_paid_bill(bill_code: str, tp_transaction_id: Optional[str] = None) -> bool:
    """ToyyibPay callback hook. True if ``bill_code`` belongs to an Aisha subscription."""
    rows = await _select(PAYMENTS, {"bill_code": f"eq.{bill_code}", "limit": "1"})
    if not rows:
        return False
    try:
        await _apply_payment(rows[0], tp_transaction_id)
    except Exception as exc:  # noqa: BLE001
        logger.error(f"🎙️ aisha bill {bill_code} processing error: {exc}", exc_info=True)
    return True


def _older_than(value: Any, delta: timedelta) -> bool:
    if not value:
        return True
    try:
        ts = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return True
    return _utcnow() - ts > delta


async def check_open_bills(sub: Dict[str, Any]) -> None:
    """Callback lost? Ask ToyyibPay about this subscription's unpaid bills (paced per bill)."""
    from app.services.toyyibpay_service import toyyibpay_service

    recent = (_utcnow() - timedelta(days=4)).isoformat()          # a ToyyibPay bill can be paid for 3 days
    rows = await _select(PAYMENTS, {
        "subscription_id": f"eq.{sub['id']}", "status": "eq.awaiting_payment", "created_at": f"gte.{recent}",
        "order": "created_at.desc", "limit": "3",
    })
    for payment in rows:
        if not payment.get("bill_code") or not _older_than(payment.get("last_checked_at"), PAYMENT_CHECK_INTERVAL):
            continue
        await _patch(PAYMENTS, {"id": f"eq.{payment['id']}"}, {"last_checked_at": _utcnow().isoformat()})
        result = await asyncio.to_thread(toyyibpay_service.get_bill_transactions, payment["bill_code"])
        transactions = (result.get("transactions") or []) if result.get("success") else []
        for txn in transactions if isinstance(transactions, list) else []:
            if isinstance(txn, dict) and str(txn.get("billpaymentStatus")) == "1":
                await _apply_payment(payment, txn.get("billpaymentInvoiceNo"))
                break


# ---------------------------------------------------------------------------
# The setup page
# ---------------------------------------------------------------------------


async def status_for(sub: Dict[str, Any]) -> Dict[str, Any]:
    """What the owner's setup page shows. Advances a subscription that is waiting
    on a lost callback or on a voice app that was away."""
    await check_open_bills(sub)
    sub = await get_sub(sub["id"]) or sub
    if sub["status"] == "paid":
        sub = await provision(sub) or await get_sub(sub["id"]) or sub
    out: Dict[str, Any] = {
        "status": sub["status"], "restaurant_name": sub["restaurant_name"], "table_count": sub["table_count"],
        "plan": sub["plan"], "paid_until": sub.get("paid_until"), "items": sub.get("menu_items") or [],
        "prices": {p: price_rm(p) for p in PLANS},
    }
    if sub["status"] == "live":
        shop = await voice_shop(sub)
        if shop:
            out["shop"] = {"code": shop["code"], "pin": shop["pin"], "active": shop["active"], "links": shop["links"]}
    return out


async def read_menu_photo(data: bytes, content_type: str) -> Dict[str, Any]:
    """A photo of the menu -> rows for the owner to check. Nothing is saved."""
    from app.services.ai_service import ai_service
    from app.services.menu_ocr import read_menu_from_image

    if not (ai_service.qwen_api_key or ai_service.zai_api_key):
        return {"available": False, "is_menu": False, "items": []}
    data_url = f"data:{content_type};base64,{base64.b64encode(data).decode()}"
    result = await read_menu_from_image(data_url, call_model=ai_service._call_image_check_model)
    items = [{"name": i["name"], "price": i["price"], "category": i.get("category") or ""} for i in result["items"]]
    return {"available": True, "is_menu": bool(result["is_menu"]), "items": items}


async def save_menu(sub: Dict[str, Any], items: Any) -> Dict[str, Any]:
    """The owner confirmed the menu: it goes to the voice app, and the first time
    the owner gets code, PIN, app and QR codes by e-mail.
    Returns {"ok": True, "count": n} or {"ok": False, "error": "..."}."""
    if sub["status"] not in ("awaiting_menu", "live") or not sub.get("shop_code"):
        return {"ok": False, "error": "Langganan ini belum sedia untuk menu."}
    menu = clean_menu(items)
    if not menu:
        return {"ok": False, "error": "Tiada item yang lengkap. Setiap item perlukan nama dan harga."}
    try:
        shop = await _voice("PUT", f"/api/admin/shops/{sub['shop_code']}", {"items": menu})
    except VoiceAppError as exc:
        logger.error(f"🎙️ aisha {sub['id']}: menu not saved: {exc}")
        return {"ok": False, "error": "Menu tidak dapat disimpan sekarang. Sila cuba semula sebentar lagi."}
    shown = [{"name": i["name"], "price": i["price"], "category": i["category"]} for i in menu]
    first = await _patch_sub(sub["id"], {"status": "live", "menu_items": shown}, {"status": "eq.awaiting_menu"})
    if first:
        await email_live(first, shop)
    else:
        await _patch_sub(sub["id"], {"menu_items": shown})
    return {"ok": True, "count": shop.get("items_count", len(menu))}


# ---------------------------------------------------------------------------
# The sweep (reminders, and anything a restart or an outage left behind)
# ---------------------------------------------------------------------------


async def send_reminders(today: Optional[date] = None) -> int:
    """Renewal reminders: one a few days before paid_until, one on the day (or after).
    Each is claimed with a conditional PATCH first, so it is sent once."""
    today = today or today_myt()
    soon = (today + timedelta(days=REMIND_DAYS_BEFORE)).isoformat()
    rows = await _select(SUBS, {
        "status": "in.(awaiting_menu,live)", "paid_until": f"lte.{soon}", "limit": "200",
    })
    sent = 0
    for sub in rows:
        until = str(sub.get("paid_until") or "")[:10]
        if not until:
            continue
        due = until <= today.isoformat()
        column = "reminded_due_for" if due else "reminded_early_for"
        if str(sub.get(column) or "")[:10] == until:
            continue
        if due and date.fromisoformat(until) < today - timedelta(days=30):
            continue                                   # long gone: no more e-mails
        claim = {"id": f"eq.{sub['id']}", "paid_until": f"eq.{until}",
                 "or": f"({column}.is.null,{column}.neq.{until})"}
        if not await _patch(SUBS, claim, {column: until}):
            continue
        if await email_reminder(sub, due):
            sent += 1
    return sent


async def finish_pending() -> int:
    """Subscriptions that are paid but whose shop is not made yet (the voice app was away)."""
    rows = await _select(SUBS, {"status": "eq.paid", "limit": "50"})
    done = 0
    for sub in rows:
        if await provision(sub):
            done += 1
    return done


async def sync_voice_dates() -> int:
    """Make sure the voice app has every recently renewed subscription's paid_until
    (a renewal whose update could not be delivered at the time)."""
    since = (_utcnow() - timedelta(days=2)).isoformat()
    rows = await _select(PAYMENTS, {"status": "eq.paid", "paid_at": f"gte.{since}", "select": "subscription_id", "limit": "200"})
    fixed = 0
    for sub_id in {r["subscription_id"] for r in rows}:
        sub = await get_sub(sub_id)
        if not sub or not sub.get("shop_code") or not sub.get("paid_until"):
            continue
        shop = await voice_shop(sub)
        if shop and str(shop.get("paid_until") or "")[:10] != str(sub["paid_until"])[:10]:
            try:
                await _voice("PUT", f"/api/admin/shops/{sub['shop_code']}", {"paid_until": sub["paid_until"], "paused": False})
                fixed += 1
            except VoiceAppError as exc:
                logger.error(f"🎙️ aisha {sub['id']}: date still not passed on: {exc}")
    return fixed


async def sweep() -> Dict[str, int]:
    result = {"provisioned": 0, "dates": 0, "reminders": 0}
    if not voice_url():
        return result
    for key, job in (("provisioned", finish_pending), ("dates", sync_voice_dates), ("reminders", send_reminders)):
        try:
            result[key] = await job()
        except Exception as exc:  # noqa: BLE001
            logger.error(f"🎙️ aisha sweep {key} error: {exc}")
    if any(result.values()):
        logger.info(f"🎙️ aisha sweep: {result}")
    return result


SWEEP_EVERY_SECONDS = 3600
_sweeper: Optional[asyncio.Task] = None


async def _sweep_forever() -> None:
    await asyncio.sleep(120)                           # let the app finish starting
    while True:
        await sweep()
        await asyncio.sleep(SWEEP_EVERY_SECONDS)


def start_sweeper() -> bool:
    """Hourly sweep, started once at app startup. Off when Aisha is not configured."""
    global _sweeper
    if not voice_url() or (_sweeper and not _sweeper.done()):
        return False
    _sweeper = asyncio.create_task(_sweep_forever())
    return True
