"""
Simple Publish Endpoint
POST /api/publish - Publish website to Supabase Storage

IMPORTANT: This endpoint now requires authentication OR a valid user_id.
- If Bearer token is provided, user_id is taken from the authenticated user
- If no token, user_id from request body must be a valid UUID (not "demo-user")
"""

from fastapi import APIRouter, HTTPException, Request, status, Depends
from pydantic import BaseModel, Field, model_validator
from typing import Optional, Dict, Any
from loguru import logger
from datetime import datetime
import uuid
import re
import asyncio

from app.services.storage_service import storage_service
from app.services.supabase_client import supabase_service
from app.core.security import get_optional_current_user
from app.core.config import settings
from app.services.delivery_markers import has_delivery_markers
from app.services.page_edit import page_problem
from app.services.subscription_service import subscription_service
from app.utils.html_inject import insert_before_body

router = APIRouter()

# Blocked subdomain words - offensive, sensitive, trademarked terms
# IMPORTANT: Include ALL spelling variations to catch attempts to bypass filters
BLOCKED_WORDS = [
    # Malay offensive - with spelling variations
    "bodo", "bodoh", "bodow", "bodo", "bhodoh",  # stupid
    "babi", "bab1", "bbabi", "babii",  # pig
    "sial", "cial", "siol", "syal", "siol",  # damn
    "pukimak", "puki", "kimak", "pkimak", "pukima",  # vulgar
    "lancau", "lanjiao", "lncau", "lancaw",  # vulgar
    "pantat", "pntat", "pantet", "pntet",  # vulgar
    "sundal", "sndal", "sundel", "sndel",  # prostitute
    "jalang", "jlang", "jaláng",  # slut
    "pelacur", "plcur", "pelacor",  # prostitute
    "haram", "harom", "harem", "haraam",  # forbidden (offensive context)
    "celaka", "claka", "celake", "clake",  # cursed
    "bangang", "bangng", "bnggang", "bangang",  # idiot
    "bengap", "bngap", "bengep", "bngep",  # stupid
    "tolol", "tlol", "tol0l", "tolool",  # idiot
    "goblok", "goblog", "gblok", "gobloq",  # stupid
    "anjing", "anjng", "ajg", "anjig", "anying",  # dog (offensive)
    "asu", "assu", "asuw",  # dog
    "mampus", "mampos", "mampuss", "mampoos",  # die
    "taik", "tahi", "taek", "taiek",  # shit
    "palat", "palet", "plat",  # vulgar
    "pukul", "pkul", "pukol",  # hit (violence context)
    "bunuh", "bnuh", "bunoh",  # kill
    "pepek", "ppek", "memek", "mmek",  # vulgar
    "kontol", "kntol", "kontl",  # vulgar

    # English offensive - with leetspeak variations
    "fuck", "fck", "fuk", "f4ck", "fvck", "phuck", "fxck",
    "shit", "sh1t", "sht", "shyt", "shite",
    "ass", "a55", "azz", "arse",
    "bitch", "b1tch", "btch", "biatch", "bytch",
    "dick", "d1ck", "dik", "dck",
    "porn", "p0rn", "pron", "pr0n", "porno",
    "sex", "s3x", "sexx", "s3xx",
    "xxx", "xxxx",
    "nude", "nud3", "nood", "n00d",
    "naked", "nak3d", "nakey",
    "kill", "k1ll", "kil", "kll",
    "murder", "murd3r", "mrder",
    "drug", "drugs", "drg", "drugz", "dadah",
    "gambling", "gambl1ng", "judi", "judii",
    "casino", "cas1no", "kasino", "casin0",
    "scam", "sc4m", "scamm", "sc@m",
    "terrorist", "terror1st", "terrori5t",
    "bomb", "b0mb", "bomm",
    "cocaine", "coke", "c0caine",
    "heroin", "her0in", "hero1n",
    "weed", "w33d", "w3ed",
    "fraud", "fr4ud", "frawd",

    # Religious/Political sensitive (Malaysia)
    "allah", "al1ah", "alloh",
    "nabi", "nab1", "nabii",
    "rasul", "rasool", "rasol",
    "agong", "ag0ng", "aggong",
    "sultan", "sult4n", "sulton",
    "kerajaan", "krajaaan", "kerajaan",

    # Brand/Trademark issues
    "google", "g00gle", "googl", "gogle",
    "facebook", "faceb00k", "fb", "facbook",
    "instagram", "insta", "1nstagram", "instagr4m",
    "tiktok", "t1ktok", "tikt0k", "tik-tok",
    "twitter", "tw1tter", "twiter", "twtr",
    "amazon", "amaz0n", "amazn",
    "apple", "appl", "app1e", "apel",
    "microsoft", "micr0soft", "microsfot",
    "netflix", "netfl1x", "netflex",
    "shopee", "sh0pee", "shope", "shopi",
    "lazada", "laz4da", "lazadaa",
    "grab", "gr4b", "grabb",
    "foodpanda", "f00dpanda", "food-panda",

    # Government/Official
    "gov", "govt", "government", "g0v",
    "kerajaan", "krjaan",
    "polis", "police", "p0lis", "pol1ce",
    "tentera", "army", "milit4ry",
    "kementerian", "ministry", "kemen",
    "jabatan", "department", "dept",
    "official", "0fficial", "ofisial",
    "rasmi", "r4smi", "rasmii",
]


def is_subdomain_allowed(subdomain: str) -> tuple[bool, str]:
    """
    Check if subdomain is allowed based on content policy.
    Catches leetspeak variations and spelling tricks.

    Returns:
        tuple[bool, str]: (is_allowed, error_message)
    """
    subdomain_lower = subdomain.lower().strip()

    # Normalize leetspeak - convert common number/symbol substitutions
    normalized = subdomain_lower
    normalized = normalized.replace("0", "o")
    normalized = normalized.replace("1", "i")
    normalized = normalized.replace("3", "e")
    normalized = normalized.replace("4", "a")
    normalized = normalized.replace("5", "s")
    normalized = normalized.replace("@", "a")
    normalized = normalized.replace("$", "s")
    normalized = normalized.replace("7", "t")
    normalized = normalized.replace("8", "b")

    logger.info("=" * 50)
    logger.info(f"🔒 SUBDOMAIN CHECK: '{subdomain_lower}'")
    if normalized != subdomain_lower:
        logger.info(f"   Normalized: '{normalized}'")
    logger.info("=" * 50)

    # Check minimum length
    if len(subdomain_lower) < 3:
        logger.warning(f"❌ BLOCKED: Too short ({len(subdomain_lower)} chars)")
        return False, "Subdomain mesti sekurang-kurangnya 3 aksara / Minimum 3 characters"

    # Check maximum length
    if len(subdomain_lower) > 30:
        logger.warning(f"❌ BLOCKED: Too long ({len(subdomain_lower)} chars)")
        return False, "Subdomain terlalu panjang / Subdomain too long (max 30 characters)"

    # Check for valid characters only
    if not re.match(r'^[a-z0-9-]+$', subdomain_lower):
        logger.warning("❌ BLOCKED: Invalid characters")
        return False, "Hanya huruf kecil, nombor dan (-) dibenarkan / Only lowercase, numbers and hyphens"

    # Check if starts/ends with hyphen
    if subdomain_lower.startswith('-') or subdomain_lower.endswith('-'):
        logger.warning("❌ BLOCKED: Starts/ends with hyphen")
        return False, "Tidak boleh bermula/berakhir dengan (-) / Cannot start/end with hyphen"

    # Check blocked words - check both original AND normalized version
    for word in BLOCKED_WORDS:
        # Check if blocked word is IN the subdomain (substring match)
        if word in subdomain_lower or word in normalized:
            logger.warning(f"🚫 BLOCKED: Contains '{word}' (original: '{subdomain_lower}', normalized: '{normalized}')")
            return False, "Nama ini tidak dibenarkan / This name is not allowed"

    logger.info(f"✅ ALLOWED: '{subdomain_lower}'")
    return True, "OK"


class PublishRequest(BaseModel):
    """Publish request - supports multiple field names for HTML content"""
    html_content: Optional[str] = Field(None, description="HTML code to publish")
    html_code: Optional[str] = Field(None, description="HTML code to publish (alternative field)")
    html: Optional[str] = Field(None, description="HTML code to publish (alternative field)")
    subdomain: str = Field(
        ...,
        min_length=3,
        max_length=63,
        description="Chosen subdomain name"
    )
    project_name: str = Field(..., min_length=2, max_length=100, description="Project name")
    #: The merchant's business name. The project name is the site's label;
    #: rows were storing the label as the business name.
    business_name: Optional[str] = Field(default=None, max_length=120, description="Business name")
    user_id: str = Field(default="demo-user", description="User ID")
    description: Optional[str] = Field(default=None, description="Business description for type detection")
    business_type: Optional[str] = Field(default=None, description="Business type: food, clothing, services, general")
    language: Optional[str] = Field(default="ms", description="Language: ms or en")
    #: Set only after the merchant has confirmed they mean to replace the live
    #: site already published on this subdomain.
    replace_existing: bool = Field(default=False, description="Replace the live site on this subdomain")

    @model_validator(mode='before')
    @classmethod
    def set_html_content(cls, values):
        """Automatically handle multiple field names for HTML content"""
        # In Pydantic V2, model_validator receives all values
        if isinstance(values, dict):
            html_content = values.get('html_content')
            if html_content:
                return values
            # Try alternate field names
            html_content = values.get('html_code') or values.get('html')
            if html_content:
                values['html_content'] = html_content
        return values

    class Config:
        # Allow extra fields without error
        extra = "allow"


class PublishResponse(BaseModel):
    """Publish response"""
    url: str
    subdomain: str
    project_id: str
    success: bool = True


async def retry_with_backoff(func, max_retries=3, initial_delay=1.0):
    """Retry a function with exponential backoff"""
    last_error = None
    for attempt in range(max_retries):
        try:
            return await func()
        except Exception as e:
            last_error = e
            if attempt < max_retries - 1:
                delay = initial_delay * (2 ** attempt)
                logger.warning(f"Attempt {attempt + 1} failed: {e}. Retrying in {delay}s...")
                await asyncio.sleep(delay)
            else:
                logger.error(f"All {max_retries} attempts failed")
    raise last_error


@router.post("/publish", response_model=PublishResponse)
async def publish_website(
    request: PublishRequest,
    http_request: Request,
    current_user: Optional[Dict[str, Any]] = Depends(get_optional_current_user)
):
    """
    Publish website to Supabase Storage - ROBUST VERSION

    SECURITY: Supports optional authentication.
    - If Bearer token provided: uses authenticated user_id (secure)
    - If no token: validates user_id from request body

    CRITICAL: Database record is REQUIRED for website to appear in dashboard.
    If DB insert fails, the entire request fails.
    """
    try:
        logger.info("=" * 80)
        logger.info("🚀 PUBLISH REQUEST RECEIVED")
        logger.info(f"   Project: {request.project_name}")
        logger.info(f"   Subdomain: {request.subdomain}")

        # SECURITY: Determine user_id from authentication or request
        if current_user:
            # Authenticated user - use their ID
            user_id = current_user.get("sub") or current_user.get("id")
            logger.info(f"   User ID: {user_id} (from authenticated token ✅)")
        else:
            # Not authenticated via token - check if request has valid user_id
            user_id = request.user_id
            logger.info(f"   User ID: {user_id} (from request body - NOT AUTHENTICATED via token ⚠️)")

            # Validate user_id - MUST be a valid UUID, not a placeholder
            if user_id in ["demo-user", "anonymous", "guest", "", None]:
                # CRITICAL FIX: Instead of generating random UUID, reject the request
                # Random UUIDs create orphaned websites that don't appear in user's dashboard
                logger.error(f"   ❌ Invalid user_id: '{user_id}' - authentication required")
                logger.error("   ❌ Website would be orphaned if published with random UUID")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Sila log masuk untuk menerbitkan website / Please log in to publish website",
                    headers={"WWW-Authenticate": "Bearer"}
                )

            # Check if user_id is a valid UUID format
            try:
                uuid.UUID(user_id)
                logger.info("   User ID is valid UUID format ✅")
            except ValueError:
                logger.error(f"   ❌ Invalid user_id format: '{user_id}' - not a valid UUID")
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Sila log masuk untuk menerbitkan website / Please log in to publish website",
                    headers={"WWW-Authenticate": "Bearer"}
                )

        # Update request.user_id for downstream use
        request.user_id = user_id
        logger.info("=" * 80)

        # EMAIL VERIFICATION GATE: publishing requires a verified email.
        # The builder/generate flow stays open (try-it-now), but a website
        # cannot be published until the owner confirms their email. Enforced on
        # the resolved user_id regardless of how it was authenticated.
        if settings.EMAIL_VERIFICATION_ENABLED:
            if not await supabase_service.is_email_verified(user_id):
                logger.warning(f"   ⛔ Publish blocked: email not verified for user {user_id}")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=(
                        "Sila sahkan e-mel anda sebelum menerbitkan website. "
                        "/ Please verify your email before publishing."
                    ),
                    headers={"X-Email-Verification-Required": "true"},
                )

        # NOTE: Subscription limit check is moved AFTER is_republish is determined
        # This allows users to republish/update their existing websites even when at limit
        limit_result = None

        # Get HTML content from any of the supported fields
        html_content = request.html_content
        if not html_content:
            logger.error("❌ No HTML content provided in any field (html_content, html_code, html)")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tiada kod HTML ditemui. Sila berikan html_content, html_code, atau html."
            )

        logger.info(f"✓ HTML content received: {len(html_content)} characters")

        # HTML auto-repair (PR #668) runs before the structural-integrity gate.
        # html5lib re-emits balanced HTML so the validator only fires for
        # genuinely catastrophic input. Disable with HTML_AUTO_REPAIR_ENABLED=0.
        from app.services.html_repair import repair_html
        html_content, _repair_info = repair_html(
            html_content, context=request.subdomain
        )
        request.html_content = html_content
        # A preview (pictures still being drawn) is never published.
        from app.services import late_images as _late_images
        if _late_images.has_pending_images(html_content):
            raise HTTPException(status_code=409, detail=_late_images.preview_not_publishable()["message"])
        if _repair_info.get("skipped"):
            logger.info(
                f"🔧 HTML repair skipped for {request.subdomain}: "
                f"{_repair_info.get('skipped_reason')}"
            )
        else:
            logger.info(
                f"🔧 HTML repair report for {request.subdomain}: {_repair_info}"
            )

        # HTML structural-integrity gate (Item 5 / Option B). Refuses to
        # publish HTML with unclosed mid-body tags or missing </html>.
        # Override with ?force=true (audit-logged).
        from app.utils.html_balance import is_html_balanced
        # After the repair above a cut-off page is balanced but empty.
        if page_problem(html_content) == "empty_body":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "error": "page_empty",
                    "message": "Laman web ini kosong dan tidak boleh diterbitkan. Sila jana semula laman web anda.",
                },
            )
        is_balanced, unbalanced = is_html_balanced(html_content)
        force = (http_request.query_params.get("force") or "").lower() in ("1", "true", "yes")
        if not is_balanced:
            if force:
                logger.warning(
                    f"⚠️ PUBLISH OVERRIDE (?force=true) subdomain={request.subdomain} "
                    f"user_id={user_id} unbalanced_tags={unbalanced} — proceeding anyway"
                )
            else:
                logger.error(
                    f"🛑 PUBLISH BLOCKED subdomain={request.subdomain} user_id={user_id} "
                    f"unbalanced_tags={unbalanced}"
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "error": "html_structure_invalid",
                        "message": "Laman web ini ada masalah struktur HTML dan tidak boleh diterbitkan. Sila jana semula laman web anda.",
                        "message_en": "This website has invalid HTML structure and cannot be published. Please regenerate the website.",
                    }
                )

        # CONTENT-INTEGRITY GATE — the output is compared against the
        # merchant's own brief (fabricated menu items, missing supplied
        # prices, placeholder phone numbers). Fails CLOSED: a site that
        # contradicts its own input must not go live. Same ?force=true
        # override + audit log as the structural gate above, plus an ops
        # kill-switch (GENERATION_VALIDATOR_ENFORCE=0) so a false positive
        # can be defused without a redeploy.
        import os as _os
        from app.services.generation_validator import (
            PUBLISH_ENFORCED_CODES,
            GenerationBrief,
            blocking_errors,
            validate_generated_site,
        )

        _enforce = (_os.getenv("GENERATION_VALIDATOR_ENFORCE", "1").strip().lower()
                    not in ("0", "false", "no", "off"))
        _content_result = validate_generated_site(
            html_content,
            GenerationBrief(
                business_name=request.business_name or request.project_name or "",
                description=request.description or "",
                language=request.language or "ms",
            ),
        )
        for _w in _content_result.warnings:
            logger.info(f"   ⚠ publish validation warning: {_w}")
        # Only the ground-truth-free checks block here — see
        # PUBLISH_ENFORCED_CODES. The rest are logged for observability.
        _blocking = blocking_errors(_content_result, PUBLISH_ENFORCED_CODES)
        for _e in _content_result.errors:
            if _e not in _blocking:
                logger.info(f"   ⚠ publish validation (non-blocking): {_e}")
        if _blocking:
            _codes = [e.code for e in _blocking]
            if force or not _enforce:
                logger.warning(
                    f"⚠️ PUBLISH VALIDATION OVERRIDE subdomain={request.subdomain} "
                    f"user_id={user_id} errors={_codes} "
                    f"(force={force}, enforce={_enforce}) — proceeding anyway"
                )
            else:
                logger.error(
                    f"🛑 PUBLISH BLOCKED (content integrity) "
                    f"subdomain={request.subdomain} user_id={user_id} errors={_codes}"
                )
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "error": "content_validation_failed",
                        "message": (
                            "Laman web ini ada maklumat yang tidak sepadan dengan "
                            "maklumat perniagaan anda dan tidak boleh diterbitkan. "
                            "Sila semak dan jana semula."
                        ),
                        "message_en": (
                            "This website contains content that does not match your "
                            "business information and cannot be published. Please "
                            "review and regenerate."
                        ),
                        "issues": [str(e) for e in _blocking],
                    },
                )

        # CRITICAL: Check if subdomain is allowed BEFORE anything else
        logger.info("")
        logger.info("🛡️ STEP 1: CONTENT POLICY CHECK")
        logger.info(f"   Checking subdomain: '{request.subdomain}'")

        is_allowed, error_message = is_subdomain_allowed(request.subdomain)

        if not is_allowed:
            logger.error("=" * 80)
            logger.error("❌ SUBDOMAIN BLOCKED BY CONTENT POLICY")
            logger.error(f"   Requested subdomain: '{request.subdomain}'")
            logger.error(f"   Reason: {error_message}")
            logger.error("=" * 80)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=error_message
            )

        logger.info(f"✅ Subdomain passes content policy check: '{request.subdomain}'")

        # Validate subdomain format
        if not validate_subdomain(request.subdomain):
            logger.error(f"❌ Invalid subdomain format: {request.subdomain}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Format subdomain tidak sah. Gunakan huruf kecil, nombor, dan tanda sempang sahaja."
            )

        logger.info("✓ Subdomain format valid")

        # Check if subdomain is already taken and handle ownership.
        # Three distinct outcomes (Phase 3 Mini-Goal 1, issue #656):
        #   - is_republish: requester already owns the existing row (no quota cost).
        #   - is_orphan_claim: existing row has NULL user_id; requester is claiming
        #     it for the first time. Treated as a NEW website for quota purposes,
        #     so check_limit + increment_usage both fire below.
        #   - takeover attempt (existing row owned by a DIFFERENT real user):
        #     rejected with 403. Ownership is never silently transferred.
        is_republish = False
        is_orphan_claim = False
        existing_website = None
        project_id = None

        async def check_subdomain():
            return await storage_service.check_subdomain_exists(request.subdomain)

        try:
            subdomain_exists = await retry_with_backoff(check_subdomain, max_retries=2)
            if subdomain_exists:
                logger.info(f"🔍 Subdomain exists in storage: {request.subdomain}")

                # Check if there's a database record for this subdomain
                existing_website = await supabase_service.get_website_by_subdomain(request.subdomain)

                if existing_website:
                    existing_user_id = existing_website.get("user_id")
                    logger.info(f"   Database record found. Owner: {existing_user_id}")

                    if existing_user_id == user_id:
                        # Case 1: the requester owns the row — but owning the
                        # subdomain is not the same as this being the same site.
                        # A second site published onto a subdomain already
                        # carrying a live one replaced it outright, and the
                        # first site ceased to exist. Refuse unless the merchant
                        # has explicitly said to replace what is there.
                        from app.services.publish_guard import (
                            occupant_name,
                            replaces_other_site,
                            subdomain_conflict,
                        )
                        _incoming = str(
                            request.business_name or request.project_name or ""
                        ).strip()
                        _conflict = subdomain_conflict(
                            existing_website,
                            _incoming,
                            request.subdomain,
                            request.replace_existing,
                        )
                        if _conflict:
                            logger.warning(
                                f"🛑 PUBLISH REFUSED subdomain={request.subdomain} is live "
                                f"as {occupant_name(existing_website)!r}; incoming site is "
                                f"{_incoming!r}"
                            )
                            raise HTTPException(
                                status_code=status.HTTP_409_CONFLICT, detail=_conflict
                            )
                        logger.info(
                            "✅ User owns this website - allowing republish"
                            + (
                                f" (REPLACING {occupant_name(existing_website)!r})"
                                if replaces_other_site(existing_website, _incoming)
                                else ""
                            )
                        )
                        is_republish = True
                        project_id = existing_website.get("id")
                    elif existing_user_id is not None:
                        # Case 2: Takeover attempt — row is owned by a DIFFERENT real
                        # user. Reject with 403; never silently transfer ownership.
                        logger.warning(
                            f"🚫 Takeover blocked: subdomain '{request.subdomain}' "
                            f"is owned by user {existing_user_id}, requester is {user_id}"
                        )
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail={
                                "error": "subdomain_taken",
                                "message": (
                                    f"Subdomain '{request.subdomain}' sudah digunakan "
                                    f"oleh pengguna lain. Sila pilih nama lain."
                                ),
                                "message_en": (
                                    f"Subdomain '{request.subdomain}' is owned by "
                                    f"another user. Please choose a different name."
                                ),
                            }
                        )
                    elif current_user:
                        # Case 3: Orphan claim — existing row has NULL user_id and the
                        # requester is authenticated. Treated as a NEW website for
                        # quota; check_limit runs below before the UPDATE that writes
                        # ownership, and increment_usage fires after save.
                        logger.info(
                            f"🪪 Orphan claim: subdomain '{request.subdomain}' had "
                            f"user_id=NULL, claiming for user {user_id}"
                        )
                        is_orphan_claim = True
                        project_id = existing_website.get("id")
                    else:
                        # Case 4: Orphan exists but the request is unauthenticated.
                        # Anonymous users cannot claim orphans.
                        logger.warning(
                            f"⚠️ Unauthenticated orphan-claim attempt for "
                            f"subdomain '{request.subdomain}'"
                        )
                        raise HTTPException(
                            status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Sila log masuk untuk menuntut subdomain ini / Please log in to claim this subdomain.",
                            headers={"WWW-Authenticate": "Bearer"}
                        )
                else:
                    # Website exists in storage but NOT in database - orphaned storage
                    # Allow authenticated user to claim it by creating a new DB record
                    logger.info("🔄 Website exists in storage but not in database - will create record")
                    if not current_user:
                        raise HTTPException(
                            status_code=status.HTTP_401_UNAUTHORIZED,
                            detail="Sila log masuk untuk menuntut website ini / Please log in to claim this website",
                            headers={"WWW-Authenticate": "Bearer"}
                        )
            else:
                logger.info("✓ Subdomain available")
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"⚠️ Could not check subdomain availability: {e}")
            # Continue anyway - will fail later if subdomain is actually taken

        # Generate project ID if not republishing
        if not project_id:
            project_id = str(uuid.uuid4())
        logger.info(f"✓ Project ID: {project_id} ({'existing' if is_republish else 'new'})")

        # CRITICAL: Check subscription limit for authenticated users ONLY for NEW websites
        # Republishing existing websites should always be allowed (user already owns them)
        if current_user and not is_republish:
            logger.info("")
            logger.info("🔒 SUBSCRIPTION CHECK: Verifying website limit for NEW website...")
            limit_result = await subscription_service.check_limit(user_id, "create_website")

            if not limit_result.get("allowed"):
                logger.error(f"❌ LIMIT REACHED: User {user_id} has reached website limit")
                logger.error(f"   Current: {limit_result.get('current_usage')}, Limit: {limit_result.get('limit')}")
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "error": "limit_reached",
                        "message": limit_result.get("message", "Had website tercapai. Sila naik taraf pelan anda."),
                        "current_usage": limit_result.get("current_usage"),
                        "limit": limit_result.get("limit"),
                        "can_buy_addon": limit_result.get("can_buy_addon", False),
                        "upgrade_url": "/dashboard/billing"
                    }
                )
            logger.info(f"✅ Subscription check passed: {limit_result.get('current_usage')}/{limit_result.get('limit')} websites used")
        elif is_republish:
            logger.info("✅ Republishing existing website - skipping limit check")

        # CRITICAL FIX: Replace any wrong website_id in HTML with the correct project_id
        # This fixes the bug where generate.py creates a random UUID that doesn't match database
        html_content = fix_website_id_in_html(html_content, project_id)

        # CRITICAL FIX: Inject delivery widget with dynamic label based on business type
        html_content = inject_delivery_widget_if_needed(
            html_content,
            project_id,
            request.project_name,
            description=request.description or request.project_name,
            language=request.language or "ms"
        )

        # Ensure customer chat widget is available on published websites
        html_content = inject_chat_widget_if_needed(
            html_content,
            project_id,
            api_url="https://binaapp-backend.onrender.com"
        )

        # The page was generated with subdomain="preview" baked into og:url
        # and the JSON-LD node, and with no canonical link. Point it at the
        # host it is about to live on, and give it a favicon and theme
        # colour if it has none. Idempotent, so a republish is a no-op.
        try:
            from app.services.seo_metadata import finalize_published_seo

            html_content = finalize_published_seo(
                html_content,
                f"https://{request.subdomain}.binaapp.my",
                business_name=request.business_name or request.project_name or "",
            )
        except Exception as _seo_err:
            logger.warning(f"🔎 Publish SEO finalisation skipped: {_seo_err}")

        # See asset_delivery: raw Cloudinary URLs and the all-families Font
        # Awesome stylesheet are both bytes the visitor pays for and nobody
        # chose.
        try:
            from app.services.asset_delivery import optimize_assets

            html_content, _assets = optimize_assets(html_content)
            if _assets.changed:
                logger.info(
                    f"⚡ Assets: {_assets.images_optimized} image URL(s) optimised, "
                    f"font-awesome families={_assets.font_awesome_families}"
                )
        except Exception as _asset_err:
            logger.warning(f"⚡ Asset optimisation skipped: {_asset_err}")

        # Upload to Supabase Storage with retry logic
        logger.info(f"📤 Uploading to Supabase Storage: {request.user_id}/{request.subdomain}/index.html")

        async def upload_html():
            return await storage_service.upload_website(
                user_id=request.user_id,
                subdomain=request.subdomain,
                html_content=html_content
            )

        try:
            public_url = await retry_with_backoff(upload_html, max_retries=3, initial_delay=2.0)
            if not public_url:
                raise Exception("Upload returned no URL")
            logger.info(f"✅ Upload successful: {public_url}")
        except Exception as e:
            logger.error(f"❌ Failed to upload after retries: {e}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Gagal memuat naik website: {str(e)}"
            )

        # Save project metadata to database with retry
        # CRITICAL: Database record MUST be saved - without it, website won't appear in dashboard
        logger.info("💾 STEP 3: Saving website record to database...")
        logger.info(f"   Website ID: {project_id}")
        logger.info(f"   User ID: {request.user_id}")
        logger.info(f"   Subdomain: {request.subdomain}")
        logger.info(f"   Mode: {'UPDATE (republish/claim)' if (is_republish or is_orphan_claim) else 'INSERT (new)'}")

        async def save_metadata():
            # Helper function to INSERT a new record
            async def do_insert():
                # Migration 039 added websites.description + generation_count
                # to power the editor's regenerate flow. Persist the prompt
                # (when supplied) so the editor can offer "leave blank to
                # reuse the original"; counter starts at 1 to reflect this
                # initial generation.
                project_data = {
                    "id": project_id,
                    "user_id": request.user_id,
                    "name": request.project_name,
                    "business_name": request.business_name or request.project_name,
                    "subdomain": request.subdomain,
                    "html_content": html_content,
                    "status": "published",
                    "public_url": public_url,
                    "published_at": datetime.utcnow().isoformat(),
                    "created_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat(),
                    "generation_count": 1
                }
                if request.description:
                    project_data["description"] = request.description
                logger.info(f"   Inserting new record with columns: {list(project_data.keys())}")
                result = await supabase_service.create_website(project_data)
                if not result:
                    raise Exception("Database insert returned None - check Supabase logs for RLS/permission errors")
                logger.info(f"   ✅ Database insert successful: {result}")
                return result

            if is_republish or is_orphan_claim:
                # UPDATE existing record — handles both republish (same owner) and
                # orphan claim (NULL → current_user). check_limit has already run
                # above for orphan claims, so quota is enforced before we write
                # ownership here (Phase 3 Mini-Goal 1, issue #656).
                update_data = {
                    "user_id": request.user_id,  # Update ownership (important for claiming)
                    "name": request.project_name,
                    "business_name": request.business_name or request.project_name,
                    "html_content": html_content,
                    "status": "published",
                    "public_url": public_url,
                    "published_at": datetime.utcnow().isoformat(),
                    "updated_at": datetime.utcnow().isoformat()
                }
                logger.info(f"   Attempting UPDATE on existing record: {project_id}")
                success = await supabase_service.update_website(project_id, update_data)
                if success:
                    logger.info("   ✅ Database update successful")
                    return {"id": project_id, "updated": True}
                else:
                    # CRITICAL FIX: UPDATE failed (0 rows affected) - record may have been deleted
                    # Fall back to INSERT to ensure the database record is created
                    logger.warning(f"   ⚠️ UPDATE failed for {project_id} - falling back to INSERT")
                    logger.warning("   This can happen when claiming orphaned storage or if record was deleted")
                    return await do_insert()
            else:
                # INSERT new record
                return await do_insert()

        try:
            db_result = await retry_with_backoff(save_metadata, max_retries=3, initial_delay=1.0)
            logger.info(f"✅ Database record saved successfully: {project_id}")

            # CRITICAL: Track usage for authenticated users ONLY for NEW websites
            # Republishing should NOT increment usage (user is updating, not creating)
            if current_user and not is_republish:
                try:
                    if limit_result and limit_result.get("using_addon"):
                        await subscription_service.use_addon_credit(user_id, "website")
                        logger.info(f"🧾 Consumed website addon credit for user {user_id}")

                    await subscription_service.increment_usage(user_id, "create_website")
                    logger.info(f"📊 Incremented websites_count for user {user_id}")
                except Exception as usage_err:
                    logger.warning(f"⚠️ Usage tracking failed for user {user_id}: {usage_err}")
            elif is_republish:
                logger.info(f"📊 Republishing existing website - usage count unchanged for user {user_id}")
        except Exception as e:
            # CRITICAL FIX: DO NOT silently ignore database errors!
            # Without database record, website won't appear in dashboard
            logger.error(f"❌ CRITICAL: Failed to save database record: {e}")
            logger.error("   Website uploaded to storage but NOT saved to database!")
            logger.error(f"   This means website will load at {public_url} but NOT appear in dashboard!")
            # Raise the error - this is a critical failure
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Website uploaded but database save failed: {str(e)}. Please try again."
            )

        logger.info("=" * 80)
        logger.info("✅ WEBSITE PUBLISHED SUCCESSFULLY")
        logger.info(f"   URL: {public_url}")
        logger.info(f"   Project ID: {project_id}")
        logger.info("=" * 80)

        return PublishResponse(
            url=public_url,
            subdomain=request.subdomain,
            project_id=project_id,
            success=True
        )

    except HTTPException:
        raise
    except Exception as e:
        import traceback
        logger.error("=" * 80)
        logger.error("❌ PUBLISH ERROR")
        logger.error(f"   Error type: {type(e).__name__}")
        logger.error(f"   Error message: {str(e)}")
        logger.error("   Full traceback:")
        logger.error(traceback.format_exc())
        logger.error("=" * 80)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Gagal menerbitkan website: {str(e)}"
        )


def fix_website_id_in_html(html: str, correct_website_id: str) -> str:
    """
    CRITICAL FIX: Replace any incorrect website_id in HTML with the correct one.

    This ensures the data-website-id attribute matches the actual database website ID.
    The delivery widget reads from data-website-id, so it must be correct.
    """
    # Pattern to match data-website-id="..." with any UUID or value
    # This catches: data-website-id="99ff9cae-418d-4f29-a2ec-e5a36f2209a8"
    pattern = r'data-website-id="[^"]*"'
    replacement = f'data-website-id="{correct_website_id}"'

    # Replace all occurrences
    fixed_html = re.sub(pattern, replacement, html)

    # Also fix any BinaAppDelivery.init({ websiteId: '...' }) calls
    init_pattern = r"websiteId:\s*['\"]([^'\"]*)['\"]"
    init_replacement = f"websiteId: '{correct_website_id}'"
    fixed_html = re.sub(init_pattern, init_replacement, fixed_html)

    # Also fix delivery button URLs: /delivery/OLD_ID -> /delivery/CORRECT_ID
    # Pattern: binaapp.my/delivery/UUID
    delivery_url_pattern = r'binaapp\.my/delivery/[a-f0-9-]+'
    delivery_url_replacement = f'binaapp.my/delivery/{correct_website_id}'
    fixed_html = re.sub(delivery_url_pattern, delivery_url_replacement, fixed_html)

    # CRITICAL FIX: Replace const WEBSITE_ID = '...' in JavaScript
    # This pattern is injected by templates.py line 1404 during integration injection
    const_pattern = r"const WEBSITE_ID = ['\"]([^'\"]*)['\"]"
    const_replacement = f"const WEBSITE_ID = '{correct_website_id}'"
    fixed_html = re.sub(const_pattern, const_replacement, fixed_html)

    # Also fix localStorage keys that use the old website_id
    # Pattern: binaapp_customer_id_{OLD_UUID} or similar
    # This ensures customer data persists with the correct website_id
    localstorage_pattern = r"binaapp_customer_(?:id|name|phone)_['\"]?\s*\+\s*WEBSITE_ID"
    # This pattern doesn't need replacement as it uses the WEBSITE_ID variable

    logger.info(f"✅ Fixed all website_id references to: {correct_website_id}")
    return fixed_html


def inject_delivery_widget_if_needed(html: str, website_id: str, business_name: str, description: str = "", language: str = "ms") -> str:
    """Inject delivery widget script only if delivery was enabled during generation.

    Only injects delivery-widget.js when the HTML already contains delivery-related
    content (inline ordering system or delivery button), indicating the user explicitly
    enabled Delivery Sendiri during website creation.
    """
    from app.services.business_types import detect_business_type

    # Skip if delivery widget already present (avoid duplicate buttons)
    if "delivery-widget.js" in html or "binaapp-widget" in html:
        return html

    # Only inject if HTML has delivery content from generation step.
    # These markers are added by inject_ordering_system / inject_delivery_section
    # when the user explicitly enabled "Delivery Sendiri".
    # (The order-bar script's CSS selector "#binaapp-delivery-btn" is not a
    # marker: see delivery_markers.)
    has_delivery_content = has_delivery_markers(html)

    if not has_delivery_content:
        return html

    # Detect business type from description or business name
    business_type = detect_business_type(description or business_name)

    # Widget colour comes from the site's own palette (CSS vars / Tailwind
    # config), falling back to the neutral dark theme — never the legacy
    # template orange.
    from app.services.templates import resolve_widget_primary_color
    primary_color = resolve_widget_primary_color(html)

    # Inject the actual widget script tag with data attributes
    # The widget JavaScript will auto-initialize from these attributes
    delivery_widget = f'''
<!-- BinaApp Delivery Widget Script -->
<script src="https://binaapp-backend.onrender.com/static/widgets/delivery-widget.js"
        data-website-id="{website_id}"
        data-api-url="https://binaapp-backend.onrender.com/api/v1"
        data-primary-color="{primary_color}"
        data-business-type="{business_type}"
        data-language="{language}"></script>'''

    if "</body>" in html:
        return insert_before_body(html, delivery_widget)
    return html + delivery_widget


def inject_chat_widget_if_needed(html: str, website_id: str, api_url: str = "https://binaapp-backend.onrender.com") -> str:
    """Inject chat widget script if missing to enable customer chat.
    Chat is available for ALL tiers — but the page gets ONE chat entry
    point only: skip when the chat-widget.js script tag OR the inline chat
    button from inject_ordering_system is already present."""
    if "widgets/chat-widget.js" in html or "binaapp-inline-chat-btn" in html:
        return html

    chat_widget = f'''
<!-- BinaApp Chat Widget - Customer to Owner Chat -->
<script src="{api_url}/static/widgets/chat-widget.js"
        data-website-id="{website_id}"
        data-api-url="{api_url}"></script>'''

    if "</body>" in html:
        return insert_before_body(html, chat_widget)
    return html + chat_widget


def validate_subdomain(subdomain: str) -> bool:
    """Validate subdomain format"""
    # Must be 3-63 characters
    if not (3 <= len(subdomain) <= 63):
        return False

    # Must contain only lowercase letters, numbers, and hyphens
    # Cannot start or end with hyphen
    pattern = r'^[a-z0-9]([a-z0-9-]*[a-z0-9])?$'
    return bool(re.match(pattern, subdomain))


# =====================================================
# ADMIN: REPUBLISH ALL WEBSITES WITH CHAT WIDGET
# =====================================================

@router.post("/admin/republish-websites")
async def republish_all_websites(
    current_user: dict = Depends(get_optional_current_user)
):
    """
    Republish all existing websites to inject the chat widget script tag.

    This endpoint fetches all published websites from the database,
    ensures each one has the chat widget script injected, and
    re-uploads the HTML to Supabase Storage.

    Requires authentication.
    """
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required for admin operations"
        )

    results = {"total": 0, "updated": 0, "skipped": 0, "errors": []}

    try:
        # Fetch all published websites from database via Supabase REST API
        import httpx
        url = f"{supabase_service.url}/rest/v1/websites"
        params = {
            "select": "id,user_id,subdomain,html_content,business_name,name,status",
            "status": "eq.published"
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(url, headers=supabase_service.headers, params=params)
            if response.status_code == 200:
                all_websites = response.json()
            else:
                raise Exception(f"Failed to fetch websites: {response.status_code}")

        if not all_websites:
            return {"message": "No published websites found", **results}

        results["total"] = len(all_websites)
        api_url = "https://binaapp-backend.onrender.com"

        for website in all_websites:
            website_id = website.get("id")
            subdomain = website.get("subdomain")
            user_id = website.get("user_id")
            html_content = website.get("html_content", "")

            if not all([website_id, subdomain, user_id, html_content]):
                results["skipped"] += 1
                continue

            # The stored copy can be cut off while the live page is whole.
            if page_problem(html_content):
                results["skipped"] += 1
                continue

            try:
                # Skip if a chat entry point is already present — the
                # chat-widget.js script tag ("widgets/" prefix avoids a
                # false positive on the inline ordering system's stacking
                # comment) or the inline chat button.
                if "widgets/chat-widget.js" in html_content or "binaapp-inline-chat-btn" in html_content:
                    results["skipped"] += 1
                    continue

                # Inject chat widget
                updated_html = inject_chat_widget_if_needed(
                    html_content, website_id, api_url=api_url
                )

                # Upload updated HTML to storage
                public_url = await storage_service.upload_website(
                    user_id=user_id,
                    subdomain=subdomain,
                    html_content=updated_html
                )

                # Update HTML content in database
                await supabase_service.update_website(website_id, {
                    "html_content": updated_html,
                    "updated_at": datetime.utcnow().isoformat()
                })

                results["updated"] += 1
                logger.info(f"✅ Republished {subdomain}.binaapp.my with chat widget")

            except Exception as e:
                error_msg = f"Failed to republish {subdomain}: {str(e)}"
                results["errors"].append(error_msg)
                logger.error(f"❌ {error_msg}")

        logger.info(f"📊 Republish complete: {results['updated']}/{results['total']} updated, {results['skipped']} skipped, {len(results['errors'])} errors")

        return {
            "message": f"Republish complete: {results['updated']} updated, {results['skipped']} already had widget",
            **results
        }

    except Exception as e:
        logger.error(f"❌ Republish all failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to republish websites: {str(e)}"
        )
