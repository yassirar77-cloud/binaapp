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
from app.core.http_pool import pooled_client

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


#: A second email ("we fixed it") goes only to someone whose offer is still
#: unused, and not within this many days of the last email to them.
FOLLOW_UP_GAP_DAYS = 2


def follow_up_allowed(row: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> bool:
    """True when the "we fixed it" email may go to this trial's owner: the
    offer is open and unused (a lapsed one is renewed by the send), and
    they were not emailed in the last FOLLOW_UP_GAP_DAYS. Someone whose
    trial is running or over is left alone."""
    now = now or _now()
    if trial_state(row, now) not in ("offered", "lapsed"):
        return False
    emailed_at = _parse((row or {}).get("emailed_at"))
    return emailed_at is None or now - emailed_at >= timedelta(days=FOLLOW_UP_GAP_DAYS)


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

async def get_publish_trial(user_id: str) -> Optional[Dict[str, Any]]:
    """The user's trial row, or None (also on error — fail closed)."""
    try:
        async with pooled_client() as client:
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


async def renew_publish_trial_offer(user_id: str) -> Optional[Dict[str, Any]]:
    """Give an unused offer a fresh OFFER_VALID_DAYS from now, so the date in
    a follow-up email is a real one. A trial that has started is not
    touched. Returns the row as it now stands."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.patch(
            _TABLE_URL,
            headers={**_headers(), "Prefer": "return=minimal"},
            params={"user_id": f"eq.{user_id}", "started_at": "is.null"},
            json={"offer_expires_at": _iso(_now() + timedelta(days=OFFER_VALID_DAYS))},
        )
    if resp.status_code not in (200, 204):
        raise RuntimeError(f"renew failed: {resp.status_code} {resp.text[:200]}")
    return await get_publish_trial(user_id)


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


# ---------------------------------------------------------------------------
# Follow-up ("we fixed it")
# ---------------------------------------------------------------------------

def build_fixed_email(
    name: Optional[str], has_draft: bool, trial_days: Optional[int] = None, offer_ends: Optional[datetime] = None
) -> Tuple[str, str, str]:
    """(subject, html, text) in Bahasa Malaysia, for someone who signed up,
    was offered the trial and built or published nothing.

    17-20 Dec 2026: seventeen people signed up and none started a build.
    The create page was seven sections long and its Generate button stayed
    grey, with no word of why, until two fields were filled; the offer
    email of 22 Dec sent them back to that same page. The page was
    rebuilt on 24 Dec. This says so, and that the offer still stands.

    It says only what is true of the product: no build time, and the
    number of free days and the last day of the offer are the row's own.
    """
    raw_first = (name or "").strip().split(" ")[0] if (name or "").strip() else ""
    first = escape(raw_first)
    hello = f"Hai {first}," if first else "Hai,"
    hello_text = f"Hai {raw_first}," if raw_first else "Hai,"
    days = int(trial_days or TRIAL_DAYS)
    if has_draft:
        link = f"{_site_url()}/my-projects"
        action = "Terbitkan laman web anda"
        step = "Draf laman web anda masih ada. Buka <b>Projek Saya</b> dan tekan <b>Terbitkan ke subdomain</b>."
        step_text = "Draf laman web anda masih ada. Buka Projek Saya dan tekan Terbitkan ke subdomain."
    else:
        link = f"{_site_url()}/create"
        action = "Bina laman web saya"
        step = ("Sekarang anda hanya isi tiga perkara: <b>nama kedai</b>, <b>cerita ringkas kedai</b> dan "
                "<b>nombor WhatsApp</b>. Kemudian tekan satu butang.")
        step_text = ("Sekarang anda hanya isi tiga perkara: nama kedai, cerita ringkas kedai dan "
                     "nombor WhatsApp. Kemudian tekan satu butang.")
    until = f" Tawaran ini sah hingga {_date_ms(offer_ends)}." if offer_ends else ""
    subject = "Maaf atas masalah teknikal. Kami sudah baiki, dan laman web percuma anda masih menunggu"
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#1f2937;line-height:1.6">
  <div style="max-width:560px;margin:0 auto;padding:24px 16px">
    <div style="background:#ea580c;color:#fff;padding:20px 24px;border-radius:12px 12px 0 0">
      <div style="font-size:20px;font-weight:bold">Kami sudah baiki. Jom cuba sekali lagi</div>
    </div>
    <div style="background:#fff;padding:24px;border-radius:0 0 12px 12px">
      <p>{hello}</p>
      <p>Terima kasih kerana mendaftar dengan BinaApp. Kami minta maaf: semasa anda mendaftar,
      halaman untuk membina laman web kami ada masalah teknikal dan sukar digunakan.</p>
      <p><b>Kami sudah baiki.</b> {step}</p>
      <p>Sebagai tanda maaf, akaun anda dibuka untuk <b>satu laman web percuma</b>: bina, kemudian
      terbitkan di alamat sendiri (contoh: <i>kedaianda.binaapp.my</i>) selama
      <b>{days} hari tanpa bayaran</b>.</p>
      <p style="text-align:center;margin:28px 0">
        <a href="{link}" style="background:#16a34a;color:#fff;text-decoration:none;padding:14px 28px;border-radius:8px;font-weight:bold;display:inline-block">{action}</a>
      </p>
      <p style="color:#6b7280;font-size:14px">{days} hari bermula pada hari anda terbitkan laman web.
      Selepas itu, teruskan dengan pelan Permulaan RM5/bulan jika mahu laman web anda kekal live.{until}</p>
      <p>Masih ada masalah? Balas sahaja emel ini dan beritahu kami.</p>
      <p>Salam,<br>Pasukan BinaApp</p>
    </div>
  </div>
</body></html>"""
    text = (
        f"{hello_text}\n\n"
        "Terima kasih kerana mendaftar dengan BinaApp. Kami minta maaf: semasa anda mendaftar, halaman "
        "untuk membina laman web kami ada masalah teknikal dan sukar digunakan.\n\n"
        f"Kami sudah baiki. {step_text}\n\n"
        "Sebagai tanda maaf, akaun anda dibuka untuk satu laman web percuma: bina, kemudian terbitkan "
        f"di alamat sendiri (contoh: kedaianda.binaapp.my) selama {days} hari tanpa bayaran.\n\n"
        f"{action}: {link}\n\n"
        f"{days} hari bermula pada hari anda terbitkan laman web. Selepas itu, teruskan dengan pelan "
        f"Permulaan RM5/bulan jika mahu laman web anda kekal live.{until}\n\n"
        "Masih ada masalah? Balas sahaja emel ini dan beritahu kami.\n\nSalam,\nPasukan BinaApp\n"
    )
    return subject, html, text


# ---------------------------------------------------------------------------
# Day-5 reminder ("your trial ends in 2 days")
# ---------------------------------------------------------------------------

#: Remind when this many days or fewer are left (day 5 of 7).
REMIND_WITHIN_DAYS = 2
_MYT = timezone(timedelta(hours=8))
_MONTHS_MS = ["Jan", "Feb", "Mac", "Apr", "Mei", "Jun", "Jul", "Ogo", "Sep", "Okt", "Nov", "Dis"]


def _reminder_dry_run() -> bool:
    """PUBLISH_TRIAL_REMINDER_DRY_RUN=true logs who would be emailed and sends
    nothing. Separate from SUBSCRIPTION_CRON_DRY_RUN on purpose: this email
    locks nothing, so it is live by default."""
    import os

    return os.getenv("PUBLISH_TRIAL_REMINDER_DRY_RUN", "false").strip().lower() in ("1", "true", "yes", "on")


def _date_ms(dt: datetime) -> str:
    local = dt.astimezone(_MYT)
    return f"{local.day} {_MONTHS_MS[local.month - 1]} {local.year}"


def build_trial_reminder_email(
    name: Optional[str], ends_at: datetime, site_url: Optional[str], now: Optional[datetime] = None
) -> Tuple[str, str, str]:
    """(subject, html, text) in Bahasa Malaysia."""
    now = now or _now()
    raw_first = (name or "").strip().split(" ")[0] if (name or "").strip() else ""
    hello = f"Hai {escape(raw_first)}," if raw_first else "Hai,"
    hello_text = f"Hai {raw_first}," if raw_first else "Hai,"
    secs = (ends_at - now).total_seconds()
    days = max(1, int(-(-secs // 86400)))  # whole days, rounded up
    when = "esok" if days == 1 else f"dalam {days} hari"
    end_date = _date_ms(ends_at)
    link = f"{_site_url()}/dashboard/billing"
    site_html = (
        f'<a href="{escape(site_url)}" style="color:#ea580c">{escape(site_url.replace("https://", ""))}</a>'
        if site_url else "Laman web anda"
    )
    site_text = site_url or "Laman web anda"

    subject = f"Percubaan percuma anda tamat {when} — kekalkan laman web anda live"
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#1f2937;line-height:1.6">
  <div style="max-width:560px;margin:0 auto;padding:24px 16px">
    <div style="background:#ea580c;color:#fff;padding:20px 24px;border-radius:12px 12px 0 0">
      <div style="font-size:20px;font-weight:bold">Percubaan percuma tamat {when}</div>
    </div>
    <div style="background:#fff;padding:24px;border-radius:0 0 12px 12px">
      <p>{hello}</p>
      <p>{site_html} sedang live dan pelanggan anda boleh melihatnya. Percubaan percuma {TRIAL_DAYS} hari
      anda tamat pada <b>{end_date}</b>.</p>
      <p>Selepas tarikh itu, pelanggan yang buka pautan anda tidak akan nampak laman web anda lagi.
      Teruskan dengan pelan <b>Starter — hanya RM5/bulan</b> supaya laman web anda kekal live
      dan pautan yang anda sudah kongsi terus berfungsi.</p>
      <p style="text-align:center;margin:28px 0">
        <a href="{link}" style="background:#16a34a;color:#fff;text-decoration:none;padding:14px 28px;border-radius:8px;font-weight:bold;display:inline-block">Kekalkan laman web saya — RM5</a>
      </p>
      <p style="color:#6b7280;font-size:14px">Laman web dan draf anda tidak dipadam. Anda boleh naik taraf bila-bila masa
      untuk menghidupkannya semula.</p>
      <p>Ada soalan? Balas sahaja emel ini.</p>
      <p>Salam,<br>Pasukan BinaApp</p>
    </div>
  </div>
</body></html>"""
    text = (
        f"{hello_text}\n\n"
        f"{site_text} sedang live. Percubaan percuma {TRIAL_DAYS} hari anda tamat pada {end_date}.\n\n"
        "Selepas tarikh itu, pelanggan yang buka pautan anda tidak akan nampak laman web anda lagi. "
        "Teruskan dengan pelan Starter, hanya RM5/bulan, supaya laman web anda kekal live.\n\n"
        f"Kekalkan laman web saya: {link}\n\n"
        "Laman web dan draf anda tidak dipadam. Anda boleh naik taraf bila-bila masa.\n\n"
        "Ada soalan? Balas sahaja emel ini.\n\nSalam,\nPasukan BinaApp\n"
    )
    return subject, html, text


async def _trials_ending_soon(client: httpx.AsyncClient, now: datetime) -> list:
    resp = await client.get(
        _TABLE_URL,
        headers=_headers(),
        params={
            "select": "*",
            "started_at": "not.is.null",
            "reminder_sent_at": "is.null",
            "and": f"(ends_at.gt.{_iso(now)},ends_at.lte.{_iso(now + timedelta(days=REMIND_WITHIN_DAYS))})",
        },
    )
    if resp.status_code != 200:
        raise RuntimeError(f"trial query failed: {resp.status_code} {resp.text[:200]}")
    return resp.json()


async def _live_site_url(client: httpx.AsyncClient, user_id: str) -> Optional[str]:
    url = f"{settings.SUPABASE_URL}/rest/v1/websites"
    base = {"user_id": f"eq.{user_id}", "status": "eq.published", "order": "updated_at.desc.nullslast", "limit": "1"}
    for select in ("subdomain,site_domain", "subdomain"):  # site_domain needs migration 061
        resp = await client.get(url, headers=_headers(), params={**base, "select": select})
        if resp.status_code == 200:
            rows = resp.json()
            if not rows or not rows[0].get("subdomain"):
                return None
            domain = (rows[0].get("site_domain") or "binaapp.my").strip().lstrip(".")
            return f"https://{rows[0]['subdomain']}.{domain}"
    return None


async def send_trial_ending_reminders(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Email every running trial with REMIND_WITHIN_DAYS or fewer left, once.
    Run daily from the subscription cron. Users who have since taken a paid
    plan are skipped (and marked, so they are not looked at again)."""
    from app.services.email_service import email_service
    from app.services.plan_features import has_paid_publish_plan

    now = now or _now()
    dry_run = _reminder_dry_run()
    results: Dict[str, Any] = {"found": 0, "sent": 0, "skipped_paid": 0, "no_email": 0, "failed": 0, "dry_run": dry_run}

    async with httpx.AsyncClient(timeout=20.0) as client:
        trials = await _trials_ending_soon(client, now)
        results["found"] = len(trials)
        for row in trials:
            uid = row["user_id"]
            try:
                if await has_paid_publish_plan(uid):
                    results["skipped_paid"] += 1
                    if not dry_run:
                        await _mark_reminded(client, uid, now)
                    continue
                auth = await client.get(f"{settings.SUPABASE_URL}/auth/v1/admin/users/{uid}", headers=_headers())
                email = auth.json().get("email") if auth.status_code == 200 else None
                if not email:
                    results["no_email"] += 1
                    continue
                prof = await client.get(
                    f"{settings.SUPABASE_URL}/rest/v1/profiles",
                    headers=_headers(),
                    params={"id": f"eq.{uid}", "select": "full_name", "limit": "1"},
                )
                rows = prof.json() if prof.status_code == 200 else []
                name = rows[0].get("full_name") if rows else None
                subject, html, text = build_trial_reminder_email(
                    name, _parse(row["ends_at"]), await _live_site_url(client, uid), now
                )
                if dry_run:
                    logger.info(f"[publish_trial] [DRY-RUN] would remind {uid}: {subject}")
                    results["sent"] += 1
                    continue
                if await email_service._send_email(
                    to_email=email, subject=subject, html_content=html, text_content=text,
                    reply_to=email_service.support_email,
                ):
                    await _mark_reminded(client, uid, now)
                    results["sent"] += 1
                else:
                    results["failed"] += 1
            except Exception as e:
                logger.error(f"[publish_trial] reminder failed for {uid}: {e}")
                results["failed"] += 1

    logger.info(f"[publish_trial] trial-ending reminders: {results}")
    return results


async def _mark_reminded(client: httpx.AsyncClient, user_id: str, now: datetime) -> None:
    await client.patch(
        _TABLE_URL,
        headers={**_headers(), "Prefer": "return=minimal"},
        params={"user_id": f"eq.{user_id}"},
        json={"reminder_sent_at": _iso(now)},
    )
