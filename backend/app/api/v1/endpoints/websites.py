"""
Website Endpoints
Handles website generation, management, and publishing
"""

from fastapi import APIRouter, HTTPException, status, Depends, BackgroundTasks, Request
from typing import Any, Dict, List, Optional, Set
from loguru import logger
from datetime import datetime
import re
import uuid

from app.models.schemas import (
    WebsiteGenerationRequest,
    WebsiteRegenerateRequest,
    WebsiteResponse,
    WebsiteListResponse,
    PublishResponse,
    WebsiteStatus,
    Language,
)
from app.services.supabase_client import supabase_service
from app.core.supabase import get_supabase_client
from app.core.security import get_current_user, require_verified_email
from app.core.admin import require_admin
from app.services.ai_service import ai_service
from app.services.storage_service import storage_service
from app.services.templates import TemplateService
from app.core.config import settings
from app.services.site_domains import resolve_site_domain, site_url
from app.middleware.subscription_guard import SubscriptionGuard
from app.services.subscription_service import subscription_service, WEBSITE_QUOTA_STATUS_FILTER
from app.utils.html_inject import insert_before_body

router = APIRouter()


@router.post("/generate", response_model=WebsiteResponse, status_code=status.HTTP_201_CREATED)
async def generate_website(
    request: WebsiteGenerationRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    _limit_check: dict = Depends(SubscriptionGuard.check_limit("create_website"))
):
    """
    Generate a new website using AI

    SUBSCRIPTION CHECK: Verifies user hasn't reached website limit before creation.
    PROFILE CHECK: Ensures user profile exists before creating website (FK constraint).
    """
    _addon_deducted = None  # initialize here so except blocks can always reference it
    try:
        user_id = current_user.get("sub")
        user_email = current_user.get("email")

        logger.info(f"[GENERATE] Starting website generation for user={user_id}, subdomain={request.subdomain}")

        # ============================================================
        # HARD LIMIT ENFORCEMENT — DO NOT MOVE, DO NOT SKIP
        # Uses COUNT from source-of-truth (websites table), not cached counter
        # ============================================================
        import httpx as _httpx

        _base_url = settings.SUPABASE_URL
        _svc_headers = supabase_service.headers

        # Admin (founder) accounts bypass quota enforcement entirely.
        _is_admin_bypass = await subscription_service._is_admin(user_id)
        if _is_admin_bypass:
            logger.info(f"[LIMIT CHECK] admin bypass for user={user_id}")

        # 1. Count actual websites owned by this user (source of truth).
        # WEBSITE_QUOTA_STATUS_FILTER excludes pre-payment drafts (they flip
        # to 'published' at publish time) and failed generations (no site
        # was produced) so neither occupies a website slot.
        async with _httpx.AsyncClient() as _client:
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

        # 2. Get plan limit from active subscription.
        # Order by current_period_end DESC so users with multiple subscription
        # rows (e.g. legacy STARTER + current PRO) resolve to their highest
        # active tier — picking by created_at can return a stale lower tier.
        async with _httpx.AsyncClient() as _client:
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

        if not _is_admin_bypass and (_sub_resp.status_code != 200 or not _sub_resp.json()):
            raise HTTPException(
                status_code=403,
                detail={"error": "no_active_subscription", "message": "Tiada langganan aktif. Sila subscribe dahulu."}
            )

        _sub_rows = _sub_resp.json() if _sub_resp.status_code == 200 else []
        if _sub_rows:
            _sub_data = _sub_rows[0]
            websites_limit = _sub_data["subscription_plans"]["websites_limit"]
            plan_name = _sub_data["subscription_plans"]["plan_name"]
        else:
            # Admin bypass with no subscription row — treat as unlimited.
            websites_limit = None
            plan_name = "admin"

        # Handle unlimited plans (websites_limit = None) and admin bypass.
        if websites_limit is not None and not _is_admin_bypass:
            # 3. Website slot add-ons. A purchased slot is permanent capacity:
            #    it keeps counting after it is marked used (the site it funded
            #    is still live), so total_allowed = plan limit + every slot
            #    bought. Only unused rows are candidates for the bookkeeping
            #    deduction in step 5. See SubscriptionService._check_website_slots.
            _slots = await subscription_service.get_website_slot_purchases(user_id)
            _addon_data = _slots["rows"]
            addon_credits = _slots["purchased"]

            total_allowed = websites_limit + addon_credits

            logger.info(f"[LIMIT CHECK] user={user_id} actual={actual_count} plan_limit={websites_limit} addon_slots={addon_credits} unused={_slots['available']} total_allowed={total_allowed}")

            # 4. BLOCK if at or over limit
            if actual_count >= total_allowed:
                logger.warning(f"[LIMIT BLOCKED] user={user_id} tried to create website ({actual_count}/{total_allowed})")
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": "subscription_limit_reached",
                        "message": f"Had website dicapai ({actual_count}/{total_allowed}). Upgrade plan atau beli addon tambahan.",
                        "current_usage": actual_count,
                        "limit": websites_limit,
                        "addon_credits": addon_credits,
                        "total_allowed": total_allowed,
                        "plan": plan_name
                    }
                )

            # 5. If this site lands on a purchased slot, mark one unused slot as
            #    used now (before generation starts). Increment quantity_used;
            #    flip status to 'depleted' when fully consumed. Bookkeeping only:
            #    the slot keeps counting toward total_allowed either way.
            if actual_count >= websites_limit and _addon_data:
                _addon_to_use = _addon_data[0]
                _prev_qty_used = _addon_to_use.get("quantity_used") or 0
                _new_qty_used = _prev_qty_used + 1
                _new_status = "depleted" if _new_qty_used >= (_addon_to_use.get("quantity") or 0) else "active"
                async with _httpx.AsyncClient() as _client:
                    await _client.patch(
                        f"{_base_url}/rest/v1/addon_purchases",
                        headers={**_svc_headers, "Prefer": "return=minimal"},
                        params={"id": f"eq.{_addon_to_use['id']}"},
                        json={"quantity_used": _new_qty_used, "status": _new_status}
                    )
                _addon_deducted = {
                    "id": _addon_to_use["id"],
                    "prev_quantity_used": _prev_qty_used,
                    "prev_status": _addon_to_use.get("status", "active"),
                }
                logger.info(f"[ADDON USED] user={user_id} addon_id={_addon_to_use['id']}")

        # ============================================================
        # END LIMIT ENFORCEMENT
        # ============================================================

        # Sync usage_tracking counter with actual count (keeps dashboard accurate)
        try:
            async with _httpx.AsyncClient() as _client:
                await _client.patch(
                    f"{_base_url}/rest/v1/usage_tracking",
                    headers={**_svc_headers, "Prefer": "return=minimal"},
                    params={"user_id": f"eq.{user_id}"},
                    json={"websites_count": actual_count, "updated_at": datetime.utcnow().isoformat()}
                )
        except Exception as sync_err:
            logger.warning(f"[USAGE SYNC] Failed to sync counter: {sync_err}")
            # Non-fatal — don't block creation for this

        # CRITICAL: Ensure profile exists BEFORE creating website
        # The websites table has FK to profiles, not auth.users
        profile_exists = await supabase_service.ensure_profile_exists(user_id, user_email)
        if not profile_exists:
            logger.error(f"[GENERATE] ❌ Profile creation/verification failed for user: {user_id}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to verify user profile. Please try logging out and back in."
            )
        logger.info(f"[GENERATE] ✅ Profile check passed for user: {user_id}")

        # Check AI hero limit before generation (AI always generates hero content)
        hero_check = await subscription_service.check_limit(user_id, "generate_ai_hero")
        if not hero_check.get("allowed"):
            logger.warning(f"[GENERATE] AI hero limit reached for user {user_id}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "LIMIT_REACHED",
                    "message": hero_check.get("message", "Had AI hero tercapai."),
                    "upgrade_options": hero_check.get("can_buy_addon", False)
                }
            )

        # Check AI image limit if user has no uploaded images (AI will generate images)
        if not request.uploaded_images or len(request.uploaded_images) == 0:
            image_check = await subscription_service.check_limit(user_id, "generate_ai_image")
            if not image_check.get("allowed"):
                logger.warning(f"[GENERATE] AI image limit reached for user {user_id}")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error": "LIMIT_REACHED",
                        "message": image_check.get("message", "Had AI image tercapai."),
                        "upgrade_options": image_check.get("can_buy_addon", False)
                    }
                )

        # Check subdomain availability
        subdomain_available = await supabase_service.check_subdomain_available(request.subdomain)
        if not subdomain_available:
            logger.warning(f"[GENERATE] Subdomain already taken: {request.subdomain}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Subdomain already taken"
            )

        # Check if storage also has this subdomain
        storage_exists = await storage_service.check_subdomain_exists(request.subdomain)
        if storage_exists:
            logger.warning(f"[GENERATE] Subdomain exists in storage: {request.subdomain}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Subdomain already exists in storage"
            )

        # Create website record
        website_id = str(uuid.uuid4())
        website_data = {
            "id": website_id,
            "user_id": user_id,
            "business_name": request.business_name,
            "business_type": request.business_type,
            "subdomain": request.subdomain,
            "status": WebsiteStatus.GENERATING,
            "language": request.language,
            "include_whatsapp": request.include_whatsapp,
            "whatsapp_number": request.whatsapp_number,
            "include_maps": request.include_maps,
            "location_address": request.location_address,
            "include_ecommerce": request.include_ecommerce,
            "contact_email": request.contact_email,
            # Persist the description so regenerate can reuse it without
            # making the user retype subdomain/business name/etc. Counter
            # starts at 0 and is incremented to 1 by the background task
            # AFTER the AI generation succeeds — see post-PR665 hardening,
            # otherwise an AI timeout would still burn the user's quota.
            "description": request.description,
            "generation_count": 0,
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }

        website = await supabase_service.create_website(website_data)

        # CRITICAL: Track usage. The website slot (if any) was already marked
        # used in step 5 above, with rollback on failure — do NOT consume it a
        # second time here off the guard's `using_addon` flag.
        try:
            await subscription_service.increment_usage(user_id, "create_website")
            logger.info(f"📊 Incremented websites_count for user {user_id}")
        except Exception as usage_err:
            # Don't block website creation if usage tracking fails, but log loudly
            logger.warning(f"⚠️ Usage tracking failed for user {user_id}: {usage_err}")

        # Generate website in background (pass user_id for AI usage tracking)
        background_tasks.add_task(
            generate_website_content,
            website_id,
            request,
            user_id
        )

        logger.info(f"Website generation started: {website_id}")

        return WebsiteResponse(
            id=website["id"],
            user_id=website["user_id"],
            business_name=website["business_name"],
            subdomain=website["subdomain"],
            full_url=f"https://{request.subdomain}{settings.SUBDOMAIN_SUFFIX}",
            status=WebsiteStatus.GENERATING,
            created_at=datetime.fromisoformat(website["created_at"]),
            updated_at=datetime.fromisoformat(website["updated_at"]),
            published_at=None,
            html_content=None,
            preview_url=None
        )

    except HTTPException:
        # Rollback addon credit if it was deducted before the error
        if _addon_deducted:
            try:
                import httpx as _httpx_rollback
                _base_url = settings.SUPABASE_URL
                _svc_headers = supabase_service.headers
                async with _httpx_rollback.AsyncClient() as _client:
                    await _client.patch(
                        f"{_base_url}/rest/v1/addon_purchases",
                        headers={**_svc_headers, "Prefer": "return=minimal"},
                        params={"id": f"eq.{_addon_deducted['id']}"},
                        json={
                            "quantity_used": _addon_deducted["prev_quantity_used"],
                            "status": _addon_deducted["prev_status"],
                        }
                    )
                logger.info(f"[ADDON ROLLBACK] Restored addon credit {_addon_deducted['id']} for user {user_id}")
            except Exception as rollback_err:
                logger.error(f"[ADDON ROLLBACK] Failed to restore addon credit: {rollback_err}")
        raise
    except Exception as e:
        logger.error(f"Error generating website: {e}")
        # Rollback addon credit if it was deducted before the error
        if _addon_deducted:
            try:
                import httpx as _httpx_rollback
                _base_url = settings.SUPABASE_URL
                _svc_headers = supabase_service.headers
                async with _httpx_rollback.AsyncClient() as _client:
                    await _client.patch(
                        f"{_base_url}/rest/v1/addon_purchases",
                        headers={**_svc_headers, "Prefer": "return=minimal"},
                        params={"id": f"eq.{_addon_deducted['id']}"},
                        json={
                            "quantity_used": _addon_deducted["prev_quantity_used"],
                            "status": _addon_deducted["prev_status"],
                        }
                    )
                logger.info(f"[ADDON ROLLBACK] Restored addon credit {_addon_deducted['id']} for user {user_id}")
            except Exception as rollback_err:
                logger.error(f"[ADDON ROLLBACK] Failed to restore addon credit: {rollback_err}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate website"
        )


async def generate_website_content(
    website_id: str,
    request: WebsiteGenerationRequest,
    user_id: str = None,
    free_regen_report_id: str = None,
):
    """
    Background task to generate website content using AI

    free_regen_report_id: set ONLY by the regenerate endpoint when this run
    is a make-good regeneration granted by an issue report (flag-gated,
    ISSUE_REPORT_ENABLED). In that mode the run is free: no generate_ai_hero
    or ai_images_used usage is charged, and the AI-image budget is the
    standard FREE_AI_IMAGES_PER_SITE default instead of the user's remaining
    quota. On success the report is stamped regen_used=true + resolved; a
    failed generation leaves the report untouched so the user can retry.
    """
    import asyncio
    from app.services.generation_heartbeat import (
        clear_heartbeat,
        heartbeat_loop,
    )

    # Heartbeat task runs alongside the AI call so the stuck-generation
    # sweeper (core/scheduler.py) can tell the difference between "still
    # working" and "worker died". Cancelled + cleared in the finally
    # block — never left dangling. Heartbeat write failures must not
    # kill generation: they're logged and swallowed inside the helper.
    heartbeat_task = asyncio.create_task(heartbeat_loop(website_id))

    try:
        logger.info(f"🚀 Starting website generation for {website_id}")
        logger.info(f"   Business: {request.business_name}")
        logger.info(f"   Language: {request.language}")
        logger.info(f"   Include E-commerce: {request.include_ecommerce}")

        # Determine the user's remaining AI-image quota so the build hard-caps
        # food-image generation and never overshoots the plan limit. None = no
        # cap (unlimited plan, anonymous build, or quota lookup failed → fail
        # open to preserve prior behaviour; the post-build increment still runs).
        max_ai_images = None
        if free_regen_report_id:
            # Make-good regen: explicit bypass of the per-user quota lookup.
            # The budget is the standard free-by-default cap — bounded, not
            # unlimited — and nothing is charged afterwards (see the usage
            # tracking block below). We deliberately do NOT consult
            # check_limit here: a quota-exhausted user must still get the
            # make-good images that were part of what was broken.
            from app.services.ai_service import free_ai_images_per_site
            max_ai_images = free_ai_images_per_site()
            logger.info(
                f"🔁 Free make-good regeneration for site={website_id} "
                f"(report={free_regen_report_id}) — AI image budget {max_ai_images}, "
                f"no usage will be charged"
            )
        elif user_id:
            try:
                img_check = await subscription_service.check_limit(user_id, "generate_ai_image")
                if img_check.get("unlimited"):
                    max_ai_images = None
                elif not img_check.get("allowed"):
                    max_ai_images = 0
                else:
                    remaining = img_check.get("remaining")
                    if remaining is None:
                        limit = img_check.get("limit") or 0
                        current = img_check.get("current_usage") or 0
                        remaining = (limit - current) + img_check.get("addon_credits", 0)
                    max_ai_images = max(0, int(remaining))
                logger.info(f"🎯 AI image budget for user {user_id}: {max_ai_images}")
            except Exception as quota_err:
                logger.warning(f"⚠️ Could not determine AI image budget, leaving uncapped: {quota_err}")
                max_ai_images = None

        # Step 1: Generate HTML using AI, bounded by a flag-aware budget:
        # 180s for normal generations, extended when the premium design
        # loop is active on the GLM path (GLM + review + one revision can
        # legitimately run ~8.5 minutes — the guard must not kill a healthy
        # premium generation mid-revision).
        from app.services.ai_service import generation_outer_timeout_seconds
        generation_budget = generation_outer_timeout_seconds()
        logger.info(f"⏱️  Step 1/4: Calling AI generation service (max {generation_budget:.0f}s timeout)...")
        try:
            ai_response = await asyncio.wait_for(
                ai_service.generate_website(request, max_ai_images=max_ai_images),
                timeout=generation_budget
            )
            logger.info(f"✅ Step 1/4: AI generation completed - {len(ai_response.html_content)} chars generated")
        except asyncio.TimeoutError:
            error_msg = (
                f"AI generation timed out after {generation_budget:.0f} seconds. "
                "Please try again with a shorter description or fewer features."
            )
            logger.error(f"❌ {error_msg}")
            raise Exception(error_msg)

        # Before the usage charge: a blank page is a failed build.
        from app.services.page_edit import BLANK_BUILD_MESSAGE, is_blank_build
        if is_blank_build(ai_response.html_content):
            raise RuntimeError(BLANK_BUILD_MESSAGE)

        # Track AI usage after successful generation. Skipped entirely for
        # a free make-good regeneration: neither ai_hero_used nor
        # ai_images_used moves — the bypass is this explicit branch, never
        # a mutation/refund inside the usage tracker itself.
        if user_id and not free_regen_report_id:
            try:
                # AI always generates hero content
                await subscription_service.increment_usage(user_id, "generate_ai_hero")
                logger.info(f"📊 Incremented ai_hero_used for user {user_id}")

                # Track AI-generated images if any were produced
                if ai_response.ai_images_count > 0:
                    await subscription_service.increment_usage(
                        user_id, "generate_ai_image", count=ai_response.ai_images_count
                    )
                    logger.info(f"📊 Incremented ai_images_used by {ai_response.ai_images_count} for user {user_id}")
            except Exception as usage_err:
                logger.warning(f"⚠️ AI usage tracking failed for user {user_id}: {usage_err}")
        elif free_regen_report_id:
            logger.info(
                f"🔁 Make-good regen for site={website_id}: skipping usage charge "
                f"(ai_hero + {ai_response.ai_images_count} images uncharged, report={free_regen_report_id})"
            )

        html_content = ai_response.html_content

        # Extract palette from the AI-generated HTML once and reuse for
        # every widget injection below. Widgets that accept theme_tokens
        # will inherit primary/accent instead of using hard-coded
        # defaults. Empty dict if extraction finds nothing — widgets
        # then fall back to their existing defaults.
        from app.services.ai_service import extract_theme_tokens
        theme_tokens = extract_theme_tokens(html_content)
        if theme_tokens:
            logger.info(f"🎨 Extracted theme tokens from AI HTML: {theme_tokens}")

        # Step 2: Inject delivery widget if needed
        logger.info("⏱️  Step 2/4: Processing delivery widget...")
        if request.include_ecommerce:
            logger.info(f"🛒 Delivery mode enabled - injecting delivery widget for website {website_id}")

            # Initialize template service
            template_service = TemplateService()

            # Inject delivery widget with website_id. theme_tokens carry the
            # extracted site palette; the explicit primary_color is only the
            # fallback when extraction found nothing — neutral dark, not the
            # legacy template orange.
            from app.services.templates import WIDGET_FALLBACK_PRIMARY_DARK
            html_content = template_service.inject_delivery_widget(
                html=html_content,
                website_id=website_id,
                whatsapp_number=request.whatsapp_number or "+60123456789",
                primary_color=WIDGET_FALLBACK_PRIMARY_DARK,
                business_type=request.business_type,
                description=request.description,
                language=request.language.value if hasattr(request, 'language') and request.language else "ms",
                theme_tokens=theme_tokens,
            )

            logger.info("✅ Step 2/4: Delivery widget injected successfully")
        else:
            logger.info("⏭️  Step 2/4: Delivery widget skipped (not enabled)")

        # Step 3: Inject chat widget
        logger.info("⏱️  Step 3/4: Injecting chat widget...")
        template_service = TemplateService()
        html_content = template_service.inject_chat_widget(
            html=html_content,
            website_id=website_id,
            api_url="https://binaapp-backend.onrender.com",
            theme_tokens=theme_tokens,
        )
        logger.info("✅ Step 3/4: Chat widget injected successfully")

        # Visual gate, repair-only: this path replaces a page the merchant
        # already has (a regeneration, a make-good rebuild), so the gate
        # fixes what it can and never blocks. Before the gate audit this
        # path shipped pages nothing had looked at.
        try:
            from app.services.visual_gate import gate_and_repair
            _items = [str(getattr(m, "name", None) or (m.get("name") if isinstance(m, dict) else "") or "")
                      for m in (getattr(request, "menu_items", None) or [])]
            _lang = request.language.value if hasattr(request, "language") and hasattr(request.language, "value") else str(getattr(request, "language", "ms") or "ms")
            _vision = ai_service._call_gate_vision_model if (ai_service.qwen_api_key or ai_service.zai_api_key) else None
            html_content, _gate = await gate_and_repair(
                html_content,
                path="make_good_regen" if free_regen_report_id else "websites_api",
                expect_map=bool(getattr(request, "include_maps", True) and getattr(request, "location_address", None)),
                expect_whatsapp=bool(getattr(request, "include_whatsapp", True) and request.whatsapp_number),
                item_names=_items, language=_lang, call_vision=_vision, job_id=str(website_id),
                business={"name": request.business_name, "type": getattr(request, "business_type", None) or "",
                          "description": request.description, "items": _items},
            )
            if _gate.rendered and not _gate.passed:
                from app.services.ops_alerts import alert as _ops_alert
                _ops_alert(
                    "gate_warning", business_name=str(request.business_name or ""), user_id=str(user_id or ""),
                    website_id=str(website_id),
                    reason=f"{_gate.summary()} — " + "; ".join(f"{c.name}: {c.detail}" for c in _gate.failed)[:600],
                    details={"Fixes tried": ", ".join(_gate.fixes) or "none"},
                )
        except Exception as _gate_err:
            logger.error(f"🚨 VISUAL_GATE_ERROR path=websites_api site={website_id}: {_gate_err}")

        # Step 4: Update database
        logger.info("⏱️  Step 4/4: Updating database...")
        # Bump generation_count atomically with the success update so a
        # failed AI run can't burn the user's regenerate quota. We re-read
        # the row to get the canonical current value rather than trusting
        # an in-memory count — if two regenerates raced, the optimistic
        # WHERE clause on update_website (id=eq) makes "last write wins"
        # safe enough; both succeed and the final count reflects both.
        current = await supabase_service.get_website(website_id)
        prev_count = (current or {}).get("generation_count") or 0
        update_data = {
            "html_content": html_content,
            "status": WebsiteStatus.DRAFT,
            "meta_title": ai_response.meta_title,
            "meta_description": ai_response.meta_description,
            "sections": ai_response.sections,
            # No "integrations" here. It was a derived list — the same four
            # strings for every site — written to a column no migration ever
            # created, and nothing in the backend or the app ever read it.
            # PostgREST rejects the WHOLE patch over one unknown column, so on
            # 2026-09-13 it took the generated HTML, the meta tags, the
            # sections and the generation count with it.
            "generation_count": prev_count + 1,
            "error_message": None,
            "updated_at": datetime.utcnow().isoformat()
        }

        # Learning loop (§9): the previous plan for this site was
        # regenerated; the new one is recorded against the same website id.
        try:
            from app.services.design_plan_store import mark_outcome as _mark_plan_outcome
            await _mark_plan_outcome(website_id, "regenerated")
            await ai_service.record_last_plan(
                category=getattr(request, "business_type", None) or (current or {}).get("business_type"),
                website_id=website_id,
                user_id=(current or {}).get("user_id"),
                html=html_content,
            )
        except Exception as _plan_err:
            logger.warning(f"🎨 Plan record skipped: {_plan_err}")

        saved = await supabase_service.update_website(website_id, update_data)
        if not saved:
            # This used to log "Database updated successfully" and then
            # "completed successfully" on top of a 400, so a regeneration that
            # stored nothing looked like a finished one — while the merchant's
            # credit, and a make-good grant, were spent on it.
            raise RuntimeError(
                "generated page could not be saved — see the [DB UPDATE] line above"
            )

        logger.info("✅ Step 4/4: Database updated successfully")
        logger.info(f"🎉 Website generation completed successfully: {website_id}")

        # Consume the make-good grant only now that the regeneration has
        # fully succeeded — the failure branches below never touch the
        # report, so a failed run leaves the grant intact for a retry.
        if free_regen_report_id:
            from app.services.issue_report_service import issue_report_service
            marked = await issue_report_service.mark_regen_completed(free_regen_report_id)
            if marked:
                logger.info(
                    f"🔁 Free make-good regeneration completed for site={website_id} "
                    f"(report={free_regen_report_id} → resolved, regen_used=true)"
                )
            else:
                # Loud: an unmarked report means the grant could be spent
                # again. Surfaced for ops follow-up via /admin/issue-reports.
                logger.error(
                    f"🛑 Make-good regen succeeded but report {free_regen_report_id} "
                    f"could not be marked used for site={website_id} — grant may be reusable"
                )

    except asyncio.TimeoutError:
        error_msg = "Generation timed out - please try again"
        logger.error(f"❌ Timeout error for website {website_id}: {error_msg}")

        # Mark website as failed
        await supabase_service.update_website(website_id, {
            "status": WebsiteStatus.FAILED,
            "error_message": error_msg,
            "updated_at": datetime.utcnow().isoformat()
        })

    except Exception as e:
        logger.error(f"❌ Error in background generation for {website_id}: {str(e)}", exc_info=True)

        # Mark website as failed
        await supabase_service.update_website(website_id, {
            "status": WebsiteStatus.FAILED,
            "error_message": str(e),
            "updated_at": datetime.utcnow().isoformat()
        })

    finally:
        # Stop the heartbeat regardless of which branch ran. Swallow
        # cleanup errors so a slow Supabase response on the way out
        # can't surface as an unhandled background-task exception.
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except (asyncio.CancelledError, Exception):
            pass
        try:
            await clear_heartbeat(website_id)
        except Exception as cleanup_err:
            logger.warning(
                f"[heartbeat] post-generation clear failed for "
                f"{website_id}: {cleanup_err}"
            )


#: Generated drafts listed for a user who can publish them (newest first).
MAX_LISTED_DRAFTS = 5

#: The list needs no page HTML: selecting it shipped every site's full page
#: (agp's account: ~240 rows) and took 3-6 s on mobile.
LIST_COLUMNS = "id, user_id, business_name, name, subdomain, status, created_at, updated_at, published_at"
# Migration 061. Asked for separately so a schema without it still lists.
LIST_COLUMNS_WITH_DOMAIN = LIST_COLUMNS + ", site_domain"
# Migration 044: the address a draft was generated for.
LIST_COLUMNS_FULL = LIST_COLUMNS_WITH_DOMAIN + ", requested_subdomain"


def draft_suggested_subdomain(row: Dict[str, Any]) -> Optional[str]:
    """The address to offer for a draft: the one asked for when it was
    generated, else one made from the business name."""
    from app.services.draft_replace import clean_subdomain, subdomain_unusable

    name = str(row.get("business_name") or row.get("name") or "").lower()
    for raw in (row.get("requested_subdomain"), re.sub(r"[^a-z0-9]+", "-", name)):
        clean = clean_subdomain(re.sub(r"-+", "-", str(raw or "")))[:40].strip("-")
        if len(clean) >= 2 and not subdomain_unusable(clean):
            return clean
    return None


def order_for_list(rows: List[Dict[str, Any]], replaceable_ids: Set[str]) -> List[Dict[str, Any]]:
    """Publishable drafts first, then the most recently worked-on site.
    PostgREST returns rows in no particular order: with ~150 sites the
    draft card the merchant came to publish sat somewhere mid-list on
    mobile and read as missing."""
    def stamp(r: Dict[str, Any]) -> str:
        return str(r.get("updated_at") or r.get("published_at") or r.get("created_at") or "")
    newest_first = sorted(rows, key=stamp, reverse=True)
    return sorted(newest_first, key=lambda r: 0 if r.get("id") in replaceable_ids else 1)


@router.get("/", response_model=List[WebsiteListResponse])
async def list_websites(current_user: dict = Depends(get_current_user)):
    """
    Get all websites for the current user
    """
    try:
        user_id = current_user.get("sub")
        websites = None
        for columns in (LIST_COLUMNS_FULL, LIST_COLUMNS_WITH_DOMAIN, LIST_COLUMNS):
            websites = await supabase_service.get_user_websites(user_id, columns=columns)
            if websites is not None:
                break

        if not websites:
            return []

        # A user who can publish may put a generated draft live from My
        # Projects ("Terbitkan ke subdomain"), on an address of its own or
        # over one of their live sites: their newest drafts are listed,
        # flagged. A live site shows they can; without one the plan is
        # asked. Everyone else (a free account before payment) still never
        # sees them.
        has_live = any(w.get("status") == "published" and w.get("subdomain") for w in websites)
        drafts = sorted(
            (w for w in websites if w.get("status") == "pending_payment"),
            key=lambda w: str(w.get("created_at") or ""), reverse=True,
        )
        may_publish = has_live
        if drafts and not may_publish:
            try:
                from app.services.plan_features import can_publish_subdomain
                may_publish = await can_publish_subdomain(user_id)
            except Exception as plan_err:
                logger.warning(f"Draft listing: plan check failed for {user_id}: {plan_err}")
        listed_drafts = {w.get("id") for w in drafts[:MAX_LISTED_DRAFTS]} if may_publish else set()

        websites = order_for_list(websites, listed_drafts)

        result = []
        for w in websites:
            try:
                # Handle potential null/missing values
                website_status = w.get("status", "draft")
                replaceable = False

                # Hide pre-payment drafts from the dashboard. The generator
                # persists finished HTML as status='pending_payment' so the work
                # is never lost, but a brand-new user who hasn't paid shouldn't
                # see a half-broken "draft" website yet — it surfaces only once
                # publish flips it to 'published'. (Except for a user who
                # can publish: see listed_drafts above.)
                if website_status == "pending_payment":
                    if w.get("id") not in listed_drafts:
                        continue
                    website_status = "draft"
                    replaceable = True

                # Ensure status is valid enum value
                if website_status not in ["draft", "generating", "published", "failed"]:
                    website_status = "draft"

                result.append(WebsiteListResponse(
                    id=w["id"],
                    business_name=w.get("business_name") or w.get("name") or w.get("subdomain") or "Untitled",
                    # A draft's placeholder "draft-<id>" is not a real address.
                    subdomain=None if replaceable else w.get("subdomain"),
                    full_url=site_url(w["subdomain"], w.get("site_domain")) if (w.get("subdomain") and not replaceable) else None,
                    site_domain=resolve_site_domain(w.get("site_domain")),
                    status=website_status,
                    created_at=datetime.fromisoformat(w["created_at"]) if w.get("created_at") else datetime.utcnow(),
                    published_at=datetime.fromisoformat(w["published_at"]) if w.get("published_at") else None,
                    replaceable_draft=replaceable,
                    suggested_subdomain=draft_suggested_subdomain(w) if replaceable else None,
                ))
            except Exception as item_error:
                logger.warning(f"Skipping website {w.get('id')}: {item_error}")
                continue

        return result

    except Exception as e:
        logger.error(f"Error listing websites: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve websites"
        )


@router.get("/{website_id}", response_model=WebsiteResponse)
async def get_website(
    website_id: str,
    current_user: dict = Depends(get_current_user)
):
    """
    Get a specific website by ID
    """
    try:
        website = await supabase_service.get_website(website_id)

        if not website:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        # Check ownership
        if website["user_id"] != current_user.get("sub"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access this website"
            )

        # Handle potential null/missing values
        website_status = website.get("status", "draft")
        # Ensure status is valid enum value
        if website_status not in ["draft", "generating", "published", "failed"]:
            website_status = "draft"

        subdomain = website.get("subdomain")
        full_url = site_url(subdomain, website.get("site_domain")) if subdomain else None

        return WebsiteResponse(
            site_domain=resolve_site_domain(website.get("site_domain")),
            id=website["id"],
            user_id=website["user_id"],
            business_name=website.get("business_name"),
            subdomain=subdomain,
            full_url=full_url,
            status=website_status,
            created_at=datetime.fromisoformat(website["created_at"]) if website.get("created_at") else datetime.utcnow(),
            updated_at=datetime.fromisoformat(website["updated_at"]) if website.get("updated_at") else None,
            published_at=datetime.fromisoformat(website["published_at"]) if website.get("published_at") else None,
            html_content=website.get("html_content"),
            preview_url=website.get("preview_url"),
            description=website.get("description"),
            generation_count=website.get("generation_count"),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting website: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve website"
        )


@router.patch("/{website_id}/regenerate", response_model=WebsiteResponse)
async def regenerate_website(
    website_id: str,
    request: WebsiteRegenerateRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    """
    Re-run AI generation for an existing website, optionally with a new
    description prompt. The subdomain, business name, integration
    settings, and other metadata are preserved.

    Auth: only the website owner (or admin) may regenerate.
    Quota: counts as one `generate_ai_hero` use, same as initial create.
           Uses the existing addon-credit flow.
    Flow:  marks the website as `generating`, kicks off the background
           AI task, returns 202 immediately. The frontend polls
           GET /{website_id} until status flips back to `draft`.
    """
    user_id = current_user.get("sub")

    # 1. Load + ownership check
    website = await supabase_service.get_website(website_id)
    if not website:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Website not found",
        )
    if website["user_id"] != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to regenerate this website",
        )

    # 2. Don't allow regenerate while another generation is in flight —
    # avoids double-billing and double-writing html_content.
    if website.get("status") == WebsiteStatus.GENERATING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A generation is already in progress for this website. Please wait until it completes.",
        )

    # 2b. A failed row does not occupy a website slot (it never produced a
    # site), so regenerating it is the moment it starts counting again —
    # run the same slot check a brand-new site gets. No slot is marked used
    # here: the original create already did that bookkeeping.
    if website.get("status") == WebsiteStatus.FAILED:
        slot_check = await subscription_service.check_limit(user_id, "create_website")
        if not slot_check.get("allowed"):
            logger.warning(
                f"[REGENERATE] website slot limit reached for user {user_id} "
                f"on failed website {website_id}: {slot_check.get('message')}"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "subscription_limit_reached",
                    "message": slot_check.get("message"),
                    "current_usage": slot_check.get("current_usage"),
                    "limit": slot_check.get("limit"),
                    "total_allowed": slot_check.get("total_allowed"),
                    "can_buy_addon": slot_check.get("can_buy_addon", False),
                    "addon_type": slot_check.get("addon_type"),
                    "addon_price": slot_check.get("addon_price"),
                    "upgrade_url": "/dashboard/billing",
                },
            )

    # 3. Resolve description: explicit override wins, otherwise reuse
    # the persisted one. If neither exists (legacy row with no stored
    # description), refuse — the user must provide one.
    new_description = request.description or website.get("description")
    if not new_description or len(new_description.strip()) < 10:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "description_required",
                "message": (
                    "This website has no saved description. "
                    "Please provide a description to regenerate."
                ),
            },
        )

    # 4. Quota enforcement — regenerate calls the AI just like create, so
    # it must respect the same `generate_ai_hero` limit. We deliberately
    # use the same helper the create flow uses (subscription_service.
    # check_limit) so any future quota changes apply uniformly. This is
    # the same path that catches the "addon credit available" case.
    #
    # EXCEPTION (flag-gated make-good flow): if this site holds an unused
    # issue-report grant (status=auto_regen_granted, regen_used=false),
    # this ONE regeneration is free — the quota check is skipped entirely
    # rather than decremented-and-refunded, so the user's counters never
    # move. The grant is consumed by the background task only after the
    # generation succeeds. Any lookup failure falls through to the normal
    # quota path (fail closed: no grant → no bypass).
    free_regen_report_id = None
    from app.services.issue_report_service import (
        issue_report_enabled,
        issue_report_service,
    )
    if issue_report_enabled():
        granted_report = await issue_report_service.get_unused_granted_report(website_id)
        if granted_report:
            free_regen_report_id = granted_report["id"]
            logger.info(
                f"🔁 Free make-good regeneration for site={website_id} "
                f"(report={free_regen_report_id}) — bypassing generate_ai_hero quota check"
            )

    if not free_regen_report_id:
        hero_check = await subscription_service.check_limit(user_id, "generate_ai_hero")
        if not hero_check.get("allowed"):
            logger.warning(
                f"[REGENERATE] AI hero limit reached for user {user_id} on website {website_id}"
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "LIMIT_REACHED",
                    "message": hero_check.get("message", "Had AI hero tercapai."),
                    "upgrade_options": hero_check.get("can_buy_addon", False),
                    "current_usage": hero_check.get("current_usage"),
                    "limit": hero_check.get("limit"),
                },
            )

    # 5. Optimistically flag the website as generating + persist the new
    # description. generation_count is deliberately NOT bumped here —
    # post-PR665 hardening moved that bump into the background task on
    # success so a timeout/failure doesn't burn the user's quota. The
    # counter increment lives in generate_website_content's Step 4 update.
    # Version history: a regenerate replaces the whole page — keep the one
    # the merchant has now so a result they dislike is not permanent.
    from app.services import website_versions as _versions
    await _versions.snapshot(website_id, website.get("html_content"), "regenerate", user_id)

    update_payload = {
        "status": WebsiteStatus.GENERATING,
        "description": new_description,
        "error_message": None,
        "updated_at": datetime.utcnow().isoformat(),
    }
    update_ok = await supabase_service.update_website(website_id, update_payload)
    if not update_ok:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to mark website as regenerating",
        )
    prev_count = website.get("generation_count") or 0

    # 6. Reconstitute a WebsiteGenerationRequest from the saved row so we
    # can hand it to the same background task the create flow uses. This
    # keeps the generation pipeline single-sourced — any improvements
    # (e.g. widget catalogue, theme tokens) apply to regenerate too.
    language_value = website.get("language") or "ms"
    try:
        language_enum = Language(language_value)
    except ValueError:
        language_enum = Language.MALAY

    # The merchant's stored menu (menu_items + menu_categories) travels with
    # the regeneration. Without it the request carried no items and every
    # regenerated site was built from the prose alone — four invented cards
    # and invented prices on a 32-item menu.
    stored_menu_items = await supabase_service.get_menu_items(website_id)
    logger.info(f"[REGENERATE] {len(stored_menu_items)} stored menu item(s) attached for website {website_id}")

    ai_request = WebsiteGenerationRequest(
        description=new_description,
        language=language_enum,
        business_name=website["business_name"],
        menu_items=stored_menu_items or None,
        business_type=website.get("business_type"),
        subdomain=website["subdomain"],
        include_whatsapp=bool(website.get("include_whatsapp")),
        whatsapp_number=website.get("whatsapp_number"),
        include_maps=bool(website.get("include_maps")),
        location_address=website.get("location_address"),
        include_ecommerce=bool(website.get("include_ecommerce")),
        contact_email=website.get("contact_email"),
        # Regenerate doesn't currently support re-uploading images. The
        # AI will fall back to its image pool / Stability AI just like a
        # fresh generation with image_choice='none'/'ai'. A future
        # iteration can re-attach the original uploads if we persist
        # them on the websites row.
        uploaded_images=[],
        # Senior Designer mode: an optional design direction + freedom mode
        # for this regeneration ("buat lagi gelap, aksen emas"). Not
        # persisted — it applies to this run only.
        design_brief=request.design_brief,
        design_freedom=request.design_freedom,
    )

    background_tasks.add_task(
        generate_website_content,
        website_id,
        ai_request,
        user_id,
        free_regen_report_id,
    )

    logger.info(
        f"[REGENERATE] Started regeneration #{prev_count + 1} for website {website_id} "
        f"by user {user_id}"
        + (f" (free make-good, report={free_regen_report_id})" if free_regen_report_id else "")
    )

    subdomain = website.get("subdomain")
    full_url = site_url(subdomain, website.get("site_domain")) if subdomain else None
    return WebsiteResponse(
        id=website_id,
        user_id=user_id,
        business_name=website.get("business_name"),
        subdomain=subdomain,
        full_url=full_url,
        status=WebsiteStatus.GENERATING,
        created_at=datetime.fromisoformat(website["created_at"])
        if website.get("created_at")
        else datetime.utcnow(),
        updated_at=datetime.utcnow(),
        published_at=datetime.fromisoformat(website["published_at"])
        if website.get("published_at")
        else None,
        html_content=None,
        preview_url=website.get("preview_url"),
    )


@router.post("/{website_id}/publish", response_model=PublishResponse)
async def publish_website(
    website_id: str,
    http_request: Request,
    current_user: dict = Depends(require_verified_email)
):
    """
    Publish website to subdomain.

    Requires a verified email (require_verified_email) — publishing is gated
    behind email verification.
    """
    try:
        website = await supabase_service.get_website(website_id)

        if not website:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        # Check ownership
        if website["user_id"] != current_user.get("sub"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to publish this website"
            )

        # Free-tier gate: subdomain publish requires can_publish_subdomain feature.
        from app.services.plan_features import can_publish_subdomain
        if not await can_publish_subdomain(current_user.get("sub")):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": "subscription_required",
                    "message": "Pelan percuma tidak boleh terbit ke subdomain. Upgrade ke Starter (RM5/bulan) untuk meneruskan.",
                    "required_plan": "starter",
                    "upgrade_url": "/dashboard/billing",
                },
            )
        from app.services.publish_trial import start_publish_trial_clock
        await start_publish_trial_clock(current_user.get("sub"))

        # Check if website is ready to publish
        if website["status"] != WebsiteStatus.DRAFT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Website is not ready to publish"
            )

        if not website.get("html_content"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Website has no content to publish"
            )

        # HTML structural-integrity gate (Item 5 / Option B). Refuses to
        # publish HTML with unclosed mid-body tags or missing </html>.
        # Override with ?force=true (audit-logged).
        from app.utils.html_balance import is_html_balanced
        from app.utils.html_balance import has_renderable_body
        if not has_renderable_body(website["html_content"]):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "error": "page_empty",
                    "message": "Laman web ini kosong dan tidak boleh diterbitkan. Sila jana semula laman web anda.",
                },
            )
        is_balanced, unbalanced = is_html_balanced(website["html_content"])
        force = (http_request.query_params.get("force") or "").lower() in ("1", "true", "yes")
        if not is_balanced:
            subdomain = website.get("subdomain", "?")
            user_sub = current_user.get("sub")
            if force:
                logger.warning(
                    f"⚠️ PUBLISH OVERRIDE (?force=true) website_id={website_id} "
                    f"subdomain={subdomain} user_id={user_sub} unbalanced_tags={unbalanced} — proceeding anyway"
                )
            else:
                logger.error(
                    f"🛑 PUBLISH BLOCKED website_id={website_id} subdomain={subdomain} "
                    f"user_id={user_sub} unbalanced_tags={unbalanced}"
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "error": "html_structure_invalid",
                        "message": "Laman web ini ada masalah struktur HTML dan tidak boleh diterbitkan. Sila jana semula laman web anda.",
                        "message_en": "This website has invalid HTML structure and cannot be published. Please regenerate the website.",
                    }
                )

        # Publish to Supabase Storage
        try:
            public_url = await storage_service.publish_website(
                subdomain=website["subdomain"],
                html_content=website["html_content"],
                website_id=website_id,
                user_id=current_user.get("sub")
            )
        except Exception as storage_error:
            logger.error(f"Storage upload failed for {website_id}: {storage_error}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to upload website to storage"
            )

        # Update website status in database
        published_at = datetime.utcnow()
        try:
            update_success = await supabase_service.update_website(website_id, {
                "status": WebsiteStatus.PUBLISHED,
                "published_at": published_at.isoformat(),
                "public_url": public_url,
                "updated_at": published_at.isoformat()
            })

            if not update_success:
                raise Exception("Database update returned failure")

        except Exception as db_error:
            # ROLLBACK: If database update fails, try to delete from storage
            logger.error(f"Database update failed for {website_id}: {db_error}")
            logger.warning(f"Attempting storage rollback for {website_id}...")
            try:
                await storage_service.delete_website(
                    user_id=current_user.get("sub"),
                    subdomain=website["subdomain"]
                )
                logger.info(f"Storage rollback successful for {website_id}")
            except Exception as rollback_error:
                logger.error(f"Storage rollback failed for {website_id}: {rollback_error}")
                # Note: This leaves orphaned storage, but sync script can clean up

            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to update website status after publishing"
            )

        logger.info(f"Website published: {website_id} -> {public_url}")

        full_url = site_url(website["subdomain"], website.get("site_domain"))

        return PublishResponse(
            success=True,
            url=full_url,
            message="Website published successfully",
            published_at=published_at
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error publishing website: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to publish website"
        )


@router.post("/{website_id}/fix-widget")
async def fix_website_widget(
    website_id: str,
    current_user: dict = Depends(get_current_user)
):
    """
    Fix existing website HTML to add data-website-id to delivery widget script tag
    This is a maintenance endpoint to update websites created before the fix
    """
    try:
        import re

        # SECURITY: Extract user_id from authenticated token
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=401, detail="User ID not found in token")

        logger.info(f"User {user_id} fixing widget for website: {website_id}")

        # Get website
        website = await supabase_service.get_website(website_id)

        if not website:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        # SECURITY: Verify user owns this website
        if website.get('user_id') != user_id:
            logger.warning(f"User {user_id} attempted to modify unauthorized website: {website_id}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You don't own this website"
            )

        html_content = website.get('html_content', '')

        if not html_content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Website has no HTML content"
            )

        logger.info(f"Original HTML length: {len(html_content)}")

        # Check if already has data-website-id
        if 'data-website-id' in html_content:
            logger.info("Already has data-website-id")
            return {
                "success": True,
                "message": "Website already has data-website-id",
                "website_id": website_id,
                "subdomain": website.get('subdomain'),
                "changed": False
            }

        # Pattern to match old script tag (with or without init script)
        old_pattern = r'<script\s+src="[^"]*delivery-widget\.js"[^>]*>\s*</script>\s*(?:<script>.*?BinaAppDelivery\.init\(.*?\).*?</script>)?'

        # Check if pattern exists
        if not re.search(old_pattern, html_content, re.DOTALL):
            logger.warning("No delivery widget script tag found")
            return {
                "success": False,
                "message": "No delivery widget script tag found in HTML",
                "website_id": website_id,
                "subdomain": website.get('subdomain'),
                "changed": False
            }

        # New script tag with data-website-id. Colour from the site's own
        # palette, neutral dark fallback — never the legacy template orange.
        from app.services.templates import resolve_widget_primary_color
        repair_primary = resolve_widget_primary_color(html_content)
        new_script = f'''<script
  src="https://binaapp-backend.onrender.com/widgets/delivery-widget.js"
  data-website-id="{website_id}"
  data-api-url="https://binaapp-backend.onrender.com"
  data-primary-color="{repair_primary}"
  data-language="ms"
></script>
<div id="binaapp-widget"></div>'''

        # Replace old script with new script
        new_html = re.sub(old_pattern, new_script, html_content, flags=re.DOTALL)

        if new_html == html_content:
            logger.warning("Pattern didn't match, trying simpler pattern")
            # Try simpler pattern
            simple_pattern = r'<script\s+src="[^"]*delivery-widget\.js"[^>]*>\s*</script>'
            new_html = re.sub(simple_pattern, new_script, html_content)

        if new_html == html_content:
            return {
                "success": False,
                "message": "Could not find or replace script tag",
                "website_id": website_id,
                "subdomain": website.get('subdomain'),
                "changed": False
            }

        logger.info(f"New HTML length: {len(new_html)}")
        logger.info("Updating database...")

        # Update website
        await supabase_service.update_website(website_id, {
            "html_content": new_html,
            "updated_at": datetime.utcnow().isoformat()
        })

        logger.info(f"✅ Successfully fixed website: {website['subdomain']}")

        return {
            "success": True,
            "message": "Website HTML updated successfully",
            "website_id": website_id,
            "subdomain": website.get('subdomain'),
            "changed": True,
            "url": site_url(website.get("subdomain"), website.get("site_domain"))
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fixing website widget: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fix website: {str(e)}"
        )


@router.post("/fix-all-widgets", dependencies=[Depends(require_admin)])
async def fix_all_website_widgets():
    """
    Fix ALL websites to add data-website-id to delivery widget script tags
    This is a maintenance endpoint to batch update all websites
    """
    try:
        logger.info("Fixing widgets for all websites...")

        # Get all websites
        websites = await supabase_service.supabase.table('websites')\
            .select('id, subdomain, html_content')\
            .execute()

        if not websites.data:
            return {
                "success": True,
                "message": "No websites found",
                "fixed": 0,
                "skipped": 0,
                "failed": 0
            }

        results = {
            "fixed": [],
            "skipped": [],
            "failed": []
        }

        for website in websites.data:
            website_id = website['id']
            subdomain = website.get('subdomain', 'unknown')

            try:
                # Call the fix endpoint for each website
                result = await fix_website_widget(website_id)

                if result['changed']:
                    results['fixed'].append(subdomain)
                else:
                    results['skipped'].append(subdomain)

            except Exception as e:
                logger.error(f"Failed to fix {subdomain}: {e}")
                results['failed'].append(subdomain)

        logger.info(f"✅ Batch fix complete: {len(results['fixed'])} fixed, {len(results['skipped'])} skipped, {len(results['failed'])} failed")

        return {
            "success": True,
            "message": "Batch fix completed",
            "fixed": len(results['fixed']),
            "skipped": len(results['skipped']),
            "failed": len(results['failed']),
            "details": results
        }

    except Exception as e:
        logger.error(f"Error in batch fix: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Batch fix failed: {str(e)}"
        )


@router.get("/{website_id}/health", dependencies=[Depends(require_admin)])
async def check_website_health(website_id: str):
    """
    Check if website has all required components including delivery widget
    This is a diagnostic endpoint to verify website health
    """
    try:
        logger.info(f"Health check for website: {website_id}")

        # Get website HTML
        website = await supabase_service.get_website(website_id)

        if not website:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        html = website.get('html_content', '')

        # Check for required components
        checks = {
            'has_html_content': len(html) > 100,
            'has_delivery_button': 'binaapp.my/delivery' in html or 'delivery-widget.js' in html,
            'has_website_id_in_delivery': f'/delivery/{website_id}' in html or f'data-website-id="{website_id}"' in html,
            'has_body_tag': '</body>' in html,
            'has_head_tag': '</head>' in html,
        }

        all_passed = all(checks.values())

        return {
            "website_id": website_id,
            "subdomain": website.get('subdomain'),
            "healthy": all_passed,
            "checks": checks,
            "issues": [k for k, v in checks.items() if not v],
            "html_length": len(html)
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error checking website health: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Health check failed: {str(e)}"
        )


@router.post("/{website_id}/repair-delivery", dependencies=[Depends(require_admin)])
async def repair_website_delivery(website_id: str):
    """
    COMPREHENSIVE REPAIR: Add delivery button if COMPLETELY MISSING
    This fixes websites that never had the delivery widget injected
    """
    try:
        from app.services.business_types import detect_business_type, get_delivery_button_label

        logger.info(f"🔧 Repairing delivery widget for website: {website_id}")

        # Get website
        website = await supabase_service.get_website(website_id)

        if not website:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        html_content = website.get('html_content', '')
        business_name = website.get('business_name', '')
        subdomain = website.get('subdomain', '')

        if not html_content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Website has no HTML content"
            )

        # Check if delivery button already exists
        if 'binaapp.my/delivery' in html_content or 'delivery-widget.js' in html_content:
            # Check if it has the correct website_id
            if f'/delivery/{website_id}' in html_content:
                logger.info(f"✅ Website {subdomain} already has correct delivery button")
                return {
                    "success": True,
                    "message": "Website already has delivery button with correct ID",
                    "website_id": website_id,
                    "subdomain": subdomain,
                    "changed": False
                }

        logger.info("❌ Delivery button missing or has wrong ID - INJECTING...")

        # Detect business type and get appropriate button label
        business_type = detect_business_type(business_name)
        button_label = get_delivery_button_label(business_type, "ms")

        # Delivery button HTML
        delivery_button = f'''
<!-- BinaApp Delivery Button - CRITICAL: DO NOT REMOVE! -->
<a href="https://binaapp.my/delivery/{website_id}"
   target="_blank"
   id="binaapp-delivery-btn"
   style="position:fixed;bottom:24px;left:24px;background:linear-gradient(135deg,#f97316,#ea580c);color:white;padding:16px 24px;border-radius:50px;font-weight:600;z-index:9999;text-decoration:none;box-shadow:0 4px 20px rgba(234,88,12,0.4);font-family:sans-serif;display:flex;align-items:center;gap:8px;transition:transform 0.2s,box-shadow 0.2s;"
   onmouseover="this.style.transform='translateY(-2px)';this.style.boxShadow='0 6px 25px rgba(234,88,12,0.5)';"
   onmouseout="this.style.transform='translateY(0)';this.style.boxShadow='0 4px 20px rgba(234,88,12,0.4)';">
    🛵 {button_label}
</a>
'''

        # Inject before </body>
        if "</body>" in html_content:
            new_html = insert_before_body(html_content, delivery_button)
        else:
            new_html = html_content + delivery_button

        # Update database
        await supabase_service.update_website(website_id, {
            "html_content": new_html,
            "updated_at": datetime.utcnow().isoformat()
        })

        logger.info(f"✅ Successfully repaired website: {subdomain}")

        return {
            "success": True,
            "message": "Delivery button added successfully",
            "website_id": website_id,
            "subdomain": subdomain,
            "changed": True,
            "url": f"https://{subdomain}.binaapp.my"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error repairing website: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to repair website: {str(e)}"
        )


@router.post("/repair-all-delivery", dependencies=[Depends(require_admin)])
async def repair_all_websites_delivery():
    """
    BATCH REPAIR: Add delivery button to ALL websites that are missing it
    This is a one-time fix for all existing websites
    """
    try:
        from app.services.business_types import detect_business_type, get_delivery_button_label

        logger.info("🔧 Starting batch repair for ALL websites...")

        # Get all websites
        websites = await supabase_service.supabase.table('websites')\
            .select('id, subdomain, business_name, html_content')\
            .execute()

        if not websites.data:
            return {
                "success": True,
                "message": "No websites found",
                "fixed": 0,
                "skipped": 0,
                "failed": 0
            }

        results = {
            "fixed": [],
            "skipped": [],
            "failed": []
        }

        for website in websites.data:
            website_id = website['id']
            subdomain = website.get('subdomain', 'unknown')
            business_name = website.get('business_name', '')
            html_content = website.get('html_content', '')

            try:
                if not html_content:
                    results['failed'].append(f"{subdomain}: No HTML content")
                    continue

                # Check if delivery button already exists with correct ID
                if f'/delivery/{website_id}' in html_content:
                    results['skipped'].append(subdomain)
                    logger.info(f"✅ {subdomain}: Already has correct delivery button")
                    continue

                logger.info(f"❌ {subdomain}: Missing delivery button - FIXING...")

                # Detect business type and get button label
                business_type = detect_business_type(business_name)
                button_label = get_delivery_button_label(business_type, "ms")

                # Delivery button HTML
                delivery_button = f'''
<!-- BinaApp Delivery Button - CRITICAL: DO NOT REMOVE! -->
<a href="https://binaapp.my/delivery/{website_id}"
   target="_blank"
   id="binaapp-delivery-btn"
   style="position:fixed;bottom:24px;left:24px;background:linear-gradient(135deg,#f97316,#ea580c);color:white;padding:16px 24px;border-radius:50px;font-weight:600;z-index:9999;text-decoration:none;box-shadow:0 4px 20px rgba(234,88,12,0.4);font-family:sans-serif;display:flex;align-items:center;gap:8px;transition:transform 0.2s,box-shadow 0.2s;"
   onmouseover="this.style.transform='translateY(-2px)';this.style.boxShadow='0 6px 25px rgba(234,88,12,0.5)';"
   onmouseout="this.style.transform='translateY(0)';this.style.boxShadow='0 4px 20px rgba(234,88,12,0.4)';">
    🛵 {button_label}
</a>
'''

                # Inject before </body>
                if "</body>" in html_content:
                    new_html = insert_before_body(html_content, delivery_button)
                else:
                    new_html = html_content + delivery_button

                # Update database
                await supabase_service.update_website(website_id, {
                    "html_content": new_html,
                    "updated_at": datetime.utcnow().isoformat()
                })

                results['fixed'].append(subdomain)
                logger.info(f"✅ {subdomain}: FIXED!")

            except Exception as e:
                logger.error(f"Failed to fix {subdomain}: {e}")
                results['failed'].append(f"{subdomain}: {str(e)}")

        logger.info(f"✅ Batch repair complete: {len(results['fixed'])} fixed, {len(results['skipped'])} skipped, {len(results['failed'])} failed")

        return {
            "success": True,
            "message": "Batch repair completed",
            "fixed": len(results['fixed']),
            "skipped": len(results['skipped']),
            "failed": len(results['failed']),
            "details": results
        }

    except Exception as e:
        logger.error(f"Error in batch repair: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Batch repair failed: {str(e)}"
        )


@router.get("/by-domain/{domain}")
async def get_website_by_domain(domain: str):
    """
    Get website by domain name (subdomain or custom domain)
    This endpoint is public to allow widget initialization
    """
    try:
        # Remove port if present
        domain = domain.split(':')[0].strip().lower()

        # Remove .binaapp.my suffix if present
        domain = domain.replace('.binaapp.my', '')

        logger.info(f"Looking up website by domain: {domain}")

        supabase = get_supabase_client()
        columns = 'id, name, business_name, subdomain, custom_domain, whatsapp_number, status'

        # Try subdomain first
        result = supabase.table('websites')\
            .select(columns)\
            .eq('subdomain', domain)\
            .limit(1)\
            .execute()

        # If not found, try custom domain
        if not result.data:
            result = supabase.table('websites')\
                .select(columns)\
                .eq('custom_domain', f"{domain}.binaapp.my")\
                .limit(1)\
                .execute()

        # Still not found, try with .binaapp.my appended
        if not result.data:
            result = supabase.table('websites')\
                .select(columns)\
                .eq('subdomain', domain)\
                .or_(f'custom_domain.eq.{domain}')\
                .limit(1)\
                .execute()

        if not result.data:
            logger.warning(f"Website not found for domain: {domain}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Website not found for domain: {domain}"
            )

        website = result.data[0]
        logger.info(f"Found website: {website.get('id')} for domain: {domain}")
        return website

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error finding website by domain {domain}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to lookup website: {str(e)}"
        )


@router.post("/admin/sync-storage-db", dependencies=[Depends(require_admin)])
async def sync_storage_and_database():
    """
    Admin endpoint to sync websites between Storage and Database.

    This identifies orphaned websites (in Storage but not in DB) and creates
    missing database records. This fixes foreign key constraint errors when
    customers try to place orders on websites that exist in storage but
    not in the database.

    Returns:
        Summary of sync operation including orphaned websites found and fixed.
    """
    try:
        logger.info("🔄 Starting Storage-Database sync...")

        # Get Supabase client
        from app.core.supabase import get_supabase_client
        supabase = get_supabase_client()

        # Step 1: Get all websites from database
        db_result = supabase.table("websites").select("id, subdomain").execute()
        db_websites = {w["subdomain"]: w for w in (db_result.data or []) if w.get("subdomain")}
        logger.info(f"Found {len(db_websites)} websites in database")

        # Step 2: Get all folders from storage
        bucket_name = settings.STORAGE_BUCKET_NAME if hasattr(settings, 'STORAGE_BUCKET_NAME') else "websites"

        try:
            storage_list = supabase.storage.from_(bucket_name).list()
            storage_folders = [item["name"] for item in (storage_list or []) if item.get("name") and item.get("id")]
        except Exception as storage_err:
            logger.warning(f"Could not list storage: {storage_err}")
            storage_folders = []

        logger.info(f"Found {len(storage_folders)} folders in storage")

        # Step 3: Find orphaned websites
        orphaned = []
        for folder in storage_folders:
            # Skip if it looks like a UUID (user_id folder)
            if len(folder) == 36 and folder.count("-") == 4:
                continue
            if folder not in db_websites:
                orphaned.append(folder)

        logger.info(f"Found {len(orphaned)} orphaned websites")

        # Step 4: Create missing records
        fixed = []
        failed = []

        for subdomain in orphaned:
            try:
                # Try to get website_id from storage HTML
                website_id = None
                try:
                    public_url = supabase.storage.from_(bucket_name).get_public_url(f"{subdomain}/index.html")
                    import httpx
                    import re
                    async with httpx.AsyncClient() as client:
                        response = await client.get(public_url, timeout=10.0)
                        if response.status_code == 200:
                            html = response.text
                            # Look for data-website-id
                            match = re.search(r'data-website-id=["\']([a-f0-9-]{36})["\']', html, re.IGNORECASE)
                            if match:
                                website_id = match.group(1)
                except Exception as html_err:
                    logger.debug(f"Could not extract website_id from HTML: {html_err}")

                # Generate ID if not found
                if not website_id:
                    website_id = str(uuid.uuid4())

                # Create the record.
                # Creates orphan row (user_id=NULL). Must only be claimable via
                # simple/publish.py with check_limit enforcement
                # (Phase 3 Mini-Goal 1, issue #656).
                website_data = {
                    "id": website_id,
                    "subdomain": subdomain,
                    "business_name": subdomain.replace("-", " ").replace("_", " ").title(),
                    "status": "published",
                    "include_ecommerce": True,
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat()
                }

                supabase.table("websites").insert(website_data).execute()
                fixed.append({"subdomain": subdomain, "id": website_id})
                logger.info(f"✅ Created missing record: {subdomain} -> {website_id}")

            except Exception as create_err:
                failed.append({"subdomain": subdomain, "error": str(create_err)})
                logger.error(f"❌ Failed to create {subdomain}: {create_err}")

        result = {
            "success": True,
            "storage_count": len(storage_folders),
            "database_count": len(db_websites),
            "orphaned_count": len(orphaned),
            "fixed_count": len(fixed),
            "failed_count": len(failed),
            "fixed": fixed,
            "failed": failed
        }

        logger.info(f"✅ Sync complete: {len(fixed)} fixed, {len(failed)} failed")
        return result

    except Exception as e:
        logger.error(f"❌ Sync failed: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Sync failed: {str(e)}"
        )


@router.get("/admin/check-website/{website_id_or_subdomain}", dependencies=[Depends(require_admin)])
async def check_website_status(website_id_or_subdomain: str):
    """
    Check if a website exists in both database and storage.

    This diagnostic endpoint helps identify mismatches between
    storage and database records.

    Args:
        website_id_or_subdomain: Either a UUID or subdomain to check
    """
    try:
        import re
        from app.core.supabase import get_supabase_client
        supabase = get_supabase_client()

        uuid_pattern = re.compile(
            r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
            re.IGNORECASE
        )

        # Determine if input is UUID or subdomain
        is_uuid = uuid_pattern.match(website_id_or_subdomain)

        result = {
            "input": website_id_or_subdomain,
            "is_uuid": is_uuid is not None,
            "database_record": None,
            "storage_exists": False,
            "issues": []
        }

        # Check database
        if is_uuid:
            db_result = supabase.table("websites")\
                .select("id, subdomain, business_name, status, user_id")\
                .eq("id", website_id_or_subdomain)\
                .execute()
        else:
            db_result = supabase.table("websites")\
                .select("id, subdomain, business_name, status, user_id")\
                .eq("subdomain", website_id_or_subdomain)\
                .execute()

        if db_result.data:
            result["database_record"] = db_result.data[0]
            subdomain = db_result.data[0].get("subdomain")
        else:
            result["issues"].append("NOT_IN_DATABASE")
            subdomain = website_id_or_subdomain if not is_uuid else None

        # Check storage (if we have a subdomain)
        if subdomain:
            bucket_name = settings.STORAGE_BUCKET_NAME if hasattr(settings, 'STORAGE_BUCKET_NAME') else "websites"
            try:
                storage_list = supabase.storage.from_(bucket_name).list(subdomain)
                if storage_list and len(storage_list) > 0:
                    result["storage_exists"] = True
                    result["storage_files"] = [f["name"] for f in storage_list[:10]]
            except Exception as storage_err:
                logger.debug(f"Storage check error: {storage_err}")

        # Analyze issues
        if result["database_record"] and not result["storage_exists"]:
            result["issues"].append("IN_DATABASE_BUT_NOT_STORAGE")
        elif result["storage_exists"] and not result["database_record"]:
            result["issues"].append("IN_STORAGE_BUT_NOT_DATABASE")

        result["healthy"] = len(result["issues"]) == 0

        return result

    except Exception as e:
        logger.error(f"Check website error: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Check failed: {str(e)}"
        )


@router.get("/admin/orphan-check", dependencies=[Depends(require_admin)])
async def check_orphaned_websites():
    """
    Detect websites in storage that don't exist in database (orphans).
    Also detects auth users without profiles (broken foreign key).

    This is a diagnostic endpoint to identify data integrity issues.
    Run this periodically or after deployments to catch orphans early.
    """
    try:
        logger.info("[ORPHAN CHECK] Starting comprehensive orphan detection...")

        from app.core.supabase import get_supabase_client
        supabase = get_supabase_client()

        # === STEP 1: Check for orphaned websites (in storage but not DB) ===
        logger.info("[ORPHAN CHECK] Step 1: Checking for orphaned websites...")

        # Get all websites from database
        db_result = supabase.table("websites").select("id, subdomain, user_id").execute()
        db_websites = {w["subdomain"]: w for w in (db_result.data or []) if w.get("subdomain")}
        db_subdomains = set(db_websites.keys())
        logger.info(f"[ORPHAN CHECK] Found {len(db_subdomains)} websites in database")

        # Get all folders from storage
        bucket_name = settings.STORAGE_BUCKET_NAME if hasattr(settings, 'STORAGE_BUCKET_NAME') else "websites"
        storage_subdomains = set()

        try:
            storage_list = supabase.storage.from_(bucket_name).list()
            for item in (storage_list or []):
                name = item.get("name", "")
                # Skip UUID-like folders (user_id paths) and placeholders
                if name and not (len(name) == 36 and name.count("-") == 4) and name != ".emptyFolderPlaceholder":
                    storage_subdomains.add(name)
            logger.info(f"[ORPHAN CHECK] Found {len(storage_subdomains)} folders in storage")
        except Exception as storage_err:
            logger.warning(f"[ORPHAN CHECK] Could not list storage: {storage_err}")

        # Find orphaned websites (in storage but NOT in database)
        orphaned_websites = list(storage_subdomains - db_subdomains)
        logger.info(f"[ORPHAN CHECK] Found {len(orphaned_websites)} orphaned websites")

        # === STEP 2: Check for missing profiles (auth users without profiles) ===
        logger.info("[ORPHAN CHECK] Step 2: Checking for missing profiles...")

        # Get all auth users
        auth_users = await supabase_service.list_auth_users()
        auth_user_ids = {u.get("id") for u in auth_users if u.get("id")}
        logger.info(f"[ORPHAN CHECK] Found {len(auth_user_ids)} auth users")

        # Get all profiles
        profiles = await supabase_service.list_all_profiles()
        profile_ids = {p.get("id") for p in profiles if p.get("id")}
        logger.info(f"[ORPHAN CHECK] Found {len(profile_ids)} profiles")

        # Find users without profiles
        missing_profiles = list(auth_user_ids - profile_ids)
        logger.info(f"[ORPHAN CHECK] Found {len(missing_profiles)} users without profiles")

        # === STEP 3: Check for websites with invalid user_id (FK violation risk) ===
        logger.info("[ORPHAN CHECK] Step 3: Checking for websites with invalid user references...")

        websites_with_invalid_user = []
        for subdomain, website in db_websites.items():
            user_id = website.get("user_id")
            if user_id and user_id not in profile_ids:
                websites_with_invalid_user.append({
                    "subdomain": subdomain,
                    "website_id": website.get("id"),
                    "user_id": user_id
                })

        logger.info(f"[ORPHAN CHECK] Found {len(websites_with_invalid_user)} websites with invalid user references")

        result = {
            "success": True,
            "timestamp": datetime.utcnow().isoformat(),
            "summary": {
                "total_websites_in_db": len(db_subdomains),
                "total_websites_in_storage": len(storage_subdomains),
                "total_auth_users": len(auth_user_ids),
                "total_profiles": len(profile_ids),
            },
            "issues": {
                "orphaned_websites_count": len(orphaned_websites),
                "orphaned_websites": orphaned_websites[:50],  # Limit to 50 for response size
                "missing_profiles_count": len(missing_profiles),
                "missing_profiles": missing_profiles[:50],
                "websites_with_invalid_user_count": len(websites_with_invalid_user),
                "websites_with_invalid_user": websites_with_invalid_user[:50],
            },
            "is_healthy": (
                len(orphaned_websites) == 0 and
                len(missing_profiles) == 0 and
                len(websites_with_invalid_user) == 0
            )
        }

        logger.info(f"[ORPHAN CHECK] ✅ Complete. Healthy: {result['is_healthy']}")
        return result

    except Exception as e:
        logger.error(f"[ORPHAN CHECK] ❌ Error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Orphan check failed: {str(e)}"
        )


@router.post("/admin/fix-orphans", dependencies=[Depends(require_admin)])
async def fix_orphaned_data():
    """
    Automatically fix orphaned data:
    1. Create missing profiles for auth users
    2. Create DB records for orphaned storage websites

    This is a repair endpoint - use with caution.
    """
    try:
        logger.info("[FIX ORPHANS] Starting automatic repair...")

        results = {
            "profiles_created": [],
            "profiles_failed": [],
            "websites_created": [],
            "websites_failed": []
        }

        # === STEP 1: Fix missing profiles ===
        logger.info("[FIX ORPHANS] Step 1: Creating missing profiles...")

        auth_users = await supabase_service.list_auth_users()
        profiles = await supabase_service.list_all_profiles()
        profile_ids = {p.get("id") for p in profiles}

        for user in auth_users:
            user_id = user.get("id")
            if user_id and user_id not in profile_ids:
                email = user.get("email", "")
                success = await supabase_service.ensure_profile_exists(user_id, email)
                if success:
                    results["profiles_created"].append(user_id)
                    logger.info(f"[FIX ORPHANS] ✅ Created profile for: {user_id}")
                else:
                    results["profiles_failed"].append(user_id)
                    logger.error(f"[FIX ORPHANS] ❌ Failed to create profile for: {user_id}")

        # === STEP 2: Fix orphaned websites ===
        logger.info("[FIX ORPHANS] Step 2: Creating DB records for orphaned websites...")

        from app.core.supabase import get_supabase_client
        supabase = get_supabase_client()

        # Get current state
        db_result = supabase.table("websites").select("subdomain").execute()
        db_subdomains = {w["subdomain"] for w in (db_result.data or []) if w.get("subdomain")}

        bucket_name = settings.STORAGE_BUCKET_NAME if hasattr(settings, 'STORAGE_BUCKET_NAME') else "websites"

        try:
            storage_list = supabase.storage.from_(bucket_name).list()
            for item in (storage_list or []):
                name = item.get("name", "")
                # Skip UUID-like folders and placeholders
                if name and not (len(name) == 36 and name.count("-") == 4) and name != ".emptyFolderPlaceholder":
                    if name not in db_subdomains:
                        # This is an orphaned website - create DB record.
                        # Creates orphan row (user_id=NULL). Must only be claimable via
                        # simple/publish.py with check_limit enforcement
                        # (Phase 3 Mini-Goal 1, issue #656).
                        website_id = str(uuid.uuid4())
                        website_data = {
                            "id": website_id,
                            "subdomain": name,
                            "business_name": name.replace("-", " ").replace("_", " ").title(),
                            "status": "published",
                            "include_ecommerce": True,
                            "created_at": datetime.utcnow().isoformat(),
                            "updated_at": datetime.utcnow().isoformat()
                            # Note: user_id is NULL - needs manual claim
                        }

                        try:
                            supabase.table("websites").insert(website_data).execute()
                            results["websites_created"].append({"subdomain": name, "id": website_id})
                            logger.info(f"[FIX ORPHANS] ✅ Created website record: {name} -> {website_id}")
                        except Exception as insert_err:
                            results["websites_failed"].append({"subdomain": name, "error": str(insert_err)})
                            logger.error(f"[FIX ORPHANS] ❌ Failed to create website: {name}: {insert_err}")
        except Exception as storage_err:
            logger.error(f"[FIX ORPHANS] ❌ Storage listing failed: {storage_err}")

        result = {
            "success": True,
            "profiles_created": len(results["profiles_created"]),
            "profiles_failed": len(results["profiles_failed"]),
            "websites_created": len(results["websites_created"]),
            "websites_failed": len(results["websites_failed"]),
            "details": results
        }

        logger.info(f"[FIX ORPHANS] ✅ Complete. Profiles: {result['profiles_created']} created, {result['profiles_failed']} failed. Websites: {result['websites_created']} created, {result['websites_failed']} failed.")
        return result

    except Exception as e:
        logger.error(f"[FIX ORPHANS] ❌ Error: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Fix orphans failed: {str(e)}"
        )


@router.get("/health/data-integrity", dependencies=[Depends(require_admin)])
async def check_data_integrity():
    """
    Health check endpoint for data integrity monitoring.
    Returns healthy/degraded status based on orphan detection.

    Use this endpoint for production monitoring dashboards.
    """
    try:
        # Run orphan check
        orphan_result = await check_orphaned_websites()

        is_healthy = orphan_result.get("is_healthy", False)

        return {
            "status": "healthy" if is_healthy else "degraded",
            "timestamp": datetime.utcnow().isoformat(),
            "orphaned_websites": orphan_result["issues"]["orphaned_websites_count"],
            "missing_profiles": orphan_result["issues"]["missing_profiles_count"],
            "invalid_user_refs": orphan_result["issues"]["websites_with_invalid_user_count"],
            "details": orphan_result["summary"] if not is_healthy else None,
            "recommendation": None if is_healthy else "Run POST /api/v1/websites/admin/fix-orphans to repair"
        }

    except Exception as e:
        logger.error(f"[HEALTH CHECK] ❌ Error: {e}")
        return {
            "status": "error",
            "timestamp": datetime.utcnow().isoformat(),
            "error": str(e)
        }


@router.put("/{website_id}")
async def update_website(
    website_id: str,
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Update a website's HTML content
    """
    try:
        body = await request.json()
        html_content = body.get("html_content")
        if not html_content:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="html_content is required"
            )

        # A cut-off or empty page must never replace a working one: this save
        # goes straight to the live site (kedaifarzana, 2026-12-25).
        from app.services.page_edit import page_problem
        problem = page_problem(html_content)
        if problem:
            logger.error(
                f"🛑 Editor save refused for {website_id}: {problem} ({len(html_content)} chars)"
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "error": "page_incomplete",
                    "message": (
                        "Halaman ini tidak lengkap, jadi ia tidak disimpan. "
                        "Pulihkan versi terdahulu di Sejarah Versi."
                    ),
                },
            )

        # Learning loop (§9): an editor save means the merchant kept the
        # page but changed it — recorded as "edited" (never blocks the save).
        try:
            from app.services.design_plan_store import mark_outcome as _mark_plan_outcome
            await _mark_plan_outcome(website_id, "edited")
        except Exception:
            pass

        website = await supabase_service.get_website(website_id)

        if not website:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        # Check ownership
        user_id = current_user.get("sub")
        if website["user_id"] != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to update this website"
            )

        # Version history: keep the page as it was before this save
        # overwrites it. Never raises, never blocks the save.
        from app.services import website_versions as _versions
        await _versions.snapshot(website_id, website.get("html_content"), "manual_save", user_id)

        # Update website in database
        update_data = {
            "html_content": html_content,
            "updated_at": datetime.utcnow().isoformat()
        }

        # Checked, because the next step publishes to storage and the caller is
        # told the save worked: a rejected PATCH used to pass silently and the
        # editor reported a save that never happened.
        if not await supabase_service.update_website(website_id, update_data):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Gagal menyimpan perubahan. Sila cuba lagi.",
            )

        # If published, also update storage
        if website.get("status") == "published" and website.get("subdomain"):
            try:
                await storage_service.publish_website(
                    subdomain=website["subdomain"],
                    html_content=html_content,
                    website_id=website_id,
                    user_id=user_id
                )
                logger.info(f"✅ Updated storage for published website: {website['subdomain']}")
            except Exception as storage_err:
                logger.warning(f"⚠️ Storage update failed (DB updated OK): {storage_err}")

        logger.info(f"✅ Website updated: {website_id}")

        # The merchant's own edit: measured in the background, never
        # changed, the operator told when it is broken.
        try:
            from app.services.visual_gate import watch_in_background
            watch_in_background(
                html_content, path="editor_save", website_id=str(website_id), user_id=str(user_id or ""),
                business_name=str(website.get("business_name") or website.get("name") or ""),
            )
        except Exception as _watch_err:
            logger.warning(f"👁️ gate watch not started: {_watch_err}")

        return {
            "success": True,
            "message": "Website updated successfully",
            "website_id": website_id
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating website {website_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update website: {str(e)}"
        )


def _normalize_wa_digits(raw: str) -> str:
    """Normalise a WhatsApp number to the digits-only wa.me form.

    Mirrors the generation-time normalisation in ai_service.build_prompt so the
    deep-links this endpoint writes match what a fresh build would produce.
    """
    digits = re.sub(r"\D", "", str(raw or ""))
    if digits.startswith("0"):
        digits = "6" + digits
    elif digits.startswith("1"):
        digits = "60" + digits
    return digits


def _page_whatsapp_digits(html: str) -> str:
    """The number the page's WhatsApp links point at now: the one most of
    them use. Almost no row has its number in the `whatsapp_number` column
    (179 of 181 published sites had none), so the page itself is the only
    place the old number can be read from."""
    found = [
        _normalize_wa_digits(d)
        for d in re.findall(r'(?:wa\.me/|[?&]phone=)\+?(\d{9,15})', html or "")
    ]
    if not found:
        return ""
    return max(set(found), key=found.count)


# What a page puts between the digits of a number it shows: "017-611 9872".
_PHONE_SEP = r"[ \-.\u00a0]?"


def _swap_shown_number(html: str, old_digits: str, new_digits: str) -> str:
    """Replace the old Malaysian number wherever the page shows or dials it,
    in whatever form: "017-611 9872", "0176119872", "+60 17-611 9872",
    tel:+60176119872. Only this one number is matched, digit for digit, so a
    landline the merchant also gave is left alone."""
    from app.services.contact_links import display_phone

    national = old_digits[2:]
    if not (old_digits.startswith("60") and new_digits.startswith("60") and len(national) >= 8):
        return html
    pattern = re.compile(
        r"(?<![\d/=])(\+?60|0)" + _PHONE_SEP + _PHONE_SEP.join(re.escape(c) for c in national) + r"(?!\d)"
    )

    def swap(m: "re.Match") -> str:
        text = m.group(0)
        if text.startswith("+"):
            return "+" + new_digits
        if text.startswith("6"):
            return new_digits
        if re.search(r"\D", text):
            return display_phone(new_digits)
        return "0" + new_digits[2:]

    return pattern.sub(swap, html)


def _apply_whatsapp_number(html: str, new_digits: str, old_digits: str = "") -> str:
    """Point every WhatsApp deep-link in `html` at `new_digits`, and change
    the number the page shows and dials with it.

    Pure, targeted string transform — NO AI, NO network. Rewrites wa.me and
    api.whatsapp.com deep-links (preserving any ?text= suffix), then swaps
    the old number wherever else it stands (display text, tel: links, the
    search-engine data). The old number is the stored one and, because that
    column is nearly always empty, the one the page's own links used.
    """
    if not html:
        return html
    olds = {d for d in (old_digits, _page_whatsapp_digits(html)) if d and d != new_digits}
    # wa.me/<digits> (optionally with a leading + / country prefix). \d+ stops at
    # the '?' so a "?text=..." prefill suffix is preserved.
    html = re.sub(r'(wa\.me/)\+?\d+', lambda m: m.group(1) + new_digits, html)
    # api.whatsapp.com/send?phone=<digits>  and  ...&phone=<digits>
    html = re.sub(r'([?&]phone=)\+?\d+', lambda m: m.group(1) + new_digits, html)
    for old in sorted(olds):
        # Long enough that a substring collision is implausible.
        if len(old) < 7:
            continue
        # The whole number, never digits inside a longer one (an image version).
        html = re.sub(r"(?<!\d)" + re.escape(old) + r"(?!\d)", new_digits, html)
        html = _swap_shown_number(html, old, new_digits)
    return html


async def _fetch_serving_snapshot(subdomain: str) -> Optional[str]:
    """Fetch the live storage snapshot the subdomain middleware actually serves.

    Reads `{subdomain}/index.html` straight from Supabase Storage (cache-busted
    so we never read a stale edge copy). Returns None if unavailable.

    WHY this exists: the subdomain serve path serves the STORAGE snapshot, not
    `websites.html_content`. Those two can silently diverge (the DB blob may be
    stale or truncated — see the mimba contact-edit regression). This snapshot is
    the content a visitor actually sees, and therefore the correct base for an
    in-place WhatsApp-number edit.

    The implementation lives in services/serving_snapshot.py so every
    credit-free edit path reads the live page identically; this wrapper is kept
    so the behaviour (and the name tests patch) stays put.
    """
    from app.services.serving_snapshot import fetch_published_snapshot

    return await fetch_published_snapshot(subdomain, cache_bust="contact-edit")


@router.patch("/{website_id}/contact")
async def update_website_contact(
    website_id: str,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """
    Credit-FREE update of a website's contact fields (currently the WhatsApp
    number).

    This is deliberately NOT the regenerate path: changing a contact field must
    never call the AI or consume a `generate_ai_hero` credit. It (1) writes the
    new whatsapp_number to the DB row, (2) rewrites the wa.me / WhatsApp
    deep-links (and the old number where it appears verbatim) inside the stored
    html_content, and (3) republishes the updated HTML to storage — the same
    credit-free persistence path used by PUT /{website_id}.

    NOTE (protected zone): this endpoint intentionally does NOT touch
    check_limit, subscription_service, the generate_ai_hero counter, or any
    credit/billing/gate logic. It only ADDS a credit-free update path.
    """
    try:
        body = await request.json()
        new_whatsapp = (body.get("whatsapp_number") or "").strip()
        if not new_whatsapp:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="whatsapp_number is required",
            )

        website = await supabase_service.get_website(website_id)
        if not website:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found",
            )

        # Ownership check — same as update_website.
        user_id = current_user.get("sub")
        if website["user_id"] != user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to update this website",
            )

        new_digits = _normalize_wa_digits(new_whatsapp)
        if not new_digits:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="whatsapp_number must contain digits",
            )
        old_digits = _normalize_wa_digits(website.get("whatsapp_number") or "")

        # Always persist the new number to the DB column — cheap, correct, and
        # independent of the HTML/storage rewrite below.
        update_data = {
            "whatsapp_number": new_whatsapp,
            "updated_at": datetime.utcnow().isoformat(),
        }

        # --- Rewrite the live page's WhatsApp links --------------------------
        # REGRESSION FIX (mimba): the subdomain middleware serves the STORAGE
        # snapshot, and the DB `html_content` blob can silently diverge from it
        # (it may be stale or truncated). Blindly rewriting the DB blob and
        # republishing it can therefore (a) fail to change the number visitors
        # actually see and, far worse, (b) overwrite a good live snapshot with a
        # broken/truncated one — which is exactly what wiped mimba's injected
        # widgets (WhatsApp float, Pesan Delivery, BinaChat all vanished). So:
        #   1. rewrite against the LIVE serving snapshot when available;
        #   2. NEVER publish HTML that isn't structurally balanced.
        from app.utils.html_balance import is_html_balanced

        is_published = (
            website.get("status") == "published" and bool(website.get("subdomain"))
        )

        db_html = website.get("html_content") or ""
        serving_html = None
        if is_published:
            serving_html = await _fetch_serving_snapshot(website["subdomain"])

        # Choose the rewrite base: prefer the live snapshot, fall back to the DB
        # blob. Only accept a base that is structurally balanced — a truncated
        # base must never be republished over the live site.
        base_html = None
        base_source = None
        for candidate, source in ((serving_html, "storage"), (db_html, "db")):
            if candidate and is_html_balanced(candidate)[0]:
                base_html = candidate
                base_source = source
                break

        live_site_updated = False
        html_warning = None
        result_html = db_html

        if base_html is not None:
            rewritten = _apply_whatsapp_number(base_html, new_digits, old_digits)
            balanced, unbalanced = is_html_balanced(rewritten)
            if not balanced:
                # A pure link swap should never unbalance HTML — refuse anyway.
                html_warning = "rewrite_produced_unbalanced_html"
                logger.error(
                    f"[contact] refusing to publish unbalanced HTML for "
                    f"{website.get('subdomain')} (tags: {unbalanced})"
                )
            else:
                # Keep the DB blob in sync with what we publish (repairs prior
                # DB↔storage divergence going forward).
                if rewritten != base_html:
                    from app.services import website_versions as _versions
                    await _versions.snapshot(website_id, base_html, "contact", user_id)
                update_data["html_content"] = rewritten
                result_html = rewritten
                if is_published:
                    try:
                        await storage_service.publish_website(
                            subdomain=website["subdomain"],
                            html_content=rewritten,
                            website_id=website_id,
                            user_id=user_id,
                        )
                        live_site_updated = True
                        logger.info(
                            f"✅ Contact update: refreshed storage for "
                            f"{website['subdomain']} (base={base_source})"
                        )
                    except Exception as storage_err:
                        html_warning = "storage_refresh_failed"
                        logger.warning(
                            f"⚠️ Contact update: storage refresh failed "
                            f"(DB updated OK): {storage_err}"
                        )
        else:
            # No safe base to rewrite. Do NOT touch html_content or storage — we
            # must not clobber the live snapshot with a truncated blob. The number
            # is still saved to the account; the live page needs a full
            # regenerate/republish to be edited safely.
            html_warning = "no_balanced_html_base"
            logger.error(
                f"[contact] no balanced HTML base for {website.get('subdomain')} "
                f"— DB number saved, live HTML left untouched to avoid clobbering "
                f"the served snapshot"
            )

        if not await supabase_service.update_website(website_id, update_data):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Gagal menyimpan nombor WhatsApp. Sila cuba lagi.",
            )

        logger.info(
            f"✅ WhatsApp number updated credit-free for website {website_id} "
            f"(live_site_updated={live_site_updated})"
        )

        # Be honest: if the site is published but we could not update the live
        # snapshot, the caller must not be told the live site changed.
        if is_published and not live_site_updated:
            message = (
                "Nombor telah disimpan, tetapi laman web langsung belum dikemas "
                "kini. Sila jana semula laman web anda."
            )
        else:
            message = "WhatsApp number updated"

        response = {
            "success": True,
            "message": message,
            "website_id": website_id,
            "whatsapp_number": new_whatsapp,
            "live_site_updated": live_site_updated,
            "html_content": result_html,
        }
        if html_warning:
            response["warning"] = html_warning
        return response

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating contact for website {website_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update contact: {str(e)}",
        )


@router.delete("/{website_id}")
async def delete_website(
    website_id: str,
    current_user: dict = Depends(get_current_user)
):
    """
    Delete a website and all related data
    """
    try:
        logger.info(f"Delete request for website: {website_id}")

        website = await supabase_service.get_website(website_id)

        if not website:
            logger.warning(f"Website not found: {website_id}")
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Website not found"
            )

        # Check ownership
        if website["user_id"] != current_user.get("sub"):
            logger.warning(f"Unauthorized delete attempt by {current_user.get('sub')} for website {website_id}")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to delete this website"
            )

        # Delete from storage if published
        if website["status"] == WebsiteStatus.PUBLISHED:
            logger.info(f"Deleting published website from storage: {website['subdomain']}")
            try:
                await storage_service.delete_website(
                    user_id=current_user.get("sub"),
                    subdomain=website["subdomain"]
                )
                logger.info(f"✅ Storage deleted for: {website['subdomain']}")
            except Exception as storage_error:
                logger.error(f"Storage delete error (continuing anyway): {storage_error}")

        # Delete from database (CASCADE will handle related tables)
        logger.info(f"Deleting website from database: {website_id}")
        delete_result = await supabase_service.delete_website(website_id)

        if not delete_result.get("success"):
            logger.error(f"Database delete failed: {delete_result.get('message')}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=delete_result.get("message", "Failed to delete website from database")
            )

        # Best-effort decrement (keeps counters closer to reality)
        try:
            user_id = current_user.get("sub")
            if user_id:
                await subscription_service.decrement_usage(user_id, "delete_website")
                logger.info(f"📉 Decremented websites_count for user {user_id}")
        except Exception as usage_err:
            logger.warning(f"⚠️ Usage decrement failed: {usage_err}")

        logger.info(f"✅ Website deleted successfully: {website_id} ({website.get('subdomain')})")

        return {
            "success": True,
            "message": "Website deleted successfully",
            "website_id": website_id,
            "subdomain": website.get("subdomain")
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error deleting website {website_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete website: {str(e)}"
        )


@router.patch("/{website_id}/domain")
async def update_website_domain(
    website_id: str,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Move a site between its allowed domains (binaapp.my <-> mysyg.com).

    Body: ``{"site_domain": "mysyg.com"}``. The subdomain is unchanged and
    stays unique across every domain, so this is never a conflict: it writes
    ``websites.site_domain`` (migration 061), rewrites the site's own absolute
    URLs (canonical, og:url, JSON-LD) in the stored HTML and republishes it.
    The old address keeps working — the subdomain middleware 302s it to the
    new one. Credit-free; touches no billing/plan logic.
    """
    from app.services.site_domains import normalize_site_domain, site_domains

    body = await request.json()
    new_domain = normalize_site_domain(body.get("site_domain"))
    if not new_domain:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"site_domain must be one of: {', '.join(site_domains())}",
        )

    website = await supabase_service.get_website(website_id)
    if not website:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Website not found")
    user_id = current_user.get("sub")
    if website.get("user_id") != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to update this website",
        )

    subdomain = website.get("subdomain")
    if not subdomain or "site_domain" not in website:
        # No column yet means migration 061 is not applied: say so plainly
        # instead of pretending the switch happened.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE if subdomain else status.HTTP_400_BAD_REQUEST,
            detail="Domain switching is not available yet" if subdomain else "Website has no subdomain",
        )

    old_domain = resolve_site_domain(website.get("site_domain"))
    new_url = site_url(subdomain, new_domain)
    if old_domain == new_domain:
        return {"success": True, "changed": False, "site_domain": new_domain, "url": new_url}

    update_data: Dict[str, Any] = {
        "site_domain": new_domain,
        "public_url": new_url,
        "updated_at": datetime.utcnow().isoformat(),
    }
    html = website.get("html_content") or ""
    rewritten = html.replace(f"//{subdomain}.{old_domain}", f"//{subdomain}.{new_domain}") if html else html
    if rewritten != html:
        update_data["html_content"] = rewritten

    updated = await supabase_service.update_website(website_id, update_data)
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update domain",
        )

    # The stored copy can be cut off while the live page is whole: then the
    # live page is left alone.
    from app.services.page_edit import page_problem
    if rewritten and website.get("status") == "published" and not page_problem(rewritten):
        try:
            await storage_service.publish_website(
                subdomain=subdomain,
                html_content=rewritten,
                website_id=website_id,
                user_id=user_id,
            )
        except Exception as e:
            # The DB row (and so the redirect) already points at the new
            # domain; the page's canonical tags catch up on the next publish.
            logger.warning(f"[DOMAIN] republish after switch failed for {subdomain}: {e}")
    else:
        from app.middleware.subdomain import invalidate_site_cache
        invalidate_site_cache(subdomain)

    logger.info(f"[DOMAIN] {subdomain}: {old_domain} -> {new_domain}")
    return {"success": True, "changed": True, "site_domain": new_domain, "url": new_url}
