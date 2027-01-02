"""
Main API Router
Combines all API endpoints
"""

from fastapi import APIRouter

from app.api.v1.endpoints import auth, websites, payments, templates, delivery, delivery_zones, menu_delivery, chat, subscription, scheduled_tasks, email_support, moderation, template_gallery, disputes, customers, penghantar_live, analytics, issue_reports, design_studio, site_qr, promo_kit, business_kit, counter_kit, hero_video, mascot_videos, tiktok, wishes, raya, aisha, promotions, website_versions, bookings, marketing
from app.api.admin import repair as admin_repair
from app.api.admin import make_good as admin_make_good
from app.api.admin import unstick_generation as admin_unstick
from app.api.admin import publish_trial as admin_publish_trial
from app.api.admin import funnel as admin_funnel
from app.api.v1.endpoints import funnel

api_router = APIRouter()

# Include all endpoint routers
api_router.include_router(auth.router, tags=["Authentication"])
api_router.include_router(websites.router, prefix="/websites", tags=["Websites"])
api_router.include_router(payments.router, prefix="/payments", tags=["Payments"])
api_router.include_router(templates.router, prefix="/templates", tags=["Templates"])
api_router.include_router(delivery.router, tags=["Delivery System"])
api_router.include_router(delivery_zones.router, tags=["Delivery Zones (Owner)"])
api_router.include_router(penghantar_live.router, tags=["Penghantar Live (Owner)"])
api_router.include_router(menu_delivery.router, prefix="/menu", tags=["Menu Management"])
api_router.include_router(chat.router, prefix="/chat", tags=["Chat System"])
api_router.include_router(subscription.router, prefix="/subscription", tags=["Subscription Management"])
api_router.include_router(scheduled_tasks.router, prefix="/tasks", tags=["Scheduled Tasks"])
api_router.include_router(email_support.router, prefix="/email", tags=["AI Email Support"])
api_router.include_router(moderation.router, tags=["Image Moderation"])
api_router.include_router(template_gallery.router, prefix="/templates", tags=["Template Gallery"])
api_router.include_router(disputes.router, tags=["Dispute Resolution"])
api_router.include_router(customers.router, tags=["Customer Lookup"])
# Merchant analytics (Analitik tab). Full paths are /api/v1/analytics/* —
# a prefix subscription_check_middleware already lock-protects. Ownership
# and per-tier history clamping are enforced inside the router.
api_router.include_router(analytics.router, tags=["Analytics"])

# Marketing attribution for binaapp.my itself: /api/v1/marketing/*
api_router.include_router(marketing.router, tags=["Marketing"])
# Admin: structural repair of stored HTML (Item 5 follow-up). Endpoint
# enforces role='admin' internally — mounted under the v1 prefix so the
# full path is POST /api/v1/admin/repair-websites.
api_router.include_router(admin_repair.router, tags=["Admin: Repair"])
# Admin: guarded make-good rewrite (regenerate product-card images with
# business context + strip biased food icons; quota is never charged).
# Full path is POST /api/v1/admin/make-good-regen.
api_router.include_router(admin_make_good.router, tags=["Admin: Make-good"])
# Admin: manual escape hatch for websites stuck on status='generating'.
# Path is POST /api/v1/admin/websites/{id}/unstick-generation. The
# scheduled sweeper in core/scheduler.py handles the common case
# automatically; this endpoint is for the long tail.
api_router.include_router(admin_unstick.router, tags=["Admin: Unstick"])
# 7-day publish trial offer for Free users: /api/v1/admin/publish-trial/*
api_router.include_router(admin_publish_trial.router)
# Signup-to-publish funnel: anonymous daily step counts.
#   POST /api/v1/funnel/event   (public, counts only)
#   GET  /api/v1/admin/funnel   (admin)
api_router.include_router(funnel.router)
api_router.include_router(admin_funnel.router)
# Report Issue → Free Regeneration (flag-gated: ISSUE_REPORT_ENABLED).
# User endpoint shares the /websites prefix (POST /websites/{id}/report-issue);
# admin endpoints live at /admin/issue-reports. With the flag off, every
# route in both routers returns 404.
api_router.include_router(issue_reports.router, prefix="/websites", tags=["Issue Reports"])
api_router.include_router(issue_reports.admin_router, tags=["Admin: Issue Reports"])
# Design Studio — credit-free palette/typography control. Shares the /websites
# prefix (GET /websites/design/options, PATCH /websites/{id}/theme). None of
# its paths collide with the routes above: /{website_id} only ever matches a
# single segment, and no existing two-segment route ends in /theme.
api_router.include_router(design_studio.router, prefix="/websites", tags=["Design Studio"])
# QR toolkit — offline QR codes and printable posters for a published site.
api_router.include_router(site_qr.router, prefix="/websites", tags=["QR Toolkit"])
# Promo Kit — offline share/story images, vCard QR and Wi-Fi QR posters.
# Same contract as the QR toolkit: owner-only, published-only, no AI call.
api_router.include_router(promo_kit.router, prefix="/websites", tags=["Promo Kit"])
# Business Kit — printable menu/price list, Google-review QR and WhatsApp
# order QR. Same contract again: owner-only, offline, no AI call.
api_router.include_router(business_kit.router, prefix="/websites", tags=["Business Kit"])
# Counter Kit — printable loyalty stamp cards, business cards, voucher
# sheets and a holiday-closure notice. Same contract again: owner-only,
# offline, no AI call.
api_router.include_router(counter_kit.router, prefix="/websites", tags=["Counter Kit"])
# Hero Video Background — a GLM (Z.ai CogVideoX) clip behind the hero.
# Flag-gated (HERO_VIDEO_ENABLED, default off → every route 404s). Making
# the clip is the only AI call; applying/adjusting/removing it is a
# credit-free HTML patch in the Design Studio shape. Paths:
# GET /websites/hero-video/options, /websites/{id}/hero-video[/generate|/jobs/{job}].
api_router.include_router(hero_video.router, prefix="/websites", tags=["Hero Video"])
# Mascot Video — a merchant's own clip with a cartoon mascot edited in by
# wan3.0-video. Flag-gated (MASCOT_VIDEO_ENABLED, default off → every route
# 404s), per-merchant daily cap. Paths: /api/v1/mascot-videos/*.
api_router.include_router(mascot_videos.router, tags=["Mascot Video"])
# Social publishing — TikTok (admin-only; posts to BinaApp's own account via
# Login Kit + Content Posting API). Paths: /api/v1/social/tiktok/*. Other
# platforms (Facebook/Instagram) will mount beside it under /social/<platform>.
api_router.include_router(tiktok.router, tags=["Social: TikTok"])

# mysyg.com surprise wishes (no login; pay per wish via ToyyibPay)
api_router.include_router(wishes.router, tags=["mysyg Wishes"])

# Free Hari Raya cards on raya.mysyg.com (no login, no payment)
api_router.include_router(raya.router, tags=["mysyg Raya cards"])

# Aisha Voice Order subscriptions (no login; ToyyibPay; set up by the onboarding agent)
api_router.include_router(aisha.router, tags=["Aisha Voice Order"])

# Promotions — voucher codes and loyalty points for customer orders. Owner
# CRUD plus a public, rate-limited quote; the order endpoint re-validates
# everything itself. Paths: /api/v1/promotions/*.
api_router.include_router(promotions.router, tags=["Promotions"])

# Version history — snapshots taken before every save/regenerate/theme/
# contact/hero-video write, with preview and credit-free restore.
# Paths: /api/v1/websites/{id}/versions[...].
api_router.include_router(website_versions.router, prefix="/websites", tags=["Version History"])

# Booking engine — real appointment slots for salons/clinics/services.
# Owner CRUD under /bookings/admin/{website_id}/..., customer flow (no
# login, rate-limited) under /bookings/public/{website_id}/....
api_router.include_router(bookings.router, tags=["Booking Engine"])
