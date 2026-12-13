"""
BinaApp Chat System - Real-time messaging for delivery orders
Supports WebSocket for instant messaging between customers, owners, and riders
"""

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException, UploadFile, File, Form, Depends, Request
from fastapi.concurrency import run_in_threadpool
from typing import Any, Dict, List, Optional
from pydantic import BaseModel
from datetime import datetime
import json
import uuid
import os
import re
import logging
import cloudinary
import cloudinary.uploader

from app.core import scoped_access, upload_safety
from app.core.rate_limit import DistinctLimit, Limit, client_address, enforce, enforce_distinct, scope_key
from app.core.security import get_current_user, get_optional_current_user
from app.services import chat_roles

router = APIRouter()
logger = logging.getLogger(__name__)

# Configure Cloudinary
CLOUDINARY_CLOUD_NAME = os.getenv("CLOUDINARY_CLOUD_NAME", "")
CLOUDINARY_API_KEY = os.getenv("CLOUDINARY_API_KEY", "")
CLOUDINARY_API_SECRET = os.getenv("CLOUDINARY_API_SECRET", "")

if CLOUDINARY_CLOUD_NAME and CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET:
    cloudinary.config(
        cloud_name=CLOUDINARY_CLOUD_NAME,
        api_key=CLOUDINARY_API_KEY,
        api_secret=CLOUDINARY_API_SECRET
    )


# =====================================================
# CONNECTION MANAGER FOR WEBSOCKETS
# =====================================================

class ConnectionManager:
    """Manages WebSocket connections for real-time chat"""

    def __init__(self):
        # {conversation_id: {user_key: WebSocket}}
        self.active_connections: Dict[str, Dict[str, WebSocket]] = {}

    async def connect(self, websocket: WebSocket, conversation_id: str, user_key: str):
        """Accept WebSocket connection and add to active connections"""
        await websocket.accept()
        self.join(websocket, conversation_id, user_key)

    def join(self, websocket: WebSocket, conversation_id: str, user_key: str):
        """Start delivering a conversation's messages to an accepted socket"""
        if conversation_id not in self.active_connections:
            self.active_connections[conversation_id] = {}
        self.active_connections[conversation_id][user_key] = websocket
        logger.info(f"[Chat] {user_key} connected to conversation {conversation_id}")

    def disconnect(self, conversation_id: str, user_key: str, websocket: Optional[WebSocket] = None):
        """Remove WebSocket connection (only its own entry when the socket is given)"""
        if conversation_id in self.active_connections:
            current = self.active_connections[conversation_id].get(user_key)
            if websocket is None or current is websocket:
                self.active_connections[conversation_id].pop(user_key, None)
            if not self.active_connections[conversation_id]:
                del self.active_connections[conversation_id]
        logger.info(f"[Chat] {user_key} disconnected from conversation {conversation_id}")

    async def send_to_conversation(self, conversation_id: str, message: dict, exclude_user: str = None):
        """Broadcast message to all users in a conversation"""
        if conversation_id in self.active_connections:
            disconnected = []
            for user_key, websocket in self.active_connections[conversation_id].items():
                if user_key != exclude_user:
                    try:
                        await websocket.send_json(message)
                    except Exception as e:
                        logger.warning(f"[Chat] Failed to send to {user_key}: {e}")
                        disconnected.append(user_key)

            # Clean up disconnected users
            for user_key in disconnected:
                self.active_connections[conversation_id].pop(user_key, None)

    async def send_to_user(self, conversation_id: str, user_key: str, message: dict):
        """Send message to a specific user in a conversation"""
        if conversation_id in self.active_connections:
            websocket = self.active_connections[conversation_id].get(user_key)
            if websocket:
                try:
                    await websocket.send_json(message)
                except Exception as e:
                    logger.warning(f"[Chat] Failed to send to {user_key}: {e}")

    def get_online_users(self, conversation_id: str) -> List[str]:
        """Get list of online users in a conversation"""
        if conversation_id in self.active_connections:
            return list(self.active_connections[conversation_id].keys())
        return []


# Global connection manager instance
manager = ConnectionManager()


# =====================================================
# PYDANTIC MODELS
# =====================================================

class CreateConversationRequest(BaseModel):
    order_id: Optional[str] = None
    website_id: str
    customer_name: str
    customer_phone: str


class SendMessageRequest(BaseModel):
    conversation_id: str
    sender_type: str  # customer, owner, rider, system
    sender_id: str
    sender_name: Optional[str] = None  # Optional - not stored in DB
    message_type: str = "text"  # text, image, location, payment, status, voice
    message_text: Optional[str] = None
    media_url: Optional[str] = None
    metadata: Optional[dict] = None


class MarkReadRequest(BaseModel):
    conversation_id: str
    user_type: str  # customer, owner, rider


class UpdateLocationRequest(BaseModel):
    rider_id: str
    order_id: str
    latitude: float
    longitude: float
    accuracy: Optional[float] = None
    heading: Optional[float] = None
    speed: Optional[float] = None


# =====================================================
# PHONE-BASED CHAT MODELS (Simplified)
# =====================================================

class ConversationCreate(BaseModel):
    website_id: str
    customer_name: str
    customer_phone: str


class MessageCreate(BaseModel):
    conversation_id: str
    sender_type: str  # 'customer' or 'restaurant'
    sender_name: Optional[str] = None  # Optional - not stored in DB
    message_text: str


# =====================================================
# HELPER FUNCTIONS
# =====================================================

def get_supabase():
    """Get Supabase client"""
    from supabase import create_client

    SUPABASE_URL = os.getenv("SUPABASE_URL", "")
    SUPABASE_KEY = (
        os.getenv("SUPABASE_SERVICE_KEY") or
        os.getenv("SUPABASE_SERVICE_ROLE_KEY") or
        os.getenv("SUPABASE_KEY") or
        os.getenv("SUPABASE_ANON_KEY") or
        ""
    )

    if not SUPABASE_URL or not SUPABASE_KEY:
        raise HTTPException(status_code=500, detail="Supabase not configured")

    return create_client(SUPABASE_URL, SUPABASE_KEY)


def _extract_missing_column(err: object) -> Optional[str]:
    """
    Best-effort parsing for PostgREST missing-column errors.
    Handles dict-like errors and stringified errors.
    """
    try:
        if isinstance(err, dict):
            msg = str(err.get("message") or err.get("details") or err)
        else:
            msg = str(err)
    except Exception:
        return None

    # Typical: column "is_read" of relation "chat_messages" does not exist
    # Also seen: column chat_messages.message_type does not exist
    if "column " in msg and "does not exist" in msg:
        try:
            fragment = msg.split("column ", 1)[1].split("does not exist", 1)[0].strip()
        except Exception:
            return None

        if " of relation" in fragment:
            fragment = fragment.split(" of relation", 1)[0].strip()

        fragment = fragment.strip('"')
        if "." in fragment:
            fragment = fragment.split(".")[-1]

        return fragment or None

    return None


def _insert_with_column_fallback(supabase, table: str, row: dict, max_retries: int = 6):
    """
    Insert with automatic removal of unknown columns.
    This makes chat endpoints compatible with multiple schema versions.
    Handles both old-style error attributes and new-style exceptions.
    """
    data = dict(row)
    last_error = None

    for _ in range(max_retries):
        try:
            result = supabase.table(table).insert(data).execute()
            # Old-style: check for error attribute
            err = getattr(result, "error", None)
            if result.data:
                return result
            if not err:
                return result

            missing = _extract_missing_column(err)
            if missing and missing in data:
                logger.warning(f"[Chat] {table} insert: missing column '{missing}', retrying without it")
                data.pop(missing, None)
                continue

            return result

        except Exception as e:
            # New-style: Supabase client raises exceptions
            last_error = e
            error_msg = str(e)
            logger.warning(f"[Chat] {table} insert exception: {error_msg}")

            missing = _extract_missing_column(error_msg)
            if missing and missing in data:
                logger.warning(f"[Chat] {table} insert: missing column '{missing}', retrying without it")
                data.pop(missing, None)
                continue

            # Not a missing column error, re-raise
            raise

    # Final attempt after all retries
    try:
        return supabase.table(table).insert(data).execute()
    except Exception as e:
        logger.error(f"[Chat] {table} insert failed after retries: {e}")
        raise


CHAT_MESSAGE_COLUMNS = [
    "id",
    "conversation_id",
    "message_text",
    "content",
    "message",
    "sender_type",
    "message_type",
    "media_url",
    "metadata",
    "is_read",
    "created_at",
]

CHAT_MESSAGE_MISSING_COLUMNS = set()


def _normalize_message_row(row: dict) -> dict:
    message_text = row.get("message_text") or row.get("content") or row.get("message") or ""
    row["message_text"] = message_text

    if not row.get("message_type"):
        row["message_type"] = "text"

    if "media_url" not in row:
        row["media_url"] = None

    if "metadata" not in row:
        row["metadata"] = None

    if "is_read" not in row:
        row["is_read"] = False

    return row


def _fetch_chat_messages(
    supabase,
    conversation_id: str,
    order_desc: bool = False,
    limit: Optional[int] = None
) -> List[dict]:
    """
    Fetch chat messages with schema-aware column fallback.
    """
    columns = [col for col in CHAT_MESSAGE_COLUMNS if col not in CHAT_MESSAGE_MISSING_COLUMNS]
    if not columns:
        return []

    max_retries = max(1, len(columns))
    for _ in range(max_retries):
        select_cols = ", ".join(columns)
        query = supabase.table("chat_messages").select(select_cols).eq(
            "conversation_id", conversation_id
        ).order("created_at", desc=order_desc)
        if limit is not None:
            query = query.limit(limit)

        try:
            result = query.execute()
        except Exception as err:
            missing = _extract_missing_column(err)
            if missing and missing in columns:
                CHAT_MESSAGE_MISSING_COLUMNS.add(missing)
                columns = [col for col in columns if col != missing]
                logger.warning(f"[Chat] chat_messages select: missing column '{missing}', retrying without it")
                continue
            raise

        err = getattr(result, "error", None)
        if err:
            missing = _extract_missing_column(err)
            if missing and missing in columns:
                CHAT_MESSAGE_MISSING_COLUMNS.add(missing)
                columns = [col for col in columns if col != missing]
                logger.warning(f"[Chat] chat_messages select: missing column '{missing}', retrying without it")
                continue
            raise HTTPException(status_code=500, detail=str(err))

        messages = result.data or []
        return [_normalize_message_row(dict(msg)) for msg in messages]

    return []

# =====================================================
# REST API ENDPOINTS
# =====================================================

# Starting conversations: a page visitor opens a handful at most. Counted
# per restaurant and address together, so the visitors of one restaurant
# do not use up another's allowance when they share an address; the
# address alone has a wider ceiling.
conversation_start_limit = Limit("chat-conversation-start", cap=20, window_seconds=3600)
conversation_start_daily_limit = Limit("chat-conversation-start-day", cap=60, window_seconds=86400)
conversation_start_address_limit = Limit("chat-conversation-start-address", cap=60, window_seconds=3600)
conversation_start_address_daily_limit = Limit("chat-conversation-start-address-day", cap=200, window_seconds=86400)
# Picking a conversation up again by phone number: the same number again
# is free, walking through numbers is not. Kept small per restaurant and
# address, with a ceiling per address across restaurants.
conversation_resume_limit = DistinctLimit("chat-conversation-resume", cap=5, window_seconds=600)
conversation_resume_daily_limit = DistinctLimit("chat-conversation-resume-day", cap=30, window_seconds=86400)
conversation_resume_address_limit = DistinctLimit("chat-conversation-resume-address", cap=15, window_seconds=600)
conversation_resume_address_daily_limit = DistinctLimit("chat-conversation-resume-address-day", cap=60, window_seconds=86400)


def _site_scope(request: Request, website_id: Any) -> str:
    address = client_address(request)
    if chat_roles.is_uuid(website_id):
        return scope_key(site=website_id, ip=address)
    return scope_key(unscoped=address)  # nothing to count under but the address


def _pace_conversation_start(request: Request, website_id: Any = None) -> None:
    address = scope_key(ip=client_address(request))
    enforce((conversation_start_address_limit, address), (conversation_start_address_daily_limit, address))
    site = _site_scope(request, website_id)
    enforce((conversation_start_limit, site), (conversation_start_daily_limit, site))


def _pace_conversation_resume(request: Request, website_id: Any, phone: str) -> None:
    address = scope_key(ip=client_address(request))
    across = scope_key(site=website_id, phone=phone)
    enforce_distinct(
        (conversation_resume_address_limit, address, across),
        (conversation_resume_address_daily_limit, address, across),
    )
    site = _site_scope(request, website_id)
    enforce_distinct((conversation_resume_limit, site, phone), (conversation_resume_daily_limit, site, phone))


@router.post("/conversations/create")
async def create_conversation(request: CreateConversationRequest, http_request: Request):
    """Create a new chat conversation for an order"""
    import re

    _pace_conversation_start(http_request, request.website_id)
    try:
        supabase = get_supabase()

        # =====================================================
        # CRITICAL: VALIDATE WEBSITE ID (Single Source of Truth)
        # =====================================================
        # GUARD 1: Reject null/empty website IDs
        if not request.website_id or not request.website_id.strip():
            logger.warning("[Chat] REJECTED: Conversation creation with empty website_id")
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "MISSING_WEBSITE_ID",
                    "message": "Website ID is required for conversation creation"
                }
            )

        # GUARD 2: Validate UUID format (fail fast on malformed IDs)
        uuid_pattern = re.compile(
            r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$',
            re.IGNORECASE
        )
        if not uuid_pattern.match(request.website_id.strip()):
            logger.warning(f"[Chat] REJECTED: Invalid UUID format for website_id: {request.website_id[:50]}")
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "INVALID_UUID_FORMAT",
                    "message": "Website ID must be a valid UUID"
                }
            )

        # GUARD 3: Verify website exists in database (AUTHORITATIVE CHECK)
        website_check = supabase.table("websites").select("id, business_name, name").eq(
            "id", request.website_id.strip()
        ).execute()

        if not website_check.data:
            logger.warning(f"[Chat] REJECTED: Website not found in database: {request.website_id}")
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "WEBSITE_NOT_FOUND",
                    "message": "No website found with this ID. Cannot create conversation for non-existent website."
                }
            )

        # Use the CANONICAL ID from database (not user-provided)
        website_row = website_check.data[0]
        canonical_website_id = website_row["id"]
        website_name = website_row.get("business_name") or website_row.get("name") or ""
        logger.info(f"[Chat] Website validated: {canonical_website_id}")

        # =====================================================
        # GENERATE CONVERSATION ID (Server-side only, never client)
        # =====================================================
        conversation_id = str(uuid.uuid4())
        logger.info(f"[Chat] Generated server-side conversation_id: {conversation_id}")

        customer_user_id = f"customer_{request.customer_phone}"

        # Create conversation with VALIDATED website_id
        conv_data = {
            "id": conversation_id,
            "order_id": request.order_id,
            "website_id": canonical_website_id,  # Use canonical DB ID
            "website_name": website_name,
            # Some schema versions require customer_id NOT NULL
            "customer_id": customer_user_id,
            "customer_name": request.customer_name,
            "customer_phone": request.customer_phone,
            "status": "active",
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }

        result = _insert_with_column_fallback(supabase, "chat_conversations", conv_data)

        if not result.data and getattr(result, "error", None):
            logger.error(f"[Chat] Conversation insert error: {result.error}")
            raise HTTPException(status_code=500, detail="Failed to create conversation")

        # Add participants with correct column names
        try:
            supabase.table("chat_participants").insert({
                "conversation_id": conversation_id,
                "user_type": "customer",
                "user_id": customer_user_id,
                "user_name": request.customer_name,
                "is_online": True,
                "created_at": datetime.utcnow().isoformat()
            }).execute()
            logger.info("[Chat] Added customer participant")
        except Exception as part_err:
            logger.warning(f"[Chat] Customer participant insert failed (non-critical): {part_err}")

        try:
            supabase.table("chat_participants").insert({
                "conversation_id": conversation_id,
                "user_type": "owner",
                "user_id": None,
                "user_name": "Pemilik Kedai",
                "is_online": False,
                "created_at": datetime.utcnow().isoformat()
            }).execute()
            logger.info("[Chat] Added owner participant")
        except Exception as part_err:
            logger.warning(f"[Chat] Owner participant insert failed (non-critical): {part_err}")

        # Add system welcome message
        welcome_text = "Perbualan dimulakan. Pemilik kedai akan membalas sebentar lagi."
        try:
            supabase.table("chat_messages").insert({
                "id": str(uuid.uuid4()),
                "conversation_id": conversation_id,
                "sender_type": "system",
                "message_text": welcome_text,
                "message_type": "text",
                "is_read": False,
                "created_at": datetime.utcnow().isoformat()
            }).execute()
        except Exception as msg_err:
            logger.warning(f"[Chat] Welcome message insert failed (non-critical): {msg_err}")

        logger.info(f"[Chat] Created conversation {conversation_id} for website {request.website_id}")

        return {
            "conversation_id": conversation_id,
            "customer_id": customer_user_id,
            "conversation_token": scoped_access.issue_conversation_pass(conversation_id),
            "status": "created"
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Failed to create conversation: {e}")
        raise HTTPException(status_code=500, detail="Failed to create conversation")


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    request: Request,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """Get conversation details and messages"""
    try:
        supabase = get_supabase()
        passes = chat_roles.passes_of(request)
        chat_roles.require_reader(supabase, current_user, conversation_id, passes)

        # Get conversation
        conv = supabase.table("chat_conversations").select("*").eq("id", conversation_id).single().execute()

        if not conv.data:
            raise HTTPException(status_code=404, detail="Conversation not found")

        messages_data = _fetch_chat_messages(supabase, conversation_id, order_desc=False)

        # Get participants
        participants_data = []
        try:
            participants = supabase.table("chat_participants").select("*").eq(
                "conversation_id", conversation_id
            ).execute()
            participants_data = participants.data or []
        except Exception as part_err:
            # Older deployments may not have chat_participants table
            logger.warning(f"[Chat] Participants unavailable (table missing?): {part_err}")

        # Attach delivery order status (used by /chat frontend to gate the rider
        # map to in-transit orders only). Best-effort: a missing order or table
        # mustn't break the conversation fetch.
        conv_payload = dict(conv.data)
        order_id_for_status = conv_payload.get("order_id")
        if order_id_for_status:
            try:
                order_res = supabase.table("delivery_orders").select("status").eq(
                    "id", order_id_for_status
                ).limit(1).execute()
                if order_res.data:
                    conv_payload["order_status"] = order_res.data[0].get("status")
            except Exception as order_err:
                logger.warning(f"[Chat] order_status lookup failed: {order_err}")

        payload = {
            "conversation": conv_payload,
            "messages": messages_data,
            "participants": participants_data
        }
        # A browser that keeps using the chat gets its next pass in time.
        renewed = scoped_access.renewed_conversation_pass(passes, conversation_id)
        if renewed:
            payload["conversation_id"] = conversation_id
            payload["conversation_token"] = renewed
        return payload

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Failed to get conversation: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/conversations")
async def get_conversations(
    website_ids: str = None,
    status: str = None,
    current_user: dict = Depends(get_current_user)
):
    """Get conversations filtered by website_ids (comma-separated) or all if none provided"""
    try:
        supabase = get_supabase()

        # SECURITY: Extract user_id from authenticated token
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=401, detail="User ID not found in token")

        # SECURITY: Get only websites owned by this user
        user_websites = supabase.table("websites").select("id").eq("user_id", user_id).execute()
        if not user_websites.data:
            return {"conversations": []}

        owned_website_ids = [str(w["id"]) for w in user_websites.data]

        # Get conversations without nested query to avoid JOIN issues
        query = supabase.table("chat_conversations").select("*")

        # Filter by multiple website_ids if provided, but ONLY if user owns them
        if website_ids:
            ids_list = [id.strip() for id in website_ids.split(',') if id.strip()]
            # SECURITY: Filter to only websites owned by user
            allowed_ids = [wid for wid in ids_list if wid in owned_website_ids]
            if allowed_ids:
                query = query.in_("website_id", allowed_ids)
                logger.info(f"[Chat] Filtering conversations by website_ids: {allowed_ids}")
            else:
                # User tried to access websites they don't own
                logger.warning(f"[Chat] User {user_id} attempted to access unauthorized websites: {ids_list}")
                return {"conversations": []}
        else:
            # SECURITY: If no filter specified, only show user's websites
            query = query.in_("website_id", owned_website_ids)

        if status:
            query = query.eq("status", status)

        result = query.order("updated_at", desc=True).execute()
        conversations = result.data or []

        # Fetch last message for each conversation separately
        for conv in conversations:
            try:
                # Use canonical message_text for previews
                messages = _fetch_chat_messages(
                    supabase,
                    conv["id"],
                    order_desc=True,
                    limit=10
                )

                # Reverse to get chronological order
                conv["chat_messages"] = list(reversed(messages))
            except Exception as msg_err:
                logger.warning(f"[Chat] Failed to fetch messages for conversation {conv['id']}: {msg_err}")
                conv["chat_messages"] = []

        logger.info(f"[Chat] Retrieved {len(conversations)} conversations")
        return {"conversations": conversations}

    except Exception as e:
        logger.error(f"[Chat] Failed to get conversations: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to load conversations: {str(e)}")


@router.get("/conversations/website/{website_id}")
async def get_website_conversations(
    website_id: str,
    status: str = None,
    current_user: dict = Depends(get_current_user)
):
    """Get all conversations for a single website (owner dashboard) - DEPRECATED: Use /conversations?website_ids=ID instead"""
    try:
        supabase = get_supabase()

        # SECURITY: Extract user_id from authenticated token
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=401, detail="User ID not found in token")

        # SECURITY: Verify user owns this website
        website_check = supabase.table("websites").select("id").eq("id", website_id).eq("user_id", user_id).execute()
        if not website_check.data:
            logger.warning(f"[Chat] User {user_id} attempted to access unauthorized website: {website_id}")
            raise HTTPException(
                status_code=403,
                detail="Access denied: You don't own this website"
            )

        # Get conversations without nested query to avoid JOIN issues
        query = supabase.table("chat_conversations").select("*").eq("website_id", website_id)

        if status:
            query = query.eq("status", status)

        result = query.order("updated_at", desc=True).execute()
        conversations = result.data or []

        # Fetch last message for each conversation separately
        for conv in conversations:
            try:
                # Use canonical message_text for previews
                messages = _fetch_chat_messages(
                    supabase,
                    conv["id"],
                    order_desc=True,
                    limit=10
                )

                # Reverse to get chronological order
                conv["chat_messages"] = list(reversed(messages))
            except Exception as msg_err:
                logger.warning(f"[Chat] Failed to fetch messages for conversation {conv['id']}: {msg_err}")
                conv["chat_messages"] = []

        logger.info(f"[Chat] Retrieved {len(conversations)} conversations for website {website_id}")
        return {"conversations": conversations}

    except Exception as e:
        logger.error(f"[Chat] Failed to get website conversations: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to load conversations: {str(e)}")


@router.get("/conversations/order/{order_id}")
async def get_conversation_by_order(
    order_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Conversation of an order, for the restaurant that owns it"""
    try:
        supabase = get_supabase()
        if not chat_roles.is_uuid(order_id):
            return {"conversation": None, "exists": False}

        # Check if conversation exists
        result = supabase.table("chat_conversations").select("*").eq("order_id", order_id).execute()
        owned = [
            row for row in (result.data or [])
            if chat_roles.owns_website(supabase, current_user, row.get("website_id"))
        ]

        if owned:
            conversation = owned[0]
            # Backfill customer_id for legacy rows (customer_id not stored in DB)
            if not conversation.get("customer_id") and conversation.get("customer_phone"):
                conversation["customer_id"] = f"customer_{conversation['customer_phone']}"
            return {"conversation": conversation, "exists": True}

        return {"conversation": None, "exists": False}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Failed to get conversation by order: {e}")
        raise HTTPException(status_code=500, detail="Failed to load conversation")


chat_message_limit = Limit("chat-message", cap=30, window_seconds=60)
chat_message_daily_limit = Limit("chat-message-day", cap=600, window_seconds=86400)
# Per address, across conversations: customers of several restaurants can
# share one address, so this ceiling is wider than one conversation's.
chat_message_address_limit = Limit("chat-message-address", cap=120, window_seconds=60)
chat_message_address_daily_limit = Limit("chat-message-address-day", cap=3000, window_seconds=86400)


def _pace_chat_message(connection, conversation_id: Any) -> None:
    """Messages from callers without a login are paced per conversation,
    under a wider ceiling per address. Callers have already checked that
    the conversation exists."""
    address = scope_key(ip=client_address(connection))
    enforce((chat_message_address_limit, address), (chat_message_address_daily_limit, address))
    conversation = scope_key(conversation=conversation_id)
    enforce((chat_message_limit, conversation), (chat_message_daily_limit, conversation))


def _as_customer_message(request: SendMessageRequest) -> SendMessageRequest:
    """What a customer may put in a typed message: text only. Photos and
    payment proofs go through the upload routes, which build the message
    themselves."""
    return request.model_copy(update={
        "sender_type": chat_roles.CUSTOMER,
        "message_type": "text",
        "media_url": None,
        "metadata": None,
    })


@router.post("/messages/send")
async def send_message(
    request: SendMessageRequest,
    http_request: Request,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """Send a message via REST API"""
    role = chat_roles.require_role(
        get_supabase(), current_user, request.conversation_id, request.sender_type, chat_roles.passes_of(http_request)
    )
    if role == chat_roles.CUSTOMER:
        _pace_chat_message(http_request, request.conversation_id)
        request = _as_customer_message(request)
    else:
        request = request.model_copy(update={"sender_type": role})
    return await _deliver_message(request)


async def _deliver_message(request: SendMessageRequest):
    """Store a message and tell everyone in the conversation. Callers
    have already settled who the sender is."""
    try:
        supabase = get_supabase()

        message_id = str(uuid.uuid4())

        # Get message text
        message_text = (request.message_text or "").strip()[:chat_roles.MAX_MESSAGE_CHARS]

        # Validate message is not empty
        if not message_text:
            message_text = "Mesej kosong"  # Fallback to prevent NULL constraint violation

        # Save message with correct column names
        insert_row = {
            "id": message_id,
            "conversation_id": request.conversation_id,
            "sender_type": request.sender_type,
            "sender_id": request.sender_id,
            "message_type": request.message_type,
            "message_text": message_text,  # Correct column name
            "is_read": False,
            "created_at": datetime.utcnow().isoformat()
        }

        # Add optional fields only if they have values
        if request.media_url:
            insert_row["media_url"] = request.media_url
        if request.metadata:
            insert_row["metadata"] = json.dumps(request.metadata) if isinstance(request.metadata, dict) else request.metadata

        insert_result = supabase.table("chat_messages").insert(insert_row).execute()
        if not insert_result.data and getattr(insert_result, "error", None):
            logger.error(f"[Chat] Message insert error: {insert_result.error}")
            raise HTTPException(status_code=500, detail="Failed to send message")

        # Best-effort: bump conversation updated_at (some schemas have trigger; some don't)
        try:
            supabase.table("chat_conversations").update({
                "updated_at": datetime.utcnow().isoformat()
            }).eq("id", request.conversation_id).execute()
        except Exception:
            pass

        # WebSocket broadcast payload (UI-compatible)
        message_data = {
            "id": message_id,
            "conversation_id": request.conversation_id,
            "sender_type": request.sender_type,
            "sender_id": request.sender_id,
            "sender_name": request.sender_name,
            "message_type": request.message_type,
            "message_text": message_text,
            "media_url": request.media_url,
            "metadata": request.metadata,
            "is_read": False,
            "created_at": datetime.utcnow().isoformat()
        }

        # Broadcast to WebSocket clients
        await manager.send_to_conversation(
            request.conversation_id,
            {
                "type": "new_message",
                "message": message_data
            }
        )

        logger.info(f"[Chat] Message sent in conversation {request.conversation_id} by {request.sender_type}")

        return {"message_id": message_id, "status": "sent"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Failed to send message: {e}")
        raise HTTPException(status_code=500, detail="Failed to send message")


# ---------------------------------------------------------------------------
# Chat uploads
#
# Customers send photos and payment screenshots from published pages
# without an account, so these routes cannot ask for a login. What they
# can do is refuse anything that is not really an image: the body is read
# under a size limit, the bytes must be a JPEG, PNG or WebP that decodes,
# the stored name and type are chosen here (never the client's), uploads
# are paced per conversation with a wider ceiling per address, and a file
# is only stored for a conversation that exists.
# ---------------------------------------------------------------------------

# Per conversation: what one customer and the restaurant send each other.
chat_upload_limit = Limit("chat-upload", cap=15, window_seconds=600)
chat_upload_daily_limit = Limit("chat-upload-day", cap=80, window_seconds=86400)
# Per address, across conversations: many customers can share one address
# (a mobile carrier, the restaurant's own Wi-Fi), so this is wider.
chat_upload_address_limit = Limit("chat-upload-address", cap=60, window_seconds=600)
chat_upload_address_daily_limit = Limit("chat-upload-address-day", cap=400, window_seconds=86400)
_CONVERSATION_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
UPLOAD_FAILED = "Gambar tidak dapat dimuat naik. Sila cuba lagi."


def _pace_chat_upload(request: Request, conversation_id: Optional[str] = None) -> None:
    address = scope_key(ip=client_address(request))
    enforce((chat_upload_address_limit, address), (chat_upload_address_daily_limit, address))
    if conversation_id and _CONVERSATION_ID_RE.match(str(conversation_id).strip()):
        conversation = scope_key(conversation=conversation_id)
    else:
        # No conversation to count under: the small allowance, per address.
        conversation = scope_key(unscoped=client_address(request))
    enforce((chat_upload_limit, conversation), (chat_upload_daily_limit, conversation))


async def _checked_chat_image(file: UploadFile) -> "tuple[bytes, upload_safety.ImageInfo]":
    try:
        data = await upload_safety.read_limited(file)
        return data, upload_safety.inspect_image(data)
    except upload_safety.UploadRejected as refused:
        raise HTTPException(status_code=refused.status_code, detail=refused.message)


def _require_conversation(conversation_id: str) -> None:
    """404 unless the conversation exists (nothing is stored for a made-up id)."""
    try:
        uuid.UUID(str(conversation_id))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=404, detail="Perbualan tidak dijumpai")
    found = get_supabase().table("chat_conversations").select("id").eq("id", conversation_id).limit(1).execute()
    if not found.data:
        raise HTTPException(status_code=404, detail="Perbualan tidak dijumpai")


async def _store_on_cloudinary(data: bytes, folder: str) -> str:
    result = await run_in_threadpool(
        cloudinary.uploader.upload,
        data,
        folder=folder,
        public_id=upload_safety.random_name(),
        resource_type="image",
        overwrite=False,
    )
    return result.get("secure_url")


@router.post("/messages/upload-image")
async def upload_chat_image(
    request: Request,
    conversation_id: str = Form(...),
    sender_type: str = Form(...),
    sender_id: str = Form(...),
    sender_name: str = Form(...),
    file: UploadFile = File(...),
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """Upload image and send as message"""
    try:
        if not CLOUDINARY_CLOUD_NAME:
            raise HTTPException(status_code=500, detail="Cloudinary not configured")

        _pace_chat_upload(request, conversation_id)
        sender_type = chat_roles.require_role(
            get_supabase(), current_user, conversation_id, sender_type, chat_roles.passes_of(request)
        )
        contents, _info = await _checked_chat_image(file)
        image_url = await _store_on_cloudinary(contents, "binaapp/chat")

        # Send as message
        message_request = SendMessageRequest(
            conversation_id=conversation_id,
            sender_type=sender_type,
            sender_id=sender_id,
            sender_name=sender_name,
            message_type="image",
            message_text="Gambar",
            media_url=image_url
        )

        return await _deliver_message(message_request)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Failed to upload image: {e}")
        raise HTTPException(status_code=500, detail=UPLOAD_FAILED)


@router.post("/chat/messages/upload-image")
async def upload_chat_image_supabase(
    request: Request,
    file: UploadFile = File(...)
):
    """Upload image for chat message to Supabase storage"""
    try:
        _pace_chat_upload(request)

        # The bytes decide what the file is (max 5MB here, as before).
        try:
            content = await upload_safety.read_limited(file, limit=5 * 1024 * 1024)
        except upload_safety.UploadRejected:
            raise HTTPException(
                status_code=400,
                detail="File too large. Max 5MB"
            )
        try:
            info = upload_safety.inspect_image(content)
        except upload_safety.UploadRejected:
            raise HTTPException(
                status_code=400,
                detail="Only image files allowed"
            )

        # Name, extension and content type are chosen here, not by the client.
        unique_filename = f"chat_{uuid.uuid4()}.{info.extension}"

        # Get Supabase client
        supabase = get_supabase()

        # Upload to Supabase Storage
        supabase.storage.from_('chat-images').upload(
            path=unique_filename,
            file=content,
            file_options={
                'content-type': info.mime,
                'cache-control': '3600'
            }
        )

        # Get public URL
        public_url = supabase.storage.from_('chat-images').get_public_url(unique_filename)

        return {
            "success": True,
            "url": public_url,
            "filename": unique_filename
        }

    except HTTPException:
        raise
    except Exception as e:
        print(f"[Chat] Upload error: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=UPLOAD_FAILED)


@router.post("/messages/upload-payment")
async def upload_payment_proof(
    request: Request,
    conversation_id: str = Form(...),
    sender_id: str = Form(...),
    sender_name: str = Form(...),
    order_id: str = Form(...),
    amount: float = Form(0),
    file: UploadFile = File(...)
):
    """Upload payment proof"""
    try:
        if not CLOUDINARY_CLOUD_NAME:
            raise HTTPException(status_code=500, detail="Cloudinary not configured")

        _pace_chat_upload(request, conversation_id)
        _require_conversation(conversation_id)
        chat_roles.require_role(
            get_supabase(), None, conversation_id, chat_roles.CUSTOMER, chat_roles.passes_of(request)
        )
        contents, _info = await _checked_chat_image(file)
        image_url = await _store_on_cloudinary(contents, "binaapp/payments")

        # Send as payment message
        message_request = SendMessageRequest(
            conversation_id=conversation_id,
            sender_type="customer",
            sender_id=sender_id,
            sender_name=sender_name,
            message_type="payment",
            message_text="Bukti Pembayaran",
            media_url=image_url,
            metadata={
                "order_id": order_id,
                "amount": amount,
                "status": "pending_verification"
            }
        )

        return await _deliver_message(message_request)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Failed to upload payment proof: {e}")
        raise HTTPException(status_code=500, detail=UPLOAD_FAILED)


@router.post("/messages/mark-read")
async def mark_messages_read(
    request: MarkReadRequest,
    http_request: Request,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """Mark all messages in conversation as read for a user type"""
    role = chat_roles.require_role(
        get_supabase(), current_user, request.conversation_id, request.user_type, chat_roles.passes_of(http_request)
    )
    return await _mark_read(MarkReadRequest(conversation_id=request.conversation_id, user_type=role))


async def _mark_read(request: MarkReadRequest):
    try:
        supabase = get_supabase()

        # Update messages not sent by this user type (schema-compatible: is_read/read_at may not exist)
        try:
            update_result = supabase.table("chat_messages").update({
                "is_read": True,
                "read_at": datetime.utcnow().isoformat()
            }).eq("conversation_id", request.conversation_id).neq(
                "sender_type", request.user_type
            ).execute()
            if getattr(update_result, "error", None):
                missing = _extract_missing_column(update_result.error)
                if missing in {"is_read", "read_at"}:
                    logger.warning(f"[Chat] mark-read skipped: {update_result.error}")
        except Exception as upd_err:
            logger.warning(f"[Chat] mark-read skipped/failed: {upd_err}")

        # Reset unread count for this user type
        update_data = {}
        if request.user_type == "customer":
            update_data["unread_customer"] = 0
        elif request.user_type == "owner":
            update_data["unread_owner"] = 0
        elif request.user_type == "rider":
            update_data["unread_rider"] = 0

        if update_data:
            # Columns may not exist in older schema; ignore if so
            try:
                result = supabase.table("chat_conversations").update(update_data).eq(
                    "id", request.conversation_id
                ).execute()
                if getattr(result, "error", None):
                    missing = _extract_missing_column(result.error)
                    if missing and missing in update_data:
                        logger.warning(f"[Chat] unread reset skipped: {result.error}")
            except Exception as conv_upd_err:
                logger.warning(f"[Chat] unread reset skipped/failed: {conv_upd_err}")

        # Notify other users
        await manager.send_to_conversation(
            request.conversation_id,
            {
                "type": "messages_read",
                "user_type": request.user_type
            }
        )

        return {"status": "marked_read"}

    except Exception as e:
        logger.error(f"[Chat] Failed to mark messages read: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/messages/{message_id}/verify-payment")
async def verify_payment(
    message_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Owner verifies a payment proof message.

    Ownership chain: message -> conversation -> website -> user. The caller
    must own the website that the message's conversation belongs to.
    """
    try:
        # Validate UUID up-front so a malformed path param returns a clean 404
        # instead of a Postgres `22P02` leak from the DB layer.
        try:
            uuid.UUID(message_id)
        except (ValueError, AttributeError):
            raise HTTPException(status_code=404, detail="Mesej tidak dijumpai")

        supabase = get_supabase()
        user_id = current_user.get("sub") or current_user.get("id")
        if not user_id:
            raise HTTPException(status_code=401, detail="User ID not found in token")

        # 1. Fetch the message
        msg_res = supabase.table("chat_messages").select("*").eq("id", message_id).execute()
        if not msg_res.data:
            raise HTTPException(status_code=404, detail="Mesej tidak dijumpai")
        msg = msg_res.data[0]

        if msg.get("message_type") != "payment":
            raise HTTPException(status_code=400, detail="Mesej ini bukan bukti pembayaran")

        # 2. Verify ownership: message -> conversation -> website -> user
        conv_res = supabase.table("chat_conversations").select("website_id, order_id").eq(
            "id", msg["conversation_id"]
        ).execute()
        if not conv_res.data:
            raise HTTPException(status_code=404, detail="Perbualan tidak dijumpai")

        website_id = conv_res.data[0].get("website_id")
        web_res = supabase.table("websites").select("user_id").eq("id", website_id).execute()
        if not web_res.data or web_res.data[0].get("user_id") != user_id:
            raise HTTPException(status_code=403, detail="Tidak dibenarkan")

        # 3. Idempotency: don't re-verify
        metadata = msg.get("metadata") or {}
        if metadata.get("status") == "verified":
            raise HTTPException(status_code=400, detail="Pembayaran sudah disahkan")

        # 4. Update message metadata
        verified_at = datetime.utcnow().isoformat()
        metadata["status"] = "verified"
        metadata["verified_at"] = verified_at
        metadata["verified_by"] = user_id

        supabase.table("chat_messages").update({"metadata": metadata}).eq(
            "id", message_id
        ).execute()

        # 5. Insert a system message so both customer + rider see it in the thread
        order_id = conv_res.data[0].get("order_id") or metadata.get("order_id")
        system_text = "Pembayaran disahkan oleh pemilik"
        if order_id:
            system_text = f"{system_text} untuk pesanan #{str(order_id)[:8]}"

        sys_row = {
            "id": str(uuid.uuid4()),
            "conversation_id": msg["conversation_id"],
            "sender_type": "system",
            "sender_name": "Sistem",
            "message_type": "system",
            "message_text": system_text,
            "metadata": {"verified_message_id": message_id},
            "is_read": False,
            "created_at": datetime.utcnow().isoformat(),
        }
        try:
            _insert_with_column_fallback(supabase, "chat_messages", sys_row)
        except Exception as sys_err:
            # Verification still succeeded; the chat just lacks a system message.
            logger.warning(f"[Chat] verify-payment: system message insert failed: {sys_err}")

        # 6. Broadcast to all participants so customer + rider see the flip live
        try:
            await manager.send_to_conversation(
                msg["conversation_id"],
                {
                    "type": "payment_verified",
                    "message_id": message_id,
                    "metadata": metadata,
                },
            )
        except Exception as ws_err:
            logger.warning(f"[Chat] verify-payment: broadcast failed: {ws_err}")

        return {
            "success": True,
            "message_id": message_id,
            "verified_at": verified_at,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] verify-payment failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/rider/update-location")
async def update_rider_location(
    request: UpdateLocationRequest,
    rider: dict = Depends(chat_roles.current_rider),
):
    """Update rider's live location (the signed-in rider, for an order
    assigned to that rider)"""
    if rider.get("sub") != request.rider_id:
        raise HTTPException(status_code=403, detail="Token does not match rider")
    if not (-90 <= request.latitude <= 90 and -180 <= request.longitude <= 180):
        raise HTTPException(status_code=400, detail="Invalid coordinates")
    try:
        supabase = get_supabase()

        assigned = supabase.table("delivery_orders").select("id").eq(
            "id", request.order_id
        ).eq("rider_id", request.rider_id).limit(1).execute() if chat_roles.is_uuid(request.order_id) else None
        if assigned is None or not assigned.data:
            raise HTTPException(status_code=403, detail="Order is not assigned to this rider")

        # Save to rider_locations table
        supabase.table("rider_locations").insert({
            "rider_id": request.rider_id,
            "order_id": request.order_id,
            "latitude": request.latitude,
            "longitude": request.longitude
        }).execute()

        # Also update rider's current location
        supabase.table("riders").update({
            "current_latitude": request.latitude,
            "current_longitude": request.longitude,
            "last_location_update": datetime.utcnow().isoformat()
        }).eq("id", request.rider_id).execute()

        # Find conversation for this order and broadcast location
        conv = supabase.table("chat_conversations").select("id").eq("order_id", request.order_id).execute()

        if conv.data:
            for c in conv.data:
                await manager.send_to_conversation(
                    c["id"],
                    {
                        "type": "rider_location",
                        "data": {
                            "rider_id": request.rider_id,
                            "latitude": request.latitude,
                            "longitude": request.longitude,
                            "heading": request.heading,
                            "speed": request.speed,
                            "timestamp": datetime.utcnow().isoformat()
                        }
                    }
                )

        return {"status": "updated"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Failed to update rider location: {e}")
        raise HTTPException(status_code=500, detail="Failed to update location")


@router.get("/rider/location/{order_id}")
async def get_rider_location(order_id: str):
    """Get latest rider location for an order"""
    try:
        supabase = get_supabase()

        result = supabase.table("rider_locations").select("*").eq(
            "order_id", order_id
        ).order("recorded_at", desc=True).limit(1).execute()

        if result.data:
            return {"location": result.data[0]}
        return {"location": None}

    except Exception as e:
        logger.error(f"[Chat] Failed to get rider location: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/conversations/{conversation_id}/close")
async def close_conversation(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Close a conversation (the restaurant that owns it)"""
    chat_roles.require_owner(get_supabase(), current_user, conversation_id)
    try:
        supabase = get_supabase()

        supabase.table("chat_conversations").update({
            "status": "closed"
        }).eq("id", conversation_id).execute()

        # Send system message
        system_text = "Perbualan telah ditutup."
        try:
            supabase.table("chat_messages").insert({
                "id": str(uuid.uuid4()),
                "conversation_id": conversation_id,
                "sender_type": "system",
                "message_text": system_text,
                "message_type": "text",
                "is_read": False,
                "created_at": datetime.utcnow().isoformat()
            }).execute()
        except Exception as msg_err:
            logger.warning(f"[Chat] Close message insert failed: {msg_err}")

        # Notify via WebSocket
        await manager.send_to_conversation(
            conversation_id,
            {
                "type": "conversation_closed",
                "conversation_id": conversation_id
            }
        )

        return {"status": "closed"}

    except Exception as e:
        logger.error(f"[Chat] Failed to close conversation: {e}")
        raise HTTPException(status_code=500, detail="Failed to close conversation")


@router.post("/conversations/{conversation_id}/add-rider")
async def add_rider_to_conversation(
    conversation_id: str,
    rider_id: str,
    rider_name: str,
    current_user: dict = Depends(get_current_user),
):
    """Add rider to conversation when assigned to order (the restaurant
    that owns it)"""
    chat_roles.require_owner(get_supabase(), current_user, conversation_id)
    rider_name = " ".join(str(rider_name or "").split())[:80]
    try:
        supabase = get_supabase()

        # Add rider as participant with correct column names
        supabase.table("chat_participants").insert({
            "conversation_id": conversation_id,
            "user_type": "rider",
            "user_id": rider_id,
            "user_name": rider_name,
            "is_online": True,
            "created_at": datetime.utcnow().isoformat()
        }).execute()

        # Send system message
        system_text = f"Rider {rider_name} telah ditugaskan untuk penghantaran ini."
        try:
            supabase.table("chat_messages").insert({
                "id": str(uuid.uuid4()),
                "conversation_id": conversation_id,
                "sender_type": "system",
                "message_text": system_text,
                "message_type": "text",
                "is_read": False,
                "created_at": datetime.utcnow().isoformat()
            }).execute()
        except Exception as msg_err:
            logger.warning(f"[Chat] Rider message insert failed: {msg_err}")

        # Notify via WebSocket
        await manager.send_to_conversation(
            conversation_id,
            {
                "type": "rider_assigned",
                "rider_id": rider_id,
                "rider_name": rider_name
            }
        )

        return {"status": "rider_added"}

    except Exception as e:
        logger.error(f"[Chat] Failed to add rider: {e}")
        raise HTTPException(status_code=500, detail="Failed to add rider")


# =====================================================
# SIMPLIFIED PHONE-BASED CHAT ENDPOINTS
# =====================================================

def _phone_conversation_reply(conversation: dict, customer_id: str, token: Optional[str]) -> dict:
    """What a published page needs to carry on: ids, never the stored row."""
    reply = {
        "success": True,
        "conversation_id": conversation["id"],
        "id": conversation["id"],
        "customer_id": customer_id,
        "website_id": conversation.get("website_id"),
        "status": conversation.get("status") or "active",
    }
    if token:
        reply["conversation_token"] = token
    return reply


@router.post("/conversations")
async def create_or_get_phone_conversation(data: ConversationCreate, request: Request):
    """
    Create or get existing conversation for phone number
    Simple phone-based chat system - no user accounts needed

    A browser that shows the pass of one of this number's conversations
    carries on in that conversation. Without one, a new conversation is
    started once passes are required; until then the number's current
    conversation is used, as before.
    """
    try:
        supabase = get_supabase()

        # Validate inputs
        if not data.website_id or not data.customer_phone:
            raise HTTPException(
                status_code=400,
                detail="website_id and customer_phone are required"
            )
        if not chat_roles.is_uuid(data.website_id):
            raise HTTPException(status_code=400, detail="website_id and customer_phone are required")

        customer_id = f"customer_{data.customer_phone}"
        passes = chat_roles.passes_of(request)

        # Check if conversation exists for this phone + website
        existing = supabase.table('chat_conversations')\
            .select('id, website_id, customer_id, status')\
            .eq('website_id', data.website_id)\
            .eq('customer_phone', data.customer_phone)\
            .eq('status', 'active')\
            .execute()
        candidates = existing.data or []

        for conv in candidates:
            if scoped_access.holds_conversation_pass(passes, conv["id"]):
                return _phone_conversation_reply(
                    conv,
                    conv.get("customer_id") or customer_id,
                    scoped_access.renewed_conversation_pass(passes, conv["id"]),
                )

        if candidates and not chat_roles.pass_required():
            _pace_conversation_resume(request, data.website_id, scoped_access.canonical_phone(data.customer_phone))
            conv = candidates[0]
            return _phone_conversation_reply(conv, conv.get("customer_id") or customer_id, None)

        # Create new conversation
        _pace_conversation_start(request, data.website_id)
        website = supabase.table("websites").select("id").eq("id", data.website_id).limit(1).execute()
        if not website.data:
            raise HTTPException(status_code=404, detail="Website not found")

        conversation_id = str(uuid.uuid4())

        conv_data = {
            'id': conversation_id,
            'website_id': data.website_id,
            'customer_name': str(data.customer_name or "")[:120],
            'customer_phone': data.customer_phone,
            'customer_id': customer_id,
            'status': 'active',
            'created_at': datetime.utcnow().isoformat()
        }

        result = supabase.table('chat_conversations').insert(conv_data).execute()

        if not result.data:
            raise HTTPException(status_code=500, detail="Failed to create conversation")

        logger.info(f"[Chat] Created new conversation {conversation_id}")
        return _phone_conversation_reply(
            result.data[0] if result.data[0].get("id") else conv_data,
            customer_id,
            scoped_access.issue_conversation_pass(conversation_id),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Error creating/getting conversation: {type(e).__name__}")
        raise HTTPException(status_code=500, detail="Failed to open conversation")


@router.post("/messages")
async def send_chat_message(
    message: MessageCreate,
    http_request: Request,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """
    Send chat message in phone-based conversation
    """
    role = chat_roles.require_role(
        get_supabase(), current_user, message.conversation_id, message.sender_type, chat_roles.passes_of(http_request)
    )
    if role == chat_roles.CUSTOMER:
        _pace_chat_message(http_request, message.conversation_id)
    try:
        supabase = get_supabase()

        # Validate message text
        text = message.message_text.strip()[:chat_roles.MAX_MESSAGE_CHARS]
        if not text:
            raise HTTPException(status_code=400, detail="message_text cannot be empty")

        message_id = str(uuid.uuid4())

        # Prepare message data with correct column names
        message_data = {
            'id': message_id,
            'conversation_id': message.conversation_id,
            'sender_type': role,
            'message_text': text,  # Correct column name
            'message_type': 'text',
            'is_read': False,
            'created_at': datetime.utcnow().isoformat()
        }

        result = supabase.table('chat_messages').insert(message_data).execute()

        if not result.data:
            raise HTTPException(status_code=500, detail="Failed to send message")

        response_data = result.data[0]

        # Broadcast to WebSocket clients if they're connected
        await manager.send_to_conversation(
            message.conversation_id,
            {
                "type": "new_message",
                "message": response_data
            }
        )

        logger.info(f"[Chat] Message sent in conversation {message.conversation_id}")
        return response_data

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Error sending message: {e}")
        raise HTTPException(status_code=500, detail="Failed to send message")


@router.get("/conversations/{conversation_id}/messages")
async def get_chat_messages(
    conversation_id: str,
    request: Request,
    current_user: Optional[dict] = Depends(get_optional_current_user),
):
    """
    Get all messages for a conversation
    """
    try:
        supabase = get_supabase()
        chat_roles.require_reader(supabase, current_user, conversation_id, chat_roles.passes_of(request))

        messages = _fetch_chat_messages(supabase, conversation_id, order_desc=False)

        logger.info(f"[Chat] Retrieved {len(messages)} messages for conversation {conversation_id}")
        return messages

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Chat] Error getting messages: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# =====================================================
# WEBSOCKET ENDPOINT
# =====================================================

@router.websocket("/ws/{conversation_id}/{user_type}/{user_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    conversation_id: str,
    user_type: str,
    user_id: str
):
    """WebSocket connection for real-time chat"""
    user_key = f"{user_type}_{user_id}"
    await websocket.accept()

    # A connection speaks as the customer unless it proves a login for
    # another role with an {"type": "auth", "token": ...} message. The
    # customer side shows its conversation pass the same way
    # ({"type": "auth", "access": ...}).
    role = chat_roles.claimed_role(user_type)
    verified = role == chat_roles.CUSTOMER and chat_roles.customer_admitted(conversation_id)
    # Messages are only delivered to a connection that may read the
    # conversation: at once while passes are optional, after "auth" otherwise.
    joined = not chat_roles.pass_required()

    async def announce() -> None:
        await manager.send_to_conversation(
            conversation_id,
            {
                "type": "user_joined",
                "user_type": user_type,
                "user_id": user_id,
                "online_users": manager.get_online_users(conversation_id)
            },
            exclude_user=user_key
        )

    # Note: chat_participants table has: id, conversation_id, user_type, user_id,
    # user_name, is_online, last_seen, created_at
    logger.info(f"[Chat] User {user_type} connected to conversation {conversation_id}")

    if joined:
        manager.join(websocket, conversation_id, user_key)
        await announce()

    try:
        while True:
            data = await websocket.receive_json()
            if not isinstance(data, dict):
                continue

            # Handle different message types
            if data.get("type") == "auth":
                supabase = get_supabase()
                conversation = chat_roles.find_conversation(supabase, conversation_id)
                if role == chat_roles.CUSTOMER:
                    verified = bool(conversation) and chat_roles.customer_admitted(
                        conversation_id, data.get("access")
                    )
                else:
                    user = await chat_roles.user_from_token(data.get("token"))
                    verified = bool(
                        role and conversation
                        and chat_roles.may_act_as(supabase, user, conversation, role)
                    )
                if verified and not joined:
                    joined = True
                    manager.join(websocket, conversation_id, user_key)
                    await announce()
                await websocket.send_json({"type": "auth_result", "ok": verified})

            elif data.get("type") == "ping":
                # Respond to ping (keep-alive)
                await websocket.send_json({"type": "pong"})

            elif not joined:
                await websocket.send_json({"type": "error", "code": "auth_required"})

            elif data.get("type") in ("message", "read", "location") and not verified:
                await websocket.send_json({"type": "error", "code": "auth_required"})

            elif data.get("type") == "message":
                outgoing = SendMessageRequest(
                    conversation_id=conversation_id,
                    sender_type=role,
                    sender_id=user_id,
                    sender_name=str(data.get("sender_name") or "")[:80],
                    message_type=str(data.get("message_type") or "text"),
                    message_text=str(data.get("message_text") or ""),
                    media_url=data.get("media_url") if isinstance(data.get("media_url"), str) else None,
                    metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else None,
                )
                if role == chat_roles.CUSTOMER:
                    try:
                        _pace_chat_message(websocket, conversation_id)
                    except HTTPException:
                        await websocket.send_json({"type": "error", "code": "slow_down"})
                        continue
                    outgoing = _as_customer_message(outgoing)
                await _deliver_message(outgoing)

            elif data.get("type") == "typing":
                # Broadcast typing indicator
                await manager.send_to_conversation(
                    conversation_id,
                    {
                        "type": "typing",
                        "user_type": user_type,
                        "user_id": user_id,
                        "is_typing": data.get("is_typing", False)
                    },
                    exclude_user=user_key
                )

            elif data.get("type") == "read":
                # Mark messages as read
                await _mark_read(MarkReadRequest(
                    conversation_id=conversation_id,
                    user_type=role
                ))

            elif data.get("type") == "location":
                # Rider sharing location
                if role == chat_roles.RIDER:
                    location_data = data.get("location", {})
                    if not isinstance(location_data, dict):
                        location_data = {}
                    await manager.send_to_conversation(
                        conversation_id,
                        {
                            "type": "rider_location",
                            "data": {
                                "rider_id": user_id,
                                **location_data,
                                "timestamp": datetime.utcnow().isoformat()
                            }
                        }
                    )

    except WebSocketDisconnect:
        if not joined:
            return
        manager.disconnect(conversation_id, user_key, websocket)
        logger.info(f"[Chat] User {user_type} disconnected from conversation {conversation_id}")

        # Notify others that user left
        await manager.send_to_conversation(
            conversation_id,
            {
                "type": "user_left",
                "user_type": user_type,
                "user_id": user_id,
                "online_users": manager.get_online_users(conversation_id)
            }
        )

    except Exception as e:
        logger.error(f"[Chat] WebSocket error: {type(e).__name__}")
        if joined:
            manager.disconnect(conversation_id, user_key, websocket)
