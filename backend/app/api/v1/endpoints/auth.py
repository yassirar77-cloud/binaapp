"""
Authentication Endpoints
Handles user registration, login, and authentication
"""

import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, status, Depends, Request
from loguru import logger
from app.core.pii import mask_email

from app.models.schemas import (
    UserCreate,
    UserLogin,
    VerifyEmailRequest,
    ChangeEmailRequest,
)
from app.services.supabase_client import supabase_service
from app.services.email_service import email_service
from app.core.config import settings
from app.core.security import create_access_token, get_current_user, decode_token_for_refresh
from app.core.admin import require_admin
from app.core.verification import generate_code, hash_code, verify_code
from app.core.rate_limit import Limit, client_address, enforce

router = APIRouter()


async def _issue_verification_code(user_id: str, email: str, full_name: str = None) -> bool:
    """
    Generate a fresh 6-digit code, persist its hash, and email it.

    Returns whether the email was actually dispatched. Callers decide how to
    react: /register treats False as fatal and rolls back (see register), while
    /resend-verification reports it and lets the user try again.
    """
    code = generate_code()
    ttl = settings.EMAIL_VERIFICATION_CODE_TTL_MINUTES
    expires_at = (datetime.utcnow() + timedelta(minutes=ttl)).isoformat()

    stored = await supabase_service.create_verification_code(
        user_id=user_id,
        code_hash=hash_code(user_id, code),
        expires_at_iso=expires_at,
    )
    if not stored:
        logger.error(f"Failed to store verification code for {mask_email(email)}")
        return False

    sent = await email_service.send_verification_code(
        user_email=email,
        user_name=full_name or (email.split("@")[0] if email else ""),
        code=code,
        ttl_minutes=ttl,
    )
    if not sent:
        logger.warning(f"Verification code stored but email send failed for {mask_email(email)}")
    return sent


# Every registration and every resend sends an email. Without a server-side
# cap, a script could burn the mail quota, after which registration fails
# for everyone (it is rolled back when the code email cannot be sent). The
# per-address cap is generous because mobile carriers put many real people
# behind one address.
register_address_limit = Limit("register-address", cap=30, window_seconds=600)
resend_user_limit = Limit("resend-verification-user", cap=5, window_seconds=600)
change_email_user_limit = Limit("change-email-user", cap=5, window_seconds=3600)


@router.post("/register", response_model=dict, status_code=status.HTTP_201_CREATED)
async def register(user_data: UserCreate, request: Request):
    """
    Register a new user.

    Flow:
    1. Create auth user via Supabase Admin API (bypasses RLS)
    2. The handle_new_user Postgres trigger (migration 035) creates the
       profiles row AND an active 'free' subscription automatically.
    3. Return JWT token

    The backend does NOT insert into profiles itself. Doing so collided with
    the trigger-created row on the primary key (409), which used to trigger a
    rollback (auth user deleted) and surface as a 500 on signup.
    """
    enforce((register_address_limit, client_address(request)))
    try:
        # STEP 1: Create user in Supabase Auth using Admin API.
        # full_name is passed as user_metadata; the trigger reads
        # raw_user_meta_data->>'full_name' to populate profiles.full_name.
        response = await supabase_service.create_user(
            email=user_data.email,
            password=user_data.password,
            full_name=user_data.full_name
        )

        if response and response.get("error") == "email_exists":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "E-mel ini sudah berdaftar. Sila log masuk. / "
                    "This email is already registered. Please log in."
                ),
            )

        if not response or not response.get("user"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pendaftaran gagal. Sila cuba lagi. / Registration failed. Please try again."
            )

        user = response["user"]
        user_id = user.get("id")
        user_email = user.get("email")

        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to create user - no user ID returned"
            )

        # NOTE: the profiles row and the active 'free' subscription are both
        # created by the on_auth_user_created trigger (migration 035). The
        # backend no longer inserts into profiles — that INSERT collided with
        # the trigger-created row on the primary key (409) and caused signup to
        # 500. If we ever collect profile fields the trigger doesn't set (e.g.
        # phone, business_name), do an UPDATE on profiles here — never an
        # INSERT, which would conflict with the trigger-created row.

        # Record where this signup came from (migration 067). Best-effort:
        # save_signup_attribution never raises, so a missing column or a DB
        # hiccup cannot fail the registration.
        from app.services.marketing_attribution import save_signup_attribution
        await save_signup_attribution(user_id, user_data.attribution)

        # STEP 2: Create JWT token.
        # The account starts UNVERIFIED (profiles.email_verified defaults to
        # false via migration 045). We still issue the JWT so the user can log
        # in and use the builder immediately — verification is only required
        # before publishing or paying (enforced by require_verified_email).
        access_token = create_access_token(
            data={
                "sub": user_id,
                "email": user_email
            }
        )

        # STEP 3: Send the 6-digit verification code.
        #
        # FAIL-FAST: when verification is enabled, the code email is part of a
        # working registration — if it cannot be sent (SMTP misconfigured or
        # down), we must NOT hand back a cheerful "success" for an account that
        # can never publish or pay. Instead we roll back the just-created auth
        # user (freeing the email) and return a clear error so the user can
        # retry. This is the safeguard against the silent-stuck-account case:
        # without working email, every new signup would otherwise dead-end.
        email_sent = False
        if settings.EMAIL_VERIFICATION_ENABLED:
            try:
                email_sent = await _issue_verification_code(
                    user_id=user_id,
                    email=user_email,
                    full_name=user_data.full_name,
                )
            except Exception as e:
                logger.error(f"Verification code issuance failed for {mask_email(user_email)}: {e}")
                email_sent = False

            if not email_sent:
                logger.error(
                    f"Rolling back registration for {user_email}: verification "
                    f"email could not be sent (check SMTP_USER / SMTP_PASSWORD)."
                )
                await supabase_service.delete_user(user_id)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=(
                        "Kami tidak dapat menghantar e-mel pengesahan anda sekarang. "
                        "Sila cuba lagi sebentar lagi. / We couldn't send your "
                        "verification email right now. Please try again shortly."
                    ),
                )

        logger.info(f"✅ User registered successfully: {mask_email(user_email)} (verification email sent: {email_sent})")

        return {
            "message": "User registered successfully",
            "access_token": access_token,
            "token_type": "bearer",
            "email_verified": False,
            "verification_required": settings.EMAIL_VERIFICATION_ENABLED,
            "verification_email_sent": email_sent,
            "user": {
                "id": user_id,
                "email": user_email,
                "full_name": user_data.full_name,
                "email_verified": False
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Registration error: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )


@router.post("/login", response_model=dict)
async def login(credentials: UserLogin):
    """
    Login user and return access token
    """
    try:
        # Sign in with Supabase
        response = await supabase_service.sign_in(
            email=credentials.email,
            password=credentials.password
        )

        if not response or not response.get("user"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials"
            )

        user = response["user"]
        user_id = user.get("id")
        user_email = user.get("email")

        if not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials"
            )

        # Create JWT token
        access_token = create_access_token(
            data={
                "sub": user_id,
                "email": user_email
            }
        )

        logger.info(f"User logged in: {mask_email(user_email)}")

        return {
            "message": "Login successful",
            "access_token": access_token,
            "token_type": "bearer",
            "user": {
                "id": user_id,
                "email": user_email
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Login error: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )


@router.post("/verify-email", response_model=dict)
async def verify_email(
    payload: VerifyEmailRequest,
    current_user: dict = Depends(get_current_user)
):
    """
    Confirm the authenticated user's email with the 6-digit code.

    Requires the user's own JWT (so a code can only be redeemed by the account
    it was issued to). On success, flips profiles.email_verified = true, which
    unlocks publish + payment.
    """
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token - please login again"
        )

    # Already verified? Idempotent success.
    if await supabase_service.is_email_verified(user_id):
        return {"message": "Email already verified", "email_verified": True}

    record = await supabase_service.get_active_verification_code(user_id)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tiada kod aktif. Sila minta kod baharu. / No active code. Please request a new one.",
        )

    # Expiry check.
    expires_at = record.get("expires_at")
    try:
        exp_dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        expired = datetime.now(exp_dt.tzinfo) >= exp_dt
    except Exception:
        expired = False
    if expired:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kod telah tamat tempoh. Sila minta kod baharu. / Code expired. Please request a new one.",
        )

    # Attempt-limit check (prevents brute force on the 6-digit space).
    attempts = int(record.get("attempts") or 0)
    if attempts >= settings.EMAIL_VERIFICATION_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Terlalu banyak percubaan. Sila minta kod baharu. / Too many attempts. Please request a new one.",
        )

    # Validate the submitted code.
    if not verify_code(user_id, payload.code, record.get("code_hash", "")):
        await supabase_service.increment_verification_attempts(record["id"], attempts + 1)
        remaining = max(0, settings.EMAIL_VERIFICATION_MAX_ATTEMPTS - (attempts + 1))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Kod tidak sah. Percubaan berbaki: {remaining}. / Invalid code. Attempts left: {remaining}.",
        )

    # Success: consume the code and mark verified.
    await supabase_service.consume_verification_code(record["id"])
    marked = await supabase_service.mark_email_verified(user_id)
    if not marked:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal mengemas kini status pengesahan. / Failed to update verification status.",
        )

    # Pay out the referral this account signed up with, if any. Done here
    # rather than at registration so it only counts for a real inbox.
    # apply_signup_referral never raises.
    from app.services.referral_service import referral_service
    await referral_service.apply_signup_referral(user_id)

    logger.info(f"✅ Email verified for user: {mask_email(email)}")
    return {"message": "Email verified successfully", "email_verified": True}


@router.post("/resend-verification", response_model=dict)
async def resend_verification(current_user: dict = Depends(get_current_user)):
    """
    Re-issue and resend a verification code to the authenticated user.

    Invalidates any previous code. No-op (success) if already verified.
    """
    user_id = current_user.get("sub") or current_user.get("id")
    email = current_user.get("email")

    if not user_id or not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token - please login again"
        )

    if await supabase_service.is_email_verified(user_id):
        return {"message": "Email already verified", "email_verified": True}

    enforce(
        (resend_user_limit, str(user_id)),
        message="Terlalu banyak permintaan kod. Sila cuba lagi dalam beberapa minit.",
    )
    sent = await _issue_verification_code(user_id=user_id, email=email)
    return {
        "message": "Verification code sent" if sent else "Could not send verification email, please try again",
        "email_verified": False,
        "verification_email_sent": sent,
    }


@router.post("/change-email", response_model=dict)
async def change_email(
    payload: ChangeEmailRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Correct the email of an account that has not been verified yet.

    Someone who mistypes their address at signup never receives the code
    (the mail bounces), and the mistyped address stays taken, so without
    this they are stuck. Only unverified accounts may use it: once an
    address is proven, changing it would need proof of the new one first.

    Moves the account to the new address, emails a fresh code there and
    returns a new token carrying the new address.
    """
    user_id = current_user.get("sub") or current_user.get("id")
    old_email = (current_user.get("email") or "").strip().lower()
    new_email = str(payload.email).strip().lower()

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token - please login again"
        )

    if await supabase_service.is_email_verified(user_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "E-mel ini sudah disahkan dan tidak boleh ditukar di sini. / "
                "This email is already verified and cannot be changed here."
            ),
        )

    if new_email == old_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ini e-mel yang sama. Sila masukkan e-mel yang betul. / That is the same email.",
        )

    enforce(
        (change_email_user_limit, str(user_id)),
        message="Terlalu banyak pertukaran e-mel. Sila cuba lagi kemudian.",
    )

    result = await supabase_service.update_user_email(user_id, new_email)
    if not result.get("ok"):
        if result.get("error") == "email_exists":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "E-mel ini sudah berdaftar. Sila log masuk. / "
                    "This email is already registered. Please log in."
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal menukar e-mel. Sila cuba lagi. / Could not change the email. Please try again.",
        )

    sent = False
    if settings.EMAIL_VERIFICATION_ENABLED:
        try:
            sent = await _issue_verification_code(user_id=user_id, email=new_email)
        except Exception as e:
            logger.error(f"Verification code issuance failed for {mask_email(new_email)}: {e}")

    logger.info(f"✅ Email changed for unverified user {user_id}: {mask_email(old_email)} -> {mask_email(new_email)} (code sent: {sent})")

    return {
        "message": "Email updated",
        "access_token": create_access_token(data={"sub": user_id, "email": new_email}),
        "token_type": "bearer",
        "email": new_email,
        "email_verified": False,
        "verification_email_sent": sent,
    }


@router.get("/me", response_model=dict)
async def get_current_user_info(current_user: dict = Depends(get_current_user)):
    """
    Get current authenticated user information
    """
    try:
        user_id = current_user.get("sub")

        # Get user details from Supabase
        user = await supabase_service.get_user(user_id)

        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found"
            )

        # Subscription, website count and email verification status (which
        # gates publish + pay): three independent reads, asked together.
        # The count is a count: reading the rows pulled every site's full
        # HTML (8 seconds for an account with many sites).
        subscription, websites_count, email_verified = await asyncio.gather(
            supabase_service.get_user_subscription(user_id),
            supabase_service.count_user_websites(user_id),
            supabase_service.is_email_verified(user_id),
        )

        return {
            "id": user_id,
            "email": user.email,
            "full_name": user.user_metadata.get("full_name"),
            "subscription_tier": subscription.get("tier") if subscription else "free",
            "websites_count": websites_count,
            "email_verified": email_verified
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting user info: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get user information"
        )


@router.get("/me/admin", response_model=dict)
async def get_admin_access(_admin: dict = Depends(require_admin)):
    """
    Whether the signed-in user is an admin: 200 if so, 401 without a valid
    token, 403 for any other account.

    This is what the founder sign-in page asks. It replaces a password that
    was compiled into the page's JavaScript, where anyone could read it.
    """
    return {"admin": True}


@router.post("/logout")
async def logout(current_user: dict = Depends(get_current_user)):
    """
    Logout user (client should discard token)
    """
    logger.info(f"User logged out: {mask_email(current_user.get('email'))}")

    return {
        "message": "Logged out successfully"
    }


@router.post("/refresh", response_model=dict)
async def refresh_token(request: Request):
    """
    Refresh an authentication token.

    Accepts an expired (but valid signature) token and returns a new token.
    This allows users to stay logged in without re-entering credentials.

    The token must have a valid signature - only the expiration is ignored.
    """
    # Get authorization header
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authorization header"
        )

    token = auth_header.replace("Bearer ", "")

    # Decode the token (allows expired but requires valid signature)
    payload = decode_token_for_refresh(token)

    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token - please login again"
        )

    user_id = payload.get("sub")
    email = payload.get("email")

    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload - please login again"
        )

    # Create a new token with the same claims
    new_token = create_access_token(
        data={
            "sub": user_id,
            "email": email
        }
    )

    logger.info(f"Token refreshed for user: {mask_email(email)}")

    return {
        "message": "Token refreshed successfully",
        "access_token": new_token,
        "token_type": "bearer",
        "user": {
            "id": user_id,
            "email": email
        }
    }
