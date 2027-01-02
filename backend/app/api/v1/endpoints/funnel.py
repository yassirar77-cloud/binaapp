"""
POST /api/v1/funnel/event — count one step of the create flow.

Public and unauthenticated on purpose: the first steps happen before a
visitor has an account. The body is ``{"event": "<step>"}`` and nothing
else; anything more is refused, so there is no field a client could put a
name, a number or a story into. See app/services/funnel_counts.py for what
is and is not stored.

Always fire-and-forget for the browser: the count is written after the
response, and a missing table or a database error still answers 204.
"""
import json
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from app.services.analytics_tracking import client_ip_from_headers, is_bot_user_agent
from app.services.funnel_counts import allow_event, record_funnel_event

router = APIRouter(prefix="/funnel", tags=["Funnel"])

#: {"event":"payment_success"} is 27 bytes. Anything much longer is not ours.
MAX_BODY_BYTES = 200


class FunnelEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    event: Literal[
        "create_viewed",
        "name_filled",
        "story_filled",
        "generate_clicked",
        "preview_ready",
        "publish_clicked",
        "payment_started",
        "payment_success",
        # After "Generate" was pressed: it started, or why it did not.
        "generate_started",
        "stop_name",
        "stop_story",
        "stop_whatsapp_missing",
        "stop_whatsapp_invalid",
        "stop_menu",
        "stop_signed_out",
        "stop_account_loading",
        "stop_no_plan",
        "stop_site_limit",
        "stop_build_cap",
        "stop_location",
        "stop_questions",
        "stop_error",
    ]


def _refused(reason: str) -> JSONResponse:
    return JSONResponse(status_code=422, content={"error": "invalid_event", "message": reason})


@router.post("/event", status_code=204)
async def track_funnel_event(req: Request, background_tasks: BackgroundTasks):
    # Read by hand rather than through a body model: navigator.sendBeacon
    # posts text/plain, and the size cap has to apply before parsing.
    raw = await req.body()
    if len(raw) > MAX_BODY_BYTES:
        return _refused("body too large")
    try:
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("not an object")
        event = FunnelEvent.model_validate(payload).event
    except (ValueError, UnicodeDecodeError, ValidationError):
        # Never echo the body back: it is not supposed to hold anything
        # personal, and this is where it would if someone tried.
        return _refused("only {\"event\": <known step>} is accepted")

    # Do-Not-Track / Global Privacy Control: not counted at all.
    if req.headers.get("dnt") == "1" or req.headers.get("sec-gpc") == "1":
        return Response(status_code=204)
    if is_bot_user_agent(req.headers.get("user-agent", "")):
        return Response(status_code=204)

    fallback_ip = req.client.host if req.client else "unknown"
    if not allow_event(client_ip_from_headers(req.headers, fallback=fallback_ip)):
        return Response(status_code=429)

    background_tasks.add_task(record_funnel_event, event)
    return Response(status_code=204)
