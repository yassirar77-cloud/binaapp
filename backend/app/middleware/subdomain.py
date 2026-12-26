"""
Subdomain Middleware - Routes requests to user websites based on subdomain
Handles: sitename.binaapp.my -> serves user's published website

Includes subscription lock check - locked websites show "Website Tidak Aktif" page

CRITICAL: This middleware has an outermost try/except so that ANY unhandled
exception falls through to call_next() instead of killing the ASGI connection
(which causes Render to return 502 Bad Gateway).
"""

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
import asyncio
import contextvars
import hashlib
import html as html_lib
import httpx
from loguru import logger
import re
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.core.config import settings
from app.services.delivery_markers import has_delivery_markers
from app.services.plan_features import can_publish_subdomain, can_use_delivery, site_keeps_delivery
from app.services.site_domains import (
    default_site_domain,
    resolve_site_domain,
    site_url,
    split_host,
)

# The apex domain the site being served lives on (binaapp.my or mysyg.com),
# set once per request after the website lookup. Every URL this module builds
# for the page (QR, og:image, sitemap, canonical) reads it through
# _build_published_url, so none of them need the domain threaded through.
_current_site_domain: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "binaapp_site_domain", default=None
)
from app.utils.html_inject import insert_before_body


# Load locked page template once at startup
_LOCKED_PAGE_TEMPLATE = None
_UPGRADE_PAGE_TEMPLATE = None


# =============================================================================
# In-process TTL cache for the subdomain serving path (perf audit follow-up).
#
# SCOPE — deliberately narrow: only two things are cached, both immutable-ish
# within a minute:
#   1. the subdomain -> (website_id, user_id) DB lookup
#   2. the raw published HTML fetched from Supabase Storage (pre-injection)
#
# The SUBSCRIPTION LOCK check and the PLAN (can_publish_subdomain) check are
# NOT cached — they run on every request. Lock state is a billing-integrity
# feature: a locked/expired site must never keep serving because of a cache.
#
# Only positive results are cached (never "not found"), so a just-published
# site becomes visible immediately. Staleness of served HTML is bounded at
# TTL (60s). Republishing invalidates it at once (invalidate_site_cache).
# =============================================================================
_SUBDOMAIN_CACHE_TTL_SECONDS = 60.0
_SUBDOMAIN_CACHE_MAX_ENTRIES = 512

# key: subdomain -> (stored_at_monotonic, value)
_website_lookup_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_storage_html_cache: Dict[str, Tuple[float, str]] = {}

# key: subdomain -> opaque version stamped at the last republish. Appended to
# the storage URL (?v=...) so the fetch after a publish is a NEW cache key for
# Supabase's storage CDN. The object itself is served with
# "cache-control: public, max-age=3600" and the Smart CDN takes up to a minute
# to notice an upsert — long enough that a merchant checking their site right
# after the hero video landed got the pre-video page even though both the
# DB row and the storage object already had the video (mibo, 12:44 vs 12:43).
_storage_versions: Dict[str, str] = {}


def _cache_get(cache: Dict[str, Tuple[float, Any]], key: str) -> Optional[Any]:
    entry = cache.get(key)
    if entry is None:
        return None
    stored_at, value = entry
    if (time.monotonic() - stored_at) >= _SUBDOMAIN_CACHE_TTL_SECONDS:
        cache.pop(key, None)
        return None
    return value


def _cache_set(cache: Dict[str, Tuple[float, Any]], key: str, value: Any) -> None:
    if len(cache) >= _SUBDOMAIN_CACHE_MAX_ENTRIES:
        # Evict expired entries first; if still full, drop the oldest.
        now = time.monotonic()
        for k in [k for k, (t, _) in cache.items() if now - t >= _SUBDOMAIN_CACHE_TTL_SECONDS]:
            cache.pop(k, None)
        while len(cache) >= _SUBDOMAIN_CACHE_MAX_ENTRIES:
            cache.pop(next(iter(cache)), None)
    cache[key] = (time.monotonic(), value)


def invalidate_site_cache(subdomain: str) -> None:
    """Forget the served copy of a site the moment it is republished.

    Called by storage_service after every successful upload/delete, so an
    edit (theme, contact, hero video, editor save) is visible on the very
    next request instead of up to 60s later. In-process only: on a single
    Render instance that is the whole cache; with several instances the TTL
    still bounds staleness on the others.
    """
    if not subdomain:
        return
    _storage_html_cache.pop(subdomain, None)
    _website_lookup_cache.pop(subdomain, None)
    _bump_storage_version(subdomain)


def _bump_storage_version(subdomain: str) -> None:
    """Give the subdomain's storage object a fresh CDN cache key."""
    if len(_storage_versions) >= _SUBDOMAIN_CACHE_MAX_ENTRIES:
        _storage_versions.pop(next(iter(_storage_versions)), None)
    _storage_versions.pop(subdomain, None)  # re-insert so it is the newest
    _storage_versions[subdomain] = str(time.time_ns())


def storage_object_url(subdomain: str, path: str) -> str:
    """Public storage URL for `path`, versioned when the site was republished
    in this process so the CDN cannot hand back the pre-publish copy."""
    url = f"{settings.SUPABASE_URL}/storage/v1/object/public/{settings.STORAGE_BUCKET_NAME}/{path}"
    version = _storage_versions.get(subdomain)
    return f"{url}?v={version}" if version else url


def _page_etag(html_content: str) -> str:
    return '"' + hashlib.sha1(html_content.encode("utf-8")).hexdigest()[:20] + '"'


NOINDEX_HEADER = "noindex, nofollow"
_NOINDEX_META = '<meta name="robots" content="noindex,nofollow">'
_ROBOTS_META_RE = re.compile(r"""<meta\b[^>]*\bname\s*=\s*["']?robots["']?[^>]*>""", re.IGNORECASE)
_HEAD_OPEN_RE = re.compile(r"<head\b[^>]*>", re.IGNORECASE)


def _inject_noindex_meta(html_content: str) -> str:
    """Tell search engines to drop this page (websites.noindex, migration
    078). Any robots tag the page already has is replaced, so the page never
    says "index" and "noindex" at once. The site itself is untouched: the
    stored HTML is not changed and visitors see the same page."""
    html_content = _ROBOTS_META_RE.sub("", html_content)
    match = _HEAD_OPEN_RE.search(html_content)
    if match:
        return html_content[:match.end()] + _NOINDEX_META + html_content[match.end():]
    return _NOINDEX_META + html_content


def _page_response(
    html_content: str, request: Optional[Request], website_id: Optional[str], noindex: bool = False
) -> Response:
    """The site's HTML with freshness headers that let edits show at once.

    Merchant sites are served ``Cache-Control: no-cache`` + ``ETag``: the
    browser keeps a copy but revalidates on every load, and gets a cheap 304
    while the page is unchanged. The old ``max-age=300`` meant a visitor —
    typically the merchant, checking their own site seconds after publishing
    — kept seeing the pre-edit page for up to five minutes. Legacy sites
    without a row keep the long max-age; nothing edits them.
    """
    etag = _page_etag(html_content)
    headers = {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-cache" if website_id else "public, max-age=3600",
        "ETag": etag,
    }
    if noindex:
        # Sent on the 304 too: a crawler that revalidates must still be told.
        headers["X-Robots-Tag"] = NOINDEX_HEADER
    if request is not None:
        # The app's Export/Copy buttons fetch the page AS SERVED from here —
        # the one copy that carries every serve-time change — and a
        # cross-origin fetch from the app needs this header to read the
        # body. Only the app's own origins, only for this public GET; a
        # merchant site is public already, so nothing new is exposed.
        origin = request.headers.get("origin") or ""
        if origin and origin in settings.CORS_ORIGINS:
            headers["Access-Control-Allow-Origin"] = origin
            headers["Vary"] = "Origin"
        inm = request.headers.get("if-none-match") or ""
        # Weak comparison (RFC 7232 §3.2): the CDN/proxy in front gzips the
        # body and downgrades our strong ETag to W/"…", and browsers echo
        # that weak form back. Strip the marker on both sides.
        if inm and _weak_etag(etag) in [_weak_etag(t) for t in inm.split(",")]:
            return Response(status_code=304, headers=headers)
    return HTMLResponse(content=html_content, status_code=200, headers=headers)


def _weak_etag(value: str) -> str:
    value = value.strip()
    return value[2:] if value.startswith("W/") else value


def _get_locked_page_html() -> str:
    """Load the locked page template"""
    global _LOCKED_PAGE_TEMPLATE
    if _LOCKED_PAGE_TEMPLATE is None:
        template_path = Path(__file__).parent.parent / "templates" / "website_locked.html"
        try:
            _LOCKED_PAGE_TEMPLATE = template_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.error(f"Failed to load locked page template: {e}")
            # Fallback minimal HTML
            _LOCKED_PAGE_TEMPLATE = """
<!DOCTYPE html>
<html lang="ms">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Website Tidak Aktif</title>
    <style>
        body { font-family: sans-serif; display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; background: #f5f5f5; }
        .container { text-align: center; padding: 40px; background: white; border-radius: 16px; box-shadow: 0 2px 10px rgba(0,0,0,0.1); }
        h1 { color: #333; }
        p { color: #666; }
        a { color: #3b82f6; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Website Tidak Aktif</h1>
        <p>Pemilik website sedang membuat kemas kini langganan.</p>
        <p><a href="https://binaapp.my/login">Log masuk untuk aktifkan</a></p>
    </div>
</body>
</html>
"""
    return _LOCKED_PAGE_TEMPLATE


def _get_upgrade_required_html() -> str:
    """Load the free-tier upgrade-required template."""
    global _UPGRADE_PAGE_TEMPLATE
    if _UPGRADE_PAGE_TEMPLATE is None:
        template_path = Path(__file__).parent.parent / "templates" / "website_upgrade_required.html"
        try:
            _UPGRADE_PAGE_TEMPLATE = template_path.read_text(encoding="utf-8")
        except Exception as e:
            logger.error(f"Failed to load upgrade-required template: {e}")
            _UPGRADE_PAGE_TEMPLATE = (
                "<!DOCTYPE html><html><head><title>Upgrade Required</title></head>"
                "<body style='font-family:sans-serif;text-align:center;padding:50px;'>"
                "<h1>Upgrade Required</h1>"
                "<p>The owner needs to upgrade to publish this site.</p>"
                "<a href='https://binaapp.my/dashboard/billing'>Upgrade</a>"
                "</body></html>"
            )
    return _UPGRADE_PAGE_TEMPLATE


def _get_not_found_html(subdomain: str, domain: Optional[str] = None) -> str:
    """Return a friendly 404 page for missing websites.

    The name comes from the visitor's URL or Host header, so it is escaped.
    """
    host = html_lib.escape(f"{subdomain}.{domain or default_site_domain()}")
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Website Not Found - BinaApp</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
               display: flex; align-items: center; justify-content: center;
               min-height: 100vh; margin: 0;
               background: linear-gradient(135deg, #1a1a2e, #16213e); color: white; }}
        .container {{ text-align: center; padding: 40px; }}
        h1 {{ font-size: 2rem; margin-bottom: 16px; }}
        p {{ color: #94a3b8; margin: 8px 0; }}
        .subdomain {{ color: #60a5fa; font-weight: 600; }}
        a {{ display: inline-block; margin-top: 24px; background: #2563eb;
             color: white; padding: 12px 32px; border-radius: 8px;
             text-decoration: none; font-weight: 600; }}
        a:hover {{ background: #1d4ed8; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>Website Not Found</h1>
        <p>The website <span class="subdomain">{host}</span> doesn't exist yet.</p>
        <p>It may have been removed or the URL is incorrect.</p>
        <a href="https://binaapp.my">Create Your Own Website</a>
    </div>
</body>
</html>"""


def _get_error_html() -> str:
    """Return a generic error page (no internal details exposed)"""
    return """<!DOCTYPE html>
<html>
<head><title>Error</title>
<style>
    body { font-family: sans-serif; text-align: center; padding: 50px; }
    h1 { color: #333; }
    p { color: #666; }
    a { color: #3b82f6; }
</style>
</head>
<body>
    <h1>Something went wrong</h1>
    <p>We couldn't load this website. Please try again later.</p>
    <a href="https://binaapp.my">Go to BinaApp</a>
</body>
</html>"""


# Reserved subdomains that should not be treated as user websites
RESERVED_SUBDOMAINS = frozenset([
    "www", "api", "app", "admin", "mail", "ftp", "staging", "dev", "binaapp",
    "aisha",    # aisha.binaapp.my is the Aisha Voice Order app (another server), never a merchant's site
])


def get_subdomain_and_domain(request: Request) -> Optional[Tuple[str, str]]:
    """``(subdomain, domain)`` for a request on any site domain
    (binaapp.my, mysyg.com, ...), or None if not a site request."""
    try:
        parts = split_host(request.headers.get("host", ""))
        if parts and parts[0] not in RESERVED_SUBDOMAINS:
            return parts
    except Exception as e:
        logger.error(f"Error extracting subdomain: {e}")
    return None


async def get_subdomain(request: Request) -> Optional[str]:
    """Extract subdomain from request host, or None if not a subdomain request."""
    parts = get_subdomain_and_domain(request)
    return parts[0] if parts else None


#: Optional websites columns, newest first, with the migration that adds
#: each. The lookup asks for all of them and drops one at a time when the
#: database says it does not exist yet, so the code can ship before (or
#: without) the migration and a site is never unservable because of it.
_OPTIONAL_SITE_COLUMNS = (("noindex", "078"), ("site_domain", "061"))


async def _lookup_website_row(supabase, subdomain: str) -> list:
    """websites row for ``subdomain`` incl. site_domain and noindex; retries
    without a column when its migration (061, 078) has not been applied."""
    optional = [name for name, _ in _OPTIONAL_SITE_COLUMNS]
    while True:
        try:
            res = await run_in_threadpool(
                supabase.table("websites")
                .select(", ".join(["id", "user_id", "name"] + [c for c in ("site_domain", "noindex") if c in optional]))
                .eq("subdomain", subdomain)
                .limit(1)
                .execute
            )
            return res.data or []
        except Exception as e:
            missing = next((name for name in optional if name in str(e)), None)
            if missing is None:
                raise
            migration = dict(_OPTIONAL_SITE_COLUMNS)[missing]
            logger.warning(f"[Subdomain] {missing} column missing (apply migration {migration}): {e}")
            optional.remove(missing)


def _get_supabase_client():
    """
    Get Supabase client, returning None on failure instead of crashing.
    This allows the middleware to fall back to httpx-based storage fetch.
    """
    try:
        from app.core.database import get_supabase
        return get_supabase()
    except Exception as e:
        logger.warning(f"Could not get Supabase client: {e}")
        return None


async def _always_true() -> bool:
    """Stand-in for the plan gate when there is no owner to gate on."""
    return True


async def _check_website_lock(website_id: str, owner_id: Optional[str] = None) -> bool:
    """Check if a website is locked due to subscription. Fails open (returns False)."""
    try:
        from app.services.website_lock_checker import is_website_locked
        return await is_website_locked(website_id, owner_id=owner_id)
    except Exception as e:
        logger.error(f"Error checking website lock status: {e}")
        return False


async def _fetch_html_from_storage(subdomain: str) -> Optional[str]:
    """
    Fetch website HTML from Supabase Storage via public URL.
    Tries the subdomain path first, then legacy demo-user path.
    Returns HTML string or None if not found.
    """
    # Serve from the in-process cache when fresh (positive results only)
    cached_html = _cache_get(_storage_html_cache, subdomain)
    if cached_html is not None:
        return cached_html

    if not settings.SUPABASE_URL:
        logger.error("SUPABASE_URL not configured - cannot fetch website from storage")
        return None

    # Try subdomain path first (new structure). Versioned after a republish
    # so the storage CDN's hour-long copy of the old page is never served.
    storage_url = storage_object_url(subdomain, f"{subdomain}/index.html")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(storage_url)

            if response.status_code == 200:
                logger.info(f"Fetched HTML from storage: {subdomain}/index.html")
                _cache_set(_storage_html_cache, subdomain, response.text)
                return response.text

            # Try legacy path (demo-user/{subdomain}/index.html)
            legacy_url = storage_object_url(subdomain, f"demo-user/{subdomain}/index.html")
            response = await client.get(legacy_url)

            if response.status_code == 200:
                logger.info(f"Fetched HTML from legacy storage: demo-user/{subdomain}/index.html")
                _cache_set(_storage_html_cache, subdomain, response.text)
                return response.text

    except Exception as e:
        logger.error(f"Error fetching HTML from storage for {subdomain}: {e}")

    return None


def _build_published_url(subdomain: str) -> str:
    """The site's real published URL — what the QR code must encode.

    Uses the subdomain host on the site's chosen domain (binaapp.my or
    mysyg.com — see _current_site_domain). Never the generation-time
    preview URL (preview.binaapp.my) that gets baked into stored HTML.
    """
    return site_url(subdomain, _current_site_domain.get())


# Paths a crawler asks for before it asks for anything else. Served from the
# page we already have rather than 404'd into the SPA.
SEO_FILE_PATHS = ("/robots.txt", "/sitemap.xml")

# The Open Graph image for the site, rendered offline from the merchant's own
# name/palette/description (services/share_card.py). Public by design: the
# WhatsApp/Facebook/Telegram crawlers that unfurl a shared link fetch it
# anonymously, so it must live on the subdomain host, not behind auth.
SHARE_CARD_PATH = "/share-card.png"

# key: subdomain -> (stored_at_monotonic, png_bytes). Same TTL discipline as
# the HTML cache above; the card only changes when the page's palette or
# name does, so 60s staleness is invisible.
_share_card_cache: Dict[str, Tuple[float, bytes]] = {}


def _share_card_response(subdomain: str, business_name: str, html: str):
    """The site's og:image as a PNG response, or a plain 404.

    Every input comes from data already fetched on this request path — no
    extra DB or storage round trip. A render failure (Pillow missing) is a
    404: crawlers treat that as "no preview image", which is exactly the
    pre-feature behaviour.
    """
    png = _cache_get(_share_card_cache, subdomain)
    if png is None:
        try:
            from app.services.promo_kit import extract_tagline
            from app.services.share_card import render_share_card
            from app.services.theme_patcher import detect_palette

            png = render_share_card(
                business_name or subdomain.replace("-", " ").title(),
                _build_published_url(subdomain),
                detect_palette(html),
                extract_tagline(html),
            )
        except Exception as exc:
            logger.error(f"[Subdomain] Share card render failed for {subdomain}: {exc}")
            png = b""
        if png:
            _cache_set(_share_card_cache, subdomain, png)

    if not png:
        return Response(status_code=404)
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


# Live "Buka sekarang / Tutup" badge. The generated page already carries the
# merchant's hours as schema.org openingHoursSpecification JSON-LD (see
# services/seo_metadata.py) — this script reads THAT, so the badge can never
# disagree with the hours printed on the page. Everything runs client-side in
# Asia/Kuala_Lumpur time; any parse failure bails silently and no badge
# appears, which is exactly the pre-feature behaviour.
#
# Positioning: bottom-LEFT. Bottom-right belongs to the chat widget and the
# injected "Pesan Delivery" button; the layout safety guard pins floating
# WhatsApp buttons bottom-right too. Left is the free corner.
_OPEN_BADGE_SCRIPT = '''
<!-- BinaApp Open Badge -->
<script>
(function(){
  function specs(){
    var out = [];
    var blocks = document.querySelectorAll('script[type="application/ld+json"]');
    for (var i = 0; i < blocks.length; i++) {
      var data;
      try { data = JSON.parse(blocks[i].textContent); } catch (e) { continue; }
      var nodes = [].concat(data && data['@graph'] ? data['@graph'] : data);
      for (var j = 0; j < nodes.length; j++) {
        var spec = nodes[j] && nodes[j].openingHoursSpecification;
        if (spec) out = out.concat(spec);
      }
    }
    return out;
  }
  function minutes(t){
    var m = /^(\\d{1,2}):(\\d{2})/.exec(String(t || ''));
    return m ? (+m[1]) * 60 + (+m[2]) : null;
  }
  function daysOf(entry){
    var raw = [].concat(entry && entry.dayOfWeek || []);
    var names = ['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];
    var out = [];
    for (var i = 0; i < raw.length; i++) {
      for (var d = 0; d < 7; d++) {
        if (String(raw[i]).indexOf(names[d]) !== -1) out.push(d);
      }
    }
    return out;
  }
  function run(){
    if (document.getElementById('binaapp-open-badge')) return;
    var all = specs();
    if (!all.length) return;

    var parts = new Intl.DateTimeFormat('en-US', {
      timeZone: 'Asia/Kuala_Lumpur', weekday: 'short',
      hour: '2-digit', minute: '2-digit', hour12: false
    }).formatToParts(new Date());
    var get = function(type){
      for (var i = 0; i < parts.length; i++) if (parts[i].type === type) return parts[i].value;
      return '';
    };
    var dayIndex = {Sun:0,Mon:1,Tue:2,Wed:3,Thu:4,Fri:5,Sat:6}[get('weekday')];
    var now = (+get('hour') % 24) * 60 + (+get('minute'));
    if (dayIndex === undefined || isNaN(now)) return;

    var open = false, closesAt = null, always = false;
    for (var i = 0; i < all.length; i++) {
      var opens = minutes(all[i].opens), closes = minutes(all[i].closes);
      if (opens === null || closes === null) continue;
      var days = daysOf(all[i]);
      var today = days.indexOf(dayIndex) !== -1;
      var yesterday = days.indexOf((dayIndex + 6) % 7) !== -1;
      // Always-open encoding (Mo-Su 00:00-23:59 / 00:00-00:00): the badge
      // says "Buka 24 jam", never "tutup 23:59".
      var allDay = opens === 0 && (closes >= 23 * 60 + 59 || closes === 0);
      if (today && allDay) { open = true; closesAt = null; always = true; }
      if (allDay) continue;
      if (today && closes > opens && now >= opens && now < closes) { open = true; closesAt = all[i].closes; }
      if (today && closes <= opens && now >= opens) { open = true; closesAt = all[i].closes; }
      if (yesterday && closes <= opens && now < closes) { open = true; closesAt = all[i].closes; }
    }

    var nextOpens = null, nextDay = null;
    if (!open) {
      outer:
      for (var ahead = 0; ahead < 7 && nextOpens === null; ahead++) {
        var day = (dayIndex + ahead) % 7;
        var best = null;
        for (var k = 0; k < all.length; k++) {
          var o = minutes(all[k].opens);
          if (o === null || daysOf(all[k]).indexOf(day) === -1) continue;
          if (ahead === 0 && o <= now) continue;
          if (best === null || o < best) { best = o; nextOpens = all[k].opens; nextDay = ahead; }
        }
        if (nextOpens !== null) break outer;
      }
    }

    // Open around the clock and the page says so in its own words: a
    // floating badge that never changes only repeats it, on top of content.
    if (open && always) {
      var said = '';
      try { said = (document.body.innerText || document.body.textContent || ''); } catch (e) {}
      if (/24\\s*(?:jam|hours|hrs?)\\b/i.test(said)) return;
    }

    var lang = (document.documentElement.lang || 'ms').toLowerCase();
    var ms = lang.indexOf('en') !== 0;
    var label, dotColor;
    if (open && always) {
      dotColor = '#22C55E';
      label = ms ? 'Buka 24 jam' : 'Open 24 hours';
    } else if (open) {
      dotColor = '#22C55E';
      label = (ms ? 'Buka sekarang' : 'Open now') +
        (closesAt ? ' · ' + (ms ? 'tutup ' : 'closes ') + closesAt : '');
    } else {
      dotColor = '#F87171';
      label = (ms ? 'Tutup' : 'Closed');
      if (nextOpens !== null) {
        var when = nextDay === 0 ? nextOpens
          : (nextDay === 1 ? (ms ? 'esok ' : 'tomorrow ') + nextOpens : nextOpens);
        label += ' · ' + (ms ? 'buka ' : 'opens ') + when;
      }
    }

    var badge = document.createElement('div');
    badge.id = 'binaapp-open-badge';
    badge.setAttribute('role', 'status');
    badge.style.cssText = 'position:fixed;bottom:24px;left:24px;z-index:999998;' +
      'display:inline-flex;align-items:center;gap:8px;padding:10px 16px;' +
      'background:rgba(17,24,39,.92);color:#fff;border-radius:999px;' +
      'font-family:system-ui,-apple-system,sans-serif;font-size:13px;font-weight:600;' +
      'box-shadow:0 4px 12px rgba(0,0,0,.25);pointer-events:none;';
    var dot = document.createElement('span');
    dot.style.cssText = 'width:8px;height:8px;border-radius:50%;background:' + dotColor + ';';
    badge.appendChild(dot);
    badge.appendChild(document.createTextNode(label));
    document.body.appendChild(badge);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', run);
  } else {
    run();
  }
})();
</script>
'''


def _inject_open_badge(html_content: str) -> str:
    """The live open/closed badge, only when the page carries hours data.

    Gated on the JSON-LD marker so pages without structured hours pay
    nothing. Idempotent both server-side (marker check) and client-side
    (element id check).
    """
    if "openingHoursSpecification" not in html_content:
        return html_content
    if "BinaApp Open Badge" in html_content:
        return html_content
    if "</body>" in html_content:
        return insert_before_body(html_content, _OPEN_BADGE_SCRIPT)
    return html_content + _OPEN_BADGE_SCRIPT


_SHARE_CARD_META_MARKER = "<!-- BinaApp Share Card Meta -->"


def _inject_social_meta(html_content: str, subdomain: str) -> str:
    """Point og:image / twitter:image at the served share card.

    Only when the page does not already carry an og:image of its own — a
    generation-time hero image is the merchant's real photo and must win.
    Idempotent: any previously-injected block is stripped first, so a cached
    page re-served through here never stacks meta tags.
    """
    if not subdomain or "</head>" not in html_content:
        return html_content

    html_content = re.sub(
        rf"{re.escape(_SHARE_CARD_META_MARKER)}.*?{re.escape(_SHARE_CARD_META_MARKER)}\n?",
        "",
        html_content,
        flags=re.DOTALL,
    )

    if re.search(r"""<meta\s[^>]*property\s*=\s*["']og:image["']""", html_content):
        return html_content

    card_url = f"{_build_published_url(subdomain)}{SHARE_CARD_PATH}"
    block = (
        f"{_SHARE_CARD_META_MARKER}\n"
        f'<meta property="og:image" content="{card_url}">\n'
        f'<meta property="og:image:width" content="1200">\n'
        f'<meta property="og:image:height" content="630">\n'
        f'<meta name="twitter:card" content="summary_large_image">\n'
        f'<meta name="twitter:image" content="{card_url}">\n'
        f"{_SHARE_CARD_META_MARKER}\n"
    )
    return html_content.replace("</head>", block + "</head>", 1)


def _seo_file_response(path: str, subdomain: str, html: str = "", indexable: bool = True, noindex: bool = False):
    """robots.txt / sitemap.xml for a subdomain. See services/site_seo_files.py.

    `indexable=False` (locked site, plan downgrade) emits a full disallow and
    an empty sitemap so a temporary error page can never get indexed.

    `noindex=True` (websites.noindex) is different: the page is still served
    and carries its own "noindex", which a crawler only obeys if it is
    allowed to fetch the page. So robots.txt keeps crawling open, advertises
    no sitemap, and the sitemap lists nothing.
    """
    from app.services.site_seo_files import build_robots_txt, build_sitemap_xml

    site_url = _build_published_url(subdomain)
    headers = {"Cache-Control": "public, max-age=3600"}
    if noindex:
        headers["X-Robots-Tag"] = NOINDEX_HEADER

    if path == "/robots.txt":
        return PlainTextResponse(
            content=build_robots_txt("" if noindex else site_url, allow_indexing=indexable),
            headers=headers,
        )

    if indexable and not noindex:
        body = build_sitemap_xml(site_url, html)
    else:
        # A locked/downgraded site advertises nothing at all.
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n</urlset>\n'
        )
    return Response(content=body, media_type="application/xml", headers=headers)


def _inject_qr_block(html_content: str, subdomain: str, language: str = "ms") -> str:
    """
    Replace the generation-baked "Scan to Visit" QR block with a corrected one.

    Fixes five defects in the baked block (see design-defects goal, P0 #2):
      1. It sat as an orphan strip AFTER </footer> → move it INSIDE the footer.
      2. It was left-aligned (Tailwind preflight sets img{display:block}, so a
         wrapper text-align:center did nothing) → center via the <img> itself
         with margin:0 auto;display:block.
      3. It was in English → localise to the site language.
      4. It encoded preview.binaapp.my → encode the REAL published URL.
      5. It loaded the QR image from api.qrserver.com, putting a third party on
         the render path of every merchant's page (and handing that host every
         visitor's IP). The code is now rendered OFFLINE and inlined as a data
         URI — no external request, no dependency, and crisp when printed.

    Idempotent-ish: strips any prior baked QR block first, so re-serving a
    cached page never stacks two QR blocks.
    """
    if not subdomain:
        return html_content

    # Strip the generation-baked block (templates.inject_qr_code marker) and any
    # previously-injected block from this function.
    html_content = re.sub(
        r'<!-- QR Code Section -->\s*<div\b.*?</div>',
        '', html_content, flags=re.DOTALL
    )
    html_content = re.sub(
        r'<!-- BinaApp QR Block -->\s*<div\b.*?</div>',
        '', html_content, flags=re.DOTALL
    )

    published_url = _build_published_url(subdomain)
    from app.services.qr_service import qr_data_uri, remote_qr_url

    # Offline render first; the remote renderer stays only as a safety net so a
    # missing encoder degrades to the old behaviour instead of a broken image.
    qr_src = qr_data_uri(published_url, scale=6, border=2, dark="#111827")
    if not qr_src:
        qr_src = remote_qr_url(published_url, size=200)

    from app.services.qr_service import qr_label, qr_label_text
    label = qr_label("ms" if language == "ms" else "en")
    alt = qr_label_text("ms" if language == "ms" else "en")

    # color:inherit so the block adopts the (usually dark) footer's text colour
    # instead of a hardcoded near-black that would vanish on a dark background.
    qr_block = f'''
<!-- BinaApp QR Block -->
<div style="text-align:center;padding:32px 20px 8px;background:inherit;color:inherit;">
  <p style="font-size:1.1rem;font-weight:600;margin:0 auto 1rem;text-align:center;color:inherit;">{label}</p>
  <img src="{qr_src}" alt="{alt}" width="200" height="200"
       style="margin:0 auto;display:block;width:200px;height:200px;background:#fff;padding:8px;border-radius:12px;box-shadow:0 4px 12px rgba(0,0,0,0.15);">
</div>
'''

    # Inject INSIDE the footer (before its closing tag) so it never orphans
    # after </footer>. Fall back to before </body> when there's no footer.
    return insert_in_footer(html_content, qr_block)


def insert_in_footer(html_content: str, block: str) -> str:
    """Round 2 (§D13): put ``block`` INSIDE the footer's last container —
    the last child of the innermost wrapper that closes right before
    </footer> — so it sits above the footer's bottom border and inherits
    the footer background instead of rendering on a white strip after it.
    Falls back to just before </footer>, then before </body>."""
    low = html_content.lower()
    close = low.rfind("</footer>")
    if close == -1:
        if "</body>" in html_content:
            return insert_before_body(html_content, block)
        return html_content + block
    open_idx = low.rfind("<footer", 0, close)
    # The last </div> between the footer's open tag and its close tag closes
    # the footer's top-level container (nested containers close earlier).
    last_div = low.rfind("</div>", open_idx if open_idx != -1 else 0, close)
    at = last_div if last_div != -1 else close
    return html_content[:at] + block + html_content[at:]


# Inline script injected once per served page. Guards against a blank contact
# card: if the AI-emitted #binaapp-contact-slot never received a widget, drop a
# WhatsApp fallback CTA (using the first wa.me number found on the page) so we
# never lose the conversion surface — or hide the empty card as a last resort.
_CONTACT_SLOT_FALLBACK_SCRIPT = '''
<!-- BinaApp contact-slot fallback -->
<script>
(function(){
  function run(){
    var slot = document.getElementById('binaapp-contact-slot');
    if(!slot) return;
    // Static fallback content (data-binaapp-fallback) is emitted INSIDE the
    // slot by the generator so the page never shows a blank box, even with
    // JS disabled. It must not be mistaken for an injected widget: when a
    // real widget arrives alongside it, drop the fallback; when the slot
    // holds only fallback content, leave it — it is doing its job.
    var fallbacks = slot.querySelectorAll('[data-binaapp-fallback]');
    var realChildren = 0;
    for(var i = 0; i < slot.children.length; i++){
      if(!slot.children[i].hasAttribute('data-binaapp-fallback')) realChildren++;
    }
    if(realChildren > 0){
      for(var j = 0; j < fallbacks.length; j++){
        if(fallbacks[j].parentNode) fallbacks[j].parentNode.removeChild(fallbacks[j]);
      }
      return; // widget injected — fallback cleared
    }
    if(fallbacks.length) return; // static fallback is present and visible
    var waLink = document.querySelector('a[href*="wa.me/"]');
    if(waLink){
      var href = waLink.getAttribute('href');
      var cta = document.createElement('a');
      cta.href = href;
      cta.target = '_blank';
      cta.rel = 'noopener';
      cta.textContent = 'Hubungi Kami di WhatsApp';
      cta.style.cssText = 'display:inline-flex;align-items:center;justify-content:center;gap:8px;background:#25D366;color:#fff;padding:14px 28px;border-radius:999px;text-decoration:none;font-weight:600;font-size:1rem;box-shadow:0 4px 12px rgba(0,0,0,0.15);';
      slot.appendChild(cta);
    } else {
      // Hide the empty contact card — but NEVER a page-level container.
      // When the slot is a direct child of <body> (some generations emit it
      // top-level), slot.closest('[data-aos]') is null and parentElement is
      // <body>: hiding that blanked the ENTIRE page (the ertyu blank-white-
      // page bug). Structural containers are never a "card" — fall back to
      // hiding just the slot itself.
      var card = slot.closest('[data-aos]') || slot.parentElement;
      var isPageContainer = !card
        || card === document.body
        || card === document.documentElement
        || card.tagName === 'MAIN';
      (isPageContainer ? slot : card).style.display = 'none';
    }
  }
  if(document.readyState === 'loading'){
    document.addEventListener('DOMContentLoaded', function(){ setTimeout(run, 400); });
  } else {
    setTimeout(run, 400);
  }
})();
</script>
'''


_CHAT_ACCESS_FILE = Path(__file__).resolve().parents[2] / "static" / "widgets" / "chat-access.js"
_CHAT_ACCESS_TAG_RE = re.compile(r'<script id="binaapp-chat-access"[^>]*>.*?</script>\s*', re.DOTALL)
_chat_access_source: Optional[str] = None


def _chat_access_script() -> str:
    """The helper's source, read once and stripped of comments and indentation."""
    global _chat_access_source
    if _chat_access_source is None:
        raw = _CHAT_ACCESS_FILE.read_text(encoding="utf-8")
        raw = re.sub(r"/\*.*?\*/", "", raw, count=1, flags=re.DOTALL)
        lines = [line.strip() for line in raw.splitlines()]
        source = "\n".join(line for line in lines if line and not line.startswith("//"))
        if "</script" in source.lower():
            raise ValueError("chat access helper cannot be inlined")
        _chat_access_source = source
    return _chat_access_source


def _inject_chat_access(html_content: str) -> str:
    """Put the chat access helper first in a page that carries its own chat.

    Pages whose chat is the served widget do not need it (the widget does
    this itself). Idempotent: an earlier copy is replaced.
    """
    html_content = _CHAT_ACCESS_TAG_RE.sub("", html_content)
    if "/chat/conversations" not in html_content and "/chat/ws/" not in html_content:
        return html_content
    tag = (
        f'<script id="binaapp-chat-access" data-api="{settings.BACKEND_URL}">'
        f"{_chat_access_script()}</script>\n"
    )
    head = re.search(r"<head[^>]*>", html_content, flags=re.IGNORECASE)
    if head:
        return html_content[:head.end()] + tag + html_content[head.end():]
    first_script = re.search(r"<script\b", html_content, flags=re.IGNORECASE)
    if first_script:
        return html_content[:first_script.start()] + tag + html_content[first_script.start():]
    return tag + html_content


_THEME_COLOR_RE = re.compile(
    r"""<meta\b[^>]*\bname\s*=\s*["']theme-color["'][^>]*>""", re.IGNORECASE)
_HEX_CONTENT_RE = re.compile(r"""\bcontent\s*=\s*["'](#[0-9a-fA-F]{6})["']""", re.IGNORECASE)
#: The chat's header and button set white text and icons on its colour.
_CHAT_MIN_CONTRAST = 4.5


def _chat_colour_css(html_content: str) -> str:
    """The chat button in the site's own colour.

    The widget reads ``--binaapp-chat-primary`` and falls back to navy. A
    page that already sets it is left alone; otherwise the page's
    ``theme-color`` is used when white text is readable on it."""
    if "--binaapp-chat-primary" in html_content:
        return ""
    # The tag is read from the head only, wherever it sits there: a
    # published page's head carries its whole stylesheet before it.
    head_end = html_content.find("</head>")
    tag = _THEME_COLOR_RE.search(html_content[:head_end if head_end != -1 else 200000])
    if not tag:
        return ""
    found = _HEX_CONTENT_RE.search(tag.group(0))
    if not found:
        return ""
    colour = found.group(1)
    try:
        from app.services.theme_patcher import contrast_ratio
        if contrast_ratio("#FFFFFF", colour) < _CHAT_MIN_CONTRAST:
            return ""
    except Exception:
        return ""
    return f":root{{--binaapp-chat-primary:{colour}}}\n"


def _wants_delivery(html_content: str) -> bool:
    """True when the saved page says delivery was switched on for it."""
    return "delivery-widget.js" in html_content or has_delivery_markers(html_content)


def _inject_widgets(
    html_content: str, website_id: str, business_type: str = "food", language: str = "ms", subdomain: str = "",
    delivery_allowed: bool = True,
) -> str:
    """
    Remove old widget scripts and inject correct ones with the proper website_id.
    For delivery-enabled sites, injects a "Pesan Delivery" button that links to
    the new /order/identify flow (replaces the old delivery-widget.js popup).
    Always injects chat widget (available for ALL tiers).
    """
    # Detect if delivery was enabled BEFORE stripping widget scripts.
    # These markers come from inject_ordering_system / inject_delivery_section
    # and survive the script stripping below.
    # (The markers live in delivery_markers: the order-bar script's CSS
    # selector "#binaapp-delivery-btn" is not one of them.)
    # Also check for delivery-widget.js before we strip it
    # The button is for the plans sold with delivery (delivery_allowed, from
    # can_use_delivery): on any other plan the page is served without it.
    has_delivery = delivery_allowed and _wants_delivery(html_content)

    # Remove any existing widget scripts (they might have wrong website_id)
    html_content = re.sub(
        r'<script[^>]*delivery-widget\.js[^>]*>.*?</script>', '', html_content, flags=re.DOTALL
    )
    html_content = re.sub(
        r'<script[^>]*chat-widget\.js[^>]*>.*?</script>', '', html_content, flags=re.DOTALL
    )
    html_content = re.sub(
        r'<div[^>]*binaapp-widget-container[^>]*>.*?</div>', '', html_content, flags=re.DOTALL
    )
    html_content = re.sub(
        r'<script>window\.BINAAPP_WEBSITE_ID\s*=\s*["\'][^"\']*["\'];?</script>', '',
        html_content, flags=re.DOTALL
    )

    # Strip the inline old-flow delivery button baked into published HTML by
    # templates.py (id="binaapp-delivery-btn"). Without this, customers would
    # see both the old bottom-left button and the new bottom-right button.
    html_content = re.sub(
        r'<button[^>]*id=["\']binaapp-delivery-btn["\'][^>]*>.*?</button>',
        '', html_content, flags=re.DOTALL
    )

    # TODO(brand): Add brand_primary column to websites table for per-restaurant
    # button color. Until then, fall back to BinaApp orange.
    brand_color = "#E8501F"

    # Only inject the order button if delivery was enabled.
    # TODO(widget): Delete old delivery-widget.js after 30-day rollback window.
    #
    # Button links to the absolute www.{MAIN_DOMAIN} URL: the /order/* flow is a
    # Next.js app served from Vercel on the apex domain. Subdomain hosts (this
    # middleware) only serve stored restaurant HTML, so a relative /order/identify
    # link would be re-intercepted here and serve the homepage again — making the
    # button appear to "do nothing". The ?r=<subdomain> query param carries the
    # restaurant context across the domain hop.
    order_button_html = ""
    if has_delivery:
        order_target = f"https://www.{settings.MAIN_DOMAIN}/order/identify?r={subdomain}"
        order_button_html = f'''
<a href="{order_target}"
   class="binaapp-order-button"
   style="position:fixed;bottom:96px;right:24px;background:{brand_color};color:#fff;padding:14px 24px;border-radius:999px;text-decoration:none;font-family:system-ui,-apple-system,sans-serif;font-weight:500;font-size:14px;box-shadow:0 4px 12px rgba(0,0,0,0.15);z-index:999999;display:inline-flex;align-items:center;gap:8px;">
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
    <path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z"></path>
    <path d="M3 6h18"></path>
    <path d="M16 10a4 4 0 0 1-8 0"></path>
  </svg>
  Pesan Delivery
</a>'''

    # Dine-in: the QR toolkit's table posters open this page with ?meja=<n>
    # (qr_service.py). Carry the table into the order flow so the order is
    # placed as dine-in for that table: no address, no delivery fee. A
    # restaurant that prints table codes wants ordering even if it never
    # turned delivery on, so the button is created when it is not there.
    # The page is served from cache for every visitor, so this has to
    # happen in the browser; the value is validated here and again by the
    # order API (normalize_table_number).
    table_order_script = ""
    if subdomain:
        table_target = f"https://www.{settings.MAIN_DOMAIN}/order/identify?r={subdomain}"
        table_order_script = f'''
<script id="binaapp-table-order">
(function(){{
  try {{
    var meja = new URLSearchParams(window.location.search).get("meja") || "";
    meja = meja.trim().toUpperCase();
    if (!/^[A-Z0-9-]{{1,8}}$/.test(meja)) return;
    var href = "{table_target}&meja=" + encodeURIComponent(meja);
    var label = "Pesan dari Meja " + meja;
    var btn = document.querySelector("a.binaapp-order-button");
    if (btn) {{
      btn.href = href;
      for (var i = btn.childNodes.length - 1; i >= 0; i--) {{
        var node = btn.childNodes[i];
        if (node.nodeType === 3 && node.textContent.trim()) {{ node.textContent = " " + label; break; }}
      }}
    }} else {{
      btn = document.createElement("a");
      btn.className = "binaapp-order-button";
      btn.href = href;
      btn.textContent = label;
      btn.style.cssText = "position:fixed;bottom:96px;right:24px;background:{brand_color};color:#fff;padding:14px 24px;border-radius:999px;text-decoration:none;font-family:system-ui,-apple-system,sans-serif;font-weight:500;font-size:14px;box-shadow:0 4px 12px rgba(0,0,0,0.15);z-index:999999;";
      document.body.appendChild(btn);
    }}
  }} catch (e) {{}}
}})();
</script>'''

    # The strip above removes any generation-baked chat-widget.js tag (it may
    # carry a stale website_id), so the script MUST be re-injected here or the
    # chat widget never loads on served sites. Chat is not plan-gated — the
    # only gate is the site-level can_publish_subdomain check upstream.
    # EXCEPT when the page carries the inline chat button baked in by
    # inject_ordering_system: that is already a complete chat entry point,
    # and re-injecting chat-widget.js next to it rendered TWO floating chat
    # buttons. One chat entry point per page.
    if "binaapp-inline-chat-btn" in html_content:
        chat_script_html = ""
    else:
        chat_script_html = (
            f'<script src="{settings.BACKEND_URL}/static/widgets/chat-widget.js" '
            f'data-website-id="{website_id}" data-api-url="{settings.BACKEND_URL}" defer></script>'
        )

    # Round 2 (§D13): the fixed bottom-right stack never overlaps. The chat
    # bubble owns bottom:24px; the WhatsApp float moves above it (and above
    # the order button when there is one); the page gets bottom padding on
    # phones so the footer's QR can scroll clear of every float. The open
    # badge stays bottom-left, out of the stack.
    _wa_bottom = 168 if (has_delivery and chat_script_html) else (96 if chat_script_html else 24)
    # A composed page's footer is the last thing on the page and has its own
    # room under the QR, in the footer's colour: body padding there shows as
    # a strip of the page colour below the footer. Only a page with an order
    # button stacked above the chat needs more room than the footer has.
    _footer_room = "body > footer.bs-footer{padding-bottom:10.5rem!important}" if has_delivery else ""
    _chat_colour = _chat_colour_css(html_content)
    float_stack_css = f'''
<style id="binaapp-float-stack">
#whatsapp-button,a[href*="wa.me"][style*="position:fixed"],a[href*="wa.me"][style*="position: fixed"]{{bottom:{_wa_bottom}px!important;right:24px!important}}
#binaapp-chat-btn{{bottom:24px!important;right:24px!important}}
.binaapp-order-button{{bottom:96px!important;right:24px!important}}
#binaapp-open-badge{{left:16px!important;right:auto!important;max-width:calc(100vw - 140px)}}
@media (max-width:640px){{body{{padding-bottom:132px!important}}body:has(> footer.bs-footer){{padding-bottom:0!important}}{_footer_room}#binaapp-chat-window{{max-width:calc(100vw - 32px)!important}}}}
{_chat_colour}</style>'''
    widget_injection = f'''
<!-- BinaApp Widgets - Auto-injected with correct website_id -->
{float_stack_css}
<div id="binaapp-widget-container" data-website-id="{website_id}"></div>
<script>window.BINAAPP_WEBSITE_ID = "{website_id}";</script>
{chat_script_html}{order_button_html}{table_order_script}
'''

    # Inject before </body> or at end
    if "</body>" in html_content:
        html_content = insert_before_body(html_content, widget_injection)
    else:
        html_content += widget_injection

    # Floating buttons step aside for prices, links and buttons, and the
    # WhatsApp float hides while another WhatsApp button is on screen. Added
    # at serve time so sites generated before the guard existed get it too.
    try:
        from app.services.templates import ensure_float_guard
        html_content = ensure_float_guard(html_content)
    except Exception as e:
        logger.warning(f"[Subdomain] Float guard injection failed: {e}")

    # AOS animation library JS injection
    # Some AI-generated websites load aos.css but not aos.js,
    # causing data-aos elements to stay invisible (opacity:0) forever.
    # The AOS.init call also adds the `aos-initialized` class on <html> which
    # the layout safety CSS below uses to gate its fallback rules.
    if 'aos.css' in html_content.lower() and 'aos.js' not in html_content.lower():
        aos_script = '<script src="https://unpkg.com/aos@2.3.4/dist/aos.js"></script>\n<script>if(typeof AOS!=="undefined"){document.documentElement.classList.add("aos-initialized");AOS.init({once:true,duration:600});}</script>\n'
        if '</body>' in html_content:
            html_content = insert_before_body(html_content, aos_script)

    # QR block: replace the generation-baked "Scan to Visit" block (English,
    # left-aligned, encoding preview.binaapp.my, orphaned after </footer>) with
    # a corrected one — centred, localised, inside the footer, encoding the real
    # published URL. Patches already-published sites without republish.
    html_content = _inject_qr_block(html_content, subdomain, language)

    # Contact-slot fallback: if the AI-emitted contact slot renders empty,
    # inject a WhatsApp fallback CTA (or hide the card) so we never show a blank
    # 320px white box. Placed before </body>.
    if 'binaapp-contact-slot' in html_content:
        if '</body>' in html_content:
            html_content = insert_before_body(html_content, _CONTACT_SLOT_FALLBACK_SCRIPT)
        else:
            html_content += _CONTACT_SLOT_FALLBACK_SCRIPT

    # Layout safety guard: inline CSS that survives AOS failures, caps non-hero
    # section heights, equalises menu card heights, and pins the floating
    # WhatsApp button to bottom-right even when surrounding tags are broken.
    # This applies to ALREADY-PUBLISHED sites without requiring republish.
    try:
        from app.services.templates import template_service
        html_content = template_service.apply_layout_safety_guard(html_content)
    except Exception as e:
        logger.warning(f"[Subdomain] Layout safety guard injection failed: {e}")

    # Chat access helper: lets the chat built into a page keep and show the
    # conversation pass the API hands out. Added at serve time so pages
    # published at any time get it without being published again.
    try:
        html_content = _inject_chat_access(html_content)
    except Exception as e:
        logger.warning(f"[Subdomain] Chat access helper injection failed: {e}")

    return html_content


async def subdomain_middleware(request: Request, call_next):
    """
    Middleware to handle subdomain routing for user websites.

    If request comes from sitename.binaapp.my:
    - Look up website in database for metadata and lock status
    - Fetch HTML from Supabase Storage
    - Inject correct widget scripts
    - Return HTML response

    Otherwise, continue to normal API routing.

    CRITICAL: Outermost try/except ensures this middleware NEVER crashes
    the ASGI connection. Any unhandled error falls through to call_next().
    """

    try:
        host_parts = get_subdomain_and_domain(request)

        if not host_parts:
            # Not a subdomain request, continue to normal API routing
            return await call_next(request)

        subdomain, request_domain = host_parts
        # Until the row says otherwise, the site lives where it was asked for.
        _current_site_domain.set(request_domain)

        # /order/* on a subdomain must hop to the Next.js app on www. The order
        # flow is hosted on Vercel under www.{MAIN_DOMAIN}; this middleware only
        # serves stored restaurant HTML. Without this redirect, a click on the
        # injected "Pesan Delivery" button (or any internal /order/* link) would
        # be intercepted here and re-serve the restaurant homepage — visible to
        # the user as "the button did nothing". Carries the subdomain through as
        # ?r=<subdomain> so the Next.js flow can resolve restaurant context.
        path = request.url.path or "/"
        if path.startswith("/order"):
            target = f"https://www.{settings.MAIN_DOMAIN}{path}"
            qs = request.url.query
            if qs:
                target = f"{target}?{qs}&r={subdomain}"
            else:
                target = f"{target}?r={subdomain}"
            logger.info(f"[Subdomain] Redirecting {subdomain}{path} -> {target}")
            return RedirectResponse(url=target, status_code=302)

        # robots.txt / sitemap.xml are answered from the served page further
        # down; this flag lets the lock and plan gates below emit a "crawl
        # nothing" version instead of handing a crawler an error page.
        is_seo_file = path in SEO_FILE_PATHS

        # The og:image the injected meta tags advertise. Locked/gated sites
        # 404 it (below) so a suspended page never unfurls a branded preview.
        is_share_card = path == SHARE_CARD_PATH

        logger.info(f"[Subdomain] Serving: {subdomain}.{request_domain}")

        # STEP 1: Look up website (60s in-process cache; the lookup result is
        # cheap to cache because the id/owner mapping of a subdomain almost
        # never changes — the lock/plan checks below are intentionally NOT
        # cached and run on every request).
        website_id = None
        owner_id = None
        website_name = None
        site_domain = None
        noindex = False
        business_type = "food"
        language = "ms"
        should_try_recovery = False
        supabase = None

        cached_site = _cache_get(_website_lookup_cache, subdomain)
        if cached_site is not None:
            website_id = cached_site["id"]
            owner_id = cached_site.get("user_id")
            website_name = cached_site.get("name")
            site_domain = cached_site.get("site_domain")
            noindex = bool(cached_site.get("noindex"))
        else:
            supabase = _get_supabase_client()

            if supabase:
                try:
                    # Only select columns that actually exist in the websites table.
                    # business_type and language do NOT exist as columns.
                    # The Supabase client is sync — run it in the threadpool so
                    # the DB round trip doesn't block the event loop (this
                    # middleware runs on every public pageview).
                    website_rows = await _lookup_website_row(supabase, subdomain)

                    if website_rows:
                        website_data = website_rows[0]
                        website_id = str(website_data["id"])
                        owner_id = website_data.get("user_id")
                        website_name = website_data.get("name")
                        site_domain = website_data.get("site_domain")
                        noindex = bool(website_data.get("noindex"))
                        logger.info(f"[Subdomain] Found website_id {website_id} for {subdomain}")
                        # Positive results only — a missing site must stay
                        # uncached so a fresh publish is visible immediately.
                        _cache_set(
                            _website_lookup_cache,
                            subdomain,
                            {
                                "id": website_id,
                                "user_id": owner_id,
                                "name": website_name,
                                "site_domain": site_domain,
                                "noindex": noindex,
                            },
                        )
                    else:
                        logger.warning(f"[Subdomain] Website '{subdomain}' NOT in database")
                        should_try_recovery = True

                except Exception as db_error:
                    logger.error(f"[Subdomain] Database lookup failed for '{subdomain}': {db_error}")
                    # Continue to storage fetch - database being down shouldn't block serving
            else:
                logger.warning("[Subdomain] No Supabase client available, skipping DB lookup")

        if website_id:
            # ONE HOME PER SITE: a site answers on every site domain (the
            # subdomain is unique across all of them) but lives on the one
            # its owner picked. kedai.binaapp.my -> kedai.mysyg.com when the
            # merchant chose mysyg.com, and back again if they switch. 302,
            # not 301: a cached permanent redirect would loop the day the
            # merchant switches domains back.
            chosen_domain = resolve_site_domain(site_domain)
            if chosen_domain != request_domain:
                target = f"https://{subdomain}.{chosen_domain}{path}"
                if request.url.query:
                    target = f"{target}?{request.url.query}"
                logger.info(f"[Subdomain] {subdomain}.{request_domain} -> {target}")
                return RedirectResponse(url=target, status_code=302)
            _current_site_domain.set(chosen_domain)

            # SUBSCRIPTION LOCK CHECK — REAL-TIME on every request, never
            # cached. Lock state is a billing-integrity feature: a locked or
            # expired site must never stay visible because of a cache.
            # The lock check and the plan gate below are independent reads
            # of different tables, so they run concurrently: this path was
            # five sequential round trips before the first byte of HTML
            # (830ms on soon.binaapp.my), and these two were the long ones.
            # Each keeps its own fail-open / fail-closed behaviour; only
            # the waiting overlaps. The known owner_id is handed to the lock
            # checker so its fallback skips re-selecting the same row.
            is_locked, plan_allows = await asyncio.gather(
                _check_website_lock(website_id, owner_id=owner_id),
                can_publish_subdomain(owner_id) if owner_id else _always_true(),
            )

            if is_locked:
                logger.info(f"[Subdomain] Website {subdomain} is locked")
                if is_seo_file:
                    return _seo_file_response(path, subdomain, indexable=False)
                if is_share_card:
                    return Response(status_code=404)
                return HTMLResponse(
                    content=_get_locked_page_html(),
                    status_code=200,
                    headers={
                        "Content-Type": "text/html; charset=utf-8",
                        "Cache-Control": "no-cache, no-store, must-revalidate",
                        "X-Robots-Tag": "noindex, nofollow"
                    }
                )

            # FREE-TIER GATE: refuse to serve sites whose owner's plan
            # doesn't include can_publish_subdomain. Fails closed and is
            # REAL-TIME on every request (deliberately not cached).
            if owner_id and not plan_allows:
                logger.info(f"[Subdomain] Owner {owner_id} cannot publish subdomain — serving upgrade page for {subdomain}")
                if is_seo_file:
                    return _seo_file_response(path, subdomain, indexable=False)
                if is_share_card:
                    return Response(status_code=404)
                return HTMLResponse(
                    content=_get_upgrade_required_html(),
                    status_code=200,
                    headers={
                        "Content-Type": "text/html; charset=utf-8",
                        "Cache-Control": "no-cache, no-store, must-revalidate",
                        "X-Robots-Tag": "noindex, nofollow"
                    }
                )

        # STEP 2: Fetch HTML from Supabase Storage
        html_content = await _fetch_html_from_storage(subdomain)

        if not html_content:
            logger.warning(f"[Subdomain] Website not found in storage: {subdomain}")
            return HTMLResponse(
                content=_get_not_found_html(subdomain, request_domain),
                status_code=404,
                headers={"Content-Type": "text/html; charset=utf-8"}
            )

        # STEP 2.5: AUTO-RECOVERY - If HTML exists but no DB record, create one
        if should_try_recovery and not website_id and supabase:
            # Audit C7: never resurrect a deliberately DELETED site. If a
            # deletion tombstone exists, the surviving HTML is an orphan of an
            # incomplete storage delete — do not mint a ghost DB row from it and
            # do not serve stale content; return 404 as if it were gone.
            try:
                from app.services.storage_service import storage_service
                if await storage_service.tombstone_exists(subdomain):
                    logger.info(f"[Subdomain] '{subdomain}' is tombstoned (deleted) — not auto-recovering")
                    return HTMLResponse(
                        content=_get_not_found_html(subdomain, request_domain),
                        status_code=404,
                        headers={"Content-Type": "text/html; charset=utf-8"},
                    )
            except Exception as ts_err:
                logger.warning(f"[Subdomain] tombstone check failed for {subdomain}: {ts_err}")

            try:
                import uuid
                from datetime import datetime

                recovery_id = str(uuid.uuid4())
                # Creates orphan row (user_id=NULL). Must only be claimable via
                # simple/publish.py with check_limit enforcement
                # (Phase 3 Mini-Goal 1, issue #656).
                recovery_data = {
                    "id": recovery_id,
                    "subdomain": subdomain,
                    "name": subdomain.replace("-", " ").replace("_", " ").title(),
                    "status": "published",
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat()
                }

                await run_in_threadpool(
                    supabase.table("websites").insert(recovery_data).execute
                )
                website_id = recovery_id
                logger.info(f"[Subdomain] Auto-recovered orphan: {subdomain} -> {website_id}")

            except Exception as recovery_error:
                logger.error(f"[Subdomain] Auto-recovery failed for {subdomain}: {recovery_error}")

        # STEP 2.7: robots.txt / sitemap.xml, derived from the page we just
        # fetched — the in-page anchors ARE the structure of a one-pager, so a
        # sitemap can never advertise a section the site does not have.
        if is_seo_file:
            return _seo_file_response(path, subdomain, html=html_content, indexable=True, noindex=noindex)

        # STEP 2.8: the site's Open Graph image, rendered from the page we
        # just fetched (name, palette, meta description) — nothing extra.
        if is_share_card:
            return _share_card_response(subdomain, website_name, html_content)

        # STEP 3: Inject widgets if we have a website_id
        if website_id:
            # Asked only for a page that wants the button: most do not, and
            # the answer costs a round trip. Real-time, like the plan gate
            # above, so an upgrade shows on the next visit.
            delivery_allowed = True
            if owner_id and _wants_delivery(html_content):
                delivery_allowed = await can_use_delivery(owner_id)
                if not delivery_allowed:
                    # A site whose delivery was already working keeps it.
                    delivery_allowed = await site_keeps_delivery(website_id)
                if not delivery_allowed:
                    logger.info(f"[Subdomain] {subdomain}: delivery is not in the owner's plan, button left out")
            html_content = _inject_widgets(
                html_content, website_id, business_type, language, subdomain, delivery_allowed=delivery_allowed,
            )
            logger.info(f"[Subdomain] Injected widgets for {subdomain} (id: {website_id})")

        # STEP 3.5: point og:image / twitter:image at the share card when the
        # page has no preview image of its own — a bare WhatsApp link becomes
        # a branded unfurl. No-op when the page already carries og:image.
        html_content = _inject_social_meta(html_content, subdomain)

        # STEP 3.6: live "Buka sekarang / Tutup" badge, computed client-side
        # in Asia/Kuala_Lumpur from the page's own JSON-LD hours. No-op for
        # pages without structured hours.
        html_content = _inject_open_badge(html_content)

        # STEP 3.7: tag the "Dibina dengan BinaApp" footer credit so visits
        # and signups it sends are attributed to this merchant's site.
        from app.services.attribution_links import tag_binaapp_links
        html_content = tag_binaapp_links(html_content, subdomain)

        # STEP 3.8: a site its owner (or the operator) has hidden from search
        # engines says so in the page and in the response header.
        if noindex:
            html_content = _inject_noindex_meta(html_content)

        return _page_response(html_content, request, website_id, noindex=noindex)

    except Exception as e:
        # CRITICAL: This outermost catch prevents the middleware from crashing
        # the ASGI connection, which would cause Render to return 502.
        logger.error(f"[Subdomain] Middleware crash: {e}")
        import traceback
        traceback.print_exc()

        # Try to return an error page if this was a subdomain request
        try:
            if get_subdomain_and_domain(request):
                return HTMLResponse(
                    content=_get_error_html(),
                    status_code=500,
                    headers={"Content-Type": "text/html; charset=utf-8"}
                )
        except Exception:
            pass

        # Fall through to normal routing
        return await call_next(request)
