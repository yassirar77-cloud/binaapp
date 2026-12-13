"""Who may act as whom in a chat conversation.

Customers chat from published pages without an account. The browser that
starts a conversation is handed a pass for it (see ``scoped_access``) and
shows that pass afterwards. Everyone else proves a login:

  * acting as the restaurant needs the login of the account that owns the
    conversation's website;
  * acting as a rider needs a rider login for that same website;
  * nobody may post as the system.

The role a caller claims in a request body is therefore only a request.

``CHAT_PASS_REQUIRED`` decides whether the customer side must show its
pass. It is off while browsers that opened a chat before passes existed
are still about, and switched on afterwards.
"""

from __future__ import annotations

import os
import uuid
from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core import scoped_access
from app.core.security import decode_access_token, get_optional_current_user

CUSTOMER = "customer"
OWNER = "owner"
RIDER = "rider"

_OWNER_NAMES = {"owner", "restaurant", "merchant", "business"}
MAX_MESSAGE_CHARS = 4000
NOT_FOUND = "Perbualan tidak dijumpai"
NOT_ALLOWED = "Tidak dibenarkan"

_bearer = HTTPBearer()


def pass_required() -> bool:
    return os.getenv("CHAT_PASS_REQUIRED", "").strip().lower() in {"1", "true", "yes", "on"}


def passes_of(request: Any) -> list:
    """Conversation passes a request carries, if any."""
    try:
        return scoped_access.passes_from_authorization(request.headers.get("authorization"))
    except AttributeError:
        return []


def customer_admitted(conversation_id: Any, passes: Any = ()) -> bool:
    """Whether the caller may use this conversation as its customer."""
    if scoped_access.holds_conversation_pass(passes, conversation_id):
        return True
    return not pass_required()


def claimed_role(value: Any) -> str:
    """Maps what a client calls itself to a role; anything unknown
    (including "system") is not a role a caller can take."""
    name = str(value or "").strip().lower()
    if name == CUSTOMER:
        return CUSTOMER
    if name in _OWNER_NAMES:
        return OWNER
    if name == RIDER:
        return RIDER
    return ""


def is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _user_id(user: Optional[Dict[str, Any]]) -> Optional[str]:
    return ((user or {}).get("sub") or (user or {}).get("id")) if user else None


def is_rider_login(user: Optional[Dict[str, Any]]) -> bool:
    return bool(user) and user.get("role") == RIDER


def find_conversation(supabase, conversation_id: Any) -> Optional[Dict[str, Any]]:
    if not is_uuid(conversation_id):
        return None
    found = supabase.table("chat_conversations").select("id, website_id, order_id").eq(
        "id", str(conversation_id)
    ).limit(1).execute()
    return found.data[0] if found.data else None


def owns_website(supabase, user: Optional[Dict[str, Any]], website_id: Any) -> bool:
    user_id = _user_id(user)
    if not user_id or not website_id or is_rider_login(user):
        return False
    owned = supabase.table("websites").select("id").eq("id", website_id).eq("user_id", user_id).limit(1).execute()
    return bool(owned.data)


def rider_serves(user: Optional[Dict[str, Any]], website_id: Any) -> bool:
    return is_rider_login(user) and bool(website_id) and str(user.get("website_id")) == str(website_id)


def may_act_as(
    supabase, user: Optional[Dict[str, Any]], conversation: Dict[str, Any], role: str, passes: Any = ()
) -> bool:
    if role == CUSTOMER:
        return customer_admitted(conversation.get("id"), passes)
    if role == OWNER:
        return owns_website(supabase, user, conversation.get("website_id"))
    if role == RIDER:
        return rider_serves(user, conversation.get("website_id"))
    return False


def require_role(
    supabase, user: Optional[Dict[str, Any]], conversation_id: Any, claimed: Any, passes: Any = ()
) -> str:
    """The role the caller may use in this conversation. 404 for a
    conversation that does not exist (or that the customer side cannot
    show a pass for), 403 for a role it cannot prove."""
    conversation = find_conversation(supabase, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    role = claimed_role(claimed)
    if role == CUSTOMER and not customer_admitted(conversation.get("id"), passes):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if not role or not may_act_as(supabase, user, conversation, role, passes):
        raise HTTPException(status_code=403, detail=NOT_ALLOWED)
    return role


def may_read(supabase, user: Optional[Dict[str, Any]], conversation: Dict[str, Any], passes: Any = ()) -> bool:
    """The customer side, the restaurant that owns the website and its
    riders may read a conversation."""
    if customer_admitted(conversation.get("id"), passes):
        return True
    website_id = conversation.get("website_id")
    return rider_serves(user, website_id) or owns_website(supabase, user, website_id)


def require_reader(supabase, user: Optional[Dict[str, Any]], conversation_id: Any, passes: Any = ()) -> Dict[str, Any]:
    """The conversation, for someone allowed to read it. Everyone else
    gets the same answer as for a conversation that does not exist."""
    conversation = find_conversation(supabase, conversation_id)
    if conversation is None or not may_read(supabase, user, conversation, passes):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return conversation


def require_owner(supabase, user: Optional[Dict[str, Any]], conversation_id: Any) -> Dict[str, Any]:
    """The conversation, for the account that owns its website only."""
    if not _user_id(user):
        raise HTTPException(status_code=401, detail="Sila log masuk")
    conversation = find_conversation(supabase, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    if not owns_website(supabase, user, conversation.get("website_id")):
        raise HTTPException(status_code=403, detail=NOT_ALLOWED)
    return conversation


async def user_from_token(token: Any) -> Optional[Dict[str, Any]]:
    """Login behind a token sent outside a header (the chat socket)."""
    token = str(token or "").strip()
    if not token or len(token) > 4096:
        return None
    return await get_optional_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))


def current_rider(credentials: HTTPAuthorizationCredentials = Depends(_bearer)) -> Dict[str, Any]:
    """A rider login (the token issued by the rider app's sign-in)."""
    payload = decode_access_token(credentials.credentials)
    if payload.get("role") != RIDER or not payload.get("sub"):
        raise HTTPException(status_code=403, detail="Rider authentication required")
    return payload
