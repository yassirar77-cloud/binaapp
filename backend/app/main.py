from fastapi import FastAPI, Request, Depends, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from typing import Optional
import httpx
import os
import logging
from pathlib import Path
import re
import cloudinary
import cloudinary.uploader
from datetime import datetime, timedelta
from collections import defaultdict
import hashlib
import time
import uuid
import asyncio
import json
from app.data.malaysian_prompts import (
    get_smart_stability_prompt,
    get_fallback_image
)
from app.services.ai_service import AIService, late_image_wait_seconds
from app.services import build_preview
from app.services import late_images as _late_images
from app.models.schemas import WebsiteGenerationRequest, Language
from app.services.business_types import normalize_business_type
from app.api.upload import router as upload_router, early_refusal as upload_early_refusal
from app.api.v1.endpoints.menu_delivery import router as menu_delivery_router
from app.api.v1.endpoints.health import router as health_router
from app.api.v1.router import api_router as v1_router
from app.api.chatbot import router as chatbot_router
from app.api.menu_designer import router as menu_designer_router
from app.api.menu_ocr import router as menu_ocr_router
from app.api.voice import router as voice_router
from app.services.templates import template_service
from app.services import page_edit
from app.services.edit_guards import apply_edit_guards
from app.core.security import get_current_user
from app.core.admin import require_admin
from app.core.config import settings

# DeepSeek chat-tier model for the inline generation helpers below. Read from
# the env (same var the services use) so the V4 alias migration is applied in
# one place — the old "deepseek-chat"/"deepseek-reasoner" aliases were hard
# deprecated 2026-07-24 and now fail, silently degrading every caller.
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")

# Subscription lock system
from app.middleware.subscription_guard import subscription_check_middleware
from app.api.v1.endpoints import subscription_status
from app.services.subscription_service import subscription_service as sub_service, WEBSITE_QUOTA_STATUS_FILTER
from app.services.supabase_client import supabase_service
from app.services.analytics_tracking import (
    client_ip_from_headers,
    is_bot_user_agent,
    process_pageview,
)
from app.services.site_ready_email import note_status_poll, schedule_site_ready_email

# Email polling system
from app.api.v1.endpoints.email_polling import router as email_polling_router
from app.utils.html_balance import has_renderable_body
from app.utils.html_inject import insert_before_body
from app.core.pii import mask_email

# Initialize AI service
ai_service = AIService()

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ============================================
# SUPABASE INITIALIZATION - CRITICAL SECTION
# ============================================

supabase = None

def init_supabase():
    """Initialize Supabase client with multiple env var name support"""
    global supabase

    # Get URL
    SUPABASE_URL = os.getenv("SUPABASE_URL", "")

    # Try multiple possible key names
    SUPABASE_KEY = (
        os.getenv("SUPABASE_SERVICE_KEY") or
        os.getenv("SUPABASE_SERVICE_ROLE_KEY") or
        os.getenv("SUPABASE_KEY") or
        os.getenv("SUPABASE_ANON_KEY") or
        ""
    )

    logger.info(f"🔧 SUPABASE_URL: {SUPABASE_URL[:50] if SUPABASE_URL else 'NOT SET'}...")
    logger.info(f"🔧 SUPABASE_KEY: {'SET (' + str(len(SUPABASE_KEY)) + ' chars)' if SUPABASE_KEY else 'NOT SET'}")

    if not SUPABASE_URL:
        logger.error("❌ SUPABASE_URL environment variable not set!")
        return None

    if not SUPABASE_KEY:
        logger.error("❌ No Supabase key found! Tried: SUPABASE_SERVICE_KEY, SUPABASE_SERVICE_ROLE_KEY, SUPABASE_KEY, SUPABASE_ANON_KEY")
        return None

    try:
        from supabase import create_client, Client
        client: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
        logger.info("✅ Supabase client created successfully!")

        # Test connection by making a simple query
        try:
            test = client.table("websites").select("id").limit(1).execute()
            logger.info("✅ Supabase connection verified! Websites table accessible.")
        except Exception as test_error:
            logger.warning(f"⚠️ Websites table test failed (might not exist yet): {test_error}")

        return client

    except Exception as e:
        logger.error(f"❌ Failed to create Supabase client: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return None

# Initialize on startup
supabase = init_supabase()

# ============================================
# FASTAPI APP
# ============================================

app = FastAPI(title="BinaApp Backend", version="4.0")

# Include routers
app.include_router(upload_router, prefix="/api", tags=["Upload"])
app.include_router(menu_delivery_router, prefix="/api/v1", tags=["Menu & Delivery"])
app.include_router(v1_router, prefix="/api/v1")  # New delivery system + all v1 endpoints
app.include_router(health_router, tags=["Health"])  # Health check endpoints
app.include_router(chatbot_router, tags=["Chatbot"])  # Customer support chatbot
app.include_router(subscription_status.router, prefix="/api/v1", tags=["Subscription"])  # Subscription status endpoints
app.include_router(email_polling_router, prefix="/api/v1", tags=["Email Polling"])  # Email polling admin endpoints
app.include_router(menu_designer_router, prefix="/api", tags=["Menu Designer"])  # POST /api/generate-menu
app.include_router(menu_ocr_router, prefix="/api", tags=["Menu OCR"])  # POST /api/menu/read-image
app.include_router(voice_router, prefix="/api", tags=["Voice"])  # POST /api/voice/transcribe

# V2 component-recipe pipeline (Phase 1 — test endpoint only)
from app.api.v2.generate_test import router as v2_generate_test_router
app.include_router(v2_generate_test_router, dependencies=[Depends(require_admin)])

# MCP server: build and publish a BinaApp website from Claude. Flag-gated
# (MCP_ENABLED, default off → none of its routes exist). The import is
# guarded so a missing/incompatible `mcp` package can never stop the API
# from booting. See docs/MCP_SERVER.md.
try:
    from app.mcp_server import install as install_mcp_server
    install_mcp_server(app)
except Exception as _mcp_err:
    logger.error(f"🔌 MCP server not mounted: {type(_mcp_err).__name__}: {_mcp_err}")

# Mount static files for widgets (chat, delivery, etc.)
# Files are accessible at /static/widgets/chat-widget.js, etc.
# Use pathlib for reliable path resolution
static_dir = Path(__file__).parent.parent / "static"
static_dir_str = str(static_dir.resolve())
logger.info(f"📁 Static directory path: {static_dir_str}")
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=static_dir_str), name="static")
    # Verify widgets exist
    widgets_dir = static_dir / "widgets"
    if widgets_dir.exists():
        widget_files = list(widgets_dir.glob("*.js"))
        logger.info(f"✅ Static directory mounted at /static: {static_dir_str}")
        logger.info(f"📦 Widget files found: {[f.name for f in widget_files]}")
    else:
        logger.warning(f"⚠️ Widgets directory not found at {widgets_dir}")
else:
    # Create the directory structure if it doesn't exist
    widgets_dir = static_dir / "widgets"
    widgets_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=static_dir_str), name="static")
    logger.info(f"✅ Static directory created and mounted: {static_dir_str}")

# CORS - explicit origins for security and proper browser handling
ALLOWED_ORIGINS = [
    "https://binaapp.my",
    "https://www.binaapp.my",
    "https://admin.binaapp.my",
    "http://localhost:3000",
    "http://localhost:3001",
    "http://localhost:8000",
]

# Add any extra origins from environment variable (comma-separated)
_extra_origins = os.getenv("CORS_EXTRA_ORIGINS", "")
if _extra_origins:
    ALLOWED_ORIGINS.extend([o.strip() for o in _extra_origins.split(",") if o.strip()])

# Regex to match binaapp.my subdomains and Vercel preview/production deployments
ALLOWED_ORIGIN_REGEX = (
    r"^https://([\w-]+\.binaapp\.my|binaapp\.my|[\w-]+\.mysyg\.com|mysyg\.com|[\w-]+\.vercel\.app)$"
)

_allowed_origin_pattern = re.compile(ALLOWED_ORIGIN_REGEX)


def is_allowed_origin(origin: str) -> bool:
    """Check if an origin is allowed (explicit list, binaapp.my subdomains, or Vercel pattern)"""
    if origin in ALLOWED_ORIGINS:
        return True
    if _allowed_origin_pattern.match(origin):
        return True
    return False


app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_origin_regex=ALLOWED_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Content-Length", "X-Email-Verification-Required"],
    max_age=3600,
)

# Upload guard: refuses an upload with no Bearer token, or a declared body
# over the cap, BEFORE the multipart body is parsed (FastAPI parses the body
# ahead of a route's dependencies, so the route's own auth check comes too
# late to stop an anonymous caller spooling a huge file to disk). Registered
# here, ahead of add_cors_headers below, so that middleware wraps it and the
# browser can read the refusal.
@app.middleware("http")
async def upload_guard(request: Request, call_next):
    refusal = upload_early_refusal(request.method, request.url.path, request.headers)
    if refusal:
        status_code, message = refusal
        return JSONResponse(status_code=status_code, content={"detail": message})
    return await call_next(request)

# Subscription lock check middleware
# Checks if user's subscription is locked and blocks protected routes
app.middleware("http")(subscription_check_middleware)

# Add CORS headers manually for preflight requests and mobile browsers
@app.middleware("http")
async def add_cors_headers(request: Request, call_next):
    """Add explicit CORS headers for browser compatibility"""
    origin = request.headers.get("origin", "")

    # Check if the origin is allowed (explicit list + Vercel pattern)
    allowed_origin = origin if is_allowed_origin(origin) else ""

    # Handle preflight OPTIONS request
    if request.method == "OPTIONS" and allowed_origin:
        response = JSONResponse(content={"status": "ok"})
        response.headers["Access-Control-Allow-Origin"] = allowed_origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, Accept, Origin, X-Requested-With"
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Max-Age"] = "3600"
        return response

    response = await call_next(request)
    if allowed_origin:
        response.headers["Access-Control-Allow-Origin"] = allowed_origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, Accept, Origin, X-Requested-With"
        response.headers["Access-Control-Allow-Credentials"] = "true"
    return response

# Security headers middleware
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Add HTTP security headers to every response."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    return response

# ============================================
# SUBDOMAIN ROUTING MIDDLEWARE - CRITICAL
# ============================================
# Uses the improved middleware from app.middleware.subdomain which includes:
# - Subscription lock checking (locked websites show "Website Tidak Aktif")
# - Proper widget injection (removes old widgets, injects correct website_id)
# - Auto-recovery for orphaned websites (exist in storage but not in DB)
# - Outermost try/except to prevent 502 Gateway errors from unhandled exceptions
# - Uses Supabase Python client with .limit(1) instead of .single() to avoid
#   exceptions when website is not found in database
from app.middleware.subdomain import subdomain_middleware as _subdomain_middleware
app.middleware("http")(_subdomain_middleware)

# mysyg.com surprise wishes: registered after (so it runs before) the
# subdomain middleware, and answers every *.mysyg.com page request.
from app.middleware.wish_pages import wish_middleware as _wish_middleware
app.middleware("http")(_wish_middleware)

# ============================================
# REQUEST TIMING (performance visibility)
# ============================================
# Registered last so it is the outermost middleware and measures the full
# request, including subdomain serving. Every response gets an
# X-Process-Time-Ms header; anything slower than the threshold is logged so
# slow endpoints show up in Render logs without extra tooling.
SLOW_REQUEST_THRESHOLD_MS = float(os.getenv("SLOW_REQUEST_THRESHOLD_MS", "500"))

@app.middleware("http")
async def request_timing(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    response.headers["X-Process-Time-Ms"] = f"{duration_ms:.0f}"
    if duration_ms >= SLOW_REQUEST_THRESHOLD_MS:
        logger.warning(
            "SLOW REQUEST: %s %s took %.0fms (status %s)",
            request.method,
            request.url.path,
            duration_ms,
            response.status_code,
        )
    return response

@app.on_event("startup")
async def startup_event():
    # Visual gate readiness (quality system): is Chromium installed in the
    # project folder, and does this instance have the memory to launch it?
    try:
        from app.services.browser_budget import boot_report
        logger.info(f"🧠 VISUAL_GATE_BOOT {boot_report()}")
    except Exception as _vg_boot_err:
        logger.warning(f"🧠 VISUAL_GATE_BOOT check failed: {_vg_boot_err}")
    global supabase
    if supabase is None:
        logger.info("🔄 Retrying Supabase initialization on startup...")
        supabase = init_supabase()

    if supabase:
        logger.info("🚀 BinaApp API started with Supabase connected!")
    else:
        logger.error("🚀 BinaApp API started but Supabase NOT connected!")

    # Initialize email polling scheduler
    try:
        from app.core.scheduler import start_email_polling
        from app.core.config import settings

        if settings.EMAIL_POLLING_ENABLED:
            logger.info("📧 Starting email polling service...")
            polling_started = await start_email_polling()
            if polling_started:
                logger.info("📧 Email polling service started successfully!")
            else:
                logger.warning("📧 Email polling service could not be started (check configuration)")
        else:
            logger.info("📧 Email polling is disabled in settings")
    except Exception as e:
        logger.error(f"📧 Failed to start email polling service: {e}")

    # Operator alerts: weekly Telegram summary (services/ops_alerts.py).
    try:
        from app.services.ops_alerts import start_weekly_summary
        start_weekly_summary()
    except Exception as e:
        logger.error(f"📣 Failed to schedule the weekly ops summary: {e}")

    # Stuck-generation sweeper (Layer 2 of stuck-generating safety net).
    # Watches for websites that get stranded on status='generating' when
    # the worker that owned the background task dies. Independent of
    # email polling — must not be skipped by the same env flag.
    try:
        from app.core.scheduler import start_stuck_generation_sweeper

        if start_stuck_generation_sweeper():
            logger.info("🩺 Stuck-generation sweeper started")
        else:
            logger.warning(
                "🩺 Stuck-generation sweeper not started (APScheduler unavailable?)"
            )
    except Exception as e:
        logger.error(f"🩺 Failed to start stuck-generation sweeper: {e}")

    # Hero-video jobs that were rendering, storing or waiting for their
    # publish when the previous process died (every deploy restarts it)
    # are resumed from the hero_video_jobs ledger. Without this a finished
    # clip was never collected and never refunded.
    try:
        from app.services.zai_video_service import hero_video_enabled

        if hero_video_enabled():
            from app.api.v1.endpoints.hero_video import resume_hero_video_jobs

            resumed = await resume_hero_video_jobs()
            logger.info(f"🎬 Hero-video ledger checked on startup: {resumed} job(s) resumed")
    except Exception as e:
        logger.error(f"🎬 Failed to resume hero-video jobs from the ledger: {e}")

    # Daily purge of PDPA analytics visitor-hash dedup rows (migration 050)
    try:
        from app.core.scheduler import start_analytics_cleanup

        if start_analytics_cleanup():
            logger.info("📊 Analytics visitor-hash cleanup started")
        else:
            logger.warning(
                "📊 Analytics cleanup not started (APScheduler unavailable?)"
            )
    except Exception as e:
        logger.error(f"📊 Failed to start analytics cleanup: {e}")


@app.on_event("shutdown")
async def shutdown_event():
    """Gracefully shutdown background services"""
    logger.info("🛑 Shutting down BinaApp API...")

    # Stop email polling scheduler
    try:
        from app.core.scheduler import stop_email_polling
        stop_email_polling()
        logger.info("📧 Email polling service stopped")
    except Exception as e:
        logger.error(f"📧 Error stopping email polling service: {e}")

    # Stop stuck-generation sweeper
    try:
        from app.core.scheduler import stop_stuck_generation_sweeper
        stop_stuck_generation_sweeper()
        logger.info("🩺 Stuck-generation sweeper stopped")
    except Exception as e:
        logger.error(f"🩺 Error stopping stuck-generation sweeper: {e}")

    # Stop analytics cleanup scheduler
    try:
        from app.core.scheduler import stop_analytics_cleanup
        stop_analytics_cleanup()
        logger.info("📊 Analytics cleanup stopped")
    except Exception as e:
        logger.error(f"📊 Error stopping analytics cleanup: {e}")

    # Close the pooled Supabase REST client
    try:
        from app.services.supabase_client import supabase_service
        await supabase_service.aclose()
        logger.info("🔌 Pooled Supabase HTTP client closed")
    except Exception as e:
        logger.error(f"🔌 Error closing pooled Supabase HTTP client: {e}")

    logger.info("🛑 BinaApp API shutdown complete")

# API Keys from environment
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
QWEN_API_KEY = os.getenv("QWEN_API_KEY", "")
STABILITY_API_KEY = os.getenv("STABILITY_API_KEY", "")

# Cloudinary Configuration
CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME", "")
CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY", "")
CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET", "")

if CLOUDINARY_CLOUD_NAME and CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET:
    cloudinary.config(
        cloud_name=CLOUDINARY_CLOUD_NAME,
        api_key=CLOUDINARY_API_KEY,
        api_secret=CLOUDINARY_API_SECRET
    )
    logger.info("☁️ Cloudinary configured successfully")
else:
    logger.warning("☁️ Cloudinary not configured - will use base64 fallback")

# Rate limiting
user_usage = defaultdict(lambda: {"count": 0, "reset_time": datetime.now()})
FREE_LIMIT = 3  # 3 generations per day

# Founder/Admin emails with unlimited access — set via UNLIMITED_ACCESS_EMAILS env var
UNLIMITED_ACCESS_EMAILS = settings.UNLIMITED_ACCESS_EMAILS

# Store generation progress
generation_progress = {}


# Request models
class GenerateRequest(BaseModel):
    description: Optional[str] = None
    business_description: Optional[str] = None
    style: Optional[str] = "modern"
    user_id: Optional[str] = None
    email: Optional[str] = None


# Analytics request model
class TrackEventRequest(BaseModel):
    project_id: str
    visitor_id: Optional[str] = None
    referrer: Optional[str] = None
    page_path: Optional[str] = "/"


@app.get("/")
@app.get("/health")
@app.get("/api/health")
async def health_check():
    """Fast health check endpoint to wake up service and verify it's running"""
    return {
        "status": "ok",
        "service": "BinaApp API",
        "version": "4.0-production",
        "healthy": True
    }


@app.options("/{path:path}")
async def options_handler(path: str):
    """Handle preflight OPTIONS requests for all paths"""
    return JSONResponse(
        content={"status": "ok"},
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "*",
            "Access-Control-Max-Age": "3600",
        }
    )


@app.get("/api/keys", dependencies=[Depends(require_admin)])
async def check_keys():
    return {
        "deepseek": bool(DEEPSEEK_API_KEY),
        "qwen": bool(QWEN_API_KEY),
        "stability": bool(STABILITY_API_KEY),
        "cloudinary": bool(CLOUDINARY_CLOUD_NAME)
    }


@app.get("/api/usage", dependencies=[Depends(require_admin)])
async def get_usage(user_id: str = "anonymous"):
    """Get user's current usage"""
    return check_rate_limit(user_id)


@app.get("/api/generate/progress/{session_id}")
async def get_progress(session_id: str):
    """Get generation progress"""
    progress = generation_progress.get(session_id, {
        "percent": 0,
        "step": "Waiting...",
        "steps_completed": []
    })
    return progress


def check_rate_limit(user_id: str = "anonymous", user_email: Optional[str] = None) -> dict:
    """Check if user has exceeded daily limit"""

    # Founders have unlimited access - bypass limit check
    if user_email and user_email.lower() in [e.lower() for e in UNLIMITED_ACCESS_EMAILS]:
        logger.info(f"🔓 Founder access granted: {mask_email(user_email)} - bypassing limit")
        return {
            "allowed": True,
            "remaining": 999,  # Unlimited
            "limit": FREE_LIMIT,
            "reset_time": (datetime.now() + timedelta(days=1)).isoformat(),
            "is_founder": True
        }

    # Regular users have daily limit
    now = datetime.now()
    user = user_usage[user_id]

    if now - user["reset_time"] > timedelta(days=1):
        user["count"] = 0
        user["reset_time"] = now

    remaining = FREE_LIMIT - user["count"]

    return {
        "allowed": remaining > 0,
        "remaining": max(0, remaining),
        "limit": FREE_LIMIT,
        "reset_time": (user["reset_time"] + timedelta(days=1)).isoformat()
    }


def increment_usage(user_id: str = "anonymous", user_email: Optional[str] = None):
    """Increment usage count for non-founder users"""
    # Don't increment for founders (they have unlimited access)
    if user_email and user_email.lower() in [e.lower() for e in UNLIMITED_ACCESS_EMAILS]:
        logger.info(f"🔓 Founder {mask_email(user_email)} - not incrementing usage count")
        return

    user_usage[user_id]["count"] += 1


# ==================== ASYNC JOB MANAGEMENT (SUPABASE) ====================

async def save_job_to_supabase(job_id: str, data: dict):
    """Save job data to Supabase generation_jobs table"""
    if not supabase:
        logger.error("❌ Cannot save job - Supabase not connected")
        return

    try:
        job_data = {
            "job_id": job_id,
            "updated_at": datetime.now().isoformat(),
            **data
        }

        # Upsert (insert or update). The client is synchronous: run it off
        # the event loop, or every job save and every status poll freezes
        # all other requests on this single process.
        await asyncio.to_thread(
            lambda: supabase.table("generation_jobs").upsert(job_data, on_conflict="job_id").execute()
        )
        logger.info(f"💾 Job {job_id[:8]} saved to Supabase")
    except Exception as e:
        logger.error(f"❌ Failed to save job {job_id[:8]}: {e}")


async def get_job_from_supabase(job_id: str) -> Optional[dict]:
    """Retrieve job data from Supabase"""
    if not supabase:
        logger.error("❌ Cannot retrieve job - Supabase not connected")
        return None

    try:
        result = await asyncio.to_thread(
            lambda: supabase.table("generation_jobs").select("*").eq("job_id", job_id).execute()
        )

        if result.data and len(result.data) > 0:
            return result.data[0]

        return None
    except Exception as e:
        logger.error(f"❌ Failed to retrieve job {job_id[:8]}: {e}")
        return None


# How often a running generation touches its row. The page treats a row
# that has not changed for several minutes as a dead worker, so this must
# stay well under that window (frontend/src/lib/generationPoll.ts).
JOB_HEARTBEAT_SECONDS = float(os.getenv("JOB_HEARTBEAT_SECONDS", "30"))


async def _job_heartbeat(job_id: str) -> None:
    """Touch generation_jobs.updated_at every JOB_HEARTBEAT_SECONDS.

    Runs as a task beside run_generation_task and is cancelled when the task
    ends. Only a row still `processing` is touched: a completed or failed
    row keeps the timestamp of the write that finished it. A failed write is
    logged and the next beat tries again — the heartbeat must never take a
    generation down with it.
    """
    if not supabase:
        return
    while True:
        await asyncio.sleep(JOB_HEARTBEAT_SECONDS)
        try:
            supabase.table("generation_jobs").update({
                "updated_at": datetime.now().isoformat()
            }).eq("job_id", job_id).eq("status", "processing").execute()
        except Exception as e:
            logger.warning(f"💓 Heartbeat for job {job_id[:8]} failed: {e}")


# ---------------------------------------------------------------------------
# Generated-site attribution footer
# ---------------------------------------------------------------------------
# Every restaurant site generated by BinaApp injects a first-party analytics
# script (see the `tracking_script` blocks below). Visitors to those sites
# never see the BinaApp dashboard, which means today they have no way to
# discover the BinaApp Privacy Policy. The merchant site is the *only*
# surface the visitor sees, so it has to carry the disclosure link.
#
# This helper appends a small subtle footer with a "Dikuasakan oleh BinaApp ·
# Polisi Privasi" link just before `</body>`. Merchants on plans with the
# `white_label` feature flag (Pro per migration 005 / 025) are exempt — the
# helper returns the HTML unchanged for them.
_ATTRIBUTION_FOOTER_HTML = (
    '\n<!-- BinaApp attribution -->\n'
    '<div style="text-align:center;padding:12px 16px;font-size:11px;'
    'color:#9ca3af;font-family:system-ui,-apple-system,sans-serif;'
    'background:transparent;">'
    'Dikuasakan oleh '
    '<a href="https://binaapp.my" style="color:#6b7280;text-decoration:none;'
    'font-weight:500;" target="_blank" rel="noopener">BinaApp</a>'
    '<span style="margin:0 6px;color:#d1d5db;">·</span>'
    '<a href="https://binaapp.my/polisi-privasi" '
    'style="color:#6b7280;text-decoration:none;" target="_blank" rel="noopener">'
    'Polisi Privasi</a>'
    '</div>\n'
)


def _inject_attribution_footer(html: str, white_label: bool = False) -> str:
    """Append the BinaApp attribution footer to a generated site.

    Returns the input unchanged when `white_label` is truthy (Pro merchants
    have removed branding as part of their plan). Otherwise inserts the
    footer just before `</body>`, falling back to a plain append if the tag
    is missing so we never silently lose the disclosure.
    """
    if white_label:
        return html
    if '</body>' in html:
        return insert_before_body(html, f'{_ATTRIBUTION_FOOTER_HTML}')
    return html + _ATTRIBUTION_FOOTER_HTML


async def _has_white_label(user_id: Optional[str]) -> bool:
    """Resolve the `white_label` plan feature flag for a user.

    Lazily imports plan_features to keep this helper close to the call
    sites that need it. Anonymous / unknown user → no white-label
    (default to showing the attribution).
    """
    if not user_id or user_id == "anonymous":
        return False
    try:
        from app.services.plan_features import get_plan_features
        features = await get_plan_features(user_id)
        return bool(features and features.get("white_label"))
    except Exception as e:
        logger.warning(f"[attribution] white_label lookup failed for {user_id}: {e}")
        return False


# ---------------------------------------------------------------------------
# Per-website analytics opt-out (migration 038)
# ---------------------------------------------------------------------------
# Merchants can disable the BinaApp first-party visitor tracker per website
# via the websites.analytics_enabled column. Enforcement happens at two
# layers: the publish boundary strips the analytics <script> block before
# the row is persisted, and the /api/analytics/track endpoint rejects any
# event whose project_id resolves to a disabled site.
#
# Both helpers fail OPEN (return True / leave behaviour unchanged) on any
# DB error — analytics is opt-out, not opt-in, so a Supabase hiccup must
# not silently disable a merchant's analytics or silently leak data they
# opted out of. The strip helper is idempotent (no-op when the block is
# absent).
_ANALYTICS_BLOCK_RE = re.compile(
    r"<!--\s*BinaApp Analytics\s*-->\s*<script>.*?</script>\s*",
    re.DOTALL | re.IGNORECASE,
)

# Cookieless, PDPA-safe tracking snippet injected into generated sites just
# before </body>. Single source of truth for all generation paths. The
# marker comment MUST stay in sync with _ANALYTICS_BLOCK_RE above so the
# opt-out strip-at-publish path keeps matching.
#
# Privacy: no cookies/localStorage (uniques are counted server-side via a
# daily-rotating salted hash), and DNT / Global Privacy Control opt the
# visitor out before any request is made. The server re-checks both headers.
ANALYTICS_TRACKING_SNIPPET = '''
<!-- BinaApp Analytics -->
<script>
(function() {
    if (navigator.doNotTrack == '1' || window.doNotTrack == '1' || navigator.globalPrivacyControl) return;
    fetch('https://binaapp-backend.onrender.com/api/analytics/track', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            project_id: window.location.hostname,
            referrer: document.referrer,
            page_path: window.location.pathname
        }),
        keepalive: true
    }).catch(function() {});
})();
</script>
'''


def _strip_analytics_block(html: str) -> str:
    """Remove the BinaApp analytics <script> block from generated HTML.

    Idempotent — returns the input unchanged when the block is absent.
    Matches the marker comment injected by run_website_generation,
    generate_simple, and generate_style_variation.
    """
    if not html or "BinaApp Analytics" not in html:
        return html
    return _ANALYTICS_BLOCK_RE.sub("", html)


def _website_analytics_enabled(website_id: Optional[str]) -> bool:
    """Look up websites.analytics_enabled by website UUID.

    Returns True (analytics on) when the row is missing, the column does
    not exist yet (migration 038 not run), or any other lookup error
    occurs — fail-open so a DB hiccup never silently disables a
    merchant's analytics or silently leaks data they opted out of.
    """
    if not website_id or not supabase:
        return True
    try:
        resp = (
            supabase.table("websites")
            .select("analytics_enabled")
            .eq("id", website_id)
            .limit(1)
            .execute()
        )
        if not resp.data:
            return True
        # Treat None / missing column as enabled (default true at DB level)
        return resp.data[0].get("analytics_enabled", True) is not False
    except Exception as e:
        logger.warning(f"[analytics] website_id lookup failed for {website_id}: {e}")
        return True


async def run_website_generation(job_id: str, description: str, language: str, user_id: str):
    """Background task to generate website - runs async"""
    try:
        logger.info(f"🚀 Starting background generation for job {job_id[:8]}")

        # Update progress: 10%
        await save_job_to_supabase(job_id, {
            "status": "processing",
            "progress": 10,
            "description": description,
            "language": language,
            "user_id": user_id
        })

        # Detect business type
        business_type = detect_business_type(description)
        logger.info(f"📋 Detected: {business_type}")

        # Get stock images
        stock_images = get_stock_images(description)

        # Update progress: 20%
        await save_job_to_supabase(job_id, {
            "status": "processing",
            "progress": 20
        })

        # STEP 1: Generate AI Images (if available)
        logger.info("🎨 STEP 1: Generating images...")
        ai_images = None

        if STABILITY_API_KEY:
            ai_images = await generate_all_images(description)

        hero_img = ai_images['hero'] if ai_images else stock_images['hero']
        gallery_imgs = ai_images['gallery'] if ai_images else stock_images['gallery']

        # Update progress: 30%
        await save_job_to_supabase(job_id, {
            "status": "processing",
            "progress": 30
        })

        # Define 3 style variations
        styles_config = [
            {
                "name": "modern",
                "display_name": "Modern",
                "description": "Vibrant gradients (purple to blue), glassmorphism effects, rounded corners",
                "colors": "purple-600, blue-500, gradient backgrounds",
                "font": "bold, modern sans-serif",
                "progress_percent": 40
            },
            {
                "name": "minimal",
                "display_name": "Minimal",
                "description": "Clean white background, lots of whitespace, simple black text",
                "colors": "white, black, gray-100, one accent color",
                "font": "thin, elegant, light weight",
                "progress_percent": 65
            },
            {
                "name": "bold",
                "display_name": "Bold",
                "description": "Dark theme with black/dark gray background, large impactful typography",
                "colors": "black, dark gray, neon cyan/pink accents",
                "font": "extra bold, uppercase headings",
                "progress_percent": 90
            }
        ]

        generated_styles = []

        # STEP 2 & 3: Generate each style variation
        for style in styles_config:
            logger.info(f"🎨 Generating {style['display_name']} style...")

            # Update progress
            await save_job_to_supabase(job_id, {
                "status": "processing",
                "progress": style["progress_percent"]
            })

            gallery_urls = gallery_imgs if isinstance(gallery_imgs, list) else [gallery_imgs] * 4

            # DeepSeek generates HTML structure
            deepseek_prompt = f"""Create a stunning {style['display_name']} website for: {description}

DESIGN STYLE: {style['description']}
COLORS: {style['colors']}
TYPOGRAPHY: {style['font']}

Business Type: {business_type}

Use these placeholders:
- [BUSINESS_NAME], [BUSINESS_TAGLINE], [ABOUT_TEXT]
- [SERVICE_1_TITLE], [SERVICE_1_DESC]
- [SERVICE_2_TITLE], [SERVICE_2_DESC]
- [SERVICE_3_TITLE], [SERVICE_3_DESC]
- [CTA_TEXT], [FOOTER_TEXT]

IMAGES (use these EXACT URLs - each gallery image is DIFFERENT):
- Hero: {hero_img}
- Gallery 1: {gallery_urls[0] if len(gallery_urls) > 0 else hero_img}
- Gallery 2: {gallery_urls[1] if len(gallery_urls) > 1 else hero_img}
- Gallery 3: {gallery_urls[2] if len(gallery_urls) > 2 else hero_img}
- Gallery 4: {gallery_urls[3] if len(gallery_urls) > 3 else hero_img}

Requirements:
1. <!DOCTYPE html> with <script src="https://cdn.tailwindcss.com"></script>
2. Mobile responsive
3. Sections: Header, Hero, About, Services (3 cards), Gallery (4 DIFFERENT images), Contact, Footer
4. Do NOT write a WhatsApp link, phone number or email address anywhere. Contact CTAs are injected after generation from the merchant's real details; an example number here ships as a live button to a stranger.

Output ONLY complete HTML."""

            html_structure = await call_deepseek(deepseek_prompt)

            if not html_structure:
                logger.warning(f"🔷 DeepSeek failed for {style['name']}, skipping...")
                continue

            html_structure = extract_html(html_structure)

            # Qwen improves content
            qwen_prompt = f"""Replace ALL placeholders with {'Malaysian-friendly' if language == 'ms' else 'English'} content.

Business: {description}
Style: {style['display_name']}

REPLACE:
- [BUSINESS_NAME] → Business name
- [BUSINESS_TAGLINE] → Catchy tagline
- [ABOUT_TEXT] → About us (2-3 sentences)
- [SERVICE_1_TITLE], [SERVICE_1_DESC] → Service 1
- [SERVICE_2_TITLE], [SERVICE_2_DESC] → Service 2
- [SERVICE_3_TITLE], [SERVICE_3_DESC] → Service 3
- [CTA_TEXT] → Call to action
- [FOOTER_TEXT] → Footer tagline

DO NOT change image URLs. Keep them exactly as they are.

HTML:
{html_structure}

Output ONLY improved HTML."""

            final_html = await call_qwen(qwen_prompt)

            if final_html:
                final_html = extract_html(final_html)
            else:
                final_html = html_structure

            # Add analytics script (cookieless, DNT-aware — shared constant)
            if '</body>' in final_html:
                final_html = insert_before_body(final_html, f'{ANALYTICS_TRACKING_SNIPPET}')

            # Inject attribution footer for non-white-label merchants
            final_html = _inject_attribution_footer(
                final_html, white_label=await _has_white_label(user_id)
            )
            # The preview must be the page that will be published: the same
            # structural repair /api/publish runs (a hero <section> the model
            # closed with </header> otherwise swallows the whole page in the
            # preview until publish time).
            from app.services.html_repair import repair_html as _repair_html
            final_html, _ = _repair_html(final_html, context="generate")

            generated_styles.append({
                "style": style['name'],
                "name": style['display_name'],
                "description": style['description'],
                "html": final_html
            })

            logger.info(f"✅ {style['display_name']} style complete!")

        # Save completed job
        await save_job_to_supabase(job_id, {
            "status": "completed",
            "progress": 100,
            "html": generated_styles[0]["html"] if generated_styles else None,
            "styles": json.dumps(generated_styles)  # Store as JSON
        })

        # Increment usage
        increment_usage(user_id)

        logger.info(f"✅ Job {job_id[:8]} COMPLETE! {len(generated_styles)} styles")

    except Exception as e:
        logger.error(f"❌ Job {job_id[:8]} FAILED: {e}")
        import traceback
        logger.error(traceback.format_exc())

        # Save error to Supabase
        await save_job_to_supabase(job_id, {
            "status": "failed",
            "error": str(e)
        })


@app.get("/api/generate/status/{job_id}")
async def get_generation_status(job_id: str):
    """Check job status - called by frontend polling"""

    poll_timestamp = datetime.now().isoformat()
    logger.info(f"📊 Status poll for job: {job_id[:8]}... at {poll_timestamp}")
    note_status_poll(job_id)  # an open create page; see site_ready_email

    job = await get_job_from_supabase(job_id)

    # DEBUG: Log raw Supabase response
    logger.info(f"🔍 DEBUG: Raw Supabase response for {job_id[:8]}: status={job.get('status') if job else 'None'}, progress={job.get('progress') if job else 'None'}, updated_at={job.get('updated_at') if job else 'None'}")

    if not job:
        logger.warning(f"❌ Job not found in Supabase: {job_id[:8]}")
        return JSONResponse(
            status_code=404,
            content={
                "success": False,
                "status": "not_found",
                "error": "Job not found"
            }
        )

    # A job whose worker died (redeploy, crash) stops getting heartbeats;
    # fail it now so the page shows "Sila cuba lagi" + retry instead of
    # polling a row that will never move.
    try:
        from app.services.generation_heartbeat import JOB_INTERRUPTED_ERROR, fail_stale_job, job_is_stale
        if job_is_stale(job) and await fail_stale_job(job_id):
            job = {**job, "status": "failed", "error": JOB_INTERRUPTED_ERROR}
    except Exception as _stale_err:
        logger.warning(f"⏱️ Stale-job check skipped for {job_id[:8]}: {_stale_err}")

    job_status = job.get("status", "unknown")
    job_progress = job.get("progress", 0)
    job_html = job.get("html")
    job_error = job.get("error")

    logger.info(f"   Job {job_id[:8]}: status={job_status}, progress={job_progress}%, html={len(job_html) if job_html else 0} chars")

    # Parse styles/variants JSON if completed
    styles = None
    variants = None

    if job_status == "completed":
        # Try to get styles from job
        if job.get("styles"):
            try:
                styles = json.loads(job["styles"]) if isinstance(job["styles"], str) else job["styles"]
            except Exception:
                styles = None
            # The stashed request body (multi-style previews) is server-side
            # state for /api/generate/refine, never part of the response.
            if isinstance(styles, list):
                styles = [
                    {k: v for k, v in item.items() if k not in ("_request", "prompt")} if isinstance(item, dict) else item
                    for item in styles
                ]

        # Try to get variants from job
        if job.get("variants"):
            try:
                variants = json.loads(job["variants"]) if isinstance(job["variants"], str) else job["variants"]
            except Exception:
                variants = None

        # CRITICAL FIX: If we have HTML but no variants/styles, create a single variant
        # This ensures the frontend always gets data in the expected format
        if job_html and not variants and not styles:
            variants = [{
                "style": "modern",
                "html": job_html,
                "thumbnail": None,
                "social_preview": None
            }]
            logger.info(f"   Created single variant from HTML for job {job_id[:8]}")

    # The visual gate's verdict and the mobile screenshot it took, for the
    # create page's preview-before-publish step.
    _vg = None
    _items_check = None
    try:
        _validation = job.get("validation")
        if isinstance(_validation, str):
            _validation = json.loads(_validation)
        _vg_full = (_validation or {}).get("visual_gate") if isinstance(_validation, dict) else None
        if isinstance(_vg_full, dict):
            _vg = {
                "passed": _vg_full.get("passed"), "summary": _vg_full.get("summary"), "attempt": _vg_full.get("attempt"),
                "fixes": _vg_full.get("fixes") or [], "preview_mobile_url": _vg_full.get("preview_mobile_url"),
                "failed_checks": [c.get("name") for c in (_vg_full.get("checks") or []) if isinstance(c, dict) and not c.get("ok")],
            }
        # A page that lacks one of the merchant's items is not a pass,
        # whatever the rendering checks said.
        _items_check = (_validation or {}).get("merchant_items") if isinstance(_validation, dict) else None
        if isinstance(_items_check, dict) and _items_check.get("ok") is False:
            _vg = _vg or {"summary": "", "attempt": None, "fixes": [], "preview_mobile_url": None, "failed_checks": []}
            _vg["passed"] = False
            _vg["failed_checks"] = list(_vg.get("failed_checks") or []) + ["merchant_items"]
            _vg["summary"] = "FAIL merchant_items({})".format(
                len(_items_check.get("missing") or []) + len(_items_check.get("missing_price") or [])
            )
    except Exception as _vg_err:
        logger.warning(f"👁️ Could not read the visual gate for {job_id[:8]}: {_vg_err}")

    response = {
        "success": True,
        "status": job_status,
        "progress": job_progress,
        "html": job_html if job_status == "completed" else None,
        "visual_gate": _vg,
        "merchant_items": _items_check if isinstance(_items_check, dict) else None,
        "preview_mobile_url": (_vg or {}).get("preview_mobile_url"),
        "styles": styles if job_status == "completed" else None,
        "variants": variants if job_status == "completed" else None,  # Frontend expects this!
        "error": job_error,
        "job_id": job_id,
        "polled_at": poll_timestamp,  # DEBUG: Track when this was polled
        "updated_at": job.get("updated_at") if job else None  # DEBUG: Track DB update time
    }
    # While the pictures are still being drawn: the page with tidy
    # placeholders (preview_html), to look at, not to publish. Once
    # completed: how many pictures will still be added (images_late).
    response.update(build_preview.status_fields(job_id, job_status))

    if job_status == "completed":
        logger.info(f"✅ Returning COMPLETED status for job {job_id[:8]} with {len(variants) if variants else 0} variants")
    else:
        logger.info(f"📊 Returning status for job {job_id[:8]}: {job_status}, progress={job_progress}%")

    return response


def _desc_has_word(desc_lower: str, word: str) -> bool:
    """Whole-word keyword check — substring matching misclassified
    businesses ('cat' in "catering", 'hair' in "chair", 'nasi' in
    "penasihat") and produced images that didn't match the business."""
    return bool(re.search(rf"\b{re.escape(word)}\b", desc_lower))


def detect_business_type(desc: str) -> str:
    desc_lower = desc.lower()

    if any(_desc_has_word(desc_lower, w) for w in ['salon', 'hair', 'beauty', 'spa', 'nail', 'makeup']):
        return 'beauty_salon'
    elif any(_desc_has_word(desc_lower, w) for w in ['restaurant', 'cafe', 'food', 'makan', 'nasi', 'kedai makan', 'catering']):
        return 'restaurant'
    elif any(_desc_has_word(desc_lower, w) for w in ['pet', 'kucing', 'cat', 'dog', 'anjing', 'haiwan']):
        return 'pet_shop'
    elif any(_desc_has_word(desc_lower, w) for w in ['gym', 'fitness', 'workout']):
        return 'fitness'
    elif any(_desc_has_word(desc_lower, w) for w in ['clinic', 'doctor', 'medical', 'klinik']):
        return 'clinic'
    elif any(_desc_has_word(desc_lower, w) for w in ['photo', 'photographer', 'photography', 'wedding']):
        return 'photography'
    elif any(_desc_has_word(desc_lower, w) for w in ['shop', 'store', 'kedai', 'boutique']):
        return 'retail'
    else:
        return 'general_business'


def get_stock_images(desc: str) -> dict:
    business_type = detect_business_type(desc)

    image_keywords = {
        'beauty_salon': 'salon',
        'restaurant': 'restaurant',
        'pet_shop': 'pet-store',
        'fitness': 'gym',
        'clinic': 'clinic',
        'photography': 'photography-studio',
        'retail': 'retail-store',
        'general_business': 'office'
    }

    keyword = image_keywords.get(business_type, 'business')

    return {
        'hero': 'https://images.unsplash.com/photo-1560472354-b33ff0c44a43?w=1200&h=600&fit=crop',
        'gallery': [
            f'https://source.unsplash.com/600x400/?{keyword},1',
            f'https://source.unsplash.com/600x400/?{keyword},2',
            f'https://source.unsplash.com/600x400/?{keyword},3',
            f'https://source.unsplash.com/600x400/?{keyword},4'
        ]
    }


def get_image_prompts_by_business_type(description: str) -> dict:
    """Generate appropriate image prompts based on business type to avoid wrong images"""

    desc_lower = description.lower()

    # PHOTOGRAPHY / PHOTOGRAPHER
    if any(_desc_has_word(desc_lower, w) for w in ["photo", "photographer", "photography", "wedding photo", "gambar", "jurugambar"]):
        return {
            "hero": "Professional wedding photographer capturing couple moment, romantic sunset, DSLR camera, artistic photography",
            "gallery": "Beautiful bride and groom wedding portrait, elegant dress, romantic lighting, professional photography"
        }

    # RESTAURANT / FOOD
    elif any(_desc_has_word(desc_lower, w) for w in ["restaurant", "food", "nasi", "makan", "cafe", "kedai makan", "makanan", "ayam", "ikan", "mee", "roti"]):
        return {
            "hero": "Malaysian restaurant interior, warm lighting, welcoming atmosphere, dining tables",
            "gallery": "Malaysian food nasi kandar with curry, delicious food photography, authentic Malaysian cuisine"
        }

    # FASHION / CLOTHING
    elif any(_desc_has_word(desc_lower, w) for w in ["fashion", "clothing", "baju", "shirt", "boutique", "pakaian", "dress"]):
        return {
            "hero": "Modern fashion boutique interior, clothing displays, elegant design, shopping atmosphere",
            "gallery": "Premium clothing on mannequin, professional fashion product photography, boutique display"
        }

    # SALON / BEAUTY
    elif any(_desc_has_word(desc_lower, w) for w in ["salon", "beauty", "spa", "hair", "kecantikan", "rambut", "haircut"]):
        return {
            "hero": "Modern beauty salon interior, styling chairs, mirrors, professional hair salon equipment",
            "gallery": "Professional hairstylist cutting hair, salon service, beauty treatment"
        }

    # WATCH / JEWELRY
    elif any(_desc_has_word(desc_lower, w) for w in ["watch", "jam", "jewelry", "barang kemas", "timepiece"]):
        return {
            "hero": "Luxury watch store display, elegant showcase, premium timepieces, jewelry store interior",
            "gallery": "Luxury silver wristwatch, professional product photography, elegant timepiece"
        }

    # GYM / FITNESS
    elif any(_desc_has_word(desc_lower, w) for w in ["gym", "fitness", "workout", "exercise", "gim", "senaman"]):
        return {
            "hero": "Modern gym interior, fitness equipment, workout space, professional training facility",
            "gallery": "Person working out at gym, fitness training, exercise equipment, athletic photography"
        }

    # BAKERY / PASTRY
    elif any(_desc_has_word(desc_lower, w) for w in ["bakery", "cake", "pastry", "kek", "roti", "donut", "bread"]):
        return {
            "hero": "Artisan bakery interior, fresh bread display, warm lighting, cozy bakery atmosphere",
            "gallery": "Fresh baked pastries and cakes, food photography, delicious bakery products"
        }

    # DEFAULT / GENERIC BUSINESS
    else:
        business_name = description.split(',')[0].strip()[:30]
        return {
            "hero": "Professional business interior, modern office, welcoming atmosphere, commercial space",
            "gallery": "Professional service and products, quality business, commercial photography"
        }


def upload_to_cloudinary(image_bytes: bytes, folder: str = "binaapp") -> Optional[str]:
    """Upload image bytes to Cloudinary, return URL"""
    if not CLOUDINARY_CLOUD_NAME:
        return None

    try:
        result = cloudinary.uploader.upload(
            image_bytes,
            folder=folder,
            resource_type="image"
        )
        url = result.get('secure_url')
        logger.info(f"☁️ Cloudinary uploaded: {url[:60]}...")
        return url
    except Exception as e:
        logger.error(f"☁️ Cloudinary upload failed: {e}")
        return None


async def generate_stability_image(item_name: str, business_type: str = "") -> Optional[str]:
    """
    Generate image using Stability AI with smart Malaysian prompts.
    Upload to Cloudinary and return URL.

    Args:
        item_name: Name of menu item, product, or service
        business_type: Type of business (restaurant, salon, etc.)

    Returns:
        Cloudinary URL of generated image, or None if failed
    """
    if not STABILITY_API_KEY:
        logger.info("🎨 STABILITY - No API key")
        return None

    try:
        # GET SMART PROMPT for Malaysian context
        prompt = get_smart_stability_prompt(item_name, business_type)
        logger.info(f"🎨 STABILITY - Item: {item_name}")
        logger.info(f"🎨 STABILITY - Smart prompt: {prompt[:80]}...")

        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(
                "https://api.stability.ai/v2beta/stable-image/generate/core",
                headers={
                    "Authorization": f"Bearer {STABILITY_API_KEY}",
                    "Accept": "image/*"
                },
                files={"none": ''},
                data={
                    "prompt": prompt,
                    "negative_prompt": (
                        "text, letters, words, writing, typography, caption, "
                        "watermark, signature, logo, signage, label, "
                        "blurry, low quality, cartoon, anime, sketch, drawing, "
                        "illustration, 3d render"
                    ),
                    "output_format": "png",
                    "aspect_ratio": "16:9"
                }
            )

            if response.status_code == 200:
                image_bytes = response.content

                # Upload to Cloudinary
                cloudinary_url = upload_to_cloudinary(image_bytes, folder="binaapp")

                if cloudinary_url:
                    logger.info(f"🎨 STABILITY - ✅ Uploaded: {cloudinary_url[:60]}...")
                    return cloudinary_url
                else:
                    logger.warning("🎨 STABILITY - ⚠️ Cloudinary failed")
                    # Return fallback stock image instead of base64
                    return get_fallback_image(item_name)
            else:
                logger.error(f"🎨 STABILITY - ❌ Failed: {response.status_code}")
                return get_fallback_image(item_name)

    except Exception as e:
        logger.error(f"🎨 STABILITY - ❌ Error: {e}")
        return get_fallback_image(item_name)


async def generate_all_images(desc: str) -> Optional[dict]:
    """
    Generate ONLY 2 images (hero + 1 gallery) to avoid timeout.
    Uses business-type-specific prompts to avoid wrong images (e.g., food for photography).

    REDUCED: 4 images → 2 images for speed
    With 30-second timeout per image = max 60 seconds total

    Args:
        desc: Business description

    Returns:
        Dict with 'hero' and 'gallery' images (gallery will have duplicates of the 1 image)
    """
    business_type = detect_business_type(desc)

    logger.info("=" * 60)
    logger.info("🎨 IMAGE GENERATION START")
    logger.info(f"   Business: {desc[:50]}...")
    logger.info(f"   Type: {business_type}")
    logger.info("=" * 60)

    images = {
        'hero': None,
        'gallery': []
    }

    # 🎯 GET BUSINESS-SPECIFIC PROMPTS (prevents wrong images)
    prompts = get_image_prompts_by_business_type(desc)
    hero_prompt = prompts["hero"]
    gallery_prompt = prompts["gallery"]

    # 🚀 GENERATE ONLY 2 IMAGES IN PARALLEL with 30s timeout each
    logger.info("🚀 Generating 2 images IN PARALLEL (hero + 1 gallery)...")
    logger.info(f"   Hero prompt: {hero_prompt[:60]}...")
    logger.info(f"   Gallery prompt: {gallery_prompt[:60]}...")

    start_time = asyncio.get_event_loop().time()

    try:
        # Wrap each generation with timeout - using BUSINESS-SPECIFIC PROMPTS
        hero_task = asyncio.wait_for(
            generate_stability_image(hero_prompt, business_type),
            timeout=30.0
        )
        gallery_task = asyncio.wait_for(
            generate_stability_image(gallery_prompt, business_type),
            timeout=30.0
        )

        results = await asyncio.gather(
            hero_task,
            gallery_task,
            return_exceptions=True
        )

        elapsed = asyncio.get_event_loop().time() - start_time
        logger.info(f"⏱️  Generation completed in {elapsed:.1f}s")

        hero_image = results[0] if not isinstance(results[0], Exception) else None
        gallery_image = results[1] if not isinstance(results[1], Exception) else None

        # Log results
        if isinstance(results[0], asyncio.TimeoutError):
            logger.warning("⏱️  Hero image TIMEOUT (30s)")
        elif isinstance(results[0], Exception):
            logger.error(f"❌ Hero error: {results[0]}")

        if isinstance(results[1], asyncio.TimeoutError):
            logger.warning("⏱️  Gallery image TIMEOUT (30s)")
        elif isinstance(results[1], Exception):
            logger.error(f"❌ Gallery error: {results[1]}")

    except Exception as e:
        logger.error(f"🚀 Parallel generation failed: {e}")
        hero_image = None
        gallery_image = None

    # Handle hero image
    if hero_image:
        images['hero'] = hero_image
        logger.info("✅ Hero image generated")
    else:
        # Use stock image as fallback
        stock_images = get_stock_images(desc)
        images['hero'] = stock_images['hero']
        logger.warning("⚠️  Hero image - using stock fallback")

    # Handle gallery image - use the 1 image for all 3 slots
    if gallery_image:
        images['gallery'] = [gallery_image, gallery_image, gallery_image]
        logger.info("✅ Gallery image generated (reusing for 3 slots)")
    else:
        # Fallback: reuse hero for all gallery slots
        images['gallery'] = [images['hero'], images['hero'], images['hero']]
        logger.warning("⚠️  Gallery - using hero as fallback for all slots")

    logger.info("=" * 60)
    logger.info("🎨 IMAGE GENERATION COMPLETE")
    logger.info("   Generated: 1 hero + 1 gallery (reused 3x)")
    logger.info(f"   Total time: {asyncio.get_event_loop().time() - start_time:.1f}s")
    logger.info("=" * 60)

    return images


async def generate_menu_images(menu_items: list, business_type: str = "restaurant") -> dict:
    """
    Generate unique images for each menu item IN PARALLEL with smart Malaysian prompts.
    Returns dict mapping item name to image URL.

    PARALLEL GENERATION = MUCH FASTER

    Args:
        menu_items: List of menu item names or dicts with 'name' key
        business_type: Type of business (restaurant, salon, etc.)

    Returns:
        Dictionary mapping item names to image URLs
    """
    images = {}

    # Extract all item names
    item_names = [
        item.get("name", "") if isinstance(item, dict) else str(item)
        for item in menu_items
    ]

    logger.info(f"🚀 Generating {len(item_names)} menu images IN PARALLEL...")

    # 🚀 GENERATE ALL MENU IMAGES IN PARALLEL
    try:
        results = await asyncio.gather(
            *[generate_stability_image(name, business_type) for name in item_names],
            return_exceptions=True
        )

        # Map results back to item names
        for item_name, result in zip(item_names, results):
            if result and not isinstance(result, Exception):
                images[item_name] = result
                logger.info(f"🎨 ✅ {item_name}")
            else:
                # Fallback to stock image
                images[item_name] = get_fallback_image(item_name)
                logger.warning(f"🎨 ⚠️ {item_name} → Using fallback")

    except Exception as e:
        logger.error(f"🚀 Parallel menu generation failed: {e}")
        # Fallback: use stock images for all
        for item_name in item_names:
            images[item_name] = get_fallback_image(item_name)

    logger.info(f"🚀 Menu images complete IN PARALLEL! Generated {len(images)} items")
    return images


async def call_deepseek(prompt: str) -> Optional[str]:
    """Call DeepSeek V3.2 API"""
    if not DEEPSEEK_API_KEY:
        return None

    try:
        logger.info("🔷 DEEPSEEK - Calling API...")

        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                "https://api.deepseek.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": DEEPSEEK_MODEL,
                    "messages": [
                        {"role": "system", "content": "You are an expert web developer. Output only valid HTML code."},
                        {"role": "user", "content": prompt}
                    ],
                    "max_tokens": 8000,
                    "temperature": 0.8
                }
            )

            if response.status_code == 200:
                content = response.json()["choices"][0]["message"]["content"]
                logger.info(f"🔷 DEEPSEEK - ✅ Success ({len(content)} chars)")
                return content
            else:
                logger.error(f"🔷 DEEPSEEK - ❌ Failed: {response.status_code}")
                return None

    except Exception as e:
        logger.error(f"🔷 DEEPSEEK - ❌ Error: {e}")
        return None


async def call_qwen(prompt: str) -> Optional[str]:
    """Call Qwen API"""
    if not QWEN_API_KEY:
        return None

    try:
        logger.info("🟡 QWEN - Calling API...")

        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(
                "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {QWEN_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": "qwen3.7-plus",
                    "enable_thinking": False,
                    "messages": [
                        {"role": "system", "content": "You are a Malaysian copywriter. Output only valid HTML code."},
                        {"role": "user", "content": prompt}
                    ],
                    "max_tokens": 8000,
                    "temperature": 0.7
                }
            )

            if response.status_code == 200:
                content = response.json()["choices"][0]["message"]["content"]
                logger.info(f"🟡 QWEN - ✅ Success ({len(content)} chars)")
                return content
            else:
                logger.error(f"🟡 QWEN - ❌ Failed: {response.status_code}")
                return None

    except Exception as e:
        logger.error(f"🟡 QWEN - ❌ Error: {e}")
        return None


async def call_qwen_turbo(prompt: str) -> Optional[str]:
    """Call Qwen-Turbo for fast responses (ideal for editor use)"""
    if not QWEN_API_KEY:
        return None

    try:
        logger.info("⚡ QWEN-TURBO - Calling API...")

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {QWEN_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": "qwen-turbo",  # TURBO = fastest model!
                    "messages": [
                        {"role": "user", "content": prompt}
                    ],
                    "temperature": 0.3,  # Lower for more predictable edits
                    "max_tokens": 8000
                }
            )

            if response.status_code == 200:
                content = response.json()["choices"][0]["message"]["content"]
                logger.info(f"⚡ QWEN-TURBO - ✅ Success ({len(content)} chars)")
                return content
            else:
                logger.error(f"⚡ QWEN-TURBO - ❌ Failed: {response.status_code}")
                return None

    except Exception as e:
        logger.error(f"⚡ QWEN-TURBO - ❌ Error: {e}")
        return None


def extract_html(text: str) -> str:
    if not text:
        return ""

    patterns = [
        r'```html\s*([\s\S]*?)\s*```',
        r'```\s*([\s\S]*?)\s*```',
        r'<!DOCTYPE[\s\S]*</html>',
        r'<html[\s\S]*</html>'
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            html = match.group(1) if '```' in pattern else match.group(0)
            return html.strip()

    if '<' in text and '>' in text:
        return text.strip()

    return text


@app.post("/api/generate-simple")
async def generate_simple(request: GenerateRequest, http_request: Request):
    """3-Step AI Pipeline with 3 Style Variations (legacy; no live caller).

    Same rule as /api/generate/start: the caller comes from the Bearer
    token, and the body's user_id/email are ignored (an email in the body
    used to unlock the founder bypass)."""
    from app.services import generation_access as _access

    identity = await _access.resolve_identity(http_request.headers, {"user_id": request.user_id})
    if identity is None:
        return _auth_required_response()
    _ip = _access.client_ip(http_request.headers, http_request.client.host if http_request.client else None)
    _is_admin_caller = bool(identity.authenticated and await sub_service._is_admin(identity.user_id))
    _rate = _access.check_rate(identity, _ip, is_admin=_is_admin_caller)
    if not _rate.allowed:
        return JSONResponse(status_code=_rate.status, content=_rate.response_content(),
                            headers={"Retry-After": str(_rate.retry_after)})

    session_id = str(uuid.uuid4())[:8]

    desc = request.business_description or request.description or ""
    user_id = identity.user_id
    user_email = identity.email

    if not desc:
        return JSONResponse(status_code=400, content={"success": False, "error": "Description required"})
    _access.record_start(identity, _ip)

    # Legacy in-memory 3/day guard — anonymous/guest traffic only. Logged-in
    # users are governed by the subscription system (websites_limit, admin
    # bypass), which /api/v1/subscription/check-limit already reports on; a
    # paying user must never be 429'd by the free-tier counter.
    if not user_id or user_id in ("anonymous", "demo-user", "guest"):
        rate_limit = check_rate_limit(user_id, user_email)
        if not rate_limit["allowed"]:
            return JSONResponse(
                status_code=429,
                content={
                    "success": False,
                    "error": "Daily limit reached",
                    "message": f"You've used all {FREE_LIMIT} free generations today!",
                    "usage": rate_limit
                }
            )

    # Initialize progress
    generation_progress[session_id] = {
        "percent": 5,
        "step": "Analyzing your business description...",
        "steps_completed": []
    }

    logger.info("=" * 70)
    logger.info("🌐 WEBSITE GENERATION - 3 STYLE VARIATIONS")
    logger.info(f"   Session: {session_id}")
    logger.info(f"   Business: {desc[:60]}...")
    logger.info("=" * 70)

    try:
        business_type = detect_business_type(desc)
        logger.info(f"📋 Detected: {business_type}")

        stock_images = get_stock_images(desc)

        # Update progress
        generation_progress[session_id] = {
            "percent": 10,
            "step": "Generating AI images...",
            "steps_completed": ["Analyzing your business description..."]
        }

        # STEP 1: Generate AI Images (once, reuse for all styles)
        logger.info("")
        logger.info("🎨 STEP 1: Stability AI + Cloudinary...")
        ai_images = None

        if STABILITY_API_KEY:
            ai_images = await generate_all_images(desc)
            if ai_images:
                logger.info("🎨 STEP 1 - ✅ Complete")

        hero_img = ai_images['hero'] if ai_images else stock_images['hero']
        gallery_imgs = ai_images['gallery'] if ai_images else stock_images['gallery']

        # Update progress
        generation_progress[session_id] = {
            "percent": 25,
            "step": "Generating Modern style...",
            "steps_completed": [
                "Analyzing your business description...",
                "Generating AI images..."
            ]
        }

        # Define 3 style variations
        styles_config = [
            {
                "name": "modern",
                "display_name": "Modern",
                "description": "Vibrant gradients (purple to blue), glassmorphism effects, rounded corners, bold shadows, smooth animations",
                "colors": "purple-600, blue-500, gradient backgrounds",
                "font": "bold, modern sans-serif",
                "progress_percent": 25
            },
            {
                "name": "minimal",
                "display_name": "Minimal",
                "description": "Clean white background, lots of whitespace, simple black text, thin borders, subtle shadows, elegant simplicity",
                "colors": "white, black, gray-100, one accent color",
                "font": "thin, elegant, light weight",
                "progress_percent": 50
            },
            {
                "name": "bold",
                "display_name": "Bold",
                "description": "Dark theme with black/dark gray background, large impactful typography, neon accent colors, strong contrast",
                "colors": "black, dark gray, neon cyan/pink accents",
                "font": "extra bold, uppercase headings",
                "progress_percent": 75
            }
        ]

        generated_styles = []

        # STEP 2 & 3: Generate each style variation
        for style in styles_config:
            # Update progress for each style
            generation_progress[session_id]["percent"] = style["progress_percent"]
            generation_progress[session_id]["step"] = f"Generating {style['display_name']} style..."
            logger.info(f"🎨 Generating {style['display_name'].upper()} style...")

            # Use actual gallery images (not all same)
            gallery_urls = gallery_imgs if isinstance(gallery_imgs, list) else [gallery_imgs] * 4

            # STEP 2: DeepSeek generates HTML structure
            logger.info(f"🔷 DeepSeek generating {style['name']} HTML...")

            deepseek_prompt = f"""Create a stunning {style['display_name']} website for: {desc}

DESIGN STYLE: {style['description']}
COLORS: {style['colors']}
TYPOGRAPHY: {style['font']}

Business Type: {business_type}

Use these placeholders:
- [BUSINESS_NAME], [BUSINESS_TAGLINE], [ABOUT_TEXT]
- [SERVICE_1_TITLE], [SERVICE_1_DESC]
- [SERVICE_2_TITLE], [SERVICE_2_DESC]
- [SERVICE_3_TITLE], [SERVICE_3_DESC]
- [CTA_TEXT], [FOOTER_TEXT]

IMAGES (use these EXACT URLs - each gallery image is DIFFERENT):
- Hero: {hero_img}
- Gallery 1: {gallery_urls[0] if len(gallery_urls) > 0 else hero_img}
- Gallery 2: {gallery_urls[1] if len(gallery_urls) > 1 else hero_img}
- Gallery 3: {gallery_urls[2] if len(gallery_urls) > 2 else hero_img}
- Gallery 4: {gallery_urls[3] if len(gallery_urls) > 3 else hero_img}

CRITICAL: Each gallery image URL is DIFFERENT. Do NOT use the same URL for all images.

Requirements:
1. <!DOCTYPE html> with <script src="https://cdn.tailwindcss.com"></script>
2. Mobile responsive
3. Sections: Header, Hero, About, Services (3 cards), Gallery (4 DIFFERENT images), Contact, Footer
4. Do NOT write a WhatsApp link, phone number or email address anywhere. Contact CTAs are injected after generation from the merchant's real details; an example number here ships as a live button to a stranger.

Output ONLY complete HTML."""

            html_structure = await call_deepseek(deepseek_prompt)

            if not html_structure:
                logger.warning(f"🔷 DeepSeek failed for {style['name']}, skipping...")
                continue

            html_structure = extract_html(html_structure)

            # Update progress
            generation_progress[session_id]["step"] = f"Improving {style['display_name']} content..."

            # STEP 3: Qwen improves content
            logger.info(f"🟡 Qwen improving {style['name']} content...")

            qwen_prompt = f"""Replace ALL placeholders with Malaysian-friendly content.

Business: {desc}
Style: {style['display_name']}

REPLACE:
- [BUSINESS_NAME] → Business name
- [BUSINESS_TAGLINE] → Catchy tagline
- [ABOUT_TEXT] → About us (2-3 sentences)
- [SERVICE_1_TITLE], [SERVICE_1_DESC] → Service 1
- [SERVICE_2_TITLE], [SERVICE_2_DESC] → Service 2
- [SERVICE_3_TITLE], [SERVICE_3_DESC] → Service 3
- [CTA_TEXT] → Call to action
- [FOOTER_TEXT] → Footer tagline

DO NOT change image URLs. Keep them exactly as they are.

HTML:
{html_structure}

Output ONLY improved HTML."""

            final_html = await call_qwen(qwen_prompt)

            if final_html:
                final_html = extract_html(final_html)
            else:
                final_html = html_structure

            # Add analytics script (cookieless, DNT-aware — shared constant)
            if '</body>' in final_html:
                final_html = insert_before_body(final_html, f'{ANALYTICS_TRACKING_SNIPPET}')

            # Inject attribution footer for non-white-label merchants
            final_html = _inject_attribution_footer(
                final_html, white_label=await _has_white_label(user_id)
            )
            # The preview must be the page that will be published: the same
            # structural repair /api/publish runs (a hero <section> the model
            # closed with </header> otherwise swallows the whole page in the
            # preview until publish time).
            from app.services.html_repair import repair_html as _repair_html
            final_html, _ = _repair_html(final_html, context="generate")

            generated_styles.append({
                "style": style['name'],
                "name": style['display_name'],
                "description": style['description'],
                "html": final_html
            })

            # Update completed steps
            generation_progress[session_id]["steps_completed"].append(f"Generating {style['display_name']} style...")

            logger.info(f"✅ {style['display_name']} style complete!")

        # Final progress update
        generation_progress[session_id] = {
            "percent": 100,
            "step": "Complete!",
            "steps_completed": [
                "Analyzing your business description...",
                "Generating AI images...",
                "Generating Modern style...",
                "Generating Minimal style...",
                "Generating Bold style..."
            ]
        }

        # Increment usage (founders bypass)
        increment_usage(user_id, user_email)

        # Clean up progress after a delay
        async def cleanup_progress():
            await asyncio.sleep(60)
            generation_progress.pop(session_id, None)

        asyncio.create_task(cleanup_progress())

        logger.info(f"✅ GENERATION COMPLETE! {len(generated_styles)} styles")

        if not generated_styles:
            return JSONResponse(status_code=500, content={"success": False, "error": "Failed to generate"})

        return {
            "success": True,
            "session_id": session_id,
            "html": generated_styles[0]["html"],
            "styles": generated_styles,
            "usage": check_rate_limit(user_id, user_email),
            "business_type": business_type
        }

    except Exception as e:
        logger.error(f"❌ Error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        generation_progress.pop(session_id, None)
        return JSONResponse(status_code=500, content={"success": False, "error": str(e)})


# ==================== NEW GENERATION ENDPOINTS WITH SUPABASE TRACKING ====================

async def generate_style_variation(description: str, language: str, style_config: dict, hero_image: str, gallery_images: list) -> str:
    """Generate a single style variation HTML"""

    # Use actual gallery images (not all same)
    gallery_urls = gallery_images if isinstance(gallery_images, list) else [gallery_images] * 4

    # STEP 1: DeepSeek generates HTML structure
    logger.info(f"🔷 DeepSeek generating {style_config['name']} HTML...")

    deepseek_prompt = f"""Create a stunning {style_config['display_name']} website for: {description}

DESIGN STYLE: {style_config['description']}
COLORS: {style_config['colors']}
TYPOGRAPHY: {style_config['font']}

Use these placeholders:
- [BUSINESS_NAME], [BUSINESS_TAGLINE], [ABOUT_TEXT]
- [SERVICE_1_TITLE], [SERVICE_1_DESC]
- [SERVICE_2_TITLE], [SERVICE_2_DESC]
- [SERVICE_3_TITLE], [SERVICE_3_DESC]
- [CTA_TEXT], [FOOTER_TEXT]

IMAGES (use these EXACT URLs - each gallery image is DIFFERENT):
- Hero: {hero_image}
- Gallery 1: {gallery_urls[0] if len(gallery_urls) > 0 else hero_image}
- Gallery 2: {gallery_urls[1] if len(gallery_urls) > 1 else hero_image}
- Gallery 3: {gallery_urls[2] if len(gallery_urls) > 2 else hero_image}
- Gallery 4: {gallery_urls[3] if len(gallery_urls) > 3 else hero_image}

CRITICAL: Each gallery image URL is DIFFERENT. Do NOT use the same URL for all images.

Requirements:
1. <!DOCTYPE html> with <script src="https://cdn.tailwindcss.com"></script>
2. Mobile responsive
3. Sections: Header, Hero, About, Services (3 cards), Gallery (4 DIFFERENT images), Contact, Footer
4. Do NOT write a WhatsApp link, phone number or email address anywhere. Contact CTAs are injected after generation from the merchant's real details; an example number here ships as a live button to a stranger.

Output ONLY complete HTML."""

    html_structure = await call_deepseek(deepseek_prompt)

    if not html_structure:
        logger.warning(f"🔷 DeepSeek failed for {style_config['name']}")
        return None

    html_structure = extract_html(html_structure)

    # STEP 2: Qwen improves content
    logger.info(f"🟡 Qwen improving {style_config['name']} content...")

    qwen_prompt = f"""Replace ALL placeholders with Malaysian-friendly content.

Business: {description}
Style: {style_config['display_name']}

REPLACE:
- [BUSINESS_NAME] → Business name
- [BUSINESS_TAGLINE] → Catchy tagline
- [ABOUT_TEXT] → About us (2-3 sentences)
- [SERVICE_1_TITLE], [SERVICE_1_DESC] → Service 1
- [SERVICE_2_TITLE], [SERVICE_2_DESC] → Service 2
- [SERVICE_3_TITLE], [SERVICE_3_DESC] → Service 3
- [CTA_TEXT] → Call to action
- [FOOTER_TEXT] → Footer tagline

DO NOT change image URLs. Keep them exactly as they are.

HTML:
{html_structure}

Output ONLY improved HTML."""

    final_html = await call_qwen(qwen_prompt)

    if final_html:
        final_html = extract_html(final_html)
    else:
        final_html = html_structure

    # Add analytics script (cookieless, DNT-aware — shared constant)
    if '</body>' in final_html:
        final_html = insert_before_body(final_html, f'{ANALYTICS_TRACKING_SNIPPET}')
    else:
        final_html += ANALYTICS_TRACKING_SNIPPET

    # Inject attribution footer. This helper has no user context (it's a
    # generic style-variation generator called without a user_id), so we
    # default to showing the attribution — Pro merchants who reach this
    # path will still see the footer here, but the user-facing flows above
    # do resolve white_label correctly.
    final_html = _inject_attribution_footer(final_html, white_label=False)

    return final_html


# ==================== SIMPLE ASYNC GENERATION (NO BACKGROUND TASKS) ====================

async def _site_file_get(path: str) -> Optional[str]:
    """The published site file at ``path`` in storage, or None."""
    base = (settings.SUPABASE_URL or "").rstrip("/")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(
            f"{base}/storage/v1/object/websites/{path}",
            headers={"apikey": settings.SUPABASE_SERVICE_ROLE_KEY, "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}"},
        )
    return resp.text if resp.status_code == 200 else None


async def _site_file_put(path: str, html: str) -> None:
    """Write the published site file at ``path`` (same call the publish
    paths make: upsert, text/html)."""
    if not has_renderable_body(html):
        raise RuntimeError(f"storage upload {path}: refused, the page shows nothing")
    base = (settings.SUPABASE_URL or "").rstrip("/")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{base}/storage/v1/object/websites/{path}",
            headers={
                "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
                "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
                "Content-Type": "text/html; charset=utf-8",
                "x-upsert": "true",
            },
            content=html.encode("utf-8"),
        )
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"storage upload {path}: {resp.status_code}")


def _check_merchant_items(
    job_id: str,
    html: str,
    menu_items: Optional[list],
    *,
    language: str = "ms",
    wa_digits: str = "",
    show_prices: bool = True,
    description: str = "",
    stage: str = "",
) -> str:
    """THE HARD ITEM CHECK. Every row the merchant typed must be in the
    menu/services section of the page, by name and price. A missing row is
    put back and the page is checked again; a page that still lacks one is
    flagged (``needs_manual_review``, ``validation.ok`` false) and is never
    reported as passing. Returns the page to ship; never raises."""
    if not menu_items or not html:
        return html
    try:
        from app.services import menu_fidelity as _mf
        from app.services.whatsapp_prefill import order_prefill_for
        try:
            _prefill = order_prefill_for(description or "", language, business_type="food")
        except Exception:
            _prefill = ""
        html, _report = _mf.ensure_items_in_menu(
            html, menu_items, language=language, wa_digits=wa_digits or "",
            show_prices=show_prices, order_prefill=_prefill,
        )
        _dict = {**_report.as_dict(), "stage": stage}
        if _report.reinserted:
            logger.error(
                f"🔴 ITEM CHECK job={job_id[:8]} [{stage}] {len(_report.reinserted)} merchant item(s) were missing "
                f"from the menu section and were put back: {_report.reinserted}"
            )
        if not _report.ok:
            logger.error(
                f"🔴 ITEM CHECK FAILED job={job_id[:8]} [{stage}] missing={_report.missing} "
                f"missing_price={_report.missing_price} — flagged for manual review"
            )
        elif not _report.reinserted:
            logger.info(f"🧾 ITEM CHECK job={job_id[:8]} [{stage}] {_report.total}/{_report.total} merchant items in the menu section")
        if supabase and (_report.reinserted or not _report.ok or stage == "final"):
            try:
                _row = supabase.table("generation_jobs").select("validation").eq("job_id", job_id).execute()
                _existing = (_row.data or [{}])[0].get("validation") or {}
                if isinstance(_existing, str):
                    _existing = json.loads(_existing)
                _prev = _existing.get("merchant_items") or {}
                # Keep what an earlier stage put back, so the row says so.
                _dict["reinserted"] = list(dict.fromkeys(list(_prev.get("reinserted") or []) + _dict["reinserted"]))
                _existing["merchant_items"] = _dict
                _patch = {"validation": _existing, "updated_at": datetime.now().isoformat()}
                if not _report.ok:
                    _existing["ok"] = False
                    _existing["errors"] = list(_existing.get("errors") or []) + [
                        f"merchant_item_missing: {n}" for n in (_report.missing + _report.missing_price)
                    ]
                    _patch["needs_manual_review"] = True
                supabase.table("generation_jobs").update(_patch).eq("job_id", job_id).execute()
            except Exception as _db_err:
                logger.warning(f"⚠️ Could not record the item check: {_db_err}")
    except Exception as _err:
        logger.error(f"🚨 ITEM_CHECK_ERROR job={job_id[:8]} [{stage}]: {_err}")
    return html


async def run_generation_task(
    job_id: str,
    description: str,
    user_email: str = "",
    user_id: str = "anonymous",
    images: list = None,
    features: Optional[dict] = None,
    delivery: Optional[dict] = None,
    address: Optional[str] = None,
    social_media: Optional[dict] = None,
    payment: Optional[dict] = None,
    business_name: Optional[str] = None,
    whatsapp_number: Optional[str] = None,
    language: str = "ms",
    image_choice: str = "none",
    color_mode: str = "light",
    template_id: Optional[str] = None,
    design_style: Optional[str] = None,
    design_brief: Optional[str] = None,
    design_freedom: Optional[str] = None,
    business_type: Optional[str] = None,
    hero_image_prompt: Optional[str] = None,
    logo: Optional[str] = None,
    menu_items: Optional[list] = None,
    show_prices: bool = True,
    hero_video: bool = False,
    opening_hours: Optional[str] = None,
    multi_style: bool = False,
    preferred_plan: Optional[dict] = None,
    request_stash: Optional[dict] = None,
    location_fixups: Optional[dict] = None,
    is_24h: bool = False,
    testimonials: Optional[list] = None,
    promo_text: Optional[str] = None,
    requested_subdomain: Optional[str] = None,
):
    """Generate website - SIMPLE VERSION with guaranteed completion"""

    logger.info(f"🚀 TASK START: {job_id}")

    # Liveness for the status poll. Progress only moves at step boundaries,
    # and one step (five AI images, the HTML model) can run for five minutes
    # with nothing written to the row, so the page could not tell that
    # silence from a worker that died in a redeploy — and gave up on a
    # clock instead (job 44294844: declared dead at 10 minutes, completed
    # at 15). The heartbeat touches updated_at while the task is alive; a
    # row that stops moving now means the task is gone.
    heartbeat = asyncio.create_task(_job_heartbeat(job_id))

    try:
        # Step 1: Update to 20%
        logger.info("📊 Updating progress to 20%")
        if supabase:
            result_20 = supabase.table("generation_jobs").update({
                "progress": 20,
                "updated_at": datetime.now().isoformat()
            }).eq("job_id", job_id).execute()
            logger.info(f"📊 Progress 20% update: {len(result_20.data) if result_20.data else 0} rows affected")

        # Step 2: Generate website using ai_service (4-step flow: Stability AI + Cloudinary + DeepSeek + Qwen)
        logger.info(f"🚀 Using ai_service 4-step generation for: {description[:50]}...")

        # ==================== USER SELECTION ENFORCEMENT ====================
        selected_features = features or {}

        # WhatsApp: default to True only if caller didn't send feature flags
        whatsapp_enabled = True
        if isinstance(selected_features, dict) and "whatsapp" in selected_features:
            whatsapp_enabled = bool(selected_features.get("whatsapp"))

        # A WhatsApp CTA is worth exactly as much as the number behind it.
        # This used to be hardcoded to "+60123456789" whenever the feature was
        # on, so every generated site shipped a pulsing green button that
        # opened a chat with a stranger. No usable number now means no button,
        # no floating widget and no WhatsApp section — an absent CTA costs a
        # conversion, a wrong one costs the merchant their customer.
        from app.services.generation_validator import normalize_my_phone_digits

        _wa_raw = whatsapp_number
        if not _wa_raw and isinstance(delivery, dict):
            _wa_raw = delivery.get("phone")
        wa_digits = normalize_my_phone_digits(_wa_raw)
        # The fields were left empty but the story gives the details
        # ("Contact via WhatsApp 011-… or email …"): the page closed on
        # "Email me to book" over no email, no number and no button.
        from app.services.payment_display import shown_payment_methods
        from app.services.story_contacts import email_from_story, whatsapp_from_story
        if whatsapp_enabled and not wa_digits:
            wa_digits = whatsapp_from_story(description)
            if wa_digits:
                _wa_raw = wa_digits
                logger.info("📱 WhatsApp number read from the story (the field was empty)")
        story_email = email_from_story(description)
        if story_email:
            logger.info("✉️ Contact email read from the story")
        if whatsapp_enabled and not wa_digits:
            logger.warning(
                "📵 WhatsApp requested but no usable number supplied "
                f"(raw={_wa_raw!r}) — rendering no WhatsApp CTA"
            )
            whatsapp_enabled = False

        # Normalize image choice so "upload without uploads" becomes "none"
        # An entry only counts as an upload if it actually carries a URL.
        # Item rows (name + price, no photo) travel in this list on older
        # clients, and counting them here forced image_choice to 'upload'
        # with nothing to upload — which then normalised to 'none' and left
        # the merchant with no images despite them asking for AI ones.
        def _is_real_upload(entry) -> bool:
            if isinstance(entry, dict):
                return bool(str(entry.get("url") or "").strip())
            return bool(str(entry or "").strip())

        user_has_uploaded_images = any(_is_real_upload(e) for e in (images or []))
        normalized_image_choice = (image_choice or "none").lower().strip()
        if normalized_image_choice not in ["none", "upload", "ai"]:
            normalized_image_choice = "none"
        if normalized_image_choice == "upload" and not user_has_uploaded_images:
            logger.warning("⚠️ image_choice='upload' but no images provided -> forcing 'none'")
            normalized_image_choice = "none"
        elif user_has_uploaded_images:
            # If user uploaded images, we ALWAYS use them (upload mode)
            normalized_image_choice = "upload"

        # Build AI generation request
        # Respect explicit language selection from the client (no auto-detection).
        lang = (language or "ms").lower().strip()
        if lang in ["bm", "my", "malay", "bahasa", "bahasa melayu", "bahasa malaysia"]:
            lang = "ms"
        if lang not in ["ms", "en"]:
            lang = "ms"

        # The merchant's name, already resolved at the endpoint (explicit field,
        # else read from their brief). This used to be
        # `description.split()[0]` — the request the model was prompted with
        # never saw the name the merchant actually typed, so the model invented
        # one and "Kedai" shipped into every identity surface on the page.
        # resolve_business_name() is applied again here because run_generation_task
        # is also called directly by older callers that never went through the
        # endpoint guard.
        from app.services.business_identity import resolve_business_name
        resolved_name = resolve_business_name(business_name, description)
        if not resolved_name:
            raise ValueError(
                "Business name is required — none supplied and none readable "
                "from the description"
            )

        ai_request = WebsiteGenerationRequest(
            description=description,
            business_name=resolved_name,
            # The merchant's EXPLICIT pick from the create-page picker, already
            # canonicalised at the endpoint. None means they chose "auto", and
            # only then may the description classifier decide the vertical.
            # This used to be hardcoded to "business" — a value that is not a
            # real vertical — which is why every downstream consumer ignored
            # request.business_type and guessed from free text instead, and why
            # websites.business_type was empty for every row ever written.
            business_type=business_type,
            language=Language.MALAY if lang == "ms" else Language.ENGLISH,
            subdomain="preview",
            include_whatsapp=whatsapp_enabled,
            whatsapp_number=wa_digits or None,
            # The map itself is a widget injected after generation; the flag
            # tells the prompt to leave the slot (Google Maps ON) or to render
            # address text only (OFF). Feature OFF = no map anywhere.
            include_maps=bool((selected_features or {}).get("googleMap")),
            include_contact_form=bool((selected_features or {}).get("contactForm")),
            include_social=bool((selected_features or {}).get("socialMedia")) and bool(social_media),
            social_media=(social_media if isinstance(social_media, dict) else None),
            # COD is the form's default for every business; a service
            # business shows it only when the merchant chose it.
            payment_methods=shown_payment_methods(
                payment, business_type=business_type, business_name=business_name, description=description,
                delivery_on=bool((selected_features or {}).get("deliverySystem")) or bool(delivery),
            ) or None,
            hero_video=bool(hero_video),
            opening_hours=opening_hours,
            multi_style=bool(multi_style),
            preferred_plan=preferred_plan if isinstance(preferred_plan, dict) else None,
            is_24h=bool(is_24h),
            testimonials=testimonials or [],
            promo_text=promo_text,
            # The address the merchant typed. Was hardcoded to "" — the prompt's
            # "use EXACTLY, do not invent" address line only exists when this
            # is set, so the model was reading the address out of the prose.
            location_address=(address or "").strip(),
            include_ecommerce=False,
            delivery_enabled=bool((selected_features or {}).get("deliverySystem")) or bool(delivery),
            contact_email=story_email or None,
            # If user chose "none", do not pass any uploaded images through.
            uploaded_images=(images if (images and normalized_image_choice != "none") else []),
            color_mode=color_mode,
            template_id=template_id,
            design_style=design_style,
            design_brief=design_brief,
            design_freedom=design_freedom,
            hero_image_prompt=hero_image_prompt,
            logo=logo,
            menu_items=menu_items or [],
            show_prices=show_prices,
        )
        # The supplied list, under its own name: the ``menu_items`` local is
        # rebuilt from the uploaded photos further down.
        menu_items_supplied = list(menu_items or [])

        # Create progress callback to update Supabase during generation
        async def progress_callback(progress: int, message: str):
            """Update job progress in Supabase during AI generation"""
            logger.info(f"📊 AI Progress: {progress}% - {message}")
            if supabase:
                try:
                    # Off the event loop: the client is synchronous, and
                    # with many builds running every progress write would
                    # otherwise stop every other request for its duration.
                    result = await asyncio.to_thread(
                        lambda: supabase.table("generation_jobs").update({
                            "progress": progress,
                            "updated_at": datetime.now().isoformat()
                        }).eq("job_id", job_id).execute()
                    )
                    logger.info(f"📊 Progress {progress}% update: {len(result.data) if result.data else 0} rows affected")
                except Exception as e:
                    logger.warning(f"⚠️ Progress update failed: {e}")

        # Multi-style preview (§0): three plans, three low-fidelity previews,
        # no images generated, no critique, no widgets. The job completes
        # with the three variants; the merchant's pick comes back through
        # /api/generate/refine as a fresh full-pipeline job carrying the
        # chosen plan. The original request body is stashed on the first
        # variant so the refine job needs nothing from the browser.
        if multi_style and not template_id:
            logger.info("🎨 Multi-style preview: planning three directions")
            variants = await ai_service.generate_plan_variants(
                ai_request, image_choice=normalized_image_choice, n_plans=3,
                progress_callback=progress_callback,
            )
            if not variants:
                raise Exception("Failed to generate previews: no variant produced HTML")
            if request_stash and variants:
                variants[0]["_request"] = request_stash
            if supabase:
                supabase.table("generation_jobs").update({
                    "status": "completed",
                    "progress": 100,
                    "html": variants[0]["html"],
                    "styles": json.dumps(variants),
                    "updated_at": datetime.now().isoformat(),
                }).eq("job_id", job_id).execute()
            logger.info(f"✅ Multi-style preview complete: {[v['name'] for v in variants]}")
            return

        # Call ai_service.generate_website() - This triggers the 4-step flow
        logger.info("🎨 Starting 4-step generation (Stability AI + Cloudinary + DeepSeek + Qwen)...")
        logger.info(f"   ✅ WhatsApp enabled: {whatsapp_enabled}")
        logger.info(f"   🖼️ Image choice: {normalized_image_choice}")
        # A preview goes out as soon as the layout and the words are ready
        # (the pictures are the slow part); pictures that are still being
        # drawn when the build finishes are added to the page afterwards.
        async def _preview_callback(preview_html: str, info: dict):
            build_preview.put(job_id, preview_html, info)

        async def _deliver_late(payload: dict):
            _left = int(payload.get("remaining") or 0)
            await build_preview.deliver_late_images(
                payload, job_id=job_id, website_id=_late_site.get("id"), supabase=supabase,
                storage_get=_site_file_get, storage_put=_site_file_put,
                # The look again (a payment publishing at this very moment)
                # is for the last round; an earlier one is followed by the next.
                recheck_after=0 if _left else 120.0,
            )
            build_preview.note_late(job_id, _left)

        def _late_done():
            build_preview.drop(job_id)
            # A page built with no picture at all, whose late pictures never
            # came either, is a build for a human to look at.
            if _late_site.get("none_at_build") and not _late.outcome.get("arrived") and supabase:
                logger.warning(f"🖼️ Job {job_id[:8]}: no late picture arrived for a page built without any — flagged for review")
                asyncio.ensure_future(asyncio.to_thread(
                    lambda: supabase.table("generation_jobs").update({"needs_manual_review": True}).eq("job_id", job_id).execute()
                ))

        _late_site: dict = {}
        _late = _late_images.LateImages(
            deliver=_deliver_late, wait_seconds=late_image_wait_seconds(), on_done=_late_done,
        )
        ai_response = await ai_service.generate_website(
            ai_request,
            image_choice=normalized_image_choice,
            progress_callback=progress_callback,  # NEW: Pass progress callback
            preview_callback=_preview_callback,
            late_images=_late,
        )
        html = ai_response.html_content

        # Round 2 (§B4): the losing location token never reaches the page.
        if location_fixups:
            from app.services.data_consistency import scrub_location_tokens
            html, _n_loc = scrub_location_tokens(html, location_fixups)
            if _n_loc:
                logger.info(f"📍 Scrubbed {_n_loc} losing location token(s) from the page: {location_fixups}")

        logger.info(f"✅ Got HTML: {len(html)} chars")
        if page_edit.is_blank_build(html):
            # Failing lets the merchant try again; a blank page saved as a
            # finished one does not.
            logger.error(f"🛑 Generated page has no content — failing job {job_id}")
            raise RuntimeError(page_edit.BLANK_BUILD_MESSAGE)

        # Persist truncation diagnostics + step timings on generation_jobs so
        # broken pages can be flagged for manual review (Bug 1) and so we can
        # query step-level timings to identify the bottleneck behind 11-minute
        # generations (Bug 3 — diagnostic only, optimization comes after).
        if supabase:
            try:
                # A validation error is the page contradicting the merchant's
                # own brief — a vanished item, a price under the wrong name,
                # a theme they did not pick. It was computed on every
                # generation, logged, and then read by nobody: the docstring
                # on AIGenerationResponse says callers "MUST fail closed",
                # and no caller ever looked at validation_ok. So it ships,
                # and the merchant is the one who finds out.
                #
                # It is recorded here and the row is flagged. Not blocked:
                # a merchant with a wrong item name still has a site, and
                # refusing to deliver one helps nobody — but it is now
                # impossible for this to be invisible.
                _validation_failed = not ai_response.validation_ok
                # More than 20% of the merchant's items needing a correction
                # is a run worth a human look, even though the page ships
                # corrected.
                _menu_report = getattr(ai_response, "menu_fidelity", None) or {}
                _menu_severe = bool(_menu_report.get("severe"))
                diag_update = {
                    "was_truncated": ai_response.was_truncated,
                    "truncation_retries": ai_response.truncation_retries,
                    "needs_manual_review": bool(
                        ai_response.needs_manual_review or _validation_failed or _menu_severe
                    ),
                    # The steps' seconds, plus what the image phase cost
                    # (img_*: requests, seconds per image, queue wait,
                    # rate-limit refusals, vision-check time, redraws, late).
                    "step_timings": {**(ai_response.step_timings or {}), **(getattr(ai_response, "image_metrics", None) or {})},
                    "validation": {
                        "ok": ai_response.validation_ok,
                        "errors": list(ai_response.validation_errors or []),
                        "warnings": list(ai_response.validation_warnings or []),
                        # What each measured step actually did. A step that
                        # timed out and was discarded is not a completion,
                        # however long it ran.
                        "steps": dict(ai_response.step_outcomes or {}),
                        "menu_fidelity": _menu_report,
                    },
                    "updated_at": datetime.now().isoformat(),
                }
                supabase.table("generation_jobs").update(diag_update).eq("job_id", job_id).execute()
                if _validation_failed:
                    logger.error(
                        f"🔴 Job {job_id[:8]} DELIVERED WITH VALIDATION ERRORS "
                        f"({len(ai_response.validation_errors)}): "
                        + "; ".join(ai_response.validation_errors[:6])
                    )
                if ai_response.needs_manual_review:
                    logger.error(
                        f"🔴 Job {job_id[:8]} flagged for manual review (double truncation or no image on the page)"
                    )
                if _menu_severe:
                    logger.error(
                        f"🔴 Job {job_id[:8]} MENU FIDELITY: {_menu_report.get('corrections')} correction(s) on "
                        f"{_menu_report.get('total')} item(s) — removed={_menu_report.get('removed')} "
                        f"price_fixed={_menu_report.get('price_fixed')} injected={len(_menu_report.get('injected') or [])}"
                    )
            except Exception as diag_err:
                logger.warning(f"⚠️ Could not persist generation diagnostics: {diag_err}")
                try:
                    supabase.table("generation_jobs").update(
                        {k: v for k, v in diag_update.items() if k != "validation"}
                    ).eq("job_id", job_id).execute()
                except Exception as retry_err:
                    logger.warning(f"⚠️ Diagnostics retry failed too: {retry_err}")

        # ==================== SAFETY NET (ENFORCE USER CHOICES) ====================
        # Remove unwanted images (even if AI ignores prompt)
        try:
            user_image_urls = []
            for img in (images or []):
                if isinstance(img, dict):
                    url = img.get("url") or img.get("URL") or ""
                    if url:
                        user_image_urls.append(url)
                else:
                    s = str(img)
                    if s:
                        user_image_urls.append(s)

            html = template_service.apply_image_safety_guard(
                html=html,
                image_choice=normalized_image_choice,
                user_images=user_image_urls
            )
        except Exception as guard_err:
            logger.warning(f"⚠️ Image safety guard failed (continuing): {guard_err}")

        # Remove WhatsApp if disabled (AI might still output it)
        if not whatsapp_enabled:
            try:
                html_before = len(html)
                # Remove WhatsApp links/buttons
                html = re.sub(r'<a[^>]*(?:wa\.me|whatsapp)[^>]*>.*?</a>', '', html, flags=re.IGNORECASE | re.DOTALL)
                # Any straggler loses the whole anchor, not just its href.
                # Rewriting these to href="#" is how the page ended up with
                # buttons that look live and go nowhere — the defect this
                # branch is supposed to be preventing.
                html = re.sub(
                    r'<a\b[^>]*href="https?://(?:wa\.me|(?:api\.)?whatsapp\.com)[^"]*"[^>]*>.*?</a>',
                    '', html, flags=re.IGNORECASE | re.DOTALL,
                )
                # Remove common floating button wrappers
                html = re.sub(r'<div[^>]*class="[^"]*(?:whatsapp|wa-float)[^"]*"[^>]*>.*?</div>', '', html, flags=re.IGNORECASE | re.DOTALL)
                logger.info(f"🚫 WhatsApp disabled: removed {max(0, html_before - len(html))} bytes")
            except Exception as wa_err:
                logger.warning(f"⚠️ WhatsApp sanitization failed (continuing): {wa_err}")

        # Step 3: Update progress to 92% after AI generation and customizations
        logger.info("📊 Updating progress to 92% - applying customizations")
        if supabase:
            result_92 = supabase.table("generation_jobs").update({
                "progress": 92,
                "updated_at": datetime.now().isoformat()
            }).eq("job_id", job_id).execute()
            logger.info(f"📊 Progress 92% update: {len(result_92.data) if result_92.data else 0} rows affected")

        # website_id + business name are HOISTED here (out of the injection
        # try below) so they are always defined for the draft-persist step
        # even if integration injection raises partway through. The same
        # generated_website_id is embedded into the widgets AND used as the
        # primary key of the persisted draft `websites` row, so the delivery/
        # chat widget validation resolves against a real row.
        generated_website_id = str(uuid.uuid4())
        # Learning loop (§9): the plan that produced this page, its scores
        # and the HTML hash, keyed on the job and the draft website id.
        try:
            await ai_service.record_last_plan(
                category=(business_type or getattr(ai_request, "business_type", None) or None),
                job_id=job_id,
                website_id=generated_website_id,
                user_id=user_id,
                html=html,
            )
        except Exception as _plan_err:
            logger.warning(f"🎨 Plan record skipped: {_plan_err}")
        actual_business_name = resolved_name
        logger.info(f"✅ Generated website_id for background job: {generated_website_id}")

        # Inject all selected integrations (delivery, WhatsApp, maps, contact, chat widget).
        try:
            delivery_cfg = delivery or None

            # Same rule as the page itself: a real number or nothing. "" here
            # makes inject_integrations skip every phone-backed widget rather
            # than wire them to an example number.
            phone_number = wa_digits or normalize_my_phone_digits(
                (delivery_cfg or {}).get("phone")
            )

            # Features list for TemplateService (expects "delivery_system" token)
            features_list = []
            if selected_features.get("deliverySystem"):
                features_list.append("delivery_system")
            if selected_features.get("googleMap"):
                features_list.append("maps")
            if selected_features.get("contactForm"):
                features_list.append("contact")
            if selected_features.get("socialMedia"):
                features_list.append("social")
            if whatsapp_enabled and phone_number:
                features_list.append("whatsapp")

            # Build menu items from uploaded images (matches frontend format: [{url,name,price}, ...])
            # CRITICAL FIX: ONLY use user's uploaded menu items - NEVER extract from AI-generated HTML!
            # The AI was extracting random text like "Get In Touch", "WhatsApp" as menu items.
            menu_items = []

            # Detect business type from description for proper category assignment
            from app.services.business_types import detect_business_type, detect_item_category
            business_type = detect_business_type(description)
            logger.info(f"🏢 Detected business type: {business_type}")

            # ⚠️ REMOVED: Do NOT extract menu items from AI-generated HTML!
            # This was causing "Get In Touch", "OPEN SHOP", "WhatsApp" to appear as menu items.
            # Only use user's uploaded items below.

            # Build menu items ONLY from user-uploaded images
            if images:
                from app.services.business_types import get_business_config
                biz_config = get_business_config(business_type)
                default_desc = biz_config.get("item_description_default", "Produk pilihan kami")
                default_prices = [15, 12, 18, 10, 20, 14, 16, 13]
                logger.info(f"🍽️ Processing {len(images)} user-uploaded images for menu items...")

                for idx, img in enumerate(images):
                    if isinstance(img, dict):
                        img_url = img.get("url", "")
                        # A photo the merchant did not name is not an item;
                        # it is never given a made-up name.
                        img_name = str(img.get("name") or "").strip()
                        # CRITICAL: Use user's price if provided
                        user_price = img.get("price")
                        if user_price:
                            try:
                                img_price = float(str(user_price).replace("RM", "").replace(",", "").strip())
                            except (ValueError, TypeError):
                                img_price = default_prices[idx % len(default_prices)]
                        else:
                            img_price = default_prices[idx % len(default_prices)]
                    else:
                        img_url = str(img)
                        img_name = ""
                        img_price = default_prices[idx % len(default_prices)]

                    # Skip unnamed photos and the hero photo. A name the
                    # merchant typed is kept whatever it says ("Normal
                    # Service", "Item 1", "Lain-lain"): the word blocklist
                    # is for text scraped from generated HTML, never for
                    # the merchant's own rows.
                    if not img_name or img_name == HERO_IMAGE_SLOT_NAME:
                        continue

                    # Auto-detect category based on item name and business type
                    category = detect_item_category(img_name, business_type)
                    menu_items.append({
                        "id": f"menu-{idx}",
                        "name": img_name,
                        "description": default_desc,
                        "price": img_price,
                        "image_url": img_url,
                        "category_id": category,
                        "is_available": True
                    })
                    logger.info(f"   ✅ Added menu item: {img_name} - RM{img_price:.2f} [{category}]")

                logger.info(f"🍽️ Created {len(menu_items)} valid menu items from user uploads")

            # Default delivery zone for ordering UI
            delivery_zones = []
            if selected_features.get("deliverySystem") and delivery_cfg:
                try:
                    fee_val = delivery_cfg.get("fee", 5)
                    if isinstance(fee_val, str):
                        fee_val = float(fee_val.replace("RM", "").strip())
                    minimum_val = delivery_cfg.get("minimum", 30)
                    if isinstance(minimum_val, str):
                        minimum_val = float(minimum_val.replace("RM", "").strip())
                except Exception:
                    fee_val = 5
                    minimum_val = 30

                # CRITICAL: Get zone name from multiple possible fields
                zone_name = (
                    delivery_cfg.get("area") or
                    delivery_cfg.get("zone_name") or
                    delivery_cfg.get("delivery_area") or
                    "Kawasan Delivery"
                )
                # Ensure zone_name is not empty
                if not zone_name or zone_name.strip() == "":
                    zone_name = "Kawasan Delivery"

                delivery_zones = [{
                    "id": "default",
                    "zone_name": zone_name,
                    "delivery_fee": float(fee_val),
                    "minimum_order": float(minimum_val),
                    "estimated_time": delivery_cfg.get("hours", "30-45 min"),
                    "estimated_time_min": 30,
                    "estimated_time_max": 45,
                    "is_active": True
                }]
                logger.info(f"📍 Created delivery zone: {zone_name} - RM{fee_val:.2f}")

            # One resolution for the whole request — the widget layer must not
            # re-derive the name by slicing the first three words of the brief
            # ("Restoran mamak buka"), which is how the widgets ended up
            # disagreeing with the page they were injected into.
            actual_business_name = resolved_name

            # website_id for the delivery widget is generated_website_id, hoisted
            # above so inject_ordering_system always receives a valid id (without
            # it, injection raises ValueError and the delivery widget is skipped).
            user_data = {
                "phone": phone_number,
                "address": address or "",
                "email": "contact@business.com",
                "url": "https://preview.binaapp.my",
                # Language-aware default resolved in inject_whatsapp_button.
                "whatsapp_message": None,
                "business_name": actual_business_name,
                # Every injected widget that writes copy needs this. It was
                # missing, so the booking form and the WhatsApp prefill both
                # fell back to their defaults instead of following the page.
                "language": language,
                "business_type": business_type,  # For dynamic categories
                "description": description,  # For business type detection
                "menu_items": menu_items,
                "delivery_zones": delivery_zones,
                "website_id": generated_website_id,  # CRITICAL: Required for delivery widget
                # First-time generation — the simple/publish path doesn't
                # increment generation_count anywhere, so this is always 1.
                # Threaded into slot-aware injectors for log aggregation.
                "generation_count": 1,
            }

            # Add delivery config
            if delivery_cfg:
                user_data["delivery"] = delivery_cfg

            # CRITICAL: Add payment data for QR payment support
            if payment:
                user_data["payment"] = payment
                logger.info(f"💳 Payment config: COD={payment.get('cod')}, QR={payment.get('qr')}, QR Image={'Yes' if payment.get('qr_image') else 'No'}")

            # Extract palette from the AI-generated HTML once and pass to
            # the integration layer so widgets inherit the site's theme
            # instead of falling back to hard-coded brand defaults.
            try:
                from app.services.ai_service import extract_theme_tokens
                user_data["theme_tokens"] = extract_theme_tokens(html)
            except Exception as _theme_err:
                logger.warning(f"⚠️ Theme token extraction failed: {_theme_err}")
                user_data["theme_tokens"] = {}

            # Always call inject_integrations so ALL selected features are injected
            # (WhatsApp, Google Maps, Contact Form, Chat Widget, and Delivery if enabled).
            # Previously this was gated on delivery only, which caused the chat widget
            # and other integrations to be missing when delivery was not selected.
            html = template_service.inject_integrations(html, features_list, user_data)
            logger.info("✅ Injected integrations into generated HTML")
        except Exception as inject_err:
            logger.warning(f"⚠️ Integration injection skipped due to error: {inject_err}")

        # THE FEATURE CONTRACT. Everything the merchant switched on has to
        # render something, and this is the first point where that can be
        # true: most of these are injected above rather than written by the
        # model, so the main validator (which runs inside generate_website)
        # necessarily sees a page without them.
        #
        # Borang Tempahan shipped a page with no form, no inputs and no
        # slot; QR payment shipped with no checkout. Neither left a trace
        # anywhere — not in the page, not in a log, not on the row — so the
        # merchant found out. Whatever the cause in a given run, that part
        # is now impossible.
        try:
            from app.services.generation_validator import check_feature_markup

            _enabled = {
                "contact_form": bool(selected_features.get("contactForm")),
                "whatsapp": bool(whatsapp_enabled and phone_number),
                "maps": bool(selected_features.get("googleMap") and address),
                "social": bool(selected_features.get("socialMedia") and social_media),
                "delivery_system": bool(selected_features.get("deliverySystem")),
                "qr_payment": bool((payment or {}).get("qr")),
            }
            _feature_issues = check_feature_markup(html, _enabled)
            logger.info(
                "🧾 Feature contract: "
                + ", ".join(f"{k}={'on' if v else 'off'}" for k, v in _enabled.items())
                + f" — {len(_feature_issues)} unmet"
            )
            if _feature_issues:
                for _issue in _feature_issues:
                    logger.error(f"🔴 FEATURE_RENDERED_NOTHING {_issue}")
                if supabase:
                    try:
                        _row = supabase.table("generation_jobs").select(
                            "validation"
                        ).eq("job_id", job_id).execute()
                        _existing = (_row.data or [{}])[0].get("validation") or {}
                        _existing["ok"] = False
                        _existing["errors"] = list(_existing.get("errors") or []) + [
                            str(i) for i in _feature_issues
                        ]
                        supabase.table("generation_jobs").update({
                            "validation": _existing,
                            "needs_manual_review": True,
                            "updated_at": datetime.now().isoformat(),
                        }).eq("job_id", job_id).execute()
                    except Exception as _fc_db_err:
                        logger.warning(f"⚠️ Could not record feature contract: {_fc_db_err}")
        except Exception as _fc_err:
            logger.warning(f"⚠️ Feature contract check skipped: {_fc_err}")

        # Every row the merchant typed is in the menu section, or it is put
        # back now, so the visual gate below looks at the page that ships.
        html = _check_merchant_items(
            job_id, html, menu_items, language=language,
            wa_digits=(wa_digits if whatsapp_enabled else ""), show_prices=show_prices,
            description=description, stage="before_gate",
        )

        # VISUAL QA GATE (quality system, stage 2). The page the customer
        # will see — widgets injected — is rendered at 390px and 1280px,
        # measured (overflow, CTA/floating-button overlap, clipped text,
        # contrast, broken images, icon+label CTAs, map visible) and
        # reviewed by the vision model. A failing page is auto-fixed, then
        # regenerated once, then FAILED: it never reaches the merchant.
        try:
            from app.services.visual_gate import VisualGateFailed, gate_mode, gate_with_recovery, upload_preview
            if gate_mode() != "off":
                if supabase:
                    try:
                        supabase.table("generation_jobs").update({
                            "progress": 93, "updated_at": datetime.now().isoformat(),
                        }).eq("job_id", job_id).execute()
                    except Exception:
                        pass
                _gate_items = [str(m.get("name") or "") for m in (menu_items or []) if isinstance(m, dict)] or [
                    str(getattr(m, "name", "") or "") for m in (getattr(ai_request, "menu_items", None) or [])
                ]

                async def _regen_progress(progress: int, message: str) -> None:
                    """The regeneration's own 25-100% mapped into 93-98%: the
                    bar used to drop from 93% back to 25% mid-job (mamak),
                    which read as the worker restarting."""
                    await progress_callback(min(98, 93 + max(0, int(progress) - 25) * 5 // 75), f"Second attempt: {message}")

                async def _regenerate_for_gate() -> Optional[str]:
                    """One fresh build through the same steps as above, with
                    the first build's images (a composed page reuses them,
                    so only the plan, copy and composition are redone)."""
                    _resp = await ai_service.generate_website(
                        ai_request, image_choice=normalized_image_choice, progress_callback=_regen_progress,
                        reuse_images=(getattr(ai_response, "image_bundle", None) or None),
                        late_images=_late,
                    )
                    _html = _resp.html_content
                    if location_fixups:
                        from app.services.data_consistency import scrub_location_tokens
                        _html, _ = scrub_location_tokens(_html, location_fixups)
                    try:
                        _html = template_service.apply_image_safety_guard(
                            html=_html, image_choice=normalized_image_choice, user_images=user_image_urls,
                        )
                    except Exception:
                        pass
                    try:
                        from app.services.ai_service import extract_theme_tokens as _ett
                        user_data["theme_tokens"] = _ett(_html)
                        _html = template_service.inject_integrations(_html, features_list, user_data)
                    except Exception as _re_err:
                        logger.warning(f"⚠️ Integrations on the regenerated page skipped: {_re_err}")
                    return _html

                _vision = ai_service._call_gate_vision_model if (ai_service.qwen_api_key or ai_service.zai_api_key) else None
                try:
                    html, _gate = await gate_with_recovery(
                        html,
                        expect_map=bool(selected_features.get("googleMap") and address),
                        expect_whatsapp=bool(whatsapp_enabled and phone_number),
                        item_names=_gate_items,
                        language=language,
                        call_vision=_vision,
                        regenerate=_regenerate_for_gate,
                        job_id=job_id,
                        business={
                            "name": getattr(ai_request, "business_name", "") or "",
                            "type": getattr(ai_request, "business_type", None) or "",
                            "description": getattr(ai_request, "description", "") or "",
                            "items": _gate_items,
                        },
                    )
                except VisualGateFailed as _vg:
                    _gate = _vg.report
                    _url = upload_preview(_gate.mobile_png, job_id)
                    try:
                        from app.services.ops_alerts import alert as _ops_alert
                        _failed = "; ".join(f"{c.name}: {c.detail}" for c in _gate.failed)[:700]
                        _ops_alert(
                            "gate_failed",
                            business_name=str(getattr(ai_request, "business_name", "") or ""),
                            email=str(user_email or ""), user_id=str(user_id or ""),
                            website_id=generated_website_id, job_id=job_id,
                            reason=f"{_gate.summary()} — {_failed}" if _failed else _gate.summary(),
                            details={"Fixes tried": ", ".join(_gate.fixes) or "none", "Screenshot": _url or ""},
                        )
                    except Exception as _alert_err:
                        logger.warning(f"📣 gate alert skipped: {_alert_err}")
                    if supabase:
                        try:
                            _row = supabase.table("generation_jobs").select("validation").eq("job_id", job_id).execute()
                            _existing = (_row.data or [{}])[0].get("validation") or {}
                            _existing["visual_gate"] = {**_gate.as_dict(), "preview_mobile_url": _url}
                            supabase.table("generation_jobs").update({
                                "validation": _existing, "needs_manual_review": True,
                                "updated_at": datetime.now().isoformat(),
                            }).eq("job_id", job_id).execute()
                        except Exception as _vg_db_err:
                            logger.warning(f"⚠️ Could not record the failed visual gate: {_vg_db_err}")
                    raise
                _preview_url = upload_preview(_gate.mobile_png, job_id)
                _gate_dict = {**_gate.as_dict(), "preview_mobile_url": _preview_url}
                logger.info(
                    f"👁️ Visual gate: {_gate.summary()} attempt={_gate.attempt} fixes={_gate.fixes} "
                    f"preview={'yes' if _preview_url else 'no'}"
                )
                if supabase:
                    try:
                        _row = supabase.table("generation_jobs").select("validation").eq("job_id", job_id).execute()
                        _existing = (_row.data or [{}])[0].get("validation") or {}
                        _existing["visual_gate"] = _gate_dict
                        _patch = {"validation": _existing, "updated_at": datetime.now().isoformat()}
                        if not _gate.passed and _gate.rendered:
                            _patch["needs_manual_review"] = True
                        supabase.table("generation_jobs").update(_patch).eq("job_id", job_id).execute()
                    except Exception as _vg_db_err:
                        logger.warning(f"⚠️ Could not record the visual gate: {_vg_db_err}")
        except Exception as _gate_err:
            from app.services.visual_gate import VisualGateFailed as _VGF
            if isinstance(_gate_err, _VGF):
                raise
            logger.error(f"🚨 VISUAL_GATE_ERROR job={job_id[:8]}: {_gate_err}")

        # Step 4: Update progress to 95% - delivery system injected
        logger.info("📊 Updating progress to 95% - delivery system processed")
        if supabase:
            result_95 = supabase.table("generation_jobs").update({
                "progress": 95,
                "updated_at": datetime.now().isoformat()
            }).eq("job_id", job_id).execute()
            logger.info(f"📊 Progress 95% update: {len(result_95.data) if result_95.data else 0} rows affected")

        # Increment usage (founders bypass - rate limiter)
        increment_usage(user_id, user_email)

        # CRITICAL: Track subscription usage in usage_tracking table
        # This updates the "Penggunaan Anda" counters on the billing dashboard
        if user_id and user_id not in ("demo-user", "anonymous", "guest"):
            try:
                # AI always generates hero content
                hero_result = await sub_service.increment_usage(user_id, "generate_ai_hero")
                logger.info(f"📊 Incremented ai_hero_used for user {user_id} (success={hero_result})")

                # Track AI-generated images if any were produced
                ai_img_count = getattr(ai_response, 'ai_images_count', 0)
                if ai_img_count > 0:
                    img_result = await sub_service.increment_usage(
                        user_id, "generate_ai_image", count=ai_img_count
                    )
                    logger.info(f"📊 Incremented ai_images_used by {ai_img_count} for user {user_id} (success={img_result})")
                else:
                    logger.info(f"📊 No AI images to track for user {user_id} (ai_images_count=0)")
            except Exception as usage_err:
                # Don't block generation if usage tracking fails
                logger.warning(f"⚠️ Subscription usage tracking failed for user {user_id}: {usage_err}")

        # REPLACE PLACEHOLDERS WITH ACTUAL USER DATA before final save
        try:
            _menu = menu_items
        except NameError:
            _menu = []
        generation_data = {
            "description": description,
            "business_name": business_name or "",
            "project_name": business_name or "",
            "delivery": delivery or {},
            "address": address or "",
            "phone": (delivery or {}).get("phone", "") if isinstance(delivery, dict) else "",
            "menu_items": _menu,
            "payment": payment or {},
            "fulfillment": features or {},
        }
        html = replace_template_placeholders(html, generation_data)
        logger.info(f"📤 HTML after placeholder replacement: {len(html)} chars")

        # The same check on the page exactly as it is saved: the gate above
        # may have repaired or rebuilt it since.
        html = _check_merchant_items(
            job_id, html, menu_items, language=language,
            wa_digits=(wa_digits if whatsapp_enabled else ""), show_prices=show_prices,
            description=description, stage="final",
        )

        # The page carries the id of the draft row it is about to be saved
        # as, so publishing it later turns that row live instead of adding
        # a second one (see app/services/site_stamp.py).
        from app.services.site_stamp import stamp_site_id
        html = stamp_site_id(html, generated_website_id)

        # Step 5: MARK COMPLETED - THIS IS CRITICAL!
        logger.info(f"💾 Saving completed job to Supabase... (job_id={job_id})")
        logger.info(f"   HTML length: {len(html)} chars")

        if supabase:
            try:
                result = supabase.table("generation_jobs").update({
                    "status": "completed",
                    "progress": 100,
                    "html": html,
                    "updated_at": datetime.now().isoformat()
                }).eq("job_id", job_id).execute()

                # Verify the update actually worked
                if result.data and len(result.data) > 0:
                    logger.info(f"✅ JOB COMPLETED: {job_id}")
                    logger.info(f"📊 Supabase update SUCCESS - rows updated: {len(result.data)}")
                    logger.info(f"   Updated status: {result.data[0].get('status')}")
                    logger.info(f"   Updated progress: {result.data[0].get('progress')}")

                    # CRITICAL: Verify we can read back the completed status
                    verify_job = await get_job_from_supabase(job_id)
                    if verify_job:
                        logger.info(f"🔍 VERIFICATION READ: status={verify_job.get('status')}, progress={verify_job.get('progress')}")
                    else:
                        logger.error(f"❌ VERIFICATION FAILED: Could not read back job {job_id}")
                else:
                    logger.error("❌ Supabase update returned empty - job might not exist!")
                    logger.error(f"   job_id: {job_id}")
                    logger.error(f"   result.data: {result.data}")

            except Exception as update_error:
                logger.error(f"❌ Supabase update FAILED: {update_error}")
                import traceback
                logger.error(traceback.format_exc())
        else:
            logger.warning("⚠️ Supabase not available - job completed but not saved")

        # ── Persist the generated website as a pre-payment DRAFT ──────────────
        # Previously this path stored HTML only in generation_jobs and minted a
        # throwaway website_id purely for widget injection; the `websites` row
        # was created later at publish, which is gated by quota + the free-tier
        # can_publish_subdomain gate. For a brand-new free account that meant the
        # finished site was NEVER written to `websites` — validate_widget_id
        # rejected the widget id ("Website not found in database") and the work
        # was lost if the user didn't pay. We now persist it immediately as a
        # status='pending_payment' draft keyed on generated_website_id (the same
        # id embedded in the widgets) and tied to the user, BYPASSING the website
        # quota. Drafts are excluded from get_actual_resource_counts, and the
        # publish path promotes this same row to 'published'. Upsert on id makes
        # a re-run for the same id idempotent. user_id must be a real auth UUID
        # (FK to auth.users) — anonymous/demo builds are not persisted.
        _persist_uid = user_id if user_id not in (None, "", "anonymous", "demo-user", "guest") else None
        if _late_images.has_pending_images(html):
            # Cannot happen (the finished page is composed from real
            # pictures only); if it ever does, no draft is saved from it.
            raise RuntimeError("finished page still carries a picture placeholder")
        if supabase and _persist_uid and generated_website_id and html:
            try:
                uuid.UUID(str(_persist_uid))  # FK requires a real auth.users UUID
                draft_payload = {
                    "id": generated_website_id,
                    "user_id": _persist_uid,
                    "business_name": actual_business_name or "Business",
                    "name": actual_business_name or "Business",
                    "subdomain": f"draft-{generated_website_id}",
                    "status": "pending_payment",
                    "html_content": html,
                    "generation_count": 1,
                    "created_at": datetime.now().isoformat(),
                    "updated_at": datetime.now().isoformat(),
                }
                if description:
                    draft_payload["description"] = description
                supabase.table("websites").upsert(
                    draft_payload, on_conflict="id"
                ).execute()
                logger.info(
                    f"✅ [WEBSITES INSERT] draft persisted id={generated_website_id} "
                    f"user_id={_persist_uid} status=pending_payment "
                    f"html_chars={len(html)} job_id={job_id}"
                )
                # The address the merchant asked for goes with the draft, so
                # publishing it later (My Projects, Claude) offers that
                # address instead of one of their other sites. Its own write:
                # the column is migration 044, and a database without it must
                # still keep the draft.
                if requested_subdomain:
                    try:
                        supabase.table("websites").update(
                            {"requested_subdomain": requested_subdomain}
                        ).eq("id", generated_website_id).execute()
                    except Exception as _sub_err:
                        logger.warning(f"🌐 Draft requested_subdomain not saved (migration 044?): {_sub_err}")
                # The merchant's items go with the draft, so a regeneration
                # of this site starts from the same menu it was built from.
                try:
                    from app.services.menu_persistence import persist_menu_items
                    persist_menu_items(supabase, generated_website_id, menu_items_supplied)
                except Exception as _menu_err:
                    logger.warning(f"🍽️ Draft menu persistence skipped: {_menu_err}")
            except ValueError:
                logger.info(
                    f"⏭️ [WEBSITES INSERT] skipped draft persist — user_id not a UUID "
                    f"(user_id={user_id}, job_id={job_id})"
                )
            except Exception as persist_err:
                # Best-effort: a failed draft persist must not fail the job (the
                # HTML is still in generation_jobs). Log with the reason so the
                # write can be confirmed/diagnosed in Render logs.
                logger.error(
                    f"❌ [WEBSITES INSERT] FAILED to persist draft "
                    f"id={generated_website_id} user_id={_persist_uid} "
                    f"job_id={job_id}: {persist_err}"
                )
        elif not _persist_uid:
            logger.info(
                f"⏭️ [WEBSITES INSERT] skipped draft persist — no real user_id "
                f"(user_id={user_id}, job_id={job_id})"
            )

        # The page is stored: pictures that were still being drawn can now
        # be added to it when they arrive.
        if _late.count:
            _late_site["id"] = generated_website_id if _persist_uid else None
            _late_site["none_at_build"] = bool(
                ((getattr(ai_response, "image_bundle", None) or {}).get("image_outcome") or {}).get("none_on_page")
            )
            build_preview.note_late(job_id, _late.count)
            _late.page_saved()
        else:
            build_preview.drop(job_id)

        # The page promises "you can leave, we will email you" (never raises).
        schedule_site_ready_email(job_id, user_id, user_email, actual_business_name, language)

    except Exception as e:
        try:
            _late.cancel()
        except Exception:
            pass
        build_preview.drop(job_id)
        logger.error(f"❌ TASK FAILED: {job_id} - {str(e)}")
        import traceback
        logger.error(traceback.format_exc())

        # Mark as failed
        if supabase:
            try:
                supabase.table("generation_jobs").update({
                    "status": "failed",
                    "error": str(e)[:500],
                    "updated_at": datetime.now().isoformat()
                }).eq("job_id", job_id).execute()
                logger.info("❌ Job marked FAILED in Supabase")
            except Exception as e2:
                logger.error(f"❌ Could not save failure: {e2}")
    finally:
        heartbeat.cancel()

    logger.info(f"🏁 TASK END: {job_id}")


def _auth_required_response() -> JSONResponse:
    from app.services.generation_access import AUTH_REQUIRED_MESSAGE
    return JSONResponse(
        status_code=401,
        content={"success": False, "error": "auth_required", "message": AUTH_REQUIRED_MESSAGE},
        headers={"WWW-Authenticate": "Bearer"},
    )


def _picked_design_style(body: dict) -> Optional[str]:
    """The merchant's style pick, or None ("auto") when it is not one.

    Checked against the direction library's own tags, so a style added to
    the picker cannot be dropped here for want of an older-system entry.
    """
    from app.services.design_directions import STYLE_TAGS

    raw = body.get("design_style") or body.get("designStyle")
    if not raw:
        return None
    style = str(raw).strip().lower()
    if style not in STYLE_TAGS:
        logger.warning(f"🎨 Unknown design_style {style[:40]!r} — ignoring")
        return None
    return style


@app.post("/api/generate/start")
async def start_generation(request: Request):
    """Start async generation using asyncio.create_task.

    The caller is the subject of the Bearer token — never the body's
    user_id/email (see services/generation_access.py)."""
    from app.services.generation_access import apply_identity, client_ip, resolve_identity

    try:
        body = await request.json()
    except Exception as e:
        logger.error(f"❌ Invalid JSON: {e}")
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})
    identity = await resolve_identity(request.headers, body)
    if identity is None:
        return _auth_required_response()
    ip = client_ip(request.headers, request.client.host if request.client else None)
    return await _start_generation_from_body(apply_identity(body, identity), identity=identity, client_addr=ip)


#: The name the create page gives the hero photo in ``images``. It labels a
#: slot, it is not something the merchant sells.
HERO_IMAGE_SLOT_NAME = "Hero Image"


def _input_payload_for_job(body: dict) -> dict:
    """The merchant's request, small enough and safe enough to keep forever.

    Every post-generation check measures the output against this; without it
    a report like "item 4 came back with item 3's name" cannot be settled at
    all, which is exactly where the last three of them ended up. What it
    drops: uploaded image blobs and any base64 (a payment QR), which are
    bulky and say nothing about what the merchant asked for. The IMAGE
    NAMES and prices stay — that is the item list.
    """
    body = body or {}

    def _clean_images(raw):
        out = []
        for img in (raw or [])[:40]:
            if not isinstance(img, dict):
                continue
            out.append({
                k: v for k, v in img.items()
                if k in ("name", "price", "category", "slot")
                and isinstance(v, (str, int, float))
            })
        return out

    payment = body.get("payment")
    if isinstance(payment, dict):
        payment = {k: v for k, v in payment.items() if k != "qr_image"}

    return {
        "business_name": body.get("business_name"),
        "business_type": body.get("business_type"),
        "description": body.get("description") or body.get("business_description"),
        "language": body.get("language"),
        # The four fields the last three reports all turned on.
        "menu_items": [
            i for i in (body.get("menu_items") or [])[:60] if isinstance(i, dict)
        ],
        "color_mode": body.get("color_mode") or body.get("colorMode"),
        "design_style": body.get("design_style") or body.get("designStyle"),
        "features": body.get("features"),
        "gallery_metadata": _clean_images(body.get("gallery_metadata")),
        "image_choice": body.get("image_choice"),
        "show_prices": body.get("show_prices"),
        "hero_video": body.get("hero_video"),
        # A clip prepared alongside the page (MCP): publish attaches it.
        "hero_video_job_id": body.get("hero_video_job_id"),
        "hero_image_prompt": body.get("hero_image_prompt"),
        "logo": body.get("logo") or body.get("logo_url"),
        "address": body.get("address"),
        "whatsapp_number": body.get("whatsapp_number"),
        "opening_hours": body.get("opening_hours"),
        "testimonials": _coerce_testimonials(body.get("testimonials")),
        "promo_text": body.get("promo_text") or body.get("promoText") or body.get("promo"),
        "multi_style": body.get("multi_style") or body.get("multiStyle"),
        "template_id": body.get("template_id"),
        "payment": payment,
        "delivery": body.get("delivery"),
        "is_24h": body.get("is_24h"),
        # The address asked for at generation (MCP): publish offers it.
        "requested_subdomain": _requested_subdomain(body),
    }


def _requested_subdomain(body: dict) -> Optional[str]:
    """The site address a generation request asked for, cleaned, or None."""
    from app.services.draft_replace import clean_subdomain, subdomain_unusable

    clean = clean_subdomain((body or {}).get("requested_subdomain"))
    return clean if len(clean) >= 2 and not subdomain_unusable(clean) else None


def _coerce_testimonials(raw) -> list:
    """The create form's testimonial rows as ``[{text, name?, rating?}]``:
    blank rows dropped, at most six kept, a quote longer than a card can
    hold dropped whole (a customer's words are never cut)."""
    out = []
    for entry in (raw if isinstance(raw, list) else []):
        if isinstance(entry, str):
            entry = {"text": entry}
        if not isinstance(entry, dict):
            continue
        text = " ".join(str(entry.get("text") or entry.get("quote") or "").split())
        if len(text) < 4 or len(text) > 320:
            continue
        item = {"text": text}
        name = " ".join(str(entry.get("name") or "").split())[:40]
        if name:
            item["name"] = name
        try:
            rating = int(round(float(entry.get("rating"))))
        except (TypeError, ValueError):
            rating = 0
        if 1 <= rating <= 5:
            item["rating"] = rating
        out.append(item)
        if len(out) >= 6:
            break
    return out


def _stash_request_body(body: dict) -> dict:
    """The create-form body minus anything bulky (a base64 QR image), kept
    with a multi-style job so a refine can start a full job later."""
    stash = dict(body or {})
    payment = stash.get("payment")
    if isinstance(payment, dict):
        stash["payment"] = {k: v for k, v in payment.items() if k != "qr_image"}
    stash.pop("multi_style", None)
    stash.pop("multiStyle", None)
    return stash


@app.post("/api/generate/listen")
async def listen_before_planning(request: Request):
    """AI listening (§0): when the brief is too thin to plan from
    (< 40% complete), return the follow-up questions the designer would
    ask instead of inventing. Pure — no model call."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})
    from app.services.design_plan import LISTENING_THRESHOLD_PCT, PlanBrief, brief_completeness, listening_questions
    from app.services.business_types import detect_business_type as _detect_bt, normalize_business_type as _norm_bt

    description = str(body.get("description") or body.get("business_description") or "")
    name = str(body.get("business_name") or body.get("businessName") or "")
    vertical = _norm_bt(body.get("business_type") or body.get("businessType")) or _detect_bt(f"{name} {description}") or "general"
    items = [i for i in (body.get("menu_items") or []) if isinstance(i, dict) and str(i.get("name") or "").strip()]
    images = [i for i in (body.get("images") or []) if isinstance(i, dict) and i.get("url")]
    language = "en" if str(body.get("language") or "ms").lower().endswith("en") else "ms"
    brief = PlanBrief(
        business_name=name, description=description, vertical=vertical, language=language,
        design_brief=(body.get("design_brief") or None),
        has_hero_image=any("hero" in str(i.get("name") or "").lower() for i in images),
        menu_item_count=len(items),
        whatsapp=bool(body.get("whatsapp_number")),
        address=(body.get("address") or None),
        hours=(body.get("opening_hours") or None),
    )
    pct = brief_completeness(brief)
    questions = listening_questions(brief) if pct < LISTENING_THRESHOLD_PCT else []
    # Round 2 (§B4): the story and the address must name the same place.
    # A disagreement is a blocking question, answered before generation.
    from app.services.data_consistency import location_conflicts as _location_conflicts
    conflicts = [c.as_dict() for c in _location_conflicts(description, body.get("address") or "")]
    return {
        "success": True, "completeness": pct, "threshold": LISTENING_THRESHOLD_PCT, "questions": questions,
        "vertical": vertical, "location_conflicts": conflicts,
    }


@app.post("/api/generate/refine")
async def refine_picked_variant(request: Request):
    """Multi-style pick (§0): start a full-pipeline job for the plan the
    merchant chose from a preview job. The new job carries the picked plan
    as preferred_plan so Pass 1 validates it instead of re-planning, and
    the critique loop runs on that plan alone."""
    from app.services.generation_access import NOT_YOUR_JOB_MESSAGE, apply_identity, client_ip, resolve_identity

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})
    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})
    identity = await resolve_identity(request.headers, body)
    if identity is None:
        return _auth_required_response()
    job_id = str(body.get("job_id") or "")
    style = str(body.get("style") or "")
    if not job_id or not style:
        return JSONResponse(status_code=400, content={"success": False, "error": "job_id and style are required"})
    job = await get_job_from_supabase(job_id)
    if not job:
        return JSONResponse(status_code=404, content={"success": False, "error": "Job not found"})
    # A preview job id is not a capability: only the merchant who ran the
    # preview (or an admin) may spend a full build on it.
    _owner = str(job.get("user_id") or "")
    if _owner != identity.user_id and not (identity.authenticated and await sub_service._is_admin(identity.user_id)):
        logger.warning(f"🔐 GENERATE_REFINE_NOT_OWNER job={job_id[:8]} owner={_owner!r} caller={identity.user_id!r}")
        return JSONResponse(status_code=403, content={"success": False, "error": "not_your_job", "message": NOT_YOUR_JOB_MESSAGE})
    try:
        styles = json.loads(job["styles"]) if isinstance(job.get("styles"), str) else (job.get("styles") or [])
    except Exception:
        styles = []
    picked = next((v for v in styles if isinstance(v, dict) and v.get("style") == style), None)
    if not picked or not isinstance(picked.get("plan"), dict):
        return JSONResponse(status_code=404, content={"success": False, "error": "No plan for that style on this job"})
    stash = next((v.get("_request") for v in styles if isinstance(v, dict) and isinstance(v.get("_request"), dict)), None)
    if not stash:
        return JSONResponse(status_code=409, content={"success": False, "error": "This preview job cannot be refined (no request stashed)"})
    ip = client_ip(request.headers, request.client.host if request.client else None)
    return await _start_generation_from_body(
        apply_identity(stash, identity), preferred_plan=picked["plan"], identity=identity, client_addr=ip,
    )


async def _start_generation_from_body(
    body: dict,
    preferred_plan: Optional[dict] = None,
    *,
    identity=None,
    client_addr: str = "unknown",
):
    """Shared by /api/generate/start (the create form) and
    /api/generate/refine (a multi-style pick). ``identity`` is the verified
    caller (services/generation_access.Identity); the body's user_id and
    email are never read for who is asking."""
    from app.services import generation_access as _access
    if identity is None:
        # Internal callers must pass the verified identity; without one the
        # request is anonymous, never whoever the body names.
        identity = _access.Identity(user_id=_access.ANONYMOUS, email="", authenticated=False)
    body = _access.apply_identity(body, identity)
    # Extract parameters
    description = body.get("description") or body.get("business_description") or ""
    # A fill-in the merchant never filled ("Waktu operasi: [ISI — contoh:
    # 11 pagi – 10 malam]") is not information: the placeholder is removed
    # before anything reads the brief, so its example is never published
    # as a fact and the hours read as not supplied.
    from app.services.placeholder_guard import strip_brief_placeholders
    description, _placeholders = strip_brief_placeholders(description)
    if _placeholders.changed:
        logger.warning(
            f"🧹 Brief placeholders removed: {_placeholders.removed[:6]}"
            + (f"; dropped lines: {_placeholders.dropped_lines[:3]}" if _placeholders.dropped_lines else "")
        )
        body = {**body, "description": description, "business_description": description}
    # Round 2 (§B4): a story that says Seksyen 18 and an address that says
    # Seksyen 7 never both reach the page. Unresolved → 409 with the
    # question; resolved → the losing side is rewritten to the winner and
    # the losing token is scrubbed from the generated HTML as well.
    from app.services.data_consistency import apply_location_resolution, location_conflicts as _loc_conflicts
    _raw_address = body.get("address") or ""
    _conflicts = _loc_conflicts(description, _raw_address)
    _resolution = body.get("location_resolution") if isinstance(body.get("location_resolution"), dict) else None
    location_fixups: dict = {}
    if _conflicts and not _resolution:
        logger.warning(f"📍 Location conflict blocks generation: {[c.as_dict() for c in _conflicts]}")
        try:
            from app.services.ops_alerts import alert as _ops_alert
            _ops_alert(
                "location_conflict",
                business_name=str(body.get("business_name") or ""), email=str(identity.email or ""),
                user_id=str(identity.user_id or ""), reason=_conflicts[0].question_ms,
                details={"Brief": description[:200], "Address": _raw_address[:160],
                         "Subdomain": str(body.get("subdomain") or "")},
            )
        except Exception as _alert_err:
            logger.warning(f"📣 location alert skipped: {_alert_err}")
        return JSONResponse(
            status_code=409,
            content={
                "success": False,
                "error": "location_conflict",
                "message": _conflicts[0].question_ms,
                "location_conflicts": [c.as_dict() for c in _conflicts],
            },
        )
    if _conflicts and _resolution:
        for c in _conflicts:
            choice = str(_resolution.get(c.kind) or "").lower()
            if choice == "story":
                location_fixups[c.address_value] = c.story_value
            elif choice == "address":
                location_fixups[c.story_value] = c.address_value
        description, _resolved_address = apply_location_resolution(description, _raw_address, _resolution)
        body = {**body, "description": description, "business_description": description, "address": _resolved_address}
        if _loc_conflicts(description, _resolved_address):
            return JSONResponse(
                status_code=409,
                content={"success": False, "error": "location_conflict", "message": _conflicts[0].question_ms,
                         "location_conflicts": [c.as_dict() for c in _conflicts]},
            )
        logger.info(f"📍 Location conflict resolved: {location_fixups}")
    user_id = identity.user_id
    user_email = identity.email
    images = body.get("images", [])  # Extract uploaded images
    features = body.get("features") or {}
    image_choice = body.get("image_choice") or body.get("images_choice") or body.get("imageChoice") or "none"
    delivery = body.get("delivery") or None
    address = body.get("address") or None
    if address:
        # A short place name ("bayumas klang") in the field while the brief
        # carries the full street address: the map, buttons and JSON-LD use
        # the full address.
        from app.services.data_consistency import prefer_full_address
        _full = prefer_full_address(address, description)
        if _full and _full != address:
            logger.info(f"📍 Address field is a place name ({len(address)} chars) — using the brief's full address ({len(_full)} chars)")
            address = _full
    if not address:
        # The address field was empty but the story carries one ("Alamat:
        # ..."). Without this the map, the JSON-LD address and the Waze /
        # Google Maps buttons all had nothing to point at, even with the
        # Google Maps feature switched on.
        from app.services.data_consistency import address_from_brief
        address = address_from_brief(description) or None
        if address:
            logger.info(f"📍 Address read from the brief (field was empty): {len(address)} chars")
    social_media = body.get("social_media") or None
    payment = body.get("payment") or None  # Payment methods (cod, qr, qr_image)
    business_name = body.get("business_name") or body.get("businessName") or None  # Actual business name
    # The number every WhatsApp CTA on the page will point at. No usable
    # number means no CTA at all — see run_generation_task.
    whatsapp_number = (
        body.get("whatsapp_number")
        or body.get("whatsappNumber")
        or body.get("whatsapp")
        or body.get("phone")
        or (delivery.get("phone") if isinstance(delivery, dict) else None)
    )
    language = body.get("language") or "ms"

    # A site is never named by a fallback. The merchant's own name wins; when
    # they left the field empty we read a name out of their brief; when the
    # brief carries none either, generation is BLOCKED below rather than
    # shipping the literal word "Kedai" into <h1>, <title>, og:title and the
    # JSON-LD node all at once (the oopoo.binaapp.my defect).
    from app.services.business_identity import (
        missing_name_message,
        resolve_business_name,
    )
    resolved_business_name = resolve_business_name(business_name, description)
    if resolved_business_name and resolved_business_name != (business_name or ""):
        logger.info(
            f"🏷️ Business name resolved from brief: {resolved_business_name!r} "
            f"(merchant typed {business_name!r})"
        )
    business_name = resolved_business_name or None
    color_mode = body.get("color_mode") or body.get("colorMode") or "light"
    if color_mode not in ("light", "dark"):
        color_mode = "light"

    # Explicit design-style pick (Doodle Kartun, Studio Premium, ...).
    # Anything the picker does not offer means "auto".
    design_style = _picked_design_style(body)

    # Template gallery: optional design template selection
    template_id = body.get("template_id") or body.get("templateId") or None

    # Senior Designer mode: the merchant's free-text design direction and
    # the freedom mode. Both optional; both normalised by design_director so
    # a malformed value degrades to "server default" instead of failing.
    from app.services.design_director import normalize_design_brief, FREEDOM_MODES
    design_brief = normalize_design_brief(body.get("design_brief") or body.get("designBrief"))
    design_freedom = (body.get("design_freedom") or body.get("designFreedom") or "")
    design_freedom = str(design_freedom).strip().lower() or None
    if design_freedom and design_freedom not in FREEDOM_MODES:
        logger.warning(f"🎨 Unknown design_freedom '{design_freedom}' — using server default")
        design_freedom = None

    # ── Vertical resolution (explicit merchant pick beats text classification)
    # The create page sends the picker value, 'auto' → null. Until now this
    # key was read by nobody: the AI request hardcoded business_type="business"
    # and websites.business_type was never written, so EVERY vertical decision
    # in the product came from keyword-guessing the description. One
    # incidental word ("kopi" in a salon's ambience copy) was enough to
    # classify a hair salon as a drinks business.
    explicit_business_type = normalize_business_type(
        body.get("business_type") or body.get("businessType")
    )

    # The merchant's own hero VISUAL description. Overrides the auto-built
    # hero prompt outright. Distinct from the hero VIDEO prompt (motion),
    # which is collected separately and applied after publish.
    hero_image_prompt = (body.get("hero_image_prompt") or body.get("heroImagePrompt") or "")
    hero_image_prompt = str(hero_image_prompt).strip()[:400] or None
    # The merchant's logo (uploaded on the create page): header, footer and
    # favicon are built from it; without it the page shows a letter badge.
    logo_url = str(body.get("logo") or body.get("logo_url") or "").strip()[:500] or None
    if logo_url and not logo_url.lower().startswith(("http://", "https://")):
        logo_url = None

    # ── Merchant-supplied items: names AND prices (the SOURCE OF TRUTH
    # contract already documented on WebsiteGenerationRequest.menu_items and
    # already implemented in the HTML prompt). Nothing populated it on this
    # route, so the model was handed service names with no prices and wrote
    # "Atas permintaan" — a string that appears nowhere in this codebase —
    # for six services the merchant had priced.
    #
    # Newer clients send menu_items directly. Older ones only send the
    # gallery rows (images / gallery_metadata), which carry the same
    # {name, price} the create page collects, so those are accepted as a
    # fallback: frontend and backend deploy independently and prices must
    # not vanish again in the window between them.
    # What the merchant typed is never judged by its name. This used to run
    # every row through is_valid_menu_item_name(), a word blocklist written
    # for text scraped out of generated HTML ("service", "servis", "package",
    # "item", "lain", "session"...), so "Normal Service" RM80 was dropped
    # here, before the job started, and every later check agreed with the
    # two rows that were left (job ea1eddee). The only rows skipped are the
    # ones with no name and, among uploaded-photo rows, the hero photo's own
    # slot label.
    def _coerce_menu_items(raw, photo_rows: bool = False) -> list:
        items = []
        for entry in (raw or []):
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if not name or (photo_rows and name == HERO_IMAGE_SLOT_NAME):
                continue
            price = entry.get("price")
            price = "" if price is None else str(price).strip()
            # Round 2 (§B6): a parseable price is canonicalised here
            # ("380" → "RM380.00"); an unparseable one is kept raw so the
            # endpoint can refuse it with the merchant's own text.
            from app.services.data_consistency import format_price as _fmt
            price = _fmt(price) or price
            item = {"name": name[:120], "price": price[:40]}
            _desc = str(entry.get("description") or "").strip()
            if _desc:
                item["description"] = _desc[:400]
            _cat = str(entry.get("category") or "").strip()
            if _cat:
                item["category"] = _cat[:60]
            items.append(item)
        return items

    supplied_menu_items = _coerce_menu_items(body.get("menu_items"))
    # Optional sections the merchant fills in: their customers' words and a
    # running promotion. Shown verbatim or not at all; never written for them.
    supplied_testimonials = _coerce_testimonials(body.get("testimonials"))
    promo_text = " ".join(str(body.get("promo_text") or body.get("promoText") or body.get("promo") or "").split())[:200] or None
    # Round 2 (§B6): a price is a decimal or it is refused here, before any
    # credit is spent — "RM25.oo" never reaches the page.
    from app.services.data_consistency import format_price as _format_price
    for _item in supplied_menu_items or []:
        _raw_price = (_item.get("price") or "").strip()
        if _raw_price:
            _formatted = _format_price(_raw_price)
            if _formatted is None:
                # Say what was refused. Four 400s in a row on 21 Sep left
                # nothing in the log but the status line.
                logger.warning(
                    f"💰 Refusing generation: price {_raw_price!r} for item "
                    f"{_item.get('name')!r} is not a number"
                )
                return JSONResponse(
                    status_code=400,
                    content={"success": False, "error": "invalid_price",
                             "message": f"Harga '{_raw_price}' untuk '{_item.get('name')}' tidak sah — masukkan nombor sahaja, contoh 12.50"},
                )
            _item["price"] = _formatted
    _items_source = "menu_items"
    if not supplied_menu_items:
        supplied_menu_items = _coerce_menu_items(
            body.get("gallery_metadata") or body.get("images"), photo_rows=True
        )
        _items_source = "gallery rows (legacy client)"

    # 'Senarai Harga'. Read into selected_features and then dropped: the only
    # handler for it lives in a module that is never mounted.
    show_prices = bool((body.get("features") or {}).get("priceList", True))
    # Designer-grade generation reads three more existing create-page
    # controls (no new form fields): the hero-video toggle, the
    # multi-style preview toggle, and the hours text if the form sent one.
    hero_video_wanted = bool(body.get("hero_video") or body.get("heroVideo"))
    multi_style = bool(body.get("multi_style") or body.get("multiStyle"))
    opening_hours = (
        body.get("opening_hours") or body.get("openingHours")
        or ((body.get("delivery") or {}).get("hours") if isinstance(body.get("delivery"), dict) else None)
        or None
    )
    if opening_hours is not None:
        opening_hours = str(opening_hours).strip()[:200] or None
    # Round 2 (§B5): one canonical hours value. 00:00–23:59 / every day /
    # "24 jam" in the story → is_24h, rendered as "Buka 24 jam" everywhere.
    from app.services.data_consistency import normalize_address, normalize_hours
    _hours_info = normalize_hours(opening_hours, description, language)
    opening_hours = _hours_info.text
    is_24h = _hours_info.is_24h
    # Round 2 (§B7): the address is normalised once (title case, lot-number
    # typo) before it reaches the prompt, the map and the row.
    if address:
        address = normalize_address(address) or None

    # Get dish names from request
    dish_names = body.get("dish_names", [])
    uploaded_images = body.get("uploaded_images", {})

    # Build image info for AI prompt
    image_info = ""
    if uploaded_images:
        # Extract gallery URLs and names
        gallery_urls = []
        gallery_names = []
        for i in range(4):
            key = f"gallery{i+1}"
            name = dish_names[i] if i < len(dish_names) else f"Menu Item {i+1}"
            if uploaded_images.get(key):
                gallery_urls.append(uploaded_images[key])
                gallery_names.append(name)

        # Build CRITICAL gallery instruction
        image_info = "\n\n"

        if uploaded_images.get("hero"):
            image_info += f"HERO IMAGE: {uploaded_images['hero']}\n\n"

        # Respect language selection for menu item descriptions
        lang = str(language or "ms").lower().strip()
        if lang in ["bm", "my", "malay", "bahasa", "bahasa melayu", "bahasa malaysia"]:
            lang = "ms"
        if lang not in ["ms", "en"]:
            lang = "ms"

        if len(gallery_urls) == 4:
            image_info += f"""CRITICAL - GALLERY IMAGES:
You MUST include EXACTLY 4 menu/gallery items using these images:
1. Gallery 1: {gallery_urls[0]} - Name: {gallery_names[0]}
2. Gallery 2: {gallery_urls[1]} - Name: {gallery_names[1]}
3. Gallery 3: {gallery_urls[2]} - Name: {gallery_names[2]}
4. Gallery 4: {gallery_urls[3]} - Name: {gallery_names[3]}

DO NOT skip any image. DO NOT use Unsplash for ANY gallery image.
All 4 images MUST be from the uploaded URLs above.
Each gallery item MUST use the exact name and URL specified.

MANDATORY REQUIREMENTS:
1. Use the dish names provided above as menu item titles (EXACT names)
2. Generate appropriate descriptions IN {"BAHASA MALAYSIA" if lang == "ms" else "ENGLISH"} for each dish
3. Use the EXACT image URLs provided above (DO NOT modify or replace)
4. DO NOT use Unsplash or any placeholder URLs
5. Make sure ALL 4 gallery images are included (not 3, not 2, but ALL 4)
6. Hero section: Use h-[60vh] (NOT h-[90vh])
7. Gallery/product card image areas: EVERY card MUST use the IDENTICAL classes `w-full aspect-[4/3] object-cover` — never per-card pixel heights (no h-48/h-56/h-60/h-64/h-72) — so the grid stays even on mobile (375px) and desktop
8. Each gallery item must be DIFFERENT - different image, different name, different description
9. If a gallery card shows a small category/label tag, every tag MUST be unique - never repeat the same label (e.g. two "Color" tags) unless there are genuinely more cards than distinct categories
"""
        else:
            # Fallback for partial uploads
            image_info += "USE THESE EXACT IMAGES AND NAMES:\n"
            if uploaded_images.get("hero"):
                image_info += f"- Hero Banner: {uploaded_images['hero']}\n"
            for i in range(4):
                key = f"gallery{i+1}"
                name = dish_names[i] if i < len(dish_names) else f"Menu Item {i+1}"
                if uploaded_images.get(key):
                    image_info += f"- {name}: {uploaded_images[key]}\n"
            image_info += "\nCRITICAL: Use EXACT URLs. DO NOT use Unsplash.\n"

    # Append image info to description
    if image_info:
        description = description + image_info

    if not description:
        return JSONResponse(status_code=400, content={"success": False, "error": "Description required"})

    # See resolve_business_name() above: no name, no site.
    if not business_name:
        logger.warning("🏷️ Generation blocked — no business name supplied and none readable from the brief")
        return JSONResponse(status_code=400, content={
            "success": False,
            "error": "business_name_required",
            "message": missing_name_message(language),
            "field": "business_name",
        })

    # No way to reach the business, no site: the page would close on "book
    # by email" over no email, no number and no button (Weezee). The
    # merchant is asked for a contact method BEFORE anything is generated
    # or any quota is spent.
    from app.services.story_contacts import contact_methods, missing_contact_message
    if not contact_methods(
        whatsapp_number, str(body.get("description") or body.get("business_description") or ""),
        email=body.get("contact_email") or body.get("email"),
        social_media=social_media if isinstance(social_media, dict) else None,
    ):
        logger.warning("📵 Generation blocked — no WhatsApp number, phone, email or social link supplied")
        return JSONResponse(status_code=400, content={
            "success": False,
            "error": "contact_method_required",
            "message": missing_contact_message(language),
            "field": "whatsapp_number",
        })

    # Legacy in-memory 3/day guard — anonymous/guest traffic only. Logged-in
    # users fall through to the subscription website-limit check below
    # (source of truth, with admin bypass); a paying user must never be
    # 429'd by the free-tier counter while their plan still allows builds.
    if not user_id or user_id in ("anonymous", "demo-user", "guest"):
        rate_limit = check_rate_limit(user_id, user_email)
        if not rate_limit["allowed"]:
            return JSONResponse(
                status_code=429,
                content={
                    "success": False,
                    "error": "Daily limit reached",
                    "message": f"You've used all {FREE_LIMIT} free generations today!",
                    "usage": rate_limit
                }
            )

    # Idempotency / debounce — one build = one website row.
    # In prod the UI fired two builds 6s apart for a single click (website_ids
    # a70e8b69 + d9c3f3a4), each producing its own draft. If this user already
    # has a generation_job created within DEBOUNCE_WINDOW_SECONDS, return that
    # in-flight job instead of spawning a duplicate. Scoped to real users
    # (anonymous share a single user_id, so debouncing them would collapse
    # unrelated concurrent guests).
    DEBOUNCE_WINDOW_SECONDS = 20
    if supabase and user_id and user_id not in ("anonymous", "demo-user", "guest"):
        try:
            _cutoff = (datetime.now() - timedelta(seconds=DEBOUNCE_WINDOW_SECONDS)).isoformat()
            _recent = (
                supabase.table("generation_jobs")
                .select("job_id, created_at, status, input_payload")
                .eq("user_id", user_id)
                .gte("created_at", _cutoff)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )
            _existing = _recent.data[0] if _recent.data else None
            # Double-click protection is for the SAME brief. A different
            # business sent while the first is still building used to get
            # the first job's id back, as if it were its own: the merchant
            # watched the wrong site being built. It is told so instead.
            if _existing and not _access.same_brief(_existing.get("input_payload"), body):
                if (_existing.get("status") or "processing") == "processing":
                    _first = _access.brief_name(_existing.get("input_payload"))
                    logger.warning(
                        f"🚦 GENERATE_ANOTHER_STILL_BUILDING user={user_id} first_job={_existing['job_id']}"
                    )
                    return JSONResponse(
                        status_code=409,
                        content={
                            "success": False,
                            "error": "build_in_progress",
                            "message": _access.still_building_message(language, _first),
                            "job_id": _existing["job_id"],
                            "business_name": _first,
                            "retry_after": DEBOUNCE_WINDOW_SECONDS,
                        },
                        headers={"Retry-After": str(DEBOUNCE_WINDOW_SECONDS)},
                    )
                _existing = None
            if _existing:
                logger.warning(
                    f"♻️ Debounce: returning in-flight job {_existing['job_id']} for "
                    f"user {user_id} (created {_existing.get('created_at')}) instead of "
                    f"starting a duplicate build"
                )
                return {
                    "success": True,
                    "job_id": _existing["job_id"],
                    "status": _existing.get("status") or "processing",
                    "deduplicated": True,
                }
        except Exception as _dedupe_err:
            logger.warning(f"⚠️ Debounce check failed (continuing): {_dedupe_err}")

    # Rate limits — before any model is called (services/generation_access).
    # A debounced duplicate above is not a new start and is never limited.
    _is_admin_caller = bool(identity.authenticated and await sub_service._is_admin(user_id))
    _rate = _access.check_rate(identity, client_addr, is_admin=_is_admin_caller)
    if not _rate.allowed:
        return JSONResponse(status_code=_rate.status, content=_rate.response_content(),
                            headers={"Retry-After": str(_rate.retry_after)})
    _running = await asyncio.to_thread(_access.count_processing_jobs, supabase, user_id)
    _conc = _access.check_concurrency(identity, _running, is_admin=_is_admin_caller)
    if not _conc.allowed:
        return JSONResponse(status_code=_conc.status, content=_conc.response_content(),
                            headers={"Retry-After": str(_conc.retry_after)})

    # Subscription website limit — hard count from source-of-truth (websites
    # table). Mirrors backend/app/api/v1/endpoints/websites.py:67-183 so both
    # generation entry points enforce independently.
    #
    # TODO: race condition — concurrent /generate/start calls all see the
    # same actual_count. Same race exists in /api/v1/websites/generate. Will
    # need DB-level enforcement (CHECK constraint or row lock) to close.
    # Tracked in master plan Phase 3.
    if user_id and user_id != "anonymous":
        _is_admin_bypass = await sub_service._is_admin(user_id)
        if _is_admin_bypass:
            logger.info(f"[LIMIT CHECK generate/start] admin bypass for user={user_id}")
        else:
            _base_url = settings.SUPABASE_URL
            _svc_headers = supabase_service.headers

            # 1. Count actual websites owned by this user.
            # WEBSITE_QUOTA_STATUS_FILTER excludes pre-payment drafts (a saved
            # but unpublished draft never consumes a slot) and failed
            # generations (no site was produced).
            async with httpx.AsyncClient() as _client:
                _count_resp = await _client.get(
                    f"{_base_url}/rest/v1/websites",
                    headers={**_svc_headers, "Prefer": "count=exact"},
                    params={
                        "user_id": f"eq.{user_id}",
                        "status": WEBSITE_QUOTA_STATUS_FILTER,
                        "select": "id",
                    }
                )
            actual_count = 0
            if _count_resp.status_code == 200:
                _cr = _count_resp.headers.get("content-range", "")
                if "/" in _cr:
                    try:
                        actual_count = int(_cr.split("/")[1])
                    except (ValueError, IndexError):
                        actual_count = len(_count_resp.json())
                else:
                    actual_count = len(_count_resp.json())

            # 2. Active subscription + plan limit
            async with httpx.AsyncClient() as _client:
                _sub_resp = await _client.get(
                    f"{_base_url}/rest/v1/subscriptions",
                    headers=_svc_headers,
                    params={
                        "user_id": f"eq.{user_id}",
                        "status": "eq.active",
                        "select": "plan_id,subscription_plans(websites_limit,plan_name)",
                        "order": "current_period_end.desc.nullslast,end_date.desc.nullslast",
                        "limit": "1"
                    }
                )

            if _sub_resp.status_code != 200 or not _sub_resp.json():
                return JSONResponse(
                    status_code=403,
                    content={
                        "success": False,
                        "error": "no_active_subscription",
                        "message": "Tiada langganan aktif. Sila subscribe dahulu.",
                    }
                )

            _sub_data = _sub_resp.json()[0]
            websites_limit = _sub_data["subscription_plans"]["websites_limit"]
            plan_name = _sub_data["subscription_plans"]["plan_name"]

            # Daily build allowance by plan, counted from generation_jobs so
            # a restart does not reset it. A multi-style pick (refine,
            # preferred_plan set) finishes a build already counted.
            if preferred_plan is None:
                _used, _oldest = await asyncio.to_thread(
                    _access.count_builds_last_day, supabase, user_id
                )
                _daily = _access.check_daily_builds(identity, _used, _oldest, plan_name)
                if not _daily.allowed:
                    return JSONResponse(status_code=_daily.status, content=_daily.response_content(),
                                        headers={"Retry-After": str(_daily.retry_after)})

            # 3. Website slot add-ons (None websites_limit = unlimited plan,
            #    skip). A purchased slot is permanent capacity and keeps
            #    counting after it is marked used — see
            #    SubscriptionService._check_website_slots.
            if websites_limit is not None:
                _slots = await sub_service.get_website_slot_purchases(user_id)
                addon_credits = _slots["purchased"]
                total_allowed = websites_limit + addon_credits

                logger.info(
                    f"[LIMIT CHECK generate/start] user={user_id} actual={actual_count} "
                    f"plan_limit={websites_limit} addon_credits={addon_credits} "
                    f"total_allowed={total_allowed}"
                )

                # 4. Block if at or over cap
                if actual_count >= total_allowed:
                    logger.warning(
                        f"[LIMIT BLOCKED generate/start] user={user_id} "
                        f"({actual_count}/{total_allowed})"
                    )
                    return JSONResponse(
                        status_code=403,
                        content={
                            "success": False,
                            "error": "subscription_limit_reached",
                            "message": f"Had website dicapai ({actual_count}/{total_allowed}). Upgrade plan atau beli addon tambahan.",
                            "current_usage": actual_count,
                            "limit": websites_limit,
                            "addon_credits": addon_credits,
                            "total_allowed": total_allowed,
                            "plan": plan_name,
                            "can_buy_addon": True,
                            "addon_type": "website",
                            "upgrade_url": "/dashboard/billing"
                        }
                    )

    # Generate job ID
    job_id = str(uuid.uuid4())

    logger.info(f"📝 Creating job: {job_id}")
    logger.info(f"   User: {mask_email(user_email) if user_email else user_id}")
    logger.info(f"   Description: {description[:60]}...")
    logger.info(f"   Images: {len(images) if images else 0} uploaded")
    logger.info(f"   Dish names: {dish_names if dish_names else 'None'}")
    # Vertical provenance: whoever reads this log must be able to tell an
    # explicit merchant pick from a guess WITHOUT re-running the classifier.
    logger.info(
        f"   🏷️ business_type: {explicit_business_type or '(none)'} "
        f"[source={'explicit' if explicit_business_type else 'auto → will classify from description'}] "
        f"(raw={body.get('business_type')!r})"
    )
    logger.info(
        f"   💰 menu_items: {len(supplied_menu_items)} supplied via {_items_source}"
        + (f" — {', '.join(repr(i['name'] + (' @ ' + i['price'] if i['price'] else '')) for i in supplied_menu_items[:8])}"
           if supplied_menu_items else " (none — page will render an honest placeholder)")
    )
    logger.info(f"   🏷️ show_prices (Senarai Harga): {show_prices}")
    logger.info(
        "   🖼️ hero_image_prompt: "
        + (f"MERCHANT-SUPPLIED — {hero_image_prompt!r}" if hero_image_prompt
           else "(none — will auto-build from vertical)")
    )
    logger.info(f"   Uploaded images: {len(uploaded_images)} items" if uploaded_images else "   Uploaded images: None")

    # Create job in Supabase (keep schema minimal to avoid column mismatch)
    if supabase:
        try:
            supabase.table("generation_jobs").insert({
                "job_id": job_id,
                "status": "processing",
                "progress": 0,
                "description": description,
                "user_id": user_id,
                # What the merchant actually asked for (migration 057). The
                # row used to keep the description and nothing else, so an
                # item list that came back wrong could not be compared with
                # the one that went in.
                "input_payload": _input_payload_for_job(body),
                "created_at": datetime.now().isoformat(),
                "updated_at": datetime.now().isoformat()
            }).execute()
            logger.info("✅ Job created in database")
        except Exception as db_error:
            # input_payload arrived with migration 057. A database that has
            # not had it applied must not stop merchants generating sites,
            # so the insert is retried without it — loudly, because a run
            # with no stored input is a run nobody can audit afterwards.
            logger.error(f"❌ Failed to create job: {db_error}")
            try:
                supabase.table("generation_jobs").insert({
                    "job_id": job_id,
                    "status": "processing",
                    "progress": 0,
                    "description": description,
                    "user_id": user_id,
                    "created_at": datetime.now().isoformat(),
                    "updated_at": datetime.now().isoformat()
                }).execute()
                logger.error(
                    "⚠️ Job created WITHOUT input_payload — migration 057 not "
                    "applied on this database; this run cannot be audited"
                )
            except Exception as retry_error:
                logger.error(f"❌ Failed to create job (retry): {retry_error}")
                return JSONResponse(status_code=500, content={
                    "success": False,
                    "error": f"Database error: {str(retry_error)}"
                })

    # The start counts against the limits only now that the job exists.
    _access.record_start(identity, client_addr)

    # Run generation with asyncio (NOT BackgroundTasks!)
    asyncio.create_task(run_generation_task(
        job_id,
        description,
        user_email,
        user_id,
        images,
        features,
        delivery,
        address,
        social_media,
        payment,
        business_name,
        whatsapp_number,
        language,
        image_choice=image_choice,
        color_mode=color_mode,
        template_id=template_id,
        design_style=design_style,
        design_brief=design_brief,
        design_freedom=design_freedom,
        business_type=explicit_business_type,
        hero_image_prompt=hero_image_prompt,
        logo=logo_url,
        menu_items=supplied_menu_items,
        show_prices=show_prices,
        hero_video=hero_video_wanted,
        opening_hours=opening_hours,
        multi_style=multi_style and preferred_plan is None,
        preferred_plan=preferred_plan,
        request_stash=_stash_request_body(body) if (multi_style and preferred_plan is None) else None,
        location_fixups=location_fixups or None,
        is_24h=is_24h,
        testimonials=supplied_testimonials,
        promo_text=promo_text,
        requested_subdomain=_requested_subdomain(body),
    ))

    logger.info(f"🚀 Job started: {job_id}")

    return {
        "success": True,
        "job_id": job_id,
        "status": "processing"
    }


@app.get("/api/test-ai", dependencies=[Depends(require_admin)])
async def test_ai():
    """Test all services"""
    return {
        "keys": {
            "deepseek": bool(DEEPSEEK_API_KEY),
            "qwen": bool(QWEN_API_KEY),
            "stability": bool(STABILITY_API_KEY),
            "cloudinary": bool(CLOUDINARY_CLOUD_NAME)
        }
    }


# ==================== ANALYTICS ENDPOINTS ====================

@app.post("/api/analytics/track", status_code=204)
async def track_pageview(
    request: TrackEventRequest, req: Request, background_tasks: BackgroundTasks
):
    """Track a pageview from a published website — fire-and-forget.

    Always answers 204 immediately; every DB touch (opt-out lookup,
    hostname→website resolution, rollup RPC) runs as a background task so
    a traffic spike on one merchant site costs this worker only header
    parsing. PDPA: DNT/Sec-GPC visitors are dropped before any work; the
    client-supplied visitor_id from old published snippets is IGNORED —
    uniques come from a daily-rotating salted server-side hash, and the
    IP/user-agent it derives from are never stored or logged.

    This path is baked into published sites' HTML — it must keep working
    for old snippets (which still send visitor_id) as well as new ones.
    """
    # Do-Not-Track / Global Privacy Control: full opt-out, no background work.
    if req.headers.get("dnt") == "1" or req.headers.get("sec-gpc") == "1":
        return Response(status_code=204)

    user_agent_string = req.headers.get("user-agent", "")
    if is_bot_user_agent(user_agent_string):
        return Response(status_code=204)

    # Capture transient identifiers now (request objects shouldn't be
    # carried into background tasks); they live only in this task's memory.
    # Use forwarded headers — on Render req.client.host is the proxy IP,
    # which would collapse distinct visitors into one hash.
    fallback_ip = req.client.host if req.client else "unknown"
    ip_address = client_ip_from_headers(req.headers, fallback=fallback_ip)

    background_tasks.add_task(
        process_pageview,
        hostname=request.project_id,
        page_path=request.page_path,
        referrer=request.referrer,
        ip=ip_address,
        user_agent=user_agent_string,
    )
    return Response(status_code=204)

# NOTE: the legacy unauthenticated GET /api/analytics/{project_id} and
# /realtime endpoints were removed — merchant analytics reads now live at
# /api/v1/analytics/* (authenticated, ownership-checked, tier-clamped).


# ==================== SUBDOMAIN PUBLISHING ENDPOINTS ====================

def _extract_embedded_website_id(html: str) -> Optional[str]:
    """Return the data-website-id a generated page was built with.

    The generator injects the widgets with data-website-id="<uuid>" and
    persists a matching pre-payment draft row under that id. The publish path
    uses this to match the incoming HTML back to its draft so it can FLIP the
    draft to published instead of inserting a duplicate row. Read BEFORE
    fix_website_id_in_html rewrites the ids.
    """
    if not html:
        return None
    m = re.search(r'data-website-id=["\']([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})["\']', html)
    if m:
        return m.group(1)
    # A page built without a widget carries its id in the head instead.
    from app.services.site_stamp import stamped_site_id
    return stamped_site_id(html)


def fix_website_id_in_html(html: str, correct_website_id: str) -> str:
    """
    Ensure all website_id references in HTML use the database record ID.
    """
    if not html:
        return html

    # data-website-id attribute (supports single or double quotes)
    html = re.sub(
        r'data-website-id=(["\'])([^"\']*)(["\'])',
        f'data-website-id="{correct_website_id}"',
        html
    )

    # The id in the head of a generated page (see app/services/site_stamp.py)
    from app.services.site_stamp import restamp_site_id
    html = restamp_site_id(html, correct_website_id)

    # JS initializer: websiteId: '...'
    html = re.sub(
        r"websiteId:\s*['\"]([^'\"]*)['\"]",
        f"websiteId: '{correct_website_id}'",
        html
    )

    # Delivery URL: binaapp.my/delivery/{id}
    html = re.sub(
        r'binaapp\.my/delivery/[a-f0-9-]+',
        f'binaapp.my/delivery/{correct_website_id}',
        html
    )

    # Inline ordering system constant
    html = re.sub(
        r"const WEBSITE_ID = ['\"]([^'\"]*)['\"]",
        f"const WEBSITE_ID = '{correct_website_id}'",
        html
    )

    # Optional global injection if present
    html = re.sub(
        r'window\.BINAAPP_WEBSITE_ID\s*=\s*["\'][^"\']*["\']',
        f'window.BINAAPP_WEBSITE_ID = "{correct_website_id}"',
        html
    )

    # Placeholder replacement if any
    html = html.replace("{{WEBSITE_ID}}", correct_website_id)

    return html


def replace_template_placeholders(html: str, request_data: dict) -> str:
    """
    Replace {{placeholder}} strings in generated HTML with actual user data.
    Must run BEFORE saving HTML to database/storage.
    """
    if not html or not request_data:
        return html or ""

    # === Detect primary color from template (used for menu + hours) ===
    primary_color = '#3B82F6'
    color_patterns = [
        ('#34d399', r'text-\[#34d399\]'),
        ('#D4AF37', r'text-\[#D4AF37\]'),
        ('#C084FC', r'text-\[#C084FC\]'),
        ('#00FFFF', r'text-\[#00FFFF\]'),
        ('#3B82F6', r'text-\[#3B82F6\]'),
        ('#ff6b35', r'text-\[#ff6b35\]'),
    ]
    for color, pattern in color_patterns:
        if re.search(pattern, html):
            primary_color = color
            break

    # === WhatsApp Number ===
    phone = ''
    delivery = request_data.get('delivery', {}) or {}
    if isinstance(delivery, dict):
        phone = delivery.get('whatsapp', '') or delivery.get('phone', '') or ''
    if not phone:
        phone = request_data.get('phone', '') or request_data.get('whatsapp', '') or ''

    if not phone:
        desc = request_data.get('description', '') or ''
        phone_match = re.search(r'(\+?6?0\d[\d\s-]{7,12})', desc)
        if phone_match:
            phone = phone_match.group(1).strip()

    if phone:
        wa_number = re.sub(r'[^0-9]', '', phone)
        if wa_number.startswith('0'):
            wa_number = '60' + wa_number[1:]
        elif not wa_number.startswith('60'):
            wa_number = '60' + wa_number
        # The injected WhatsApp button uses the '+60...' default, which
        # 'wa\.me/\d+' never matched — the plain replaces below then swapped
        # the default for the RAW user phone (e.g. wa.me/019-5551234), a link
        # WhatsApp rejects. Match '+', spaces and dashes in the phone segment
        # so every wa.me link ends up as the normalized digits-only number.
        html = re.sub(r'wa\.me/[+\d][\d\s\-+]*', f'wa.me/{wa_number}', html)
        html = html.replace('+60123456789', phone)
        html = html.replace('60123456789', phone)

    # === Address ===
    address = ''
    if isinstance(delivery, dict):
        address = delivery.get('address', '') or delivery.get('location', '') or ''
    if not address:
        address = request_data.get('address', '') or request_data.get('location', '') or ''
    if not address:
        desc = request_data.get('description', '') or ''
        loc_match = re.search(r'(?:[Bb]ased in|[Ll]ocated in|[Dd]i|[Ll]okasi)\s+([^,.!]+)', desc)
        if loc_match:
            address = loc_match.group(1).strip()

    html = html.replace('{{address}}', address or 'Hubungi kami untuk alamat')

    # === Menu Items ===
    menu_items = request_data.get('menu_items', []) or []

    if '{{menu_items_html}}' in html:
        if menu_items and len(menu_items) > 0:
            cards = []
            for item in menu_items:
                if isinstance(item, dict):
                    name = item.get('name', '') or item.get('title', '') or 'Item'
                    price = item.get('price', '')
                    desc = item.get('description', '') or ''
                    image = item.get('image', '') or item.get('image_url', '') or ''
                elif isinstance(item, str):
                    name = item
                    price = ''
                    desc = ''
                    image = ''
                else:
                    continue

                img_html = ''
                if image:
                    img_html = f'<div class="aspect-video overflow-hidden rounded-t-2xl"><img src="{image}" alt="{name}" class="w-full h-full object-cover" loading="lazy"></div>'

                price_str = str(price) if price else ''
                price_display = ''
                if price_str:
                    if not price_str.startswith('RM'):
                        price_str = f'RM{price_str}'
                    price_display = f'<span class="text-lg font-bold" style="color:{primary_color}">{price_str}</span>'

                card = f'''<div class="bg-white/5 backdrop-blur-xl border border-white/10 rounded-2xl overflow-hidden hover:border-white/20 transition-all duration-500">
                    {img_html}
                    <div class="p-6">
                        <div class="flex justify-between items-start mb-3">
                            <h3 class="text-xl font-bold">{name}</h3>
                            {price_display}
                        </div>
                        {f'<p class="text-gray-400 text-sm">{desc}</p>' if desc else ''}
                    </div>
                </div>'''
                cards.append(card)

            html = html.replace('{{menu_items_html}}', '\n'.join(cards))
        else:
            html = html.replace('{{menu_items_html}}',
                '<div class="col-span-full text-center py-8"><p class="text-gray-500">Menu akan dikemaskini tidak lama lagi.</p></div>')

    # === Operating Hours ===
    hours = request_data.get('operating_hours', []) or request_data.get('hours', []) or []
    fulfillment = request_data.get('fulfillment', {}) or {}
    if not hours and isinstance(fulfillment, dict):
        hours = fulfillment.get('operating_hours', []) or fulfillment.get('hours', []) or []

    if '{{operating_hours_html}}' in html:
        if hours and len(hours) > 0:
            items = []
            for h in hours:
                if isinstance(h, dict):
                    days = h.get('days', '') or h.get('day', '') or h.get('label', '')
                    time_val = h.get('hours', '') or h.get('time', '') or h.get('open', '')
                    if not time_val:
                        open_time = h.get('open_time', '') or h.get('from', '')
                        close_time = h.get('close_time', '') or h.get('to', '')
                        if open_time and close_time:
                            time_val = f'{open_time} - {close_time}'
                elif isinstance(h, str):
                    days = h
                    time_val = ''
                else:
                    continue

                items.append(f'''<li class="flex justify-between items-center pb-4 border-b border-white/10">
                    <span class="text-lg">{days}</span>
                    <span class="font-bold" style="color:{primary_color}">{time_val}</span>
                </li>''')

            html = html.replace('{{operating_hours_html}}', '\n'.join(items))
        else:
            html = html.replace('{{operating_hours_html}}',
                '<li class="text-gray-500">Sila hubungi kami untuk waktu operasi</li>')

    # === Other common placeholders ===
    business_name = request_data.get('project_name', '') or request_data.get('business_name', '') or ''
    html = html.replace('{{business_name}}', business_name)
    html = html.replace('{{tagline}}', request_data.get('tagline', '') or '')
    html = html.replace('{{email}}', request_data.get('email', '') or '')

    # === SAFETY NET: Remove ANY remaining {{placeholders}} ===
    html = re.sub(r'\{\{[a-zA-Z_]+\}\}', '', html)

    return html


@app.post("/api/draft/publish-intent")
async def save_publish_intent(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """Persist the project name + subdomain the user typed in the publish modal
    onto their most-recent pre-payment draft.

    Why this exists: a free-account user types PROJECT NAME and SUBDOMAIN in the
    publish modal, then clicks Publish — but the free-tier gate diverts them to
    the upgrade/payment flow BEFORE /api/publish runs, so those two inputs used
    to live only in browser state and were lost. After payment,
    _promote_pending_draft_for_user() turned the draft live using the AI-derived
    business name and a regenerated slug. The frontend calls this endpoint right
    before diverting to payment so the user's choices survive to promotion:
      • name + business_name  → the typed project name (also rewritten into the
        already-generated html_content so the live site renders it, best-effort)
      • requested_subdomain   → the typed subdomain (promotion prefers it)

    Idempotent and best-effort: no draft (e.g. anonymous build) is a logged
    no-op, never an error, and must never block the payment flow.
    """
    user_id = current_user.get("sub") or current_user.get("id")
    if not user_id:
        return JSONResponse(status_code=401, content={"success": False, "error": "Unauthorized"})

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})

    project_name = (body.get("project_name") or body.get("name") or "").strip()
    raw_subdomain = (body.get("subdomain") or "").lower().strip()
    requested_subdomain = re.sub(r"[^a-z0-9-]", "", raw_subdomain)

    if not supabase:
        return JSONResponse(status_code=200, content={"success": False, "error": "storage unavailable"})

    try:
        draft_resp = (
            supabase.table("websites")
            .select("id,html_content,business_name,name")
            .eq("user_id", user_id)
            .eq("status", "pending_payment")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
    except Exception as q_err:
        logger.warning(f"⚠️ publish-intent: draft lookup failed for user {user_id}: {q_err}")
        return JSONResponse(status_code=200, content={"success": False, "error": "lookup failed"})

    if not draft_resp.data:
        logger.info(f"⏭️ publish-intent no-op for user {user_id}: no pending_payment draft")
        return JSONResponse(status_code=200, content={"success": False, "error": "no draft"})

    draft = draft_resp.data[0]
    draft_id = draft["id"]

    # The name/business_name/html_content write and the requested_subdomain write
    # are done SEPARATELY on purpose. requested_subdomain (migration 044) may not
    # be applied to this database yet; bundling it with the name write would make
    # the whole UPDATE fail on the missing column and silently drop the name too.
    # Splitting them means the name always lands, and the subdomain is best-effort.
    core_update: dict = {"updated_at": datetime.now().isoformat()}

    if project_name:
        core_update["name"] = project_name
        core_update["business_name"] = project_name
        # Rewrite the AI-baked business name in the already-generated HTML so the
        # live site renders the user's typed name. Best-effort, case-insensitive,
        # and fully guarded — a failure here must never block saving the intent.
        old_name = (draft.get("business_name") or draft.get("name") or "").strip()
        html = draft.get("html_content") or ""
        if old_name and html and old_name.lower() != project_name.lower():
            try:
                core_update["html_content"] = re.sub(
                    re.escape(old_name), project_name, html, flags=re.IGNORECASE
                )
            except Exception as rw_err:
                logger.warning(f"⚠️ publish-intent: HTML name rewrite skipped for draft {draft_id}: {rw_err}")

    # name_saved/subdomain_saved reflect ROWS ACTUALLY CHANGED (len(result.data)),
    # not merely "the UPDATE didn't throw" — so a status-race or wrong-row match
    # that touches 0 rows is reported as not-saved instead of a false positive.
    name_saved = False
    if len(core_update) > 1:  # more than just updated_at
        try:
            _res = supabase.table("websites").update(core_update).eq(
                "id", draft_id
            ).eq("status", "pending_payment").execute()
            name_saved = bool(project_name) and bool(_res.data)
        except Exception as u_err:
            logger.warning(f"⚠️ publish-intent: name update failed for {draft_id}: {u_err}")

    subdomain_saved = False
    # binaapp.my / mysyg.com, picked in the publish modal. Written on its own
    # (migration 061 may not be applied) and read back at promotion.
    from app.services.site_domains import normalize_site_domain as _norm_sd
    _intent_domain = _norm_sd(body.get("site_domain"))
    if _intent_domain:
        try:
            supabase.table("websites").update({"site_domain": _intent_domain}).eq(
                "id", draft_id
            ).eq("status", "pending_payment").execute()
        except Exception as d_err:
            logger.warning(f"⚠️ publish-intent: site_domain not saved for {draft_id} (migration 061?): {d_err}")

    if requested_subdomain:
        try:
            _res = supabase.table("websites").update(
                {"requested_subdomain": requested_subdomain}
            ).eq("id", draft_id).eq("status", "pending_payment").execute()
            subdomain_saved = bool(_res.data)
        except Exception as s_err:
            # Almost certainly the column is missing (migration 044 not applied).
            # Promotion degrades to slug-from-name in that case, so this is a
            # recoverable warning, not a failure of the whole request.
            logger.warning(
                f"⚠️ publish-intent: requested_subdomain not saved for {draft_id} "
                f"(is migration 044 applied?): {s_err}"
            )

    logger.info(
        f"✅ [PUBLISH INTENT] draft {draft_id} user {user_id} "
        f"name={'saved' if name_saved else 'unchanged'} "
        f"requested_subdomain={'saved' if subdomain_saved else 'NOT saved'}"
    )
    return JSONResponse(
        status_code=200,
        content={"success": True, "name_saved": name_saved, "subdomain_saved": subdomain_saved},
    )


@app.post("/api/publish")
async def publish_website(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Publish website to subdomain.

    This endpoint:
    1. Creates/updates website record in database (CRITICAL for dashboard visibility)
    2. Uploads HTML to Supabase Storage for serving
    3. Optionally sets up delivery system (menu, zones, settings)

    The database record MUST be created for the website to appear in user's dashboard.
    """

    logger.info("📤 PUBLISH REQUEST RECEIVED")

    # Get Supabase credentials from environment
    SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
    SUPABASE_KEY = (
        os.getenv("SUPABASE_SERVICE_KEY") or
        os.getenv("SUPABASE_SERVICE_ROLE_KEY") or
        os.getenv("SUPABASE_KEY") or
        os.getenv("SUPABASE_ANON_KEY") or
        ""
    )

    if not SUPABASE_URL or not SUPABASE_KEY:
        logger.error("❌ Supabase credentials not configured!")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "Storage not configured. Check SUPABASE_URL and SUPABASE_SERVICE_KEY environment variables."
            }
        )

    try:
        body = await request.json()
        logger.info(f"📤 Request body keys: {list(body.keys())}")
    except Exception as e:
        logger.error(f"❌ Failed to parse request: {e}")
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})

    # Extract data (support multiple field names)
    html_content = body.get("html_content") or body.get("html_code") or body.get("html") or ""
    subdomain = (body.get("subdomain") or "").lower().strip()
    project_name = body.get("project_name") or body.get("name") or subdomain
    website_id = body.get("website_id")  # Optional: caller can provide stable UUID
    user_id = current_user.get("sub") or current_user.get("id")
    features = body.get("features") or {}
    delivery = body.get("delivery") or None
    menu_items_payload = body.get("menu_items") or []

    logger.info(f"📤 Subdomain: {subdomain}, Name: {project_name}")
    logger.info(f"📤 HTML length: {len(html_content)} chars")

    # A preview (pictures still being drawn) is to look at, never to
    # publish: its placeholders must not reach a live site.
    if _late_images.has_pending_images(html_content):
        return JSONResponse(status_code=409, content=_late_images.preview_not_publishable(body.get("language")))
    # Pictures that were finished after this browser fetched the page
    # (the build ended without waiting for them) go in before it is live.
    html_content = build_preview.with_late_images(html_content, _extract_embedded_website_id(html_content))

    if not user_id:
        return JSONResponse(status_code=401, content={"success": False, "error": "Unauthorized"})

    # "Terbitkan ke subdomain" (My Projects): publish one of the caller's
    # drafts OVER one of their live sites. Everything is resolved from the
    # two rows server-side (ownership, the draft's HTML re-pointed at the
    # live row, its menu and business fields); the client's own fields are
    # ignored. See app/services/draft_replace.py.
    draft_replaces_other_site = False
    draft_takes_own_subdomain = False
    if body.get("draft_id") and body.get("replace_website_id"):
        if not supabase:
            return JSONResponse(status_code=500, content={"success": False, "error": "Database not configured"})
        from app.services.draft_replace import resolve_replace_request
        _fields, _refusal = resolve_replace_request(
            supabase, user_id, str(body.get("draft_id")), str(body.get("replace_website_id")),
        )
        if _refusal:
            return JSONResponse(status_code=_refusal[0], content=_refusal[1])
        # Decided from the two rows, never taken from the client.
        draft_replaces_other_site = bool(_fields.pop("replaces_other_site", False))
        body = {k: v for k, v in body.items() if k not in ("html_content", "html_code", "html")}
        body.update(_fields)
        html_content = body["html_content"]
        subdomain = body["subdomain"]
        project_name = body["project_name"]
        website_id = body["website_id"]
        features = body.get("features") or {}
        delivery = body.get("delivery") or None
        menu_items_payload = body.get("menu_items") or []
    # The same dialog's other choice: the draft goes live on an address of
    # its OWN (draft_id + subdomain, no site to replace). The draft row is
    # promoted in place, and counts as a new website below.
    elif body.get("draft_id"):
        if not supabase:
            return JSONResponse(status_code=500, content={"success": False, "error": "Database not configured"})
        from app.services.draft_replace import resolve_own_subdomain_request
        _fields, _refusal = resolve_own_subdomain_request(
            supabase, user_id, str(body.get("draft_id")), body.get("subdomain"),
        )
        if _refusal:
            return JSONResponse(status_code=_refusal[0], content=_refusal[1])
        _site_domain = body.get("site_domain")
        # Everything comes from the draft row; only the address is the client's.
        body = {**_fields, **({"site_domain": _site_domain} if _site_domain else {})}
        draft_takes_own_subdomain = True
        html_content = body["html_content"]
        subdomain = body["subdomain"]
        project_name = body["project_name"]
        website_id = body["website_id"]
        features = {}
        delivery = None
        menu_items_payload = body.get("menu_items") or []

    # EMAIL VERIFICATION GATE: publishing requires a verified email.
    # Sign up + use the builder stays open; publishing is blocked until the
    # owner confirms their email via the 6-digit code. The frontend keys off
    # the X-Email-Verification-Required header to prompt for the code.
    if settings.EMAIL_VERIFICATION_ENABLED:
        if not await supabase_service.is_email_verified(user_id):
            logger.warning(f"⛔ Publish blocked: email not verified for user {user_id}")
            return JSONResponse(
                status_code=403,
                headers={"X-Email-Verification-Required": "true"},
                content={
                    "success": False,
                    "error": "email_not_verified",
                    "message": (
                        "Sila sahkan e-mel anda sebelum menerbitkan website. "
                        "/ Please verify your email before publishing."
                    ),
                },
            )

    # Validate inputs
    if not html_content:
        return JSONResponse(status_code=400, content={"success": False, "error": "No HTML content provided"})

    if not subdomain:
        return JSONResponse(status_code=400, content={"success": False, "error": "No subdomain provided"})

    # Clean subdomain (only lowercase letters, numbers, hyphens)
    subdomain = re.sub(r'[^a-z0-9-]', '', subdomain)
    if len(subdomain) < 2:
        return JSONResponse(status_code=400, content={"success": False, "error": "Subdomain too short (min 2 chars)"})

    # HTML auto-repair (PR #668) runs before the structural-integrity gate.
    # html5lib re-emits balanced HTML so the validator only fires for
    # genuinely catastrophic input. Disable with HTML_AUTO_REPAIR_ENABLED=0.
    from app.services.html_repair import repair_html
    html_content, _repair_info = repair_html(html_content, context=subdomain)
    if _repair_info.get("skipped"):
        logger.info(
            f"🔧 HTML repair skipped for {subdomain}: "
            f"{_repair_info.get('skipped_reason')}"
        )
    else:
        logger.info(
            f"🔧 HTML repair report for {subdomain}: {_repair_info}"
        )

    # Quality floor (§8) at publish: the Tailwind Play CDN is replaced with
    # compiled CSS when TAILWIND_PRECOMPILE is on and the CLI is reachable;
    # otherwise the page keeps the CDN and the floor only records it.
    try:
        from app.services.quality_floor import apply_quality_floor as _apply_floor
        from app.services import tailwind_precompile as _twp
        _compiled_css = None
        if _twp.enabled() and _twp.available():
            _compiled_css = await _twp.compile_css(html_content)
        html_content, _floor = _apply_floor(html_content, language=str(body.get("language") or "ms"), precompiled_css=_compiled_css)
        if _floor.applied:
            logger.info(f"🧱 Quality floor at publish ({subdomain}): {_floor.applied}")
    except Exception as _floor_err:
        logger.warning(f"⚠️ Quality floor at publish skipped: {_floor_err}")

    # HTML structural-integrity gate (Item 5 / Option B).
    # Refuses to publish HTML with unclosed mid-body tags or missing </html>,
    # which is the failure mode that put jiwa/huil/juio in production with
    # broken layouts. Override with ?force=true (audit-logged).
    from app.utils.html_balance import is_html_balanced
    # Not overridable: the repair above turns a page cut off inside <head> into
    # a perfectly balanced page with an empty body, which passes the gate.
    if not has_renderable_body(html_content):
        logger.error(f"🛑 PUBLISH BLOCKED subdomain={subdomain} user_id={user_id}: the page shows nothing")
        return JSONResponse(
            status_code=422,
            content={
                "success": False,
                "error": "page_empty",
                "message": "Laman web ini kosong dan tidak boleh diterbitkan. Sila jana semula laman web anda.",
                "message_en": "This website is empty and cannot be published. Please regenerate the website.",
            },
        )
    is_balanced, unbalanced = is_html_balanced(html_content)
    force = (request.query_params.get("force") or "").lower() in ("1", "true", "yes")
    if not is_balanced:
        if force:
            logger.warning(
                f"⚠️ PUBLISH OVERRIDE (?force=true) subdomain={subdomain} "
                f"user_id={user_id} unbalanced_tags={unbalanced} — proceeding anyway"
            )
        else:
            logger.error(
                f"🛑 PUBLISH BLOCKED subdomain={subdomain} user_id={user_id} "
                f"unbalanced_tags={unbalanced}"
            )
            return JSONResponse(
                status_code=422,
                content={
                    "success": False,
                    "error": "html_structure_invalid",
                    "message": "Laman web ini ada masalah struktur HTML dan tidak boleh diterbitkan. Sila jana semula laman web anda.",
                    "message_en": "This website has invalid HTML structure and cannot be published. Please regenerate the website.",
                }
            )

    try:
        # Ensure we have a stable website UUID for delivery widget + DB rows
        if not website_id:
            website_id = str(uuid.uuid4())

        # Promote a pre-payment DRAFT instead of creating a second row.
        # The generator persists finished HTML as a status='pending_payment'
        # draft keyed on the website_id it embedded as data-website-id. The
        # frontend mints a fresh random website_id for publish, so to FLIP the
        # existing draft (rather than orphan it and insert a duplicate) we pull
        # the embedded id back out of the HTML and reuse that row. Promotion is
        # still a first publish, so it runs check_limit + increment_usage below
        # (drafts are excluded from the quota count until they go live here).
        # A draft published to its own subdomain from My Projects names its
        # row outright (website_id IS the draft): a promotion by definition.
        is_promotion = draft_takes_own_subdomain
        if not is_promotion and supabase and html_content and user_id and user_id not in ("anonymous", "demo-user", "guest"):
            _embedded_id = _extract_embedded_website_id(html_content)
            if _embedded_id and _embedded_id != website_id:
                try:
                    _draft = supabase.table("websites").select(
                        "id, user_id, status"
                    ).eq("id", _embedded_id).limit(1).execute()
                    if _draft.data:
                        _drow = _draft.data[0]
                        # The address may already carry another of their
                        # sites (the same shop rebuilt and published again):
                        # that row is the one to republish, decided below.
                        _held = supabase.table("websites").select("id").eq(
                            "subdomain", subdomain
                        ).limit(1).execute()
                        _holder = (_held.data or [{}])[0].get("id")
                        _address_free = not _holder or _holder == _embedded_id
                        if (
                            _address_free
                            and _drow.get("status") == "pending_payment"
                            and _drow.get("user_id") in (None, user_id)
                        ):
                            website_id = _embedded_id  # reuse → upsert flips it to published
                            is_promotion = True
                            logger.info(
                                f"🪪 Promoting pre-payment draft {_embedded_id} → published "
                                f"for user {user_id}"
                            )
                except Exception as _promo_err:
                    logger.warning(f"⚠️ Draft promotion lookup failed (continuing): {_promo_err}")

        # Prevent ID collisions across users and determine if this is a NEW website
        is_new_website = True
        if supabase:
            existing = supabase.table("websites").select("id, user_id").eq("id", website_id).limit(1).execute()
            if existing.data:
                existing_owner = existing.data[0].get("user_id")
                if existing_owner and existing_owner != user_id:
                    return JSONResponse(
                        status_code=403,
                        content={"success": False, "error": "Website ID belongs to another user"}
                    )
                is_new_website = False  # Existing website being updated

        # Also detect republish by subdomain ownership (frontend sends new UUID
        # each time). Reusing that row is right for a merchant republishing
        # THEIR OWN site and catastrophic otherwise: a second site published to
        # a subdomain already carrying a live one silently replaced it, and the
        # first site stopped existing (Run 1: Kedai Runcit Pak Din was
        # overwritten by Gerai Burger Malam Adik, same row, same created_at).
        # A different site on an occupied subdomain is refused unless the
        # merchant has said, in so many words, to replace what is there.
        # A draft published over a different business's page ("Terbitkan ke
        # subdomain") names the row itself, so the subdomain check below
        # never runs for it: the replacement is known from the draft step.
        replacing_live_site = draft_replaces_other_site
        replace_existing = bool(body.get("replace_existing"))
        if is_new_website and supabase and subdomain:
            try:
                sub_check = (
                    supabase.table("websites")
                    .select("id, user_id, business_name, name, status, is_published, subdomain")
                    .eq("subdomain", subdomain)
                    .limit(1)
                    .execute()
                )
                if sub_check.data:
                    existing_row = sub_check.data[0]
                    existing_sub_owner = existing_row.get("user_id")
                    if existing_sub_owner and existing_sub_owner != user_id:
                        return JSONResponse(
                            status_code=400,
                            content={"success": False, "error": f"Subdomain '{subdomain}' sudah digunakan oleh pengguna lain."}
                        )
                    if existing_sub_owner == user_id:
                        from app.services.publish_guard import (
                            occupant_name,
                            replaces_other_site,
                            subdomain_conflict,
                        )
                        incoming_name = str(
                            body.get("business_name") or body.get("project_name") or body.get("name") or ""
                        ).strip()
                        conflict = subdomain_conflict(
                            existing_row, incoming_name, subdomain, replace_existing
                        )
                        if conflict:
                            logger.warning(
                                f"🛑 PUBLISH REFUSED subdomain={subdomain} is live as "
                                f"{occupant_name(existing_row)!r}; incoming site is "
                                f"{incoming_name!r}"
                            )
                            return JSONResponse(status_code=409, content=conflict)
                        is_new_website = False
                        website_id = existing_row["id"]  # Reuse existing website ID
                        replacing_live_site = replaces_other_site(existing_row, incoming_name)
                        logger.info(
                            f"📝 Republish detected via subdomain match: {subdomain} "
                            + (
                                f"(REPLACING {occupant_name(existing_row)!r})"
                                if replacing_live_site
                                else "(same site)"
                            )
                        )
            except Exception as sub_err:
                logger.warning(f"⚠️ Subdomain ownership check failed: {sub_err}")

        # CRITICAL: Enforce subscription limit for NEW websites.
        # A draft promotion is the website's first publish, so it must pass the
        # quota gate too (the draft was excluded from the count until now).
        # Uses sub_service which has its own httpx client (independent of global supabase)
        if is_new_website or is_promotion:
            try:
                limit_result = await sub_service.check_limit(user_id, "create_website")
                logger.info(f"📊 Limit check for user {user_id}: {limit_result}")

                if not limit_result.get("allowed"):
                    logger.warning(f"🚫 Website limit reached for user {user_id}: {limit_result.get('message')}")
                    return JSONResponse(
                        status_code=403,
                        content={
                            "success": False,
                            "error": "subscription_limit_reached",
                            "message": limit_result.get("message", "Had website dicapai. Upgrade plan atau beli addon."),
                            "current_usage": limit_result.get("current_usage"),
                            "limit": limit_result.get("limit"),
                            "can_buy_addon": limit_result.get("can_buy_addon", False),
                            "addon_type": limit_result.get("addon_type"),
                            "addon_price": limit_result.get("addon_price"),
                            "upgrade_url": "/dashboard/billing"
                        }
                    )

                # If using addon credit, consume it
                if limit_result.get("using_addon"):
                    await sub_service.use_addon_credit(user_id, "website")
                    logger.info(f"🧾 Consumed website addon credit for user {user_id}")
            except Exception as limit_err:
                # FAIL CLOSED: If we can't verify the limit, block the creation
                logger.error(f"❌ Limit check failed for user {user_id}: {limit_err}")
                return JSONResponse(
                    status_code=500,
                    content={
                        "success": False,
                        "error": "limit_check_failed",
                        "message": "Gagal menyemak had penggunaan. Sila cuba lagi."
                    }
                )

        # Free-tier gate: subdomain publish requires can_publish_subdomain feature.
        from app.services.plan_features import can_publish_subdomain as _cps
        if not await _cps(user_id):
            logger.warning(f"🚫 User {user_id} on free plan attempted subdomain publish")
            return JSONResponse(
                status_code=403,
                content={
                    "success": False,
                    "error": "subscription_required",
                    "message": "Pelan percuma tidak boleh terbit ke subdomain. Upgrade ke Starter (RM5/bulan) untuk meneruskan.",
                    "required_plan": "starter",
                    "upgrade_url": "/dashboard/billing"
                }
            )
        # A granted publish trial starts its 7 days at the first publish.
        from app.services.publish_trial import start_publish_trial_clock
        await start_publish_trial_clock(user_id)

        # Ensure HTML uses the database record website_id
        html_content = fix_website_id_in_html(html_content, website_id)

        # Per-website analytics opt-out (migration 038): if the merchant
        # has toggled analytics off for this website, strip the
        # <!-- BinaApp Analytics --> <script> block before saving so the
        # tracker never reaches the visitor's browser. New websites have
        # analytics_enabled=true by default so this is a no-op for them.
        if not _website_analytics_enabled(website_id):
            stripped = _strip_analytics_block(html_content)
            if stripped != html_content:
                logger.info(
                    f"📊 Analytics disabled for website {website_id} — stripped "
                    f"tracking block ({len(html_content) - len(stripped)} chars removed)"
                )
                html_content = stripped

        # REPLACE PLACEHOLDERS WITH ACTUAL USER DATA
        html_content = replace_template_placeholders(html_content, body)
        logger.info(f"📤 HTML after placeholder replacement: {len(html_content)} chars")

        # CRITICAL: Inject chat widget script for customer-owner communication
        # The chat button must be visible on ALL published websites — but only
        # ONE chat entry point per page: skip when the script tag or the
        # inline chat button from inject_ordering_system is already present.
        if (
            "widgets/chat-widget.js" not in html_content
            and "binaapp-inline-chat-btn" not in html_content
        ):
            chat_widget_tag = f'''
<!-- BinaApp Chat Widget - Customer to Owner Chat -->
<script src="https://binaapp-backend.onrender.com/static/widgets/chat-widget.js"
        data-website-id="{website_id}"
        data-api-url="https://binaapp-backend.onrender.com"></script>'''
            if "</body>" in html_content:
                html_content = insert_before_body(html_content, chat_widget_tag)
            else:
                html_content += chat_widget_tag
            logger.info(f"✅ Chat widget injected for website {website_id}")

        # ── Bug 3: a map that shows where the business is ──────────────
        # Resolve the address (sent explicitly, or whatever the page's map is
        # already searching for), geocode it once, and point every map iframe
        # at the coordinates with a pin at zoom 16. Failure of any step
        # leaves the page as generated and never blocks the publish.
        map_geo = {"lat": None, "lng": None, "address": None}
        try:
            from app.services.map_embed import (
                build_map_embed_src, extract_map_address, has_map_embed, rewrite_map_embeds,
            )
            _addr = (body.get("address") or body.get("location_address") or "").strip() \
                or (extract_map_address(html_content) or "")
            from app.services.data_consistency import prefer_full_address
            _addr = prefer_full_address(
                _addr, body.get("description"), body.get("business_description"), body.get("design_brief"),
            ) or _addr
            if _addr and has_map_embed(html_content):
                map_geo["address"] = _addr[:300]
                try:
                    from app.core.geocoder import geocode_address
                    _geo = await asyncio.wait_for(geocode_address(_addr), timeout=8.0)
                    if getattr(_geo, "found", False):
                        map_geo["lat"], map_geo["lng"] = float(_geo.lat), float(_geo.lng)
                except Exception as _geo_err:
                    logger.warning(f"🗺️ Geocode failed for an address of {len(_addr)} chars: {_geo_err} — using address search embed")
                _src = build_map_embed_src(lat=map_geo["lat"], lng=map_geo["lng"], address=_addr)
                if _src:
                    html_content = rewrite_map_embeds(html_content, _src)
                logger.info(
                    f"🗺️ Map: address={_addr[:60]!r} lat={map_geo['lat']} lng={map_geo['lng']} "
                    f"mode={'pin@z16' if map_geo['lat'] is not None else 'encoded-search'}"
                )
        except Exception as _map_err:
            logger.warning(f"🗺️ Map embed step skipped: {_map_err}")

        # A hero video prepared while the page was still generating (see
        # hero_video.prepare_hero_video) is put on the page NOW, so the
        # site goes live carrying its clip in this same write — not static
        # for the minutes a post-publish job took. Nothing is consumed
        # here: the job is only confirmed once the upload below succeeds.
        hero_video_job_id = body.get("hero_video_job_id") or None
        hero_video_staged = {"status": "none"}
        try:
            from app.api.v1.endpoints.hero_video import (
                resolve_prepared_hero_video,
                stage_prepared_hero_video,
            )
            from app.services.zai_video_service import hero_video_enabled

            # The id the browser sent is a hint, not the record. It lives in a
            # React ref and in one instance's memory, and a reload or a
            # payment redirect between "prepare" and "publish" loses it — so
            # the ledger is asked too, by id and, failing that, by owner: a
            # stored clip this merchant paid for belongs on the site they are
            # publishing now, not refunded a day later while the page goes
            # live static and the editor makes a second one.
            if hero_video_enabled():
                hero_video_job_id = await resolve_prepared_hero_video(
                    str(hero_video_job_id) if hero_video_job_id else None, user_id
                )
            if hero_video_job_id:
                html_content, hero_video_staged = stage_prepared_hero_video(
                    str(hero_video_job_id), user_id, html_content
                )
                logger.info(
                    f"🎬 [PUBLISH] prepared hero video {hero_video_job_id}: "
                    f"{hero_video_staged.get('status')}"
                )
        except Exception as _hv_err:
            logger.warning(f"🎬 [PUBLISH] prepared hero video skipped: {_hv_err}")

        # ── Which domain the site lives on (binaapp.my / mysyg.com) ────
        # Sent by the publish modal as site_domain. A republish that omits
        # it keeps whatever the row already says (it is not written below),
        # so editing a mysyg.com site never silently moves it to binaapp.my.
        from app.services.site_domains import (
            normalize_site_domain as _norm_site_domain,
            resolve_site_domain as _resolve_site_domain,
            site_url as _site_url,
        )
        requested_site_domain = _norm_site_domain(body.get("site_domain"))
        site_domain = requested_site_domain
        if not site_domain and supabase and not is_new_website:
            try:
                _sd = supabase.table("websites").select("site_domain").eq(
                    "id", website_id
                ).limit(1).execute()
                if _sd.data:
                    site_domain = _sd.data[0].get("site_domain")
            except Exception as _sd_err:
                logger.warning(f"🌐 site_domain lookup skipped (migration 061?): {_sd_err}")
        site_domain = _resolve_site_domain(site_domain)
        published_url = _site_url(subdomain, site_domain)

        # ── Metadata that only the publish step can know ──────────────
        # The page was generated with subdomain="preview", so it still says
        # it lives at preview.binaapp.my in og:url and in the JSON-LD node,
        # and carries no canonical link at all. Shared to WhatsApp, that
        # unfurls the preview host instead of the merchant's own site.
        # Point it at where it actually lives, add the geo the map step just
        # resolved, and give it a favicon and theme colour.
        try:
            from app.services.seo_metadata import finalize_published_seo

            html_content = finalize_published_seo(
                html_content,
                published_url,
                business_name=body.get("business_name") or body.get("project_name") or "",
                geo=map_geo,
            )
        except Exception as _seo_err:
            logger.warning(f"🔎 Publish SEO finalisation skipped: {_seo_err}")

        # Delivery weight: Cloudinary uploads referenced raw (original size,
        # original format, no compression budget) and the all-families Font
        # Awesome stylesheet. Both are free to fix and both are paid for by
        # the visitor on mobile data.
        try:
            from app.services.asset_delivery import optimize_assets

            html_content, _assets = optimize_assets(html_content)
            if _assets.changed:
                logger.info(
                    f"⚡ Assets: {_assets.images_optimized} Cloudinary URL(s) "
                    f"given delivery transformations; font-awesome trimmed to "
                    f"{_assets.font_awesome_families or 'unchanged'}"
                )
        except Exception as _asset_err:
            logger.warning(f"⚡ Asset optimisation skipped: {_asset_err}")

        delivery_enabled = bool(features.get("deliverySystem")) or bool(delivery)

        # CRITICAL FIX: ALWAYS create database record BEFORE storage upload
        # Without this, websites appear in storage but NOT in dashboard
        # Previously, DB record was only created when delivery_enabled=True
        if supabase:
            try:
                logger.info(f"💾 Creating database record for website: {website_id}")
                # Migration 039 added websites.description + generation_count
                # to power the editor's regenerate flow. We persist them here
                # so a website created via the production /create → /api/publish
                # path lands with the same data shape as one created via
                # /api/v1/websites. description is only written when the
                # frontend actually sends one — republishes that omit it
                # must not null out the previously-stored prompt.
                # generation_count is only set on initial create (=1);
                # republishes leave it untouched so the regenerate counter
                # in the editor stays accurate.
                # One timestamp for both: this call IS the publish, whether
                # the row is new or an existing subdomain being republished.
                # published_at was never written on this path (the v1
                # endpoint sets it; this production one didn't), so every
                # site created via /create carried published_at=NULL.
                _published_now = datetime.now().isoformat()
                # `name` is the site's label from the publish modal; the
                # merchant's business name is its own field. Writing the
                # label into business_name left rows reading "Bhy", "Jom",
                # "Mymoon" while the pages themselves showed the real names.
                merchant_business_name = str(body.get("business_name") or "").strip() or project_name
                upsert_payload = {
                    "id": website_id,
                    "user_id": user_id,
                    "name": project_name,
                    "business_name": merchant_business_name,
                    "subdomain": subdomain,
                    "status": "published",
                    "public_url": published_url,
                    "html_content": html_content,
                    "published_at": _published_now,
                    "updated_at": _published_now,
                }
                # Learning loop (§9): the merchant published this plan's page.
                try:
                    from app.services.design_plan_store import mark_outcome as _mark_plan_outcome
                    await _mark_plan_outcome(website_id, "published")
                except Exception as _plan_err:
                    logger.warning(f"🎨 Plan outcome skipped: {_plan_err}")
                _description = body.get("description")
                if _description:
                    upsert_payload["description"] = _description
                elif replacing_live_site:
                    # Replacing a different site: every field that described the
                    # OLD business is cleared rather than left to describe the
                    # new one. The row kept Kedai Runcit Pak Din's address while
                    # serving a burger stall, which is what delivery zones, the
                    # map widget and order confirmations would have read.
                    upsert_payload["description"] = None
                # Migration 055: persist the merchant's vertical and hero-visual
                # intent. Both are only written when the client actually sends
                # them — a republish that omits them must not wipe the stored
                # value (same contract as description above). business_type is
                # canonicalised here too: the row must only ever hold a value
                # from BUSINESS_TYPE_VALUES, never a raw picker string.
                _biz_type = normalize_business_type(
                    body.get("business_type") or body.get("businessType")
                )
                if _biz_type:
                    upsert_payload["business_type"] = _biz_type
                elif replacing_live_site:
                    upsert_payload["business_type"] = None
                _hero_prompt = (body.get("hero_image_prompt") or body.get("heroImagePrompt") or "")
                _hero_prompt = str(_hero_prompt).strip()[:400]
                if _hero_prompt:
                    upsert_payload["hero_image_prompt"] = _hero_prompt
                elif replacing_live_site:
                    upsert_payload["hero_image_prompt"] = None
                # The address and its coordinates travel together, and a
                # publish that CARRIES an address field states all three —
                # including "there is no address now". map_geo only fills in
                # when the page has a map embed, so a site with no map used to
                # leave whatever the previous publish stored: after a
                # replacement the row held the old shop's street.
                _address_field_sent = "address" in body or "location_address" in body
                _body_address = str(
                    body.get("address") or body.get("location_address") or ""
                ).strip()[:300]
                if _address_field_sent or replacing_live_site:
                    upsert_payload["location_address"] = (
                        map_geo.get("address") or _body_address or None
                    )
                    upsert_payload["lat"] = map_geo.get("lat")
                    upsert_payload["lng"] = map_geo.get("lng")
                else:
                    if map_geo.get("lat") is not None and map_geo.get("lng") is not None:
                        upsert_payload["lat"] = map_geo["lat"]
                        upsert_payload["lng"] = map_geo["lng"]
                    if map_geo.get("address"):
                        upsert_payload["location_address"] = map_geo["address"]
                logger.info(
                    f"🏷️ [PUBLISH] business_type={_biz_type or '(not sent — leaving stored value)'} "
                    f"hero_image_prompt={'set' if _hero_prompt else '(not sent)'}"
                )
                if is_new_website:
                    upsert_payload["generation_count"] = 1
                if requested_site_domain or is_new_website:
                    upsert_payload["site_domain"] = site_domain
                # Migration 055 may not have been applied yet (production is
                # the only environment, so code and schema can land in either
                # order). These two columns are OPTIONAL metadata: if the
                # write fails because they don't exist, drop them and save the
                # row anyway. Losing the merchant's vertical is a bad day;
                # losing their website because of an optional column is an
                # outage, and the whole point of this change is that a wrong
                # hero beats no hero only when nothing worse is on offer.
                _OPTIONAL_055_COLUMNS = ("business_type", "hero_image_prompt", "site_domain")
                try:
                    supabase.table("websites").upsert(
                        upsert_payload, on_conflict="id"
                    ).execute()
                except Exception as _upsert_err:
                    _present = [c for c in _OPTIONAL_055_COLUMNS if c in upsert_payload]
                    _looks_like_missing_column = _present and any(
                        c in str(_upsert_err) for c in _present
                    )
                    if not _looks_like_missing_column:
                        raise
                    logger.warning(
                        f"⚠️ [WEBSITES INSERT] retrying without {_present} — "
                        f"migration 055 may not be applied yet: {_upsert_err}"
                    )
                    for _col in _present:
                        upsert_payload.pop(_col, None)
                    supabase.table("websites").upsert(
                        upsert_payload, on_conflict="id"
                    ).execute()
                if replacing_live_site:
                    # The row's hero-video columns say which clip the page
                    # carries. A page that replaced another business's has
                    # that business's clip there unless it brought its own.
                    try:
                        from app.services.hero_video_patcher import detect_hero_video
                        if not detect_hero_video(html_content):
                            supabase.table("websites").update({
                                "hero_video_url": None,
                                "hero_video_poster_url": None,
                                "hero_video_settings": None,
                            }).eq("id", website_id).execute()
                    except Exception as _video_err:
                        logger.warning(f"🎬 [PUBLISH] hero video columns not cleared: {_video_err}")
                _publish_mode = (
                    "promote-draft" if is_promotion
                    else "insert-new" if is_new_website
                    else "republish-update"
                )
                # Every named item the merchant entered, with its category —
                # not only the photographed ones, and not only when delivery
                # is on. A regeneration reads these back.
                if menu_items_payload:
                    try:
                        from app.services.menu_persistence import persist_menu_items
                        persist_menu_items(supabase, website_id, menu_items_payload)
                    except Exception as _menu_err:
                        logger.warning(f"🍽️ Menu persistence skipped: {_menu_err}")
                logger.info(
                    f"✅ [WEBSITES INSERT] id={website_id} user_id={user_id} "
                    f"status=published mode={_publish_mode} subdomain={subdomain} "
                    f"html_chars={len(html_content)}"
                )

                # CRITICAL: Sync usage_tracking after a website goes live.
                # Both a brand-new website AND a promoted draft are a first
                # publish, so both increment the live website count.
                if is_new_website or is_promotion:
                    try:
                        await sub_service.increment_usage(user_id, "create_website")
                        logger.info(f"📊 Incremented websites_count for user {user_id}")
                    except Exception as usage_err:
                        logger.warning(f"⚠️ Usage tracking increment failed for user {user_id}: {usage_err}")
            except Exception as db_err:
                logger.error(f"❌ [WEBSITES INSERT] FAILED id={website_id} user_id={user_id}: {db_err}")
                # Don't continue - if DB fails, the website will be orphaned
                return JSONResponse(
                    status_code=500,
                    content={
                        "success": False,
                        "error": f"Failed to save website record: {str(db_err)}. Please try again."
                    }
                )

        # If delivery enabled, inject widget and persist minimal menu/zones/settings (service role bypasses RLS).
        if delivery_enabled and supabase:
            try:
                api_base = "https://binaapp-backend.onrender.com"
                widget_src = f"{api_base}/widgets/delivery-widget.js"
                # Widget colour from the site's own palette, neutral dark
                # fallback — never the legacy template orange.
                from app.services.templates import resolve_widget_primary_color
                widget_primary = resolve_widget_primary_color(html_content)
                # data-business-type was missing on THIS injection path only,
                # so the widget self-defaulted to "general" and showed generic
                # copy on F&B sites. Detected from the same source the other
                # two injection sites use.
                from app.services.business_types import detect_business_type
                try:
                    widget_biz_type = detect_business_type(
                        (body.get("description") or "") or (project_name or "")
                    )
                except Exception:
                    widget_biz_type = "general"
                widget_init = f"""
<!-- BinaApp Delivery Widget -->
<script
  src="{widget_src}"
  data-website-id="{website_id}"
  data-api-url="{api_base}"
  data-primary-color="{widget_primary}"
  data-business-type="{widget_biz_type}"
  data-language="ms"
></script>
<div id="binaapp-widget"></div>
"""
                if "</body>" in html_content:
                    html_content = insert_before_body(html_content, widget_init)
                else:
                    html_content += widget_init

                # Update HTML content with widget
                supabase.table("websites").update({
                    "html_content": html_content,
                    "updated_at": datetime.now().isoformat()
                }).eq("id", website_id).execute()

                # Create a default category if none exists
                cat_resp = supabase.table("menu_categories").select("id").eq("website_id", website_id).limit(1).execute()
                if cat_resp.data:
                    category_id = cat_resp.data[0]["id"]
                else:
                    cat_insert = supabase.table("menu_categories").insert({
                        "website_id": website_id,
                        "name": "Menu",
                        "name_en": "Menu",
                        "icon": "🍽️",
                        "sort_order": 0,
                        "is_active": True
                    }).execute()
                    category_id = cat_insert.data[0]["id"] if cat_insert.data else None

                # Menu items were persisted above (menu_persistence) with
                # their categories; nothing to insert here.
                # Insert a default delivery zone + settings
                if delivery:
                    try:
                        fee_val = delivery.get("fee", 5)
                        if isinstance(fee_val, str):
                            fee_val = float(fee_val.replace("RM", "").strip())
                        minimum_val = delivery.get("minimum", 30)
                        if isinstance(minimum_val, str):
                            minimum_val = float(minimum_val.replace("RM", "").strip())
                    except Exception:
                        fee_val = 5
                        minimum_val = 30

                    zones_existing = supabase.table("delivery_zones").select("id").eq("website_id", website_id).limit(1).execute()
                    if not zones_existing.data:
                        supabase.table("delivery_zones").insert({
                            "website_id": website_id,
                            "zone_name": delivery.get("area") or "Kawasan Delivery",
                            "delivery_fee": float(fee_val),
                            "minimum_order": float(minimum_val),
                            "estimated_time_min": 30,
                            "estimated_time_max": 45,
                            "is_active": True,
                            "sort_order": 0
                        }).execute()

                    # Ensure delivery settings exist
                    supabase.table("delivery_settings").upsert({
                        "website_id": website_id,
                        "minimum_order": float(minimum_val),
                        "whatsapp_number": None,
                        "use_own_riders": True,
                        "updated_at": datetime.now().isoformat()
                    }, on_conflict="website_id").execute()

                logger.info(f"✅ Delivery widget + data prepared for website {website_id}")
            except Exception as delivery_err:
                logger.warning(f"⚠️ Delivery publish enhancements failed (continuing publish): {delivery_err}")

        # Upload HTML to Supabase Storage
        storage_url = f"{SUPABASE_URL}/storage/v1/object/websites/{subdomain}/index.html"
        storage_headers = {
            "apikey": SUPABASE_KEY,
            "Authorization": f"Bearer {SUPABASE_KEY}",
            "Content-Type": "text/html; charset=utf-8",
            "x-upsert": "true"  # Overwrite if exists
        }

        logger.info(f"📤 Uploading to Storage: {subdomain}/index.html")

        async with httpx.AsyncClient(timeout=30.0) as client:
            storage_response = await client.post(
                storage_url,
                headers=storage_headers,
                content=html_content.encode('utf-8')
            )

            if storage_response.status_code in [200, 201]:
                logger.info(f"✅ Published successfully: {published_url}")
                # This upload bypasses storage_service, so it must drop the
                # middleware's 60s copy of the page and give the storage
                # object a fresh CDN key itself — otherwise a republish to
                # an existing subdomain (a staged hero clip included) kept
                # serving the previous page for up to a minute.
                from app.middleware.subdomain import invalidate_site_cache
                invalidate_site_cache(subdomain)
                # The site is live: confirm the staged clip, or attach a
                # still-rendering one so the server applies it on landing.
                hero_video_info = {"status": "none"}
                if hero_video_job_id:
                    try:
                        from app.api.v1.endpoints.hero_video import settle_prepared_hero_video
                        hero_video_info = await settle_prepared_hero_video(
                            str(hero_video_job_id),
                            user_id,
                            {
                                "id": website_id,
                                "user_id": user_id,
                                "subdomain": subdomain,
                                "status": "published",
                                "html_content": html_content,
                            },
                            hero_video_staged,
                        )
                        if hero_video_info.get("status") == "applied" and not hero_video_info.get("html_content"):
                            hero_video_info["html_content"] = html_content
                    except Exception as _hv_err:
                        logger.warning(f"🎬 [PUBLISH] prepared hero video not settled: {_hv_err}")
                        hero_video_info = {"status": "none", "job_id": hero_video_job_id, "reason": "settle_failed"}
                return {
                    "success": True,
                    "website_id": website_id,
                    "subdomain": subdomain,
                    "site_domain": site_domain,
                    "url": published_url,
                    "message": "Website published successfully! Visit your site at the URL above.",
                    "status": "live",
                    "hero_video": hero_video_info,
                }
            else:
                logger.error(f"❌ Storage upload failed: {storage_response.status_code} - {storage_response.text}")
                return JSONResponse(
                    status_code=500,
                    content={
                        "success": False,
                        "error": f"Failed to upload website to storage: {storage_response.text}"
                    }
                )

    except Exception as e:
        logger.error(f"❌ Publish error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": f"Publishing failed: {str(e)}"
            }
        )


@app.post("/api/v1/admin/republish-websites")
async def admin_republish_websites(
    current_user: dict = Depends(require_admin)
):
    """
    Republish all existing websites to inject the chat widget script tag.

    Fetches all published websites, injects chat-widget.js if missing,
    and re-uploads the HTML to Supabase Storage.
    """
    if not supabase:
        return JSONResponse(status_code=500, content={"success": False, "error": "Database not configured"})

    SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
    SUPABASE_KEY = (
        os.getenv("SUPABASE_SERVICE_KEY") or
        os.getenv("SUPABASE_SERVICE_ROLE_KEY") or
        os.getenv("SUPABASE_KEY") or
        os.getenv("SUPABASE_ANON_KEY") or
        ""
    )

    results = {"total": 0, "updated": 0, "skipped": 0, "errors": []}

    try:
        # Fetch all published websites
        response = supabase.table("websites").select(
            "id, user_id, subdomain, html_content, business_name, name, status"
        ).eq("status", "published").execute()

        websites = response.data or []
        results["total"] = len(websites)

        if not websites:
            return {"success": True, "message": "No published websites found", **results}

        api_url = "https://binaapp-backend.onrender.com"

        for website in websites:
            website_id = website.get("id")
            subdomain_name = website.get("subdomain")
            html_content = website.get("html_content", "")

            if not all([website_id, subdomain_name, html_content]):
                results["skipped"] += 1
                continue

            # The stored copy can be cut off while the live page is whole.
            if page_edit.page_problem(html_content):
                results["skipped"] += 1
                continue

            # Skip if a chat entry point is already present (chat-widget.js
            # script tag or the inline chat button) — one chat button per page
            if "widgets/chat-widget.js" in html_content or "binaapp-inline-chat-btn" in html_content:
                results["skipped"] += 1
                continue

            try:
                # Inject chat widget
                chat_widget_tag = f'''
<!-- BinaApp Chat Widget - Customer to Owner Chat -->
<script src="{api_url}/static/widgets/chat-widget.js"
        data-website-id="{website_id}"
        data-api-url="{api_url}"></script>'''

                if "</body>" in html_content:
                    updated_html = insert_before_body(html_content, chat_widget_tag)
                else:
                    updated_html = html_content + chat_widget_tag

                # Update HTML in database
                supabase.table("websites").update({
                    "html_content": updated_html,
                    "updated_at": datetime.now().isoformat()
                }).eq("id", website_id).execute()

                # Re-upload to Supabase Storage
                storage_url = f"{SUPABASE_URL}/storage/v1/object/websites/{subdomain_name}/index.html"
                storage_headers = {
                    "apikey": SUPABASE_KEY,
                    "Authorization": f"Bearer {SUPABASE_KEY}",
                    "Content-Type": "text/html; charset=utf-8",
                    "x-upsert": "true"
                }

                async with httpx.AsyncClient(timeout=30.0) as client:
                    upload_resp = await client.post(
                        storage_url,
                        headers=storage_headers,
                        content=updated_html.encode('utf-8')
                    )

                if upload_resp.status_code in [200, 201]:
                    from app.middleware.subdomain import invalidate_site_cache
                    invalidate_site_cache(subdomain_name)
                    results["updated"] += 1
                    logger.info(f"✅ Republished {subdomain_name}.binaapp.my with chat widget")
                else:
                    results["errors"].append(f"{subdomain_name}: storage upload failed ({upload_resp.status_code})")

            except Exception as e:
                results["errors"].append(f"{subdomain_name}: {str(e)}")
                logger.error(f"❌ Failed to republish {subdomain_name}: {e}")

        logger.info(f"📊 Republish complete: {results['updated']}/{results['total']} updated")

        return {
            "success": True,
            "message": f"Republish complete: {results['updated']} updated, {results['skipped']} already had widget",
            **results
        }

    except Exception as e:
        logger.error(f"❌ Republish all failed: {e}")
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": f"Failed to republish websites: {str(e)}"}
        )


@app.get("/api/site/{subdomain}")
async def serve_published_site(subdomain: str):
    """Send the visitor to the site's own address.

    The subdomain host is the only place that serves a merchant's page: it
    applies the lock and plan checks and knows the site's chosen domain.
    """
    from app.middleware.subdomain import _get_not_found_html
    from app.production.sanitization import SUBDOMAIN_PATTERN
    from app.services.site_domains import site_url

    subdomain = subdomain.lower().strip()

    # Only a plain host label may go into the redirect target.
    if not SUBDOMAIN_PATTERN.fullmatch(subdomain):
        return HTMLResponse(content=_get_not_found_html(subdomain), status_code=404)

    return RedirectResponse(url=site_url(subdomain), status_code=302)


@app.get("/api/subdomain/check/{subdomain}")
async def check_subdomain(subdomain: str):
    """Check if subdomain is available"""

    if not supabase:
        return {"available": False, "error": "Database not connected"}

    subdomain = re.sub(r'[^a-z0-9-]', '', subdomain.lower())

    if len(subdomain) < 2:
        return {"available": False, "error": "Subdomain too short (min 2 characters)"}

    # www, api, ... and the draft-<id> placeholder never serve a site.
    from app.services.draft_replace import subdomain_unusable
    if subdomain_unusable(subdomain):
        return {"available": False, "subdomain": subdomain}

    try:
        existing = supabase.table("websites").select("id").eq("subdomain", subdomain).execute()
        return {"available": len(existing.data) == 0, "subdomain": subdomain}
    except Exception as e:
        return {"available": False, "error": str(e)}


# ==================== DELIVERY ORDERS & CHAT ENDPOINTS ====================
# These endpoints handle mobile delivery order submission for published websites

class DeliveryOrderRequest(BaseModel):
    """Request model for delivery order - handles mobile browser quirks"""
    website_id: Optional[str] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    customer_id: Optional[str] = None
    delivery_address: Optional[str] = None
    delivery_area: Optional[str] = None
    items: Optional[str] = None  # Can be JSON string or actual list
    notes: Optional[str] = None
    subtotal: Optional[float] = 0
    delivery_fee: Optional[float] = 0
    total_amount: Optional[float] = 0
    payment_method: Optional[str] = "cash"
    delivery_zone_id: Optional[str] = None


class ChatConversationRequest(BaseModel):
    """Request model for chat conversation - handles null values gracefully"""
    website_id: Optional[str] = None
    order_id: Optional[str] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    customer_id: Optional[str] = None
    initial_message: Optional[str] = None


def generate_customer_id(phone: str) -> str:
    """Generate a customer_id from phone number hash"""
    if not phone:
        return f"cust_{uuid.uuid4().hex[:12]}"
    # Clean phone number and hash it
    phone_clean = re.sub(r'[^\d]', '', str(phone))
    phone_hash = hashlib.md5(phone_clean.encode()).hexdigest()[:12]
    return f"cust_{phone_hash}"


def safe_string(value, default: str = "") -> str:
    """Convert value to string safely, handling None and empty values"""
    if value is None:
        return default
    return str(value).strip()


def safe_float(value, default: float = 0.0) -> float:
    """Convert value to float safely"""
    if value is None:
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


@app.post("/api/delivery/orders")
@app.post("/api/orders")
async def create_delivery_order(request: Request):
    """
    Create a new delivery order - handles mobile browser data format differences

    This endpoint is called by the delivery widget on published websites.
    Mobile browsers may send data differently than desktop, so we handle:
    - null/undefined values converted to empty strings
    - items as JSON string or array
    - numeric values as strings
    """
    logger.info("📦 [Delivery] Creating new order...")

    if not supabase:
        logger.error("❌ [Delivery] Supabase not connected")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "Database not connected",
                "error_ms": "Pangkalan data tidak tersambung"
            }
        )

    try:
        # Parse request body
        try:
            body = await request.json()
            logger.info(f"📦 [Delivery] Request body: {list(body.keys())}")
        except Exception as json_error:
            logger.error(f"❌ [Delivery] Invalid JSON: {json_error}")
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Invalid request format",
                    "error_ms": "Format permintaan tidak sah"
                }
            )

        # Extract and validate required fields with safe conversion
        customer_name = safe_string(body.get("customer_name"))
        customer_phone = safe_string(body.get("customer_phone"))
        delivery_address = safe_string(body.get("delivery_address"))

        # Validate required fields
        missing_fields = []
        if not customer_name:
            missing_fields.append("customer_name (nama)")
        if not customer_phone:
            missing_fields.append("customer_phone (telefon)")
        if not delivery_address:
            missing_fields.append("delivery_address (alamat)")

        if missing_fields:
            logger.warning(f"⚠️ [Delivery] Missing fields: {missing_fields}")
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": f"Missing required fields: {', '.join(missing_fields)}",
                    "error_ms": f"Ruangan yang diperlukan tidak diisi: {', '.join(missing_fields)}",
                    "missing_fields": missing_fields
                }
            )

        # Process items - handle both JSON string and array
        items_raw = body.get("items", [])
        if isinstance(items_raw, str):
            try:
                items = json.loads(items_raw) if items_raw else []
            except json.JSONDecodeError:
                items = []
        else:
            items = items_raw if items_raw else []

        # ------------------------------------------------------------------
        # PRICING IS DECIDED HERE, NOT IN THE BROWSER.
        # The page sends item prices, subtotal, delivery fee and total. None
        # of them is stored: every line is matched to a menu item of THIS
        # website and takes that row's price, the fee comes from the
        # website's own zones/settings, and the totals are computed below.
        # When those records do not settle the fee, or the total is not the
        # one the customer was shown, the order is not placed: the page gets
        # the reason, and (for PRICE_CHANGED) the amounts to show before the
        # customer orders again.
        # ------------------------------------------------------------------
        from app.services import order_pricing

        def _refuse(status_code: int, error: str, error_ms: str, code: str):
            return JSONResponse(
                status_code=status_code,
                content={"success": False, "error": error, "error_ms": error_ms, "code": code},
            )

        website_id = safe_string(body.get("website_id"))
        if not order_pricing.is_uuid(website_id):
            return _refuse(400, "A valid website_id is required",
                           "ID laman web tidak sah", "INVALID_WEBSITE_ID")
        # This route records delivery orders only. An order the customer
        # collects is never priced here by dropping the delivery fee.
        wanted_fulfillment = " ".join(
            safe_string(body.get(key)).lower() for key in ("fulfillment_type", "fulfillment", "order_type")
        )
        if "pickup" in wanted_fulfillment or "ambil" in wanted_fulfillment:
            return _refuse(409, "Pickup orders cannot be placed here, so the order was NOT placed. "
                                "Please contact the restaurant.",
                           "Pesanan ambil sendiri tidak dapat dibuat di sini, jadi pesanan TIDAK dihantar. "
                           "Sila hubungi kedai.",
                           "PICKUP_NOT_AVAILABLE")
        website_row = supabase.table("websites").select("id").eq("id", website_id).limit(1).execute()
        if not website_row.data:
            return _refuse(404, "Website not found", "Laman web tidak dijumpai", "WEBSITE_NOT_FOUND")
        website_id = str(website_row.data[0]["id"])

        menu_rows = supabase.table("menu_items").select(
            "id, website_id, name, price"
        ).eq("website_id", website_id).execute().data or []
        zone_rows = supabase.table("delivery_zones").select("*").eq(
            "website_id", website_id
        ).eq("active", True).execute().data or []
        settings_rows = supabase.table("delivery_settings").select("*").eq(
            "website_id", website_id
        ).limit(1).execute().data or []

        def _price(published=None):
            return order_pricing.price_order(
                website_id=website_id,
                client_items=items,
                menu_rows=menu_rows,
                zones=zone_rows,
                settings=settings_rows[0] if settings_rows else None,
                zone_id=body.get("delivery_zone_id"),
                area=body.get("delivery_area"),
                published=published,
            )

        try:
            try:
                priced = _price()
            except order_pricing.PricingError as first_refusal:
                if not order_pricing.page_may_settle(first_refusal, menu_rows):
                    raise
                # The database rows do not settle this order. The restaurant's
                # own published page, AS STORED HERE, carries the menu and the
                # delivery zones it was built with; nothing the browser sent
                # is read for it.
                page_rows = supabase.table("websites").select("html_content").eq(
                    "id", website_id
                ).limit(1).execute().data or []
                published = order_pricing.published_cart(
                    page_rows[0].get("html_content") if page_rows else None
                )
                priced = _price(published)
        except order_pricing.PricingError as pricing_error:
            logger.warning(
                f"⚠️ [Delivery] Order refused for website {website_id}: {pricing_error.code}"
            )
            return _refuse(pricing_error.status_code, pricing_error.message,
                           pricing_error.message_ms, pricing_error.code)

        # The page's own figures are only compared with the server's. When
        # the total the customer saw is not the one that would be stored,
        # nothing is stored: the page is told the amounts, and may send the
        # order again with confirmed_total once the customer has seen them.
        price_confirmed = body.get("confirmed_total") is not None
        if not order_pricing.agreed_total(body, priced.total):
            # Amounts only — no customer details in this line.
            logger.warning(
                f"⚠️ [Delivery] Order not placed for website {website_id}: PRICE_CHANGED "
                f"(shown total={safe_float(body.get('total_amount')):.2f}, "
                f"server total={priced.total:.2f}, fee source={priced.fee_source})"
            )
            return JSONResponse(
                status_code=409,
                content={
                    "success": False,
                    "code": "PRICE_CHANGED",
                    "review_required": True,
                    "error": (
                        f"The current total for this order is RM{priced.total:.2f}, not the total "
                        "shown on this page, so the order was NOT placed. Please use the restaurant's "
                        "'Pesan Delivery' button to order at current prices, or contact the restaurant."
                    ),
                    "error_ms": (
                        f"Jumlah semasa pesanan ini ialah RM{priced.total:.2f}, bukan jumlah yang "
                        "dipaparkan di halaman ini, jadi pesanan TIDAK dihantar. Sila guna butang "
                        "'Pesan Delivery' di halaman kedai untuk memesan dengan harga semasa, atau hubungi kedai."
                    ),
                    # What the order would cost, for a page that can show it
                    # and ask the customer before ordering again.
                    "pricing": {
                        "items": priced.lines,
                        "subtotal": float(priced.subtotal),
                        "delivery_fee": float(priced.delivery_fee),
                        "total_amount": float(priced.total),
                    },
                },
            )

        # Generate order number
        order_number = f"ORD-{uuid.uuid4().hex[:8].upper()}"

        # Build order data - only include columns that exist in schema
        # Note: customer_id removed due to PGRST204 schema cache issue
        order_data = {
            "order_number": order_number,
            "website_id": website_id,
            "customer_name": customer_name,
            "customer_phone": customer_phone,
            "delivery_address": delivery_address,
            "delivery_area": safe_string(body.get("delivery_area")),
            "items": priced.lines,  # JSONB column - server-priced lines
            "notes": safe_string(body.get("notes")),
            "subtotal": float(priced.subtotal),
            "delivery_fee": float(priced.delivery_fee),
            "total_amount": float(priced.total),
            "payment_method": safe_string(body.get("payment_method"), "cash"),
            "status": "pending"
        }

        logger.info(f"📦 [Delivery] Creating order: {order_number}")

        # Insert into database
        result = supabase.table("delivery_orders").insert(order_data).execute()

        if result.data:
            logger.info(f"✅ [Delivery] Order created: {order_number}")

            # Optionally create a chat conversation for this order
            # Skip chat creation to avoid schema cache issues - can be added later
            # try:
            #     chat_data = {
            #         "website_id": order_data["website_id"],
            #         "order_id": order_number,
            #         "customer_name": customer_name,
            #         "customer_phone": customer_phone,
            #         "status": "active"
            #     }
            #     supabase.table("chat_conversations").insert(chat_data).execute()
            #     logger.info(f"✅ [Delivery] Chat conversation created for order: {order_number}")
            # except Exception as chat_error:
            #     logger.warning(f"⚠️ [Delivery] Chat creation failed (non-critical): {chat_error}")

            return {
                "success": True,
                "order_number": order_number,
                "order_id": result.data[0].get("id") if result.data else None,
                "message": "Order created successfully",
                "message_ms": "Pesanan berjaya dibuat",
                # The amounts that were stored, so the page can show them.
                "subtotal": float(priced.subtotal),
                "delivery_fee": float(priced.delivery_fee),
                "total_amount": float(priced.total),
                "price_confirmed": price_confirmed,
            }
        else:
            logger.error("❌ [Delivery] No data returned from insert")
            return JSONResponse(
                status_code=500,
                content={
                    "success": False,
                    "error": "Failed to create order",
                    "error_ms": "Gagal membuat pesanan"
                }
            )

    except Exception as e:
        logger.error(f"❌ [Delivery] Error creating order: {e}")
        import traceback
        logger.error(traceback.format_exc())
        # The exception text stays in the log; it can name tables and columns.
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "Server error. Please try again.",
                "error_ms": "Ralat pelayan. Sila cuba lagi."
            }
        )


@app.get("/api/orders/{order_number}")
async def get_order(order_number: str, request: Request):
    """Get order details by order number"""
    if not supabase:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": "Database not connected"}
        )

    from fastapi import HTTPException
    from app.api.v1.endpoints.delivery import count_order_lookup, pace_order_lookup
    from app.services import order_refs
    pace_order_lookup(request, order_number)

    try:
        result = supabase.table("delivery_orders").select("*").eq("order_number", order_number).execute()

        count_order_lookup(request, order_number, result.data[0].get("website_id") if result.data else None)
        if result.data:
            order_row = result.data[0]
            if not order_refs.reference_shows_details(order_row.get("order_number"), order_row.get("created_at")):
                order_row = order_refs.without_personal_details(order_row)
            return {"success": True, "order": order_row}
        else:
            return JSONResponse(
                status_code=404,
                content={
                    "success": False,
                    "error": "Order not found",
                    "error_ms": "Pesanan tidak dijumpai"
                }
            )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ [Delivery] Error getting order: {e}")
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e)}
        )


def _owns_website(user: dict, website_id) -> bool:
    """True when the signed-in user owns ``website_id``. Fails closed."""
    user_id = user.get("sub") or user.get("id")
    if not user_id or not website_id or not supabase:
        return False
    try:
        owned = (
            supabase.table("websites")
            .select("id")
            .eq("id", str(website_id))
            .eq("user_id", str(user_id))
            .limit(1)
            .execute()
        )
        return bool(owned.data)
    except Exception as e:
        logger.warning(f"🔒 Ownership check failed for website {website_id}: {type(e).__name__}")
        return False


@app.put("/api/orders/{order_number}/status")
async def update_order_status(
    order_number: str,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Update order status. Only the owner of the order's website may.

    This route took no credentials at all: anyone holding an order number
    could mark any restaurant's order delivered or cancelled.
    """
    if not supabase:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": "Database not connected"}
        )

    try:
        existing = supabase.table("delivery_orders").select("id, website_id").eq("order_number", order_number).limit(1).execute()
    except Exception as e:
        logger.error(f"❌ [Delivery] Error loading order for status update: {type(e).__name__}")
        return JSONResponse(status_code=500, content={"success": False, "error": "Could not load order"})
    if not existing.data:
        return JSONResponse(status_code=404, content={"success": False, "error": "Order not found"})
    if not _owns_website(current_user, existing.data[0].get("website_id")):
        return JSONResponse(status_code=403, content={"success": False, "error": "Bukan pesanan kedai anda"})

    try:
        body = await request.json()
        new_status = safe_string(body.get("status"))

        valid_statuses = ["pending", "confirmed", "preparing", "ready", "delivering", "delivered", "cancelled"]
        if new_status not in valid_statuses:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": f"Invalid status. Valid values: {', '.join(valid_statuses)}"
                }
            )

        result = supabase.table("delivery_orders").update({
            "status": new_status,
            "updated_at": datetime.now().isoformat()
        }).eq("order_number", order_number).execute()

        if result.data:
            return {"success": True, "order": result.data[0]}
        else:
            return JSONResponse(
                status_code=404,
                content={"success": False, "error": "Order not found"}
            )
    except Exception as e:
        logger.error(f"❌ [Delivery] Error updating order status: {e}")
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e)}
        )


@app.post("/api/chat/conversations")
async def create_chat_conversation(request: Request):
    """
    Create a new chat conversation - handles mobile browser data format differences

    This endpoint auto-generates customer_id from phone if not provided,
    preventing the "customer_id column not found" error.
    """
    logger.info("💬 [Chat] Creating new conversation...")
    from app.api.v1.endpoints.chat import _pace_conversation_start
    try:
        requested_site = (await request.json()).get("website_id")
    except Exception:
        requested_site = None
    _pace_conversation_start(request, requested_site)

    if not supabase:
        logger.error("❌ [Chat] Supabase not connected")
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": "Database not connected",
                "error_ms": "Pangkalan data tidak tersambung"
            }
        )

    try:
        # Parse request body
        try:
            body = await request.json()
            logger.info(f"💬 [Chat] Request body keys: {list(body.keys())}")
        except Exception as json_error:
            logger.error(f"❌ [Chat] Invalid JSON: {json_error}")
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Invalid request format",
                    "error_ms": "Format permintaan tidak sah"
                }
            )

        # Extract fields with safe conversion
        customer_name = safe_string(body.get("customer_name"))
        customer_phone = safe_string(body.get("customer_phone"))

        # Validate required fields
        if not customer_name:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Customer name is required",
                    "error_ms": "Nama pelanggan diperlukan"
                }
            )

        if not customer_phone:
            return JSONResponse(
                status_code=400,
                content={
                    "success": False,
                    "error": "Customer phone is required",
                    "error_ms": "Nombor telefon pelanggan diperlukan"
                }
            )

        # Generate customer_id if not provided (THIS IS THE FIX)
        customer_id = safe_string(body.get("customer_id"))
        if not customer_id:
            customer_id = generate_customer_id(customer_phone)
            logger.info(f"💬 [Chat] Generated customer_id: {customer_id}")

        # Build conversation data
        conversation_data = {
            "website_id": safe_string(body.get("website_id")),
            "order_id": safe_string(body.get("order_id")),
            "customer_name": customer_name,
            "customer_phone": customer_phone,
            "customer_id": customer_id,
            "status": "active",
            "created_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat()
        }

        # Insert conversation
        result = supabase.table("chat_conversations").insert(conversation_data).execute()

        if result.data:
            conversation_id = result.data[0].get("id")
            logger.info(f"✅ [Chat] Conversation created: {conversation_id}")

            # If there's an initial message, add it
            initial_message = safe_string(body.get("initial_message"))
            if initial_message:
                message_data = {
                    "conversation_id": conversation_id,
                    "sender_type": "customer",
                    "sender_id": customer_id,
                    "message_text": initial_message,
                    "content": initial_message,
                    "created_at": datetime.now().isoformat()
                }
                supabase.table("chat_messages").insert(message_data).execute()
                logger.info("✅ [Chat] Initial message added")

            from app.core import scoped_access
            return {
                "success": True,
                "conversation_id": conversation_id,
                "customer_id": customer_id,
                "conversation_token": scoped_access.issue_conversation_pass(conversation_id),
                "message": "Conversation created successfully",
                "message_ms": "Perbualan berjaya dibuat"
            }
        else:
            logger.error("❌ [Chat] No data returned from insert")
            return JSONResponse(
                status_code=500,
                content={
                    "success": False,
                    "error": "Failed to create conversation",
                    "error_ms": "Gagal membuat perbualan"
                }
            )

    except Exception as e:
        logger.error(f"❌ [Chat] Failed to create conversation: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": f"Server error: {str(e)}",
                "error_ms": f"Ralat pelayan: {str(e)}"
            }
        )


async def _chat_caller(request: Request):
    """Login (if any) and conversation passes (if any) behind a chat request."""
    from app.services import chat_roles
    authorization = (request.headers.get("authorization") or "").split(None, 1)
    bearer = len(authorization) == 2 and authorization[0].lower() == "bearer"
    caller = await chat_roles.user_from_token(authorization[1]) if bearer else None
    return caller, chat_roles.passes_of(request)


@app.get("/api/chat/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, request: Request):
    """Get conversation with messages"""
    if not supabase:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": "Database not connected"}
        )

    from app.services import chat_roles
    caller, passes = await _chat_caller(request)
    conversation = chat_roles.find_conversation(supabase, conversation_id)
    if conversation is None or not chat_roles.may_read(supabase, caller, conversation, passes):
        return JSONResponse(
            status_code=404,
            content={"success": False, "error": "Conversation not found"}
        )

    try:
        # Get conversation
        conv_result = supabase.table("chat_conversations").select("*").eq("id", conversation_id).execute()

        if not conv_result.data:
            return JSONResponse(
                status_code=404,
                content={"success": False, "error": "Conversation not found"}
            )

        # Get messages
        msg_result = supabase.table("chat_messages").select(
            "id, conversation_id, message_text, sender_type, message_type, media_url, metadata, is_read, created_at"
        ).eq("conversation_id", conversation_id).order("created_at").execute()

        messages = msg_result.data or []
        for msg in messages:
            if not msg.get("message_text"):
                msg["message_text"] = msg.get("message") or msg.get("content") or ""
            if not msg.get("content"):
                msg["content"] = msg.get("message_text") or msg.get("message") or ""

        return {
            "success": True,
            "conversation": conv_result.data[0],
            "messages": messages
        }
    except Exception as e:
        logger.error(f"❌ [Chat] Error getting conversation: {e}")
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e)}
        )


@app.post("/api/chat/conversations/{conversation_id}/messages")
async def send_message(conversation_id: str, request: Request):
    """Send a message in a conversation"""
    if not supabase:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": "Database not connected"}
        )

    try:
        body = await request.json()
        message_text = safe_string(body.get("message_text") or body.get("message") or body.get("content"))
        sender_type = safe_string(body.get("sender_type"), "customer")
        sender_id = safe_string(body.get("sender_id"))

        if not message_text:
            return JSONResponse(
                status_code=400,
                content={"success": False, "error": "Message is required"}
            )

        # The role in the body is only a request (see chat_roles).
        from app.services import chat_roles
        caller, passes = await _chat_caller(request)
        conversation = chat_roles.find_conversation(supabase, conversation_id)
        sender_type = chat_roles.claimed_role(sender_type)
        if conversation is None or (
            sender_type == chat_roles.CUSTOMER and not chat_roles.customer_admitted(conversation_id, passes)
        ):
            return JSONResponse(status_code=404, content={"success": False, "error": "Conversation not found"})
        if not sender_type or not chat_roles.may_act_as(supabase, caller, conversation, sender_type, passes):
            return JSONResponse(status_code=403, content={"success": False, "error": "Not allowed"})
        message_text = message_text[:chat_roles.MAX_MESSAGE_CHARS]

        message_data = {
            "conversation_id": conversation_id,
            "sender_type": sender_type,
            "sender_id": sender_id,
            "message_text": message_text,
            "content": message_text,
            "created_at": datetime.now().isoformat()
        }

        result = supabase.table("chat_messages").insert(message_data).execute()

        # Update conversation timestamp
        supabase.table("chat_conversations").update({
            "updated_at": datetime.now().isoformat()
        }).eq("id", conversation_id).execute()

        if result.data:
            return {"success": True, "message": result.data[0]}
        else:
            return JSONResponse(
                status_code=500,
                content={"success": False, "error": "Failed to send message"}
            )
    except Exception as e:
        logger.error(f"❌ [Chat] Error sending message: {e}")
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e)}
        )


@app.get("/api/chat/website/{website_id}/conversations")
async def list_website_conversations(
    website_id: str,
    current_user: dict = Depends(get_current_user),
):
    """List all conversations for a website. Owner only: the list carries
    customer names and phone numbers, and used to be readable by anyone
    who knew a website id (ids are printed in every published page)."""
    if not supabase:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": "Database not connected"}
        )
    if not _owns_website(current_user, website_id):
        return JSONResponse(status_code=403, content={"success": False, "error": "Bukan website anda"})

    try:
        result = supabase.table("chat_conversations").select("*").eq("website_id", website_id).order("updated_at", desc=True).execute()

        return {
            "success": True,
            "conversations": result.data or []
        }
    except Exception as e:
        logger.error(f"❌ [Chat] Error listing conversations: {e}")
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e)}
        )


# ==================== ADMIN/DEBUG ENDPOINT ====================

@app.get("/api/admin/migration-sql", dependencies=[Depends(require_admin)])
async def get_migration_sql():
    """Return SQL to create required tables (for manual execution in Supabase)"""
    return {
        "info": "Run this SQL in your Supabase SQL Editor to create the required tables",
        "note": "After running, go to Settings -> API -> Reload Schema",
        "sql": """
-- Create delivery_orders table
CREATE TABLE IF NOT EXISTS public.delivery_orders (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    order_number TEXT UNIQUE NOT NULL,
    website_id TEXT,
    customer_name TEXT NOT NULL,
    customer_phone TEXT NOT NULL,
    customer_id TEXT,
    delivery_address TEXT NOT NULL,
    delivery_area TEXT,
    items JSONB NOT NULL DEFAULT '[]'::jsonb,
    notes TEXT,
    subtotal DECIMAL(10, 2) DEFAULT 0,
    delivery_fee DECIMAL(10, 2) DEFAULT 0,
    total_amount DECIMAL(10, 2) DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    payment_method TEXT DEFAULT 'cash',
    delivery_zone_id TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Create chat_conversations table
CREATE TABLE IF NOT EXISTS public.chat_conversations (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    website_id TEXT,
    order_id TEXT,
    customer_name TEXT NOT NULL,
    customer_phone TEXT NOT NULL,
    customer_id TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Create chat_messages table
CREATE TABLE IF NOT EXISTS public.chat_messages (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    conversation_id UUID REFERENCES public.chat_conversations(id) ON DELETE CASCADE,
    sender_type TEXT NOT NULL,
    sender_id TEXT,
    sender_name TEXT,
    message_type TEXT DEFAULT 'text',
    content TEXT,
    message_text TEXT NOT NULL DEFAULT '',
    media_url TEXT,
    metadata JSONB,
    is_read BOOLEAN DEFAULT FALSE,
    read_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- Enable RLS with permissive policies
ALTER TABLE public.delivery_orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.chat_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.chat_messages ENABLE ROW LEVEL SECURITY;

CREATE POLICY "Allow all delivery_orders" ON public.delivery_orders FOR ALL USING (true) WITH CHECK (true);
CREATE POLICY "Allow all chat_conversations" ON public.chat_conversations FOR ALL USING (true) WITH CHECK (true);
CREATE POLICY "Allow all chat_messages" ON public.chat_messages FOR ALL USING (true) WITH CHECK (true);
"""
    }


# ==================== AI-POWERED HTML EDITOR ENDPOINT ====================

@app.post("/api/edit-html")
async def edit_html(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """AI-powered HTML editing using DeepSeek.

    Requires a valid auth token (custom backend JWT or Supabase JWT) —
    the editor's "AI Assistant" quick-edit path calls this, so it must
    be gated the same way the regenerate endpoint is.
    """
    try:
        body = await request.json()
    except Exception as e:
        logger.error(f"❌ Invalid JSON: {e}")
        return JSONResponse(status_code=400, content={"success": False, "error": "Invalid JSON"})

    html = body.get("html", "")
    instruction = body.get("instruction", "")
    website_id = body.get("website_id")

    logger.info("=" * 50)
    logger.info("🤖 AI EDIT REQUEST")
    logger.info(f"   Instruction: {instruction}")
    logger.info(f"   HTML length: {len(html)} chars")
    logger.info(f"   Website ID: {website_id or '(not provided)'}")
    logger.info("=" * 50)

    if not instruction:
        return {"error": "Missing data", "success": False}

    # Provide default template if HTML is empty
    if not html:
        html = """<!DOCTYPE html>
<html lang="ms">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Laman Web Saya</title>
  <style>
    body { font-family: Arial, sans-serif; margin: 0; padding: 20px; }
  </style>
</head>
<body>
  <h1>Selamat Datang</h1>
  <p>Ini adalah laman web anda.</p>
</body>
</html>"""
        logger.info("🤖 Using default HTML template")

    # A page that is already cut off cannot be edited into a whole one.
    if page_edit.page_problem(html):
        logger.error("🤖 Edit refused: the page in the editor is incomplete")
        return {"error": "Page incomplete", "success": False}

    # The model returns only the changes, never the page: a finished page is
    # far larger than its output cap. See app.services.page_edit.
    page, kept_blocks = page_edit.hide_blocks(html)
    if len(page) > page_edit.MAX_PROMPT_HTML:
        logger.error(f"🤖 Edit refused: page too long ({len(page)} chars)")
        return {"error": "Page too long", "success": False}

    # Use DeepSeek
    try:
        api_key = os.getenv("DEEPSEEK_API_KEY")

        if not api_key:
            logger.error("🔷 No DEEPSEEK_API_KEY!")
            return {"error": "No API key", "success": False}

        html_result = ""
        feedback = ""
        for attempt in (1, 2):
            logger.info(f"🔷 Calling DeepSeek (attempt {attempt}, {len(page)} chars of page)...")
            payload = {
                "model": DEEPSEEK_MODEL,
                "messages": [
                    {"role": "user", "content": page_edit.build_prompt(page, instruction, feedback)}
                ],
                "max_tokens": 8192,
                "temperature": 0.3,
                # max_tokens covers reasoning too: left on, it can use up
                # the whole cap before the answer is written.
                "thinking": {"type": "disabled"},
            }
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            url = "https://api.deepseek.com/v1/chat/completions"
            async with httpx.AsyncClient(timeout=90.0) as client:
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code == 400:
                    # Some deployments reject the `thinking` field.
                    payload.pop("thinking")
                    response = await client.post(url, headers=headers, json=payload)

            logger.info(f"🔷 Response status: {response.status_code}")
            if response.status_code != 200:
                logger.error(f"🔷 API Error: {response.status_code}")
                logger.error(f"🔷 Response: {response.text[:300]}")
                return {"error": "API error", "success": False}

            choice = response.json()["choices"][0]
            content = choice["message"].get("content") or ""
            logger.info(
                f"🔷 Got response: {len(content)} chars (finish_reason={choice.get('finish_reason')})"
            )
            try:
                if choice.get("finish_reason") == "length":
                    raise page_edit.EditError("the answer was too long and got cut off; use fewer, shorter blocks")
                html_result = page_edit.show_blocks(
                    page_edit.apply_answer(page, content), kept_blocks
                )
                break
            except page_edit.EditError as edit_err:
                feedback = str(edit_err)
                logger.warning(f"🔷 Edit attempt {attempt} not applied: {feedback}")

        if not html_result:
            return {"error": "Edit not applied", "success": False}

        # POST-EDIT GUARDS: HTML leaving the edit path is held
        # to the same standard as a fresh generation — photo-slot
        # binding, broken-image fixer, sensitive-claim sanitizer
        # (verified against the merchant's stored business data),
        # and the layout/AOS safety CSS. See
        # app.services.edit_guards for the full rationale.
        website = None
        if website_id:
            try:
                website = await supabase_service.get_website(str(website_id))
            except Exception as lookup_err:
                logger.warning(
                    f"🛡 Could not load website {website_id} for edit "
                    f"guards: {lookup_err} — falling back to pre-edit HTML "
                    f"as claim source"
                )
                website = None
            if website and website.get("user_id") != current_user.get("sub"):
                logger.warning(
                    f"🛡 Edit request referenced website {website_id} not "
                    f"owned by user {current_user.get('sub')}"
                )
                return JSONResponse(
                    status_code=403,
                    content={
                        "success": False,
                        "error": "Not authorized for this website",
                    },
                )
        html_result = apply_edit_guards(
            html_result,
            ai_service,
            website=website,
            previous_html=html,
        )
        if page_edit.page_problem(html_result):
            logger.error("🔷 Edit refused: the page was incomplete after the guards")
            return {"error": "Edit not applied", "success": False}
        logger.info("🔷 ✅ SUCCESS!")
        return {"html": html_result, "success": True}

    except httpx.TimeoutException:
        logger.error("🔷 TIMEOUT!")
        return {"error": "Timeout - cuba lagi", "success": False}
    except Exception as e:
        logger.error(f"🔷 Exception: {type(e).__name__}: {e}")
        return {"error": "Gagal. Cuba lagi.", "success": False}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=10000)
