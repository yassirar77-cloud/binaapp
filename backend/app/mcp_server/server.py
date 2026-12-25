"""The BinaApp MCP server and its tools.

The tools follow the create page's own flow:

    get_account -> review_brief -> check_subdomain
        -> start_website_generation -> get_generation_status (poll)
        -> publish_website

Each tool calls the same HTTP endpoint the dashboard calls (see backend.py),
so nothing here decides who may do what.
"""

import asyncio
import re
import uuid
from typing import Annotated, Any, Dict, List, Literal, Optional

from loguru import logger
from pydantic import BaseModel, Field

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

from app.mcp_server import backend, config, tokens
from app.mcp_server.oauth import provider

INSTRUCTIONS = """\
BinaApp builds websites for Malaysian small businesses (kedai makan, bakeri, butik, salon, \
servis) from a short brief. Use these tools to build and publish a site for the signed-in merchant.

How to build a site:
1. Call get_account first. It shows the plan and how many websites the merchant may still create.
2. Collect the brief from the merchant: business name, what they sell, items with prices, WhatsApp \
number, address, opening hours, and any look they want. Call review_brief to see what is still \
missing and ask the merchant those questions.
3. Agree an address for THIS site with the merchant (name.binaapp.my) and call check_subdomain. \
Every new site gets an address of its own; suggest one from the business name if they have none.
4. Call start_website_generation with that subdomain, then get_generation_status until it is \
"completed" (usually a few minutes). Give the merchant the preview_url so they can look at the draft.
5. Ask the merchant whether to publish the draft to its address. Only after they have seen the \
draft and said to go live, call publish_website. They can also publish it themselves from the \
publish_page_url that get_generation_status returns.

Rules:
- Never invent facts. Prices, phone numbers, addresses, hours, item names, promotions and customer \
testimonials must come from the merchant. Leave a field out rather than guess it.
- Generating and publishing use the merchant's plan quota, and publishing makes the site public. \
Confirm with the merchant before start_website_generation and again before publish_website.
- Most merchants write in Bahasa Malaysia. Use language "ms" unless they ask for English.
- A new site never takes over one of the merchant's other sites. Publish onto an address that \
is already live only when the merchant asked to replace that site.
- If a tool returns ok=false, tell the merchant the message it carries. Plan and payment changes \
are made at https://www.binaapp.my, not here.
"""

BUSINESS_TYPES = ("food", "bakery", "clothing", "salon", "services", "general")
DESIGN_STYLES = ("elegant", "minimal", "playful", "bold", "classic", "doodle", "studio")

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)

mcp = MCPServer(
    name="binaapp",
    title="BinaApp",
    description="Build and publish a BinaApp website for a Malaysian small business.",
    instructions=INSTRUCTIONS,
    website_url="https://www.binaapp.my",
    version="1.0.0",
    auth_server_provider=provider,
    auth=AuthSettings(
        issuer_url=config.public_url(),
        resource_server_url=config.mcp_url(),
        # Our tokens are signed by this server for this server (tokens.py);
        # there is no other resource they could have been issued for.
        validate_token_resource=False,
        client_registration_options=ClientRegistrationOptions(enabled=True, default_scopes=[config.SCOPE]),
    ),
)


def build_http_app():
    """The Starlette app serving /mcp plus the SDK's OAuth endpoints.

    Stateless JSON responses: no session affinity is needed, a redeploy does
    not strand a connected client, and nothing streams through the proxy."""
    return mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _caller(ctx: Context) -> backend.Caller:
    token = get_access_token()
    if token is None or not token.subject:
        raise PermissionError("Not signed in to BinaApp")
    email = str((token.claims or {}).get("email") or "")
    return backend.Caller.from_request(token.subject, email, ctx.headers)


async def load_job(job_id: str) -> Optional[Dict[str, Any]]:
    """The generation_jobs row. A seam for tests."""
    from app.main import get_job_from_supabase

    return await get_job_from_supabase(job_id)


async def _own_job(caller: backend.Caller, job_id: str) -> Optional[Dict[str, Any]]:
    """The job when it exists AND belongs to the caller. A job id that is
    someone else's reads exactly like one that does not exist."""
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", job_id or ""):
        return None
    job = await load_job(job_id)
    if not job or str(job.get("user_id") or "") != caller.user_id:
        return None
    return job


def preview_url(job_id: str, user_id: str) -> str:
    token = tokens.sign(tokens.PREVIEW, {"sub": user_id, "job": job_id}, config.PREVIEW_TTL)
    return f"{config.public_url()}/mcp/preview/{job_id}?t={token}"


def _clean_subdomain(raw: str) -> str:
    return re.sub(r"[^a-z0-9-]", "", (raw or "").lower().strip()).strip("-")


_EMBEDDED_ID = re.compile(
    r'data-website-id=["\']([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})["\']'
)


def draft_website_id(html: Any) -> Optional[str]:
    """The id of the draft row a generated page was saved under (the page's
    widgets carry it)."""
    match = _EMBEDDED_ID.search(str(html or ""))
    if match:
        return match.group(1).lower()
    from app.services.site_stamp import stamped_site_id
    return stamped_site_id(html)


def publish_page_url(website_id: str) -> str:
    """My Projects with the publish dialog open on this draft."""
    return f"https://www.binaapp.my/my-projects?publish={website_id}"


def _wanted_subdomain(job: Dict[str, Any]) -> str:
    """The address asked for when the job was started, or ''."""
    brief = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    return _clean_subdomain(str(brief.get("requested_subdomain") or ""))


def _price_number(raw: Any) -> Optional[float]:
    match = re.search(r"\d+(?:[.,]\d+)?", str(raw or ""))
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", "."))
    except ValueError:
        return None


JOB_NOT_FOUND = {
    "ok": False,
    "error": "job_not_found",
    "message": "No generation with that job_id belongs to this account.",
}


# ---------------------------------------------------------------------------
# Tool argument models
# ---------------------------------------------------------------------------

class MenuItem(BaseModel):
    """One product, dish or service the business sells."""

    name: str = Field(..., min_length=1, max_length=120, description="Item name exactly as the merchant gave it")
    price: Optional[str] = Field(
        default=None, max_length=40,
        description="Price in Ringgit as a number, e.g. '12.50'. Omit when the merchant gave no price.",
    )
    description: Optional[str] = Field(default=None, max_length=400)
    category: Optional[str] = Field(default=None, max_length=60, description="e.g. 'Minuman', 'Kek', 'Rawatan'")


class Testimonial(BaseModel):
    """What a real customer said, exactly as the merchant relayed it."""

    text: str = Field(..., min_length=4, max_length=320, description="The customer's words, verbatim. Never write or improve one.")
    name: Optional[str] = Field(default=None, max_length=40, description="Who said it, e.g. 'Kak Ana'. Omit if the merchant gave no name.")
    rating: Optional[int] = Field(default=None, ge=1, le=5, description="Stars out of 5, only if the merchant gave a rating.")


class SocialMedia(BaseModel):
    instagram: Optional[str] = Field(default=None, max_length=200)
    facebook: Optional[str] = Field(default=None, max_length=200)
    tiktok: Optional[str] = Field(default=None, max_length=200)


BusinessName = Annotated[str, Field(min_length=2, max_length=100, description="The business's real name")]
Description = Annotated[str, Field(
    min_length=10, max_length=5000,
    description="The brief: what the business is, what it sells, its story and selling points. "
                "Written in the language the site should use. Facts only from the merchant.",
)]


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool(title="Get BinaApp account", annotations=READ_ONLY)
async def get_account(ctx: Context) -> Dict[str, Any]:
    """The signed-in merchant's BinaApp account: email, subscription plan and status, and usage
    against plan limits (websites, AI images). Call this first, before building anything."""
    caller = _caller(ctx)
    me, status, usage = await asyncio.gather(
        backend.call(caller, "GET", "/api/v1/me"),
        backend.call(caller, "GET", "/api/v1/subscription/status"),
        backend.call(caller, "GET", "/api/v1/subscription/usage"),
    )
    out: Dict[str, Any] = {"ok": True, "email": caller.email}
    if me.ok and isinstance(me.data, dict):
        profile = me.data.get("user") if isinstance(me.data.get("user"), dict) else me.data
        for key in ("full_name", "email", "email_verified"):
            if profile.get(key) is not None:
                out[key] = profile[key]
    out["subscription"] = status.data if status.ok else status.failure()
    out["usage"] = usage.data if usage.ok else usage.failure()
    out["manage_plan_url"] = "https://www.binaapp.my/dashboard"
    return out


@mcp.tool(title="List websites", annotations=READ_ONLY)
async def list_websites(ctx: Context) -> Dict[str, Any]:
    """All of the merchant's BinaApp websites with their id, name, public URL and status."""
    result = await backend.call(_caller(ctx), "GET", "/api/v1/websites/")
    if not result.ok:
        return result.failure()
    return {"ok": True, "websites": result.data}


@mcp.tool(title="Get website", annotations=READ_ONLY)
async def get_website(
    ctx: Context,
    website_id: Annotated[str, Field(description="Website id from list_websites")],
) -> Dict[str, Any]:
    """Details of one of the merchant's websites: name, URL, status, the brief it was generated
    from and how many times it has been generated. The page HTML itself is not returned. A draft
    is not public and has no URL: it comes with a publish_page_url instead."""
    result = await backend.call(_caller(ctx), "GET", f"/api/v1/websites/{website_id}")
    if not result.ok:
        return result.failure()
    site = dict(result.data) if isinstance(result.data, dict) else {}
    html = site.pop("html_content", None)
    site.pop("user_id", None)
    site["has_html"] = bool(html)
    # A draft's "draft-<id>" is a placeholder, not an address: nothing is
    # served there. Give the page where the merchant can publish it instead.
    if str(site.get("subdomain") or "").startswith("draft-"):
        site["subdomain"] = None
        site["full_url"] = None
        site["publish_page_url"] = publish_page_url(str(site.get("id") or website_id))
    return {"ok": True, "website": site}


@mcp.tool(title="Check subdomain", annotations=READ_ONLY)
async def check_subdomain(
    ctx: Context,
    subdomain: Annotated[str, Field(
        min_length=2, max_length=63,
        description="The name before .binaapp.my, e.g. 'kedaikakyah'. Lowercase letters, digits and hyphens.",
    )],
) -> Dict[str, Any]:
    """Whether a website address (name.binaapp.my) is free. Check the address for a new site before
    generating it, and pick another when it is taken. An address one of the merchant's own sites is
    live on also reads as taken: publishing there would replace that site (see publish_website)."""
    clean = _clean_subdomain(subdomain)
    if len(clean) < 2:
        return {"ok": False, "error": "invalid_subdomain",
                "message": "Use at least 2 lowercase letters, digits or hyphens."}
    result = await backend.call(_caller(ctx), "GET", f"/api/subdomain/check/{clean}")
    if not result.ok or not isinstance(result.data, dict) or result.data.get("error"):
        return result.failure() if not result.ok else {"ok": False, "message": str(result.data.get("error"))}
    return {"ok": True, "subdomain": clean, "available": bool(result.data.get("available")),
            "url": f"https://{clean}.binaapp.my"}


@mcp.tool(title="Review brief", annotations=READ_ONLY)
async def review_brief(
    ctx: Context,
    business_name: BusinessName,
    description: Description,
    business_type: Optional[Literal["food", "bakery", "clothing", "salon", "services", "general"]] = None,
    language: Literal["ms", "en"] = "ms",
    whatsapp_number: Optional[str] = None,
    address: Optional[str] = None,
    opening_hours: Optional[str] = None,
    menu_items: Optional[List[MenuItem]] = None,
    design_brief: Optional[str] = None,
) -> Dict[str, Any]:
    """Check a website brief BEFORE generating. Returns how complete it is, the follow-up questions
    BinaApp's designer would ask the merchant, and any conflict between the story and the address.
    Free: no AI call, no quota. Ask the merchant the returned questions, then generate."""
    result = await backend.call(_caller(ctx), "POST", "/api/generate/listen", json={
        "business_name": business_name,
        "description": description,
        "business_type": business_type,
        "language": language,
        "whatsapp_number": whatsapp_number,
        "address": address,
        "opening_hours": opening_hours,
        "menu_items": [item.model_dump(exclude_none=True) for item in (menu_items or [])],
        "design_brief": design_brief,
    })
    if not result.ok:
        return result.failure()
    data = result.data
    return {
        "ok": True,
        "completeness_percent": data.get("completeness"),
        "ready": not data.get("questions") and not data.get("location_conflicts"),
        "questions_to_ask_merchant": data.get("questions") or [],
        "location_conflicts": data.get("location_conflicts") or [],
        "detected_business_type": data.get("vertical"),
    }


@mcp.tool(
    title="Generate website",
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                open_world_hint=False),
)
async def start_website_generation(
    ctx: Context,
    business_name: BusinessName,
    description: Description,
    business_type: Annotated[
        Optional[Literal["food", "bakery", "clothing", "salon", "services", "general"]],
        Field(description="Pick the closest. Omit to let BinaApp detect it from the brief."),
    ] = None,
    language: Annotated[Literal["ms", "en"], Field(description="Site language: 'ms' Bahasa Malaysia, 'en' English")] = "ms",
    whatsapp_number: Annotated[Optional[str], Field(
        max_length=30, description="The business's WhatsApp number, e.g. '60123456789'. Omit when the merchant "
                                   "gave none: with no number here or in the brief there is no WhatsApp button.",
    )] = None,
    subdomain: Annotated[Optional[str], Field(
        max_length=63,
        description="The address this site will be published on: the name before .binaapp.my, e.g. "
                    "'kedaikakyah', agreed with the merchant and found free with check_subdomain. It is "
                    "saved with the draft and offered when publishing. A new site gets its own address, "
                    "not that of another of the merchant's sites.",
    )] = None,
    address: Annotated[Optional[str], Field(
        max_length=300, description="Full street address. Adds a map and directions buttons.",
    )] = None,
    opening_hours: Annotated[Optional[str], Field(
        max_length=200, description="e.g. 'Isnin-Sabtu 9 pagi - 6 petang' or '24 jam'",
    )] = None,
    menu_items: Annotated[Optional[List[MenuItem]], Field(
        max_length=60, description="Products, dishes or services. Rendered verbatim: names and prices are never changed.",
    )] = None,
    design_brief: Annotated[Optional[str], Field(
        max_length=1500,
        description="The look the merchant wants in free text, e.g. 'gelap & mewah, aksen emas'. Steers design only, never facts.",
    )] = None,
    design_style: Annotated[
        Optional[Literal["elegant", "minimal", "playful", "bold", "classic", "doodle", "studio"]],
        Field(description="A preset look. 'studio' is the agency-grade set (big type, floating nav, motion, 3D depth). Omit to let the designer choose."),
    ] = None,
    color_mode: Literal["light", "dark"] = "light",
    images: Annotated[Literal["ai", "none"], Field(
        description="'ai' generates hero and item images (uses the plan's AI image quota); 'none' builds without photos.",
    )] = "ai",
    social_media: Optional[SocialMedia] = None,
    testimonials: Annotated[Optional[List[Testimonial]], Field(
        max_length=6,
        description="Real customer testimonials the merchant gave you. Adds a testimonials section. Omit if they gave none: never invent one.",
    )] = None,
    promotion: Annotated[Optional[str], Field(
        max_length=200,
        description="A promotion the merchant is running, in their words, e.g. 'Beli 2 set, percuma 1 air setiap Jumaat'. Adds a banner under the hero.",
    )] = None,
    hero_video: Annotated[bool, Field(
        description="True adds an AI video behind the hero (the paid Hero Video add-on, charged when the clip "
                    "starts). It is made while the page builds and goes on the page at publish, so the preview "
                    "still shows the hero photo. Confirm the cost with the merchant first.",
    )] = False,
    location_resolution: Annotated[Optional[Dict[str, Literal["story", "address"]]], Field(
        description="Only after a 'location_conflict' error: for each conflict kind, which side is right.",
    )] = None,
) -> Dict[str, Any]:
    """Start generating a website draft from the brief. Uses the merchant's plan quota, so confirm
    with them first. Returns a job_id immediately; the draft takes a few minutes. Poll
    get_generation_status with the job_id. Nothing is public until publish_website is called."""
    from app.services.story_contacts import whatsapp_from_story
    caller = _caller(ctx)
    items = [item.model_dump(exclude_none=True) for item in (menu_items or [])]
    social = social_media.model_dump(exclude_none=True) if social_media else None
    video_job_id: Optional[str] = None
    video_problem: Optional[Dict[str, Any]] = None
    if hero_video:
        video = await backend.call(caller, "POST", "/api/v1/websites/hero-video/prepare", json={
            "business_name": business_name.strip(),
            "business_type": business_type or "",
            "description": description[:2000],
        })
        if video.ok:
            video_job_id = video.data.get("job_id")
            logger.info(f"🎬 MCP hero video prepared: user={caller.user_id} video_job={video_job_id}")
        else:
            # The page still builds; the merchant hears why there is no video.
            video_problem = video.failure()
    body = {
        "description": description,
        "business_description": description,
        "business_name": business_name.strip(),
        "business_type": business_type,
        "language": language,
        "whatsapp_number": (whatsapp_number or "").strip(),
        "address": (address or "").strip() or None,
        "opening_hours": (opening_hours or "").strip() or None,
        "menu_items": items,
        "image_choice": images,
        "color_mode": color_mode,
        "design_style": design_style,
        "design_brief": design_brief,
        "features": {
            # A number the brief itself gives ("WhatsApp 012-…") is the
            # merchant's too: the worker reads it when this field is empty.
            "whatsapp": bool(whatsapp_number) or bool(whatsapp_from_story(description)),
            "googleMap": bool(address),
            "deliverySystem": False,
            "contactForm": False,
            "socialMedia": bool(social),
            "priceList": True,
            "operatingHours": True,
            "gallery": True,
        },
        "social_media": social or None,
        "testimonials": [t.model_dump(exclude_none=True) for t in (testimonials or [])],
        "promo_text": (promotion or "").strip() or None,
        "location_resolution": location_resolution or None,
        "hero_video": bool(hero_video),
        "hero_video_job_id": video_job_id,
        "requested_subdomain": _clean_subdomain(subdomain or "") or None,
        "source": "mcp",
    }
    result = await backend.call(caller, "POST", "/api/generate/start", json=body)
    if not result.ok:
        failure = result.failure()
        if failure.get("error") == "location_conflict":
            failure["hint"] = ("Ask the merchant which is right, then call again with location_resolution, "
                               "e.g. {\"<kind>\": \"address\"} using each conflict's kind.")
        return failure
    job_id = result.data.get("job_id")
    logger.info(f"🔌 MCP generation started: user={caller.user_id} job={job_id}")
    out = {
        "ok": True,
        "job_id": job_id,
        "status": result.data.get("status") or "processing",
        "already_running": bool(result.data.get("deduplicated")),
        "next": "Call get_generation_status with this job_id until status is 'completed'.",
    }
    if hero_video:
        out["hero_video"] = (
            {"status": "preparing", "video_job_id": video_job_id,
             "note": "The video is attached when the site is published; the preview shows the hero photo."}
            if video_job_id else {"status": "not_started", **(video_problem or {})}
        )
    return out


@mcp.tool(title="Generation status", annotations=READ_ONLY)
async def get_generation_status(
    ctx: Context,
    job_id: Annotated[str, Field(description="job_id from start_website_generation")],
    wait_seconds: Annotated[int, Field(
        ge=0, le=50, description="Wait up to this long for the job to finish before answering.",
    )] = 30,
) -> Dict[str, Any]:
    """Progress of a generation. status is 'processing', 'completed' or 'failed'. When completed,
    preview_url opens the draft in a browser (valid 24 hours): give it to the merchant and ask
    whether to publish it to its own address (suggested_subdomain) or what to change.
    publish_page_url is where the merchant can publish the draft themselves on binaapp.my."""
    caller = _caller(ctx)
    job = await _own_job(caller, job_id)
    if not job:
        return JOB_NOT_FOUND
    waited = 0
    while True:
        result = await backend.call(caller, "GET", f"/api/generate/status/{job_id}")
        if not result.ok:
            return result.failure()
        data = result.data
        status = data.get("status")
        if status != "processing" or waited >= wait_seconds:
            break
        step = min(5, wait_seconds - waited)
        await asyncio.sleep(step)
        waited += step

    out: Dict[str, Any] = {"ok": True, "job_id": job_id, "status": status, "progress_percent": data.get("progress")}
    if status == "completed":
        if not data.get("html"):
            out["message"] = "Generation finished without a page. Start a new generation."
            out["ok"] = False
            return out
        out["preview_url"] = preview_url(job_id, caller.user_id)
        if data.get("preview_mobile_url"):
            out["mobile_screenshot_url"] = data["preview_mobile_url"]
        gate = data.get("visual_gate")
        if isinstance(gate, dict):
            out["quality_check"] = {"passed": gate.get("passed"), "summary": gate.get("summary")}
        wanted = _wanted_subdomain(job)
        if wanted:
            out["suggested_subdomain"] = wanted
        draft_id = draft_website_id(data.get("html"))
        if draft_id:
            out["website_id"] = draft_id
            out["publish_page_url"] = publish_page_url(draft_id)
        address = f"https://{wanted}.binaapp.my" if wanted else "an address of its own (ask which, then check_subdomain)"
        out["next"] = (
            f"Show the merchant the preview_url and ask whether to publish it to {address}. "
            "When they approve, call publish_website."
        )
    elif status == "failed":
        out["ok"] = False
        out["message"] = data.get("error") or "Generation failed. Start a new generation."
    else:
        out["next"] = "Still generating. Call get_generation_status again."
    return out


@mcp.tool(
    title="Publish website",
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                open_world_hint=True),
)
async def publish_website(
    ctx: Context,
    job_id: Annotated[str, Field(description="job_id of a completed generation")],
    subdomain: Annotated[Optional[str], Field(
        max_length=63,
        description="The name before .binaapp.my, e.g. 'kedaikakyah'. Omit to use the address given to "
                    "start_website_generation. This is the draft's OWN address, not that of another site.",
    )] = None,
    replace_existing: Annotated[bool, Field(
        description="Set true ONLY after a 'subdomain_in_use' error AND the merchant has agreed to replace "
                    "the site that is live on that address.",
    )] = False,
) -> Dict[str, Any]:
    """Publish a completed draft to https://<subdomain>.binaapp.my, as a new site on its own
    address. This makes the site PUBLIC and uses a website slot on the merchant's plan: only call it
    after the merchant has seen the preview and said to go live. Requires a verified email and a
    plan that allows publishing."""
    caller = _caller(ctx)
    job = await _own_job(caller, job_id)
    if not job:
        return JOB_NOT_FOUND
    if job.get("status") != "completed" or not job.get("html"):
        return {"ok": False, "error": "not_ready",
                "message": "This generation has not completed. Check get_generation_status first."}
    if subdomain is None or not subdomain.strip():
        clean = _wanted_subdomain(job)
        if not clean:
            return {"ok": False, "error": "subdomain_required",
                    "message": "No address was chosen for this draft. Ask the merchant which name.binaapp.my "
                               "they want, call check_subdomain, then publish with that subdomain."}
    else:
        clean = _clean_subdomain(subdomain)
    if len(clean) < 2:
        return {"ok": False, "error": "invalid_subdomain",
                "message": "Use at least 2 lowercase letters, digits or hyphens."}

    brief = job.get("input_payload") if isinstance(job.get("input_payload"), dict) else {}
    business_name = brief.get("business_name") or clean
    menu_items = [
        {
            "name": item.get("name"),
            "image_url": None,
            "price": _price_number(item.get("price")),
            "category": item.get("category") or None,
        }
        for item in (brief.get("menu_items") or [])
        if isinstance(item, dict) and item.get("name")
    ]
    body = {
        "html_content": job["html"],
        "subdomain": clean,
        "project_name": business_name,
        "business_name": business_name,
        "website_id": str(uuid.uuid4()),
        "replace_existing": bool(replace_existing),
        "description": brief.get("description") or job.get("description"),
        "business_type": brief.get("business_type"),
        "language": brief.get("language") or "ms",
        "address": brief.get("address") or None,
        "features": brief.get("features") or {},
        "delivery": None,
        "menu_items": menu_items,
    }
    if brief.get("hero_video_job_id"):
        body["hero_video_job_id"] = brief["hero_video_job_id"]
    result = await backend.call(caller, "POST", "/api/publish", json=body, timeout=180.0)
    if not result.ok:
        failure = result.failure()
        if failure.get("error") == "subdomain_in_use":
            failure["hint"] = ("One of the merchant's own sites is live on this address. A new site should get "
                               "its own address: offer another subdomain (check_subdomain). Only if the "
                               "merchant asks to replace that site, call publish_website again with "
                               "replace_existing=true.")
        elif failure.get("error") == "email_not_verified":
            failure["hint"] = "The merchant must verify their email at https://www.binaapp.my first."
        elif failure.get("error") in ("subscription_required", "subscription_limit_reached", "limit_reached"):
            failure["hint"] = "The merchant can upgrade or buy a website slot at https://www.binaapp.my/dashboard."
        return failure
    logger.info(f"🔌 MCP published: user={caller.user_id} subdomain={clean} website={result.data.get('website_id')}")
    return {
        "ok": True,
        "url": result.data.get("url"),
        "website_id": result.data.get("website_id"),
        "subdomain": result.data.get("subdomain") or clean,
        "message": "The website is live.",
        "edit_url": "https://www.binaapp.my/my-projects",
        **({"hero_video": result.data["hero_video"]} if isinstance(result.data.get("hero_video"), dict) else {}),
    }


@mcp.tool(
    title="Update WhatsApp number",
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                open_world_hint=True),
)
async def update_whatsapp_number(
    ctx: Context,
    website_id: Annotated[str, Field(description="Website id from list_websites")],
    whatsapp_number: Annotated[str, Field(
        min_length=8, max_length=30, description="The new WhatsApp number, e.g. '60123456789'",
    )],
) -> Dict[str, Any]:
    """Change the WhatsApp number on one of the merchant's websites. Every WhatsApp button and link
    on the page is updated and, if the site is published, it is republished. Free: no AI call, no
    quota."""
    result = await backend.call(
        _caller(ctx), "PATCH", f"/api/v1/websites/{website_id}/contact",
        json={"whatsapp_number": whatsapp_number.strip()},
    )
    if not result.ok:
        return result.failure()
    data = result.data if isinstance(result.data, dict) else {}
    return {"ok": True, **{k: v for k, v in data.items() if k not in ("html_content", "html", "success")}}
