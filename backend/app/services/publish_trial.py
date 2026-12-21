"""
7-day publish trial for Free-plan users (migration 075_publish_trials.sql).

The Free plan is preview-only. An admin grants a Free user a trial; the user
may then publish to *.binaapp.my. The trial_days (7) start at the first
publish, not at the grant, so someone who comes back late still gets a full
week. An unused grant lapses at offer_expires_at (30 days after the grant).

plan_features.can_publish_subdomain asks has_active_publish_trial() after
the paid-plan check, so publishing AND the serve-time subdomain gate both
honour the trial, and both stop when it ends (the site then shows the
upgrade page). Everything fails closed: an error means "no trial".
"""

from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Dict, Optional, Tuple

import httpx
from loguru import logger

from app.core.config import settings

TRIAL_DAYS = 7
OFFER_VALID_DAYS = 30

_TABLE_URL = f"{settings.SUPABASE_URL}/rest/v1/publish_trials"


def _headers() -> Dict[str, str]:
    key = settings.SUPABASE_SERVICE_ROLE_KEY
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# State (pure)
# ---------------------------------------------------------------------------

def trial_state(row: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> str:
    """none | offered (granted, not started) | active | ended | lapsed."""
    if not row:
        return "none"
    now = now or _now()
    ends_at = _parse(row.get("ends_at"))
    if row.get("started_at") and ends_at:
        return "active" if now < ends_at else "ended"
    offer_end = _parse(row.get("offer_expires_at"))
    if offer_end and now >= offer_end:
        return "lapsed"
    return "offered"


def trial_allows_publish(row: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> bool:
    """An offered trial may publish (that starts the clock); an active one may
    publish and be served."""
    return trial_state(row, now) in ("offered", "active")


def trial_summary(row: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> Dict[str, Any]:
    """What the dashboard and admin screen show."""
    now = now or _now()
    state = trial_state(row, now)
    ends_at = _parse((row or {}).get("ends_at"))
    days_left = None
    if state == "active" and ends_at:
        days_left = max(0, (ends_at - now).days + (1 if (ends_at - now).seconds else 0))
    return {
        "state": state,
        "trial_days": (row or {}).get("trial_days") or TRIAL_DAYS,
        "started_at": (row or {}).get("started_at"),
        "ends_at": (row or {}).get("ends_at"),
        "offer_expires_at": (row or {}).get("offer_expires_at"),
        "emailed_at": (row or {}).get("emailed_at"),
        "email_error": (row or {}).get("email_error"),
        "days_left": days_left,
    }


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

async def get_publish_trial(user_id: str) -> Optional[Dict[str, Any]]:
    """The user's trial row, or None (also on error — fail closed)."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                _TABLE_URL,
                headers=_headers(),
                params={"user_id": f"eq.{user_id}", "select": "*", "limit": "1"},
            )
        if resp.status_code != 200:
            logger.warning(f"[publish_trial] lookup non-200 for {user_id}: {resp.status_code}")
            return None
        rows = resp.json()
        return rows[0] if rows else None
    except Exception as e:
        logger.warning(f"[publish_trial] lookup failed for {user_id}: {e}")
        return None


async def get_publish_trials(user_ids: list) -> Dict[str, Dict[str, Any]]:
    """Trial rows for many users, keyed by user_id. Empty on error."""
    if not user_ids:
        return {}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                _TABLE_URL,
                headers=_headers(),
                params={"user_id": f"in.({','.join(user_ids)})", "select": "*"},
            )
        if resp.status_code != 200:
            logger.warning(f"[publish_trial] bulk lookup non-200: {resp.status_code} {resp.text[:200]}")
            return {}
        return {r["user_id"]: r for r in resp.json()}
    except Exception as e:
        logger.warning(f"[publish_trial] bulk lookup failed: {e}")
        return {}


async def has_active_publish_trial(user_id: str) -> bool:
    if not user_id:
        return False
    return trial_allows_publish(await get_publish_trial(user_id))


async def grant_publish_trial(user_id: str, granted_by: Optional[str], days: int = TRIAL_DAYS) -> Dict[str, Any]:
    """Create the grant. An existing row is left as it is (a trial already
    used or running is never reset). Returns the row as it now stands."""
    now = _now()
    payload = {
        "user_id": user_id,
        "trial_days": days,
        "granted_at": _iso(now),
        "granted_by": granted_by,
        "offer_expires_at": _iso(now + timedelta(days=OFFER_VALID_DAYS)),
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            _TABLE_URL,
            headers={**_headers(), "Prefer": "resolution=ignore-duplicates,return=minimal"},
            params={"on_conflict": "user_id"},
            json=payload,
        )
    if resp.status_code not in (200, 201, 204):
        raise RuntimeError(f"grant failed: {resp.status_code} {resp.text[:200]}")
    row = await get_publish_trial(user_id)
    if not row:
        raise RuntimeError("grant not readable after insert")
    return row


async def mark_trial_emailed(user_id: str, error: Optional[str] = None) -> None:
    body: Dict[str, Any] = {"email_error": error}
    if not error:
        body["emailed_at"] = _iso(_now())
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.patch(
                _TABLE_URL,
                headers={**_headers(), "Prefer": "return=minimal"},
                params={"user_id": f"eq.{user_id}"},
                json=body,
            )
    except Exception as e:
        logger.warning(f"[publish_trial] mark emailed failed for {user_id}: {e}")


async def start_publish_trial_clock(user_id: str) -> None:
    """Called when a publish has passed the plan gate. If the user holds an
    offered (not yet started) trial, the trial_days start now. Never raises:
    a failure here must not break a publish."""
    try:
        row = await get_publish_trial(user_id)
        if trial_state(row) != "offered":
            return
        now = _now()
        days = int(row.get("trial_days") or TRIAL_DAYS)
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.patch(
                _TABLE_URL,
                headers={**_headers(), "Prefer": "return=minimal"},
                # started_at=is.null: two publishes at once start it once.
                params={"user_id": f"eq.{user_id}", "started_at": "is.null"},
                json={"started_at": _iso(now), "ends_at": _iso(now + timedelta(days=days))},
            )
        logger.info(f"[publish_trial] {days}-day trial started for {user_id}")
    except Exception as e:
        logger.warning(f"[publish_trial] could not start clock for {user_id}: {e}")


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

def _site_url() -> str:
    url = (settings.FRONTEND_URL or "").rstrip("/")
    return url if url.startswith("https://") else "https://www.binaapp.my"


def build_trial_email(name: Optional[str], has_draft: bool) -> Tuple[str, str, str]:
    """(subject, html, text) in Bahasa Malaysia."""
    raw_first = (name or "").strip().split(" ")[0] if (name or "").strip() else ""
    first = escape(raw_first)
    hello = f"Hai {first}," if first else "Hai,"
    hello_text = f"Hai {raw_first}," if raw_first else "Hai,"
    if has_draft:
        link = f"{_site_url()}/my-projects"
        action = "Terbitkan laman web anda"
        step = "Draf laman web anda sudah ada. Buka <b>Projek Saya</b> dan tekan <b>Terbitkan ke subdomain</b>."
        step_text = "Draf laman web anda sudah ada. Buka Projek Saya dan tekan Terbitkan ke subdomain."
    else:
        link = f"{_site_url()}/create"
        action = "Bina laman web saya"
        step = "Tulis nama kedai dan apa yang anda jual — BinaApp siapkan laman web dalam beberapa minit."
        step_text = step
    subject = f"Hadiah untuk anda: terbit laman web PERCUMA selama {TRIAL_DAYS} hari"
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#1f2937;line-height:1.6">
  <div style="max-width:560px;margin:0 auto;padding:24px 16px">
    <div style="background:#ea580c;color:#fff;padding:20px 24px;border-radius:12px 12px 0 0">
      <div style="font-size:20px;font-weight:bold">Laman web anda, live {TRIAL_DAYS} hari — percuma</div>
    </div>
    <div style="background:#fff;padding:24px;border-radius:0 0 12px 12px">
      <p>{hello}</p>
      <p>Terima kasih kerana mendaftar dengan BinaApp. Sebagai hadiah, kami buka akaun anda supaya
      laman web anda boleh <b>live di alamat sendiri</b> (contoh: <i>kedaianda.binaapp.my</i>)
      selama <b>{TRIAL_DAYS} hari, percuma</b>.</p>
      <p>{step}</p>
      <p style="text-align:center;margin:28px 0">
        <a href="{link}" style="background:#16a34a;color:#fff;text-decoration:none;padding:14px 28px;border-radius:8px;font-weight:bold;display:inline-block">{action}</a>
      </p>
      <p><b>Kongsikan pautan laman web anda</b> kepada pelanggan di WhatsApp, Facebook dan TikTok —
      mereka boleh lihat menu, harga dan terus hubungi anda.</p>
      <p style="color:#6b7280;font-size:14px">{TRIAL_DAYS} hari bermula pada hari anda terbitkan laman web.
      Selepas itu, teruskan dengan pelan Starter hanya RM5/bulan supaya laman web anda kekal live.
      Tawaran ini sah selama {OFFER_VALID_DAYS} hari.</p>
      <p>Ada soalan? Balas sahaja emel ini.</p>
      <p>Salam,<br>Pasukan BinaApp</p>
    </div>
  </div>
</body></html>"""
    text = (
        f"{hello_text}\n\n"
        "Terima kasih kerana mendaftar dengan BinaApp. Sebagai hadiah, laman web anda boleh live "
        f"di alamat sendiri (contoh: kedaianda.binaapp.my) selama {TRIAL_DAYS} hari, percuma.\n\n"
        f"{step_text}\n{action}: {link}\n\n"
        "Kongsikan pautan laman web anda kepada pelanggan di WhatsApp, Facebook dan TikTok.\n\n"
        f"{TRIAL_DAYS} hari bermula pada hari anda terbitkan laman web. Selepas itu, teruskan dengan "
        f"pelan Starter hanya RM5/bulan. Tawaran ini sah selama {OFFER_VALID_DAYS} hari.\n\n"
        "Ada soalan? Balas sahaja emel ini.\n\nSalam,\nPasukan BinaApp\n"
    )
    return subject, html, text
