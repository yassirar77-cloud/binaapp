"""
AI Service - Strict No-Placeholder Mode
Ensures real images and real content - NO placeholders allowed
"""

import os
import httpx
import uuid
import asyncio
import base64
import contextvars
import time
import json
import re
from urllib.parse import quote, urlsplit
from collections import Counter
from contextlib import contextmanager
from loguru import logger
from typing import Optional, List, Dict, Tuple, Callable, Awaitable, Sequence, Any
from app.models.schemas import WebsiteGenerationRequest, AIGenerationResponse
from app.services.business_types import (
    detect_business_type,
    fresh_market_score,
    get_design_type,
    normalize_business_type,
)
from app.services.design_system import DesignSystem, build_tailwind_config
from app.services.design_director import (
    ConceptBrief,
    DesignConcept,
    DESIGNER_ROLE_BLOCK,
    FREEDOM_DESIGNER,
    PRECEDENCE_BLOCK,
    build_concept_prompt,
    design_brief_block,
    design_concept_enabled,
    normalize_design_brief,
    parse_concept,
    resolve_design_freedom,
)
from app.services.design_plan import (
    DesignPlan,
    PlanBrief,
    build_plan_prompt,
    candidates_for,
    fallback_plan,
    parse_plans,
    resolve_theme,
)
from app.services import design_plan_store
from app.services import designer_prompt_blocks as dpb
from app.services.anti_template_lint import lint_anti_template
from app.services import image_queue
from app.services import image_subjects
from app.services import late_images as late_images_mod
from app.services import image_vision_check
from app.services.data_consistency import format_price as _format_price_dc, reformat_prices, enforce_24h_copy
from app.services.page_hierarchy import apply_hierarchy_repairs
from app.services.quality_floor import apply_quality_floor
from app.services import design_critique
from app.services.widget_catalogue import (
    widgets_for_request,
    build_prompt_context_block,
)
from app.services.claim_sanitizer import (
    sanitize_sensitive_claims_traced,
    sensitive_claim_patterns,
)
from app.services.seo_metadata import SeoMeta, inject_seo_metadata
from app.services import menu_fidelity as _mf
from app.services.layout_guard_audit import firing_guards
from app.services.generation_validator import (
    ValidationResult,
    brief_from_request,
    validate_generated_site,
)
from difflib import SequenceMatcher
import cloudinary
import cloudinary.uploader
from app.utils.html_inject import insert_before_body


# Per-call timeout for the DeepSeek primary generation in
# generate_website / generate_multi_style. Bounded by asyncio.wait_for
# so a hung provider can't burn the entire endpoint budget. On timeout
# we raise asyncio.TimeoutError directly — the legacy Qwen fallback path
# was removed (DeepSeek-only as of this branch).
# Raised 120 -> 300 alongside the larger output cap below: a 24000-token
# completion can legitimately take longer to stream than the old 8000 cap.
AI_PRIMARY_TIMEOUT_SECONDS = float(os.getenv("AI_PRIMARY_TIMEOUT_SECONDS", "300"))

# Output-token cap for DeepSeek HTML generation. deepseek-reasoner
# (deepseek-v4-flash) tops out at 384K output tokens, so the previous
# hardcoded 8000 was far below ceiling and the most common truncation cause.
# 24000 ≈ 80-96K chars of HTML — comfortably covers a full multi-section page
# with 15+ cards while staying well under the provider ceiling.
AI_DEEPSEEK_MAX_TOKENS = int(os.getenv("AI_DEEPSEEK_MAX_TOKENS", "24000"))

# Output-token cap for GLM (Z.ai) HTML generation. Mirrors
# AI_DEEPSEEK_MAX_TOKENS above; env-overridable so the cap can be tuned in
# Render without a redeploy.
AI_GLM_MAX_TOKENS = int(os.getenv("AI_GLM_MAX_TOKENS", "16000"))

# Per-call timeout for the GLM primary generation. Tighter than
# AI_PRIMARY_TIMEOUT_SECONDS: GLM is a fall-through tier — a hung Z.ai must
# not burn the full 300s budget before DeepSeek even starts. On timeout we
# log and fall back to DeepSeek (never raise).
AI_GLM_TIMEOUT_SECONDS = float(os.getenv("AI_GLM_TIMEOUT_SECONDS", "240"))

# Feature flag: route primary HTML generation through GLM (Z.ai) FIRST, with
# the existing DeepSeek path as an untouched fallback. Ships dark (default
# OFF). Flip USE_GLM_FOR_HTML=true in Render to enable; flip it off for an
# instant rollback to pure DeepSeek — no code change or rollback deploy needed.
USE_GLM_FOR_HTML = os.getenv("USE_GLM_FOR_HTML", "false").strip().lower() in ("1", "true", "yes", "on")

# AI image provider: Z.ai GLM-Image only (Stability retired, Dec 2026).
def image_provider() -> str:
    """Always 'zai'. Stability's image API was retired (410 endpoint_sunset,
    Dec 2026) and is no longer used: every AI photo comes from Z.ai's
    GLM-Image. IMAGE_PROVIDER is no longer read."""
    return "zai"


def zai_image_async_enabled() -> bool:
    """GLM-Image through Z.ai's async API (submit, then poll
    /async-result/{id}) instead of one long blocking request. On by default;
    ZAI_IMAGE_ASYNC=false restores the old synchronous call."""
    return os.getenv("ZAI_IMAGE_ASYNC", "true").strip().lower() not in ("0", "false", "no", "off")


def zai_image_concurrency() -> int:
    """How many Z.ai images may be in flight at once. Async jobs can run side
    by side (default 3); the synchronous endpoint 429s on concurrency, so it
    stays at 1. ZAI_IMAGE_CONCURRENCY overrides (1-8)."""
    if not zai_image_async_enabled():
        return 1
    try:
        n = int(os.getenv("ZAI_IMAGE_CONCURRENCY", "3"))
    except ValueError:
        n = 3
    return max(1, min(8, n))


# Seconds between polls of a submitted async GLM-Image job.
ZAI_IMAGE_POLL_SECONDS = float(os.getenv("ZAI_IMAGE_POLL_SECONDS", "3"))


# Hard cap for the Z.ai image call (generation + download of the returned
# URL). Raised 30 -> 120: production showed glm-image legitimately taking
# longer than 30s; the per-build phase budget below (not this per-call cap)
# is what protects total generation time now.
ZAI_IMAGE_TIMEOUT_SECONDS = float(os.getenv("ZAI_IMAGE_TIMEOUT_SECONDS", "120"))

# The synchronous Z.ai image endpoint 429s on concurrency (code 1302), so it
# runs one image at a time; async GLM-Image jobs run zai_image_concurrency()
# at a time. Requests are spaced by a small delay, 429s are retried with the
# backoff below, and a build's Z.ai image time is bounded by the phase
# budget — once spent, remaining images use the stock fallback.
# Five waits, 66s in all. Two (11s) gave up on an image long before the one
# ahead of it had finished: a boutique's seven photos were sent together,
# Z.ai answered 429 to four of them, and those four items went out without
# a photo while the build still had most of its image budget left.
ZAI_IMAGE_RETRY_BACKOFF_SECONDS = (3.0, 8.0, 15.0, 20.0, 20.0)  # waits before 429 retries

# Browser-like User-Agent for downloading the generated image from
# mfile.z.ai — the CDN can filter/404 requests from default HTTP-client UAs
# even though the same URL opens fine in a browser.
ZAI_IMAGE_DOWNLOAD_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# mfile.z.ai can 404 a freshly generated image for a few seconds (CDN
# propagation lag: production showed 404 at download time on a URL that
# served fine minutes later in a browser). Retry the download on 404 with
# these waits before falling back to Stability for that image.
ZAI_IMAGE_DOWNLOAD_RETRY_DELAYS_SECONDS = (2.0, 5.0, 10.0)


def zai_image_b64_enabled() -> bool:
    """Feature flag: request response_format=b64_json from the Z.ai images
    API and upload the decoded bytes straight to Cloudinary, skipping the
    mfile.z.ai CDN download entirely. Ships dark (default off). If the API
    rejects the param or omits the field, the URL path is used instead.
    Read at call time so an env flip needs no redeploy."""
    return os.getenv("ZAI_IMAGE_B64", "false").strip().lower() in ("1", "true", "yes", "on")


def zai_image_request_delay_seconds() -> float:
    """Minimum spacing between consecutive Z.ai image requests. Read at call
    time so an env flip / test patch needs no re-import."""
    try:
        return max(0.0, float(os.getenv("ZAI_IMAGE_REQUEST_DELAY_SECONDS", "1.0")))
    except (TypeError, ValueError):
        return 1.0


def zai_image_expected_seconds() -> float:
    """First guess at one Z.ai image (request + download + upload); the
    build's own measured average replaces it after the first image."""
    try:
        return max(1.0, float(os.getenv("ZAI_IMAGE_EXPECTED_SECONDS", "40")))
    except (TypeError, ValueError):
        return 40.0


def zai_image_phase_budget_seconds() -> float:
    """Cap on the CUMULATIVE time a single build may spend inside Z.ai image
    calls (auto-fill + food-image pass combined), measured as wall time
    (summed image time / concurrency). Once exceeded, remaining images use
    the stock fallback, so a slow Z.ai cannot time the build out."""
    try:
        return max(0.0, float(os.getenv("ZAI_IMAGE_PHASE_BUDGET_SECONDS", "300")))
    except (TypeError, ValueError):
        return 300.0


def zai_image_hard_limit_seconds() -> float:
    """The most one image may take from the moment its turn starts
    (submit, polling, download, upload, rate-limit waits). Past it the
    image is given up and its place in the queue goes to the next build.
    ZAI_IMAGE_HARD_LIMIT_SECONDS; 0 switches the limit off."""
    try:
        return max(0.0, float(os.getenv("ZAI_IMAGE_HARD_LIMIT_SECONDS", "180")))
    except (TypeError, ValueError):
        return 180.0


def image_phase_wall_seconds() -> float:
    """How long a build waits for its pictures before it finishes with
    the ones it has. The rest keep generating and are added to the page
    (the draft, and the live site if it was published meanwhile) when
    they arrive. IMAGE_PHASE_WALL_SECONDS; 0 waits for every picture."""
    try:
        return max(0.0, float(os.getenv("IMAGE_PHASE_WALL_SECONDS", "150")))
    except (TypeError, ValueError):
        return 150.0


def late_image_wait_seconds() -> float:
    """How long pictures that missed the build may keep generating."""
    try:
        return max(0.0, float(os.getenv("LATE_IMAGE_WAIT_SECONDS", "3600")))
    except (TypeError, ValueError):
        return 3600.0


def free_ai_images_per_site(default: int = 6) -> int:
    """Free-by-default AI-image budget per generated site.

    Used by the auto-fill pass in generate_website as the cap when the caller
    supplied NO max_ai_images quota (None). An explicit zero quota is honoured
    as zero — see _resolve_autofill_image_cap. Read at call time (same
    rationale as image_provider). Never negative; a malformed env value falls
    back to the default.
    """
    try:
        value = int(os.getenv("FREE_AI_IMAGES_PER_SITE", str(default)))
    except (TypeError, ValueError):
        return default
    return max(0, value)


# Premium design critique loop. Ships dark (default OFF). When ON, a
# successful GLM generation is reviewed by DeepSeek against the same 8 hard
# rules the GLM prompt carries; if the reviewer reports violations or
# improvements, GLM gets exactly ONE revision request (thinking disabled,
# same AI_GLM_TIMEOUT_SECONDS budget). The loop is strictly best-effort:
# a reviewer failure/timeout, unparseable critique, or bad revision ships
# the original HTML unchanged. With the flag OFF the loop makes zero calls.
PREMIUM_DESIGN_LOOP = os.getenv("PREMIUM_DESIGN_LOOP", "false").strip().lower() in ("1", "true", "yes", "on")
# Reviewer model — a fast non-thinking tier; the review is a rules checklist,
# not generation, so it must stay cheap and quick.
DESIGN_REVIEW_MODEL = os.getenv("DESIGN_REVIEW_MODEL", "deepseek-v4-flash")


def generation_outer_timeout_seconds(base: float = 180.0) -> float:
    """Outer wait_for budget for a full generate_website call.

    Callers that guard generation with their own asyncio.wait_for use this
    instead of a hardcoded number so the guard tracks the feature flags:
    with the premium design loop active on the GLM path, a healthy
    generation can legitimately take GLM (AI_GLM_TIMEOUT_SECONDS) + review
    (DESIGN_REVIEW_TIMEOUT_SECONDS) + one GLM revision, and the outer guard
    must not kill it mid-revision. Normal generations keep the tighter
    `base` budget. Reads the module flags at call time so env flips and
    test patches take effect without re-import.
    """
    budget = base
    if USE_GLM_FOR_HTML and PREMIUM_DESIGN_LOOP:
        # Two full GLM calls + the review cap + post-processing headroom.
        budget = max(budget, AI_GLM_TIMEOUT_SECONDS * 2 + DESIGN_REVIEW_TIMEOUT_SECONDS + 90.0)
    if design_plan_enabled():
        # Plan step + first HTML call + up to DESIGN_GATE_MAX_RETRIES
        # regenerations, each followed by a critique (screenshot + vision).
        html_cap = AI_GLM_TIMEOUT_SECONDS if USE_GLM_FOR_HTML else AI_PRIMARY_TIMEOUT_SECONDS
        per_attempt = DESIGN_CRITIQUE_TIMEOUT_SECONDS + design_critique.SCREENSHOT_TIMEOUT_SECONDS + 10.0
        budget = max(
            budget,
            AI_DESIGN_PLAN_TIMEOUT_SECONDS + html_cap * (1 + DESIGN_GATE_MAX_RETRIES)
            + per_attempt * (1 + DESIGN_GATE_MAX_RETRIES) + 90.0,
        )
    if image_provider() == "zai":
        # Z.ai images add up to the phase budget, plus one
        # in-flight image admitted just before the budget ran out (its own
        # generation + download timeouts + 429 backoffs + download-404
        # retry waits).
        budget += (
            zai_image_phase_budget_seconds()
            + ZAI_IMAGE_TIMEOUT_SECONDS * 2
            + sum(ZAI_IMAGE_RETRY_BACKOFF_SECONDS)
            + sum(ZAI_IMAGE_DOWNLOAD_RETRY_DELAYS_SECONDS)
        )
    return budget
# Hard cap on the DeepSeek review call. Deliberately tight: the review is
# optional polish and must never meaningfully delay generation.
DESIGN_REVIEW_TIMEOUT_SECONDS = float(os.getenv("DESIGN_REVIEW_TIMEOUT_SECONDS", "30"))
# Output cap for the critique JSON — {pass, violations, improvements} never
# legitimately needs more than this.
DESIGN_REVIEW_MAX_TOKENS = int(os.getenv("DESIGN_REVIEW_MAX_TOKENS", "2000"))

# Senior Designer mode — the design CONCEPT step (design_director.py). Before
# the HTML call, a fast model writes the site's own design concept (mood,
# palette, Google Fonts pairing, hero idea, page plan, signature details) as
# JSON; the pipeline validates it and wires its palette/fonts into the
# tailwind.config + Google Fonts <link> the HTML prompt injects. Strictly
# best-effort: any failure/timeout means "no concept" and the seeded design
# system fills in, exactly as before. Bounded tightly so it can never
# meaningfully delay a generation. Temperature is deliberately high — this
# is the creative step; the HTML step stays low-temperature for fidelity.
AI_DESIGN_CONCEPT_TIMEOUT_SECONDS = float(os.getenv("AI_DESIGN_CONCEPT_TIMEOUT_SECONDS", "75"))
AI_DESIGN_CONCEPT_MAX_TOKENS = int(os.getenv("AI_DESIGN_CONCEPT_MAX_TOKENS", "2200"))
AI_DESIGN_CONCEPT_TEMPERATURE = float(os.getenv("AI_DESIGN_CONCEPT_TEMPERATURE", "0.8"))

# Two-pass generation (design_plan.py). Pass 1 writes a validated DESIGN
# PLAN — a direction from the library, palette, type pairing, hero
# treatment, ONE signature element — and Pass 2 builds the HTML against it
# as a binding spec. Default ON; flip off to fall back to the older
# free-form concept step. The plan step never fails a generation: a slow,
# unavailable or unparseable model reply yields the deterministic library
# plan, which passes the same validation.
AI_DESIGN_PLAN_ENABLED = os.getenv("AI_DESIGN_PLAN_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
AI_DESIGN_PLAN_TIMEOUT_SECONDS = float(os.getenv("AI_DESIGN_PLAN_TIMEOUT_SECONDS", "75"))
AI_DESIGN_PLAN_MAX_TOKENS = int(os.getenv("AI_DESIGN_PLAN_MAX_TOKENS", "1800"))
# The plan is the one place a model's design judgement reaches a composed
# page (palette, type pairing, hero composition, layout), so the strongest
# model writes it: GLM first whenever a Z.ai key is set, DeepSeek as the
# fallback, the library plan after that. GLM reasons before it answers and
# its reasoning tokens count against max_tokens, hence the larger cap; the
# call gets its own time limit so a long think still leaves DeepSeek its
# turn inside AI_DESIGN_PLAN_TIMEOUT_SECONDS.
AI_DESIGN_PLAN_USE_GLM = os.getenv("AI_DESIGN_PLAN_USE_GLM", "true").strip().lower() in ("1", "true", "yes", "on")
AI_DESIGN_PLAN_GLM_TIMEOUT_SECONDS = float(os.getenv("AI_DESIGN_PLAN_GLM_TIMEOUT_SECONDS", "40"))
AI_DESIGN_PLAN_GLM_MAX_TOKENS = int(os.getenv("AI_DESIGN_PLAN_GLM_MAX_TOKENS", "6000"))
AI_DESIGN_PLAN_REASONING_EFFORT = os.getenv("AI_DESIGN_PLAN_REASONING_EFFORT", "high").strip().lower()
# Several plans in one reply (the style previews) at high effort ran past
# the time limit when measured (>40s for three; 16s at low, same quality
# of answer), so a multi-plan request reasons at the lighter level.
AI_DESIGN_PLAN_MULTI_REASONING_EFFORT = os.getenv("AI_DESIGN_PLAN_MULTI_REASONING_EFFORT", "low").strip().lower()
# Even at the lighter level a three-plan answer took 16-37s, so that
# request gets a longer step and a longer GLM turn inside it.
AI_DESIGN_PLAN_MULTI_TIMEOUT_SECONDS = float(os.getenv("AI_DESIGN_PLAN_MULTI_TIMEOUT_SECONDS", "100"))
AI_DESIGN_PLAN_MULTI_GLM_TIMEOUT_SECONDS = float(os.getenv("AI_DESIGN_PLAN_MULTI_GLM_TIMEOUT_SECONDS", "60"))
# Whatever the two limits are set to, GLM never takes more than this share
# of the step, so the fallback model always has time to answer.
GLM_FIRST_MAX_SHARE = 0.6


def plan_step_timeout(n_plans: int = 1) -> float:
    """The plan step's overall time limit: longer when several plans are
    asked for in one reply."""
    if n_plans <= 1:
        return AI_DESIGN_PLAN_TIMEOUT_SECONDS
    return max(AI_DESIGN_PLAN_TIMEOUT_SECONDS, AI_DESIGN_PLAN_MULTI_TIMEOUT_SECONDS)
PLAN_SYSTEM_PROMPT = (
    "You are a senior designer writing the design plan for a client's website. "
    "Respond with ONLY the JSON asked for — no markdown fences, no prose."
)


def design_plan_enabled() -> bool:
    raw = os.getenv("AI_DESIGN_PLAN_ENABLED", "true").strip().lower()
    return raw in ("1", "true", "yes", "on")


# Critique gate for two-pass generation: the anti-template lint always
# runs; the screenshot + vision critique runs when a vision-capable model
# is configured. Score < 7/10 (or any criterion < 5, or a lint failure)
# re-runs Pass 2 with the notes, at most DESIGN_GATE_MAX_RETRIES times,
# and the best-scoring attempt is served.
DESIGN_CRITIQUE_ENABLED = os.getenv("DESIGN_CRITIQUE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
DESIGN_CRITIQUE_MODEL = os.getenv("DESIGN_CRITIQUE_MODEL", "glm-4.5v")
DESIGN_CRITIQUE_TIMEOUT_SECONDS = float(os.getenv("DESIGN_CRITIQUE_TIMEOUT_SECONDS", "60"))
DESIGN_CRITIQUE_MAX_TOKENS = int(os.getenv("DESIGN_CRITIQUE_MAX_TOKENS", "1200"))
DESIGN_GATE_MAX_RETRIES = int(os.getenv("DESIGN_GATE_MAX_RETRIES", str(design_critique.MAX_RETRIES)))


# Round 2 (§A2): post-generation image check with the Qwen vision model.
IMAGE_CHECK_ENABLED = os.getenv("IMAGE_CHECK_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")
IMAGE_CHECK_TIMEOUT_SECONDS = float(os.getenv("IMAGE_CHECK_TIMEOUT_SECONDS", "30"))
IMAGE_CHECK_MAX_TOKENS = int(os.getenv("IMAGE_CHECK_MAX_TOKENS", "1024"))


def _is_drink_name(name: str) -> bool:
    from app.services.whatsapp_prefill import _DRINK_NAME_RE
    return bool(_DRINK_NAME_RE.search(str(name or "")))


def image_check_enabled() -> bool:
    raw = os.getenv("IMAGE_CHECK_ENABLED", "true").strip().lower()
    return raw in ("1", "true", "yes", "on")


def design_critique_enabled() -> bool:
    raw = os.getenv("DESIGN_CRITIQUE_ENABLED", "true").strip().lower()
    return raw in ("1", "true", "yes", "on")


# Page mode (quality system, stage 1). "deterministic": code composes every
# structural section (nav, hero, options strip, info banners, menu slot,
# coming soon, about, location, contact, footer) from the merchant's data;
# the design plan supplies the theme and one small model call writes the
# copy. "freeform": the model writes the whole page and the post-generation
# guards patch it (the pre-stage-1 pipeline, kept behind this flag).
PAGE_MODE_DETERMINISTIC = "deterministic"
PAGE_MODE_FREEFORM = "freeform"
AI_COPY_TIMEOUT_SECONDS = float(os.getenv("AI_COPY_TIMEOUT_SECONDS", "45"))
AI_COPY_MAX_TOKENS = int(os.getenv("AI_COPY_MAX_TOKENS", "900"))
AI_COPY_TEMPERATURE = float(os.getenv("AI_COPY_TEMPERATURE", "0.7"))
# Copy: GLM first when a Z.ai key is set (same reasoning as the plan), on
# the lightest reasoning level, with its own time limit and token cap.
AI_COPY_USE_GLM = os.getenv("AI_COPY_USE_GLM", "true").strip().lower() in ("1", "true", "yes", "on")
AI_COPY_GLM_TIMEOUT_SECONDS = float(os.getenv("AI_COPY_GLM_TIMEOUT_SECONDS", "25"))
AI_COPY_GLM_MAX_TOKENS = int(os.getenv("AI_COPY_GLM_MAX_TOKENS", "3000"))
AI_COPY_REASONING_EFFORT = os.getenv("AI_COPY_REASONING_EFFORT", "low").strip().lower()


def page_mode() -> str:
    """Read at call time so env flips and test patches take effect."""
    raw = os.getenv("BINAAPP_PAGE_MODE", PAGE_MODE_DETERMINISTIC).strip().lower()
    return PAGE_MODE_FREEFORM if raw in ("freeform", "ai", "llm", "legacy") else PAGE_MODE_DETERMINISTIC

# Output-budget contract, appended to every HTML-generating system prompt
# (designer mode, the _call_deepseek default, and GLM).
#
# Root cause of the blank-page failures: the model would elaborate the <head>
# stylesheet until the output cap ran out, and the response ended part-way
# through a CSS rule having never opened <body> — 90KB of CSS, no page. A
# document that never reached the content is worth nothing however good the
# CSS is, so the budget is stated as a priority order: finish the page first,
# then spend what is left on polish.
HTML_OUTPUT_BUDGET_PROMPT = (
    "OUTPUT BUDGET — your reply is hard-capped and is discarded if it is cut "
    "off before </html>. Finishing the document beats refining it: write every "
    "section of <body> and close </html> first, and spend the remaining budget "
    "on detail. Keep the stylesheet lean — style only classes the page actually "
    "uses, group shared rules instead of repeating them per section, and skip "
    "decorative rules you can live without. If you are running long, simplify "
    "the remaining sections rather than stopping mid-document."
)

# System prompt for the DeepSeek HTML call in designer mode. The guided-mode
# prompt ("follow constraints exactly") remains the default of _call_deepseek,
# so every other caller keeps its wording — both now carry the output budget.
DESIGNER_SYSTEM_PROMPT = (
    "You are a senior web designer and front-end developer at a boutique "
    "studio, building a real client's website. You own the visual design "
    "completely — composition, hierarchy, typography, colour, rhythm, "
    "detail — and you design for THIS business, never from a template. "
    "Two things are never yours to change: the client's facts (never invent "
    "or embellish data) and the technical contract in the brief (exact URLs, "
    "links, mobile layout, free icons, language). Output ONLY the complete "
    "HTML document — no explanations, no markdown.\n\n" + HTML_OUTPUT_BUDGET_PROMPT
)
CONCEPT_SYSTEM_PROMPT = (
    "You are a senior designer writing a design concept for a client. "
    "Respond with ONLY a single JSON object — no markdown fences, no prose."
)


# Per-call timeout for the optional Qwen copywriting refinement pass in
# generate_website. Deliberately well under the 240s httpx client default so a
# slow polish pass can never delay (or fail) an otherwise-working generation —
# on timeout we ship the un-refined DeepSeek HTML.
AI_QWEN_REFINE_TIMEOUT_SECONDS = float(os.getenv("AI_QWEN_REFINE_TIMEOUT_SECONDS", "60"))
# The copy-refine pass can be switched off like the CSS pass below. Default ON
# (the behaviour before this flag existed). Every run in the week to 21 Sep
# hit the 60s timeout and shipped un-refined, so the pass was costing a
# minute of wall-clock per generation and changing nothing.
AI_QWEN_REFINE_ENABLED = os.getenv("AI_QWEN_REFINE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")

# Optional second Qwen pass that refines ONLY the CSS/visual styling of the
# finished page (spacing, type scale, colour restraint, shadows, hierarchy)
# while keeping all HTML structure, ids, JS, and image src byte-identical.
# Ships dark: default OFF. Enable via env only against a verified-clean
# baseline. Like the copy-refine pass it is non-blocking — bounded by its own
# short timeout and falling back to the un-refined HTML on any failure.
AI_QWEN_CSS_REFINE_ENABLED = os.getenv("AI_QWEN_CSS_REFINE_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
AI_QWEN_CSS_REFINE_TIMEOUT_SECONDS = float(os.getenv("AI_QWEN_CSS_REFINE_TIMEOUT_SECONDS", "60"))


@contextmanager
def _timed_step(step_name: str, timings: Dict[str, float], outcomes: Optional[Dict[str, str]] = None):
    """
    Measure wall-clock duration of a block and record it on `timings`.

    Works around `await` calls because only the enter/exit points read the
    clock — the event loop can suspend inside the block and the measurement
    remains accurate.

    ``outcomes`` is how a step says what it actually DID. A duration on its
    own cannot: mkl recorded ``qwen_refine: 60.003`` and
    ``qwen_css_refine: 60.002``, which reads as two steps that ran for a
    minute and finished. Both had timed out and been discarded. The
    behaviour is right (a polish pass must never fail a working
    generation), but the record said "complete" for something that did
    nothing, and that is how a degraded pipeline stays invisible.
    """
    start = time.time()
    if outcomes is not None:
        outcomes.setdefault(step_name, "ran")
    try:
        yield
    finally:
        elapsed = time.time() - start
        # If the same step runs multiple times (e.g. two extract passes),
        # sum the durations rather than overwriting.
        timings[step_name] = round(timings.get(step_name, 0.0) + elapsed, 3)
        logger.info(f"⏱️  {step_name}: {elapsed:.2f}s")


# Patterns for extracting theme tokens out of the generated HTML, so the
# injected widgets can inherit the site's palette via CSS variables. We
# look in three places (in order): explicit --primary / --primary-color
# CSS variables, Tailwind config `colors: { primary: '...', secondary:
# '...' }` blocks (the quoted-hex patterns match both inline tailwind.config
# scripts and generated CSS-in-JS), and named `--bg-color` /
# `--surface-color` from our own _build_strict_prompt preamble. First
# match wins.
_THEME_PRIMARY_PATTERNS = [
    re.compile(r"--primary-color\s*:\s*(#[0-9a-fA-F]{3,8})"),
    re.compile(r"--primary\s*:\s*(#[0-9a-fA-F]{3,8})"),
    # Tailwind config form. The KEY is itself quoted in the emitted config
    # ("'primary': '#B91C1C'"), so the closing quote must be optional —
    # without it this never matched and every widget fell back to the
    # neutral grey instead of the site's own colour.
    re.compile(r"['\"]?primary['\"]?\s*:\s*['\"](#[0-9a-fA-F]{3,8})['\"]"),
]
_THEME_SECONDARY_PATTERNS = [
    re.compile(r"--secondary-color\s*:\s*(#[0-9a-fA-F]{3,8})"),
    re.compile(r"--secondary\s*:\s*(#[0-9a-fA-F]{3,8})"),
    # Tailwind config form. The KEY is itself quoted in the emitted config
    # ("'secondary': '#B91C1C'"), so the closing quote must be optional —
    # without it this never matched and every widget fell back to the
    # neutral grey instead of the site's own colour.
    re.compile(r"['\"]?secondary['\"]?\s*:\s*['\"](#[0-9a-fA-F]{3,8})['\"]"),
]
_THEME_ACCENT_PATTERNS = [
    re.compile(r"--accent-color\s*:\s*(#[0-9a-fA-F]{3,8})"),
    re.compile(r"--accent\s*:\s*(#[0-9a-fA-F]{3,8})"),
    # Tailwind config form. The KEY is itself quoted in the emitted config
    # ("'accent': '#B91C1C'"), so the closing quote must be optional —
    # without it this never matched and every widget fell back to the
    # neutral grey instead of the site's own colour.
    re.compile(r"['\"]?accent['\"]?\s*:\s*['\"](#[0-9a-fA-F]{3,8})['\"]"),
]
_THEME_SURFACE_PATTERNS = [
    re.compile(r"--surface-color\s*:\s*(#[0-9a-fA-F]{3,8})"),
    re.compile(r"--bg-color\s*:\s*(#[0-9a-fA-F]{3,8})"),
]


def extract_theme_tokens(html: str) -> Dict[str, str]:
    """Pull primary / secondary / accent / surface colours out of generated
    HTML (CSS variables or Tailwind config colour blocks).

    Best-effort: returns whatever it can find. Callers should treat
    missing keys as "fall back to widget default". Used by the injection
    layer so widgets inherit the AI-chosen palette instead of hard-coding
    the orange/green defaults.
    """
    if not html:
        return {}

    tokens: Dict[str, str] = {}
    for label, patterns in (
        ("primary", _THEME_PRIMARY_PATTERNS),
        ("secondary", _THEME_SECONDARY_PATTERNS),
        ("accent", _THEME_ACCENT_PATTERNS),
        ("surface", _THEME_SURFACE_PATTERNS),
    ):
        for pattern in patterns:
            match = pattern.search(html)
            if match:
                tokens[label] = match.group(1)
                break
    return tokens


# Import Stability AI service
try:
    from app.services.stability_service import (
        generate_malaysian_image,
        save_image_to_storage,
        get_malaysian_prompt,  # noqa: F401  (re-exported / availability guard)
        MALAYSIAN_PROMPTS,  # noqa: F401  (re-exported / availability guard)
    )
    STABILITY_AVAILABLE = True
except ImportError:
    logger.warning("⚠️ Stability AI service not available")
    STABILITY_AVAILABLE = False


#: Marks a picture that was still generating when its build finished.
_LATE = object()

#: Which build the image being generated belongs to (for the queue's
#: per-build numbers when the provider refuses a request).
_IMAGE_OWNER: "contextvars.ContextVar[str]" = contextvars.ContextVar("binaapp_image_owner", default="")

#: The state of ONE build. AIService is one object for the whole process
#: and used to keep what it learned about "the" build on itself
#: (``self._ai_image_urls``, ``self._last_color_mode`` ...). Two builds
#: running at once then read each other's values at every ``await``: the
#: wrong pictures labelled, the wrong colour mode enforced. The names in
#: PER_BUILD_ATTRS now live in a dict held by this context variable:
#: ``generate_website`` starts a fresh one, every task it spawns shares
#: it, and another build (another task) has its own. Outside a build the
#: attributes behave as plain instance attributes, as before.
_BUILD_STATE: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar("binaapp_build_state", default=None)

PER_BUILD_ATTRS = (
    "_ai_image_urls", "_menu_photo_urls",
    "_last_brief_facts", "_last_color_mode", "_last_copy", "_last_copy_claims", "_last_design_concept",
    "_last_design_plan", "_last_extract_info", "_last_fact_guard", "_last_hierarchy", "_last_image_outcome",
    "_last_image_rejections", "_last_menu_fidelity", "_last_menu_source", "_last_palette",
    "_last_placeholder_examples", "_last_plan_gate", "_last_poster_uploads", "_last_sanitizer_trace",
    "_last_site_spec", "_last_template_hours", "_last_theme", "_last_copy_obj", "_late_images",
)


def _per_build(name: str) -> property:
    def _get(self):
        state = _BUILD_STATE.get()
        if state is not None and name in state:
            return state[name]
        try:
            return self.__dict__[name]
        except KeyError:
            raise AttributeError(name) from None

    def _set(self, value):
        state = _BUILD_STATE.get()
        if state is not None:
            state[name] = value
        # Also on the object, as before: a caller outside the build's task
        # (a script after asyncio.run, a test) reads the last build's value.
        self.__dict__[name] = value

    def _del(self):
        state = _BUILD_STATE.get()
        if state is not None:
            state.pop(name, None)
        self.__dict__.pop(name, None)

    return property(_get, _set, _del)


def start_build_state() -> Dict[str, Any]:
    """A fresh state for the build that starts in this task."""
    state: Dict[str, Any] = {}
    _BUILD_STATE.set(state)
    return state


class AIService:
    """AI Service with strict anti-placeholder enforcement"""

    # FOOD IMAGES - Unique Unsplash images for each dish category
    FOOD_IMAGES = {
        "nasi kandar": "https://images.unsplash.com/photo-1563379091339-03b21ab4a4f8?w=600&q=80",
        "nasi lemak": "https://images.unsplash.com/photo-1590301157890-4810ed352733?w=600&q=80",
        "nasi goreng": "https://images.unsplash.com/photo-1603133872878-684f208fb84b?w=600&q=80",
        "nasi kerabu": "https://images.unsplash.com/photo-1596040033229-a0b3b7b43107?w=600&q=80",
        "nasi ayam": "https://images.unsplash.com/photo-1603360946369-dc9bb6258143?w=600&q=80",
        "nasi briyani": "https://images.unsplash.com/photo-1589302168068-964664d93dc0?w=600&q=80",

        "ayam goreng": "https://images.unsplash.com/photo-1626645738196-c2a7c87a8f58?w=600&q=80",
        "ayam percik": "https://images.unsplash.com/photo-1598103442097-8b74394b95c6?w=600&q=80",
        "rendang": "https://images.unsplash.com/photo-1574484284002-952d92456975?w=600&q=80",

        "ikan bakar": "https://images.unsplash.com/photo-1580476262798-bddd9f4b7369?w=600&q=80",
        "ikan": "https://images.unsplash.com/photo-1519708227418-c8fd9a32b7a2?w=600&q=80",

        "mee goreng": "https://images.unsplash.com/photo-1617093727343-374698b1b08d?w=600&q=80",
        "char kway teow": "https://images.unsplash.com/photo-1569718212165-3a8278d5f624?w=600&q=80",
        "laksa": "https://images.unsplash.com/photo-1582878826629-29b7ad1cdc43?w=600&q=80",
        "hokkien mee": "https://images.unsplash.com/photo-1612927601601-6638404737ce?w=600&q=80",
        "mee rebus": "https://images.unsplash.com/photo-1585032226651-759b368d7246?w=600&q=80",

        "roti canai": "https://images.unsplash.com/photo-1589301760014-d929f3979dbc?w=600&q=80",
        "roti": "https://images.unsplash.com/photo-1601050690597-df0568f70950?w=600&q=80",
        "murtabak": "https://images.unsplash.com/photo-1599020792689-9fde458e7e17?w=600&q=80",

        "satay": "https://images.unsplash.com/photo-1529563021893-cc83c992d75d?w=600&q=80",

        "pelbagai lauk": "https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=600&q=80",
        "lauk": "https://images.unsplash.com/photo-1555939594-58d7cb561ad1?w=600&q=80",

        "teh tarik": "https://images.unsplash.com/photo-1594631661960-17f1e5fc3d08?w=600&q=80",
        "kopi": "https://images.unsplash.com/photo-1509042239860-f550ce710b93?w=600&q=80",

        "cendol": "https://images.unsplash.com/photo-1563805042-7684c019e1cb?w=600&q=80",
        "ais kacang": "https://images.unsplash.com/photo-1488477181946-6428a0291777?w=600&q=80",

        # Generic fallback
        "default": "https://images.unsplash.com/photo-1546069901-ba9599a7e63c?w=600&q=80"
    }

    # COMPREHENSIVE BUSINESS IMAGES - Verified URLs for Malaysian Businesses
    BUSINESS_IMAGES = {
        # ===== MALAYSIAN FASHION & CLOTHING =====
        "baju kurung": "https://images.unsplash.com/photo-1583623025817-d180a2221d0a?w=600&q=80",  # Traditional Malay dress
        "baju melayu": "https://images.unsplash.com/photo-1583623025817-d180a2221d0a?w=600&q=80",
        "kurung": "https://images.unsplash.com/photo-1583623025817-d180a2221d0a?w=600&q=80",

        "tudung": "https://images.unsplash.com/photo-1601924357840-3e2a98b997f5?w=600&q=80",  # Hijab/headscarf
        "hijab": "https://images.unsplash.com/photo-1601924357840-3e2a98b997f5?w=600&q=80",
        "shawl": "https://images.unsplash.com/photo-1610976215686-875f2da6f249?w=600&q=80",
        "scarf": "https://images.unsplash.com/photo-1610976215686-875f2da6f249?w=600&q=80",

        "kebaya": "https://images.unsplash.com/photo-1594633312681-425c7b97ccd1?w=600&q=80",  # Traditional blouse
        "baju kebaya": "https://images.unsplash.com/photo-1594633312681-425c7b97ccd1?w=600&q=80",

        "pakaian": "https://images.unsplash.com/photo-1489987707025-afc232f7ea0f?w=600&q=80",  # General clothing
        "fashion": "https://images.unsplash.com/photo-1489987707025-afc232f7ea0f?w=600&q=80",
        "clothing": "https://images.unsplash.com/photo-1489987707025-afc232f7ea0f?w=600&q=80",
        "boutique": "https://images.unsplash.com/photo-1441986300917-64674bd600d8?w=600&q=80",

        # Fashion accessories
        "brooch": "https://images.unsplash.com/photo-1515562141207-7a88fb7ce338?w=600&q=80",
        "accessories": "https://images.unsplash.com/photo-1492707892479-7bc8d5a4ee93?w=600&q=80",
        "jewelry": "https://images.unsplash.com/photo-1515562141207-7a88fb7ce338?w=600&q=80",
        "anting": "https://images.unsplash.com/photo-1535632066927-ab7c9ab60908?w=600&q=80",  # Earrings
        "rantai": "https://images.unsplash.com/photo-1599643478518-a784e5dc4c8f?w=600&q=80",  # Necklace

        # ===== HAIR SALON SERVICES =====
        "salon": "https://images.unsplash.com/photo-1560066984-138dadb4c035?w=600&q=80",
        "hair salon": "https://images.unsplash.com/photo-1560066984-138dadb4c035?w=600&q=80",
        "salon rambut": "https://images.unsplash.com/photo-1560066984-138dadb4c035?w=600&q=80",

        "haircut": "https://images.unsplash.com/photo-1522337360788-8b13dee7a37e?w=600&q=80",
        "potong rambut": "https://images.unsplash.com/photo-1522337360788-8b13dee7a37e?w=600&q=80",
        "gunting rambut": "https://images.unsplash.com/photo-1522337360788-8b13dee7a37e?w=600&q=80",

        "hair coloring": "https://images.unsplash.com/photo-1559599101-f09722fb4948?w=600&q=80",
        "hair color": "https://images.unsplash.com/photo-1559599101-f09722fb4948?w=600&q=80",
        "cat rambut": "https://images.unsplash.com/photo-1559599101-f09722fb4948?w=600&q=80",
        "warna rambut": "https://images.unsplash.com/photo-1559599101-f09722fb4948?w=600&q=80",

        "hair treatment": "https://images.unsplash.com/photo-1521590832167-7bcbfaa6381f?w=600&q=80",
        "rawatan rambut": "https://images.unsplash.com/photo-1521590832167-7bcbfaa6381f?w=600&q=80",
        "hair spa": "https://images.unsplash.com/photo-1521590832167-7bcbfaa6381f?w=600&q=80",

        "hair styling": "https://images.unsplash.com/photo-1562322140-8baeececf3df?w=600&q=80",
        "styling": "https://images.unsplash.com/photo-1562322140-8baeececf3df?w=600&q=80",
        "blowdry": "https://images.unsplash.com/photo-1562322140-8baeececf3df?w=600&q=80",

        # ===== BEAUTY & SPA SERVICES =====
        "beauty": "https://images.unsplash.com/photo-1570172619644-dfd03ed5d881?w=600&q=80",
        "kecantikan": "https://images.unsplash.com/photo-1570172619644-dfd03ed5d881?w=600&q=80",
        "beauty salon": "https://images.unsplash.com/photo-1570172619644-dfd03ed5d881?w=600&q=80",

        "facial": "https://images.unsplash.com/photo-1616394584738-fc6e612e71b9?w=600&q=80",
        "facial treatment": "https://images.unsplash.com/photo-1616394584738-fc6e612e71b9?w=600&q=80",
        "rawatan muka": "https://images.unsplash.com/photo-1616394584738-fc6e612e71b9?w=600&q=80",

        "spa": "https://images.unsplash.com/photo-1544161515-4ab6ce6db874?w=600&q=80",
        "massage": "https://images.unsplash.com/photo-1519823551278-64ac92734fb1?w=600&q=80",
        "urut": "https://images.unsplash.com/photo-1519823551278-64ac92734fb1?w=600&q=80",
        "body massage": "https://images.unsplash.com/photo-1519823551278-64ac92734fb1?w=600&q=80",

        "manicure": "https://images.unsplash.com/photo-1604654894610-df63bc536371?w=600&q=80",
        "pedicure": "https://images.unsplash.com/photo-1604654894610-df63bc536371?w=600&q=80",
        "nails": "https://images.unsplash.com/photo-1604654894610-df63bc536371?w=600&q=80",
        "nail salon": "https://images.unsplash.com/photo-1604654894610-df63bc536371?w=600&q=80",

        "makeup": "https://images.unsplash.com/photo-1487412947147-5cebf100ffc2?w=600&q=80",
        "makeover": "https://images.unsplash.com/photo-1487412947147-5cebf100ffc2?w=600&q=80",
        "solek": "https://images.unsplash.com/photo-1487412947147-5cebf100ffc2?w=600&q=80",

        # ===== CAR & AUTOMOTIVE SERVICES =====
        "car wash": "https://images.unsplash.com/photo-1601362840469-51e4d8d58785?w=600&q=80",
        "cuci kereta": "https://images.unsplash.com/photo-1601362840469-51e4d8d58785?w=600&q=80",
        "auto wash": "https://images.unsplash.com/photo-1601362840469-51e4d8d58785?w=600&q=80",

        "bengkel": "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3?w=600&q=80",
        "workshop": "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3?w=600&q=80",
        "car repair": "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3?w=600&q=80",
        "auto repair": "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3?w=600&q=80",
        "mechanic": "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3?w=600&q=80",

        "car service": "https://images.unsplash.com/photo-1625047509168-a7026f36de04?w=600&q=80",
        "servis kereta": "https://images.unsplash.com/photo-1625047509168-a7026f36de04?w=600&q=80",
        "auto service": "https://images.unsplash.com/photo-1625047509168-a7026f36de04?w=600&q=80",

        "tire service": "https://images.unsplash.com/photo-1592840496694-26d035b52b48?w=600&q=80",
        "tayar": "https://images.unsplash.com/photo-1592840496694-26d035b52b48?w=600&q=80",
        "tyre": "https://images.unsplash.com/photo-1592840496694-26d035b52b48?w=600&q=80",

        "kereta": "https://images.unsplash.com/photo-1492144534655-ae79c964c9d7?w=600&q=80",  # General car
        "car": "https://images.unsplash.com/photo-1492144534655-ae79c964c9d7?w=600&q=80",
        "automotive": "https://images.unsplash.com/photo-1492144534655-ae79c964c9d7?w=600&q=80",

        # ===== GENERAL BUSINESS CATEGORIES =====
        "bakery": "https://images.unsplash.com/photo-1509440159596-0249088772ff?w=600&q=80",
        # Fix malformed Unsplash URL (was breaking image loads)
        "kedai roti": "https://images.unsplash.com/photo-1509440159596-0249088772ff?w=600&q=80",
        "cake": "https://images.unsplash.com/photo-1578985545062-69928b1d9587?w=600&q=80",
        "kek": "https://images.unsplash.com/photo-1578985545062-69928b1d9587?w=600&q=80",

        "florist": "https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=600&q=80",
        "bunga": "https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=600&q=80",
        "flowers": "https://images.unsplash.com/photo-1490750967868-88aa4486c946?w=600&q=80",

        "pet shop": "https://images.unsplash.com/photo-1514888286974-6c03e2ca1dba?w=600&q=80",
        "kedai haiwan": "https://images.unsplash.com/photo-1514888286974-6c03e2ca1dba?w=600&q=80",
        "pet": "https://images.unsplash.com/photo-1514888286974-6c03e2ca1dba?w=600&q=80",

        "grocery": "https://images.unsplash.com/photo-1534723452862-4c874018d66d?w=600&q=80",
        "kedai runcit": "https://images.unsplash.com/photo-1534723452862-4c874018d66d?w=600&q=80",
        "mini market": "https://images.unsplash.com/photo-1534723452862-4c874018d66d?w=600&q=80",

        "laundry": "https://images.unsplash.com/photo-1517677208171-0bc6725a3e60?w=600&q=80",
        "dobi": "https://images.unsplash.com/photo-1517677208171-0bc6725a3e60?w=600&q=80",

        "cafe": "https://images.unsplash.com/photo-1554118811-1e0d58224f24?w=600&q=80",
        "kafe": "https://images.unsplash.com/photo-1554118811-1e0d58224f24?w=600&q=80",
        "coffee": "https://images.unsplash.com/photo-1509042239860-f550ce710b93?w=600&q=80",

        "restaurant": "https://images.unsplash.com/photo-1517248135467-4c7edcad34c4?w=600&q=80",
        # Fix malformed Unsplash URL (was breaking image loads)
        "restoran": "https://images.unsplash.com/photo-1517248135467-4c7edcad34c4?w=600&q=80",

        # ===== PHOTOGRAPHY & GALLERY =====
        "photography": "https://images.unsplash.com/photo-1542038784456-1ea8e935640e?w=600&q=80",
        "fotografi": "https://images.unsplash.com/photo-1542038784456-1ea8e935640e?w=600&q=80",
        "photographer": "https://images.unsplash.com/photo-1542038784456-1ea8e935640e?w=600&q=80",
        "jurugambar": "https://images.unsplash.com/photo-1542038784456-1ea8e935640e?w=600&q=80",

        "gallery": "https://images.unsplash.com/photo-1513364776144-60967b0f800f?w=600&q=80",  # Art gallery
        "galeri": "https://images.unsplash.com/photo-1513364776144-60967b0f800f?w=600&q=80",
        "portfolio": "https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=600&q=80",

        "studio": "https://images.unsplash.com/photo-1598488035139-bdbb2231ce04?w=600&q=80",

        # Generic fallback
        "business": "https://images.unsplash.com/photo-1497366216548-37526070297c?w=600&q=80",
        "perniagaan": "https://images.unsplash.com/photo-1497366216548-37526070297c?w=600&q=80",
        "default": "https://images.unsplash.com/photo-1546069901-ba9599a7e63c?w=600&q=80"
    }

    # ROTATING FALLBACK POOLS - when no specific keyword matches, pick deterministically
    # from a pool so different items get different images instead of all sharing one fallback.
    # Each pool has 5-6 distinct, high-quality Unsplash photos for its category.
    FALLBACK_IMAGE_POOLS = {
        "photography": [
            "https://images.unsplash.com/photo-1542038784456-1ea8e935640e?w=600&q=80",
            "https://images.unsplash.com/photo-1452587925148-ce544e77e70d?w=600&q=80",
            "https://images.unsplash.com/photo-1554048612-b6a482bc67e5?w=600&q=80",
            "https://images.unsplash.com/photo-1500051638674-ff996a0ec29e?w=600&q=80",
            "https://images.unsplash.com/photo-1516035069371-29a1b244cc32?w=600&q=80",
            "https://images.unsplash.com/photo-1502920917128-1aa500764cbd?w=600&q=80",
        ],
        "events": [
            "https://images.unsplash.com/photo-1519167758481-83f550bb49b3?w=600&q=80",
            "https://images.unsplash.com/photo-1464366400600-7168b8af9bc3?w=600&q=80",
            "https://images.unsplash.com/photo-1511795409834-ef04bbd61622?w=600&q=80",
            "https://images.unsplash.com/photo-1478146896981-b80fe463b330?w=600&q=80",
            "https://images.unsplash.com/photo-1530023367847-a683933f4172?w=600&q=80",
            "https://images.unsplash.com/photo-1505373877841-8d25f7d46678?w=600&q=80",
        ],
        "wedding": [
            "https://images.unsplash.com/photo-1519741497674-611481863552?w=600&q=80",
            "https://images.unsplash.com/photo-1465495976277-4387d4b0e4a6?w=600&q=80",
            "https://images.unsplash.com/photo-1511795409834-ef04bbd61622?w=600&q=80",
            "https://images.unsplash.com/photo-1520854221256-17451cc331bf?w=600&q=80",
            "https://images.unsplash.com/photo-1606216794074-735e91aa2c92?w=600&q=80",
            "https://images.unsplash.com/photo-1519225421980-715cb0215aed?w=600&q=80",
        ],
        "corporate": [
            "https://images.unsplash.com/photo-1515187029135-18ee286d815b?w=600&q=80",
            "https://images.unsplash.com/photo-1540575467063-178a50c2df87?w=600&q=80",
            "https://images.unsplash.com/photo-1560439514-4e9645039924?w=600&q=80",
            "https://images.unsplash.com/photo-1511578314322-379afb476865?w=600&q=80",
            "https://images.unsplash.com/photo-1556761175-5973dc0f32e7?w=600&q=80",
            "https://images.unsplash.com/photo-1552664730-d307ca884978?w=600&q=80",
        ],
        "food": [
            "https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=600&q=80",
            "https://images.unsplash.com/photo-1555939594-58d7cb561ad1?w=600&q=80",
            "https://images.unsplash.com/photo-1546069901-ba9599a7e63c?w=600&q=80",
            "https://images.unsplash.com/photo-1565299624946-b28f40a0ae38?w=600&q=80",
            "https://images.unsplash.com/photo-1540189549336-e6e99c3679fe?w=600&q=80",
            "https://images.unsplash.com/photo-1432139509613-5c4255815697?w=600&q=80",
        ],
        "services": [
            "https://images.unsplash.com/photo-1497366216548-37526070297c?w=600&q=80",
            "https://images.unsplash.com/photo-1521791136064-7986c2920216?w=600&q=80",
            "https://images.unsplash.com/photo-1556761175-b413da4baf72?w=600&q=80",
            "https://images.unsplash.com/photo-1542744173-8e7e53415bb0?w=600&q=80",
            "https://images.unsplash.com/photo-1517245386807-bb43f82c33c4?w=600&q=80",
            "https://images.unsplash.com/photo-1551836022-deb4988cc6c0?w=600&q=80",
        ],
        "retail": [
            "https://images.unsplash.com/photo-1441986300917-64674bd600d8?w=600&q=80",
            "https://images.unsplash.com/photo-1555529669-e69e7aa0ba9a?w=600&q=80",
            "https://images.unsplash.com/photo-1472851294608-062f824d29cc?w=600&q=80",
            "https://images.unsplash.com/photo-1483985988355-763728e1935b?w=600&q=80",
            "https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=600&q=80",
            "https://images.unsplash.com/photo-1489987707025-afc232f7ea0f?w=600&q=80",
        ],
        "beauty": [
            "https://images.unsplash.com/photo-1570172619644-dfd03ed5d881?w=600&q=80",
            "https://images.unsplash.com/photo-1596462502278-27bfdc403348?w=600&q=80",
            "https://images.unsplash.com/photo-1487412947147-5cebf100ffc2?w=600&q=80",
            "https://images.unsplash.com/photo-1560066984-138dadb4c035?w=600&q=80",
            "https://images.unsplash.com/photo-1516975080664-ed2fc6a32937?w=600&q=80",
            "https://images.unsplash.com/photo-1522337360788-8b13dee7a37e?w=600&q=80",
        ],
        "fashion": [
            "https://images.unsplash.com/photo-1489987707025-afc232f7ea0f?w=600&q=80",
            "https://images.unsplash.com/photo-1441984904996-e0b6ba687e04?w=600&q=80",
            "https://images.unsplash.com/photo-1469334031218-e382a71b716b?w=600&q=80",
            "https://images.unsplash.com/photo-1483985988355-763728e1935b?w=600&q=80",
            "https://images.unsplash.com/photo-1445205170230-053b83016050?w=600&q=80",
            "https://images.unsplash.com/photo-1525507119028-ed4c629a60a3?w=600&q=80",
        ],
        "automotive": [
            "https://images.unsplash.com/photo-1492144534655-ae79c964c9d7?w=600&q=80",
            "https://images.unsplash.com/photo-1486262715619-67b85e0b08d3?w=600&q=80",
            "https://images.unsplash.com/photo-1601362840469-51e4d8d58785?w=600&q=80",
            "https://images.unsplash.com/photo-1625047509168-a7026f36de04?w=600&q=80",
            "https://images.unsplash.com/photo-1503376780353-7e6692767b70?w=600&q=80",
            "https://images.unsplash.com/photo-1533473359331-0135ef1b58bf?w=600&q=80",
        ],
    }

    # MALAY KEYWORD DICTIONARY - maps Malay/BM terms to fallback pool categories.
    # Covers terms that kept slipping through the English-only matcher in production
    # (e.g. "upacara", "majlis", "jaringan", "korporat", "perkahwinan").
    MALAY_KEYWORD_TO_POOL = {
        # Events, ceremonies, gatherings
        "upacara": "events",          # ceremony
        "majlis": "events",           # formal gathering/ceremony
        "acara": "events",            # event
        "sambutan": "events",         # celebration
        "perayaan": "events",         # festival/celebration
        "keraian": "events",          # festivity
        "perhimpunan": "events",      # assembly
        "perjumpaan": "events",       # meeting/gathering
        "jamuan": "events",           # banquet/feast
        "pertemuan": "events",        # meeting

        # Wedding specific
        "perkahwinan": "wedding",     # wedding
        "kahwin": "wedding",          # marry
        "pengantin": "wedding",       # bride/groom
        "nikah": "wedding",           # nuptials
        "resepsi": "wedding",         # reception
        "bertunang": "wedding",       # engagement
        "pertunangan": "wedding",     # engagement

        # Corporate / business
        "korporat": "corporate",      # corporate
        "jaringan": "corporate",      # networking
        "syarikat": "corporate",      # company
        "perniagaan": "corporate",    # business
        "persidangan": "corporate",   # conference
        "mesyuarat": "corporate",     # meeting
        "seminar": "corporate",
        "bengkel korporat": "corporate",

        # Photography / media (Malay phrasing)
        "gambar": "photography",      # picture
        "foto": "photography",        # photo
        "jurufoto": "photography",    # photographer
        "jurugambar": "photography",  # photographer
        "rakaman": "photography",     # recording/shoot
        "penggambaran": "photography",# filming/shooting session

        # Modifiers / context (not category-specific; resolved via business_type)
        "intim": None,                # intimate - context-dependent
        "butiran": None,              # details
        "detail": None,

        # Food & beverage (Malay)
        "makanan": "food",
        "minuman": "food",
        "hidangan": "food",           # dish/serving
        "menu": "food",
        "masakan": "food",            # cuisine
        "juadah": "food",             # meal/feast food

        # Fashion
        "baju": "fashion",
        "pakaian": "fashion",
        "fesyen": "fashion",
        "butik": "fashion",

        # Services
        "perkhidmatan": "services",
        "servis": "services",
    }

    # MALAYSIAN FOOD PROMPTS - 60+ Authentic Malaysian Dishes
    MALAYSIAN_FOOD_PROMPTS = {
        # Rice Dishes
        "nasi lemak": "Malaysian nasi lemak plate with fragrant coconut rice, crispy fried anchovies (ikan bilis), roasted peanuts, hard-boiled egg, cucumber slices, and spicy sambal sauce",
        "nasi kandar": "Malaysian nasi kandar plate with steamed white rice, rich curry gravy, fried chicken, okra in curry sauce, and pickled vegetables",
        "nasi kerabu": "Malaysian nasi kerabu blue rice dish with herbs, kerisik (toasted coconut), fish crackers, salted egg, and ulam (raw vegetables)",
        "nasi dagang": "Malaysian nasi dagang brown rice with tuna curry, pickled vegetables, and hard-boiled egg",
        "nasi goreng": "Malaysian nasi goreng fried rice with egg, vegetables, chicken, shrimp paste, and cucumber garnish",
        "nasi ayam": "Malaysian chicken rice with poached chicken slices, fragrant rice, cucumber, and chili sauce",
        "nasi tomato": "Malaysian nasi tomato red rice cooked with tomatoes, spices, raisins, and cashew nuts",
        "nasi minyak": "Malaysian nasi minyak ghee rice with aromatic spices, garnished with fried onions and cashews",
        "nasi briyani": "Malaysian nasi briyani spiced rice with tender chicken or lamb, yogurt, and aromatic spices",
        "nasi hujan panas": "Malaysian nasi hujan panas rice with anchovies, peanuts, and spicy sambal",

        # Noodle Dishes
        "mee goreng": "Malaysian mee goreng yellow noodles stir-fried with tofu, vegetables, egg, and spicy sauce",
        "char kway teow": "Malaysian char kway teow flat rice noodles wok-fried with prawns, cockles, egg, bean sprouts, and soy sauce",
        "laksa": "Malaysian laksa spicy noodle soup with thick rice noodles, fish broth, tamarind, and coconut milk",
        "assam laksa": "Malaysian assam laksa sour fish noodle soup with mackerel, tamarind, mint, and pineapple",
        "curry laksa": "Malaysian curry laksa coconut curry noodle soup with tofu puffs, prawns, and bean sprouts",
        "mee rebus": "Malaysian mee rebus yellow noodles in thick sweet potato gravy with egg, tofu, and lime",
        "mee bandung": "Malaysian mee bandung noodles in spicy tomato-based gravy with prawns and vegetables",
        "hokkien mee": "Malaysian Hokkien mee thick noodles braised in dark soy sauce with pork, seafood, and cabbage",
        "pan mee": "Malaysian pan mee handmade flat noodles in anchovy broth with minced pork, mushrooms, and fried anchovies",
        "wantan mee": "Malaysian wantan mee egg noodles with char siu (BBQ pork), wonton dumplings, and dark soy sauce",
        "kolo mee": "Malaysian kolo mee Sarawak-style springy noodles with char siu, minced pork, and fried shallots",
        "maggi goreng": "Malaysian maggi goreng instant noodles stir-fried with egg, vegetables, and spicy sauce",
        "mihun goreng": "Malaysian mihun goreng rice vermicelli stir-fried with vegetables, egg, and meat",
        "kuey teow goreng": "Malaysian kuey teow goreng flat rice noodles stir-fried with prawns and vegetables",

        # Meat Dishes
        "rendang": "Malaysian beef rendang slow-cooked in thick spicy coconut curry with lemongrass and galangal",
        "ayam percik": "Malaysian ayam percik grilled chicken with spicy coconut gravy",
        "ayam masak merah": "Malaysian ayam masak merah chicken in red tomato chili gravy",
        "ayam goreng berempah": "Malaysian ayam goreng berempah spiced fried chicken with turmeric and herbs",
        "gulai kambing": "Malaysian gulai kambing lamb curry in spicy coconut gravy",
        "daging masak hitam": "Malaysian daging masak hitam beef in thick dark soy sauce with spices",
        "sambal udang": "Malaysian sambal udang prawns in spicy chili sambal sauce",
        "ikan bakar": "Malaysian ikan bakar grilled fish with sambal and lime",
        "ikan patin masak tempoyak": "Malaysian ikan patin fish curry with fermented durian paste",
        "asam pedas": "Malaysian asam pedas sour and spicy fish stew with tamarind and chilies",
        "gulai ikan": "Malaysian gulai ikan fish curry in turmeric coconut gravy",

        # Satay & Grilled
        "satay": "Malaysian chicken satay skewers grilled over charcoal with peanut sauce, cucumber, and onions",
        "satay ayam": "Malaysian chicken satay marinated skewers with thick peanut dipping sauce",
        "satay daging": "Malaysian beef satay grilled meat skewers with spicy peanut sauce",
        "satay kambing": "Malaysian lamb satay skewers with aromatic peanut sauce",

        # Soups
        "soto": "Malaysian soto chicken soup with turmeric, rice vermicelli, bean sprouts, and hard-boiled egg",
        "sup tulang": "Malaysian sup tulang bone marrow soup with beef bones and spices",
        "bakso": "Malaysian bakso meatball soup with noodles and vegetables",

        # Snacks & Appetizers
        "roti canai": "Malaysian roti canai crispy flaky flatbread with curry dipping sauce",
        "roti telur": "Malaysian roti telur flatbread with egg filling",
        "roti tissue": "Malaysian roti tissue paper-thin crispy flatbread cone with sugar",
        "murtabak": "Malaysian murtabak stuffed pancake with minced meat, egg, and onions",
        "curry puff": "Malaysian curry puff pastry filled with spiced potato and chicken",
        "epok epok": "Malaysian epok epok crispy fried curry puff with sardine filling",
        "kuih": "Malaysian traditional kuih colorful sweet cakes and pastries",
        "onde onde": "Malaysian onde onde pandan glutinous rice balls with palm sugar filling",
        "kuih lapis": "Malaysian kuih lapis colorful layered steamed cake",
        "kuih ketayap": "Malaysian kuih ketayap green pandan crepes with coconut filling",
        "pisang goreng": "Malaysian pisang goreng crispy fried banana fritters",
        "cempedak goreng": "Malaysian cempedak goreng fried jackfruit fritters",
        "keropok lekor": "Malaysian keropok lekor fish crackers from Terengganu",
        "otak otak": "Malaysian otak otak grilled fish cake wrapped in banana leaf",

        # Desserts
        "cendol": "Malaysian cendol iced dessert with pandan jelly noodles, coconut milk, and gula melaka",
        "ais kacang": "Malaysian ais kacang shaved ice with red beans, corn, jelly, and colorful syrups",
        "bubur chacha": "Malaysian bubur chacha warm coconut dessert soup with sweet potato and sago pearls",
        "pengat": "Malaysian pengat sweet banana in coconut milk and palm sugar",
        "sago gula melaka": "Malaysian sago gula melaka sago pearls with coconut milk and palm sugar syrup",
        "kuih talam": "Malaysian kuih talam two-layer steamed coconut pandan cake",

        # Beverages
        "teh tarik": "Malaysian teh tarik pulled milk tea being poured between two containers creating foam",
        "kopi o": "Malaysian kopi o black coffee in traditional coffee shop",
        "milo ais": "Malaysian milo ais iced chocolate malt drink",
        "air bandung": "Malaysian air bandung pink rose syrup milk drink",
        "sirap": "Malaysian sirap rose syrup drink with ice",

        # Special & Regional
        "nasi ambeng": "Malaysian nasi ambeng Javanese rice platter with fried chicken, bergedel, serunding, and sambal",
        "nasi tumpang": "Malaysian nasi tumpang cone-shaped rice wrapped in banana leaf with curry",
        "nasi kukus": "Malaysian nasi kukus steamed rice with fried chicken and sambal",
        "lontong": "Malaysian lontong rice cakes in coconut vegetable curry",
        "ketupat": "Malaysian ketupat rice dumplings wrapped in woven palm leaves",
        "lemang": "Malaysian lemang glutinous rice cooked in bamboo with coconut milk",
    }

    def __init__(self):
        self.qwen_api_key = os.getenv("QWEN_API_KEY") or os.getenv("DASHSCOPE_API_KEY")
        self.qwen_base_url = os.getenv("QWEN_BASE_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1")
        self.deepseek_api_key = os.getenv("DEEPSEEK_API_KEY")
        self.deepseek_base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
        # Sanitizer trace from the most recent generation — consumed by the
        # post-generation validator (a bare deletion is a blocking error).
        self._last_sanitizer_trace: List[Dict[str, str]] = []
        # Structured operating hours from the template copywriting pass.
        self._last_template_hours: list = []
        # The validated design concept (as a dict) from the most recent
        # Senior-Designer-mode generation, for logs/diagnostics. None when
        # the last build ran guided or the concept step was skipped/failed.
        self._last_design_concept: Optional[Dict] = None
        #: The colour mode the current generation's prompt was built with
        #: ("light"/"dark"), after the design plan and template have had
        #: their say. _enforce_design_constraints holds the output to it.
        self._last_color_mode: str = ""
        # The validated design PLAN (Pass 1) from the most recent two-pass
        # generation, plus its critique/lint results once the gate has run.
        self._last_design_plan: Optional[Dict] = None
        self._last_plan_gate: Optional[Dict] = None
        # Round 2: images rejected by the vision check in the last build
        # (slot, reasons) — for logs, tests and the learning loop.
        self._last_image_rejections: List[Dict] = []
        self._last_fact_guard: Optional[Dict] = None
        self._last_hierarchy: Optional[Dict] = None
        self.deepseek_model = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
        self.deepseek_model_pro = os.getenv("DEEPSEEK_MODEL_PRO", "deepseek-v4-pro")
        # GLM / Z.ai — primary HTML generator when USE_GLM_FOR_HTML is on.
        # The existing Render env var is named ZAI_BASE_URL; ZAI_API_URL is
        # also accepted (and wins if both are set).
        self.zai_api_key = os.getenv("ZAI_API_KEY")
        self.zai_base_url = (
            os.getenv("ZAI_API_URL")
            or os.getenv("ZAI_BASE_URL")
            or "https://api.z.ai/api/paas/v4"
        )
        self.zai_model = os.getenv("ZAI_MODEL", "glm-5.4")
        # Z.ai IMAGE model (images/generations endpoint) — separate from the
        # HTML-generation chat model above. Valid model codes on that
        # endpoint are 'glm-image' (default) and 'cogview-4-250304'; plain
        # 'cogview-4' is rejected by the API (error 1211 "Unknown Model").
        self.zai_image_model = os.getenv("ZAI_IMAGE_MODEL", "glm-image")
        # Z.ai image concurrency gate: a semaphore of zai_image_concurrency()
        # slots (1 for the synchronous endpoint, which 429s on concurrency;
        # 3 by default for async jobs), created lazily inside the event loop,
        # plus the last-request timestamp used to space submissions.
        self._zai_last_request_at: float = 0.0
        self.stability_api_key = os.getenv("STABILITY_API_KEY")
        self.supabase_url = os.getenv("SUPABASE_URL")
        self.supabase_key = os.getenv("SUPABASE_ANON_KEY")

        # Per-call API-boundary state: set by every _call_<provider> method so
        # generate_website / _call_qwen_with_truncation_retry can see whether
        # the model hit its output cap (finish_reason ∈ {length, max_tokens}).
        # Mirrors the _last_extract_info pattern below. NOT thread-safe — but
        # neither is _last_extract_info; the service is awaited serially per
        # request from FastAPI.
        self._last_api_call: Dict = {
            "provider": None,
            "finish_reason": None,
            "truncated": False,
        }

        logger.info("=" * 80)
        logger.info("🚀 AI SERVICE - STRICT NO-PLACEHOLDER MODE")
        logger.info(
            f"   GLM (Z.ai): {'✅ Ready' if self.zai_api_key else '❌ NOT SET'} "
            f"(USE_GLM_FOR_HTML={'on' if USE_GLM_FOR_HTML else 'off'}, model={self.zai_model})"
        )
        logger.info(f"   DeepSeek: {'✅ Ready' if self.deepseek_api_key else '❌ NOT SET'}")
        logger.info(f"   Qwen: {'✅ Ready' if self.qwen_api_key else '❌ NOT SET'}")
        logger.info(f"   Images: Z.ai {os.getenv('ZAI_IMAGE_MODEL', 'glm-image')} ({'async' if zai_image_async_enabled() else 'sync'}, {zai_image_concurrency()} at a time)")
        logger.info(
            f"   Image provider: {image_provider()} "
            f"(Z.ai image model={self.zai_image_model}, "
            f"free images/site={free_ai_images_per_site()})"
        )
        logger.info(f"   Supabase Storage: {'✅ Ready' if self.supabase_url and self.supabase_key else '❌ NOT SET'}")
        logger.info("   Mode: Real images only, no placeholders allowed")
        logger.info("=" * 80)

    @staticmethod
    def _has_word(text: str, word: str) -> bool:
        """Word-boundary containment check for keyword matching.

        Raw substring checks caused business/image mismatches all over the
        image pipeline: 'rice' matched "Price List", 'mee' matched "Meeting
        Room", 'ikan' matched "kecantikan", 'kopi' matched "fotokopi",
        'cat' matched "catering" — so non-food/wrong-category images were
        generated for those cards. Multi-word keywords ("nasi lemak") work
        unchanged since \\b applies at each end of the whole phrase.
        """
        if not text or not word:
            return False
        return bool(re.search(rf"\b{re.escape(word)}\b", text))

    @classmethod
    def _has_any_word(cls, text: str, words) -> bool:
        """True if any of the keywords appears as a whole word in text."""
        return any(cls._has_word(text, w) for w in words)

    def get_food_image(self, dish_name: str) -> str:
        """
        Get unique food image URL for a dish name

        Uses fuzzy matching to find the best image for a dish.
        Ensures different dishes get different images.
        """
        if not dish_name:
            return self.FOOD_IMAGES["default"]

        dish_lower = dish_name.lower().strip()

        # Direct exact match
        if dish_lower in self.FOOD_IMAGES:
            return self.FOOD_IMAGES[dish_lower]

        # Fuzzy matching - check if dish name contains any key (whole words
        # only — 'ikan' must not match "kecantikan", 'kopi' not "fotokopi")
        best_match = None
        best_score = 0.0

        for key, url in self.FOOD_IMAGES.items():
            if key == "default":
                continue

            # Check if key is in dish name or vice versa
            if self._has_word(dish_lower, key):
                score = len(key) / len(dish_lower)
                if score > best_score:
                    best_score = score
                    best_match = url
            elif self._has_word(key, dish_lower):
                score = len(dish_lower) / len(key)
                if score > best_score:
                    best_score = score
                    best_match = url

        if best_match and best_score >= 0.3:
            return best_match

        # Keyword fallback (whole-word matches only)
        if "nasi kandar" in dish_lower:
            return self.FOOD_IMAGES["nasi kandar"]
        if "nasi lemak" in dish_lower:
            return self.FOOD_IMAGES["nasi lemak"]
        if self._has_word(dish_lower, "nasi"):
            return self.FOOD_IMAGES["nasi goreng"]
        if self._has_any_word(dish_lower, ("ayam", "chicken")):
            return self.FOOD_IMAGES["ayam goreng"]
        if self._has_any_word(dish_lower, ("ikan", "fish")):
            return self.FOOD_IMAGES["ikan bakar"]
        if self._has_any_word(dish_lower, ("mee", "noodle")):
            return self.FOOD_IMAGES["mee goreng"]
        if self._has_word(dish_lower, "laksa"):
            return self.FOOD_IMAGES["laksa"]
        if self._has_word(dish_lower, "roti"):
            return self.FOOD_IMAGES["roti canai"]
        if self._has_word(dish_lower, "satay"):
            return self.FOOD_IMAGES["satay"]
        if self._has_word(dish_lower, "rendang"):
            return self.FOOD_IMAGES["rendang"]
        if self._has_any_word(dish_lower, ("lauk", "side")):
            return self.FOOD_IMAGES["pelbagai lauk"]
        if self._has_any_word(dish_lower, ("teh", "tea")):
            return self.FOOD_IMAGES["teh tarik"]
        if self._has_any_word(dish_lower, ("kopi", "coffee")):
            return self.FOOD_IMAGES["kopi"]
        if self._has_word(dish_lower, "cendol"):
            return self.FOOD_IMAGES["cendol"]

        return self.FOOD_IMAGES["default"]

    def _pool_pick(self, pool_name: str, item_name: str, used_urls: Optional[set] = None) -> Optional[str]:
        """
        Deterministically pick one image from a fallback pool using the item name.

        Different items map to different images in the pool (zlib.crc32 is stable
        across processes, unlike Python's randomized hash()). Same item always
        returns the same image — important for regeneration idempotency.

        If `used_urls` is provided, walk forward from the deterministic start to
        find a slot that hasn't been used yet — gives the dedup pass truly unique
        images when CRC32 would otherwise collide.
        """
        pool = self.FALLBACK_IMAGE_POOLS.get(pool_name)
        if not pool:
            return None
        import zlib
        key = (item_name or "").strip().lower().encode("utf-8")
        start = zlib.crc32(key) % len(pool)
        if not used_urls:
            return pool[start]
        for offset in range(len(pool)):
            candidate = pool[(start + offset) % len(pool)]
            if candidate not in used_urls:
                return candidate
        return pool[start]

    def _malay_pool_for(self, text_lower: str) -> Optional[str]:
        """Check if the text contains any Malay keyword (whole word) and return its pool category."""
        for keyword, pool in self.MALAY_KEYWORD_TO_POOL.items():
            if self._has_word(text_lower, keyword):
                return pool
        return None

    def get_matching_image(self, text: str, category: str = "all", business_type: str = "", used_urls: Optional[set] = None) -> str:
        """
        Get matching image URL for any Malaysian business product/service

        Uses smart keyword matching to find the best image from BUSINESS_IMAGES
        Combines FOOD_IMAGES and BUSINESS_IMAGES for comprehensive coverage

        Args:
            text: Product/service name or description (e.g., "Baju Kurung", "Tudung", "Haircut")
            category: Optional category hint ("fashion", "salon", "beauty", "food", "auto", "all")
            business_type: Optional business description for context-aware fallback
            used_urls: Optional set of already-assigned URLs to avoid when rotating
                through fallback pools (used by the dedup pass in _fix_menu_item_images).

        Returns:
            Best matching image URL
        """
        if not text:
            return self.BUSINESS_IMAGES["default"]

        text_lower = text.lower().strip()

        # Combine food and business images for comprehensive matching
        all_images = {**self.FOOD_IMAGES, **self.BUSINESS_IMAGES}

        # Direct exact match
        if text_lower in all_images:
            logger.info(f"🎯 Exact match for '{text}': {all_images[text_lower][:60]}...")
            return all_images[text_lower]

        # Fuzzy matching - check if text contains any key or vice versa
        # (whole words only — 'ikan' must not match "kecantikan")
        best_match = None
        best_score = 0.0
        best_url = None

        for key, url in all_images.items():
            if key == "default":
                continue

            # Check if key is in text or vice versa
            if self._has_word(text_lower, key):
                score = len(key) / len(text_lower)
                if score > best_score:
                    best_score = score
                    best_match = key
                    best_url = url
            elif self._has_word(key, text_lower):
                score = len(text_lower) / len(key)
                if score > best_score:
                    best_score = score
                    best_match = key
                    best_url = url

        # Return if we have a good match (30% similarity or higher)
        if best_url and best_score >= 0.3:
            logger.info(f"🎯 Fuzzy match for '{text}' → '{best_match}' (score: {best_score:.2f})")
            return best_url

        # Malay keyword → rotating pool (runs before English keyword fallbacks so
        # terms like "upacara", "perkahwinan", "jaringan" don't slip through).
        malay_pool = self._malay_pool_for(text_lower)
        if malay_pool:
            pool_img = self._pool_pick(malay_pool, text, used_urls=used_urls)
            if pool_img:
                logger.info(f"🎯 Malay keyword match for '{text}' → {malay_pool} pool: {pool_img[:60]}...")
                return pool_img

        # Keyword-based fallback for common categories (whole-word matches —
        # substring checks caused mismatches like 'cut' in "Executive",
        # 'rice' in "Price List", 'cat' in "Catering")
        # Fashion & Clothing
        if self._has_any_word(text_lower, ['baju', 'kurung', 'melayu', 'traditional', 'dress']):
            return self.BUSINESS_IMAGES.get("baju kurung", self.BUSINESS_IMAGES["clothing"])
        if self._has_any_word(text_lower, ['tudung', 'hijab', 'headscarf', 'shawl']):
            return self.BUSINESS_IMAGES.get("tudung", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['kebaya', 'blouse']):
            return self.BUSINESS_IMAGES.get("kebaya", self.BUSINESS_IMAGES["clothing"])
        if self._has_any_word(text_lower, ['pakaian', 'clothing', 'fashion', 'boutique']):
            return self.BUSINESS_IMAGES.get("clothing", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['jewelry', 'brooch', 'anting', 'necklace', 'rantai', 'accessories']):
            return self.BUSINESS_IMAGES.get("accessories", self.BUSINESS_IMAGES["default"])

        # Hair Salon
        if self._has_any_word(text_lower, ['haircut', 'potong rambut', 'gunting', 'cut']):
            return self.BUSINESS_IMAGES.get("haircut", self.BUSINESS_IMAGES["salon"])
        if self._has_any_word(text_lower, ['hair color', 'cat rambut', 'warna', 'coloring', 'dye']):
            return self.BUSINESS_IMAGES.get("hair coloring", self.BUSINESS_IMAGES["salon"])
        if self._has_any_word(text_lower, ['hair treatment', 'rawatan rambut', 'hair spa']):
            return self.BUSINESS_IMAGES.get("hair treatment", self.BUSINESS_IMAGES["salon"])
        if self._has_any_word(text_lower, ['styling', 'blowdry', 'blow dry']):
            return self.BUSINESS_IMAGES.get("hair styling", self.BUSINESS_IMAGES["salon"])
        if self._has_any_word(text_lower, ['salon', 'rambut', 'hair']):
            return self.BUSINESS_IMAGES.get("salon", self.BUSINESS_IMAGES["default"])

        # Beauty & Spa
        if self._has_any_word(text_lower, ['facial', 'rawatan muka', 'face treatment']):
            return self.BUSINESS_IMAGES.get("facial", self.BUSINESS_IMAGES["beauty"])
        if self._has_any_word(text_lower, ['massage', 'urut', 'body massage']):
            return self.BUSINESS_IMAGES.get("massage", self.BUSINESS_IMAGES["spa"])
        if self._has_any_word(text_lower, ['manicure', 'pedicure', 'nail', 'nails']):
            return self.BUSINESS_IMAGES.get("manicure", self.BUSINESS_IMAGES["beauty"])
        if self._has_any_word(text_lower, ['makeup', 'makeover', 'solek']):
            return self.BUSINESS_IMAGES.get("makeup", self.BUSINESS_IMAGES["beauty"])
        if self._has_any_word(text_lower, ['spa', 'beauty', 'kecantikan']):
            return self.BUSINESS_IMAGES.get("beauty", self.BUSINESS_IMAGES["default"])

        # Automotive
        if self._has_any_word(text_lower, ['car wash', 'cuci kereta', 'auto wash', 'wash']):
            return self.BUSINESS_IMAGES.get("car wash", self.BUSINESS_IMAGES["car"])
        if self._has_any_word(text_lower, ['bengkel', 'workshop', 'repair', 'mechanic']):
            return self.BUSINESS_IMAGES.get("bengkel", self.BUSINESS_IMAGES["car"])
        if self._has_any_word(text_lower, ['car service', 'servis kereta', 'auto service', 'servicing']):
            return self.BUSINESS_IMAGES.get("car service", self.BUSINESS_IMAGES["car"])
        if self._has_any_word(text_lower, ['tire', 'tyre', 'tayar']):
            return self.BUSINESS_IMAGES.get("tire service", self.BUSINESS_IMAGES["car"])
        if self._has_any_word(text_lower, ['kereta', 'car', 'automotive', 'auto']):
            return self.BUSINESS_IMAGES.get("car", self.BUSINESS_IMAGES["default"])

        # Food (use existing get_food_image for better food matching)
        if self._has_any_word(text_lower, ['nasi', 'mee', 'rice', 'noodle', 'food', 'makan', 'dish']):
            food_img = self.get_food_image(text)
            if food_img != self.FOOD_IMAGES["default"]:
                return food_img

        # Other categories
        if self._has_any_word(text_lower, ['bakery', 'roti', 'bread', 'cake', 'kek']):
            return self.BUSINESS_IMAGES.get("bakery", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['flower', 'bunga', 'florist']):
            return self.BUSINESS_IMAGES.get("florist", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['pet', 'haiwan', 'cat', 'dog']):
            return self.BUSINESS_IMAGES.get("pet shop", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['grocery', 'runcit', 'mini market', 'mart']):
            return self.BUSINESS_IMAGES.get("grocery", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['laundry', 'dobi']):
            return self.BUSINESS_IMAGES.get("laundry", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['cafe', 'kafe', 'coffee', 'kopi']):
            return self.BUSINESS_IMAGES.get("cafe", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['restaurant', 'restoran']):
            return self.BUSINESS_IMAGES.get("restaurant", self.BUSINESS_IMAGES["default"])

        # Photography, Gallery & Portfolio
        if self._has_any_word(text_lower, ['galeri', 'gallery', 'portfolio', 'imej', 'foto', 'photo', 'gambar', 'image']):
            return self.BUSINESS_IMAGES.get("gallery", self.BUSINESS_IMAGES["default"])
        if self._has_any_word(text_lower, ['photography', 'fotografi', 'photographer', 'jurugambar', 'camera', 'kamera']):
            return self.BUSINESS_IMAGES.get("photography", self.BUSINESS_IMAGES["default"])
        if self._has_word(text_lower, 'studio'):
            return self.BUSINESS_IMAGES.get("studio", self.BUSINESS_IMAGES["default"])

        # Context-aware final fallback using business_type — rotate through pools
        # so different items get different images (hash(item_name) % pool_length)
        # instead of all unmatched items sharing a single fallback photo.
        if business_type:
            biz_lower = business_type.lower()

            pool_name: Optional[str] = None
            if any(word in biz_lower for word in ['photo', 'foto', 'gambar', 'jurugambar', 'photographer', 'fotografi', 'studio', 'gallery', 'galeri']):
                pool_name = "photography"
            elif any(word in biz_lower for word in ['kahwin', 'perkahwinan', 'wedding', 'pengantin', 'nikah']):
                pool_name = "wedding"
            elif any(word in biz_lower for word in ['event', 'acara', 'majlis', 'upacara', 'sambutan']):
                pool_name = "events"
            elif any(word in biz_lower for word in ['korporat', 'corporate', 'syarikat', 'company', 'business event']):
                pool_name = "corporate"
            elif any(word in biz_lower for word in ['salon', 'rambut', 'hair', 'beauty', 'kecantikan', 'spa']):
                pool_name = "beauty"
            elif any(word in biz_lower for word in ['fashion', 'fesyen', 'pakaian', 'clothing', 'boutique', 'baju', 'tudung']):
                pool_name = "fashion"
            elif any(word in biz_lower for word in ['kereta', 'car', 'auto', 'bengkel', 'workshop', 'mechanic']):
                pool_name = "automotive"
            elif any(word in biz_lower for word in ['makan', 'food', 'restoran', 'restaurant', 'nasi', 'cafe', 'warung']):
                pool_name = "food"
            elif not any(word in biz_lower for word in ['makan', 'food', 'restoran', 'restaurant', 'nasi', 'cafe', 'warung']):
                pool_name = "services"

            if pool_name:
                pool_img = self._pool_pick(pool_name, text, used_urls=used_urls)
                if pool_img:
                    logger.info(f"🎨 No specific match for '{text}', rotating {pool_name} pool → {pool_img[:60]}... (business: {business_type})")
                    return pool_img

        # Final fallback — still rotate rather than returning the same default every time
        default_pool_img = self._pool_pick("services", text, used_urls=used_urls)
        if default_pool_img:
            logger.info(f"⚠️ No specific match for '{text}', rotating services pool → {default_pool_img[:60]}...")
            return default_pool_img
        return self.BUSINESS_IMAGES["default"]

    async def get_product_image(
        self,
        item_name: str,
        business_type: str = "",
        use_ai: bool = True,
        aspect_ratio: str = "1:1"
    ) -> str:
        """
        Get image for a product - try AI generation first, fallback to stock.

        Args:
            item_name: Product/service name (e.g., "Nasi Kandar", "Baju Kurung")
            business_type: Business category
            use_ai: Whether to try AI generation first
            aspect_ratio: Image aspect ratio for AI generation

        Returns:
            Image URL (either AI-generated from storage or stock Unsplash)
        """
        if use_ai and STABILITY_AVAILABLE and self.stability_api_key:
            try:
                logger.info(f"🎨 Attempting AI generation for: {item_name}")

                # Generate image with Stability AI
                image_base64 = await generate_malaysian_image(
                    item_name,
                    business_type,
                    aspect_ratio
                )

                if image_base64 and self.supabase_url and self.supabase_key:
                    # Save to storage and get URL
                    filename = f"{item_name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:8]}.webp"
                    image_url = await save_image_to_storage(
                        image_base64,
                        filename,
                        self.supabase_url,
                        self.supabase_key
                    )

                    if image_url:
                        logger.info(f"✅ AI image generated and saved: {item_name}")
                        return image_url
                    else:
                        logger.warning(f"⚠️ Failed to save AI image for: {item_name}")
                else:
                    logger.warning(f"⚠️ AI generation failed for: {item_name}")

            except Exception as e:
                logger.error(f"❌ AI generation error for {item_name}: {e}")

        # Fallback to stock Unsplash image
        logger.info(f"📸 Using stock image for: {item_name}")
        return self.get_matching_image(item_name, "all", business_type=business_type)

    def get_smart_image_prompt(self, text: str) -> Tuple[str, float]:
        """
        Get smart image prompt using fuzzy matching for Malaysian food

        Returns: (prompt, confidence_score)
        """
        if not text:
            return ("", 0.0)

        text_lower = text.lower().strip()

        # Direct exact match
        if text_lower in self.MALAYSIAN_FOOD_PROMPTS:
            logger.info(f"🎯 Exact match found: {text_lower}")
            return (self.MALAYSIAN_FOOD_PROMPTS[text_lower], 1.0)

        # Fuzzy matching - find best match
        best_match = None
        best_score = 0.0
        best_prompt = ""

        for dish_name, prompt in self.MALAYSIAN_FOOD_PROMPTS.items():
            # Calculate similarity score
            score = SequenceMatcher(None, text_lower, dish_name).ratio()

            # Also check if text contains the dish name or vice versa —
            # whole words only ('mee' must not match "meeting", 'kopi'
            # must not match "fotokopi")
            if self._has_word(text_lower, dish_name):
                score = max(score, 0.9)
            elif self._has_word(dish_name, text_lower):
                score = max(score, 0.85)

            # Check word-by-word matching for partial matches
            text_words = set(text_lower.split())
            dish_words = set(dish_name.split())
            common_words = text_words & dish_words
            if common_words:
                word_match_score = len(common_words) / max(len(text_words), len(dish_words))
                score = max(score, word_match_score * 0.8)

            if score > best_score:
                best_score = score
                best_match = dish_name
                best_prompt = prompt

        # Only use fuzzy match if confidence is high enough
        if best_score >= 0.6:
            logger.info(f"🎯 Fuzzy match: '{text}' → '{best_match}' (confidence: {best_score:.2f})")
            return (best_prompt, best_score)
        else:
            logger.info(f"⚠️ No good match for '{text}' (best: {best_match} at {best_score:.2f})")
            return ("", best_score)

    async def analyze_uploaded_image(self, image_url: str) -> Dict:
        """
        Analyze an uploaded image using AI Vision to detect its content.
        
        This helps:
        1. Suggest names for images without user-provided names
        2. Detect image content type (food, salon service, product, etc.)
        3. Warn about mismatches between image content and business type
        
        Args:
            image_url: URL of the uploaded image (Cloudinary or other CDN)
            
        Returns:
            Dict with:
            - suggested_name: Suggested item name
            - category: Detected category (food, salon, clothing, etc.)
            - description: Short description of the image
            - confidence: Confidence level (high, medium, low)
            - is_food: Boolean indicating if this appears to be food
        """
        logger.info(f"🔍 Analyzing uploaded image: {image_url[:60]}...")
        
        default_result = {
            "suggested_name": None,
            "category": "unknown",
            "description": "Unable to analyze image",
            "confidence": "low",
            "is_food": False
        }
        
        try:
            # Use Qwen VL (Vision-Language) for image analysis
            # Qwen-VL-Max supports image input via URL
            if self.qwen_api_key:
                logger.info("🟡 Using Qwen-VL for image analysis...")
                async with httpx.AsyncClient(timeout=60.0) as client:
                    response = await client.post(
                        f"{self.qwen_base_url}/chat/completions",
                        headers={
                            "Authorization": f"Bearer {self.qwen_api_key}",
                            "Content-Type": "application/json"
                        },
                        json={
                            "model": "qwen-vl-max",
                            "messages": [
                                {
                                    "role": "user",
                                    "content": [
                                        {
                                            "type": "image_url",
                                            "image_url": {"url": image_url}
                                        },
                                        {
                                            "type": "text",
                                            "text": """Analyze this image and respond in JSON format:
{
  "suggested_name": "Item name in Malay or English (e.g., 'Nasi Lemak Special', 'Haircut Men')",
  "category": "food|salon|clothing|product|other",
  "description": "Brief description of what you see",
  "is_food": true/false,
  "food_type": "malaysian|western|asian|dessert|beverage|none"
}

If it's Malaysian food, suggest authentic Malay names.
If it's a service (haircut, treatment), describe the service.
Respond ONLY with valid JSON, no other text."""
                                        }
                                    ]
                                }
                            ],
                            "temperature": 0.3,
                            "max_tokens": 200
                        }
                    )
                    
                    if response.status_code == 200:
                        result = response.json()
                        content = result["choices"][0]["message"]["content"].strip()
                        logger.info(f"🟡 Qwen-VL response: {content[:100]}...")
                        
                        # Parse JSON response
                        import json as json_module
                        try:
                            # Clean up response - remove markdown code blocks if present
                            if content.startswith("```"):
                                content = content.split("```")[1]
                                if content.startswith("json"):
                                    content = content[4:]
                            content = content.strip()
                            
                            analysis = json_module.loads(content)
                            analysis["confidence"] = "high"
                            logger.info(f"✅ Image analyzed: {analysis.get('suggested_name')} - {analysis.get('category')}")
                            return analysis
                        except json_module.JSONDecodeError:
                            logger.warning("⚠️ Could not parse Qwen-VL response as JSON")
                    else:
                        logger.warning(f"⚠️ Qwen-VL failed: {response.status_code}")
            
            # Fallback to DeepSeek (if it supports vision)
            if self.deepseek_api_key:
                logger.info("🔷 Trying DeepSeek for image analysis...")
                # Note: DeepSeek chat doesn't support vision, but we can try
                # to describe based on URL patterns or use a different approach
                
            return default_result
            
        except Exception as e:
            logger.error(f"❌ Error analyzing image: {e}")
            return default_result

    async def analyze_images_batch(self, images: List[Dict]) -> List[Dict]:
        """
        Analyze a batch of uploaded images.
        
        Args:
            images: List of image dicts with 'url' and optional 'name'
            
        Returns:
            List of analysis results with suggested names and categories
        """
        results = []
        for img in images:
            url = img.get('url', '') if isinstance(img, dict) else str(img)
            existing_name = img.get('name', '') if isinstance(img, dict) else ''
            
            if not url:
                continue
                
            # Skip if user already provided a valid name
            if existing_name and existing_name.strip() and existing_name != 'Hero Image':
                results.append({
                    "url": url,
                    "user_name": existing_name,
                    "suggested_name": existing_name,
                    "category": "user_provided",
                    "analyzed": False
                })
                continue
            
            # Analyze the image
            analysis = await self.analyze_uploaded_image(url)
            results.append({
                "url": url,
                "user_name": existing_name,
                "suggested_name": analysis.get("suggested_name"),
                "category": analysis.get("category", "unknown"),
                "description": analysis.get("description"),
                "is_food": analysis.get("is_food", False),
                "analyzed": True
            })
            
            # Small delay between API calls
            await asyncio.sleep(0.5)
        
        return results

    async def test_api_connectivity(self) -> Dict[str, any]:
        """Test connectivity to both AI APIs"""
        results = {
            "qwen": {"status": "not_configured", "error": None},
            "deepseek": {"status": "not_configured", "error": None}
        }

        # Test Qwen API
        if self.qwen_api_key:
            try:
                logger.info("🟡 Testing Qwen API connectivity...")
                async with httpx.AsyncClient(timeout=30.0) as client:
                    r = await client.post(
                        f"{self.qwen_base_url}/chat/completions",
                        headers={
                            "Authorization": f"Bearer {self.qwen_api_key}",
                            "Content-Type": "application/json"
                        },
                        json={
                            "model": "qwen4-max",
                            "messages": [{"role": "user", "content": "Hello"}],
                            "max_tokens": 10,
                            "enable_thinking": False
                        }
                    )
                    if r.status_code == 200:
                        results["qwen"]["status"] = "connected"
                        logger.info("🟡 Qwen API ✅ Connection successful")
                    else:
                        results["qwen"]["status"] = "error"
                        results["qwen"]["error"] = f"HTTP {r.status_code}: {r.text}"
                        logger.error(f"🟡 Qwen API ❌ Status {r.status_code}")
            except Exception as e:
                results["qwen"]["status"] = "error"
                results["qwen"]["error"] = str(e)
                logger.error(f"🟡 Qwen API ❌ Exception: {e}")

        # Test DeepSeek API
        if self.deepseek_api_key:
            try:
                logger.info("🔷 Testing DeepSeek API connectivity...")
                async with httpx.AsyncClient(timeout=30.0) as client:
                    r = await client.post(
                        f"{self.deepseek_base_url}/chat/completions",
                        headers={
                            "Authorization": f"Bearer {self.deepseek_api_key}",
                            "Content-Type": "application/json"
                        },
                        json={
                            "model": self.deepseek_model,
                            "messages": [{"role": "user", "content": "Hello"}],
                            "max_tokens": 10
                        }
                    )
                    if r.status_code == 200:
                        results["deepseek"]["status"] = "connected"
                        logger.info("🔷 DeepSeek API ✅ Connection successful")
                    else:
                        results["deepseek"]["status"] = "error"
                        results["deepseek"]["error"] = f"HTTP {r.status_code}: {r.text}"
                        logger.error(f"🔷 DeepSeek API ❌ Status {r.status_code}")
            except Exception as e:
                results["deepseek"]["status"] = "error"
                results["deepseek"]["error"] = str(e)
                logger.error(f"🔷 DeepSeek API ❌ Exception: {e}")

        return results

    # ==================== STABILITY AI IMAGE GENERATION ====================
    async def generate_image(self, prompt: str) -> Optional[str]:
        """Generate image using Stability AI"""
        if not self.stability_api_key:
            logger.info("🎨 No Stability API key")
            return None

        try:
            logger.info(f"🎨 Generating: {prompt[:40]}...")

            async with httpx.AsyncClient(timeout=60.0) as client:
                response = await client.post(
                    "https://api.stability.ai/v1/generation/stable-diffusion-xl-1024-v1-0/text-to-image",
                    headers={
                        "Authorization": f"Bearer {self.stability_api_key}",
                        "Content-Type": "application/json",
                        "Accept": "application/json"
                    },
                    json={
                        "text_prompts": [
                            {"text": self._with_no_text_suffix(f"{prompt}, professional photography, high quality, realistic"), "weight": 1},
                            {"text": "blurry, bad quality, cartoon, illustration, drawing, anime, text, words, watermark, signage, same-sex couple, gay couple, lesbian couple, two brides, two grooms, two men as a romantic couple, two women as a romantic couple", "weight": -1}
                        ],
                        "cfg_scale": 7,
                        "width": 1024,
                        "height": 576,
                        "steps": 30,
                        "samples": 1,
                        "style_preset": "photographic"
                    }
                )

                if response.status_code == 200:
                    data = response.json()
                    base64_img = data["artifacts"][0]["base64"]
                    logger.info("🎨 ✅ Image generated")
                    return f"data:image/png;base64,{base64_img}"
                else:
                    logger.error(f"🎨 ❌ Failed: {response.status_code}")
        except Exception as e:
            logger.error(f"🎨 ❌ Error: {e}")

        return None

    def get_image_prompts(self, description: str) -> Dict:
        """Get image prompts based on business description - WITH MALAYSIAN FOOD SUPPORT"""
        d = description.lower()

        detected_dishes = []
        # Only scan for Malaysian dishes when the description actually reads
        # like a food business. The fuzzy dish matcher (SequenceMatcher ≥ 0.6
        # over every 1-4 word phrase) misfired on non-food descriptions —
        # e.g. "laksana"/"meeting"/"fotokopi" matched dishes — and the whole
        # site then got food hero/gallery images (the content↔image mismatch
        # reported for non-restaurant businesses).
        if self._is_food_business(description):
            # Check for Malaysian food dishes using smart matching
            logger.info(f"🍽️ Analyzing description for Malaysian food: {description[:100]}...")

            # Try to find Malaysian food mentions in the description
            words = d.split()

            # Check for multi-word dish names (like "nasi lemak", "char kway teow")
            for i in range(len(words)):
                for j in range(i + 1, min(i + 5, len(words) + 1)):  # Check up to 4-word phrases
                    phrase = " ".join(words[i:j])
                    prompt, confidence = self.get_smart_image_prompt(phrase)
                    if prompt and confidence >= 0.6:
                        detected_dishes.append((phrase, prompt, confidence))

        # If we found Malaysian dishes, use them!
        if detected_dishes:
            # Use the best match
            detected_dishes.sort(key=lambda x: x[2], reverse=True)
            best_dish, best_prompt, confidence = detected_dishes[0]

            logger.info(f"🎯 MALAYSIAN FOOD DETECTED: '{best_dish}' (confidence: {confidence:.2f})")

            # Generate 4 different prompts for gallery
            gallery_prompts = [best_prompt]

            # Add variations
            if "nasi" in best_dish:
                gallery_prompts.extend([
                    best_prompt.replace("plate", "serving platter"),
                    f"Close-up of {best_dish} showing delicious details",
                    f"Traditional Malaysian {best_dish} in authentic setting"
                ])
            elif "mee" in best_dish or "laksa" in best_dish or "noodle" in best_dish:
                gallery_prompts.extend([
                    best_prompt.replace("noodles", "noodle bowl close-up"),
                    f"Steaming hot bowl of {best_dish}",
                    f"Traditional {best_dish} with all toppings"
                ])
            else:
                gallery_prompts.extend([
                    best_prompt + ", close-up view",
                    f"Traditional {best_dish} presentation",
                    f"Authentic Malaysian {best_dish}"
                ])

            return {
                "hero": best_prompt,
                "gallery": gallery_prompts[:4]
            }

        # Fallback to existing logic for non-Malaysian food (whole-word
        # matches — 'bear' must not match "beard", 'cat' not "catering",
        # 'nasi' not "penasihat")
        if self._has_any_word(d, ("teddy", "bear", "plush", "patung")):
            return {
                "hero": "Cute teddy bear shop with soft plush toys on shelves, warm cozy lighting",
                "gallery": [
                    "Adorable brown teddy bear sitting, soft fluffy plush toy",
                    "Collection of colorful teddy bears on display",
                    "Giant pink teddy bear in gift shop",
                    "Small cute teddy bears with ribbon bows"
                ]
            }

        if self._has_any_word(d, ("ikan", "fish", "seafood")):
            return {
                "hero": "Fresh fish market with seafood on ice display",
                "gallery": [
                    "Fresh red snapper fish on ice",
                    "Fresh prawns and shrimp display",
                    "Fresh salmon fillets at counter",
                    "Variety of tropical fish"
                ]
            }

        if self._has_any_word(d, ("makan", "restoran", "food", "nasi")):
            return {
                "hero": "Modern Malaysian restaurant interior with warm lighting",
                "gallery": [
                    "Delicious nasi lemak with sambal",
                    "Chef cooking in restaurant kitchen",
                    "Elegant restaurant table setting",
                    "Malaysian cuisine dishes spread"
                ]
            }

        if self._has_any_word(d, ('salon', 'rambut', 'hair', 'beauty')):
            return {
                "hero": "Modern luxury hair salon interior",
                "gallery": [
                    "Hairstylist cutting hair in salon",
                    "Hair coloring treatment",
                    "Hair washing station",
                    "Hair styling products"
                ]
            }

        if self._has_any_word(d, ('kucing', 'cat', 'pet')):
            return {
                "hero": "Modern pet shop with cute cats",
                "gallery": [
                    "Adorable orange tabby cat",
                    "Cat food and supplies",
                    "Playful kittens",
                    "Cat grooming service"
                ]
            }

        if self._has_any_word(d, ("bakery", "roti", "kek", "cake")):
            return {
                "hero": "Artisan bakery with fresh bread and pastries",
                "gallery": [
                    "Fresh baked bread loaves",
                    "Decorated birthday cakes",
                    "Croissants and pastries",
                    "Baker preparing dough"
                ]
            }

        if self._has_any_word(d, ("kereta", "car", "bengkel", "workshop")):
            return {
                "hero": "Modern car workshop garage",
                "gallery": [
                    "Mechanic working on car engine",
                    "Car tire service",
                    "Auto mechanic under car",
                    "Automotive service center"
                ]
            }

        # Default
        return {
            "hero": f"{description} business storefront, professional",
            "gallery": [
                f"{description} products",
                f"{description} service",
                f"Customer at {description}",
                f"{description} interior"
            ]
        }

    async def generate_business_images(self, description: str) -> Optional[Dict]:
        """Generate all images for a business"""
        if not self.stability_api_key:
            return None

        prompts = self.get_image_prompts(description)

        logger.info("🎨 GENERATING IMAGES WITH STABILITY AI...")

        # Generate hero
        import asyncio
        hero = await self.generate_image(prompts["hero"])
        if not hero:
            return None

        # Generate gallery
        gallery = []
        for i, prompt in enumerate(prompts["gallery"]):
            logger.info(f"🎨 Gallery {i+1}/4...")
            img = await self.generate_image(prompt)
            if img:
                gallery.append(img)
            await asyncio.sleep(0.3)

        if len(gallery) < 3:
            return None

        logger.info(f"🎨 ✅ Generated {len(gallery) + 1} images")
        return {"hero": hero, "gallery": gallery}

    async def generate_food_image(
        self, food_name: str, zai_phase: Optional[Dict] = None, doodle: bool = False
    ) -> Optional[str]:
        """
        Generate AI image for a food item using the full pipeline:
        1. DeepSeek/Qwen generates detailed English description
        2. Stability AI generates image from description
        3. Image uploaded to Cloudinary

        Args:
            food_name: Name of the food item (e.g., "Nasi Kandar Special", "Ayam Goreng Berempah")

        Returns:
            Cloudinary URL of generated image, or None if generation fails
        """
        if not self._image_generation_available():
            logger.warning("🎨 No image-generation API key configured")
            return None

        try:
            logger.info(f"🎨 Generating AI image for: {food_name}")

            # Step 1: Check if it's a known Malaysian dish - prioritize Malaysian prompts
            malaysian_prompt = self._get_malaysian_prompt(food_name)
            if malaysian_prompt and "Malaysian" in malaysian_prompt:
                # Known Malaysian dish - use predefined prompt for accuracy
                detailed_description = malaysian_prompt
                logger.info(f"🇲🇾 Using Malaysian-specific prompt: {detailed_description[:100]}...")
            else:
                # Unknown dish - generate description using AI
                detailed_description = await self._generate_food_description(food_name)
                if not detailed_description:
                    logger.warning("⚠️ Failed to generate description, using generic fallback")
                    detailed_description = malaysian_prompt or f"{food_name}, professional food photography, high quality, realistic"
                else:
                    logger.info(f"📝 AI Description: {detailed_description[:100]}...")

            # Step 2: Generate image with Z.ai GLM-Image from the detailed
            # description
            image_url = await self._generate_image(
                detailed_description, zai_phase=zai_phase, doodle=doodle
            )

            if image_url:
                logger.info(f"✅ Generated image: {image_url[:60]}...")
            else:
                logger.warning(f"⚠️ Failed to generate image for: {food_name}")

            return image_url
        except Exception as e:
            logger.error(f"❌ Error generating food image: {e}")
            return None

    async def _generate_food_description(self, food_name: str) -> Optional[str]:
        """
        Use DeepSeek/Qwen to generate a detailed English description for Stability AI

        Args:
            food_name: Name of the food (e.g., "Nasi Kandar Special")

        Returns:
            Detailed English description for image generation, or None if failed
        """
        try:
            # Prepare prompt for AI to generate image description
            system_prompt = """You are an expert at creating detailed image prompts for AI image generation, specializing in Malaysian cuisine.

CRITICAL: Pay attention to the food's origin and style:
- Malaysian dishes (nasi kandar, ayam goreng, ikan bakar, etc.) should be described in authentic Malaysian/Mamak style
- Avoid confusing Malaysian food with Chinese, Thai, or other Asian cuisines
- Use specific Malaysian ingredients and presentation (banana leaf, curry gravy, sambal, etc.)

Focus on:
- Visual appearance (colors, textures, arrangement)
- Authentic traditional presentation (mamak style for Malaysian food)
- Serving method (banana leaf, plate, traditional serving)
- Specific ingredients visible (curry, rice, sambal for Malaysian)
- Photography style (food photography, professional lighting)

Keep the description concise (under 100 words) but highly descriptive and culturally accurate."""

            user_prompt = f"""Create a detailed image generation prompt for: "{food_name}"

IMPORTANT:
- If this contains "nasi", "ayam", "ikan", "mee" or other Malay words, it's MALAYSIAN food
- Describe Malaysian dishes authentically with curry, rice, sambal, banana leaf
- DO NOT describe Malaysian food as Chinese food
- Use "Malaysian" explicitly in the description for Malaysian dishes

Format: Just the image description, no explanations."""

            # Try DeepSeek first (better for descriptions)
            if self.deepseek_api_key:
                logger.info(f"🔷 Using DeepSeek to generate description for: {food_name}")
                try:
                    async with httpx.AsyncClient(timeout=30) as client:
                        response = await client.post(
                            f"{self.deepseek_base_url}/chat/completions",
                            headers={
                                "Authorization": f"Bearer {self.deepseek_api_key}",
                                "Content-Type": "application/json"
                            },
                            json={
                                "model": self.deepseek_model,
                                "messages": [
                                    {"role": "system", "content": system_prompt},
                                    {"role": "user", "content": user_prompt}
                                ],
                                "temperature": 0.7,
                                "max_tokens": 200
                            }
                        )

                        if response.status_code == 200:
                            result = response.json()
                            description = result["choices"][0]["message"]["content"].strip()
                            logger.info("✅ DeepSeek generated description")
                            return description
                        else:
                            logger.warning(f"DeepSeek failed: {response.status_code}")
                except Exception as e:
                    logger.warning(f"DeepSeek error: {e}")

            # Fallback to Qwen
            if self.qwen_api_key:
                logger.info(f"🟡 Using Qwen to generate description for: {food_name}")
                try:
                    async with httpx.AsyncClient(timeout=30) as client:
                        response = await client.post(
                            f"{self.qwen_base_url}/chat/completions",
                            headers={
                                "Authorization": f"Bearer {self.qwen_api_key}",
                                "Content-Type": "application/json"
                            },
                            json={
                                "model": "qwen4-max",
                                "enable_thinking": False,
                                "messages": [
                                    {"role": "system", "content": system_prompt},
                                    {"role": "user", "content": user_prompt}
                                ],
                                "temperature": 0.7,
                                "max_tokens": 200
                            }
                        )

                        if response.status_code == 200:
                            result = response.json()
                            description = result["choices"][0]["message"]["content"].strip()
                            logger.info("✅ Qwen generated description")
                            return description
                        else:
                            logger.warning(f"Qwen failed: {response.status_code}")
                except Exception as e:
                    logger.warning(f"Qwen error: {e}")

            # No AI available
            logger.warning("No AI service available for description generation")
            return None

        except Exception as e:
            logger.error(f"Error generating food description: {e}")
            return None

    async def _generate_stability_image(
        self, prompt: str, food: bool = True, doodle: bool = False
    ) -> Optional[str]:
        """Generate image with Stability AI and upload to Cloudinary.

        Args:
            prompt: the image prompt seed.
            food: when True (default, food path) the prompt is routed through
                _get_malaysian_prompt() which maps known dish names to curated
                food prompts and otherwise appends "Malaysian style, food
                photography, appetizing". Non-food callers pass food=False to
                skip that food-oriented mapping — the prompt is used verbatim —
                so e.g. a toy-shop product isn't turned into a food photo.
        """
        stability_key = os.getenv("STABILITY_API_KEY")
        if not stability_key:
            logger.warning("🎨 No STABILITY_API_KEY")
            return None

        try:
            # Smart prompt for Malaysian context (food path only). Non-food
            # prompts pass through subject-unchanged but still get the
            # no-text suffix (idempotent) — no generated image may carry
            # lettering. doodle=True restyles the result into a cartoon
            # illustration (Doodle Cartoon sites must not get photos).
            smart_prompt = self._shape_image_prompt(prompt, food, doodle)
            logger.info(f"🎨 Prompt: {smart_prompt[:80]}...")

            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(
                    "https://api.stability.ai/v2beta/stable-image/generate/core",
                    headers={
                        "Authorization": f"Bearer {stability_key}",
                        "Accept": "image/*"
                    },
                    files={"none": ""},
                    data={
                        "prompt": smart_prompt,
                        # Round 2: the universal negative (no text, no
                        # letters, no logo, no watermark, no people's faces)
                        # rides on every image, whatever the category.
                        "negative_prompt": (
                            f"{self._IMAGE_NEGATIVE_PROMPT}, {image_subjects.NEGATIVE_TERMS}, {self._DOODLE_NEGATIVE_TERMS}"
                            if doodle else f"{self._IMAGE_NEGATIVE_PROMPT}, {image_subjects.NEGATIVE_TERMS}"
                        ),
                        "output_format": "png",
                        "aspect_ratio": "16:9"
                    }
                )

                if response.status_code == 200:
                    # Upload to Cloudinary
                    result = cloudinary.uploader.upload(
                        response.content,
                        folder="binaapp"
                    )
                    url = result.get("secure_url")
                    logger.info(f"☁️ Uploaded to Cloudinary: {url[:50]}...")
                    return url
                else:
                    logger.error(f"🎨 Stability AI failed: {response.status_code} - {response.text[:200]}")
                    return None
        except Exception as e:
            logger.error(f"🎨 Error generating image: {e}")
            return None

    @staticmethod
    def _verbatim_download_url(image_url: str):
        """Build an httpx URL that preserves the API-returned target verbatim.

        httpx.URL(str) re-normalizes the path/query (e.g. re-encoding spaces
        or unicode inside ?ufileattname=...), which breaks mfile.z.ai's
        filename-keyed download URLs — the CDN 404s a URL that opens fine in
        a browser. Rebuilding with raw_path keeps path+query byte-for-byte;
        only characters that are illegal in an HTTP request target (control
        chars, space, non-ASCII) are utf-8 percent-encoded — exactly what a
        browser puts on the wire. Falls back to the raw string on any parse
        error.
        """
        try:
            parts = urlsplit(image_url)
            target = parts.path + (f"?{parts.query}" if parts.query else "")
            wire_target = "".join(
                ch if 0x20 < ord(ch) < 0x7F else quote(ch) for ch in target
            )
            return httpx.URL(
                scheme=parts.scheme,
                host=parts.hostname,
                port=parts.port,
                raw_path=wire_target.encode("ascii"),
            )
        except Exception:
            return image_url

    async def _generate_image_zai(self, prompt: str) -> Optional[str]:
        """Generate an image with Z.ai (CogView / GLM-Image) and upload to Cloudinary.

        POSTs the OpenAI-style images payload to {zai_base_url}/images/generations.
        The response carries a hosted image URL (data[0].url) — we download it
        and push the bytes through the same Cloudinary upload the Stability
        path uses, so downstream behaviour (PHOTO_SLOT binding, prompt wiring)
        is identical regardless of provider. Each HTTP call is bounded by
        ZAI_IMAGE_TIMEOUT_SECONDS; a 429 (Z.ai code 1302 rate limit) is
        retried with ZAI_IMAGE_RETRY_BACKOFF_SECONDS backoff before giving up.
        Returns the Cloudinary secure URL, or None on any failure — the
        _generate_image dispatcher decides the fallback. Callers must go
        through _generate_image, which serializes Z.ai requests (the endpoint
        rejects concurrency) and enforces the per-build phase budget.
        """
        if not self.zai_api_key:
            logger.warning("🎨 No ZAI_API_KEY — cannot generate Z.ai image")
            return None

        try:
            logger.info(f"🎨 Z.ai ({self.zai_image_model}) prompt: {prompt[:80]}...")
            backoffs = ZAI_IMAGE_RETRY_BACKOFF_SECONDS
            want_b64 = zai_image_b64_enabled()
            async with httpx.AsyncClient(timeout=ZAI_IMAGE_TIMEOUT_SECONDS) as client:

                async def _post_with_rate_limit_retry(payload: Dict):
                    """POST the images payload, retrying 429s (code 1302)."""
                    resp = None
                    for attempt in range(1 + len(backoffs)):
                        resp = await client.post(
                            f"{self.zai_base_url}/images/generations",
                            headers={
                                "Authorization": f"Bearer {self.zai_api_key}",
                                "Content-Type": "application/json",
                            },
                            json=payload,
                        )
                        if resp.status_code != 429:
                            break
                        if attempt < len(backoffs):
                            # Jittered, and no new image starts meanwhile.
                            wait = self._get_image_queue().note_rate_limited(backoffs[attempt], _IMAGE_OWNER.get())
                            logger.warning(
                                f"🎨 Z.ai image rate-limited (429/code 1302) — "
                                f"retry {attempt + 1}/{len(backoffs)} in {wait:.1f}s"
                            )
                            await asyncio.sleep(wait)
                    return resp

                image_url: Optional[str] = None
                image_bytes: Optional[bytes] = None
                async_state = "off"
                if zai_image_async_enabled() and self.zai_image_model.lower() == "glm-image":
                    async_state, image_url = await self._zai_async_image_url(client, prompt)
                    if async_state == "failed":
                        return None

                if async_state == "ok":
                    pass  # image_url set; download below
                else:
                    payload = {
                        "model": self.zai_image_model,
                        "prompt": prompt,
                        "size": "1024x1024",
                    }
                    if want_b64:
                        payload["response_format"] = "b64_json"
                    response = await _post_with_rate_limit_retry(payload)

                    # ZAI_IMAGE_B64 graceful degrade #1: if the API rejects the
                    # response_format param outright, re-request in URL format.
                    if want_b64 and response.status_code not in (200, 429):
                        logger.warning(
                            f"🎨 Z.ai rejected response_format=b64_json "
                            f"({response.status_code}: {response.text[:120]}) — "
                            f"retrying in URL format"
                        )
                        want_b64 = False
                        payload.pop("response_format", None)
                        response = await _post_with_rate_limit_retry(payload)

                    if response.status_code == 429:
                        logger.error(
                            f"🎨 Z.ai image rate limit persisted after "
                            f"{len(backoffs)} retries — giving up: {response.text[:200]}"
                        )
                        return None
                    if response.status_code != 200:
                        logger.error(
                            f"🎨 Z.ai image failed: {response.status_code} - {response.text[:200]}"
                        )
                        return None

                    data = response.json()
                    items = data.get("data") or []
                    first = (items[0] or {}) if items else {}
                    image_url = first.get("url")
                    image_bytes = None
                    if want_b64:
                        b64_data = first.get("b64_json")
                        if b64_data:
                            image_bytes = base64.b64decode(b64_data)
                            logger.info("🎨 Z.ai returned b64_json — skipping CDN download")
                        elif image_url:
                            # Graceful degrade #2: param accepted but field absent.
                            logger.warning("🎨 Z.ai returned no b64_json — falling back to URL download")
                    if image_bytes is None and not image_url:
                        logger.error("🎨 Z.ai image response had no data[0].url or b64_json")
                        return None

            if image_bytes is None:
                # Download on a dedicated client: follow CDN redirects, keep
                # the returned URL verbatim (no re-encoding of
                # ?ufileattname=...), send a browser-like UA, and retry 404s —
                # mfile.z.ai can lag a few seconds before a fresh image is
                # actually fetchable.
                download_url = self._verbatim_download_url(image_url)
                retry_delays = ZAI_IMAGE_DOWNLOAD_RETRY_DELAYS_SECONDS
                async with httpx.AsyncClient(
                    timeout=ZAI_IMAGE_TIMEOUT_SECONDS,
                    follow_redirects=True,
                ) as dl_client:
                    download = None
                    for attempt in range(1 + len(retry_delays)):
                        download = await dl_client.get(
                            download_url,
                            headers={
                                "User-Agent": ZAI_IMAGE_DOWNLOAD_USER_AGENT,
                                "Accept": "image/*,*/*;q=0.8",
                            },
                        )
                        if download.status_code != 404:
                            break
                        if attempt < len(retry_delays):
                            wait = retry_delays[attempt]
                            logger.warning(
                                f"🎨 Z.ai image download 404 (CDN propagation lag?) — "
                                f"retry {attempt + 1}/{len(retry_delays)} in {wait:.0f}s"
                            )
                            await asyncio.sleep(wait)
                if download.status_code != 200:
                    logger.error(
                        f"🎨 Z.ai image download failed: {download.status_code} "
                        f"(requested URL: {download_url} | API returned: {image_url})"
                    )
                    return None
                image_bytes = download.content

            result = cloudinary.uploader.upload(image_bytes, folder="binaapp")
            url = result.get("secure_url")
            if url:
                logger.info(f"☁️ Z.ai image uploaded to Cloudinary: {url[:50]}...")
            return url
        except httpx.TimeoutException:
            logger.error(f"🎨 Z.ai image timed out ({ZAI_IMAGE_TIMEOUT_SECONDS:.0f}s cap)")
            return None
        except Exception as e:
            logger.error(f"🎨 Z.ai image error: {e}")
            return None

    async def _zai_async_image_url(self, client: "httpx.AsyncClient", prompt: str) -> Tuple[str, Optional[str]]:
        """Generate with GLM-Image through Z.ai's async API.

        POST {base}/async/images/generations returns a task `id`; poll
        GET {base}/async-result/{id} until task_status is SUCCESS (URL in
        image_result[0].url) or FAIL, within ZAI_IMAGE_TIMEOUT_SECONDS.
        Returns ("ok", url), ("failed", None), or ("unsupported", None) when
        the async endpoint itself is unavailable, so the caller can use the
        synchronous endpoint instead. 429s on submit are retried with
        ZAI_IMAGE_RETRY_BACKOFF_SECONDS like the synchronous path.
        """
        headers = {
            "Authorization": f"Bearer {self.zai_api_key}",
            "Content-Type": "application/json",
        }
        payload = {"model": "glm-image", "prompt": prompt, "size": "1024x1024"}
        backoffs = ZAI_IMAGE_RETRY_BACKOFF_SECONDS
        resp = None
        for attempt in range(1 + len(backoffs)):
            resp = await client.post(f"{self.zai_base_url}/async/images/generations", headers=headers, json=payload)
            if resp.status_code != 429:
                break
            if attempt < len(backoffs):
                # Jittered, so the images that were refused together do not
                # all come back in the same instant; and no new image is
                # started while the provider is refusing.
                wait = self._get_image_queue().note_rate_limited(backoffs[attempt], _IMAGE_OWNER.get())
                logger.warning(
                    f"🎨 Z.ai async image rate-limited (429) — retry {attempt + 1}/{len(backoffs)} in {wait:.1f}s"
                )
                await asyncio.sleep(wait)
        if resp.status_code == 429:
            logger.error(f"🎨 Z.ai async image rate limit persisted — giving up: {resp.text[:200]}")
            return "failed", None
        if resp.status_code in (404, 405):
            logger.warning(f"🎨 Z.ai async image endpoint unavailable ({resp.status_code}) — using the sync endpoint")
            return "unsupported", None
        if resp.status_code != 200:
            logger.error(f"🎨 Z.ai async image submit failed: {resp.status_code} - {resp.text[:200]}")
            return "failed", None
        task_id = (resp.json() or {}).get("id")
        if not task_id:
            logger.error(f"🎨 Z.ai async image submit returned no task id: {resp.text[:200]}")
            return "failed", None

        deadline = time.monotonic() + ZAI_IMAGE_TIMEOUT_SECONDS
        poll = max(0.0, ZAI_IMAGE_POLL_SECONDS)
        while time.monotonic() < deadline:
            await asyncio.sleep(poll)
            r = await client.get(f"{self.zai_base_url}/async-result/{task_id}", headers=headers)
            if r.status_code == 429:
                continue
            if r.status_code != 200:
                logger.error(f"🎨 Z.ai async image poll failed: {r.status_code} - {r.text[:200]}")
                return "failed", None
            data = r.json() or {}
            status = str(data.get("task_status") or "").upper()
            if status == "SUCCESS":
                results = data.get("image_result") or []
                url = (results[0] or {}).get("url") if results else None
                if not url:
                    logger.error("🎨 Z.ai async image succeeded with no image_result[0].url")
                    return "failed", None
                logger.info(f"🎨 Z.ai async image ready (task {task_id})")
                return "ok", url
            if status == "FAIL":
                logger.error(f"🎨 Z.ai async image task {task_id} failed: {str(data)[:200]}")
                return "failed", None
        logger.error(f"🎨 Z.ai async image task {task_id} timed out ({ZAI_IMAGE_TIMEOUT_SECONDS:.0f}s cap)")
        return "failed", None

    async def _timed_image_check(self, zai_phase: Optional[Dict], url: str, label: str, note):
        """The vision check of one image, its time added to the build's
        numbers (``gate_seconds``)."""
        _t = time.monotonic()
        try:
            return await image_vision_check.check_image(url, label, call_model=self._call_image_check_model, note=note)
        finally:
            if zai_phase is not None:
                zai_phase["gate_seconds"] = zai_phase.get("gate_seconds", 0.0) + (time.monotonic() - _t)
                zai_phase["gate_calls"] = zai_phase.get("gate_calls", 0) + 1

    def image_metrics(self, zai_phase: Optional[Dict]) -> Dict[str, float]:
        """What the image phase of one build cost, for the job's timings:
        images asked of the provider, seconds per image, seconds waiting
        for a turn in the shared queue, provider refusals for rate, time in
        the vision check, images drawn again after a refusal."""
        if not zai_phase:
            return {}
        q = self._get_image_queue().stats_for(str(zai_phase.get("owner") or "shared")).as_dict()
        return {
            "img_requests": q["images"], "img_ok": q["ok"], "img_failed": q["failed"], "img_timeouts": q["timeouts"],
            "img_seconds_avg": q["run_avg"], "img_seconds_max": q["run_max"],
            "img_queue_wait_avg": q["queue_wait_avg"], "img_queue_wait_max": q["queue_wait_max"],
            "img_rate_limited": q["rate_limited"],
            "img_gate_seconds": round(float(zai_phase.get("gate_seconds", 0.0)), 2),
            "img_gate_checks": int(zai_phase.get("gate_calls", 0)),
            "img_regenerated": int(zai_phase.get("regenerated", 0)),
            "img_late": int(zai_phase.get("late", 0)),
        }

    def _note_ai_image(self, url: str) -> None:
        """Generated (not uploaded, not stock): labelled "Gambar hiasan"."""
        urls = getattr(self, "_ai_image_urls", None)
        if not isinstance(urls, set):
            urls = set(urls or ())
            self._ai_image_urls = urls
        urls.add(url)

    def _get_image_queue(self) -> "image_queue.FairImageQueue":
        """The one image queue of this process (shared by every AIService
        instance and every build): a global limit of
        zai_image_concurrency() images in flight, builds taking turns."""
        return image_queue.get_queue("zai", lambda: zai_image_concurrency())

    @staticmethod
    def _new_zai_image_phase() -> Dict:
        """Per-build Z.ai image phase state, threaded through every image call
        of one generate_website build (auto-fill + food-image pass share it).
        `spent` accumulates the time spent INSIDE Z.ai image calls — HTML
        generation between the two passes doesn't count against the budget.
        """
        return {
            "spent": 0.0,
            "budget": zai_image_phase_budget_seconds(),
            "exhausted": False,
            # Timing logs: images waiting for a Z.ai slot, and the measured
            # seconds per Z.ai image.
            "queued": 0,
            "calls": 0,
            "avg": zai_image_expected_seconds(),
            "started": time.monotonic(),
            # This build's name in the shared image queue (fair turns).
            "owner": uuid.uuid4().hex[:12],
            # Seconds spent in the vision check, and images drawn again
            # after the check refused one.
            "gate_seconds": 0.0,
            "regenerated": 0,
        }

    def _zai_phase_exhausted(self, zai_phase: Optional[Dict]) -> bool:
        """True once this build's Z.ai image budget is spent (logged once)."""
        if not zai_phase:
            return False
        if zai_phase.get("exhausted"):
            return True
        # `spent` sums every image's own time; with N images in flight at
        # once the build only waits about spent / N.
        waited = zai_phase["spent"] / zai_image_concurrency()
        if waited >= zai_phase["budget"]:
            zai_phase["exhausted"] = True
            logger.warning(
                f"⏰ Z.ai image phase budget exhausted "
                f"({waited:.0f}s >= {zai_phase['budget']:.0f}s) — "
                f"remaining images use the stock fallback"
            )
            return True
        return False

    async def _pace_zai_image_request(self) -> None:
        """Sleep so consecutive Z.ai requests are at least
        ZAI_IMAGE_REQUEST_DELAY_SECONDS apart. Called under the lock."""
        delay = zai_image_request_delay_seconds()
        if delay <= 0 or not self._zai_last_request_at:
            return
        wait = delay - (time.monotonic() - self._zai_last_request_at)
        if wait > 0:
            await asyncio.sleep(wait)

    async def _generate_image(
        self,
        prompt: str,
        food: bool = True,
        zai_phase: Optional[Dict] = None,
        doodle: bool = False,
    ) -> Optional[str]:
        """Single-image generation: Z.ai GLM-Image only.

        Stability is no longer used (its endpoint answered 410 and silently
        cost photos). Requests pass a concurrency gate of
        zai_image_concurrency() slots with a spacing delay; time spent is
        recorded in `zai_phase` for the build's timing logs. Returns a
        Cloudinary URL, or None when Z.ai fails (the existing no-image
        behaviour applies downstream).
        """
        # The FULL, untruncated prompt actually leaving for the provider.
        # Every other prompt log in this file truncates (80 chars at the Z.ai
        # call, 50-60 elsewhere), which is exactly why a wrong hero could not
        # be diagnosed from production logs: the substring that proved which
        # template fired was always past the cut. A silent prompt substitution
        # is itself a bug, so this line is INFO and never truncated.
        logger.info(
            f"🎨 IMAGE PROMPT [provider={image_provider()} food={food} "
            f"doodle={doodle}]: {prompt}"
        )

        if image_provider() == "zai":
            # Same Malaysian-food prompt mapping the Stability path applies
            # internally, so a raw dish name still becomes a curated prompt.
            # Non-food prompts get the (idempotent) no-text suffix here for
            # the same reason the Stability path does. doodle=True restyles
            # the result into a cartoon illustration.
            zai_prompt = self._shape_image_prompt(prompt, food, doodle)
            # GLM-Image has no negative_prompt field: the universal negative
            # goes on as positive-phrased exclusions (idempotent).
            zai_prompt = image_subjects.with_negative(zai_prompt)
            url = None
            if self._zai_phase_exhausted(zai_phase):
                logger.warning("🎨 Z.ai image phase budget spent — skipping this image (stock fallback applies)")
                return None
            if zai_phase is not None:
                zai_phase["queued"] = zai_phase.get("queued", 0) + 1
            _owner = str((zai_phase or {}).get("owner") or "shared")

            async def _one_image():
                self._zai_last_request_at = time.monotonic()
                _zai_started = time.monotonic()
                _token = _IMAGE_OWNER.set(_owner)
                try:
                    return await self._generate_image_zai(zai_prompt)
                finally:
                    _IMAGE_OWNER.reset(_token)
                    if zai_phase is not None:
                        _took = time.monotonic() - _zai_started
                        zai_phase["spent"] += _took
                        zai_phase["calls"] = zai_phase.get("calls", 0) + 1
                        # Running mean of this build's Z.ai images.
                        zai_phase["avg"] = zai_phase.get("avg", _took) + (_took - zai_phase.get("avg", _took)) / zai_phase["calls"]

            def _budget_spent() -> bool:
                # Re-check once the turn comes: images ahead of us may have
                # spent the budget that protects the build's timeout.
                if self._zai_phase_exhausted(zai_phase):
                    logger.warning("🎨 Z.ai image phase budget spent while queued — skipping this image")
                    return True
                return False

            try:
                # One queue for every build on this server: a global limit,
                # builds taking turns, a time limit per image.
                url = await self._get_image_queue().run(
                    _owner, _one_image,
                    time_limit=zai_image_hard_limit_seconds(),
                    before_start=self._pace_zai_image_request,
                    should_skip=_budget_spent,
                )
            finally:
                if zai_phase is not None:
                    zai_phase["queued"] = max(0, zai_phase.get("queued", 1) - 1)
            if url:
                logger.info(f"🖼️ Image served by provider=zai: {url[:60]}...")
            return url
        return None

    def _image_generation_available(self) -> bool:
        """True when Z.ai (the only image provider) has a key set."""
        return bool(self.zai_api_key)

    #: What the rest of an item's name says the dish is made with, in the
    #: words an image model draws. Longest first. A word that is not here
    #: is left out of the prompt (an unknown word gets lettered into the
    #: picture more often than it gets drawn).
    _DISH_MAIN_WORDS = (
        ("ayam goreng", "fried chicken"), ("ayam bakar", "grilled chicken"), ("ayam madu", "honey-glazed chicken"),
        ("ayam masak merah", "chicken in red chilli sauce"), ("kari ayam", "chicken curry"),
        ("kambing", "mutton"), ("daging", "beef"), ("ayam", "chicken"), ("ikan", "fish"),
        ("udang", "prawns"), ("sotong", "squid"), ("telur", "egg"),
    )

    def _dish_prompt_for(self, base: str, item_lower: str, key: str) -> str:
        """A curated dish prompt, made to show what THIS item is made with.

        "Nasi Kandar Kambing" matched "nasi kandar" and was drawn with
        chicken, because the curated prompt names one. The part of the name
        the key does not cover is read for a main ingredient: it fills the
        prompt's ``{main|default}`` slot, or is added to a prompt without
        one. A name that says nothing more keeps the default."""
        rest = re.sub(rf"\b{re.escape(key)}\b", " ", item_lower, count=1)
        mains: List[str] = []
        for word, english in self._DISH_MAIN_WORDS:
            if self._has_word(rest, word):
                mains.append(english)
                rest = re.sub(rf"\b{re.escape(word)}\b", " ", rest)
        slot = re.search(r"\{main\|([^}]*)\}", base)
        if slot:
            return base.replace(slot.group(0), " and ".join(mains) if mains else slot.group(1))
        if mains:
            return f"{base}, made with {' and '.join(mains)}, clearly visible"
        return base

    def _get_malaysian_prompt(self, item: str) -> str:
        """Convert Malaysian food names to detailed prompts"""
        prompts = {
            "nasi kandar": "Malaysian nasi kandar, a plate of white rice flooded with mixed curry gravies, with {main|curry chicken}, okra and cabbage, food photography, high quality, realistic",
            "nasi lemak": "Malaysian nasi lemak coconut rice, sambal, egg, anchovies, peanuts, banana leaf, food photography, high quality",
            "nasi goreng": "Malaysian nasi goreng fried rice, egg, vegetables, sambal, food photography, high quality",
            "nasi ayam": "Malaysian chicken rice hainanese nasi ayam, roasted chicken, rice, cucumber, food photography",
            "nasi briyani": "Malaysian nasi briyani biryani rice, spiced rice, chicken, raita, food photography",
            "nasi kerabu": "Malaysian nasi kerabu blue rice, herbs, vegetables, fish, food photography, traditional",

            "mee goreng": "Malaysian mee goreng yellow noodles, egg, vegetables, spicy, food photography, high quality",
            "mee goreng mamak": "Malaysian mamak mee goreng, stir-fried yellow noodles in a reddish-brown sauce with fried tofu, potato, egg and a lime wedge, on a plate, food photography, high quality",
            "maggi goreng": "Malaysian mamak maggi goreng, stir-fried curly instant noodles with egg, vegetables and chilli, on a plate, food photography, high quality",
            "char kway teow": "Malaysian char kway teow flat noodles, prawns, cockles, wok fried, food photography",
            "laksa": "Malaysian laksa spicy noodle soup, coconut milk, shrimp, food photography, traditional",
            "hokkien mee": "Malaysian hokkien mee dark noodles, prawns, pork, food photography, high quality",
            "mee rebus": "Malaysian mee rebus noodles, thick gravy, egg, food photography",

            "ayam goreng": "Malaysian fried chicken ayam goreng berempah, crispy, golden, turmeric, food photography, close up",
            "ayam percik": "Malaysian ayam percik grilled chicken, coconut sauce, food photography, traditional",
            "rendang": "Malaysian beef rendang curry, coconut milk, spicy, food photography, close up, high quality",

            "ikan bakar": "Malaysian ikan bakar grilled fish, sambal, banana leaf, food photography, traditional",
            "ikan": "Malaysian grilled fish, sambal sauce, food photography, high quality",

            # The variant IS the dish: "kosong" is plain (no meat anywhere
            # in the frame), "tisu" is the tall paper-thin cone, "telur" is
            # the egg-filled square. One "roti" prompt drew the same
            # flatbread beside a meat curry for all of them.
            "roti canai kosong": "Malaysian plain roti canai, one golden flaky flatbread on a plate, a small bowl of yellow dhal on the side, no meat, food photography",
            "roti kosong": "Malaysian plain roti canai, one golden flaky flatbread on a plate, a small bowl of yellow dhal on the side, no meat, food photography",
            "roti telur": "Malaysian roti telur, a square folded flatbread filled with egg, golden and flaky, a small bowl of yellow dhal on the side, no meat, food photography",
            "roti tisu": "Malaysian roti tisu, a very tall paper-thin crispy flatbread rolled into an upright cone standing on a plate, golden and glossy with sugar, food photography",
            "roti planta": "Malaysian roti planta, a flaky flatbread glazed with melted margarine and sugar, on a plate, food photography",
            "roti bom": "Malaysian roti bom, a small thick round coiled flatbread, golden and sweet, on a plate, food photography",
            "roti sardin": "Malaysian roti sardin, a square folded flatbread filled with sardine and onion, a small bowl of yellow dhal on the side, food photography",
            "roti bawang": "Malaysian roti bawang, a square folded flatbread filled with sliced onion, a small bowl of yellow dhal on the side, food photography",
            "roti pisang": "Malaysian roti pisang, a square folded flatbread filled with sliced banana, golden and sweet, on a plate, food photography",
            "roti canai": "Malaysian roti canai, golden flaky flatbread on a plate, a small bowl of yellow dhal on the side, food photography",
            "roti": "Malaysian roti flatbread on a plate, a small bowl of yellow dhal on the side, food photography",
            "murtabak": "Malaysian murtabak stuffed pancake, egg, meat, curry, food photography",

            "satay": "Malaysian satay skewered meat, peanut sauce, cucumber, food photography, traditional, close up",

            "teh tarik": "Malaysian teh tarik pulled milk tea, frothy, glass, food photography, traditional",
            "kopi": "Malaysian kopi coffee traditional, glass cup, food photography",

            "cendol": "Malaysian cendol dessert, shaved ice, coconut milk, gula melaka, green jelly, food photography",
            "ais kacang": "Malaysian ais kacang shaved ice dessert, colorful toppings, food photography",

            "pelbagai lauk": "Malaysian mixed side dishes, variety of curries and vegetables, food photography",
            "lauk": "Malaysian side dishes curry vegetables, food photography",

            # Cake / bakery / dessert — a cake shop's menu items must render as
            # cakes, not savoury dishes or traditional kuih.
            "kek harijadi": "Beautifully decorated birthday cake with frosting and toppings, celebration cake, close-up, appetizing bakery photography",
            "kek hari jadi": "Beautifully decorated birthday cake with frosting and toppings, celebration cake, close-up, appetizing bakery photography",
            "kek perkahwinan": "Elegant tiered wedding cake with delicate decoration, luxurious celebration cake, close-up, appetizing bakery photography",
            "kek kahwin": "Elegant tiered wedding cake with delicate decoration, luxurious celebration cake, close-up, appetizing bakery photography",
            "kek coklat": "Rich moist chocolate cake with ganache, decadent slice, close-up, appetizing dessert photography",
            "kek cheese": "Creamy baked cheesecake slice with smooth top, close-up, appetizing dessert photography",
            "cheesecake": "Creamy baked cheesecake slice with smooth top, close-up, appetizing dessert photography",
            "kek batik": "Malaysian kek batik chocolate biscuit cake slices, close-up, appetizing dessert photography",
            "cupcake": "Assortment of frosted cupcakes with colourful decoration, close-up, appetizing bakery photography",
            "brownies": "Fudgy chocolate brownies stacked, rich and moist, close-up, appetizing dessert photography",
            "muffin": "Freshly baked muffins with golden tops, close-up, appetizing bakery photography",
            "tart": "Glazed fruit tart with pastry crust, close-up, appetizing bakery photography",
            "cake": "Beautifully decorated cake with frosting, celebration cake, close-up, appetizing bakery photography",
            "kek": "Beautifully decorated cake with frosting, celebration cake, close-up, appetizing bakery photography",
            "pastry": "Assortment of freshly baked pastries, flaky golden layers, close-up, appetizing bakery photography",
            "pastri": "Assortment of freshly baked pastries, flaky golden layers, close-up, appetizing bakery photography",
            "donut": "Glazed donuts with colourful toppings, close-up, appetizing bakery photography",
        }

        item_lower = item.lower().strip()

        # Every branch carries the no-text suffix: gallery/menu-card food
        # images used to come back with garbled pseudo-text (signage,
        # labels) because only hero prompts were protected.

        # Direct exact match
        if item_lower in prompts:
            return self._with_no_text_suffix(self._dish_prompt_for(prompts[item_lower], item_lower, item_lower))

        # Fuzzy matching - check if item contains any key as a whole word
        # ('kopi' must not match "fotokopi", 'ikan' not "kecantikan").
        # Longest keys first so "Nasi Lemak Special" hits "nasi lemak",
        # not a shorter overlapping key.
        for key in sorted(prompts, key=len, reverse=True):
            if self._has_word(item_lower, key):
                return self._with_no_text_suffix(self._dish_prompt_for(prompts[key], item_lower, key))

        # Dessert/bakery-aware generic fallback: an unlisted cake/dessert name
        # ("Kek Red Velvet", "Set Kek Istimewa") must not be forced into the
        # "Malaysian style" savoury bias — render it as a cake/dessert.
        if self._has_any_word(item_lower, self._BAKERY_SUBTYPE_KEYWORDS):
            return self._with_no_text_suffix(
                f"Professional close-up photo of {item}, freshly baked cake and "
                "dessert, appetizing bakery photography, high quality, realistic"
            )

        # Generic food prompt
        return self._with_no_text_suffix(
            f"Professional close-up photo of {item}, "
            + ("a drink served in a glass" if _is_drink_name(item) else "a cooked dish served plated on a table")
            + ", Malaysian style, food photography, high quality, realistic, appetizing"
        )

    # Known dish vocabulary — the single source for both keyword extraction
    # and the business-name overlap guard in _extract_product_phrase.
    # Compound/specific street foods FIRST so a single-product stall's
    # actual product ranks ahead of any generic dish also mentioned.
    # Cake/bakery terms lead the list (and sit ahead of the generic
    # "kuih") so a cake shop that also mentions kuih extracts CAKE as its
    # product — the fallback used to pick "kuih" and emit a kuih menu for
    # a "kedai cake".
    _COMMON_DISH_ITEMS = ["kek harijadi", "kek hari jadi", "kek perkahwinan",
                          "kek kahwin", "kek coklat", "kek cheese", "cheesecake",
                          "cupcake", "brownies", "kek batik", "kek lapis",
                          "kek", "cake", "goreng pisang", "pisang goreng",
                          "keropok lekor",
                          "apam balik", "char kuey teow", "nasi kandar",
                          "nasi lemak", "nasi goreng", "nasi ayam", "mee goreng",
                          "mee kari", "ayam goreng", "roti canai", "murtabak",
                          "teh tarik", "ikan bakar", "pelbagai lauk", "satay",
                          "sate", "burger", "laksa", "cendol", "rojak", "kuih",
                          "popia", "donut", "waffle", "pau"]
    # Individual tokens of the above — a phrase made only of these is a real
    # dish even when it also appears in the business name ("Nasi Lemak Ali").
    _KNOWN_DISH_TOKENS = frozenset(
        tok for item in _COMMON_DISH_ITEMS for tok in item.split()
    )
    # Shop-type / legal-entity nouns that appear in business names but carry
    # no product identity — ignored when checking business-name overlap.
    _BUSINESS_NAME_TYPE_WORDS = frozenset({
        "warung", "kedai", "restoran", "restaurant", "cafe", "kafe", "gerai",
        "stall", "bakery", "bakeri", "catering", "katering", "enterprise",
        "trading", "resources", "sdn", "bhd", "the", "shop", "store", "house",
    })

    def _extract_menu_items(self, description: str) -> list:
        """Extract menu items from description"""
        common_items = self._COMMON_DISH_ITEMS
        found = []
        desc_lower = description.lower()
        for item in common_items:
            # Whole-word match — a raw substring check let short tokens like
            # "kek" match "kekacang"/"kekal" and misclassify a savoury warung
            # as a cake shop.
            if self._has_word(desc_lower, item):
                found.append(item)
        return found if found else ["hero image"]

    def _detect_business_category(self, description: str) -> str:
        """Detect if business is food/restaurant or clothing/fashion"""
        desc_lower = description.lower()

        # Clothing/Fashion keywords
        clothing_keywords = [
            "baju", "shirt", "t-shirt", "kemeja", "fashion", "boutique", "clothing",
            "pakaian", "tudung", "hijab", "scarf", "shawl", "dress", "pants",
            "seluar", "skirt", "jacket", "blazer", "apparel", "garment",
            "butik", "koleksi", "collection", "wear", "attire"
        ]

        # Food/Restaurant keywords
        food_keywords = [
            "nasi", "mee", "ayam", "ikan", "restaurant", "restoran", "cafe",
            "kafe", "kedai makan", "food", "makan", "masak", "cook", "menu",
            "roti", "satay", "rendang", "curry", "mamak", "warung"
        ]

        # Count matches
        clothing_score = sum(1 for keyword in clothing_keywords if keyword in desc_lower)
        food_score = sum(1 for keyword in food_keywords if keyword in desc_lower)

        if clothing_score > food_score:
            return "clothing"
        elif food_score > 0:
            return "food"
        else:
            return "general"

    def _extract_clothing_items(self, description: str) -> list:
        """Extract clothing/fashion items from description"""
        common_items = ["shirt", "baju", "t-shirt", "kemeja", "seluar", "pants",
                        "dress", "tudung", "hijab", "koleksi", "collection"]
        found = []
        desc_lower = description.lower()
        for item in common_items:
            if item in desc_lower:
                found.append(item)
        # If nothing found, return generic clothing items
        return found if found else ["shirt", "baju", "koleksi", "collection"]

    def _get_clothing_prompt(self, item: str) -> str:
        """Get appropriate Stability AI prompt for clothing items"""
        item_lower = item.lower()

        prompts = {
            "shirt": "Premium men's dress shirt on mannequin, elegant fabric, professional product photography, boutique setting",
            "baju": "Malaysian men's traditional and modern clothing, baju melayu and casual shirts, fashion photography",
            "t-shirt": "Stylish men's t-shirt on display, modern casual wear, product photography",
            "kemeja": "Elegant men's formal shirt, crisp fabric, professional fashion photography",
            "seluar": "Men's premium pants on display, formal and casual wear, boutique photography",
            "pants": "Men's premium pants on display, formal and casual wear, boutique photography",
            "dress": "Elegant dress on mannequin, luxury boutique setting, fashion photography",
            "tudung": "Elegant hijab tudung collection display, various styles, Malaysian fashion photography",
            "hijab": "Elegant hijab collection display, various colors and styles, fashion photography",
            "koleksi": "Stylish men's clothing collection display, premium shirts and apparel, boutique setting",
            "collection": "Premium men's clothing collection, modern boutique display, fashion photography",
        }

        for key, prompt in prompts.items():
            if key in item_lower:
                return prompt

        return f"Professional {item} display, Malaysian boutique, fashion photography"

    # Malay to English translation for Stability AI
    MALAY_TO_ENGLISH = {
        "jam tangan": "wristwatch timepiece",
        "jam": "watch clock",
        "baju": "shirt clothing garment",
        "kasut": "shoes footwear",
        "tudung": "hijab headscarf",
        "makanan": "food cuisine",
        "restoran": "restaurant dining",
        "kedai": "shop store",
        "perkhidmatan": "services",
        "kecantikan": "beauty cosmetics",
        "salon": "hair salon beauty parlor",
        "nasi": "rice dish",
        "mee": "noodles",
        "ayam": "chicken",
        "ikan": "fish seafood",
        "daging": "beef meat",
        "sayur": "vegetables",
        "kuih": "traditional cakes pastries",
        "minuman": "beverages drinks",
    }

    def _translate_for_stability(self, text: str) -> str:
        """Translate Malay keywords to English for Stability AI"""
        text_lower = text.lower()
        for malay, english in self.MALAY_TO_ENGLISH.items():
            if malay in text_lower:
                text_lower = text_lower.replace(malay, english)
        return text_lower

    def _get_product_prompts(self, description: str, business_category: str) -> list:
        """Generate smart product image prompts based on business type"""
        desc_lower = description.lower()

        # Translate Malay to English for better detection
        desc_english = self._translate_for_stability(description)

        # WATCHES / JEWELRY
        if any(word in desc_lower for word in ["watch", "jam tangan", "timepiece", "jam"]):
            return [
                "Luxury silver wristwatch on white background, product photography, elegant timepiece, professional lighting",
                "Black sports watch with rubber strap, waterproof dive watch, product photography, studio lighting",
                "Rose gold women's watch with diamond bezel, luxury feminine timepiece, product photography, elegant display",
                "Chronograph watch with leather strap, men's luxury watch, detailed product photography, white background"
            ]

        # JEWELRY / ACCESSORIES
        elif any(word in desc_lower for word in ["jewelry", "necklace", "bracelet", "ring", "earing", "perhiasan"]):
            return [
                "Gold necklace on display, luxury jewelry, product photography, elegant presentation",
                "Silver bracelet on white background, premium jewelry, professional product photography",
                "Diamond ring on velvet cushion, luxury engagement ring, professional jewelry photography",
                "Pearl earrings on display, elegant jewelry, product photography, studio lighting"
            ]

        # CLOTHING / FASHION (already handled but adding here for completeness)
        elif business_category == "clothing":
            return [
                "Premium men's dress shirt on mannequin, business formal, product photography",
                "Casual men's polo shirt, modern style, product photography",
                "Traditional baju melayu, elegant Malaysian menswear, product photography",
                "Men's casual jacket, modern fashion, product photography"
            ]

        # FOOD / RESTAURANT (already handled but adding here for completeness)
        elif business_category == "food":
            return [
                "Malaysian nasi kandar with curry, food photography, professional lighting",
                "Crispy fried chicken ayam goreng, food photography, delicious presentation",
                "Grilled fish ikan bakar on banana leaf, food photography, authentic Malaysian",
                "Malaysian curry dishes assortment, food photography, colorful spread"
            ]

        # BEAUTY / SALON
        elif any(word in desc_lower for word in ["beauty", "salon", "kecantikan", "spa", "facial", "makeup"]):
            return [
                "Professional hair styling service, modern salon interior, beauty photography",
                "Facial treatment spa session, relaxing ambiance, professional beauty photography",
                "Makeup application service, cosmetics display, professional beauty photography",
                "Manicure pedicure service, nail salon, professional beauty photography"
            ]

        # GENERIC FALLBACK - use business type
        else:
            business_type = self.request.business_type if hasattr(self, 'request') else "product"
            return [
                f"Professional product photo, {business_type}, clean white background, studio lighting",
                f"Premium {business_type} showcase, commercial photography, professional presentation",
                f"Elegant {business_type} display, professional product photography, modern style",
                f"High-end {business_type} product, studio photography, luxury presentation"
            ]

    async def generate_smart_image_prompts(self, description: str) -> dict:
        """Use AI to generate appropriate image prompts for ANY business type"""

        # Check if this is a Malaysian food business - use specific prompts
        desc_lower = description.lower()
        if any(word in desc_lower for word in ['nasi', 'mee', 'ayam', 'ikan', 'restoran', 'restaurant', 'kedai makan', 'warung', 'mamak', 'kandar', 'lemak', 'goreng']):
            logger.info("🍽️ Detected Malaysian food business - using Malaysian food prompts")
            return self._get_malaysian_food_prompts(description)

        prompt = f"""You are an expert at creating image prompts for Stability AI.

BUSINESS DESCRIPTION:
{description}

TASK:
Analyze this business and generate 5 specific image prompts that match this EXACT business type.

IMPORTANT FOR MALAYSIAN FOOD BUSINESSES:
- If it's a Malaysian restaurant/food business, use specific Malaysian dish names
- Examples: "nasi kandar", "nasi lemak", "mee goreng", "char kway teow", "roti canai"
- Each prompt must describe the ACTUAL Malaysian dish, not generic food

RULES:
1. If it's a PHOTOGRAPHER business → generate prompts for cameras, wedding photos, portrait sessions
2. If it's a RESTAURANT/FOOD → generate prompts for SPECIFIC dishes mentioned in description
3. If it's a FASHION store → generate prompts for clothing items, boutique display
4. If it's a SALON → generate prompts for hairstyling, beauty treatments
5. If it's a WATCH/JEWELRY store → generate prompts for watches, jewelry products
6. If it's an AUTOMOTIVE business → generate prompts for cars, workshop, mechanics
7. NEVER generate food images for non-food businesses
8. NEVER generate random/generic images - they must match the EXACT business
9. All prompts must be in ENGLISH for Stability AI
10. Each prompt should be detailed (20-50 words)
11. Include "professional photography" or "food photography" in each prompt
12. For food businesses: Describe the SPECIFIC dishes, not just "food" or "restaurant interior"

OUTPUT FORMAT (JSON only, no explanation):
{{
    "hero": "detailed prompt for hero/banner image",
    "image1": "detailed prompt for first product/service image",
    "image2": "detailed prompt for second product/service image",
    "image3": "detailed prompt for third product/service image",
    "image4": "detailed prompt for fourth product/service image"
}}

Generate prompts now:"""

        try:
            # Use DeepSeek to analyze and generate prompts
            api_key = os.getenv("DEEPSEEK_API_KEY")

            if not api_key:
                logger.warning("🧠 No DEEPSEEK_API_KEY, using fallback prompts")
                return self._get_fallback_prompts(description)

            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    "https://api.deepseek.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": self.deepseek_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 1000,
                        "temperature": 0.3
                    }
                )

                if response.status_code == 200:
                    data = response.json()
                    content = data["choices"][0]["message"]["content"]

                    # Parse JSON from response - extract JSON from response
                    json_match = re.search(r'\{[\s\S]*\}', content)
                    if json_match:
                        prompts = json.loads(json_match.group())
                        logger.info(f"🧠 AI Generated prompts for: {description[:50]}")
                        logger.info(f"🧠 Hero: {prompts.get('hero', '')[:50]}...")
                        return prompts
                else:
                    logger.error(f"🧠 DeepSeek API failed: {response.status_code}")

        except Exception as e:
            logger.error(f"🧠 Smart prompt generation failed: {e}")

        # Fallback - use specific prompts based on business type
        return self._get_fallback_prompts(description)

    def _is_food_business(self, description: str) -> bool:
        """True if the description looks like a food / restaurant business.

        COMPARATIVE, not first-match. detect_business_type() scores every
        vertical's keywords against the description and returns the winner;
        this asks that question first and only accepts 'food'/'bakery'. If
        some OTHER vertical scored highest, a food word appearing in passing
        does not overrule it.

        That ordering is the whole fix. This used to be a bare any() over a
        40-term food list, evaluated BEFORE the scorer and short-circuiting
        it, so one incidental word anywhere in the description decided the
        vertical outright. A hair salon whose ambience copy said customers
        like to "duduk lama, minum kopi" matched 'kopi', was classified as a
        food business, then as the 'drinks' sub-type, and shipped with a hero
        image of iced beverages. The same single-word flip hit gyms
        ('smoothie', 'juice'), co-working spaces ('kopi'), and wedding
        photographers ('catering', 'kek kahwin').

        Word boundaries were never the problem — several rounds of fixes
        tightened them ('ikan' inside 'kecantikan', 'spa' inside 'spare
        parts') while leaving the first-match ordering that actually caused
        the misclassification.

        The keyword list below is kept as a LAST RESORT, reached only when
        the scorer finds no vertical signal at all ('general'). There a lone
        food word is the only evidence available, so it is allowed to decide.
        """
        btype = detect_business_type(description)
        if btype in ("food", "bakery"):
            return True
        if btype != "general":
            # Another vertical won on evidence. A passing food word cannot
            # overrule it — this is the branch the salon/gym/photographer
            # cases now take.
            return False
        if fresh_market_score(description):
            # 'general' because the shop names itself as a seller of raw
            # fish, meat or produce: "ikan" is its goods, not its menu.
            return False

        desc_lower = description.lower()
        return any(
            re.search(rf"\b{re.escape(word)}\b", desc_lower)
            for word in [
                'nasi', 'mee', 'ayam', 'ikan', 'restoran', 'restaurant',
                'kedai makan', 'warung', 'mamak', 'kandar', 'lemak', 'goreng',
                'makanan', 'cafe', 'kafe', 'seafood', 'udang', 'ketam', 'sotong',
                'food', 'masakan', 'catering', 'bakery', 'roti', 'kuih',
                # Bakery / cake / dessert / drinks — a cake shop IS a food
                # business, but a savoury-only keyword list classified it as
                # non-food and gave it retail product cards, while a savoury
                # keyword that happened to appear ("kuih") sent it down the
                # generic Malaysian-dish path (nasi-lemak hero, kuih menu).
                'kek', 'cake', 'cupcake', 'cupcakes', 'kek harijadi',
                'kek hari jadi', 'bakeri', 'brownies', 'brownie', 'cheesecake',
                'pastri', 'pastry', 'donut', 'donat', 'muffin', 'tart',
                'dessert', 'desserts', 'pencuci mulut', 'minuman', 'drinks',
                'beverage', 'beverages', 'juice', 'jus', 'smoothie', 'kopi',
            ]
        )

    # Bakery/dessert vs. drinks signals inside a food business. Whole-word
    # matched. Used to pick a food SUB-TYPE so a cake/pastry/dessert shop gets
    # cake-centric imagery (hero + item photography) instead of the generic
    # savoury "Malaysian dishes" spread, and a drinks stall gets beverages.
    #
    # Deliberately EXCLUDES "kuih": traditional Malay kuih is not a western
    # cake, so a "Kuih" menu item must keep its traditional-food image and a
    # kuih-only shop must not get a western-cake hero. A cake shop that also
    # sells kuih is still detected as bakery via its kek/cake terms, and its
    # lone kuih card then correctly shows real kuih.
    _BAKERY_SUBTYPE_KEYWORDS = (
        'kek', 'cake', 'cupcake', 'cupcakes', 'kek harijadi', 'kek hari jadi',
        'kek kahwin', 'wedding cake', 'birthday cake', 'bakery', 'bakeri',
        'brownies', 'brownie', 'cheesecake', 'pastri', 'pastry', 'croissant',
        'donut', 'donat', 'muffin', 'tart', 'pie', 'cookies', 'biskut',
        'macaron', 'macarons', 'fondant', 'buttercream',
    )
    _DRINKS_SUBTYPE_KEYWORDS = (
        'minuman', 'drinks', 'beverage', 'beverages', 'juice', 'jus',
        'smoothie', 'smoothies', 'bubble tea', 'boba', 'kopi', 'coffee',
        'teh', 'tea', 'milkshake', 'kombucha', 'soda', 'mocktail',
    )

    # Savoury / main-meal signals. Needed because the sub-type choice has the
    # same shape of bug as the vertical choice above: 'drinks' used to win on
    # a single hit as long as no bakery word was present, so a nasi kandar
    # shop that lists "teh tarik" among its drinks was given a beverage hero
    # instead of a spread of dishes. Weighing savoury evidence against the
    # other two makes the sub-type reflect what the shop actually sells.
    _SAVOURY_SUBTYPE_KEYWORDS = (
        'nasi', 'mee', 'mi', 'bihun', 'kuey teow', 'kway teow', 'laksa',
        'ayam', 'chicken', 'ikan', 'fish', 'daging', 'beef', 'kambing',
        'udang', 'ketam', 'sotong', 'seafood', 'telur', 'sayur',
        'kandar', 'lemak', 'goreng', 'bakar', 'rendang', 'kari', 'curry',
        'sambal', 'satay', 'sate', 'masakan', 'lauk', 'hidangan',
        'restoran', 'restaurant', 'warung', 'mamak', 'kedai makan',
        'catering', 'set meal', 'bento', 'burger', 'pizza', 'roti canai',
    )

    def _food_subtype(self, description: str) -> str:
        """Sub-type of a food business: 'bakery' | 'drinks' | 'general'.

        Lets the food image path understand WHAT KIND of food business this is
        so a cake/pastry/dessert shop gets cake imagery and a drinks stall gets
        beverages, instead of every food business defaulting to the same
        savoury Malaysian-dish hero and dish-based fallback menu.

        Bakery wins ties over drinks (a "kek & kopi" shop is a cake shop that
        also sells coffee). Returns 'general' when neither signal is present.
        """
        low = (description or "").lower()
        bakery_hits = sum(1 for k in self._BAKERY_SUBTYPE_KEYWORDS if self._has_word(low, k))
        drinks_hits = sum(1 for k in self._DRINKS_SUBTYPE_KEYWORDS if self._has_word(low, k))
        savoury_hits = sum(1 for k in self._SAVOURY_SUBTYPE_KEYWORDS if self._has_word(low, k))
        # Savoury outweighing the others means a main-meal shop that merely
        # lists drinks or a dessert on the side — the 'general' spread.
        if savoury_hits > bakery_hits and savoury_hits > drinks_hits:
            return "general"
        if bakery_hits and bakery_hits >= drinks_hits:
            return "bakery"
        if drinks_hits:
            return "drinks"
        return "general"

    # Connectors/marketing words that end a "jual X ..." product phrase —
    # they never belong inside the product name itself.
    _PRODUCT_PHRASE_STOPWORDS = frozenset({
        "dengan", "with", "yang", "untuk", "for", "di", "in", "at",
        "dan", "and", "atau", "or", "serta",
        "macam", "macam2", "macam-macam", "pelbagai", "berbagai", "banyak",
        "online", "murah", "sedap", "terbaik", "fresh", "panas", "viral",
        "makan", "makanan", "minuman", "food",
        # Colloquial BM connectors ("jual goreng pisang ade macam2 toping
        # nama banana bro") — never part of the product name itself.
        "ada", "ade", "nama", "name", "called", "je", "jer", "saja", "sahaja",
    })

    # Sweet topping qualifiers for single-product stalls whose description
    # signals variants ("goreng pisang dengan macam-macam topping"). Only the
    # deterministic fallback uses these, and only behind that signal, so the
    # names stay plausible.
    _FALLBACK_TOPPING_VARIANTS = ["Coklat", "Keju", "Ais Krim", "Kacang", "Madu"]

    def _extract_product_phrase(self, description: str, business_name: str = "") -> str:
        """Best-effort 'what this shop sells' phrase — deterministic, no AI.

        Looks for 'jual/menjual/selling X' first, then 'kedai/gerai/stall X'.
        The captured phrase is cut at the first stopword/connector and capped
        at 3 words so marketing tails ("dengan macam-macam topping") never
        leak into the product name. Returns '' when unsure.

        BUSINESS-NAME GUARD: the shop-type regex ('warung X', 'kedai X') sits
        one word away from the business name in the single most common Malay
        phrasing — "Warung Kak Ropiah" captured "kak ropiah a0" and shipped a
        live site whose entire menu was that string plus Set/Combo/Istimewa.
        Any capture overlapping the business name is therefore rejected: an
        empty phrase (→ honest placeholder) always beats a confident wrong one.
        """
        desc = re.sub(r"\s+", " ", (description or "").lower())
        m = re.search(r"\b(?:menjual|jual|selling|sells?|serving)\s+([a-z][a-z0-9\- ]{2,60})", desc)
        if not m:
            m = re.search(r"\b(?:kedai|gerai|stall|warung)\s+([a-z][a-z0-9\- ]{2,60})", desc)
        if not m:
            return ""
        words = []
        for w in m.group(1).split():
            w = w.strip(".,;:!?()[]\"'")
            # A bare token like "a0"/"b12" is a section label from the source
            # brief, never a product name.
            if not w or w in self._PRODUCT_PHRASE_STOPWORDS or re.fullmatch(r"[a-z]\d+", w):
                break
            words.append(w)
            if len(words) >= 3:
                break
        phrase = " ".join(words)
        if not phrase:
            return ""

        biz_tokens = {
            t for t in re.findall(r"[a-z0-9]+", (business_name or "").lower())
            if t not in self._BUSINESS_NAME_TYPE_WORDS
        }
        if biz_tokens:
            phrase_tokens = set(re.findall(r"[a-z0-9]+", phrase))
            overlap = phrase_tokens & biz_tokens
            # A shop genuinely named after its dish ("Nasi Lemak Ali") is a
            # legitimate overlap — allowed only when every overlapping token
            # is real dish vocabulary. "kak"/"ropiah" are not.
            if overlap and not overlap <= self._KNOWN_DISH_TOKENS:
                logger.info(
                    f"🚫 Rejected product phrase '{phrase}' — overlaps the "
                    f"business name '{business_name}' (would fabricate items)"
                )
                return ""
        return phrase

    def _fallback_item_names(self, description: str, n: int, business_name: str = "") -> list:
        """Deterministic item-name fallback for when AI extraction fails.

        Returns AT MOST n names and MAY RETURN AN EMPTY LIST. Callers must
        handle fewer names by rendering fewer cards (and, with none, an honest
        "menu coming soon" placeholder).

        Only two sources are permitted, both grounded in the merchant's own
        words:
          1. Real dishes named in the description.
          2. Topping/flavour variants of the shop's OWN product, and only when
             the description explicitly signals variants ("macam-macam
             topping", "pelbagai perisa") — the merchant said those exist.

        Deliberately REMOVED (each shipped fabricated items to live sites):
          - "Set X / X Combo / X Istimewa" permutation of the product phrase.
            Combined with a product phrase captured from the business name it
            produced the "Kak Ropiah A0 / Set Kak Ropiah A0 / ... Combo /
            ... Istimewa" menu on a real merchant's published site.
          - The generic Malaysian dish list (Nasi Lemak, Roti Canai, ...) used
            when nothing was known. Blanking the gallery is the correct
            outcome there; inventing a menu for a business we know nothing
            about is not.
          - "Menu 1 / Menu 2" padding to force a fixed count.
        """
        found = [d for d in self._extract_menu_items(description)
                 if d and d != "hero image"]

        # The shop's own product: the first dish found in the description, or
        # the "jual X" phrase when no known dish matched. The phrase extractor
        # rejects anything overlapping the business name.
        product = found[0] if found else self._extract_product_phrase(
            description, business_name=business_name
        )
        on_product = []
        if product:
            base = str(product).strip().title()
            desc_lower = (description or "").lower()
            # Variants only when the merchant SAID there are toppings or
            # flavours, and only for a product that takes them. "Pilih tahap
            # kepedasan" and "Rasa Makin Padu" used to trip the old trigger
            # and publish "Ayam Goreng Coklat" / "Ayam Goreng Keju" on a
            # fried-chicken restaurant.
            _takes_toppings = bool(re.search(
                r"\b(pisang|kuih|waffle|wafel|crepe|pancake|roti|aiskrim|ais krim|ice cream|donut|cekodok|"
                r"apam|kek|cake|dessert|pencuci mulut|bubble tea|boba|cendol|abc)\b", base.lower()
            ))
            if base and _takes_toppings and re.search(
                r"\b(topping|toping|perisa|flavou?rs?)\b", desc_lower
            ):
                on_product = [base] + [f"{base} {v}" for v in self._FALLBACK_TOPPING_VARIANTS]
            elif base:
                # The product itself is real; its "Set/Combo" variants are not.
                on_product = [base]

        names = []
        for src_list in (found, on_product):
            for name in src_list:
                title = str(name).strip().title()
                if title and title not in names:
                    names.append(title)
                if len(names) >= n:
                    break
            if len(names) >= n:
                break
        if not names:
            logger.info(
                "🍽️ No grounded item names available — returning none "
                "(placeholder menu section will render instead of invented items)"
            )
        return names[:n]

    # Possessive / promo filler tokens that leak into extracted item names but
    # don't change the dish/product identity. Stripped whole-word before dedup
    # so "Nasi Kandar Saya" / "Saya Nasi Kandar" collapse onto "Nasi Kandar"
    # ("saya" = Malay "my"). Conservative set — only words that are never a
    # dish identity on their own.
    _NAME_FILLER_TOKENS = frozenset({
        "saya", "kami", "kita", "anda", "aku",
        "my", "our", "your", "the",
        "special", "istimewa", "original", "asli", "premium", "signature",
    })
    # Floor for how many gallery cards we render. If semantic dedup leaves fewer
    # than this, we top up to the floor with DISTINCT generics; if it leaves more
    # (>= floor) we keep all the real items up to n. Never pad with near-dupes.
    _MIN_GALLERY_ITEMS = 3

    @staticmethod
    def _strip_name_punct(token: str) -> str:
        return token.strip(".,;:!?\"'()[]")

    def _clean_item_name(self, name: str, business_name: str = "") -> Tuple[str, frozenset]:
        """Strip business-name + possessive/promo noise from one item name.

        Returns (display_name, key_tokens):
          - display_name keeps the original casing of the surviving tokens.
          - key_tokens is a frozenset of the significant lowercased tokens, used
            for semantic dedup.
        The business name is removed only as a CONTIGUOUS prefix/suffix phrase
        (never token-by-token) so a business literally named after its dish
        (e.g. "Nasi Kandar Saya") can't nuke the dish words. If cleaning would
        empty the name, the original is kept.
        """
        raw = (name or "").strip()
        if not raw:
            return "", frozenset()
        tokens = raw.split()
        low = [self._strip_name_punct(t.lower()) for t in tokens]

        # Business-name phrase strip at prefix/suffix only (whole sequence).
        btoks = [self._strip_name_punct(t) for t in (business_name or "").lower().split()]
        btoks = [t for t in btoks if t]
        if btoks and len(low) > len(btoks):
            if low[:len(btoks)] == btoks:
                tokens, low = tokens[len(btoks):], low[len(btoks):]
            elif low[-len(btoks):] == btoks:
                tokens, low = tokens[:-len(btoks)], low[:-len(btoks)]

        # Filler strip (whole-word), but never strip ALL tokens away.
        kept = [(t, lw) for t, lw in zip(tokens, low) if lw and lw not in self._NAME_FILLER_TOKENS]
        if not kept:
            kept = [(t, self._strip_name_punct(t.lower())) for t in raw.split()]

        display = " ".join(t for t, _ in kept).strip()
        key = frozenset(lw for _, lw in kept if lw)
        if not key:
            return raw, frozenset({raw.lower()})
        return display, key

    @staticmethod
    def _keys_similar(k1: frozenset, k2: frozenset) -> bool:
        """Two item-name token sets are 'the same item' if equal, one is a
        subset of the other (e.g. "nasi kandar" ⊂ "nasi kandar penang"), or
        they're a near-typo match (SequenceMatcher ≥ 0.85)."""
        if not k1 or not k2:
            return k1 == k2
        if k1 == k2 or k1 <= k2 or k2 <= k1:
            return True
        return SequenceMatcher(None, " ".join(sorted(k1)), " ".join(sorted(k2))).ratio() >= 0.85

    def _dedupe_item_names(self, names: list, business_name: str = "") -> list:
        """Clean + semantically de-duplicate extracted item names.

        Strips business-name/possessive noise from each name, then collapses
        names that refer to the same item (subset or near-match), keeping the
        cleanest representative (fewest tokens, then shortest). Returns the
        unique display names in first-seen order. Does NOT pad — the caller
        decides how to fill up to the floor.
        """
        groups: list = []  # each: [key_tokens, display_name]
        for nm in names:
            display, key = self._clean_item_name(nm, business_name)
            if not display:
                continue
            hit = None
            for g in groups:
                if self._keys_similar(key, g[0]):
                    hit = g
                    break
            if hit is None:
                groups.append([key, display])
            elif (len(key) < len(hit[0])) or (len(key) == len(hit[0]) and len(display) < len(hit[1])):
                # Prefer the cleaner representative of the group.
                hit[0], hit[1] = key, display
        return [display for _, display in groups]

    def _finalize_item_names(
        self, unique: list, fallback_names: list, business_name: str, n: int
    ) -> list:
        """Cap the unique real items at n, then top up to the floor (3) from
        fallback_names, DISTINCT only. Floor, not ceiling: if unique already
        has >= floor items we keep them all (up to n) and add nothing.

        fallback_names is itself grounded (see _fallback_item_names) and may
        be empty, so this can legitimately return fewer than the floor — or
        nothing at all. Never pads with invented names."""
        floor = min(self._MIN_GALLERY_ITEMS, n)
        out = list(unique[:n])
        keys = [self._clean_item_name(x, business_name)[1] for x in out]
        if len(out) < floor:
            for extra in fallback_names:
                ed, ek = self._clean_item_name(extra, business_name)
                if not ed or any(self._keys_similar(ek, k) for k in keys):
                    continue
                out.append(ed)
                keys.append(ek)
                if len(out) >= floor:
                    break
        return out

    async def extract_menu_item_names(self, description: str, n: int = 4, business_name: str = "") -> list:
        """Extract UP TO n concise menu/dish names from the description.

        One DeepSeek call. Degrades gracefully on missing key, API failure
        (e.g. 402 Insufficient Balance), timeout, parse error, or bad count ->
        falls back to _fallback_item_names() and never raises.

        May return FEWER than n names, or none at all, when nothing grounded
        in the merchant's own words is available. Callers render fewer cards
        (and a placeholder section when empty) rather than invented items.
        """
        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            logger.warning("🍽️ No DEEPSEEK_API_KEY - using fallback item names")
            return self._fallback_item_names(description, n, business_name)

        biz_line = f"\nBUSINESS NAME (never include this, or any part of it, in an item name): {business_name}\n" if business_name else ""
        prompt = f"""From the business description below, list EXACTLY {n} menu/dish item names.

BUSINESS DESCRIPTION:
{description}
{biz_line}
STRICT RULES:
1. Output ONLY real, orderable menu items (specific dishes/drinks/products).
2. Each name must be concise - 1 to 4 words, the dish name itself.
3. DO NOT include ambience/interior/atmosphere entries (e.g. "Suasana Kedai",
   "Restaurant Interior", "Shop Ambience", "Dining Area"). Items only.
4. DO NOT append the business name, branch, address, city, location, or
   possessives like "saya"/"kami" to any name (e.g. NOT "Ikan Bakar Damansara",
   NOT "Nasi Kandar Saya" - just "Ikan Bakar", "Nasi Kandar").
5. Use the language of the description (Bahasa Malaysia or English).
6. If the description names specific dishes, use those exact dishes.
7. STAY ON-PRODUCT: every item MUST be something this specific business
   plausibly sells based on its description. If the description centres on
   ONE product (e.g. "kedai jual goreng pisang dengan macam-macam topping"),
   output that product and ONLY the variants the description itself names
   — NEVER unrelated dishes like "Nasi Lemak" or "Roti Canai", and NEVER
   toppings, flavours or versions the description does not mention.
8. Every name must be GROUNDED: each word of it (other than "set", "nasi",
   "goreng", sizes) must appear in the description. If fewer than {n} grounded
   items exist, output fewer.

OUTPUT FORMAT - a JSON array of exactly {n} strings, nothing else:
["Name 1", "Name 2", "Name 3", "Name 4"]"""

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    "https://api.deepseek.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.deepseek_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 300,
                        "temperature": 0.2,
                    },
                )
            if response.status_code != 200:
                logger.error(f"🍽️ Item-name extraction failed: {response.status_code} - using fallback")
                return self._fallback_item_names(description, n, business_name)

            content = response.json()["choices"][0]["message"]["content"]
            match = re.search(r'\[[\s\S]*\]', content)
            if not match:
                logger.error("🍽️ Item-name extraction returned no JSON array - using fallback")
                return self._fallback_item_names(description, n, business_name)

            raw = json.loads(match.group())
            banned = ["suasana", "interior", "ambience", "ambiance",
                      "dining area", "exterior", "storefront", "atmosphere"]
            names = []
            for item in raw:
                name = str(item).strip()
                low = name.lower()
                if not name or any(b in low for b in banned):
                    continue  # requirement: forbid ambience/interior cards
                names.append(name)

            # Strip business-name/possessive/location noise and collapse
            # semantically-similar names (the "Nasi Kandar / Saya Nasi Kandar /
            # Nasi Kandar Penang" → one dish fix). Then floor-to-3 top-up with
            # DISTINCT generics — never pad with near-dupes that collapse to the
            # same image.
            names = self._grounded_item_names(names, description)
            unique = self._dedupe_item_names(names, business_name)
            result = self._finalize_item_names(
                unique, self._fallback_item_names(description, n, business_name), business_name, n
            )
            return result if result else self._fallback_item_names(description, n, business_name)
        except Exception as e:
            logger.error(f"🍽️ Item-name extraction error: {e} - using fallback")
            return self._fallback_item_names(description, n, business_name)

    _GROUNDING_FREE_WORDS = frozenset({
        "set", "nasi", "goreng", "ayam", "ikan", "daging", "mee", "roti", "kuih", "air", "teh", "kopi",
        "ais", "ice", "panas", "sejuk", "biasa", "special", "istimewa", "dengan", "and", "with", "the",
        "regular", "large", "small", "besar", "kecil", "cup", "pcs", "pax",
    })

    def _grounded_item_names(self, names: list, description: str) -> list:
        """Keep only names the merchant's own words support: every
        distinctive word of the name appears in the description. The model
        is told the same rule; this is the floor when it ignores it."""
        desc_lower = re.sub(r"[^\w\s]", " ", (description or "").lower())
        desc_tokens = set(desc_lower.split())
        kept = []
        for name in names:
            tokens = [t for t in re.sub(r"[^\w\s]", " ", str(name).lower()).split() if len(t) >= 3]
            distinctive = [t for t in tokens if t not in self._GROUNDING_FREE_WORDS and not t.isdigit()]
            if distinctive and not all(t in desc_tokens or any(t.startswith(d[:5]) and len(d) >= 5 for d in desc_tokens if d.startswith(t[:4])) for t in distinctive):
                logger.info(f"🍽️ Dropping ungrounded item name {name!r} (not in the merchant's description)")
                continue
            kept.append(name)
        return kept

    def _fallback_category_names(self, description: str, n: int) -> list:
        """Deterministic product-category fallback for the NON-food path.

        Non-food sibling of _fallback_item_names. Never raises; always returns
        exactly n non-empty, de-duplicated, banned-word-free category names so a
        DeepSeek outage (e.g. 402 Insufficient Balance) can never blank the
        gallery. Generic Malay retail categories that read sensibly for any
        shop/service business.
        """
        generic = ["Produk Pilihan", "Koleksi Terbaru", "Tawaran Istimewa",
                   "Barangan Popular", "Jualan Hangat", "Pilihan Utama"]
        names = []
        for name in generic:
            if name not in names:
                names.append(name)
            if len(names) >= n:
                break
        i = 1
        while len(names) < n:
            names.append(f"Produk {i}")
            i += 1
        return names[:n]

    async def extract_product_category_names(self, description: str, n: int = 4, business_name: str = "") -> list:
        """Extract EXACTLY n concise product/category names for NON-food shops.

        Non-food sibling of extract_menu_item_names. One DeepSeek call. Degrades
        gracefully on missing key, API failure (e.g. 402 Insufficient Balance),
        timeout, parse error, or bad count -> falls back to
        _fallback_category_names() and never raises. Applies the same
        banned-word filter as the food path so ambience/interior/storefront
        shots never become product cards.
        """
        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            logger.warning("🛍️ No DEEPSEEK_API_KEY - using fallback category names")
            return self._fallback_category_names(description, n)

        biz_line = f"\nBUSINESS NAME (never include this, or any part of it, in a product name): {business_name}\n" if business_name else ""
        prompt = f"""From the business description below, list EXACTLY {n} concise product/category names sold by this business.

BUSINESS DESCRIPTION:
{description}
{biz_line}
STRICT RULES:
1. Output ONLY real product types/categories this business sells (e.g. for a toy shop: "Mainan Edukatif", "Blok Binaan", "Mainan Lembut", "Permainan Papan").
2. Each name must be concise - 1 to 4 words, the product/category itself.
3. DO NOT include ambience/interior/atmosphere/storefront entries (e.g. "Suasana Kedai", "Shop Interior", "Storefront", "Dining Area"). Products only.
4. DO NOT append the business name, branch, address, city, location, or possessives like "saya"/"kami" to any name.
5. Use the language of the description (Bahasa Malaysia or English).
6. If the description names specific products, use those exact products.

OUTPUT FORMAT - a JSON array of exactly {n} strings, nothing else:
["Name 1", "Name 2", "Name 3", "Name 4"]"""

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    "https://api.deepseek.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.deepseek_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 300,
                        "temperature": 0.2,
                    },
                )
            if response.status_code != 200:
                logger.error(f"🛍️ Category-name extraction failed: {response.status_code} - using fallback")
                return self._fallback_category_names(description, n)

            content = response.json()["choices"][0]["message"]["content"]
            match = re.search(r'\[[\s\S]*\]', content)
            if not match:
                logger.error("🛍️ Category-name extraction returned no JSON array - using fallback")
                return self._fallback_category_names(description, n)

            raw = json.loads(match.group())
            banned = ["suasana", "interior", "ambience", "ambiance",
                      "dining area", "exterior", "storefront", "atmosphere"]
            names = []
            for item in raw:
                name = str(item).strip()
                low = name.lower()
                if not name or any(b in low for b in banned):
                    continue  # requirement: forbid ambience/interior cards
                names.append(name)

            # Same strip + semantic-dedup + floor-to-3 top-up as the food path.
            unique = self._dedupe_item_names(names, business_name)
            result = self._finalize_item_names(
                unique, self._fallback_category_names(description, n), business_name, n
            )
            return result if result else self._fallback_category_names(description, n)
        except Exception as e:
            logger.error(f"🛍️ Category-name extraction error: {e} - using fallback")
            return self._fallback_category_names(description, n)

    # Service-language gallery-card fallbacks per detected business type.
    # Used when DeepSeek extraction is unavailable — these must read as the
    # SERVICES the business performs, never retail product language
    # ("Produk Pilihan"/"Barangan Popular" on a hair salon was the bug).
    _SERVICE_NAME_FALLBACKS = {
        "salon": ["Potong Rambut", "Pewarnaan Rambut", "Rawatan Rambut",
                  "Penggayaan Rambut", "Rawatan Muka", "Solekan"],
        "services": ["Perkhidmatan Utama", "Pakej Premium", "Tempahan Khas",
                     "Servis Ekspres", "Pakej Korporat", "Khidmat Nasihat"],
    }

    def _fallback_service_names(self, description: str, n: int) -> list:
        """Deterministic service-name fallback for the SERVICES/CREATIVE path.

        Sibling of _fallback_item_names/_fallback_category_names. Never
        raises; always returns exactly n non-empty, de-duplicated names in
        service language appropriate to the detected business type (salon
        gets hairstyling/beauty services, everything else gets generic
        service packages) so a DeepSeek outage can never blank the gallery
        NOR fill a salon with retail product cards.
        """
        btype = detect_business_type(description)
        generic = self._SERVICE_NAME_FALLBACKS.get(
            btype, self._SERVICE_NAME_FALLBACKS["services"]
        )
        names = []
        for name in generic:
            if name not in names:
                names.append(name)
            if len(names) >= n:
                break
        i = 1
        while len(names) < n:
            names.append(f"Servis {i}")
            i += 1
        return names[:n]

    async def extract_service_names(self, description: str, n: int = 4, business_name: str = "") -> list:
        """Extract EXACTLY n concise service names for SERVICE businesses
        (salon/barber/beauty, repairs, cleaning, tuition, creative work...).

        Services sibling of extract_menu_item_names /
        extract_product_category_names. One DeepSeek call. Degrades
        gracefully on missing key, API failure, timeout, parse error, or bad
        count -> falls back to _fallback_service_names() and never raises.
        Applies the same banned-word filter so ambience/interior/storefront
        shots never become service cards.
        """
        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            logger.warning("💇 No DEEPSEEK_API_KEY - using fallback service names")
            return self._fallback_service_names(description, n)

        biz_line = f"\nBUSINESS NAME (never include this, or any part of it, in a service name): {business_name}\n" if business_name else ""
        prompt = f"""From the business description below, list EXACTLY {n} concise service names offered by this business.

BUSINESS DESCRIPTION:
{description}
{biz_line}
STRICT RULES:
1. Output ONLY real services this business performs for customers (e.g. for a hair salon: "Potong Rambut", "Pewarnaan Rambut", "Rawatan Keratin", "Gaya Pengantin").
2. Each name must be concise - 1 to 4 words, the service itself.
3. DO NOT invent retail product names ("Produk Pilihan", "Koleksi Terbaru") - these are SERVICES performed, not goods sold.
4. DO NOT include ambience/interior/atmosphere/storefront entries (e.g. "Suasana Kedai", "Shop Interior", "Storefront"). Services only.
5. DO NOT append the business name, branch, address, city, location, or possessives like "saya"/"kami" to any name.
6. Use the language of the description (Bahasa Malaysia or English).
7. If the description names specific services, use those exact services.

OUTPUT FORMAT - a JSON array of exactly {n} strings, nothing else:
["Name 1", "Name 2", "Name 3", "Name 4"]"""

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    "https://api.deepseek.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.deepseek_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 300,
                        "temperature": 0.2,
                    },
                )
            if response.status_code != 200:
                logger.error(f"💇 Service-name extraction failed: {response.status_code} - using fallback")
                return self._fallback_service_names(description, n)

            content = response.json()["choices"][0]["message"]["content"]
            match = re.search(r'\[[\s\S]*\]', content)
            if not match:
                logger.error("💇 Service-name extraction returned no JSON array - using fallback")
                return self._fallback_service_names(description, n)

            raw = json.loads(match.group())
            banned = ["suasana", "interior", "ambience", "ambiance",
                      "dining area", "exterior", "storefront", "atmosphere"]
            names = []
            for item in raw:
                name = str(item).strip()
                low = name.lower()
                if not name or any(b in low for b in banned):
                    continue  # requirement: forbid ambience/interior cards
                names.append(name)

            # Same strip + semantic-dedup + floor-to-3 top-up as the food path.
            unique = self._dedupe_item_names(names, business_name)
            result = self._finalize_item_names(
                unique, self._fallback_service_names(description, n), business_name, n
            )
            return result if result else self._fallback_service_names(description, n)
        except Exception as e:
            logger.error(f"💇 Service-name extraction error: {e} - using fallback")
            return self._fallback_service_names(description, n)

    def _get_malaysian_food_prompts(self, description: str) -> dict:
        """Generate Malaysian food-specific prompts using MALAYSIAN_FOOD_PROMPTS database"""
        desc_lower = description.lower()

        # Find specific Malaysian dishes mentioned in description
        dishes_found = []
        for dish_name, prompt in self.MALAYSIAN_FOOD_PROMPTS.items():
            if dish_name in desc_lower:
                dishes_found.append((dish_name, prompt))

        # Use whatever specific dishes were found, then pad remaining slots with
        # sensible defaults. (Previously this required >=4 EXACT matches or it
        # dumped ALL slots to generic nasi kandar/lemak/mee goreng/roti canai -
        # which is why e.g. a seafood menu got unrelated images.)
        default_prompts = [
            self.MALAYSIAN_FOOD_PROMPTS["nasi kandar"],
            self.MALAYSIAN_FOOD_PROMPTS["nasi lemak"],
            self.MALAYSIAN_FOOD_PROMPTS["mee goreng"],
            self.MALAYSIAN_FOOD_PROMPTS["roti canai"],
        ]
        chosen = [p for _, p in dishes_found]
        for d in default_prompts:
            if len(chosen) >= 4:
                break
            if d not in chosen:
                chosen.append(d)
        chosen = (chosen + default_prompts)[:4]
        logger.info(f"🍽️ Food prompts: {len(dishes_found)} specific dish(es) matched, padded to 4")
        return {
            "hero": "Malaysian restaurant interior, food stall with hanging menu, authentic atmosphere, people eating, warm lighting, food photography",
            "image1": chosen[0] + ", professional food photography, high quality, appetizing",
            "image2": chosen[1] + ", professional food photography, high quality, delicious",
            "image3": chosen[2] + ", professional food photography, high quality, authentic",
            "image4": chosen[3] + ", professional food photography, high quality, traditional",
        }

    def _get_fallback_prompts(self, description: str) -> dict:
        """Generate fallback prompts when AI fails"""
        desc_lower = description.lower()

        # Check if it's a Malaysian food business
        if any(word in desc_lower for word in ['nasi', 'mee', 'ayam', 'ikan', 'restoran', 'restaurant', 'kedai makan', 'warung', 'mamak']):
            return self._get_malaysian_food_prompts(description)

        # Check for other business types
        if any(word in desc_lower for word in ['salon', 'rambut', 'hair', 'beauty', 'kecantikan']):
            return {
                "hero": "Modern hair salon interior, styling chairs, mirrors, professional lighting, commercial photography",
                "image1": "Professional haircut service, stylist cutting hair, modern salon, beauty photography",
                "image2": "Hair coloring treatment, professional hair color application, salon interior, beauty photography",
                "image3": "Hair treatment service, professional hair spa, relaxing atmosphere, beauty photography",
                "image4": "Hair styling service, blow dry, professional salon, beauty photography"
            }

        if any(word in desc_lower for word in ['baju', 'pakaian', 'fashion', 'clothing', 'boutique', 'tudung']):
            return {
                "hero": "Modern fashion boutique interior, clothing displays, elegant atmosphere, commercial photography",
                "image1": "Traditional baju kurung display, elegant Malaysian clothing, product photography, boutique setting",
                "image2": "Hijab and tudung collection, colorful scarves, product photography, elegant display",
                "image3": "Fashion accessories display, jewelry and brooches, product photography, luxury presentation",
                "image4": "Clothing boutique interior, modern retail space, professional photography"
            }

        # Generic business fallback
        desc_short = description[:50]
        return {
            "hero": f"Professional business establishment for {desc_short}, modern interior, welcoming atmosphere, commercial photography",
            "image1": f"Professional service showcase for {desc_short}, high quality, commercial photography",
            "image2": f"Business products and services, {desc_short}, professional setting, product photography",
            "image3": f"Customer experience at business, {desc_short}, professional photography",
            "image4": f"Quality service delivery, {desc_short}, commercial photography"
        }

    async def _improve_with_qwen(self, html: str, description: str) -> str:
        """Use Qwen to improve content while preserving design elements"""
        prompt = (
            "Improve the copywriting in this HTML for a Malaysian business.\n"
            "STRICT RULES:\n"
            "- Do NOT add new facts (no invented addresses, phone numbers, awards, years, prices, or claims).\n"
            "- Do NOT change any links (especially WhatsApp wa.me links).\n"
            "- Keep all image URLs unchanged.\n"
            "- Keep the language consistent with the existing page (if it's Bahasa Malaysia, keep it fully Bahasa Malaysia; do NOT introduce English headings).\n"
            "- Only improve wording/clarity while preserving meaning.\n"
            "- Do NOT remove or modify any <script> tags (especially tailwind.config).\n"
            "- Do NOT remove or modify any data-aos attributes.\n"
            "- Do NOT remove or modify any <link> tags in <head> (Google Fonts, AOS CSS, Font Awesome).\n"
            "- Do NOT change any CSS classes, Tailwind utility classes, or inline styles.\n"
            "- Do NOT change any CSS custom properties (--bg-color, --surface-color, etc.).\n"
            "- ONLY improve the visible TEXT content (headings, paragraphs, descriptions, button labels).\n\n"
            f"{html}"
        )
        try:
            improved = await self._call_qwen(prompt, temperature=0.7)
            if improved:
                return improved
            logger.warning("🟡 Qwen copywriting returned None — falling back to original HTML")
            return html
        except Exception as e:
            logger.warning(f"🟡 Qwen copywriting failed ({e}) — falling back to original HTML")
            return html

    async def _improve_css_with_qwen(self, html: str, description: str) -> str:
        """Use Qwen to refine ONLY the CSS/visual styling of a finished page.

        Sibling to _improve_with_qwen, but with the inverse invariant: the copy
        pass freezes styling and edits text; this pass freezes text/structure
        and edits styling. Qwen sees the real, finished selectors so it can make
        targeted visual improvements (spacing rhythm, type scale, colour
        restraint, shadow depth, hierarchy) rather than a from-scratch CSS split.

        Returns the SAME object on any internal None/error so the caller's
        identity check (`refined is original`) reads as "skipped". The caller is
        responsible for the truncation/length/structure gates before publishing.
        """
        prompt = (
            "Improve ONLY the visual styling of this finished HTML page for a Malaysian business.\n"
            "You MAY edit: CSS inside <style>, inline style=\"\" values, Tailwind utility class\n"
            "lists, the tailwind.config <script>, and CSS custom properties (--bg-color, etc.).\n"
            "Improve: spacing/whitespace rhythm, type scale, colour restraint, shadow depth,\n"
            "visual hierarchy, and alignment. Aim for a calmer, more professional look.\n\n"
            "STRICT RULES — return the SAME page, identical except styling:\n"
            "- Do NOT add, remove, reorder, or rename any HTML element, class NAME, or id.\n"
            "- Do NOT change any visible TEXT, heading, label, or any attribute other than class/style.\n"
            "- Do NOT modify, remove, or reorder any <script> logic (especially tailwind.config and any JS).\n"
            "- Do NOT change any data-aos attributes.\n"
            "- Do NOT remove or modify any <link> tags in <head> (Google Fonts, AOS CSS, Font Awesome).\n"
            "- Do NOT change any src or href value (image URLs, WhatsApp wa.me links) — keep them byte-identical.\n"
            "- Do NOT drop any section. Output the COMPLETE page from <!DOCTYPE html> to </html>.\n"
            "- Editing which Tailwind utilities apply is allowed, but every author-defined class name\n"
            "  that a <style> rule or the JS references MUST still be present on its element.\n"
            "Output ONLY HTML.\n\n"
            f"{html}"
        )
        try:
            improved = await self._call_qwen(
                prompt,
                temperature=0.4,
                max_tokens=self.QWEN_HTML_MAX_TOKENS,
            )
            if improved:
                return improved
            logger.warning("🎨 Qwen CSS refine returned None — falling back to original HTML")
            return html
        except Exception as e:
            logger.warning(f"🎨 Qwen CSS refine failed ({e}) — falling back to original HTML")
            return html

    @staticmethod
    def _hooked_selectors(html: str) -> frozenset:
        """Class names that a <style> rule or the page JS *references*.

        These are the names whose disappearance from the markup causes the
        "unstyled section" failure mode. We collect references from:
          - class selectors used in any <style> block (.foo, .foo:hover, .a.b)
          - names referenced by JS via querySelector(All) / classList /
            getElementsByClassName.
        Note this reads what the CSS/JS *asks for*, not what the markup carries
        — the caller intersects this with the classes actually applied on
        elements so that stripping a class off an element is detectable.
        Conservative by construction: anything we cannot confidently parse is
        simply not added (so it cannot trigger a false "structure changed").
        """
        names: set = set()

        # Class selectors inside <style> blocks. We deliberately ignore the
        # cascade/combinators and just harvest every `.name` token.
        for style_block in re.findall(r"<style[^>]*>(.*?)</style>", html, re.S | re.I):
            for m in re.findall(r"\.(-?[_a-zA-Z][_a-zA-Z0-9-]*)", style_block):
                names.add(m)

        # JS hooks. Scan all <script> blocks for the common DOM lookups.
        for script_block in re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I):
            # querySelector('.x' or '#x') / querySelectorAll(...)
            for q in re.findall(r"""querySelector(?:All)?\(\s*['"]([^'"]+)['"]""", script_block):
                for m in re.findall(r"\.(-?[_a-zA-Z][_a-zA-Z0-9-]*)", q):
                    names.add(m)
            # classList.add/remove/toggle/contains('x'), getElementsByClassName('x')
            for m in re.findall(
                r"""(?:classList\.(?:add|remove|toggle|contains|replace)|getElementsByClassName)\(\s*['"]([^'"]+)['"]""",
                script_block,
            ):
                for token in m.split():
                    names.add(token)

        return frozenset(names)

    @staticmethod
    def _applied_class_tokens(html: str) -> frozenset:
        """Every class token actually applied via a class="..." attribute."""
        tokens: set = set()
        for attr in re.findall(r'\bclass\s*=\s*"([^"]*)"', html, re.I):
            tokens.update(attr.split())
        return frozenset(tokens)

    def _structure_signature(self, html: str) -> dict:
        """Deterministic structural fingerprint for before/after equivalence.

        Invariant under any pure-styling edit (Tailwind utility churn, CSS rule
        changes, custom-property tweaks) but breaks the instant real structure
        is touched. Compared by the CSS-refine gate: any mismatch ⇒ discard
        Qwen's version and keep the prior HTML.
        """
        return {
            # Tag histogram — catches added/dropped/duplicated elements.
            "tag_counts": Counter(
                t.lower() for t in re.findall(r"<\s*([a-zA-Z][a-zA-Z0-9]*)", html)
            ),
            # id set — JS hooks and in-page anchor targets must be preserved.
            "ids": frozenset(re.findall(r'\bid\s*=\s*"([^"]+)"', html)),
            # Ordered img src sequence — defense-in-depth on image binding.
            "img_srcs": tuple(re.findall(r'<img[^>]+src\s*=\s*"([^"]*)"', html, re.I)),
            # href set — WhatsApp wa.me links and nav anchors must be preserved.
            "hrefs": frozenset(re.findall(r'\bhref\s*=\s*"([^"]*)"', html)),
            # Hooked classes still PRESENT on the markup: the intersection of
            # names a <style> rule / the JS references with the class tokens
            # actually applied to elements. Tailwind utility churn doesn't move
            # this (utilities aren't hooked), but stripping a hooked class off
            # an element — the unstyled-section mode — shrinks it and trips the
            # gate.
            "hooked_present": self._hooked_selectors(html) & self._applied_class_tokens(html),
        }

    def get_fallback_images(self, description: str) -> Dict:
        """Get fallback stock images using comprehensive image matching"""
        d = description.lower()

        # Use get_matching_image for smart image selection
        hero_img = self.get_matching_image(description, business_type=description)

        # Generate gallery images based on description keywords
        gallery_images = []

        # Extract key products/services from description
        # Split into words and try to match each phrase
        words = d.split()

        # Try to find specific products/services mentioned
        for i in range(len(words)):
            if len(gallery_images) >= 4:
                break
            for j in range(min(i + 3, len(words)), i, -1):  # Check up to 3-word phrases
                phrase = " ".join(words[i:j])
                if len(phrase) >= 3:  # Skip very short words
                    img = self.get_matching_image(phrase, business_type=description)
                    if img not in gallery_images and img != self.BUSINESS_IMAGES["default"]:
                        gallery_images.append(img)
                        break

        # If we didn't find enough specific images, add category-based defaults
        if len(gallery_images) < 4:
            # Detect business type and add relevant category images
            if any(w in d for w in ['baju', 'tudung', 'fashion', 'pakaian']):
                fallback_imgs = [
                    self.BUSINESS_IMAGES.get("baju kurung", self.BUSINESS_IMAGES["clothing"]),
                    self.BUSINESS_IMAGES.get("tudung", self.BUSINESS_IMAGES["clothing"]),
                    self.BUSINESS_IMAGES.get("kebaya", self.BUSINESS_IMAGES["clothing"]),
                    self.BUSINESS_IMAGES.get("accessories", self.BUSINESS_IMAGES["clothing"])
                ]
            elif any(w in d for w in ['salon', 'rambut', 'hair']):
                fallback_imgs = [
                    self.BUSINESS_IMAGES.get("haircut", self.BUSINESS_IMAGES["salon"]),
                    self.BUSINESS_IMAGES.get("hair coloring", self.BUSINESS_IMAGES["salon"]),
                    self.BUSINESS_IMAGES.get("hair treatment", self.BUSINESS_IMAGES["salon"]),
                    self.BUSINESS_IMAGES.get("hair styling", self.BUSINESS_IMAGES["salon"])
                ]
            elif any(w in d for w in ['beauty', 'kecantikan', 'spa']):
                fallback_imgs = [
                    self.BUSINESS_IMAGES.get("facial", self.BUSINESS_IMAGES["beauty"]),
                    self.BUSINESS_IMAGES.get("massage", self.BUSINESS_IMAGES["spa"]),
                    self.BUSINESS_IMAGES.get("manicure", self.BUSINESS_IMAGES["beauty"]),
                    self.BUSINESS_IMAGES.get("makeup", self.BUSINESS_IMAGES["beauty"])
                ]
            elif any(w in d for w in ['kereta', 'car', 'bengkel', 'automotive']):
                fallback_imgs = [
                    self.BUSINESS_IMAGES.get("car wash", self.BUSINESS_IMAGES["car"]),
                    self.BUSINESS_IMAGES.get("bengkel", self.BUSINESS_IMAGES["car"]),
                    self.BUSINESS_IMAGES.get("car service", self.BUSINESS_IMAGES["car"]),
                    self.BUSINESS_IMAGES.get("tire service", self.BUSINESS_IMAGES["car"])
                ]
            elif any(w in d for w in ['nasi', 'makan', 'restoran', 'food']):
                fallback_imgs = [
                    self.FOOD_IMAGES.get("nasi lemak", self.FOOD_IMAGES["default"]),
                    self.FOOD_IMAGES.get("nasi kandar", self.FOOD_IMAGES["default"]),
                    self.FOOD_IMAGES.get("mee goreng", self.FOOD_IMAGES["default"]),
                    self.FOOD_IMAGES.get("roti canai", self.FOOD_IMAGES["default"])
                ]
            else:
                # Use existing IMAGES dict for other types
                biz_type = self._detect_type(description)
                imgs = self.IMAGES.get(biz_type, self.IMAGES["default"])
                fallback_imgs = imgs["gallery"]

            # Add fallback images that aren't already in the list
            for img in fallback_imgs:
                if img not in gallery_images:
                    gallery_images.append(img)
                if len(gallery_images) >= 4:
                    break

        # Ensure we have exactly 4 gallery images
        while len(gallery_images) < 4:
            gallery_images.append(self.BUSINESS_IMAGES["default"])

        return {
            "hero": hero_img,
            "gallery": gallery_images[:4]
        }

    # HARDCODED WORKING IMAGES - Guaranteed to work
    IMAGES = {
        "pet_shop": {
            "hero": "https://images.unsplash.com/photo-1514888286974-6c03e2ca1dba?w=1920&q=80",
            "gallery": [
                "https://images.unsplash.com/photo-1573865526739-10659fec78a5?w=800&q=80",
                "https://images.unsplash.com/photo-1495360010541-f48722b34f7d?w=800&q=80",
                "https://images.unsplash.com/photo-1518791841217-8f162f1e1131?w=800&q=80",
                "https://images.unsplash.com/photo-1574158622682-e40e69881006?w=800&q=80"
            ]
        },
        "salon": {
            "hero": "https://images.unsplash.com/photo-1560066984-138dadb4c035?w=1920&q=80",
            "gallery": [
                "https://images.unsplash.com/photo-1522337360788-8b13dee7a37e?w=800&q=80",
                "https://images.unsplash.com/photo-1559599101-f09722fb4948?w=800&q=80",
                "https://images.unsplash.com/photo-1521590832167-7bcbfaa6381f?w=800&q=80",
                "https://images.unsplash.com/photo-1562322140-8baeececf3df?w=800&q=80"
            ]
        },
        "restaurant": {
            "hero": "https://images.unsplash.com/photo-1517248135467-4c7edcad34c4?w=1920&q=80",
            "gallery": [
                "https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=800&q=80",
                "https://images.unsplash.com/photo-1555939594-58d7cb561ad1?w=800&q=80",
                "https://images.unsplash.com/photo-1565299624946-b28f40a0ae38?w=800&q=80",
                "https://images.unsplash.com/photo-1476224203421-9ac39bcb3327?w=800&q=80"
            ]
        },
        "clothing": {
            "hero": "https://images.unsplash.com/photo-1441986300917-64674bd600d8?w=1920&q=80",
            "gallery": [
                "https://images.unsplash.com/photo-1489987707025-afc232f7ea0f?w=800&q=80",
                "https://images.unsplash.com/photo-1558171813-4c088753af8f?w=800&q=80",
                "https://images.unsplash.com/photo-1467043237213-65f2da53396f?w=800&q=80",
                "https://images.unsplash.com/photo-1525507119028-ed4c629a60a3?w=800&q=80"
            ]
        },
        "photography": {
            "hero": "https://images.unsplash.com/photo-1542038784456-1ea8e935640e?w=1920&q=80",
            "gallery": [
                "https://images.unsplash.com/photo-1513364776144-60967b0f800f?w=800&q=80",
                "https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=800&q=80",
                "https://images.unsplash.com/photo-1598488035139-bdbb2231ce04?w=800&q=80",
                "https://images.unsplash.com/photo-1554048612-b6a482bc67e5?w=800&q=80"
            ]
        },
        "default": {
            "hero": "https://images.unsplash.com/photo-1497366216548-37526070297c?w=1920&q=80",
            "gallery": [
                "https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=800&q=80",
                "https://images.unsplash.com/photo-1497215728101-856f4ea42174?w=800&q=80",
                "https://images.unsplash.com/photo-1542744173-8e7e53415bb0?w=800&q=80",
                "https://images.unsplash.com/photo-1521737711867-e3b97375f902?w=800&q=80"
            ]
        }
    }

    def _detect_type(self, desc: str) -> str:
        """Detect business type (whole-word keyword matches — 'cat' must
        not match "catering", 'nasi' not "penasihat")"""
        d = desc.lower()
        if self._has_any_word(d, ['kucing', 'cat', 'pet', 'haiwan', 'anjing', 'dog']):
            return "pet_shop"
        if self._has_any_word(d, ['salon', 'rambut', 'hair', 'haircut', 'beauty', 'spa', 'kecantikan', 'gunting']):
            return "salon"
        if self._has_any_word(d, ['makan', 'makanan', 'restoran', 'restaurant', 'food', 'nasi', 'cafe', 'kafe', 'warung', 'catering']):
            return "restaurant"
        if self._has_any_word(d, ['pakaian', 'clothing', 'fashion', 'baju', 'boutique', 'fesyen', 'tudung', 'hijab']):
            return "clothing"
        if self._has_any_word(d, ['photo', 'foto', 'fotografi', 'photography', 'jurugambar', 'photographer', 'studio', 'gallery', 'galeri']):
            return "photography"
        return "default"

    # Known dummy/example numbers that must never reach a published page.
    # "60123456789" was the pipeline's own default and shipped on live sites;
    # the rest are the usual example forms merchants paste in.
    _PLACEHOLDER_PHONE_DIGITS = frozenset({
        "60123456789", "0123456789", "123456789", "601234567890",
        "60111111111", "60000000000", "1234567890", "60123456780",
    })

    def _hero_cue_for(self, request: WebsiteGenerationRequest, color_mode: str, language: str) -> Optional[str]:
        """The dish-specific hero prompt cue from the (library) design plan
        — used when the hero is AI-generated, so the image is written from
        the plan rather than a generic category template. Never raises."""
        try:
            design_brief = normalize_design_brief(getattr(request, "design_brief", None))
            brief = self._plan_brief_for(
                request, color_mode=color_mode, has_images=True, image_count=1,
                design_brief=design_brief, language=language,
            )
            plan = fallback_plan(brief)
            from app.services.image_intelligence import direction_hero_cue
            items = [i["name"] for i in self._normalize_supplied_menu_items(getattr(request, "menu_items", None))]
            from app.services import design_directions as _dd
            _dir = next((d for d in _dd.DIRECTIONS if d.key == plan.direction), None)
            return direction_hero_cue(
                image_cue=plan.image_cue, vertical=brief.vertical, theme=brief.theme,
                item_names=items, merchant_prompt=getattr(request, "hero_image_prompt", None),
                business_text=" ".join(str(x or "") for x in (
                    getattr(request, "business_name", ""), getattr(request, "description", ""),
                    getattr(request, "design_brief", ""), " ".join(items),
                )),
                cue_keywords=(_dir.keywords if _dir else ()),
            )
        except Exception as err:
            logger.warning(f"🖼️ Hero cue unavailable: {err}")
            return None

    @staticmethod
    def _structured_hours_for(request) -> Optional[list]:
        """Round 2 (§B5): the JSON-LD hours the open-now badge reads, from
        the structured field only. 24h → every day 00:00–23:59; a parseable
        daily range → every day; anything else → none (never guessed)."""
        from app.services.data_consistency import hours_are_24h
        text = (getattr(request, "opening_hours", None) or "").strip()
        if bool(getattr(request, "is_24h", False)) or (text and hours_are_24h(text)):
            return [{"days": "Isnin - Ahad", "hours": "00:00 - 23:59"}]
        if text and re.search(r"\d", text) and re.search(r"-|–|—|hingga|to\b", text):
            return [{"days": "Isnin - Ahad", "hours": text}]
        return None

    async def record_last_plan(
        self,
        *,
        category: Optional[str],
        job_id: Optional[str] = None,
        website_id: Optional[str] = None,
        user_id: Optional[str] = None,
        html: Optional[str] = None,
    ) -> None:
        """Learning loop (§9): persist the plan of the generation that just
        finished, with its critique scores, lint report and HTML hash. The
        caller supplies the ids it knows (job, website, user). Best-effort;
        never raises."""
        plan = self._last_design_plan
        if not plan:
            return
        gate = self._last_plan_gate or {}
        try:
            await design_plan_store.record_plan(
                plan=plan,
                category=(category or plan.get("vertical") or "general"),
                job_id=job_id,
                website_id=website_id,
                user_id=(str(user_id) if user_id and user_id != "anonymous" else None),
                critique=gate.get("critique"),
                lint=gate.get("lint"),
                html=html,
                attempts=int(gate.get("attempts") or 1),
            )
        except Exception as err:
            logger.warning(f"🎨 Plan record skipped: {err}")

    @staticmethod
    def _gallery_image_count(request) -> int:
        """Uploaded photos that are neither the hero nor a named menu item —
        the only images a gallery section may be built from (§5)."""
        uploaded = getattr(request, "uploaded_images", None) or []
        item_names = {
            (getattr(i, "name", None) or (i.get("name") if isinstance(i, dict) else "") or "").strip().lower()
            for i in (getattr(request, "menu_items", None) or [])
        }
        count = 0
        for img in uploaded:
            if not isinstance(img, dict):
                count += 1
                continue
            name = str(img.get("name") or "").strip()
            if "hero" in name.lower():
                continue
            if name and name.lower() in item_names:
                continue
            if name and (img.get("price") or "").strip():
                continue
            count += 1
        return count

    @classmethod
    def _normalize_wa_digits(cls, raw: Optional[str]) -> str:
        """Malaysian WhatsApp number → digits-only, or '' when unusable.

        Returns '' for missing, too-short, repeated-digit, and known
        placeholder input. Callers MUST treat '' as "this site has no
        WhatsApp" and omit the CTAs — never substitute an example number.
        """
        digits = re.sub(r"\D", "", str(raw or ""))
        if digits.startswith("0"):
            digits = "6" + digits
        elif digits.startswith("1"):
            digits = "60" + digits
        if len(digits) < 10 or len(digits) > 15:
            return ""
        if digits in cls._PLACEHOLDER_PHONE_DIGITS:
            return ""
        # All-same or strictly sequential bodies are dummies (60111111111).
        body = digits[2:] if digits.startswith("60") else digits
        if len(set(body)) <= 1:
            return ""
        return digits

    @staticmethod
    def _normalize_supplied_menu_items(menu_items: Optional[list]) -> List[dict]:
        """Normalise merchant-supplied items to plain dicts.

        Accepts MenuItemInput models or raw dicts (the API layer and internal
        callers both exist). Drops entries without a usable name; never
        raises — a malformed item must not take a generation down, it just
        doesn't become a card.
        """
        out: List[dict] = []
        for raw in (menu_items or []):
            try:
                if hasattr(raw, "model_dump"):
                    d = raw.model_dump()
                elif hasattr(raw, "dict"):
                    d = raw.dict()
                elif isinstance(raw, dict):
                    d = raw
                elif isinstance(raw, str):
                    d = {"name": raw}
                else:
                    continue
                name = str(d.get("name") or "").strip()
                if not name:
                    continue
                _raw_price = str(d.get("price") or "").strip()
                out.append({
                    "name": name,
                    # Round 2 (§B6): one formatter everywhere ("380" → "RM380.00").
                    "price": (_format_price_dc(_raw_price) or _raw_price) if _raw_price else "",
                    "description": str(d.get("description") or "").strip(),
                    "category": str(d.get("category") or "").strip(),
                })
            except Exception:
                continue
        return out

    # ------------------------------------------------------------------
    # Senior Designer mode — the design CONCEPT step
    # ------------------------------------------------------------------
    def _concept_brief_for(
        self,
        request: WebsiteGenerationRequest,
        color_mode: str,
        has_images: bool,
        image_count: int,
        design_brief: Optional[str],
        language: str,
    ) -> Tuple[ConceptBrief, dict]:
        """Build the ConceptBrief + the seeded design bundle it falls back to."""
        desc = request.description or ""
        try:
            detected = detect_business_type(desc)
        except Exception:
            detected = "general"
        design_type = get_design_type(detected, desc)
        design_text = f"{desc}\n{design_brief}" if design_brief else desc
        bundle = DesignSystem().build(
            design_type,
            color_mode=color_mode,
            business_name=request.business_name,
            description=design_text,
            has_images=has_images,
            brand_colors=getattr(request, "colors", None),
            style_override=getattr(request, "design_style", None),
        )
        prefs = bundle.get("preferences") or {}
        brand_colors = None
        raw_brand = getattr(request, "colors", None)
        if isinstance(raw_brand, dict):
            brand_colors = {
                k: str(v).strip()
                for k, v in raw_brand.items()
                if k in ("primary", "secondary", "accent")
                and isinstance(v, str)
                and re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v).strip())
            } or None
        brief = ConceptBrief(
            business_name=request.business_name,
            description=desc,
            business_type=detected,
            language=language,
            color_mode=color_mode,
            design_brief=design_brief,
            style_hint=prefs.get("style_hint"),
            color_hint=prefs.get("color"),
            brand_colors=brand_colors,
            has_images=has_images,
            image_count=image_count,
            menu_item_count=len(self._normalize_supplied_menu_items(getattr(request, "menu_items", None))),
            include_ecommerce=bool(getattr(request, "include_ecommerce", False)),
        )
        return brief, bundle

    async def _call_concept_model(self, prompt: str) -> Optional[str]:
        """One fast, creative model call for the concept JSON.

        DeepSeek (fast tier) first because it is the always-on provider;
        GLM as the fallback when it is enabled. Both use a small output cap
        and a high temperature — this is the creative step.
        """
        raw = None
        if self.deepseek_api_key:
            raw = await self._call_deepseek(
                prompt,
                temperature=AI_DESIGN_CONCEPT_TEMPERATURE,
                model=self.deepseek_model,
                system_prompt=CONCEPT_SYSTEM_PROMPT,
                max_tokens=AI_DESIGN_CONCEPT_MAX_TOKENS,
            )
        if not raw and USE_GLM_FOR_HTML and self.zai_api_key:
            raw = await self._call_glm(
                prompt,
                temperature=AI_DESIGN_CONCEPT_TEMPERATURE,
                system_prompt=CONCEPT_SYSTEM_PROMPT,
                max_tokens=AI_DESIGN_CONCEPT_MAX_TOKENS,
            )
        return raw

    async def _direct_design_concept(
        self,
        request: WebsiteGenerationRequest,
        color_mode: str,
        has_images: bool,
        image_count: int,
        design_brief: Optional[str],
        language: str,
    ) -> Optional[DesignConcept]:
        """Ask the AI, as senior designer, for this site's design concept.

        Strictly best-effort and bounded by AI_DESIGN_CONCEPT_TIMEOUT_SECONDS:
        any failure returns None and the caller proceeds with the seeded
        design system, exactly as before this feature existed. Never raises.
        """
        try:
            brief, bundle = self._concept_brief_for(
                request, color_mode, has_images, image_count, design_brief, language
            )
            prompt = build_concept_prompt(brief)
            logger.info(
                f"🎨 Concept step: asking the designer for a concept "
                f"(brief={'yes' if design_brief else 'no'}, style={brief.style_hint}, "
                f"colour={brief.color_hint}, images={image_count}, cap {AI_DESIGN_CONCEPT_TIMEOUT_SECONDS:.0f}s)"
            )
            raw = await asyncio.wait_for(
                self._call_concept_model(prompt),
                timeout=AI_DESIGN_CONCEPT_TIMEOUT_SECONDS,
            )
            if not raw:
                logger.warning("🎨 Concept step returned nothing — using the seeded design system")
                return None
            concept = parse_concept(
                raw,
                brief=brief,
                fallback_fonts=bundle["fonts"],
                fallback_palette=bundle["palette"],
            )
            if concept is None:
                logger.warning(f"🎨 Concept step returned no usable JSON — {raw[:200]!r}")
                return None
            logger.info(f"🎨 Concept: {json.dumps(concept.as_dict(), ensure_ascii=False)[:1500]}")
            self._last_design_concept = concept.as_dict()
            return concept
        except asyncio.TimeoutError:
            logger.warning(
                f"🎨 Concept step timed out after {AI_DESIGN_CONCEPT_TIMEOUT_SECONDS:.0f}s — "
                "using the seeded design system"
            )
        except Exception as err:
            logger.warning(f"🎨 Concept step failed ({err}) — using the seeded design system")
        return None

    # ------------------------------------------------------------------
    # Two-pass generation — Pass 1: the design plan
    # ------------------------------------------------------------------
    def _plan_brief_for(
        self,
        request: WebsiteGenerationRequest,
        *,
        color_mode: str,
        has_images: bool,
        image_count: int,
        design_brief: Optional[str],
        language: str,
        image_colours: Optional[List[str]] = None,
        hero_full_bleed_ok: bool = True,
        gallery_count: int = 0,
    ) -> PlanBrief:
        """Map the create form (§0) onto the Pass 1 brief. Every explicit
        merchant choice becomes a hard constraint; only untouched choices
        fall back to the library defaults."""
        desc = request.description or ""
        explicit = normalize_business_type(getattr(request, "business_type", None))
        if explicit:
            vertical, vertical_source = explicit, "merchant"
        else:
            try:
                vertical = detect_business_type(f"{request.business_name} {desc}")
            except Exception:
                vertical = "general"
            vertical_source = "auto"
        theme, theme_source, theme_note = resolve_theme(color_mode, design_brief)
        style = (getattr(request, "design_style", None) or "").strip().lower() or None
        freedom = resolve_design_freedom(getattr(request, "design_freedom", None), template_id=getattr(request, "template_id", None))
        wa_digits = self._normalize_wa_digits(getattr(request, "whatsapp_number", None))
        items = self._normalize_supplied_menu_items(getattr(request, "menu_items", None))
        brand_colors = None
        raw_brand = getattr(request, "colors", None)
        if isinstance(raw_brand, dict):
            brand_colors = {
                k: str(v).strip() for k, v in raw_brand.items()
                if k in ("primary", "secondary", "accent") and isinstance(v, str)
                and re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v).strip())
            } or None
        payment = [m for m in (getattr(request, "payment_methods", None) or []) if m in ("cod", "qr")]
        uploaded = getattr(request, "uploaded_images", None) or []
        menu_has_images = bool(uploaded) and any(
            isinstance(img, dict) and img.get("name") and "hero" not in str(img.get("name", "")).lower() for img in uploaded
        )
        return PlanBrief(
            business_name=request.business_name,
            description=desc,
            vertical=vertical,
            vertical_source=vertical_source,
            language=language,
            theme=theme,
            theme_source=theme_source,
            theme_note=theme_note,
            style=style,
            design_brief=design_brief,
            freedom=freedom,
            brand_colors=brand_colors,
            image_colours=list(image_colours or []),
            has_hero_image=bool(has_images and image_count),
            hero_full_bleed_ok=hero_full_bleed_ok,
            hero_video=bool(getattr(request, "hero_video", False)),
            menu_item_count=len(items),
            menu_has_images=menu_has_images,
            gallery_count=gallery_count,
            whatsapp=bool(getattr(request, "include_whatsapp", True) and wa_digits),
            maps=bool(getattr(request, "include_maps", True)),
            delivery=bool(getattr(request, "include_ecommerce", False)),
            contact_form=bool(getattr(request, "include_contact_form", True)),
            social=bool(getattr(request, "include_social", False)),
            show_prices=bool(getattr(request, "show_prices", True)),
            payment_methods=payment,
            address=(getattr(request, "location_address", None) or "").strip() or None,
            hours=(getattr(request, "opening_hours", None) or "").strip() or None,
            include_ecommerce=bool(getattr(request, "include_ecommerce", False)),
        )

    async def _direct_design_plan(
        self,
        brief: PlanBrief,
        *,
        n_plans: int = 1,
        history: Optional[List[str]] = None,
        preferred_plan: Optional[Dict] = None,
    ) -> List[DesignPlan]:
        """Pass 1. Always returns at least one validated plan: the model's
        (validated and repaired) when it answers in time, otherwise the
        deterministic library plan. Never raises."""
        if history is None:
            try:
                history = await design_plan_store.recent_directions(brief.vertical)
            except Exception:
                history = []
        plans: List[DesignPlan] = []
        if preferred_plan:
            # The merchant already picked this plan from a multi-style
            # preview: validate it (same rules) instead of asking again, and
            # do not rotate it away — their choice is the point.
            chosen = str(preferred_plan.get("direction") or "")
            history = [h for h in history if h != chosen]
            candidates = candidates_for(brief, history)
            try:
                plans = parse_plans(json.dumps(preferred_plan), brief, candidates, history, n_plans=1)
            except Exception as err:
                logger.warning(f"🎨 Preferred plan unusable ({err}) — planning afresh")
                plans = []
            if plans:
                plans[0].source = str(preferred_plan.get("source") or "ai")
                logger.info(f"🎨 Plan step: using the merchant's picked plan '{plans[0].direction_name}'")
                self._last_design_plan = plans[0].as_dict()
                return plans
        candidates = candidates_for(brief, history)
        step_cap = plan_step_timeout(n_plans)
        try:
            prompt = build_plan_prompt(brief, candidates, history, n_plans=n_plans)
            logger.info(
                f"🎨 Plan step: vertical={brief.vertical} ({brief.vertical_source}) theme={brief.theme} ({brief.theme_source}) "
                f"style={brief.style or 'auto'} freedom={brief.freedom} candidates={[d.key for d in candidates[:6]]} "
                f"history={history} cap {step_cap:.0f}s"
            )
            raw = await asyncio.wait_for(self._call_plan_model(prompt, n_plans=n_plans), timeout=step_cap)
            if raw:
                plans = parse_plans(raw, brief, candidates, history, n_plans=n_plans)
            if not plans:
                logger.warning("🎨 Plan step returned no usable JSON — using the library plan")
        except asyncio.TimeoutError:
            logger.warning(f"🎨 Plan step timed out after {step_cap:.0f}s — using the library plan")
        except Exception as err:
            logger.warning(f"🎨 Plan step failed ({err}) — using the library plan")
        used = [p.direction for p in plans]
        while len(plans) < n_plans:
            plans.append(fallback_plan(brief, candidates, list(history) + used, variant=len(plans)))
            used.append(plans[-1].direction)
        for plan in plans:
            logger.info(f"🎨 Plan: {json.dumps(plan.as_dict(), ensure_ascii=False)[:1500]}")
        self._last_design_plan = plans[0].as_dict()
        return plans

    async def _call_plan_model(self, prompt: str, n_plans: int = 1) -> Optional[str]:
        """The design plan's model call: GLM first (the art director), then
        DeepSeek. GLM gets its own time limit so that a slow answer still
        leaves DeepSeek a turn before the plan step's overall cap; either
        one failing, timing out or answering empty falls to the next. A
        request for several plans reasons at the lighter level."""
        raw = None
        multi = n_plans > 1
        effort = AI_DESIGN_PLAN_MULTI_REASONING_EFFORT if multi else AI_DESIGN_PLAN_REASONING_EFFORT
        glm_timeout = min(
            AI_DESIGN_PLAN_MULTI_GLM_TIMEOUT_SECONDS if multi else AI_DESIGN_PLAN_GLM_TIMEOUT_SECONDS,
            plan_step_timeout(n_plans) * GLM_FIRST_MAX_SHARE,
        )

        async def glm() -> Optional[str]:
            return await self._glm_json_call(
                prompt, system_prompt=PLAN_SYSTEM_PROMPT, temperature=AI_DESIGN_CONCEPT_TEMPERATURE,
                max_tokens=AI_DESIGN_PLAN_GLM_MAX_TOKENS, reasoning_effort=effort, timeout=glm_timeout, step="plan",
            )

        glm_first = bool(AI_DESIGN_PLAN_USE_GLM and self.zai_api_key)
        if glm_first:
            raw = await glm()
        if not raw and self.deepseek_api_key:
            raw = await self._call_deepseek(
                prompt,
                temperature=AI_DESIGN_CONCEPT_TEMPERATURE,
                model=self.deepseek_model,
                system_prompt=PLAN_SYSTEM_PROMPT,
                max_tokens=AI_DESIGN_PLAN_MAX_TOKENS,
            )
        if not raw and not glm_first and USE_GLM_FOR_HTML and self.zai_api_key:
            raw = await glm()
        return raw

    async def _glm_json_call(
        self, prompt: str, *, system_prompt: str, temperature: float, max_tokens: int,
        reasoning_effort: str, timeout: float, step: str,
    ) -> Optional[str]:
        """One GLM call that answers in JSON (plan, copy), under its own
        time limit. Returns the reply or None; never raises."""
        import time as _time
        t0 = _time.time()
        try:
            raw = await asyncio.wait_for(
                self._call_glm(
                    prompt, temperature=temperature, system_prompt=system_prompt, max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort, expect_html=False,
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            logger.warning(f"🟣 GLM {step} call passed its {timeout:.0f}s limit — moving to the next provider")
            return None
        except Exception as err:
            logger.warning(f"🟣 GLM {step} call failed ({err}) — moving to the next provider")
            return None
        if raw:
            logger.info(f"🟣 GLM wrote the {step} in {_time.time() - t0:.1f}s (reasoning_effort={reasoning_effort})")
        return raw

    def _build_strict_prompt(
        self,
        name: str,
        desc: str,
        style: str,
        user_images: list = None,
        language: str = "ms",
        whatsapp_number: Optional[str] = None,
        location_address: Optional[str] = None,
        image_choice: str = "upload",
        images: Optional[dict] = None,  # generated images: {hero, gallery1..4}
        include_ecommerce: bool = False,
        color_mode: str = "light",
        include_whatsapp: bool = True,
        include_maps: bool = False,
        include_contact_form: bool = True,
        include_chat: bool = True,
        brand_colors: Optional[dict] = None,
        menu_items: Optional[list] = None,
        show_prices: bool = True,
        design_style: Optional[str] = None,
        design_brief: Optional[str] = None,
        design_freedom: str = "guided",
        concept: Optional[DesignConcept] = None,
        plan: Optional[DesignPlan] = None,
        hero_video: bool = False,
        include_social: bool = False,
        social_media: Optional[dict] = None,
        payment_methods: Optional[list] = None,
        opening_hours: Optional[str] = None,
        gallery_count: int = 0,
        logo_url: Optional[str] = None,
        poster_urls: Optional[list] = None,
    ) -> str:
        """Build the HTML generation prompt.

        Two modes (design_freedom):
          - "guided": the pre-upgrade prompt — seeded design system, hero
            blueprint, numbered layout, art direction as NON-NEGOTIABLE.
          - "designer" (Senior Designer mode): the model is framed as the
            senior designer with full creative ownership. The house design
            rules become defaults it may deliberately override; the
            merchant's design_brief is the top design priority; and when a
            validated DesignConcept is supplied, ITS palette/fonts are wired
            into the tailwind.config + Google Fonts link and ITS page plan
            replaces the numbered layout. Facts, links, images, mobile and
            icon rules are non-negotiable in both modes.

        menu_items: merchant-supplied MenuItemInput objects (or dicts). When
        present they are the source of truth — every item is rendered
        verbatim, names and prices unmodified. When absent, the prompt asks
        for a visible placeholder section instead of invented items.
        """
        biz_type = self._detect_type(desc)
        imgs = self.IMAGES.get(biz_type, self.IMAGES["default"])
        designer_mode = design_freedom == FREEDOM_DESIGNER
        design_brief = normalize_design_brief(design_brief)
        # Colour/style words in the brief ("warna biru", "mewah") count as
        # explicit user requests for the seeded system too, so the fallback
        # (no concept) path still honours them.
        _design_text = f"{desc}\n{design_brief}" if design_brief else desc

        # Detect business type and get design type. With a plan the
        # vertical is already resolved (merchant pick, else classifier).
        if plan is not None:
            detected_biz_type = plan.vertical
        else:
            try:
                detected_biz_type = detect_business_type(desc)
            except Exception:
                detected_biz_type = "general"
        plan_mode = plan is not None and designer_mode

        design_type = get_design_type(detected_biz_type, desc)

        # Initialize design system — seeded per-business variety (fonts,
        # palette, hero, personality all rotate deterministically on the
        # business name) plus explicit user overrides extracted from the
        # description ("warna biru", "gold theme", "mewah"): design freedom.
        try:
            design = DesignSystem()
            bundle = design.build(
                design_type,
                color_mode=color_mode,
                business_name=name,
                description=_design_text,
                has_images=(image_choice != "none"),
                brand_colors=brand_colors,
                # Explicit style pick from the create-page picker ("doodle",
                # "elegant", ...). Beats description sniffing.
                style_override=design_style,
            )
            fonts = bundle["fonts"]
            palette = bundle["palette"]
            layout = bundle["layout"]
            hero_variant = bundle["hero_variant"]
            personality_block = bundle["personality"]["prompt"]
            user_design_block = bundle["user_request_block"]
            user_prefs = bundle["preferences"]
            tw_config = bundle["tailwind_config"]
            animations = design.get_animation_config()
            typography = design.get_typography_rules()
            design_patterns = design.get_design_patterns(color_mode)

            # Senior Designer mode with a validated concept: the AI's own
            # palette and fonts become the page tokens. The doodle look is
            # the one exception — it is an explicit merchant pick whose
            # hand-drawn fonts and drawing directives must survive, so the
            # concept block is ADDED to the doodle personality, not swapped in.
            if plan_mode:
                # Two-pass: the PLAN is the binding spec. Its palette and
                # fonts become the page tokens; the seeded personality,
                # AOS animation rules and card patterns are dropped — they
                # are the template tells the plan exists to avoid.
                fonts = plan.font_pairing()
                palette = {**palette, **plan.concept_palette()}
                tw_config = build_tailwind_config(palette, fonts)
                personality_block = plan.to_prompt_block(language)
                user_design_block = ""
                animations = ""
                typography = dpb.typography_block(plan)
                design_patterns = ""
                logger.info(
                    f"🎨 Plan '{plan.direction_name}' applied: fonts={fonts.get('heading')}/{fonts.get('body')}, "
                    f"bg={palette.get('background')} accent={palette.get('primary')} hero={plan.hero_treatment} "
                    f"sections={plan.sections} source={plan.source}"
                )
            elif designer_mode and concept is not None:
                _is_doodle = bundle["personality"].get("key") == "doodle_cartoon"
                if not _is_doodle:
                    fonts = DesignSystem._build_font_cdn(concept.fonts)
                palette = {**palette, **concept.palette}
                tw_config = build_tailwind_config(palette, fonts)
                if _is_doodle:
                    personality_block = (
                        concept.to_prompt_block(fonts=fonts) + "\n\n" + personality_block
                    )
                else:
                    personality_block = concept.to_prompt_block()
                logger.info(
                    f"🎨 Concept '{concept.name}' applied: fonts={fonts.get('heading')}/"
                    f"{fonts.get('body')}, primary={palette.get('primary')}, "
                    f"sections={len(concept.sections)}, source={concept.source}"
                )
        except Exception as e:
            logger.error(f"DesignSystem error: {e}")
            # Fallback to basic values
            fonts = {
                "cdn_link": (
                    '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
                    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
                    '<link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@500;600;700;800'
                    '&family=Mulish:wght@400;500;600;700&display=swap" rel="stylesheet">'
                ),
                "heading": "Plus Jakarta Sans",
                "body": "Mulish",
                "heading_fallback": "system-ui, sans-serif",
                "body_fallback": "Helvetica Neue, sans-serif",
            }
            palette = {"primary": "#3b82f6", "secondary": "#1e40af", "accent": "#dbeafe", "background": "#ffffff", "surface": "#ffffff", "text": "#0f172a", "text_muted": "#64748b"}
            layout = ""
            hero_variant = ""
            personality_block = ""
            user_design_block = ""
            user_prefs = {"color": None, "style_hint": None}
            animations = ""
            tw_config = ""
            typography = ""
            design_patterns = ""

        logger.info(
            f"🎨 Design: type={design_type}, mode={color_mode}, "
            f"fonts={fonts.get('heading')}/{fonts.get('body')}, "
            f"user_color={user_prefs.get('color')}, style_hint={user_prefs.get('style_hint')}"
        )

        # The palette the model was ACTUALLY told to use. Kept so the
        # post-generation colour-mode guard repaints towards the design the
        # merchant was promised rather than a generic dark neutral.
        self._last_palette = dict(palette)

        # ---- IMAGE HANDLING (unchanged logic) ----
        if image_choice == "none":
            logger.info("🚫 _build_strict_prompt: image_choice='none' - NO IMAGES MODE")
            hero = ""
            g1 = g2 = g3 = g4 = ""
        else:
            def get_url(img):
                if isinstance(img, dict):
                    return img.get('url', img.get('URL', ''))
                return str(img) if img else ''

            def get_name(img):
                if isinstance(img, dict):
                    return img.get('name', '')
                return ''

            # Image-slot precedence (lowest → highest):
            #   1. hardcoded self.IMAGES defaults (Unsplash placeholders)
            #   2. generated `images` dict from generate_website
            #      ({hero, gallery1..4} — real Cloudinary URLs OR _slot_image()
            #      pool fallbacks). This is the core fix: previously the body
            #      always used the Unsplash defaults, so the freshly generated
            #      gallery URLs never reached the model and only the hero (wired
            #      in separately below) survived.
            #   3. user-uploaded images (named "hero" → hero, rest → gallery)
            hero = imgs["hero"]
            g1, g2, g3, g4 = imgs["gallery"][0], imgs["gallery"][1], imgs["gallery"][2], imgs["gallery"][3]

            if images:
                if images.get("hero"):
                    hero = images["hero"]
                if images.get("gallery1"):
                    g1 = images["gallery1"]
                if images.get("gallery2"):
                    g2 = images["gallery2"]
                if images.get("gallery3"):
                    g3 = images["gallery3"]
                if images.get("gallery4"):
                    g4 = images["gallery4"]

            gallery_start_index = 0
            if user_images and len(user_images) > 0:
                first_img_name = get_name(user_images[0])
                if first_img_name == 'Hero Image' or 'hero' in first_img_name.lower():
                    hero = get_url(user_images[0])
                    gallery_start_index = 1
                # Uploaded images fill gallery slots in order; slots without an
                # upload keep whatever was resolved above (generated or default).
                if len(user_images) > gallery_start_index:
                    g1 = get_url(user_images[gallery_start_index])
                if len(user_images) > gallery_start_index + 1:
                    g2 = get_url(user_images[gallery_start_index + 1])
                if len(user_images) > gallery_start_index + 2:
                    g3 = get_url(user_images[gallery_start_index + 2])
                if len(user_images) > gallery_start_index + 3:
                    g4 = get_url(user_images[gallery_start_index + 3])

        # ---- LANGUAGE ----
        if language == "ms":
            language_instruction = """LANGUAGE - BAHASA MALAYSIA (WAJIB):
PENTING: Hasilkan SEMUA kandungan dalam BAHASA MELAYU sepenuhnya!
✅ Semua teks MESTI dalam Bahasa Melayu
✅ Gunakan: "Selamat Datang", "Tentang Kami", "Hubungi Kami", "Menu", "Perkhidmatan"
✅ Navigasi: "Laman Utama", "Menu", "Tentang", "Hubungi"
✅ Butang: "Pesan Sekarang", "Hubungi Kami", "Lihat Menu"
❌ JANGAN gunakan Bahasa Inggeris untuk kandungan
❌ JANGAN tulis tajuk/navigasi dalam English"""
        else:
            language_instruction = """LANGUAGE - ENGLISH:
Generate ALL content in English.
✅ Use: "Welcome", "About Us", "Contact Us", "Menu", "Services"
✅ Navigation: "Home", "Menu", "About", "Contact"
✅ Buttons: "Order Now", "Contact Us", "View Menu"
Keep all text consistent in English throughout."""

        # ---- WHATSAPP ----
        # No placeholder fallback. The pipeline used to default to
        # "60123456789" whenever a number was missing, which published live
        # sites whose every CTA pointed at a fake number — a dead business.
        # With no real number we emit NO WhatsApp links at all and tell the
        # model to route contact through the form/contact section instead.
        wa_digits = self._normalize_wa_digits(whatsapp_number)
        if whatsapp_number and not wa_digits:
            logger.warning(
                f"📵 Ignoring unusable WhatsApp number '{whatsapp_number}' "
                f"— generating without WhatsApp CTAs"
            )
        has_whatsapp_number = bool(wa_digits)

        # ---- WHATSAPP LINK RULES ----
        # Digits-only (no leading '+'): the '+' form fails to open on some
        # Android WhatsApp clients. For non-ecommerce sites, each menu/dish CTA
        # deep-links WhatsApp with the item name prefilled (higher conversion
        # than a generic #hubungi anchor). Ecommerce sites keep bare cards — a
        # separate ordering system is stitched on later.
        if language == "ms":
            _wa_prefill = "Assalamualaikum, saya nak pesan"
        else:
            _wa_prefill = "Hi, I would like to order"
        if not has_whatsapp_number:
            wa_rules = """WHATSAPP LINKS — NONE AVAILABLE (NON-NEGOTIABLE):
- The merchant did NOT supply a WhatsApp number.
- DO NOT output any wa.me link, any tel: link, or any phone number anywhere on the page.
- NEVER invent, guess, or copy an example/placeholder number from anywhere, including this prompt.
- Route every "order"/"contact" CTA to the on-page contact section (#hubungi / #contact) instead.
- Omit phone rows from the contact block entirely rather than showing a placeholder."""
        elif include_ecommerce:
            wa_rules = f"""WHATSAPP LINKS:
- Use ONLY the digits-only form: https://wa.me/{wa_digits} (NO leading '+', no spaces or dashes).
- WhatsApp contact belongs ONLY in the footer/contact area. Do NOT add order buttons on menu/product cards."""
        else:
            wa_rules = f"""WHATSAPP LINKS:
- Use ONLY the digits-only form: https://wa.me/{wa_digits} (NO leading '+', no spaces or dashes). NEVER write wa.me/+... anywhere.
- EACH menu/dish/service card's CTA button (e.g. "Pesan", "Order") MUST deep-link WhatsApp with that item prefilled:
  https://wa.me/{wa_digits}?text=<URL-ENCODED "{_wa_prefill} DISH_NAME">
  Example for "Tomyam Campur": https://wa.me/{wa_digits}?text={_wa_prefill.replace(' ', '%20')}%20Tomyam%20Campur
- URL-encode the text (spaces as %20). Do NOT point dish CTAs at a bare #hubungi anchor."""

        # Content-rules line for WhatsApp. With no usable number this must not
        # emit a bare "https://wa.me/" — an empty link is still a broken CTA.
        if not has_whatsapp_number:
            _wa_content_line = (
                "🚫 NO phone/WhatsApp number was provided — do NOT render any "
                "phone number, tel: link or wa.me link anywhere"
            )
        elif include_ecommerce:
            _wa_content_line = f"✅ WhatsApp contact ONLY in footer: https://wa.me/{wa_digits}"
        else:
            _wa_content_line = f"✅ WhatsApp button: https://wa.me/{wa_digits}"

        # ---- ADDRESS ----
        address_line = ""
        if location_address and str(location_address).strip():
            address_line = f"✅ Address (use EXACTLY, do not invent): {str(location_address).strip()}"

        # ---- LOGO / POSTER UPLOADS ----
        if logo_url and str(logo_url).strip():
            _logo_rule = (
                f'- The merchant uploaded a LOGO: {str(logo_url).strip()} — render it as <img src="{str(logo_url).strip()}" alt="{name}" class="h-10 md:h-12 w-auto"> '
                "inside the header brand link (before the business name text) and again in the footer brand block (h-8). "
                "NEVER render a single-letter badge or an icon as the logo when this image exists."
            )
        else:
            _logo_rule = "- No logo was uploaded: the header brand is the business name as styled text (a small initial badge is acceptable)."
        _poster_rule = ""
        if poster_urls:
            _poster_rule = (
                "- POSTER / MENU-BOARD UPLOADS (tall, text-heavy): "
                + ", ".join(str(u) for u in poster_urls)
                + ". Use these ONLY inside the menu section, shown whole (object-contain, never object-cover) with the "
                "menu heading — NEVER as the hero, the about/story photo, a background, or a cropped card image."
            )

        # ---- OPENING HOURS ----
        # Hours come from the structured field only. A brief that carried a
        # fill-in ("Waktu operasi: [ISI — contoh: 11 pagi – 10 malam]") had
        # its example published as the real hours; the placeholder is now
        # stripped upstream and the page says to ask, never a guess.
        from app.services.placeholder_guard import hours_fallback as _hours_fallback
        if opening_hours and str(opening_hours).strip():
            hours_line = f"✅ Opening hours (use EXACTLY): {str(opening_hours).strip()}"
        else:
            hours_line = (
                f'✅ Opening hours were NOT supplied: wherever hours would appear, render exactly "{_hours_fallback(language)}". '
                "NEVER invent, guess or copy example hours from the description."
            )

        # ---- IMAGE INSTRUCTIONS ----
        if image_choice == "none":
            image_section = """IMAGE MODE: NO IMAGES
🚫 DO NOT include ANY <img> tags
🚫 DO NOT use background-image CSS with URLs
🚫 DO NOT use any image URLs (Unsplash, Cloudinary, Pexels, etc.)
✅ Use gradient backgrounds, Font Awesome icons, and text-only design
✅ Use colored placeholder divs with icons for cards: bg-gradient-to-br from-primary to-secondary with icon"""
        else:
            # Build the gallery pool from the REAL resolved images, not a fixed
            # set of four. Two bugs this prevents:
            #   1. A phantom 4th slot: when fewer than four images were generated
            #      /uploaded, the unfilled slots still held the hardcoded Unsplash
            #      fallback, which rendered as an extra (often blank) card.
            #   2. The same photo appearing twice across the page (service cards
            #      reused in the gallery/portfolio section).
            # When any real image exists we drop slots that still hold the
            # hardcoded default; only when NOTHING real was provided do we keep
            # the defaults (total image-generation failure fallback).
            _defaults = imgs["gallery"]
            _resolved = [g1, g2, g3, g4]
            _has_real = bool(images) or bool(user_images)
            if _has_real:
                _gallery_pool = [u for u, d in zip(_resolved, _defaults) if u and u != d]
                if not _gallery_pool:  # safety: real path but nothing matched
                    _gallery_pool = [u for u in _resolved if u]
            else:
                _gallery_pool = [u for u in _resolved if u]
            # De-duplicate by URL, preserving order, so a repeated URL can never
            # produce two cards.
            _seen = set()
            _gallery_urls = []
            for _u in _gallery_pool:
                if _u not in _seen:
                    _seen.add(_u)
                    _gallery_urls.append(_u)
            _n = len(_gallery_urls)
            _gallery_lines = "\n".join(
                f"- GALLERY IMAGE {_i}: {_u}" for _i, _u in enumerate(_gallery_urls, 1)
            )
            image_section = f"""IMAGE MODE: USE EXACT URLS
USE THESE EXACT IMAGE URLS (copy-paste exactly):
- HERO IMAGE: {hero}
{_gallery_lines}

RULES:
- Use ONLY the exact URLs provided above
- Do NOT modify the URLs or use other sources
- There are EXACTLY {_n} gallery image(s). Treat them as ONE shared image pool for the WHOLE page.
- Use each image AT MOST ONCE across the entire page. NEVER show the same photo in two places (e.g. a service card and the gallery/portfolio).
- Render EXACTLY {_n} image card(s) total. Do NOT pad with empty, placeholder, or duplicate cards.
- If a section (such as a portfolio/gallery) cannot be filled with UNUSED images, OMIT that section entirely rather than reusing a photo.
- Gallery/product card image areas: EVERY card MUST use the IDENTICAL size classes `w-full aspect-[4/3] object-cover` — never per-card pixel heights (no h-48/h-52/h-56/h-60/h-64/h-72) — so the grid stays perfectly even on mobile (375px) and desktop
- If you add a small category/label tag to gallery cards, each tag MUST be unique across the cards — never repeat the same label (e.g. two "Color" tags) unless there are genuinely more cards than distinct categories; otherwise omit the tag"""

        # ---- ECOMMERCE MODE ----
        ecommerce_section = ""
        if include_ecommerce:
            ecommerce_section = """DELIVERY MODE:
🛒 DO NOT add WhatsApp order buttons in menu/product cards
🛒 Menu items show product name, description, and price ONLY
🛒 A separate ordering system will be integrated later
✅ WhatsApp button is ONLY for contact/inquiries in footer section"""

        # Accent has two jobs with two different requirements: a FILL that may
        # be any lightness the design wants, and a TEXT colour that must stay
        # readable. design_director derives `accent_strong` for the second;
        # palettes that predate it (design_system, template gallery) get it
        # computed here so the prompt contract is identical on every path.
        _accent_fill = palette.get("accent") or palette.get("primary") or palette["text"]
        _accent_strong = palette.get("accent_strong")
        if not _accent_strong:
            try:
                from app.services.contrast_guard import AA_TEXT, adjust_for_contrast
                _accent_strong = adjust_for_contrast(
                    _accent_fill, [palette["background"], palette["surface"]], AA_TEXT
                )
            except Exception:
                _accent_strong = None
        if not _accent_strong:
            _accent_strong = palette["text"]

        # ---- DARK MODE EXTRA RULES ----
        dark_mode_section = ""
        if color_mode == "dark":
            dark_mode_section = f"""
DARK MODE STYLING (CRITICAL):
- Page body background: {palette['background']}
- Card/surface backgrounds: {palette['surface']} with backdrop-blur
- Heading text: {palette['text']}
- Body text: {palette['text_muted']}
- Borders: {palette.get('border', 'rgba(255,255,255,0.1)')}
- Navigation: bg-[{palette['surface']}]/90 backdrop-blur-xl (NOT white!)
- Set CSS variables in <style>: --bg-color: {palette['background']}; --surface-color: {palette['surface']}; --text-color: {palette['text']}; --text-muted-color: {palette['text_muted']};"""
        else:
            dark_mode_section = f"""
LIGHT MODE STYLING:
- Page body background: {palette['background']} (NOT pure white #fff)
- Card backgrounds: {palette['surface']}
- Heading text: {palette['text']}
- Body text: {palette['text_muted']}
- Navigation: bg-white/90 backdrop-blur-xl shadow-sm
- Set CSS variables in <style>: --bg-color: {palette['background']}; --surface-color: {palette['surface']}; --text-color: {palette['text']}; --text-muted-color: {palette['text_muted']};"""

        # ---- STYLE-SPECIFIC ADDITIONS ----
        style_note = ""
        if plan is not None:
            style = "plan"  # the plan states the style; the legacy notes below do not apply
        if style == "minimal":
            style_note = """STYLE NOTE - MINIMAL:
- Keep the design system colors but use them sparingly
- Focus on typography hierarchy, generous whitespace
- Cards: minimal shadows (shadow-sm), thin borders
- NO gradients on buttons, use solid primary color only"""
        elif style == "bold":
            style_note = """STYLE NOTE - BOLD:
- Make colors more saturated and vivid
- Use larger typography (increase heading sizes by one step)
- Stronger shadows: shadow-2xl
- Bolder buttons: px-10 py-4 text-lg font-bold uppercase tracking-wider"""
        elif style == "elegant":
            style_note = """STYLE NOTE - ELEGANT:
- Restrained colour usage: neutrals dominate, primary colour only on CTAs and small details
- Hairline borders instead of heavy shadows; generous section spacing (py-28+)
- Letterspaced uppercase kickers above headings (text-xs uppercase tracking-[0.3em])
- Slim, wide buttons with subtle hover transitions — no bounce effects"""
        elif style == "playful":
            style_note = """STYLE NOTE - PLAYFUL:
- Rounded-3xl corners, pill buttons and badges everywhere
- Soft tinted section backgrounds and blurred colour blobs for warmth
- Friendly conversational copy; icons in tinted circles
- Slight rotation on one or two decorative elements (rotate-2 / -rotate-1) for hand-made charm"""
        elif style == "classic":
            style_note = """STYLE NOTE - CLASSIC:
- Warm heritage feel: cream backgrounds, serif headings, traditional motifs in dividers
- Framed images (padding + border + shadow, polaroid-style where fitting)
- Understated buttons with border-bottom accent
- Dignified, respectful copy tone"""

        # ---- WIDGET CONTEXT (E from spec — design AROUND injected widgets) ----
        # Tells the AI which floating/inline widgets will be stitched on
        # after generation, so it can leave room and emit optional slot
        # divs for inline ones (maps, contact form, pesanan).
        injected_widgets = widgets_for_request(
            include_whatsapp=include_whatsapp,
            include_maps=include_maps,
            include_ecommerce=include_ecommerce,
            include_contact=include_contact_form,
            include_chat=include_chat,
        )
        widget_context_block = build_prompt_context_block(
            injected_widgets,
            primary_color=palette.get("primary"),
        )

        # ---- ICON GUIDANCE (business-type aware) ----
        # Food glyphs are only "safe to prefer" on F&B sites. Recommending
        # them unconditionally is how a phone shop got fa-bowl-food on its
        # feature cards; non-F&B businesses get an explicit prohibition and
        # a neutral preferred set instead. The post-generation linter
        # (lint_food_icon_bias) backstops this deterministically.
        if detected_biz_type in ("food", "bakery"):
            icon_glyph_guidance = (
                "- Safe free food/service glyphs to prefer: fa-utensils, "
                "fa-bowl-food, fa-bowl-rice, fa-mug-hot, fa-burger, "
                "fa-drumstick-bite, fa-fish, fa-pizza-slice, fa-ice-cream, "
                "fa-truck, fa-star, fa-location-dot, fa-phone, fa-clock, fa-heart."
            )
        else:
            icon_glyph_guidance = (
                f"- This business is NOT a food & beverage business (type: "
                f"{detected_biz_type}). NEVER use food or drink icons for its "
                f"sections, features, or cards — no fa-utensils, fa-bowl-food, "
                f"fa-bowl-rice, fa-burger, fa-mug-hot, fa-pizza-slice, "
                f"fa-drumstick-bite, fa-ice-cream or similar.\n"
                f"- Safe free glyphs to prefer: fa-star, fa-circle-check, "
                f"fa-mobile-screen, fa-bag-shopping, fa-store, fa-truck, "
                f"fa-tag, fa-gem, fa-award, fa-shield-halved, fa-location-dot, "
                f"fa-phone, fa-clock, fa-heart. Pick icons that literally match "
                f"what each section says (a phone/telco feature → fa-mobile-screen "
                f"or fa-signal or fa-sim-card, delivery → fa-truck, quality → fa-award)."
            )

        # ---- MERCHANT-STATED TRUST SIGNALS (AFFIRMATIVE CARVE-OUT) ----
        # The prohibition on inventing halal/certification claims is correct and
        # stays. The defect was over-compliance: the ban is stated prominently
        # and repeatedly while the permission ("only if present in the data")
        # is a subordinate clause, so the model dropped halal even when the
        # merchant said their premises are JAKIM-registered. For a Malay F&B
        # site that is the highest-value trust signal on the page.
        #
        # So when a regulated claim IS in the merchant's own data, say so
        # affirmatively — the same source-of-truth test the deterministic
        # sanitizer applies afterwards, so prompt and sanitizer agree.
        trust_signals_block = ""
        try:
            _claim_sources = " ".join(filter(None, [
                name, desc, str(location_address or ""),
                " ".join(i["name"] for i in self._normalize_supplied_menu_items(menu_items)),
            ])).lower()
            _stated = []
            for _entry in sensitive_claim_patterns():
                if _entry.get("verify") == "year":
                    continue  # years are handled by the no-invention rule
                try:
                    if re.search(_entry["pattern"], _claim_sources, re.IGNORECASE):
                        _stated.append(_entry["label"])
                except re.error:
                    continue
            if _stated:
                _labels = ", ".join(sorted(set(_stated)))
                trust_signals_block = f"""===== MERCHANT-STATED TRUST SIGNALS (INCLUDE THESE) =====
The merchant's own business data states the following: {_labels}.
- You MUST surface this on the page — it is provided data, NOT an invention,
  and the general rule against inventing certifications does NOT apply to it.
- Render it exactly as the merchant stated it. Do NOT upgrade or embellish it
  (a stated "premis berdaftar JAKIM" must not become "JAKIM Certified"), and
  do NOT add any certification, authority, or logo the merchant did not state.
- Place it where a customer will see it: a hero badge, the about section, or
  the contact/footer area."""
                logger.info(f"🕌 Merchant-stated trust signals included: {_labels}")
        except Exception as _ts_err:
            logger.warning(f"⚠️ Trust-signal detection failed: {_ts_err}")

        # ---- MERCHANT MENU DATA (SOURCE OF TRUTH) ----
        # Deliberately independent of the image slots. The old pipeline only
        # ever told the model about items that happened to have a generated
        # image (max 4), so a merchant with 25 priced items got 4 cards and
        # zero prices — and when name extraction failed, the slot names were
        # fabricated and then mandated with "COPY EXACTLY". Supplied items now
        # bypass that path entirely: every item reaches the prompt verbatim.
        menu_data_block = ""
        _supplied_items = self._normalize_supplied_menu_items(menu_items)
        _has_slot_names = any(
            (images or {}).get(f"gallery{i}_name") for i in range(1, 5)
        )
        # Three-way, not two: a salon sells SERVICES. Calling them "products"
        # produced retail product-shot language and card names on businesses
        # that sell work performed on a client.
        if detected_biz_type in ("food", "bakery"):
            _noun = "menu"
        elif detected_biz_type in ("salon", "services"):
            _noun = "service"
        else:
            _noun = "product"
        # 'Senarai Harga' off means the merchant wants the catalogue without
        # prices so customers ask on WhatsApp — a deliberate choice, not a
        # gap in the data. It must never be confused with "no price supplied".
        if show_prices:
            _price_rule = (
                '- Copy each PRICE character-for-character, exactly as written (RM7.00 stays "RM7.00",\n'
                '  RM18.00/pax stays "RM18.00/pax"). Never round, reformat, convert, or invent a price.'
            )
        else:
            _price_rule = (
                "- DO NOT render a price for any item. The merchant has turned prices OFF.\n"
                "  No price element, no price range, no 'from RM..', and no substitute wording\n"
                "  such as \"price on request\" / \"atas permintaan\". Point customers to the\n"
                "  WhatsApp/contact CTA to ask instead."
            )
        # Large menus are rendered deterministically from the data after
        # generation (menu_fidelity): the model emits ONE empty slot inside
        # the menu section instead of transcribing 30 names and prices into
        # a 16k-token page. Small menus stay model-laid-out and are
        # reconciled against the data afterwards.
        _deterministic_menu = _mf.use_deterministic_menu(_mf.normalize_items(_supplied_items))
        if _deterministic_menu:
            _render_rule = (
                f"- DO NOT write the item cards yourself. The {_noun} section = its heading, ONE short intro\n"
                f"  line, and then exactly this empty slot, which is filled with all {len(_supplied_items)} items\n"
                f"  (grouped by CATEGORY, names and prices verbatim) after generation:\n"
                f'  <div id="{_mf.MENU_SLOT_ID}"></div>\n'
                f"  Emit the slot ONCE, as a direct child of the section's content container, after the\n"
                f"  heading. Do NOT write any item name, price, card, tile, list row or table for these\n"
                f"  items anywhere else on the page (the hero may name ONE signature item, without a price).\n"
                f"- The slot replaces ONLY the item cards. EVERY other section and fact in the merchant's\n"
                f"  brief MUST still be on the page, in full: spice levels (Level 1/2/3), refill or dine-in\n"
                f"  perks, take-away / delivery / service charges with their exact RM amounts, a Coming Soon\n"
                f"  list (those names are NOT menu items — list them under a Coming Soon heading, no price),\n"
                f"  ordering notes. Put them as short notes under the slot or in their own section."
            )
        else:
            _render_rule = "- Render EVERY item listed above. Do not drop, merge, or summarise any of them."
        if _supplied_items:
            _lines = []
            for idx, it in enumerate(_supplied_items, 1):
                line = f'{idx}. NAME: "{it["name"]}"'
                if show_prices:
                    if it.get("price"):
                        line += f' | PRICE: "{it["price"]}"'
                    else:
                        line += " | PRICE: (none supplied — omit the price element for this item)"
                if it.get("category"):
                    line += f' | CATEGORY: "{it["category"]}"'
                if it.get("description"):
                    line += f' | DESCRIPTION (use verbatim): "{it["description"]}"'
                _lines.append(line)
            menu_data_block = f"""===== MERCHANT {_noun.upper()} DATA — SOURCE OF TRUTH (NON-NEGOTIABLE) =====
The merchant supplied these {len(_supplied_items)} item(s). This data OVERRIDES
anything you might infer from the business name, description, or image filenames.

{chr(10).join(_lines)}

ABSOLUTE RULES FOR THIS DATA:
- Use ONLY the items listed above. Do NOT add any item that is not in this list.
  NEVER invent a dish, drink, product or service, and NEVER invent, round, convert
  or change a price. A card that is not in this list, or a price that differs from
  this list, is removed after generation.
{_render_rule}
- Copy each NAME character-for-character. Do NOT rename, translate, reorder words,
  add the business name, or append qualifiers like "Set", "Combo", "Istimewa", "Special".
{_price_rule}
- Where an item has no supplied description you may write ONE short appetising line,
  but it must not assert facts absent from the data (no cooking times, no ingredient
  lists, no provenance, no awards, no spice levels).
- If CATEGORY values are present, group the items under those categories, in the
  order the categories first appear, each under its own sub-heading."""
        elif not _has_slot_names:
            # Previously gated to ("food", "bakery", "clothing", "general") —
            # which excluded salon and services, the two verticals with the
            # LEAST structured data and therefore the most room to invent. A
            # salon with no supplied items got no instruction at all here, so
            # the model was free to invent both the service list AND a price
            # substitute; that is where the published "Atas permintaan" came
            # from. The honest placeholder now applies to every vertical.
            # Nothing real to show. Ask for an honest placeholder — never let
            # the model fill the gap from the business name (this is exactly
            # how "Kak Ropiah A0 / Set Kak Ropiah A0 / ... Combo / ... Istimewa"
            # reached a live site).
            _ph_label_ms = {
                "menu": "Menu", "service": "Senarai Perkhidmatan", "product": "Senarai Produk",
            }[_noun]
            _ph_label_en = {
                "menu": "Menu", "service": "Service List", "product": "Product List",
            }[_noun]
            _ph_heading = (
                f"{_ph_label_ms} Akan Datang" if language == "ms"
                else f"{_ph_label_en} Coming Soon"
            )
            _ph_body = (
                f"{_ph_label_ms} penuh akan dikemas kini tidak lama lagi. "
                "Hubungi kami untuk pertanyaan."
                if language == "ms" else
                f"Our full {_ph_label_en.lower()} is being updated. Contact us for enquiries."
            )
            menu_data_block = f"""===== NO {_noun.upper()} DATA SUPPLIED — RENDER A PLACEHOLDER =====
The merchant did NOT provide {_noun} items, and none could be read from the description.

- Render the {_noun} section as a clearly-styled PLACEHOLDER: heading "{_ph_heading}",
  one short line of copy ("{_ph_body}"), and the contact/WhatsApp CTA.
- DO NOT invent {_noun} items. DO NOT create item cards.
- NEVER derive an item name from the business name, the tagline, a section label,
  or a heading (e.g. a business called "Warung Kak Ropiah" must NEVER produce items
  named "Kak Ropiah", "Set Kak Ropiah", "Kak Ropiah Combo" or "Kak Ropiah Istimewa").
- DO NOT invent prices, and do NOT substitute a stand-in for a missing price
  such as "Atas permintaan", "Price on request", "Hubungi kami untuk harga",
  "From RM.." or "TBA". Omit the price element entirely instead.
- An empty, honest section is REQUIRED over a fabricated one."""

        else:
            # Photos were supplied or generated and labelled, but the merchant
            # entered NO item data. The labels name the photos; they are not
            # a price list. This is the branch that published "Ayam Goreng
            # Coklat RM12.50" on a merchant who never typed either.
            menu_data_block = f"""===== NO {_noun.upper()} DATA SUPPLIED — PHOTOS ONLY =====
The merchant did NOT enter any {_noun} items or prices. The labelled photos below are
gallery captions, nothing more.
- Show each labelled photo as a captioned gallery tile with its label as the caption.
- DO NOT render a price for any tile — no "RM", no price range, no "from RM..", and no
  substitute wording such as "Atas permintaan" / "Price on request".
- DO NOT add any tile, dish, product or service that is not one of the labelled photos.
- Point customers to the WhatsApp/contact CTA to ask about the full {_noun} and prices."""

        # ---- USER OVERRIDE CONDITIONALS ----
        # An explicit user colour request lifts the matching generic ban
        # (e.g. asking for purple beats the anti-purple-SaaS rule).
        if user_prefs.get("color") == "purple":
            _purple_rule = "- The user explicitly requested a purple theme — commit to it with proper contrast (deep purple on light, light lavender on dark)."
        else:
            _purple_rule = "- FORBIDDEN: purple/violet text or fills on a white or near-white background (low contrast, generic SaaS look)."

        # ---- HERO ----
        # Guided: the seeded hero blueprint is the structure to follow.
        # Designer + concept: the designer composes the hero from the
        # concept (no HTML skeleton at all). Designer without a concept: the
        # blueprint is offered as one proven option, not a mandate.
        _hero_blueprint = ""
        if plan_mode:
            _hero_blueprint = ""  # the hero contract lives in the SECTION STANDARDS block below
        elif designer_mode and concept is not None:
            _hero_pattern = concept.hero_pattern or "your choice"
            _hero_idea = concept.hero_description or "as described in your concept"
            _hero_blueprint = f"""===== HERO (DESIGN IT YOURSELF — pattern from your concept: {_hero_pattern.upper()}) =====
- Compose the hero from your concept: {_hero_idea}
- It MUST carry the full business name "{name}", a tagline grounded in the description, and the primary CTA.
- If a HERO IMAGE URL is listed in the IMAGE section, use it EXACTLY there — it is the strongest asset on the page. With no image, the hero is typography- and colour-led.
- Any kicker/badge text comes ONLY from real business data — never an invented "Est." year, certification, rating or ownership claim.
- On a 375px phone the name, tagline and CTA are visible without scrolling.
"""
        elif hero_variant:
            if designer_mode:
                _hero_heading = "===== HERO REFERENCE (one proven option — design your own hero instead if your direction calls for it) ====="
                _hero_tail = (
                    "- This blueprint is a REFERENCE, not a mandate. A different composition is welcome as long as "
                    "it uses the exact hero image URL (when one is listed), the full business name, a real "
                    "tagline and the primary CTA, and stays legible on a 375px phone.\n"
                )
            else:
                _hero_heading = "===== HERO BLUEPRINT (follow the structure, replace the content) ====="
                _hero_tail = ""
            _hero_blueprint = f"""{_hero_heading}
{hero_variant}

HERO BLUEPRINT RULES:
- Replace EVERY ALL-CAPS placeholder token (BUSINESS_NAME, TAGLINE, TAGLINE_KICKER, HERO_IMAGE_URL, HERO_ALT_TEXT, WHATSAPP_LINK, VIEW_MENU_CTA, SIGNATURE_DISH_NAME, ...) with real content for this business.
- HERO_ALT_TEXT = a short factual description of what the hero photo shows for this business (e.g. "Hidangan nasi campur di kaunter"). Never the literal word "Hero".
- HERO_IMAGE_URL = the exact hero image URL from the IMAGE section of this prompt.
- Drop optional decorative sub-elements (floating cards, kickers) if you have no real content for them — never ship a placeholder.
{_hero_tail}"""

        # ---- MODE FRAMING ----
        # Designer mode reframes every STYLISTIC rule as a house default the
        # designer may override deliberately; every FACT/TECHNICAL rule stays
        # non-negotiable in both modes (they live in their own block below).
        _brief_block = design_brief_block(design_brief)
        if designer_mode:
            _intro = (
                f"{DESIGNER_ROLE_BLOCK}\n\n"
                "Design and build a COMPLETE production-ready single-file HTML website."
            )
            _style_heading = (
                "STUDIO STANDARDS (house defaults — strong starting points; depart from them "
                "DELIBERATELY when the merchant's brief or your concept calls for it)"
            )
            _font_generic_rule = (
                "- Avoid Inter, Roboto, Arial or system-ui as the VISIBLE typeface — they read as "
                "defaults — unless the merchant's brief asks for a plain corporate look."
            )
            _house_rules_preface = (
                "===== HOUSE DEFAULTS (typography sizes, spacing, card patterns, animations) =====\n"
                "Apply these unless your concept or the merchant's brief says otherwise. Whatever you "
                "choose, keep a clear type hierarchy and one consistent spacing rhythm across the page.\n"
            )
        else:
            _intro = "Generate a COMPLETE production-ready HTML website."
            _style_heading = "ART DIRECTION (NON-NEGOTIABLE)"
            _font_generic_rule = "- Do NOT use Inter or Roboto — they read as generic defaults."
            _house_rules_preface = ""

        # ---- LAYOUT ----
        if plan_mode:
            _layout_block = dpb.section_standards_block(
                plan,
                language=language,
                has_whatsapp=has_whatsapp_number and include_whatsapp,
                wa_digits=wa_digits,
                address=(str(location_address).strip() if location_address and str(location_address).strip() else None),
                hours=opening_hours,
                include_maps=include_maps,
                include_contact_form=include_contact_form,
                include_social=include_social,
                socials=social_media if isinstance(social_media, dict) else None,
                item_count=len(_supplied_items),
                has_item_images=bool(_supplied_items) and image_choice != "none" and (
                    bool(user_images) or bool(images)
                ),
                show_prices=show_prices,
                gallery_count=gallery_count,
                hero_video=hero_video,
                payment_methods=payment_methods or [],
                deterministic_menu=_deterministic_menu,
            )
            _flex_block = dpb.ANTI_TEMPLATE_RULES + "\n" + dpb.QUALITY_FLOOR_RULES
        elif designer_mode:
            if concept is not None:
                _layout_block = f"""===== PAGE PLAN (from your concept — build these sections in this order) =====
{concept.section_checklist()}

REQUIRED CONTENT (must exist somewhere on the page, whatever the plan): hero (first); the offerings section rendered from the merchant {_noun} data in this prompt; an about/story section; a contact/order section; footer (last).
Reference only — the house layout for a {detected_biz_type} business, in case a section in your plan wants a proven structure:
{layout}"""
            else:
                _layout_block = f"""===== {layout} =====

(For this build the structure above is a REFERENCE checklist, not a mandate: every listed CONTENT must exist on the page, but you own the order, grouping and composition of the middle sections.)"""
            _flex_block = """LAYOUT OWNERSHIP:
- Hero FIRST and footer LAST are fixed. Everything between is yours: reorder, merge, split, add a section that serves this business, drop a reference section that has no real content behind it.
- Compose for rhythm: vary alignment and structure between sections — a split, a full-bleed band, an editorial stack, a plain list, a bento grid — never a page of identical centered card grids.
- Alternate section backgrounds with intent (page → surface → tint → one strong colour band) so the page has a visible beat when scrolled."""
        else:
            _layout_block = f"===== {layout} ====="
            _flex_block = """LAYOUT FLEXIBILITY (design freedom within the checklist):
- The layout above is the required CONTENT checklist — every listed section's content must exist on the page.
- Hero FIRST and footer LAST are fixed. You MAY reorder the middle sections, merge two small ones, or add ONE extra tasteful section when it serves the design personality.
- Create section rhythm: alternate backgrounds (page background → surface → a subtle accent tint), and include ONE full-width band in the primary colour (CTA or signature highlight) with white text.
- Do NOT make every section centered text over a grid of identical cards — vary alignment and structure between sections."""

        # ---- CLOSING FREEDOM ----
        if plan_mode:
            _freedom_block = f"""===== PRECEDENCE (when instructions conflict) =====
1. NON-NEGOTIABLE rules: real business data only, exact image URLs, WhatsApp/phone rules, language, mobile responsiveness, free Font Awesome icons, fonts loaded in the HEAD.
2. The DESIGN PLAN above and the merchant's explicit picks it encodes (theme, style, brief, feature toggles). You may not change its palette, fonts, hero treatment, signature element or section list.
3. The ANTI-TEMPLATE RULES and SECTION STANDARDS.
4. Everything else — composition inside each section, copy tone, hover states, the exact shape of the signature element — is yours: build it the way a senior designer would for {name} specifically. One strong idea executed with craft."""
        elif designer_mode:
            _freedom_block = f"""{PRECEDENCE_BLOCK}

===== CREATIVE OWNERSHIP =====
You are not filling a template. Layout, composition, hierarchy, colour usage, decorative details, hover states, section backgrounds, copy tone and personality are your decisions — make them the way a senior designer would for {name} specifically, after studying this exact business. Avoid the generic AI-site look: no endless rows of three identical cards, no every-section-centered monotony, no decoration without purpose. One strong idea executed with craft beats ten safe ones. Surprise us — within the NON-NEGOTIABLE rules."""
        else:
            _freedom_block = f"""===== CREATIVE FREEDOM =====
Everything not covered by a hard rule above is yours: micro-layout, decorative details, hover states, section backgrounds, copy tone and personality. Make the site feel INDIVIDUALLY DESIGNED for {name} — like a designer studied this exact business — not assembled from a template. Avoid the generic AI-site look: no endless rows of three identical cards, no every-section-centered monotony. Surprise us — within the rules."""

        # ---- HEAD / BEFORE-BODY CONTRACT ----
        if plan_mode:
            _head_block = dpb.head_block(
                plan, fonts["cdn_link"], tw_config, palette, _accent_fill, _accent_strong,
                fonts["body"], fonts["body_fallback"],
            )
        else:
            _head_block = f"""===== HEAD SECTION (MUST INCLUDE ALL) =====
{fonts['cdn_link']}
<link href="https://unpkg.com/aos@2.3.4/dist/aos.css" rel="stylesheet">
<script src="https://cdn.tailwindcss.com"></script>
{tw_config}
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
<style>
html {{ scroll-behavior: smooth; }}
:root {{ --bg-color: {palette['background']}; --surface-color: {palette['surface']}; --text-color: {palette['text']}; --text-muted-color: {palette['text_muted']}; --accent-color: {_accent_fill}; --accent-strong: {_accent_strong}; }}
body {{ background-color: var(--bg-color); font-family: '{fonts['body']}', {fonts['body_fallback']}; }}
</style>

===== BEFORE </body> (MUST INCLUDE) =====
<script src="https://unpkg.com/aos@2.3.4/dist/aos.js"></script>
<script>AOS.init({{ duration: 800, once: true, offset: 100 }}); document.documentElement.classList.add('aos-initialized');</script>
"""

        if plan_mode:
            _house_type_block = """LAYOUT RHYTHM — from the plan's layout notes. Alternate section backgrounds with intent (page → surface → one strong band) so the page has a visible beat; vary alignment between sections; never a page of identical centred grids."""
            _house_colour_block = f"""COLOUR — the plan's palette only. accent ({_accent_fill}) for buttons, prices and the signature element; accent_2 for fills, badges and ONE band; everything else neutral. ACCENT AS TEXT (non-negotiable): any TEXT in an accent colour uses var(--accent-strong) ({_accent_strong}) so it clears 4.5:1.
{_purple_rule}"""
            _house_depth_block = """DEPTH — flat by default. Shadows only on the menu/product tiles (one soft shadow, shadow-md) and on the sticky nav. No shadow on about, location, story or contact blocks — they are open layouts."""
        else:
            _house_type_block = """TYPE SCALE — use a clear modular scale, never ad-hoc sizes. Keep a strict hierarchy, at most these five steps:
- Display/hero: 48-72px (3rem-4.5rem), font-bold, tracking-tight, tight leading — prefer FLUID sizing via clamp(), e.g. style="font-size: clamp(2.5rem, 6vw, 4.5rem)"
- H2 section heading: 32-40px (2rem-2.5rem), font-bold
- H3 card/title: 20-24px (1.25rem-1.5rem), font-semibold
- Body: 16-18px (1rem-1.125rem), leading-relaxed
- Caption/meta: 13-14px, muted colour"""
            _house_colour_block = f"""COLOUR — ONE dominant colour + ONE accent only:
- Pick a single dominant brand colour for primary surfaces and CTAs.
- Use exactly one accent colour for small highlights (badges, links, details).
- Everything else stays neutral: background, surface, text, borders.
- Do NOT spread 3+ saturated colours across the page.
- ACCENT AS TEXT (accessibility, non-negotiable): --accent-color ({_accent_fill}) is a FILL — badges, rules, highlight blocks. Any TEXT set in the accent colour (eyebrow/kicker labels such as "WARISAN KAMI", small-caps section labels, links, prices) MUST use var(--accent-strong) ({_accent_strong}), which is the same hue darkened/lightened to clear 4.5:1 on this page's background and surface. Accent-coloured text at the fill value is unreadable and will be rejected.
{_purple_rule}"""
            _house_depth_block = """DEPTH and SHADOWS:
- Create depth with layered soft shadows (shadow-lg / shadow-xl), subtle borders, and slight elevation on hover.
- Cards lift on hover. Avoid flat, borderless boxes that blend into the background."""

        # ---- ASSEMBLE PROMPT ----
        return f"""{_intro}

BUSINESS: {name}
DESCRIPTION: {desc}
BUSINESS TYPE: {detected_biz_type.upper()}
STYLE: {style.upper()}
COLOR MODE: {color_mode.upper()}
TARGET LANGUAGE: {"BAHASA MALAYSIA" if language == "ms" else "ENGLISH"}
DESIGN MODE: {"TWO-PASS — build the DESIGN PLAN below exactly" if plan_mode else ("SENIOR DESIGNER — you own the visual design" if designer_mode else "GUIDED — follow the design system")}

{_head_block}

{_brief_block}

===== DESIGN SYSTEM =====

{user_design_block}

{personality_block}

===== {_style_heading} =====
{_house_type_block}

{_house_colour_block}

TYPOGRAPHY — fonts (FONT LOCK, non-negotiable):
{_font_generic_rule}
- Use ONLY the heading/body fonts provided in the HEAD section above.
- Do NOT add any other <link> to fonts.googleapis.com — the only font <link> allowed is the one already in the HEAD section.
- NEVER write font-family: Inter, Roboto, or system-ui anywhere — not in <style>, not in the Tailwind config, not in inline styles, not in class names. The page's base font is already set; do not override it.

SPACING — strict 8px system:
- Every margin, padding and gap is a multiple of 8px (8 / 16 / 24 / 32 / 48 / 64 / 96).
- Generous, consistent section rhythm — never cramped.

{_house_depth_block}

===== INTEGRITY & TECHNICAL RULES (NON-NEGOTIABLE IN EVERY MODE) =====
STAT / NUMBERS ROWS (hero mini-stats, stats bar) MUST NEVER OVERLAP:
- Every stat cell MUST carry min-w-0 and its label MUST carry break-words.
- Stat labels use a small size (text-xs md:text-sm); Malay words are long ("Berpatutan", "Perkhidmatan") — the label must wrap inside its own column, never collide with the neighbouring one.
- Prefer: <div class="grid grid-cols-3 gap-4"><div class="min-w-0 text-center"><div class="text-2xl md:text-3xl font-bold">…</div><div class="text-xs md:text-sm break-words">Label</div></div>…</div>

STAT / BADGE NUMBERS MUST BE REAL (NON-NEGOTIABLE):
- EVERY number in a stat block, badge, or headline must come from the business data above. If it was not supplied, it does not go on the page.
- FORBIDDEN unless supplied: years in business ("15+ Tahun", "Sejak 2010"), customer/order counts ("1000+ Pelanggan"), ratings and review counts ("4.9★", "200 ulasan"), awards, staff counts, delivery times.
- NEVER pad a fixed-slot layout with a filler metric. Counting things already visible on the page is padding — "2 Signature Lauk", "4 Menu Pilihan", "3 Perkhidmatan" are all FORBIDDEN.
- If you cannot fill a 3-up stat row from real data, RENDER FEWER CELLS (two, or one) or omit the row entirely. A 2-column grid of real facts beats a 3-column grid with one invented number.
- Safe non-numeric stat labels when little data exists: "Masakan Rumah", "Tempahan WhatsApp", "Halal" (only if stated) — descriptive, not quantified.

RELATIONSHIPS AND PROVENANCE MUST BE EXACT:
- Copy family relationships, origins and history EXACTLY as the business data states them. Do NOT substitute a different relative or a warmer-sounding one: "resipi arwah ibu" (late mother) must never become "nenek" (grandmother), "warisan keluarga", or "resipi turun-temurun".
- Do NOT invent a founding story, a generation count, a hometown, or a family lineage that was not provided.
- Describe a dish only as the data describes it. Do NOT assert a flavour profile, cooking method, spice level or ingredient list you were not given — "gulai nangka" is not "asam manis" unless the data says so. When unsure, write an appetising line that makes no factual claim.

IMAGE ALT TEXT (accessibility + SEO):
- EVERY <img> needs a descriptive alt describing what the photo SHOWS.
- A menu/product card's alt is that item's real name, optionally with context ("Nasi Campur Biasa"), never a generic label and never a made-up product.
- Purely decorative images use alt="" (empty), never a filler word.
- FORBIDDEN alt values: "Hero", "Image", "Photo", "Gambar", "img", the file name, or a placeholder token.

IMAGE REUSE — EACH PHOTO APPEARS ONCE:
- Hero, about/story, and every menu/product/gallery card draw from ONE shared pool of the exact URLs listed in the image section.
- Use each URL AT MOST ONCE on the entire page. The hero image is for the page header ONLY — never reuse it in an about section or as a menu card.
- If a section (about image, gallery, portfolio) has no UNUSED image left, OMIT that image or the whole section. Repeating a photo reads as broken; a text-only about section does not.
- An about/story section with no photo is TWO columns of text (two short paragraphs, then three short facts from the description as a list) — never a copy of the hero's sticker, badge or signature label standing in for the photo.
- A signature sticker / badge / label ("Set Panglima") appears AT MOST ONCE on the page, in the hero.

CARDS MUST STAY READABLE EVEN IF AN IMAGE FAILS:
- Every card has its own solid surface background and padding. Never place text directly on an image without a background layer.
- If a card image fails to load, the card must remain legible — real text colour on the surface, never white text on a white background.
- Give every img a neutral background colour and a fixed aspect ratio so a missing image leaves a clean placeholder block instead of collapsed or overlapping layout.

ICONS — Font Awesome FREE 6.x ONLY (non-negotiable):
- Only the Font Awesome FREE stylesheet is loaded (6.4.0 all.min.css). Use ONLY free solid (fa-solid / fas) and free brand (fa-brands / fab) glyphs.
- NEVER use Pro-only or Pro-tier icons — they render as blank squares. Examples of FORBIDDEN Pro icons: fa-pot-food, fa-pan-frying, fa-plate-utensils, fa-burger-soda, fa-salad, fa-bowl-chopsticks. When unsure whether an icon is free, DO NOT use it.
{icon_glyph_guidance}

BRAND / LOGO (non-negotiable):
{_logo_rule}
- The logo and footer brand text MUST be the FULL business name exactly: "{name}".
- NEVER truncate the name to a single word or a fragment (e.g. do NOT render "kedai." for "Kedai Tomyam"). A styled dot or accent colour is allowed only AFTER the complete name.

FOOTER:
- Render the copyright year DYNAMICALLY, never a hardcoded year. Use EXACTLY this — document.write() blocks the HTML parser while it runs, so it must not appear anywhere on the page:
  &copy; <span id="binaapp-year"></span> {name}
  and before </body>: <script>document.getElementById('binaapp-year').textContent=new Date().getFullYear()</script>

{_house_rules_preface}
{typography}

{design_patterns}

{animations}

{dark_mode_section}

{style_note}

{_hero_blueprint}

{trust_signals_block}

{menu_data_block}

{_layout_block}

{_flex_block}

===== {image_section} =====

{widget_context_block}

===== CONTENT RULES =====
ABSOLUTELY FORBIDDEN:
❌ via.placeholder.com, placeholder.com, example.com
❌ [PLACEHOLDER] or any [ ] brackets
❌ Any invented facts, phone numbers, addresses, awards

MUST WRITE REAL CONTENT:
✅ Real business name: {name}
✅ Real catchy tagline based on description
✅ Real about section (2-3 sentences)
✅ Real service names and descriptions (3-4 services)
✅ Real contact message
{_wa_content_line}
{address_line}
{hours_line}
{_poster_rule}
🚫 DO NOT invent phone numbers, addresses, cities, awards, or opening hours

{wa_rules}

{ecommerce_section}

===== {language_instruction} =====

TECHNICAL:
- Single complete HTML file
- Mobile responsive (critical!)
- Use font-heading for all headings, font-body for all body text
- Use the primary, secondary, accent, surface colors from tailwind.config

MOBILE & POLISH (NON-NEGOTIABLE):
- The sticky nav MUST have a working mobile menu: a hamburger button below the md breakpoint that toggles a slide-down panel with the nav links (simple JS class toggle). NEVER leave phone users with no navigation.
- The mobile panel MUST end with the same WhatsApp / order CTA the desktop nav shows (full-width button) — phone users open that panel, not the desktop bar.
- Add to the <style> block: html {{ scroll-padding-top: 5rem; }} so anchor jumps never hide section headings under the sticky nav.
- Every <img> EXCEPT the hero image gets loading="lazy".
- Hero and section headings get style="text-wrap: balance" (combine with the clamp() font-size where used).
- Keyboard focus must stay visible — never add outline-none without a :focus-visible replacement.
- Icon-only links (social icons, WhatsApp float) need aria-label attributes.

{_freedom_block}

Generate ONLY the complete HTML code. No explanations. No markdown. Just pure HTML."""

    # System prompt for the GLM HTML call, structured as GOAL → HARD RULES →
    # FREEDOM: one objective, a short checkable rule list (every rule is
    # verifiable, none stylistic), then explicit creative freedom for
    # everything else. Assembled per-call: GOAL + rules 1-4 + ONE image rule
    # (rule 5) chosen by image availability (GLM is single-shot, so the
    # pipeline must tell it up front which world it's in) + rules 6-8 +
    # FREEDOM.
    _GLM_PROMPT_GOAL = (
        "GOAL: Produce a complete, production-ready, single-file HTML website "
        "for this Malaysian business that a paying merchant would be proud to "
        "publish.\n\n"
    )
    _GLM_PROMPT_RULES_HEAD = (
        "HARD RULES — every one must be satisfied:\n"
        "1. Output ONLY raw HTML starting with <!DOCTYPE html> — the first "
        "character of your reply is '<'. No preamble, no explanations, no "
        "markdown fences.\n"
        "2. Include at minimum these sections: hero, menu highlights (or "
        "services), about, location, and an order CTA. Always end the page "
        "with the order CTA. Never omit the required sections.\n"
        "3. All headings, taglines and menu/dish descriptions in natural "
        "Malaysian Malay/Manglish with local mamak/F&B terms, unless the "
        "business context is clearly English-market. Prices in RM. Warm "
        "local tone, not corporate English.\n"
        "4. Use ONLY the real business data provided in the prompt (name, "
        "address, phone, hours, menu items, prices). NEVER invent founder "
        "names, phone numbers, addresses, ratings, review counts, awards, or "
        "statistics that were not supplied. NEVER invent religious or "
        "ownership identity claims (e.g. 'Pengusaha Muslim', 'Muslim-owned', "
        "'Milik Muslim', 'Bumiputera'), halal status or ANY certification "
        "(Halal, JAKIM, HACCP, ISO), establishment years ('Est. 20XX', "
        "'Sejak 19XX', 'Established 20XX'), or dietary claims "
        "(vegetarian-certified, pork-free, 'no pork no lard', 'tanpa babi'). "
        "These may appear ONLY if the exact claim is present in the provided "
        "business data. If a detail was not provided, omit that content "
        "rather than fabricate it.\n"
        "4b. NEVER pad a fixed-slot layout with an invented metric. Every "
        "number in a stat block or badge must come from the supplied data; "
        "counting things already on the page ('2 Signature Lauk', '4 Menu "
        "Pilihan') is padding and is forbidden. If a 3-up stat row cannot be "
        "filled from real data, render fewer cells or omit the row. Copy "
        "family relationships and provenance EXACTLY as supplied (a 'late "
        "mother' recipe must not become a grandmother's), and never assert a "
        "flavour profile, cooking method or ingredient you were not given.\n"
    )
    # Rule 5, images-available branch: the PHOTO_SLOT contract. GLM outputs
    # PHOTO_SLOT_N tokens which _replace_photo_slots() then binds to the real
    # Cloudinary/Stability URLs deterministically — same boundary where the
    # DeepSeek pipeline's exact-URL instructions get enforced.
    _GLM_PHOTO_SLOT_CLAUSE = (
        "5. For ALL images use exactly src='PHOTO_SLOT_1', "
        "src='PHOTO_SLOT_2', ... in order of appearance — never invent image "
        "URLs.\n"
    )
    # Rule 5, no-images branch: photo-less design mode. Without this,
    # PHOTO_SLOT tokens resolve to empty URLs and the image safety net paints
    # grey fallback blocks — a bare, broken-looking site. Deliberately avoids
    # the literal token name so the model never sees it in this mode.
    _GLM_NO_PHOTO_CLAUSE = (
        "5. No photographs are available for this site. Build a polished, "
        "typography-led design: use bold headings, color blocks, gradients, "
        "generous whitespace, icon accents, and strong layout to create "
        "visual interest. Do NOT use any <img> tags, do NOT use "
        "background-image: url(...) with photo URLs, and do NOT use any "
        "placeholder photo tokens. The page must look complete and "
        "intentional without any photographs — like a clean modern brand "
        "site.\n"
    )
    _GLM_PROMPT_RULES_TAIL = (
        "6. Mobile-first responsive: nothing may overflow horizontally on a "
        "375px-wide screen.\n"
        "7. Every navigation anchor must point to a section id that exists "
        "in the page.\n"
        "8. No external JS/CSS beyond what the prompt's HTML skeleton "
        "already loads (Tailwind CDN, AOS, Font Awesome, Google Fonts).\n\n"
    )
    _GLM_PROMPT_FREEDOM = (
        "FREEDOM: Everything not covered by the hard rules is yours — colour "
        "palette, typography pairing, layout patterns, section order (except "
        "the order CTA last), animations, section backgrounds, copy tone and "
        "personality — and you may add tasteful extra sections or design "
        "flourishes. Make the site feel individually designed, not "
        "templated. Surprise us — within the rules."
    )
    # Two-pass mode: the DESIGN PLAN in the prompt is binding, and the
    # anti-template rules are checked by a linter after generation.
    _GLM_PROMPT_PLAN_CLAUSE = (
        "DESIGN PLAN: the prompt carries a validated DESIGN PLAN (direction, "
        "palette, fonts, hero treatment, one signature element, one motion "
        "moment, section list) plus ANTI-TEMPLATE RULES and SECTION "
        "STANDARDS. Build exactly that plan. Do not change its palette, "
        "fonts, hero treatment, signature element or section list, do not "
        "load AOS or add data-aos attributes, and do not decorate headlines. "
        "Everything the plan leaves open — composition inside each section, "
        "copy tone, hover states — is yours to design for this business."
    )
    # Senior Designer mode wrappers around the same GOAL → RULES → FREEDOM
    # core (the rules are byte-identical, so the design reviewer, which is
    # composed from the same fragments, stays in sync). The role preface
    # sets the posture; the tail states the precedence ladder so a
    # merchant's brief beats the house defaults but never a hard rule.
    _GLM_PROMPT_DESIGNER_ROLE = (
        "ROLE: You are the senior designer at a boutique web studio, "
        "building this site for a paying Malaysian merchant. You own the "
        "visual design completely — composition, hierarchy, typography, "
        "colour, rhythm, detail — and you design for THIS business, never "
        "from a template.\n\n"
    )
    _GLM_PROMPT_DESIGNER_TAIL = (
        "\n\nPRECEDENCE: when instructions in the brief conflict, the hard "
        "rules win, then the merchant's explicit design brief and picks "
        "(colour theme, light/dark, chosen style), then your own design "
        "concept, then the studio's house defaults (type scale, spacing, "
        "card patterns) — which are strong starting points you may depart "
        "from deliberately. Deliver the merchant's brief visibly, on the "
        "first scroll."
    )
    # Back-compat alias: the has-images composition (previous single-string form).
    _GLM_HTML_SYSTEM_PROMPT = (
        _GLM_PROMPT_GOAL
        + _GLM_PROMPT_RULES_HEAD
        + _GLM_PHOTO_SLOT_CLAUSE
        + _GLM_PROMPT_RULES_TAIL
        + _GLM_PROMPT_FREEDOM
    )

    # src="PHOTO_SLOT_3" / src='PHOTO_SLOT_3' (either quote style).
    _PHOTO_SLOT_SRC_RE = re.compile(r"""(src=["'])PHOTO_SLOT_(\d+)(["'])""", re.IGNORECASE)
    # Any leftover bare token (e.g. inside CSS url(PHOTO_SLOT_1)).
    _PHOTO_SLOT_BARE_RE = re.compile(r"PHOTO_SLOT_(\d+)", re.IGNORECASE)

    @staticmethod
    def _ordered_prompt_image_urls(image_urls: Dict) -> List[str]:
        """Flatten the prompt's image_urls dict into PHOTO_SLOT order:
        hero first (slot 1), then gallery1..4 — the order the images are
        presented to the model in the prompt."""
        ordered: List[str] = []
        if image_urls.get("hero"):
            ordered.append(image_urls["hero"])
        for i in range(1, 5):
            u = image_urls.get(f"gallery{i}")
            if u:
                ordered.append(u)
        return ordered

    # `thinking` values tried, in order, until the model stops rejecting one.
    #
    # There is no single value that works across GLM models. glm-5.3 requires
    # reasoning to be ON and answers `disabled` with a hard 400 ("This model
    # always engages in thinking and cannot be disabled; please use low, high,
    # or max"), which killed every GLM call in ~0.5s and sent all traffic to
    # the DeepSeek fallback. Older models need `disabled`, or reasoning eats
    # the whole output budget and the content comes back empty.
    #
    # `low` first: it satisfies the models that demand reasoning while keeping
    # the least of the output budget away from the HTML. Then `disabled` for
    # models that accept it, then no field at all so an unknown future
    # contract degrades to the provider default instead of a hard failure.
    # GLM_THINKING_TYPE overrides the first rung from the environment.
    _GLM_THINKING_LADDER = (
        {"type": os.getenv("GLM_THINKING_TYPE", "low").strip().lower()},
        {"type": "disabled"},
        None,
    )

    # glm-5.4 changed the contract again: `thinking.type` only accepts
    # `enabled` (both `low` and `disabled` are a hard 400) and the depth
    # moved to a separate `reasoning_effort` field (low | high | max). The
    # ladder above therefore cost glm-5.4 two rejected round trips per call
    # before it ran, unsteered, on the provider default. For the models
    # named here the documented contract is tried FIRST; the older rungs
    # stay behind it so a future change degrades instead of failing.
    # GLM_EFFORT_MODELS (comma-separated model-name prefixes) and
    # GLM_REASONING_EFFORT (the default depth: low) are env-overridable.
    _GLM_EFFORT_MODEL_PREFIXES = tuple(
        p.strip().lower() for p in os.getenv("GLM_EFFORT_MODELS", "glm-5.4").split(",") if p.strip()
    )
    _GLM_REASONING_EFFORTS = ("low", "high", "max")
    _GLM_DEFAULT_REASONING_EFFORT = os.getenv("GLM_REASONING_EFFORT", "low").strip().lower()

    @classmethod
    def _glm_request_ladder(cls, model: str, reasoning_effort: Optional[str] = None) -> List[Dict[str, Any]]:
        """The request-body fragments to try, in order, for ``model``: each
        is merged into the body after `thinking` and `reasoning_effort`
        are cleared, so a rung never inherits the previous rung's fields."""
        rungs: List[Dict[str, Any]] = []
        name = str(model or "").strip().lower()
        if any(name.startswith(prefix) for prefix in cls._GLM_EFFORT_MODEL_PREFIXES):
            effort = str(reasoning_effort or cls._GLM_DEFAULT_REASONING_EFFORT or "low").strip().lower()
            if effort not in cls._GLM_REASONING_EFFORTS:
                effort = "low"
            rungs.append({"thinking": {"type": "enabled"}, "reasoning_effort": effort})
        for thinking in cls._GLM_THINKING_LADDER:
            rungs.append({} if thinking is None else {"thinking": thinking})
        return rungs

    @staticmethod
    def _is_thinking_rejection(response) -> bool:
        """True when a 400 is about the `thinking` / `reasoning_effort`
        fields specifically.

        Keeps the ladder from swallowing unrelated 400s (bad model name,
        oversized prompt) — those should surface on the first attempt rather
        than being retried down every rung.
        """
        try:
            text = (response.text or "").lower()
            return "thinking" in text or "reasoning" in text
        except Exception:
            return False

    def _replace_photo_slots(self, html: str, ordered_urls: List[str]) -> str:
        """Deterministically bind GLM's PHOTO_SLOT_N tokens to real image URLs.

        PHOTO_SLOT_1 → first URL, PHOTO_SLOT_2 → second, etc. A slot number
        beyond the available URLs reuses the last URL rather than 404ing.
        With no URLs at all (image_choice='none'), src attributes are emptied
        so the existing _fix_broken_image_urls final safety net fills them
        with context-appropriate fallbacks — same net that catches src=""
        from the DeepSeek path. No-op when GLM used the exact URLs directly.
        """
        if not html or "PHOTO_SLOT_" not in html.upper():
            return html

        def _url_for(n: int) -> Optional[str]:
            if not ordered_urls:
                return None
            if 1 <= n <= len(ordered_urls):
                return ordered_urls[n - 1]
            return ordered_urls[-1]

        replaced = 0

        def _sub_src(m):
            nonlocal replaced
            replaced += 1
            url = _url_for(int(m.group(2)))
            # Empty src → picked up by _fix_broken_image_urls downstream.
            return f"{m.group(1)}{url or ''}{m.group(3)}"

        html = self._PHOTO_SLOT_SRC_RE.sub(_sub_src, html)

        def _sub_bare(m):
            nonlocal replaced
            replaced += 1
            return _url_for(int(m.group(1))) or ""

        html = self._PHOTO_SLOT_BARE_RE.sub(_sub_bare, html)
        if replaced:
            logger.info(
                f"🟣 GLM: bound {replaced} PHOTO_SLOT token(s) to "
                f"{len(ordered_urls)} available image URL(s)"
            )
        return html

    async def _call_glm(
        self,
        prompt: str,
        temperature: float = 0.2,
        model: Optional[str] = None,
        has_images: bool = True,
        designer_mode: bool = False,
        system_prompt: Optional[str] = None,
        plan_mode: bool = False,
        max_tokens: Optional[int] = None,
        reasoning_effort: Optional[str] = None,
        expect_html: bool = True,
    ) -> Optional[str]:
        """Call GLM (Z.ai) API. Mirrors _call_deepseek: same signature (plus
        has_images), same return shape, same _last_api_call truncation
        tracking and headroom logging.

        has_images selects the system-prompt image clause: True (default,
        preserves prior behaviour) applies the PHOTO_SLOT contract; False
        applies the no-photo typography-led design instruction instead —
        callers pass bool(ordered image URLs) so a generation with no real
        images never emits <img> tags pointing nowhere.

        GLM-specific differences:

        - Request body carries a `thinking` field, negotiated against the
          model at call time (see _GLM_THINKING_LADDER). Some GLM models
          require reasoning to be on and reject `disabled` with a hard 400;
          others need `disabled` or the whole output budget goes to reasoning
          and the content comes back empty. Neither value works everywhere,
          so a thinking-related 400 retries down the ladder instead of
          failing the call. For glm-5.4 the ladder opens with the documented
          contract: `thinking: {type: enabled}` + `reasoning_effort`
          (``reasoning_effort`` here, else GLM_REASONING_EFFORT).
        - Any preamble before the first '<' is stripped (GLM sometimes adds
          explanation text before the HTML despite instructions). Callers
          that asked for JSON pass ``expect_html=False``: a JSON reply has
          no markup to find, and one that quotes a tag must not be cut at it.
        - Empty/whitespace-only content returns None so the fallback chain
          proceeds to DeepSeek.
        """
        # Reset per-call API state — see _call_qwen for rationale.
        self._last_api_call = {"provider": "glm", "finish_reason": None, "truncated": False}
        if not self.zai_api_key:
            logger.warning("❌ ZAI_API_KEY not configured")
            return None

        chosen_model = model or self.zai_model
        chosen_max_tokens = max_tokens or AI_GLM_MAX_TOKENS
        if system_prompt is None:
            system_prompt = (
                (self._GLM_PROMPT_DESIGNER_ROLE if designer_mode else "")
                + self._GLM_PROMPT_GOAL
                + self._GLM_PROMPT_RULES_HEAD
                + (self._GLM_PHOTO_SLOT_CLAUSE if has_images else self._GLM_NO_PHOTO_CLAUSE)
                + self._GLM_PROMPT_RULES_TAIL
                + (self._GLM_PROMPT_PLAN_CLAUSE if plan_mode else self._GLM_PROMPT_FREEDOM)
                + (self._GLM_PROMPT_DESIGNER_TAIL if designer_mode else "")
                + "\n\n" + HTML_OUTPUT_BUDGET_PROMPT
            )
        try:
            logger.info(
                f"🟣 Calling GLM (Z.ai) API ({chosen_model})... "
                f"(prompt length: {len(prompt)} chars, "
                f"image mode: {'photo-slots' if has_images else 'no-photo'})"
            )
            # Client timeout tracks the GLM budget (+30s grace), same pattern
            # as _call_deepseek's primary-budget+30 — the outer wait_for at
            # AI_GLM_TIMEOUT_SECONDS is the effective bound either way.
            body = {
                "model": chosen_model,
                "messages": [
                    {
                        "role": "system",
                        "content": system_prompt,
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": temperature,
                "max_tokens": chosen_max_tokens,
            }
            async with httpx.AsyncClient(timeout=AI_GLM_TIMEOUT_SECONDS + 30) as client:
                headers = {
                    "Authorization": f"Bearer {self.zai_api_key}",
                    "Content-Type": "application/json",
                }
                # Negotiate the `thinking` contract with the model rather than
                # assuming one. glm-5.3 rejects `disabled` outright:
                #   400 {"code":"1210","message":"This model always engages in
                #   thinking and cannot be disabled; please use low, high, or max"}
                # That 400 used to end the call in half a second, so every
                # generation silently fell through to DeepSeek and GLM never
                # produced a single page. Walking the ladder keeps older models
                # (which need `disabled` to avoid burning the budget on
                # reasoning) working too.
                r = None
                ladder = self._glm_request_ladder(chosen_model, reasoning_effort)
                for i, rung in enumerate(ladder):
                    body.pop("thinking", None)
                    body.pop("reasoning_effort", None)
                    body.update(rung)
                    r = await client.post(
                        f"{self.zai_base_url}/chat/completions",
                        headers=headers, json=body,
                    )
                    if not (r.status_code == 400 and self._is_thinking_rejection(r)):
                        break
                    _next = ladder[i + 1:i + 2]
                    logger.warning(
                        f"🟣 GLM rejected {rung or 'no thinking field'} (400) — "
                        + (f"retrying with {_next[0] or 'no thinking field'}" if _next
                           else "no options left on the ladder")
                    )
                if r.status_code == 200:
                    payload = r.json()
                    choice = (payload.get("choices") or [{}])[0]
                    content = (choice.get("message") or {}).get("content", "") or ""
                    finish_reason = choice.get("finish_reason") or "unknown"
                    usage = payload.get("usage") or {}
                    completion_tokens = usage.get("completion_tokens")
                    logger.info(
                        f"🟣 GLM ✅ Generated {len(content)} chars "
                        f"(finish_reason={finish_reason}, completion_tokens={completion_tokens})"
                    )
                    # Output-cap headroom logging — same rationale as DeepSeek:
                    # near-cap completions signal the cap may need raising.
                    if completion_tokens is not None:
                        _pct = completion_tokens / chosen_max_tokens * 100
                        logger.info(
                            f"🟣 GLM output usage: {completion_tokens}/{chosen_max_tokens} "
                            f"tokens ({_pct:.0f}% of cap)"
                        )
                    truncated_at_api = finish_reason in self._TRUNCATED_FINISH_REASONS
                    self._last_api_call = {
                        "provider": "glm",
                        "finish_reason": finish_reason,
                        "truncated": truncated_at_api,
                    }
                    if truncated_at_api:
                        logger.error(
                            f"🚨 GLM hit output cap (finish_reason={finish_reason}, "
                            f"max_tokens={chosen_max_tokens}). Response was truncated at generation time."
                        )
                    # GLM sometimes prepends explanation text before the HTML
                    # despite instructions — slice from the first '<'.
                    if expect_html:
                        i = content.find("<")
                        if i > 0:
                            logger.info(f"🟣 GLM: stripped {i} chars of preamble before first '<'")
                        content = content[i:] if i >= 0 else content
                    # Empty/whitespace-only content is a failure — return None
                    # so the caller falls through to DeepSeek.
                    if not content.strip():
                        logger.error("🟣 GLM ❌ Empty content — treating as failure (fallback to DeepSeek)")
                        return None
                    return content
                else:
                    try:
                        error_body = r.text[:500]
                    except Exception:
                        error_body = "(unable to read response)"
                    logger.error(f"🟣 GLM ❌ Status {r.status_code}: {error_body}")
        except httpx.TimeoutException as e:
            logger.error(f"🟣 GLM ❌ Timeout: {e}")
        except httpx.ConnectError as e:
            logger.error(f"🟣 GLM ❌ Connection error: {e}")
        except Exception as e:
            logger.error(f"🟣 GLM ❌ Exception: {e}")
        return None

    # Reviewer prompt for the premium design critique loop. The rule list is
    # composed from the SAME _GLM_PROMPT_* fragments the generator saw, so the
    # reviewer can never drift out of sync with the generation contract.
    _DESIGN_REVIEW_INSTRUCTIONS = (
        "You are a strict website design reviewer for a Malaysian small-"
        "business website builder. You will receive the full HTML of a "
        "generated single-file website. Check it against every HARD RULE "
        "below, then suggest at most 5 specific, actionable design "
        "improvements (visual hierarchy, spacing, colour restraint, "
        "typography, section flow). Do NOT suggest changing business facts, "
        "prices, or order/checkout behaviour.\n\n"
        "SENSITIVE-CLAIM CHECK (part of rule 4): flag as a violation ANY "
        "religious or ownership identity claim ('Pengusaha Muslim', "
        "'Muslim-owned', 'Milik Muslim', 'Bumiputera'), halal status or "
        "certification (Halal, JAKIM, HACCP, ISO), establishment year "
        "('Est. 20XX', 'Sejak 19XX', 'Established 20XX'), or dietary claim "
        "(vegetarian-certified, pork-free, 'no pork no lard', 'tanpa babi') "
        "that is not part of the provided business data.\n\n"
        "Respond with ONLY a JSON object, no markdown fences, in exactly "
        "this shape:\n"
        '{"pass": true|false, "violations": ["rule N: what is violated"], '
        '"improvements": ["specific actionable fix", ...]}\n'
        '"pass" is true only when there are no rule violations. '
        '"improvements" has at most 5 entries.\n\n'
    )

    def _build_design_review_prompt(
        self, has_images: bool = True, design_brief: Optional[str] = None
    ) -> str:
        """System prompt for the DeepSeek design review: reviewer instructions
        + the exact 8 hard rules the generator was given. When the merchant
        wrote a design brief, the reviewer also checks the page delivers it —
        a senior designer's review covers the client's ask, not just rules."""
        brief = normalize_design_brief(design_brief)
        brief_check = ""
        if brief:
            brief_check = (
                "BRIEF ADHERENCE CHECK: the merchant asked for the following "
                "look and feel. If the page does not visibly deliver it, add an "
                "improvement that says exactly what to change to deliver it "
                f"(this never overrides a hard rule):\n\"\"\"{brief}\"\"\"\n\n"
            )
        return (
            self._DESIGN_REVIEW_INSTRUCTIONS
            + brief_check
            + self._GLM_PROMPT_RULES_HEAD
            + (self._GLM_PHOTO_SLOT_CLAUSE if has_images else self._GLM_NO_PHOTO_CLAUSE)
            + self._GLM_PROMPT_RULES_TAIL
        )

    @staticmethod
    def _parse_design_critique(content: str) -> Optional[Dict]:
        """Parse the reviewer's JSON critique. Tolerates markdown fences and
        surrounding prose; normalises to {pass: bool, violations: [str],
        improvements: [str≤5]}. Returns None when no usable JSON is found."""
        if not content or not content.strip():
            return None
        text = content.strip()
        # Strip ```json ... ``` fences if the model added them despite rules.
        fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
        if fence:
            text = fence.group(1).strip()
        # Slice to the outermost JSON object in case of stray prose.
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            raw = json.loads(text[start:end + 1])
        except (json.JSONDecodeError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        violations = [str(v) for v in raw.get("violations") or [] if str(v).strip()]
        improvements = [str(i) for i in raw.get("improvements") or [] if str(i).strip()][:5]
        return {
            # A review with violations can never pass, whatever the reviewer's
            # own (occasionally inconsistent) pass flag claims.
            "pass": bool(raw.get("pass", not violations)) and not violations,
            "violations": violations,
            "improvements": improvements,
        }

    async def _review_design_with_deepseek(
        self, html: str, has_images: bool = True, design_brief: Optional[str] = None
    ) -> Optional[Dict]:
        """Send generated HTML to the DeepSeek reviewer and return the parsed
        critique dict, or None on ANY failure (no key, HTTP error, timeout,
        unparseable JSON). Never raises — the critique loop is best-effort."""
        if not self.deepseek_api_key:
            logger.warning("🎨 Design review skipped: DEEPSEEK_API_KEY not configured")
            return None
        try:
            logger.info(
                f"🎨 Design review: sending {len(html)} chars to "
                f"{DESIGN_REVIEW_MODEL} (cap {DESIGN_REVIEW_TIMEOUT_SECONDS:.0f}s)"
            )
            body = {
                "model": DESIGN_REVIEW_MODEL,
                "messages": [
                    {
                        "role": "system",
                        "content": self._build_design_review_prompt(
                            has_images, design_brief=design_brief
                        ),
                    },
                    {"role": "user", "content": html},
                ],
                "temperature": 0.0,
                "max_tokens": DESIGN_REVIEW_MAX_TOKENS,
                "response_format": {"type": "json_object"},
                # Non-thinking review — same contract as the GLM generation
                # call: reasoning would burn the budget.
                "thinking": {"type": "disabled"},
            }
            headers = {
                "Authorization": f"Bearer {self.deepseek_api_key}",
                "Content-Type": "application/json",
            }
            async with httpx.AsyncClient(timeout=DESIGN_REVIEW_TIMEOUT_SECONDS) as client:
                r = await asyncio.wait_for(
                    client.post(
                        f"{self.deepseek_base_url}/chat/completions",
                        headers=headers,
                        json=body,
                    ),
                    timeout=DESIGN_REVIEW_TIMEOUT_SECONDS,
                )
                # Some DeepSeek deployments reject the GLM-style `thinking`
                # field as an unknown parameter. Retry once without it so an
                # API-contract mismatch can't silently disable the loop.
                if r.status_code == 400 and "thinking" in body:
                    logger.warning(
                        "🎨 Design review got 400 with `thinking` param — retrying without it"
                    )
                    body.pop("thinking")
                    r = await asyncio.wait_for(
                        client.post(
                            f"{self.deepseek_base_url}/chat/completions",
                            headers=headers,
                            json=body,
                        ),
                        timeout=DESIGN_REVIEW_TIMEOUT_SECONDS,
                    )
            if r.status_code != 200:
                logger.error(f"🎨 Design review ❌ Status {r.status_code}: {r.text[:300]}")
                return None
            payload = r.json()
            content = ((payload.get("choices") or [{}])[0].get("message") or {}).get("content", "")
            critique = self._parse_design_critique(content)
            if critique is None:
                logger.error(f"🎨 Design review ❌ Unparseable critique: {content[:300]}")
            return critique
        except (asyncio.TimeoutError, httpx.TimeoutException):
            logger.error(f"🎨 Design review ❌ Timed out (cap {DESIGN_REVIEW_TIMEOUT_SECONDS:.0f}s)")
        except Exception as e:
            logger.error(f"🎨 Design review ❌ {e}")
        return None

    async def _call_vision_model(self, messages: List[Dict]) -> Optional[str]:
        """One call to a vision-capable chat model (OpenAI-style messages
        with image_url parts). Z.ai's GLM-4.5V first (same key as the HTML
        generator), Qwen-VL on DashScope as the fallback. Returns the reply
        text or None; never raises."""
        attempts: List[Tuple[str, str, str]] = []
        if self.zai_api_key:
            attempts.append((self.zai_base_url, self.zai_api_key, DESIGN_CRITIQUE_MODEL))
        if self.qwen_api_key:
            attempts.append((self.qwen_base_url, self.qwen_api_key, os.getenv("DESIGN_CRITIQUE_QWEN_MODEL", "qwen-vl-max")))
        for base_url, key, model in attempts:
            try:
                body = {
                    "model": model,
                    "messages": messages,
                    "temperature": 0.1,
                    "max_tokens": DESIGN_CRITIQUE_MAX_TOKENS,
                }
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                async with httpx.AsyncClient(timeout=DESIGN_CRITIQUE_TIMEOUT_SECONDS) as client:
                    r = await asyncio.wait_for(
                        client.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=body),
                        timeout=DESIGN_CRITIQUE_TIMEOUT_SECONDS,
                    )
                if r.status_code != 200:
                    logger.warning(f"🧑‍⚖️ Critique model {model} ❌ {r.status_code}: {r.text[:200]}")
                    continue
                payload = r.json()
                content = ((payload.get("choices") or [{}])[0].get("message") or {}).get("content", "")
                if isinstance(content, list):  # some providers return parts
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                if content and content.strip():
                    return content
            except (asyncio.TimeoutError, httpx.TimeoutException):
                logger.warning(f"🧑‍⚖️ Critique model {model} timed out (cap {DESIGN_CRITIQUE_TIMEOUT_SECONDS:.0f}s)")
            except Exception as err:
                logger.warning(f"🧑‍⚖️ Critique model {model} failed: {err}")
        return None

    async def _call_gate_vision_model(self, messages: List[Dict]) -> Optional[str]:
        """The visual gate's reviewer: qwen3.8-flash on DashScope (the Qwen
        key), GLM-4.5V on Z.ai as the fallback. Returns the reply text or
        None; never raises. A 404 "model not found" is logged as an ERROR
        so a wrong model name is never a silent 'pass (unchecked)'."""
        from app.services.visual_gate import VISION_MODEL, VISION_TIMEOUT_SECONDS
        attempts: List[Tuple[str, str, str]] = []
        if self.qwen_api_key:
            attempts.append((self.qwen_base_url, self.qwen_api_key, VISION_MODEL))
        if self.zai_api_key:
            attempts.append((self.zai_base_url, self.zai_api_key, DESIGN_CRITIQUE_MODEL))
        for base_url, key, model in attempts:
            try:
                body: Dict[str, Any] = {"model": model, "messages": messages, "temperature": 0.1, "max_tokens": 1200}
                if model.startswith("glm"):
                    body["thinking"] = {"type": "disabled"}
                elif model.startswith("qwen"):
                    body["enable_thinking"] = False
                headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                async with httpx.AsyncClient(timeout=VISION_TIMEOUT_SECONDS) as client:
                    r = await client.post(f"{base_url.rstrip('/')}/chat/completions", headers=headers, json=body)
                if r.status_code == 404 or (r.status_code == 400 and "model" in r.text.lower() and "exist" in r.text.lower()):
                    logger.error(f"👁️ Gate vision model {model} is not available on {base_url} ({r.status_code}): {r.text[:160]}")
                    continue
                if r.status_code != 200:
                    logger.warning(f"👁️ Gate vision model {model} ❌ {r.status_code}: {r.text[:200]}")
                    continue
                payload = r.json()
                msg = ((payload.get("choices") or [{}])[0].get("message") or {})
                content = msg.get("content", "")
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                if not (content and content.strip()) and msg.get("reasoning_content"):
                    content = msg["reasoning_content"]
                if content and content.strip():
                    logger.info(f"👁️ Gate vision review answered by {model}")
                    return content
                logger.warning(f"👁️ Gate vision model {model} answered 200 with no content")
            except (asyncio.TimeoutError, httpx.TimeoutException):
                logger.warning(f"👁️ Gate vision model {model} timed out (cap {VISION_TIMEOUT_SECONDS:.0f}s)")
            except Exception as err:
                logger.warning(f"👁️ Gate vision model {model} failed: {err}")
        return None

    async def _regenerate_pass2(
        self,
        prompt: str,
        feedback: List[str],
        *,
        previous_html: str,
        has_images: bool,
        designer_mode: bool,
        provider: str,
    ) -> Optional[str]:
        """Re-run Pass 2 with the lint failures and critique notes. Same
        provider and budget as the original call; None on any failure."""
        revision_prompt = (
            prompt
            + "\n\n=== REVISION NOTES FROM THE LINT AND THE DESIGN REVIEW (FIX EVERY ONE) ===\n"
            + "\n".join(feedback)
            + "\n\nRegenerate the FULL HTML from scratch against the same DESIGN PLAN. Keep every business fact, "
            "price, image slot/URL and section id. Output ONLY HTML."
        )
        original_api_call = dict(self._last_api_call)
        try:
            if provider == "glm" and self.zai_api_key:
                revised = await asyncio.wait_for(
                    self._call_glm(revision_prompt, has_images=has_images, designer_mode=designer_mode, plan_mode=True),
                    timeout=AI_GLM_TIMEOUT_SECONDS,
                )
            else:
                revised = await asyncio.wait_for(
                    self._call_deepseek(
                        revision_prompt, model=self.deepseek_model_pro,
                        system_prompt=DESIGNER_SYSTEM_PROMPT if designer_mode else None,
                    ),
                    timeout=AI_PRIMARY_TIMEOUT_SECONDS,
                )
        except asyncio.TimeoutError:
            logger.error("🎨 Pass 2 regeneration timed out — keeping the previous attempt")
            self._last_api_call = original_api_call
            return None
        except Exception as err:
            logger.error(f"🎨 Pass 2 regeneration failed: {err}")
            self._last_api_call = original_api_call
            return None
        # A truncated revision is normally discarded in favour of the previous
        # attempt — but only when the previous attempt is actually a page. When
        # the thing we would "keep" is a blank body (the model spent its whole
        # budget on <head> CSS), even a truncated revision that renders content
        # is strictly better, and discarding it is how a blank site reached
        # production while the log cheerfully said "keeping the previous attempt".
        from app.utils.html_balance import has_renderable_body
        if not revised or "<" not in revised:
            logger.error("🎨 Pass 2 regeneration unusable (empty/non-HTML) — keeping the previous attempt")
            self._last_api_call = original_api_call
            return None
        if self._last_api_call.get("truncated"):
            if has_renderable_body(revised) and not has_renderable_body(previous_html):
                logger.warning(
                    "🎨 Pass 2 regeneration truncated, but the previous attempt has no "
                    "renderable body — taking the truncated revision as the lesser evil"
                )
            else:
                logger.error("🎨 Pass 2 regeneration unusable (truncated) — keeping the previous attempt")
                self._last_api_call = original_api_call
                return None
        if has_images and self._PHOTO_SLOT_SRC_RE.search(previous_html) and not self._PHOTO_SLOT_SRC_RE.search(revised):
            logger.error("🎨 Pass 2 regeneration dropped the PHOTO_SLOT contract — keeping the previous attempt")
            self._last_api_call = original_api_call
            return None
        return revised

    async def _run_plan_gate(
        self,
        html: str,
        *,
        plan: DesignPlan,
        prompt: str,
        has_images: bool,
        designer_mode: bool,
        language: str,
        provider: str = "glm",
        hours_supplied: bool = False,
    ) -> str:
        """Two-pass critique gate.

        Each attempt: anti-template lint (repairs applied, failures kept) →
        screenshot + vision critique against the plan (when available) →
        gate (lint clean AND average ≥ 7 AND no criterion < 5). A failed
        gate re-runs Pass 2 with the notes, at most DESIGN_GATE_MAX_RETRIES
        times; the best-scoring attempt is served. Never raises; with no
        critique model the lint alone gates.
        """
        from app.utils.html_balance import has_renderable_body

        attempts: List[Dict] = []
        current = html
        max_retries = max(0, DESIGN_GATE_MAX_RETRIES)
        for attempt in range(1 + max_retries):
            linted, lint = lint_anti_template(current, allow_aos=False, hours_supplied=hours_supplied)
            logger.info(
                f"🧹 Anti-template lint (attempt {attempt + 1}): {'clean' if lint.ok else str(len(lint.errors)) + ' failure(s)'} "
                f"counts={lint.counts} repairs={lint.repairs}"
            )
            # Round 2 (§C9–§C12): measure the render, repair the hierarchy
            # (H1 largest, H2 ≥ 1.6× body, hero text panel, one hero image,
            # no third CTA) and critique the repaired page.
            bundle = None
            try:
                if design_critique_enabled():
                    bundle = await design_critique.render_screenshots(linted)
                measured = bundle.desktop_measured if bundle and bundle.ok else None
                linted, hierarchy = apply_hierarchy_repairs(
                    linted, measured=measured, hero_png=(bundle.desktop_png if bundle and bundle.ok else None),
                )
                if hierarchy.changed:
                    logger.info(f"📐 Hierarchy repairs (attempt {attempt + 1}): {hierarchy.as_dict()}")
                    self._last_hierarchy = hierarchy.as_dict()
                    if bundle and bundle.ok:
                        bundle = await design_critique.render_screenshots(linted)
            except Exception as _h_err:
                logger.warning(f"📐 Hierarchy repairs skipped: {_h_err}")
            critique = None
            if design_critique_enabled() and (self.zai_api_key or self.qwen_api_key):
                try:
                    critique = await asyncio.wait_for(
                        design_critique.run_critique(
                            linted, plan, language=language, call_model=self._call_vision_model, bundle=bundle,
                        ),
                        timeout=DESIGN_CRITIQUE_TIMEOUT_SECONDS + design_critique.SCREENSHOT_TIMEOUT_SECONDS + 15,
                    )
                except asyncio.TimeoutError:
                    logger.warning("🧑‍⚖️ Critique timed out — gating on lint only for this attempt")
                except Exception as err:
                    logger.warning(f"🧑‍⚖️ Critique failed ({err}) — gating on lint only for this attempt")
            score = critique.average if critique else None
            # Rank: critique average (10 when none), minus a penalty per lint failure.
            rank = (score if score is not None else 10.0) - 1.5 * len(lint.errors)
            # An attempt with no renderable body is a blank page, whatever the
            # critique scored it. The critique reads the markup, so a document
            # that is nothing but <head> CSS can still score in the 6s on
            # "hierarchy" and "appetite" and win the rank — which is exactly how
            # a blank page got served here. Push it below every attempt that
            # actually renders, so a real page always wins on rank.
            renders = has_renderable_body(linted)
            if not renders:
                logger.error(
                    f"🚨 Plan gate attempt {attempt + 1} has NO renderable body "
                    f"({len(linted)} chars) — ranking it below every other attempt"
                )
                rank -= 100.0
            attempts.append({"html": linted, "lint": lint, "critique": critique, "rank": rank})
            # A blank page can never pass the gate, however clean the lint is.
            passed = renders and lint.ok and (critique is None or critique.passed)
            if passed:
                logger.info(f"✅ Plan gate passed on attempt {attempt + 1}" + (f" (critique avg {score})" if score is not None else ""))
                break
            if attempt >= max_retries:
                logger.warning(f"⚠️ Plan gate: retry budget spent after {attempt + 1} attempt(s) — serving the best attempt")
                break
            feedback = lint.feedback_lines() + (critique.feedback_lines() if critique else [])
            logger.info(f"🔁 Plan gate failed on attempt {attempt + 1} — regenerating Pass 2 with {len(feedback)} note(s)")
            revised = await self._regenerate_pass2(
                prompt, feedback, previous_html=current, has_images=has_images,
                designer_mode=designer_mode, provider=provider,
            )
            if not revised:
                break
            current = revised
        best = max(attempts, key=lambda a: a["rank"])
        served_index = attempts.index(best)
        self._last_plan_gate = {
            "attempts": len(attempts),
            "served_attempt": served_index + 1,
            "lint": best["lint"].as_dict(),
            "critique": best["critique"].as_dict() if best["critique"] else None,
            "history": [
                {"lint_errors": len(a["lint"].errors), "critique_avg": (a["critique"].average if a["critique"] else None)}
                for a in attempts
            ],
        }
        logger.info(f"🎯 Plan gate result: {json.dumps(self._last_plan_gate, ensure_ascii=False)[:1200]}")
        return best["html"]

    async def _run_premium_design_loop(
        self,
        html: str,
        has_images: bool = True,
        design_brief: Optional[str] = None,
        designer_mode: bool = False,
    ) -> str:
        """Premium design critique loop: DeepSeek reviews the GLM HTML against
        the 8 hard rules; if the critique lists violations or improvements,
        GLM gets exactly ONE revision request. Returns the revised HTML, or
        the original on flag-off / clean review / any failure.

        Runs BEFORE PHOTO_SLOT binding so a revision keeps the slot contract.
        Reads the module-level PREMIUM_DESIGN_LOOP flag at call time so it is
        env-flippable and test-patchable; with the flag off this makes zero
        network calls.
        """
        if not PREMIUM_DESIGN_LOOP:
            return html

        critique = await self._review_design_with_deepseek(
            html, has_images=has_images, design_brief=design_brief
        )
        if critique is None:
            logger.info("🎨 Design review unavailable — shipping original HTML")
            return html

        # The critique JSON is the loop's observability contract — always log it.
        logger.info(f"🎨 Design critique: {json.dumps(critique, ensure_ascii=False)}")

        # Gate the revision on the actionable content, not the reviewer's
        # pass flag: no violations AND no improvements means there is nothing
        # to feed a revision, whatever the flag says.
        if not critique["violations"] and not critique["improvements"]:
            logger.info("🎨 Design review passed clean — no revision needed")
            return html

        feedback_lines = [f"- VIOLATION: {v}" for v in critique["violations"]]
        feedback_lines += [f"- IMPROVE: {i}" for i in critique["improvements"]]
        revision_prompt = (
            "You previously generated the website HTML below. A design "
            "reviewer checked it and returned the critique that follows. "
            "Produce a REVISED version of the SAME website that fixes every "
            "violation and applies the improvements. Keep all business facts, "
            "prices, section content, image placeholders and ids unchanged "
            "unless a critique point requires otherwise. All HARD RULES "
            "still apply.\n\n"
            "=== CRITIQUE ===\n"
            + "\n".join(feedback_lines)
            + "\n\n=== YOUR PREVIOUS HTML ===\n"
            + html
        )

        # Preserve the original call's truncation state: if the revision is
        # rejected, upstream truncation checks must reflect the HTML we ship.
        original_api_call = dict(self._last_api_call)
        logger.info(
            f"🎨 Requesting ONE GLM revision "
            f"({len(critique['violations'])} violation(s), "
            f"{len(critique['improvements'])} improvement(s))"
        )
        try:
            revised = await asyncio.wait_for(
                self._call_glm(
                    revision_prompt, has_images=has_images, designer_mode=designer_mode
                ),
                timeout=AI_GLM_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            logger.error("🎨 GLM revision timed out — shipping original HTML")
            self._last_api_call = original_api_call
            return html

        if not revised or "<" not in revised or self._last_api_call.get("truncated"):
            logger.error("🎨 GLM revision unusable (empty/non-HTML/truncated) — shipping original HTML")
            self._last_api_call = original_api_call
            return html

        # The revision must keep the PHOTO_SLOT contract: if the original
        # carried slot tokens but the revision dropped them (e.g. swapped in
        # hallucinated image URLs), _replace_photo_slots downstream would
        # no-op and ship broken images — reject and keep the original.
        if "PHOTO_SLOT_" in html.upper() and "PHOTO_SLOT_" not in revised.upper():
            logger.error("🎨 GLM revision dropped PHOTO_SLOT tokens — shipping original HTML")
            self._last_api_call = original_api_call
            return html

        logger.info(f"🎨 Design revision applied ({len(revised)} chars)")
        return revised

    async def _call_deepseek(
        self,
        prompt: str,
        temperature: float = 0.2,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Optional[str]:
        """Call DeepSeek API. Pass model=self.deepseek_model_pro for Expert (V4-Pro).

        Surfaces the response's `finish_reason` on `self._last_api_call` so
        upstream can detect an output-cap hit. max_tokens defaults to
        AI_DEEPSEEK_MAX_TOKENS (default 24000, overridable via env); well under
        deepseek-reasoner's 384K output ceiling.

        Sends `"thinking": {"type": "disabled"}` because the deepseek-v4 models
        are reasoning models and max_tokens covers reasoning + content: with
        thinking on, reasoning can consume the entire budget and the API returns
        finish_reason=length with an empty `content`. If a deployment rejects
        that field with a 400 the call is retried once without it, and a
        reasoning-only response is salvaged from `reasoning_content` rather than
        discarded. `self._last_api_call` carries `reasoning_burn` /
        `empty_content` so callers can report the real cause.

        system_prompt: optional override. Default keeps the strict HTML
        contract every existing caller relies on; designer mode passes
        DESIGNER_SYSTEM_PROMPT and the concept step passes
        CONCEPT_SYSTEM_PROMPT.
        """
        # Reset per-call API state — see _call_qwen for rationale.
        self._last_api_call = {
            "provider": "deepseek",
            "finish_reason": None,
            "truncated": False,
            "reasoning_burn": False,
            "empty_content": False,
        }
        if not self.deepseek_api_key:
            logger.warning("❌ DEEPSEEK_API_KEY not configured")
            return None

        chosen_model = model or self.deepseek_model
        chosen_system = system_prompt or (
            "You generate production-ready HTML only. Follow constraints exactly. "
            "Do not invent facts. Output ONLY HTML.\n\n" + HTML_OUTPUT_BUDGET_PROMPT
        )
        chosen_max_tokens = max_tokens or AI_DEEPSEEK_MAX_TOKENS
        try:
            logger.info(f"🔷 Calling DeepSeek API ({chosen_model})... (prompt length: {len(prompt)} chars)")
            body = {
                "model": chosen_model,
                "messages": [
                    {
                        "role": "system",
                        "content": chosen_system,
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": temperature,
                "max_tokens": chosen_max_tokens,
                # CRITICAL: the deepseek-v4 models are REASONING models, and
                # max_tokens bounds reasoning + visible content together. Left
                # thinking-enabled, a long reasoning pass eats the entire budget
                # and the API returns finish_reason=length with an EMPTY
                # `content` field (completion_tokens == cap) — the whole call is
                # a total loss after several minutes. That is exactly how jobs
                # were dying at progress 55%: 24001/24000 tokens burned, 0 chars
                # of HTML. Same contract already used by _call_glm and
                # _review_design_with_deepseek.
                "thinking": {"type": "disabled"},
            }
            async with httpx.AsyncClient(timeout=AI_PRIMARY_TIMEOUT_SECONDS + 30) as client:
                headers = {
                    "Authorization": f"Bearer {self.deepseek_api_key}",
                    "Content-Type": "application/json",
                }
                r = await client.post(
                    f"{self.deepseek_base_url}/chat/completions",
                    headers=headers,
                    json=body,
                )
                # Some DeepSeek deployments reject the `thinking` field as an
                # unknown parameter. Retry once without it so an API-contract
                # mismatch can't turn every generation into a hard failure
                # (mirrors _review_design_with_deepseek). The reasoning-burn
                # salvage below is what keeps this path survivable.
                if r.status_code == 400 and "thinking" in body:
                    logger.warning(
                        "🔷 DeepSeek got 400 with `thinking` param — retrying without it"
                    )
                    body.pop("thinking")
                    r = await client.post(
                        f"{self.deepseek_base_url}/chat/completions",
                        headers=headers,
                        json=body,
                    )
                if r.status_code == 200:
                    payload = r.json()
                    choice = (payload.get("choices") or [{}])[0]
                    message = choice.get("message") or {}
                    content = message.get("content", "") or ""
                    # Reasoning models put their chain-of-thought here. Never
                    # used as output before, which is why a reasoning-only
                    # response looked like "generated nothing".
                    reasoning = message.get("reasoning_content", "") or ""
                    finish_reason = choice.get("finish_reason") or "unknown"
                    usage = payload.get("usage") or {}
                    completion_tokens = usage.get("completion_tokens")
                    _log = logger.info if content.strip() else logger.error
                    _log(
                        f"🔷 DeepSeek {'✅' if content.strip() else '❌'} Generated "
                        f"{len(content)} chars (finish_reason={finish_reason}, "
                        f"completion_tokens={completion_tokens}, "
                        f"reasoning_chars={len(reasoning)})"
                    )
                    # Output-cap headroom: how close did this completion get to
                    # the configured max? Makes truncation pressure visible in
                    # prod even when finish_reason='stop' (a near-cap completion
                    # is a signal the cap may need raising further).
                    if completion_tokens is not None:
                        _pct = completion_tokens / chosen_max_tokens * 100
                        logger.info(
                            f"🔷 DeepSeek output usage: {completion_tokens}/{chosen_max_tokens} "
                            f"tokens ({_pct:.0f}% of cap)"
                        )
                    truncated_at_api = finish_reason in self._TRUNCATED_FINISH_REASONS
                    # Budget burned on reasoning with nothing to show for it.
                    # Tracked separately from plain truncation so callers can
                    # report the real cause instead of "failed to generate".
                    reasoning_burn = bool(not content.strip() and reasoning)
                    self._last_api_call = {
                        "provider": "deepseek",
                        "finish_reason": finish_reason,
                        "truncated": truncated_at_api,
                        "reasoning_burn": reasoning_burn,
                        "empty_content": not content.strip(),
                    }
                    if truncated_at_api:
                        logger.error(
                            f"🚨 DeepSeek hit output cap (finish_reason={finish_reason}, "
                            f"max_tokens={chosen_max_tokens}). Response was truncated at generation time."
                        )
                    # Salvage: the model spent the whole budget reasoning and
                    # emitted no content, but a model asked for HTML usually
                    # drafts that HTML inside its reasoning. Recovering it beats
                    # throwing away a multi-minute call — _extract_html pulls the
                    # markup out of the surrounding prose and auto-closes it, and
                    # the truncation flags already set above make sure the result
                    # is still marked for review rather than shipped as clean.
                    if reasoning_burn:
                        logger.error(
                            f"🚨 DeepSeek spent its entire output budget on reasoning "
                            f"({len(reasoning)} chars of reasoning_content, 0 chars of "
                            f"content). Attempting to salvage HTML from the reasoning."
                        )
                        # Only salvage a real document root. Reasoning text is
                        # mostly prose with stray tag fragments, and _extract_html
                        # falls back to returning the text as-is when it finds no
                        # <!DOCTYPE/<html to slice from — which would ship the
                        # model's deliberation to the merchant as their website.
                        # A hard failure is better than that.
                        if "<!DOCTYPE" in reasoning or "<html" in reasoning:
                            logger.warning(
                                "🔷 DeepSeek: salvaging HTML document from reasoning_content"
                            )
                            return reasoning
                        logger.error(
                            "🔷 DeepSeek ❌ reasoning_content has no HTML document "
                            "root — nothing safe to salvage"
                        )
                    return content
                else:
                    try:
                        error_body = r.text[:500]
                    except Exception:
                        error_body = "(unable to read response)"
                    logger.error(f"🔷 DeepSeek ❌ Status {r.status_code}: {error_body}")
        except httpx.TimeoutException as e:
            logger.error(
                f"🔷 DeepSeek ❌ Timeout after {AI_PRIMARY_TIMEOUT_SECONDS + 30:.0f}s: {e}"
            )
        except httpx.ConnectError as e:
            logger.error(f"🔷 DeepSeek ❌ Connection error: {e}")
        except Exception as e:
            logger.error(f"🔷 DeepSeek ❌ Exception: {e}")
        return None

    # Default Qwen config for HTML generation.
    # qwen3.7-plus replaces qwen-plus-latest, which Model Studio retires on
    # 2027-03-01 (with qwen-plus and qwen-max). It accepts the 12000-token
    # output cap below: 12000 tokens ≈ 40-48K chars of HTML, enough for 15+
    # menu cards plus template structure.
    # Overridable from the environment so the HTML model can be A/B-tested
    # from Render without a redeploy.
    QWEN_HTML_MODEL = os.getenv("QWEN_HTML_MODEL", "qwen3.7-plus")
    QWEN_HTML_MAX_TOKENS = 12000
    # Finish reasons that mean the model hit its output cap (vs. natural stop).
    # OpenAI-compatible providers (DashScope/Qwen, DeepSeek) all use either
    # "length" or "max_tokens". Kept as one constant so every provider caller
    # checks the same set.
    _TRUNCATED_FINISH_REASONS = {"length", "max_tokens"}
    _QWEN_TRUNCATED_FINISH_REASONS = _TRUNCATED_FINISH_REASONS  # back-compat alias

    async def _call_qwen(
        self,
        prompt: str,
        temperature: float = 0.2,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Optional[str]:
        """Call Qwen API.

        Args:
            prompt: user message
            temperature: sampling temperature
            model: override model (defaults to QWEN_HTML_MODEL for HTML generation)
            max_tokens: override output cap (defaults to QWEN_HTML_MAX_TOKENS)

        Also surfaces DashScope's `finish_reason` on `self._last_api_call` so
        upstream (generate_website, _call_qwen_with_truncation_retry) can detect
        an output-cap hit without parsing logs.
        """
        # Reset per-call API state before every attempt — even early-return
        # paths must not leak a stale "truncated=True" from a prior call.
        self._last_api_call = {"provider": "qwen", "finish_reason": None, "truncated": False}
        if not self.qwen_api_key:
            logger.warning("❌ QWEN_API_KEY not configured")
            return None

        model_id = model or self.QWEN_HTML_MODEL
        mt = max_tokens or self.QWEN_HTML_MAX_TOKENS

        try:
            logger.info(
                f"🟡 Calling Qwen API... model={model_id} max_tokens={mt} "
                f"prompt_chars={len(prompt)}"
            )
            async with httpx.AsyncClient(timeout=240.0) as client:
                r = await client.post(
                    f"{self.qwen_base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.qwen_api_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": model_id,
                        "messages": [
                            {
                                "role": "system",
                                "content": "You generate production-ready HTML only. Follow constraints exactly. Do not invent facts. Output ONLY HTML.",
                            },
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": temperature,
                        "max_tokens": mt,
                        # The 3.7+/4 models reason by default, and that
                        # reasoning is billed against max_tokens. HTML
                        # generation needs the whole budget for output.
                        "enable_thinking": False,
                    }
                )
                if r.status_code == 200:
                    payload = r.json()
                    choice = (payload.get("choices") or [{}])[0]
                    content = (choice.get("message") or {}).get("content", "")
                    finish_reason = choice.get("finish_reason") or "unknown"
                    usage = payload.get("usage") or {}
                    completion_tokens = usage.get("completion_tokens")
                    logger.info(
                        f"🟡 Qwen ✅ Generated {len(content)} chars "
                        f"(finish_reason={finish_reason}, completion_tokens={completion_tokens})"
                    )
                    truncated_at_api = finish_reason in self._TRUNCATED_FINISH_REASONS
                    self._last_api_call = {
                        "provider": "qwen",
                        "finish_reason": finish_reason,
                        "truncated": truncated_at_api,
                    }
                    if truncated_at_api:
                        logger.error(
                            f"🚨 Qwen hit output cap (finish_reason={finish_reason}, "
                            f"max_tokens={mt}). Response was truncated at generation time."
                        )
                    return content
                else:
                    try:
                        error_body = r.text[:500]
                    except Exception:
                        error_body = "(unable to read response)"
                    logger.error(f"🟡 Qwen ❌ Status {r.status_code}: {error_body}")
        except httpx.TimeoutException as e:
            logger.error(f"🟡 Qwen ❌ Timeout after 240s: {e}")
        except httpx.ConnectError as e:
            logger.error(f"🟡 Qwen ❌ Connection error: {e}")
        except Exception as e:
            logger.error(f"🟡 Qwen ❌ Exception: {e}")
        return None

    # Balance helpers moved to app.utils.html_balance so the publish endpoints
    # can reuse them (Item 5 / Option B of the truncation follow-up).
    # Thin instance delegators kept for the existing call sites within this
    # file — no external callers, so no signature compatibility concerns.
    def _find_unclosed_tags(self, html: str) -> List[str]:
        from app.utils.html_balance import find_unclosed_tags
        return find_unclosed_tags(html)

    def _compress_prompt(self, prompt: str) -> str:
        """
        Produce a shorter version of an HTML-generation prompt for retry after
        truncation. Strips example sections and bulky instruction preambles while
        preserving the business context, menu items, image URLs, and phone/address.

        Heuristics:
          - Drop lines that are pure headings for EXAMPLE/OUTPUT FORMAT sections
            and the blocks beneath them until the next all-caps heading.
          - Collapse runs of blank lines.
          - Truncate any remaining content past 12K chars (the important details
            for a Malaysian SMB site fit comfortably in that budget).
        """
        if not prompt:
            return prompt

        lines = prompt.split("\n")
        out: List[str] = []
        drop_section = False
        drop_headers = re.compile(
            r"^\s*(#+\s*)?(EXAMPLE|EXAMPLES|SAMPLE OUTPUT|OUTPUT FORMAT|"
            r"REFERENCE|INSPIRATION|FULL EXAMPLE)[:\s]*$",
            re.IGNORECASE,
        )
        section_header = re.compile(r"^\s*={2,}|^\s*#{1,6}\s+\S|^\s*[A-Z][A-Z _\-]{3,}:?\s*$")
        for line in lines:
            if drop_headers.match(line):
                drop_section = True
                continue
            if drop_section:
                # End the drop when we hit a new section header
                if section_header.match(line):
                    drop_section = False
                else:
                    continue
            out.append(line)

        compressed = "\n".join(out)
        # Collapse 3+ blank lines to just 1 blank line
        compressed = re.sub(r"\n\s*\n\s*\n+", "\n\n", compressed)
        # Hard ceiling — keep the tail (business-specific fields are usually last)
        if len(compressed) > 12000:
            head = compressed[:2000]
            tail = compressed[-9000:]
            compressed = head + "\n\n[...examples trimmed for retry...]\n\n" + tail
        logger.info(
            f"📉 Compressed prompt: {len(prompt)} → {len(compressed)} chars "
            f"(dropped {len(prompt) - len(compressed)} chars)"
        )
        return compressed

    def _extract_html(self, text: str) -> Optional[str]:
        """Extract only HTML from AI response, remove explanations.

        If the output is truncated (no closing </html>), this still auto-closes
        so the page is renderable, but logs loudly and records diagnostic info
        (last 200 chars + list of unclosed tags) on `self._last_extract_info`
        so callers can decide to retry.
        """
        import re

        # Reset per-call diagnostic state (single call site at a time per request)
        self._last_extract_info: Dict = {"was_truncated": False, "unclosed_tags": [], "tail": "", "bodyless": False}

        if not text:
            return None

        # Remove markdown code blocks
        if "```html" in text:
            match = re.search(r'```html\s*(.*?)\s*```', text, re.DOTALL)
            if match:
                text = match.group(1)
        elif "```" in text:
            match = re.search(r'```\s*(.*?)\s*```', text, re.DOTALL)
            if match:
                text = match.group(1)

        # Remove any text before <!DOCTYPE or <html
        if "<!DOCTYPE" in text:
            text = text[text.find("<!DOCTYPE"):]
        elif "<html" in text:
            text = text[text.find("<html"):]

        # Remove any text after </html>
        if "</html>" in text:
            text = text[:text.find("</html>") + 7]

        # Remove common AI explanation patterns
        patterns_to_remove = [
            r"Here's an improved version.*?(?=<!DOCTYPE|<html)",
            r"(?<=</html>).*?###.*",
            r"(?<=</html>).*?Key Improvements:.*",
            r"(?<=</html>).*?\*\*Engaging Descriptions\*\*.*",
            r"^---\s*",  # Remove markdown separators at start
            r"\s*---$",  # Remove markdown separators at end
        ]

        for pattern in patterns_to_remove:
            text = re.sub(pattern, '', text, flags=re.DOTALL | re.IGNORECASE)

        text = text.strip()

        # Detect truncation. Two flavours, both treated as truncated:
        #   (1) The response doesn't end with </html> — classic end-of-stream cut.
        #   (2) The response DOES end with </html>, but the body has mid-document
        #       unclosed tags — i.e. the model gracefully wrote </body></html> at
        #       the tail but dropped one or more intermediate </section>/</div>
        #       closers mid-body. This is the silent failure that put broken
        #       sites in production: every boundary check passed, the page
        #       looked valid, but the splice in inject_ordering_system inherited
        #       unbalanced markup.
        # We still auto-close so the caller gets a renderable page, but we shout
        # about it so downstream can trigger a retry and flag the job.
        if text:
            tail = text[-200:]
            ends_with_html = text.rstrip().endswith('</html>')

            # Two scans: stack on the raw text (for case 1), and stack on the
            # text with trailing </body></html> stripped (for case 2). The
            # forgiving "pop matching tag if present" loop in _find_unclosed_tags
            # means trailing </body></html> would otherwise consume any
            # intermediate unclosed tags by walking backwards through the stack,
            # hiding case 2 entirely. Strip the wrapper closers first so what's
            # left on the stack is genuine mid-body imbalance.
            unclosed = self._find_unclosed_tags(text)
            unclosed_body_raw = self._find_unclosed_tags(
                self._strip_trailing_wrapper_closers(text)
            )
            # Stripping </body></html> for the re-scan leaves <body> and <html>
            # openers on the stack; those are expected — filter them out so what
            # remains is genuine mid-body imbalance (the testimonials <section>,
            # the layout <div>, etc).
            unclosed_body = [t for t in unclosed_body_raw if t not in ("html", "body")]

            if not ends_with_html:
                # Case 1: classic truncation. unclosed is the full stack from a
                # forward scan, typically [..., 'html', 'body', 'div', 'section'].
                # Emit closers innermost-first for everything between body and
                # the end, then close </body></html> as the wrapper.
                self._last_extract_info = {
                    "was_truncated": True,
                    "unclosed_tags": unclosed,
                    "tail": tail,
                }
                logger.error(f"🚨 HTML TRUNCATED at {len(text)} chars (no </html>)")
                logger.error(f"   Last 200 chars: {tail!r}")
                logger.error(f"   Unclosed tags ({len(unclosed)}): {unclosed}")
                # Inner-tag closers (everything except html/body, which the
                # wrapper handles). reversed() = innermost-first.
                inner_closers = "".join(
                    f"</{t}>" for t in reversed(unclosed) if t not in ("html", "body")
                )
                if '</body>' not in text:
                    text += "\n" + inner_closers + "\n</body>\n</html>"
                else:
                    text += "\n" + inner_closers + "\n</html>"
                if inner_closers:
                    logger.info(
                        f"   🔧 Auto-emitted {len(unclosed) - sum(1 for t in unclosed if t in ('html','body'))} "
                        f"missing closer(s): {inner_closers}"
                    )
            elif unclosed_body:
                # Case 2: silent mid-body imbalance — </html> present, but the
                # body section is missing closers. Inserting closers AFTER
                # </body></html> would just add stray markup outside the
                # document; instead, splice them BEFORE the existing </body>
                # (or before </html> if no </body>).
                self._last_extract_info = {
                    "was_truncated": True,
                    "unclosed_tags": unclosed_body,
                    "tail": tail,
                }
                logger.error(
                    f"🚨 HTML UNBALANCED at {len(text)} chars (</html> present but "
                    f"{len(unclosed_body)} mid-body tag(s) unclosed) — silent truncation"
                )
                logger.error(f"   Last 200 chars: {tail!r}")
                logger.error(f"   Unclosed body tags: {unclosed_body}")
                # Innermost-first: reversed stack order. e.g. stack
                # ['div', 'section'] → close </section> first, then </div>.
                inner_closers = "".join(f"</{t}>" for t in reversed(unclosed_body))
                # Splice before </body> (preferred) or </html> as fallback.
                body_match = re.search(r'</\s*body\s*>', text, flags=re.IGNORECASE)
                html_match = re.search(r'</\s*html\s*>', text, flags=re.IGNORECASE)
                if body_match:
                    insert_at = body_match.start()
                    text = text[:insert_at] + inner_closers + "\n" + text[insert_at:]
                    logger.info(
                        f"   🔧 Inserted {len(unclosed_body)} closer(s) before </body>: {inner_closers}"
                    )
                elif html_match:
                    insert_at = html_match.start()
                    text = text[:insert_at] + inner_closers + "\n" + text[insert_at:]
                    logger.info(
                        f"   🔧 Inserted {len(unclosed_body)} closer(s) before </html>: {inner_closers}"
                    )
                # If neither match somehow (shouldn't happen — ends_with_html
                # implied </html> exists), fall through unmodified; the flag
                # is still set so downstream knows.

        # Blank-page guard. Auto-closing above makes a truncated response
        # *structurally* valid, but when the cut landed inside <head> (typically
        # part-way through the head's <style>) what comes back is a document
        # with 90KB of CSS and an empty body — a blank white page. That is not a
        # degraded website, it is no website, and every downstream check
        # (balance scan, validation, publish gate) passes it happily. Refuse it
        # here so callers take their retry/failure path instead of shipping a
        # blank site to the merchant.
        from app.utils.html_balance import has_renderable_body
        renderable = has_renderable_body(text)
        self._last_extract_info["bodyless"] = not renderable
        if not renderable:
            if self._last_extract_info.get("was_truncated"):
                logger.error(
                    f"🚨 HTML has NO renderable body after truncation repair "
                    f"({len(text)} chars, unclosed={self._last_extract_info.get('unclosed_tags')}). "
                    f"The response was cut off before any body content was emitted — "
                    f"refusing to return a blank page."
                )
                return None
            # Not truncated but still empty: shouldn't happen, and we don't have
            # the same certainty about the cause, so shout rather than fail.
            logger.error(
                f"🚨 HTML has no renderable body content ({len(text)} chars) "
                f"though the response was not truncated"
            )

        # Deterministic gallery post-pass: enforce uniform card-image heights
        # and drop duplicate category tags regardless of what the model emitted.
        # Runs after truncation detection/closer insertion so it can't affect
        # those signals; never raises.
        try:
            from app.services.gallery_normalizer import normalize_gallery_html
            text = normalize_gallery_html(text)
        except Exception as _gn_err:
            logger.warning(f"gallery normalize skipped: {_gn_err}")

        return text

    @staticmethod
    def _strip_trailing_wrapper_closers(text: str) -> str:
        # Delegator — implementation lives in app.utils.html_balance.
        from app.utils.html_balance import strip_trailing_wrapper_closers
        return strip_trailing_wrapper_closers(text)

    def _log_timing_breakdown(self, step_timings: Dict[str, float], total_time: float) -> None:
        """
        Log a human-readable timing breakdown sorted by duration (largest first).
        Used by generate_website to highlight which pipeline step dominated total
        wall-clock time — diagnostic only (see Bug 3).
        """
        if not step_timings:
            logger.info("⏱️  Step timings: (none recorded)")
            return
        measured = sum(step_timings.values())
        logger.info(
            f"⏱️  TIMING BREAKDOWN (measured: {measured:.2f}s, total including overhead: {total_time:.2f}s):"
        )
        for step, duration in sorted(step_timings.items(), key=lambda kv: -kv[1]):
            pct = (duration / total_time * 100) if total_time > 0 else 0
            logger.info(f"    {step}: {duration:.2f}s ({pct:.1f}% of total)")

    async def _call_qwen_with_truncation_retry(
        self,
        prompt: str,
        temperature: float = 0.2,
    ) -> Tuple[Optional[str], Dict]:
        """
        Call Qwen → extract → if truncated, retry ONCE with a compressed prompt.

        Returns (html, flags) where flags is a dict suitable for persisting on
        the generation_jobs row:
            { "was_truncated": bool, "truncation_retries": int,
              "needs_manual_review": bool, "unclosed_tags": [...] }

        "needs_manual_review" is true only if BOTH attempts truncated.
        """
        flags: Dict = {
            "was_truncated": False,
            "truncation_retries": 0,
            "needs_manual_review": False,
            "unclosed_tags": [],
        }

        raw = await self._call_qwen(prompt, temperature=temperature)
        # Capture API-boundary truncation BEFORE _extract_html runs (which resets
        # _last_extract_info but not _last_api_call). Either signal counts.
        api_truncated_first = bool(self._last_api_call.get("truncated")) if raw else False
        html = self._extract_html(raw) if raw else None
        first_info = dict(self._last_extract_info) if raw else {"was_truncated": False, "unclosed_tags": [], "tail": ""}

        first_truncated = first_info.get("was_truncated") or api_truncated_first
        if not first_truncated:
            return html, flags

        # First attempt truncated — retry once with a compressed prompt
        flags["was_truncated"] = True
        flags["truncation_retries"] = 1
        flags["unclosed_tags"] = first_info.get("unclosed_tags", [])
        logger.warning(
            f"🟠 HTML truncated on first attempt — retrying once with compressed prompt "
            f"(unclosed={flags['unclosed_tags']}, api_truncated={api_truncated_first})"
        )
        compressed = self._compress_prompt(prompt)
        retry_raw = await self._call_qwen(compressed, temperature=temperature)
        api_truncated_retry = bool(self._last_api_call.get("truncated")) if retry_raw else False
        retry_html = self._extract_html(retry_raw) if retry_raw else None
        retry_info = dict(self._last_extract_info) if retry_raw else {"was_truncated": True, "unclosed_tags": [], "tail": ""}

        retry_truncated = retry_info.get("was_truncated") or api_truncated_retry
        if retry_html and not retry_truncated:
            logger.info("✅ Retry succeeded with complete HTML")
            return retry_html, flags

        # Both attempts truncated — flag for review, fall back to whichever we have
        flags["needs_manual_review"] = True
        logger.error(
            f"🔴 DOUBLE TRUNCATION - flagging for review. "
            f"first_unclosed={first_info.get('unclosed_tags')}, "
            f"retry_unclosed={retry_info.get('unclosed_tags')}"
        )
        # Prefer the retry result if it has more content, else the first
        if retry_html and (not html or len(retry_html) > len(html)):
            return retry_html, flags
        return html, flags

    def _validate_generated_html(
        self,
        html: str,
        required_image_urls: List[str],
        required_wa_digits: str,
    ) -> List[str]:
        """
        Validate AI output and detect hallucinations we CAN'T fix deterministically.

        Most rules that used to live here have been moved to _fix_placeholders
        (2026-04-18 optimization audit):
          - R1 (<html> wrapper)   → redundant; _extract_html auto-closes.
          - R2 (Tailwind CDN)     → fixed by _fix_placeholders if missing.
          - R3 (forbidden hosts)  → fixed by _fix_placeholders (via/example/…).
          - R5 (bracket regex)    → too high false-positive rate, dropped.
          - R6 (wa.me link)       → fixed by _fix_placeholders if missing + digits known.

        What remains is required_image_urls (R7) — the only signal we can't
        deterministically patch because we don't know which gallery slot to
        inject into without knowing the HTML structure the AI produced. If this
        fires, it's almost always a genuine AI miss worth regenerating.
        """
        errors: List[str] = []
        if not html or not isinstance(html, str):
            return ["Empty HTML output"]

        # Required image URLs (when user supplied)
        for url in required_image_urls:
            if url and url not in html:
                errors.append(f"Missing required image URL in HTML: {url}")

        return errors

    def _fix_menu_item_images(self, html: str, business_description: str = "") -> str:
        """
        Fix duplicate product/service images - ensure each item has a unique image

        This function finds product/service items with duplicate images and replaces them
        with unique images based on the product/service name.
        Works for food, fashion, salon services, and all Malaysian business products.

        Args:
            html: The HTML content to fix
            business_description: Business description for context-aware image selection
        """
        if not html:
            return html

        import re

        logger.info("🖼️ Fixing product/service images to ensure uniqueness...")

        # Track image URLs we've seen
        image_usage = {}
        replacements = []

        # Pattern to match product/service items with images
        # This matches common HTML patterns for menu/product items:
        # - <img src="..."> followed by text (product name)
        # - Or text followed by <img>
        patterns = [
            # Pattern 1: <img src="URL"> ... <h3>Product Name</h3>
            r'<img[^>]*src="([^"]+)"[^>]*>[\s\S]{0,200}?<h[2-4][^>]*>(.*?)</h[2-4]>',
            # Pattern 2: <h3>Product Name</h3> ... <img src="URL">
            r'<h[2-4][^>]*>(.*?)</h[2-4]>[\s\S]{0,200}?<img[^>]*src="([^"]+)"[^>]*>',
            # Pattern 3: Direct img with alt containing product name
            r'<img[^>]*src="([^"]+)"[^>]*alt="([^"]*)"[^>]*>',
        ]

        for pattern in patterns:
            matches = re.finditer(pattern, html, re.IGNORECASE)
            for match in matches:
                if len(match.groups()) == 2:
                    if 'src=' in match.group(0)[:30]:  # Pattern 1 or 3
                        img_url = match.group(1)
                        item_name = match.group(2).strip()
                    else:  # Pattern 2
                        item_name = match.group(1).strip()
                        img_url = match.group(2)

                    # Clean item name (remove HTML tags)
                    item_name = re.sub(r'<[^>]+>', '', item_name).strip()

                    if not item_name or not img_url:
                        continue

                    # Never "fix" user-provided/CDN images (Cloudinary, etc.).
                    # Only dedupe/replace known stock/placeholder sources.
                    img_url_lower = img_url.lower()
                    if (
                        "images.unsplash.com" not in img_url_lower
                        and "via.placeholder.com" not in img_url_lower
                        and "placeholder.com" not in img_url_lower
                    ):
                        continue

                    # Track this image URL
                    if img_url not in image_usage:
                        image_usage[img_url] = []
                    image_usage[img_url].append(item_name)

        # Find duplicate image URLs
        duplicate_images = {url: items for url, items in image_usage.items() if len(items) > 1}

        if duplicate_images:
            logger.warning(f"⚠️ Found {len(duplicate_images)} image URLs used for multiple items!")
            for url, items in duplicate_images.items():
                logger.warning(f"   {url[:60]}... used for: {', '.join(items[:3])}")

            # Fix duplicates - use comprehensive image matching
            for dup_url, items in duplicate_images.items():
                # Skip the first occurrence, replace others
                for i, item in enumerate(items):
                    if i == 0:
                        continue  # Keep first usage

                    # Get unique image for this item using comprehensive matching
                    new_url = self.get_matching_image(item, business_type=business_description)
                    logger.info(f"   🔄 Replacing image for '{item}': {new_url}")

            # Simpler approach: Scan for common product/service item patterns and fix images
            fixed_html = html
            seen_urls = set()

            def replace_image(match):
                full_match = match.group(0)
                img_url = match.group(1)

                # Try to extract product/service name from context
                # Look for nearby h2, h3, h4 tags
                context_start = max(0, match.start() - 300)
                context_end = min(len(html), match.end() + 300)
                context = html[context_start:context_end]

                item_name = None
                heading_match = re.search(r'<h[2-4][^>]*>(.*?)</h[2-4]>', context)
                if heading_match:
                    item_name = re.sub(r'<[^>]+>', '', heading_match.group(1)).strip()

                # If we've seen this URL before and we have an item name, replace it.
                # Pass seen_urls so pool rotation skips any URL already on the page.
                if img_url in seen_urls and item_name:
                    new_url = self.get_matching_image(
                        item_name,
                        business_type=business_description,
                        used_urls=seen_urls,
                    )
                    logger.info(f"   🔄 '{item_name}': {img_url[:50]}... → {new_url[:50]}...")
                    seen_urls.add(new_url)
                    return full_match.replace(img_url, new_url)
                else:
                    seen_urls.add(img_url)
                    return full_match

            # Replace images
            fixed_html = re.sub(r'<img[^>]*src="([^"]+)"[^>]*>', replace_image, fixed_html)

            logger.info("✅ Product/service images fixed")
            return fixed_html

        logger.info("✅ No duplicate product/service images found")
        return html

    async def _generate_ai_food_images(
        self,
        html: str,
        max_images: Optional[int] = None,
        zai_phase: Optional[Dict] = None,
        business_description: str = "",
        doodle: bool = False,
    ) -> tuple:
        """
        Replace Unsplash food images with AI-generated images

        - Scans HTML for Malaysian food items
        - Generates AI images using DeepSeek/Qwen → Stability AI → Cloudinary pipeline
        - Replaces Unsplash URLs with Cloudinary URLs

        Args:
            max_images: Optional hard cap on how many food images to generate
                (the caller's remaining AI-image quota). None means no cap.
                When 0 or less, no food images are generated.
            business_description: The merchant's business description. When
                provided and it is NOT a food business, this pass is skipped
                entirely — food images must never be injected into a
                non-food site (a gym/photocopy/coworking card heading that
                merely contains a food-looking substring used to get a
                Malaysian dish photo).

        Returns tuple of (html_with_ai_images, count_of_images_generated)
        """
        if not html or not self._image_generation_available():
            logger.info("   ⚠️ Skipping AI image generation (no image provider API key)")
            return html, 0

        # Business-type gate: this pass exists to give FOOD sites appetizing
        # dish photos. On any other business it can only ever cause
        # content↔image mismatches, so skip it outright.
        if business_description and not self._is_food_business(business_description):
            logger.info(
                "   ℹ️ Non-food business — skipping Malaysian food image pass"
            )
            return html, 0

        import re

        logger.info("🎨 GENERATING AI IMAGES FOR MALAYSIAN FOOD ITEMS...")

        # Pattern to find images with food names
        # Matches: <img src="URL"> near <h3>Food Name</h3>
        patterns = [
            r'(<img[^>]*src=")([^"]+unsplash[^"]+)("[^>]*>[\s\S]{0,200}?<h[2-4][^>]*>)(.*?)(</h[2-4]>)',
            r'(<h[2-4][^>]*>)(.*?)(</h[2-4]>[\s\S]{0,200}?<img[^>]*src=")([^"]+unsplash[^"]+)("[^>]*>)',
        ]

        replacements = {}
        food_items_found = []

        for pattern in patterns:
            matches = re.finditer(pattern, html, re.IGNORECASE)
            for match in matches:
                groups = match.groups()

                # Extract item name and URL based on pattern
                if 'src=' in groups[0]:  # Pattern 1
                    img_url = groups[1]
                    item_name = groups[3].strip()
                else:  # Pattern 2
                    item_name = groups[1].strip()
                    img_url = groups[3]

                # Clean item name
                item_name = re.sub(r'<[^>]+>', '', item_name).strip()
                item_name = re.sub(r'[🍛🍗🐟🥤]', '', item_name).strip()  # Remove emojis

                # Check if it's Malaysian food — whole-word matches only:
                # substring checks turned "Price List" into rice, "Meeting
                # Room" into mee, "Iskandar" into nasi kandar.
                is_food = self._has_any_word(item_name.lower(), [
                    'nasi', 'mee', 'ayam', 'ikan', 'roti', 'satay', 'rendang', 'laksa',
                    'rice', 'noodle', 'chicken', 'fish', 'bread', 'curry', 'teh', 'kopi',
                    'cendol', 'kuih', 'goreng', 'lemak', 'kandar', 'bakar'
                ])

                if is_food and 'unsplash' in img_url.lower():
                    food_items_found.append((item_name, img_url))

        if not food_items_found:
            logger.info("   ℹ️ No Malaysian food items found that need AI generation")
            return html, 0

        # Hard-cap food image generation to the caller's remaining AI-image
        # quota so a single build never overshoots the user's plan limit.
        if max_images is not None:
            if max_images <= 0:
                logger.info(
                    f"   🚫 AI image quota exhausted — skipping all "
                    f"{len(food_items_found)} food image(s)"
                )
                return html, 0
            if len(food_items_found) > max_images:
                logger.info(
                    f"   ✂️ Capping food images to remaining quota: "
                    f"{max_images} of {len(food_items_found)}"
                )
                food_items_found = food_items_found[:max_images]

        logger.info(f"   🍽️ Found {len(food_items_found)} food items to generate:")
        for name, _ in food_items_found:
            logger.info(f"      - {name}")

        # Generate AI images for each food item in parallel, bounded by a
        # semaphore so we don't burst Stability AI's per-second rate limit.
        # Start at 4 concurrent calls; lower to 2 if rate limits appear.
        food_image_semaphore = asyncio.Semaphore(4)

        async def _bounded_food_image(item_name: str, old_url: str):
            """Return (old_url, item_name, new_url_or_None) — never raises."""
            async with food_image_semaphore:
                try:
                    logger.info(f"   🎨 Generating AI image for: {item_name}")
                    ai_url = await self.generate_food_image(
                        item_name, zai_phase=zai_phase, doodle=doodle
                    )
                    if ai_url and 'cloudinary' in ai_url.lower():
                        logger.info(f"   ✅ Generated: {ai_url[:60]}...")
                        return (old_url, item_name, ai_url)
                    logger.warning(f"   ⚠️ AI generation failed for: {item_name}, using fallback image")
                except Exception as e:
                    logger.error(f"   ❌ Error generating image for {item_name}: {e}")
                # Fall through to Bug-2 pool fallback on either failure path
                try:
                    fallback_url = self.get_matching_image(item_name)
                    if fallback_url and old_url != fallback_url:
                        logger.info(f"   🔄 Fallback image: {fallback_url[:60]}...")
                        return (old_url, item_name, fallback_url)
                except Exception:
                    pass
                return (old_url, item_name, None)

        results = await asyncio.gather(
            *[_bounded_food_image(name, url) for name, url in food_items_found],
            return_exceptions=False,
        )
        for old_url, _item, new_url in results:
            if new_url:
                replacements[old_url] = new_url

        # Apply replacements
        ai_food_images_count = len(replacements)
        if replacements:
            logger.info(f"   🔄 Replacing {ai_food_images_count} Unsplash URLs with AI-generated images...")
            for old_url, new_url in replacements.items():
                html = html.replace(old_url, new_url)
            logger.info(f"   ✅ AI image generation complete! ({ai_food_images_count} images)")
        else:
            logger.warning("   ⚠️ No AI images were generated")

        return html, ai_food_images_count

    def _fix_placeholders(self, html: str, name: str, desc: str, wa_digits: str = "") -> str:
        """Fix any remaining placeholders as a safety net.

        Also absorbs the deterministic fixes that used to live in
        _validate_generated_html (R2/R3/R6). This makes the validation step
        redundant for those rules, eliminating a ~100s Qwen retry.
        """
        if not html:
            return html

        biz_type = self._detect_type(desc)
        imgs = self.IMAGES.get(biz_type, self.IMAGES["default"])

        # Fix placeholder image URLs
        html = html.replace("via.placeholder.com/400x300", imgs["gallery"][0].replace("?w=800&q=80", "?w=400&h=300&q=80"))
        html = html.replace("via.placeholder.com/600x400", imgs["gallery"][1].replace("?w=800&q=80", "?w=600&h=400&q=80"))
        html = html.replace("via.placeholder.com/300", imgs["gallery"][2].replace("?w=800&q=80", "?w=300&q=80"))
        html = html.replace("https://via.placeholder.com", imgs["gallery"][0].split("?")[0])
        html = html.replace("placeholder.com", "images.unsplash.com")

        # R3 extension: example.com in image src attributes → real stock image.
        # Only rewrite src="…example.com…" so we don't trample genuine anchor
        # refs or legal boilerplate that happens to mention example.com.
        html = re.sub(
            r'src="[^"]*example\.com[^"]*"',
            f'src="{imgs["gallery"][0]}"',
            html,
            flags=re.IGNORECASE,
        )

        # Fix text placeholders
        html = html.replace("[BUSINESS_TAGLINE]", f"Selamat Datang ke {name}!")
        html = html.replace("[ABOUT_TEXT]", f"{name} adalah destinasi utama untuk semua keperluan anda. Kami menyediakan perkhidmatan berkualiti tinggi dengan harga berpatutan.")
        html = html.replace("[SERVICE_1_NAME]", "Perkhidmatan Premium")
        html = html.replace("[SERVICE_1_DESC]", "Perkhidmatan berkualiti tinggi untuk kepuasan anda.")
        html = html.replace("[SERVICE_2_NAME]", "Harga Berpatutan")
        html = html.replace("[SERVICE_2_DESC]", "Harga yang kompetitif tanpa mengorbankan kualiti.")
        html = html.replace("[SERVICE_3_NAME]", "Sokongan Pelanggan")
        html = html.replace("[SERVICE_3_DESC]", "Pasukan kami sentiasa bersedia membantu anda.")
        html = html.replace("[CONTACT_TEXT]", "Hubungi kami untuk sebarang pertanyaan. Kami sentiasa bersedia membantu!")

        # R2 (moved from _validate_generated_html): ensure Tailwind CDN is loaded.
        # The strict prompt includes the script tag, but models occasionally
        # rewrite or strip it. Insert right before </head> if absent.
        if "cdn.tailwindcss.com" not in html.lower() and "</head>" in html:
            html = html.replace(
                "</head>",
                '<script src="https://cdn.tailwindcss.com"></script>\n</head>',
                1,
            )
            logger.info("   🔧 Injected missing Tailwind CDN script")

        # R6 (moved from _validate_generated_html): ensure a wa.me/ link exists.
        # If caller provided wa_digits and no wa.me link is in the HTML,
        # append a minimal floating WhatsApp button right before </body>.
        if wa_digits and "wa.me/" not in html.lower() and "</body>" in html:
            wa_button = (
                f'<a href="https://wa.me/{wa_digits}" target="_blank" rel="noopener" '
                f'aria-label="WhatsApp" '
                f'style="position:fixed;bottom:20px;right:20px;background:#25D366;color:white;'
                f'padding:14px;border-radius:50%;font-size:24px;text-decoration:none;'
                f'box-shadow:0 4px 12px rgba(0,0,0,0.15);z-index:9997;display:flex;'
                f'align-items:center;justify-content:center;width:56px;height:56px;">'
                f'<span>💬</span></a>'
            )
            html = insert_before_body(html, f"{wa_button}\n")
            logger.info(f"   🔧 Injected missing WhatsApp link (wa.me/{wa_digits})")

        # Normalize wa.me links to digits-only (no leading '+', no spaces/dashes).
        # The '+' form (wa.me/+60123456789) fails to open on some Android
        # WhatsApp clients; a page can end up with both forms. Rewrite the phone
        # segment of every wa.me/ URL to bare digits while preserving any query
        # string (?text=...).
        html = self._normalize_wa_links(html)

        # Post-generation linter: strip Pro-only Font Awesome icons (blank
        # squares on free-6.x) and rewrite out-of-scale Tailwind opacity/spacing
        # utilities the Play CDN silently drops. Deterministic + logged.
        try:
            from app.services.generation_linter import lint_html
            html, lint_report = lint_html(
                html,
                context=f"{name} {desc}",
                business_type=detect_business_type(desc),
            )
            if lint_report.changed:
                logger.info(
                    f"   🧹 Generation linter: {len(lint_report.fa_replacements)} FA icon(s), "
                    f"{len(lint_report.food_icon_replacements)} food-bias icon(s), "
                    f"{len(lint_report.tw_rewrites)} Tailwind class(es) fixed"
                )
        except Exception as e:
            logger.warning(f"   ⚠️ Generation linter skipped: {e}")

        return html

    @staticmethod
    def _normalize_wa_links(html: str) -> str:
        """Rewrite every wa.me/ phone segment to bare digits (no '+', spaces or
        dashes). Preserves the path's query string. Idempotent."""
        if not html or "wa.me/" not in html:
            return html

        def _repl(m: re.Match) -> str:
            digits = re.sub(r"\D", "", m.group("phone"))
            return f"wa.me/{digits}"

        # Match wa.me/ followed by a phone-ish segment (digits, +, spaces, dashes)
        # up to the query string, fragment, quote, or whitespace.
        return re.sub(
            r"wa\.me/(?P<phone>[+\d][\d\s\-+]*)",
            _repl,
            html,
        )

    def _fix_broken_image_urls(self, html: str, business_description: str = "") -> str:
        """
        Fix empty, broken, or invalid image URLs to ensure all images display correctly.

        This is the FINAL safety net to catch any images that slipped through:
        - Empty src attributes (src="", src="#", src="undefined")
        - Invalid/broken URLs
        - Placeholder patterns that weren't caught earlier
        - Any img tags without valid URLs

        Returns HTML with all broken images replaced with valid fallback images.
        """
        if not html:
            return html

        import re

        logger.info("🔧 Final check: Fixing any broken/empty image URLs...")

        # Detect business type for context-appropriate fallbacks
        biz_type = self._detect_type(business_description)
        fallback_imgs = self.IMAGES.get(biz_type, self.IMAGES["default"])
        default_fallback = fallback_imgs.get("hero", self.BUSINESS_IMAGES["default"])

        # Patterns for broken/invalid image URLs
        broken_patterns = [
            r'src=""',                                    # Empty src
            r"src=''",                                    # Empty src (single quotes)
            r'src="#"',                                   # Hash placeholder
            r'src="undefined"',                           # JavaScript undefined
            r'src="null"',                                # null value
            r'src="javascript:[^"]*"',                    # JavaScript URLs
            r'src="data:image/[^"]*;base64,"',           # Empty base64 (no actual data after comma)
            r'src="[^"]*placeholder\.com[^"]*"',         # placeholder.com URLs
            r'src="[^"]*via\.placeholder[^"]*"',         # via.placeholder URLs
            r'src="[^"]*placehold\.it[^"]*"',            # placehold.it URLs
            r'src="[^"]*placekitten[^"]*"',              # placekitten URLs
            r'src="[^"]*dummyimage[^"]*"',               # dummyimage URLs
        ]

        fixed_count = 0
        for pattern in broken_patterns:
            matches = re.findall(pattern, html, re.IGNORECASE)
            if matches:
                for match in matches:
                    # Try to extract nearby context to get a better fallback
                    context_match = re.search(
                        r'<[^>]*' + re.escape(match) + r'[^>]*>[\s\S]{0,300}?<h[2-4][^>]*>(.*?)</h[2-4]>',
                        html,
                        re.IGNORECASE
                    )

                    if context_match:
                        item_name = re.sub(r'<[^>]+>', '', context_match.group(1)).strip()
                        fallback_url = self.get_matching_image(item_name, business_type=business_description)
                    else:
                        # Use gallery images in rotation
                        gallery_imgs = fallback_imgs.get("gallery", [default_fallback])
                        fallback_url = gallery_imgs[fixed_count % len(gallery_imgs)] if gallery_imgs else default_fallback

                    # Replace the broken src with fallback
                    new_src = f'src="{fallback_url}"'
                    html = html.replace(match, new_src, 1)  # Replace one at a time
                    fixed_count += 1
                    logger.info(f"   🔄 Fixed broken image: {match[:40]}... → {fallback_url[:50]}...")

        # Also check for img tags that might have slipped through without any src
        img_without_src = re.findall(r'<img(?![^>]*src=)[^>]*>', html, re.IGNORECASE)
        for img_tag in img_without_src:
            # Add a src attribute with fallback
            gallery_imgs = fallback_imgs.get("gallery", [default_fallback])
            fallback_url = gallery_imgs[fixed_count % len(gallery_imgs)] if gallery_imgs else default_fallback
            new_img_tag = img_tag.replace('<img', f'<img src="{fallback_url}"', 1)
            html = html.replace(img_tag, new_img_tag, 1)
            fixed_count += 1
            logger.info("   🔄 Added missing src to img tag")

        if fixed_count > 0:
            logger.info(f"✅ Fixed {fixed_count} broken/missing image URLs")
        else:
            logger.info("✅ All image URLs are valid")

        return html

    # ===================================================================
    # PRE-BUILT TEMPLATE SYSTEM
    # Instead of asking AI to generate HTML/CSS from scratch, we load
    # pre-built HTML templates and only use AI to generate text content.
    # ===================================================================

    def _load_template_html(self, template_filename: str) -> Optional[str]:
        """Load a pre-built HTML template file from app/templates/designs/."""
        template_dir = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "templates", "designs"
        )
        template_path = os.path.join(template_dir, template_filename)
        try:
            with open(template_path, "r", encoding="utf-8") as f:
                html = f.read()
            logger.info(f"📄 Loaded pre-built template: {template_filename} ({len(html)} chars)")
            return html
        except FileNotFoundError:
            logger.warning(f"⚠️ Pre-built template not found: {template_path}")
            return None
        except Exception as e:
            logger.error(f"❌ Failed to load template {template_filename}: {e}")
            return None

    def _build_content_only_prompt(
        self,
        business_name: str,
        description: str,
        phone: str,
        address: str,
        operating_hours: list,
        language: str = "ms",
        menu_items: list = None,
    ) -> str:
        """Build the copywriting-JSON prompt for the pre-built template path.

        Split out of _generate_content_only so the prompt is a pure function
        and directly testable — the split-hours contract in particular needs
        a test, and it previously lived inside a method that makes an API call.
        """
        lang_name = "Bahasa Malaysia" if language == "ms" else "English"

        # Build menu items context
        menu_context = ""
        if menu_items and len(menu_items) > 0:
            menu_lines = []
            for i, item in enumerate(menu_items):
                if isinstance(item, dict):
                    name = item.get("name", item.get("item_name", f"Item {i+1}"))
                    price = item.get("price", item.get("item_price", ""))
                    menu_lines.append(f"  - {name}: {_format_price_dc(price) or ('RM' + str(price))}")
                elif isinstance(item, str):
                    menu_lines.append(f"  - {item}")
            menu_context = "Menu items provided:\n" + "\n".join(menu_lines)
        else:
            menu_context = "No menu items provided. Generate 4-6 sample menu items appropriate for this business type."

        hours_context = ""
        if operating_hours and len(operating_hours) > 0:
            hours_lines = []
            for h in operating_hours:
                if isinstance(h, dict):
                    days = h.get("days", h.get("day", ""))
                    # A day may carry MULTIPLE ranges (Friday Jumaat closure).
                    # Flattening them here is how the split got lost before.
                    hrs = self._format_hour_ranges(
                        h.get("hours", h.get("time", ""))
                    ).replace("<br>", ", ")
                    note = str(h.get("note", "") or "").strip()
                    line = f"  - {days}: {hrs}"
                    if note:
                        line += f" ({note})"
                    hours_lines.append(line)
                elif isinstance(h, str):
                    hours_lines.append(f"  - {h}")
            hours_context = "Operating hours:\n" + "\n".join(hours_lines)
        else:
            hours_context = "No operating hours provided. Generate reasonable operating hours for this business type."

        prompt = f"""You are a professional copywriter. Generate website text content for this business.
Return ONLY valid JSON, no markdown code fences, no explanation.

Business Name: {business_name}
Business Description: {description}
Language: {lang_name}
Phone: {phone}
Address: {address}
{menu_context}
{hours_context}

Return this EXACT JSON structure:
{{
    "hero_title": "A catchy headline for the hero section (include business name)",
    "hero_description": "2-3 sentence engaging description for hero section",
    "tagline": "Short tagline for browser tab title (3-5 words)",
    "cta_primary_text": "Primary button text (e.g., Lihat Menu / View Menu)",
    "cta_secondary_text": "Secondary button text (e.g., Hubungi Kami / Contact Us)",
    "menu_section_title": "Menu section heading",
    "menu_section_description": "Short description for menu section",
    "menu_items": [
        {{
            "item_name": "Menu item name",
            "item_price": "price without RM prefix",
            "item_description": "Short appetizing description (1 sentence)"
        }}
    ],
    "about_title": "About section heading",
    "about_description": "2-3 paragraphs about the business, engaging and warm",
    "contact_title": "Contact section heading",
    "footer_description": "Short footer tagline",
    "operating_hours": [
        {{
            "days": "Day range (e.g., Isnin - Khamis)",
            "hours": "Time range (e.g., 10:00 AM - 10:00 PM), OR a LIST of ranges for a split day (e.g., [\"7:00 pagi - 12:00 tgh\", \"2:30 petang - 4:00 petang\"])",
            "note": "Optional short note for that day (e.g., 'Rehat solat Jumaat'). Omit when there is none."
        }}
    ]
}}

IMPORTANT RULES:
- Write ALL text in {lang_name}
- Be creative, professional, and appetizing
- Menu item descriptions should be short and enticing
- Use the EXACT business name provided: {business_name}
- If menu items were provided, use their exact names and prices
- Generate 4-6 menu items if none were provided
- Generate 2-3 operating hours entries if none were provided
- SPLIT HOURS: if a day has more than one opening block (very common in
  Malaysia — a Friday break for solat Jumaat), you MUST return that day's
  "hours" as a LIST of ranges and keep BOTH blocks. NEVER collapse a split
  day into a single range or a vague phrase like "pagi hingga petang", and
  never silently drop the closure. Put the reason in "note" if given.
- Never invent a closure, a rest period, or a day off that was not provided.
"""
        return prompt

    async def _generate_content_only(
        self,
        business_name: str,
        description: str,
        phone: str,
        address: str,
        operating_hours: list,
        language: str = "ms",
        menu_items: list = None,
    ) -> Optional[dict]:
        """
        Ask AI to generate ONLY text content for the website, returned as JSON.
        The AI does NOT generate any HTML, CSS, or design — only copywriting.
        """
        prompt = self._build_content_only_prompt(
            business_name=business_name,
            description=description,
            phone=phone,
            address=address,
            operating_hours=operating_hours,
            language=language,
            menu_items=menu_items,
        )

        # Try DeepSeek first, then Qwen as fallback
        response = await self._call_deepseek(prompt, temperature=0.3)
        if not response:
            logger.warning("⚠️ DeepSeek failed for content generation, trying Qwen...")
            response = await self._call_qwen(prompt, temperature=0.3)

        if not response:
            logger.error("❌ Both AIs failed to generate content")
            return None

        # Parse JSON from response
        try:
            # Clean response: remove markdown fences if present
            cleaned = response.strip()
            if cleaned.startswith("```"):
                # Remove first line with ```json and last line with ```
                lines = cleaned.split("\n")
                cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
            content = json.loads(cleaned)
            logger.info(f"✅ AI content generated: {len(content)} fields")
            return content
        except json.JSONDecodeError as e:
            logger.error(f"❌ Failed to parse AI content JSON: {e}")
            logger.error(f"   Response preview: {response[:300]}")
            # Try to extract JSON from the response
            json_match = re.search(r'\{[\s\S]*\}', response)
            if json_match:
                try:
                    content = json.loads(json_match.group())
                    logger.info(f"✅ Extracted JSON from response: {len(content)} fields")
                    return content
                except json.JSONDecodeError:
                    pass
            return None

    def _fill_template(self, template_html: str, content: dict) -> str:
        """
        Replace {{placeholder}} tokens in template HTML with content values.
        Handles simple string fields only (not loops).
        """
        result = template_html

        simple_fields = [
            'business_name', 'tagline', 'hero_title', 'hero_description',
            'cta_primary_text', 'cta_secondary_text', 'menu_section_title',
            'menu_section_description', 'about_title', 'about_description',
            'contact_title', 'whatsapp_number', 'phone_display', 'address',
            'footer_description',
            # Rendered HTML blocks (menu cards, operating hours)
            'menu_items_html', 'operating_hours_html',
            # Word explosion template variants
            'hero_title_words', 'hero_description_words',
            'menu_section_title_words', 'menu_section_description_words',
            'about_title_words', 'about_description_words',
        ]

        for field in simple_fields:
            value = content.get(field, '')
            if value:
                result = result.replace('{{' + field + '}}', str(value))

        # Safety net: remove any remaining {{placeholder}} tokens so they
        # never appear on the published site.
        result = re.sub(r'\{\{[a-zA-Z_]+\}\}', '', result)

        return result

    def _render_menu_card_html(self, item: dict, template_id: str, image_url: str = "") -> str:
        """Render a single menu item card HTML snippet matching the template's design."""
        name = item.get("item_name", item.get("name", ""))
        price = item.get("item_price", item.get("price", ""))
        desc = item.get("item_description", item.get("description", ""))

        # Determine card CSS classes based on template type
        # Dark templates
        dark_templates = [
            "aurora", "gradient-wave", "gradient_wave", "neon-grid", "neon_grid",
            "matrix-code", "matrix", "morphing-blob", "morphing_blob",
            "spotlight", "particle-globe", "particle_globe",
            "ghost-restaurant", "ghost", "neon_night", "elegance_dark",
            "ghost_restaurant",
        ]

        is_dark = any(t in (template_id or "").lower().replace(" ", "_").replace("-", "_")
                       for t in [x.replace("-", "_") for x in dark_templates])

        if is_dark:
            # Get color scheme from template
            if "aurora" in (template_id or ""):
                card_cls = "menu-card bg-[#0a0a2e]/80 backdrop-blur-xl border border-white/10 rounded-2xl overflow-hidden"
                price_cls = "text-[#34d399]"
                desc_cls = "text-[#8888bb]"
            elif "ghost" in (template_id or ""):
                card_cls = "ghost-card rounded-2xl overflow-hidden"
                price_cls = "text-[#00E5A0]"
                desc_cls = "text-[#8A8A8A]"
            elif "matrix" in (template_id or ""):
                card_cls = "matrix-card rounded-2xl overflow-hidden"
                price_cls = "text-[#00FF41]"
                desc_cls = "text-[#00FF41]/60"
            elif "morphing" in (template_id or "") or "spotlight" in (template_id or ""):
                card_cls = "menu-card bg-[#1A1A1A]/80 backdrop-blur-xl border border-white/10 rounded-2xl overflow-hidden"
                price_cls = "text-[#D4AF37]"
                desc_cls = "text-[#A0998C]"
            elif "particle" in (template_id or ""):
                card_cls = "menu-card rounded-2xl overflow-hidden"
                price_cls = "text-[#3B82F6]"
                desc_cls = "text-[#9CA3AF]"
            else:
                # neon_grid, gradient_wave, neon_night
                card_cls = "menu-card bg-[#111827]/80 backdrop-blur-xl border border-[#8B5CF6]/20 rounded-2xl overflow-hidden"
                price_cls = "text-[#8B5CF6]"
                desc_cls = "text-[#9CA3AF]"
        else:
            # Light templates
            if "floating" in (template_id or "") or "warm" in (template_id or ""):
                card_cls = "menu-card bg-white rounded-3xl shadow-md shadow-orange-900/5 border border-orange-100/50 overflow-hidden"
                price_cls = "text-[#EA580C]"
                desc_cls = "text-[#78716C]"
            elif "word" in (template_id or ""):
                card_cls = "menu-card bg-white rounded-2xl shadow-md shadow-orange-900/5 border border-[#E85D3A]/10 overflow-hidden"
                price_cls = "text-[#E85D3A]"
                desc_cls = "text-[#7A7A7A]"
            elif "parallax" in (template_id or "") or "fresh" in (template_id or ""):
                card_cls = "menu-card bg-white rounded-2xl shadow-lg shadow-black/5 border border-gray-100 overflow-hidden"
                price_cls = "text-[#16A34A]"
                desc_cls = "text-[#6B8068]"
            else:
                # default
                card_cls = "menu-card bg-white rounded-2xl shadow-lg shadow-black/5 border border-gray-100 overflow-hidden"
                price_cls = "text-[#3B82F6]"
                desc_cls = "text-[#64748B]"

        # Build image HTML if we have an image URL
        image_html = ""
        if image_url:
            image_html = f'''<div class="aspect-video overflow-hidden">
                        <img src="{image_url}" alt="{name}" class="w-full h-full object-cover">
                    </div>'''

        return f'''<div class="{card_cls}">
                    {image_html}
                    <div class="p-6">
                        <div class="flex justify-between items-start mb-3">
                            <h3 class="text-xl font-heading font-bold">{name}</h3>
                            <span class="{price_cls} font-bold text-lg">{_format_price_dc(price) or ('RM' + str(price))}</span>
                        </div>
                        <p class="{desc_cls}">{desc}</p>
                    </div>
                </div>'''

    def _render_operating_hours_html(self, hours: list, template_id: str) -> str:
        """Render operating hours list items matching the template's design."""
        if not hours:
            return ""

        dark_templates = [
            "aurora", "gradient-wave", "gradient_wave", "neon-grid", "neon_grid",
            "matrix-code", "matrix", "morphing-blob", "morphing_blob",
            "spotlight", "particle-globe", "particle_globe",
            "ghost-restaurant", "ghost", "neon_night", "elegance_dark",
            "ghost_restaurant",
        ]

        is_dark = any(t in (template_id or "").lower().replace(" ", "_").replace("-", "_")
                       for t in [x.replace("-", "_") for x in dark_templates])

        items_html = []
        for h in hours:
            note = ""
            if isinstance(h, dict):
                days = h.get("days", h.get("day", ""))
                hrs = h.get("hours", h.get("time", ""))
                note = str(h.get("note", "") or "").strip()
            elif isinstance(h, str):
                days = h
                hrs = ""
            else:
                continue
            # SPLIT HOURS: a day may carry MULTIPLE ranges. Friday closures for
            # Jumaat prayers are near-universal in Malay F&B, and the previous
            # single-string model had nowhere to put the second range — the
            # generator collapsed "7:00-12:00, 14:30-16:00" into one vague
            # phrase. Each range now renders on its own line.
            hrs = self._format_hour_ranges(hrs)

            if is_dark:
                if "aurora" in (template_id or ""):
                    accent = "text-[#34d399]"
                elif "ghost" in (template_id or ""):
                    accent = "text-[#00E5A0]"
                elif "matrix" in (template_id or ""):
                    accent = "text-[#00FF41]"
                elif "morphing" in (template_id or "") or "spotlight" in (template_id or ""):
                    accent = "text-[#D4AF37]"
                elif "particle" in (template_id or ""):
                    accent = "text-[#3B82F6]"
                else:
                    accent = "text-[#8B5CF6]"
                border = "border-white/10"
            else:
                if "floating" in (template_id or "") or "warm" in (template_id or ""):
                    accent = "text-[#EA580C]"
                elif "word" in (template_id or ""):
                    accent = "text-[#E85D3A]"
                elif "parallax" in (template_id or "") or "fresh" in (template_id or ""):
                    accent = "text-[#16A34A]"
                else:
                    accent = "text-[#3B82F6]"
                border = "border-gray-200"

            _note_html = (
                f'<div class="text-sm opacity-70 mt-1">{note}</div>' if note else ""
            )
            items_html.append(
                f'<li class="flex justify-between items-start gap-4 pb-4 border-b {border}">'
                f'<span class="text-lg min-w-0">{days}</span>'
                f'<span class="{accent} font-bold text-right min-w-0">{hrs}{_note_html}</span>'
                f'</li>'
            )

        return "\n                            ".join(items_html)

    @staticmethod
    def _format_hour_ranges(hrs) -> str:
        """Render one day's opening hours, which may be MULTIPLE ranges.

        Accepts a plain string ("7:00 - 16:00"), a list of ranges
        (["7:00 - 12:00", "14:30 - 16:00"]), or a list of dicts with
        open/close keys. Multiple ranges each get their own line so a Friday
        prayer-time closure stays legible instead of being flattened.
        """
        if hrs is None:
            return ""
        if isinstance(hrs, str):
            return hrs.strip()
        if isinstance(hrs, dict):
            _o, _c = hrs.get("open", ""), hrs.get("close", "")
            return f"{_o} - {_c}".strip(" -") if (_o or _c) else ""
        if isinstance(hrs, (list, tuple)):
            parts = []
            for item in hrs:
                if isinstance(item, str) and item.strip():
                    parts.append(item.strip())
                elif isinstance(item, dict):
                    _o, _c = item.get("open", ""), item.get("close", "")
                    joined = f"{_o} - {_c}".strip(" -")
                    if joined:
                        parts.append(joined)
            if not parts:
                return ""
            return "<br>".join(parts)
        return str(hrs)

    def _wrap_words_fly(self, text: str) -> str:
        """Wrap each word in <span class='fly-word'> for the word explosion template."""
        if not text:
            return ""
        words = text.split()
        return " ".join(f'<span class="fly-word">{w}</span>' for w in words)

    async def _generate_website_from_template(
        self,
        request: WebsiteGenerationRequest,
        template_id: str,
        template_filename: str,
        image_choice: str = "upload",
        progress_callback: Optional[Callable[[int, str], Awaitable[None]]] = None,
    ) -> Optional[str]:
        """
        Generate a website by filling a pre-built HTML template with AI-generated content.
        The AI only generates text content (copywriting), NOT HTML/CSS/design.
        """
        import time
        start_time = time.time()
        # Fill-in placeholders and "contoh:" examples never reach the model
        # (the create route strips them too; this covers every caller).
        self._last_placeholder_examples = []
        self._last_poster_uploads = []
        self._last_menu_source = "none"
        try:
            from app.services.placeholder_guard import strip_brief_placeholders
            _clean_desc, _ph = strip_brief_placeholders(getattr(request, "description", "") or "")
            if _ph.changed:
                request.description = _clean_desc
                self._last_placeholder_examples = list(_ph.examples)
                logger.warning(f"🧹 Brief placeholders stripped before generation: {_ph.removed[:6]} (dropped lines: {_ph.dropped_lines[:3]})")
        except Exception as _ph_err:
            logger.warning(f"🧹 Placeholder strip skipped: {_ph_err}")

        async def update_progress(percent: int, message: str):
            if progress_callback:
                try:
                    await progress_callback(percent, message)
                except Exception as e:
                    logger.warning(f"Progress callback failed: {e}")

        logger.info("=" * 80)
        logger.info("📄 PRE-BUILT TEMPLATE GENERATION PIPELINE")
        logger.info(f"   Template: {template_id} -> {template_filename}")
        logger.info(f"   Business: {request.business_name}")
        logger.info("=" * 80)

        # Step 1: Load the pre-built template HTML
        await update_progress(30, "Loading template design")
        template_html = self._load_template_html(template_filename)
        if not template_html:
            logger.warning(f"⚠️ Could not load template {template_filename}, falling back to AI generation")
            return None

        # Step 2: Generate content-only with AI
        await update_progress(40, "AI generating text content")
        language = request.language.value if hasattr(request, 'language') and request.language else "ms"

        # Extract phone number. Empty when unusable — the template must then
        # omit WhatsApp rather than render the old "60123456789" placeholder.
        wa_digits = self._normalize_wa_digits(request.whatsapp_number)
        # Display form of the number (as the merchant typed it) — only when
        # the digits are usable, so an unusable number never reaches the
        # page. (Was an undefined name after #744: every pre-built-template
        # build raised NameError and silently fell back to AI generation.)
        wa_raw = str(request.whatsapp_number or "").strip() if wa_digits else ""

        # Build menu items from uploaded images if available
        menu_items_input = []
        if request.uploaded_images:
            for img in request.uploaded_images:
                if isinstance(img, dict):
                    name = img.get("name", "")
                    if name and name.lower() != "hero image" and "hero" not in name.lower():
                        menu_items_input.append({"name": name, "price": ""})

        content = await self._generate_content_only(
            business_name=request.business_name,
            description=request.description,
            phone=wa_raw,
            address=request.location_address or "",
            operating_hours=[],
            language=language,
            menu_items=menu_items_input if menu_items_input else None,
        )

        if not content:
            logger.warning("⚠️ AI content generation failed, falling back to AI HTML generation")
            return None

        await update_progress(60, "Filling template with content")

        # Step 3: Add non-AI fields to content
        content['business_name'] = request.business_name
        content['whatsapp_number'] = wa_digits
        content['phone_display'] = wa_raw
        content['address'] = request.location_address or content.get('address', '')

        # Step 4: Build image URLs
        image_urls = {}
        if image_choice != "none" and request.uploaded_images and len(request.uploaded_images) > 0:
            def get_image_url(img):
                if isinstance(img, dict):
                    return img.get('url', img.get('URL', ''))
                return str(img)

            def get_image_name(img):
                if isinstance(img, dict):
                    return img.get('name', '')
                return ''

            gallery_start_index = 0
            first_name = (get_image_name(request.uploaded_images[0]) or "").strip().lower()
            if first_name == "hero image" or "hero" in first_name:
                image_urls["hero"] = get_image_url(request.uploaded_images[0])
                gallery_start_index = 1

            for i in range(1, 5):
                idx = gallery_start_index + (i - 1)
                if idx < len(request.uploaded_images):
                    image_urls[f"gallery{i}"] = get_image_url(request.uploaded_images[idx])

        # Step 5: Render menu items HTML
        menu_items = content.get('menu_items', [])
        menu_cards = []
        for i, item in enumerate(menu_items):
            img_url = image_urls.get(f"gallery{i+1}", "")
            card_html = self._render_menu_card_html(item, template_id, img_url)
            menu_cards.append(card_html)

        content['menu_items_html'] = "\n                ".join(menu_cards)

        # Step 6: Render operating hours HTML
        op_hours = content.get('operating_hours', [])
        # Kept for the SEO pass: this is the only path with STRUCTURED hours,
        # so it is the only one that can emit openingHoursSpecification.
        self._last_template_hours = op_hours if isinstance(op_hours, list) else []
        content['operating_hours_html'] = self._render_operating_hours_html(op_hours, template_id)

        # Step 7: Handle word explosion special placeholders
        if "word" in (template_id or "").lower() or "word_explosion" in (template_filename or "").lower():
            content['hero_title_words'] = self._wrap_words_fly(content.get('hero_title', ''))
            content['hero_description_words'] = self._wrap_words_fly(content.get('hero_description', ''))
            content['menu_section_title_words'] = self._wrap_words_fly(content.get('menu_section_title', ''))
            content['menu_section_description_words'] = self._wrap_words_fly(content.get('menu_section_description', ''))
            content['about_title_words'] = self._wrap_words_fly(content.get('about_title', ''))
            content['about_description_words'] = self._wrap_words_fly(content.get('about_description', ''))

        # Step 8: Fill template with content
        final_html = self._fill_template(template_html, content)

        await update_progress(80, "Finalizing website")

        total_time = time.time() - start_time
        logger.info("✅ Template generation complete")
        logger.info(f"   Final size: {len(final_html)} characters")
        logger.info(f"   ⏱️  Total time: {total_time:.1f}s")

        return final_html

    # ==================== FREE AUTO-FILL (missing image slots) ====================

    async def _classify_uploads_and_read_menu_board(self, request: WebsiteGenerationRequest) -> None:
        """Poster detection for the uploads, then — when the merchant typed
        no items and a poster is a menu board — the menu read from it.

        Two test merchants uploaded a photo of their menu board into step 06
        and typed nothing; both sites were built with invented cards. The
        board is the menu. Items read here are logged and attached to the
        request exactly like typed ones (``_last_menu_source = "ocr"``).
        """
        from app.services import image_roles as _roles
        _text_check = None
        if self._image_check_available():
            async def _text_check(url: str) -> bool:
                verdict = await image_vision_check.check_image(
                    url, "a photo for a business website", call_model=self._call_image_check_model,
                )
                return bool(verdict.has_text)
        shapes = await _roles.classify_uploads(request.uploaded_images, text_check=_text_check)
        posters = _roles.poster_urls(shapes)
        self._last_poster_uploads = list(posters)
        if posters:
            logger.info(f"🖼️ {len(posters)} poster-style upload(s) will be fitted, not cropped, and kept out of hero/about")
        self._last_menu_source = "supplied" if self._normalize_supplied_menu_items(getattr(request, "menu_items", None)) else "none"
        if self._last_menu_source == "supplied" or not posters:
            return
        if not (self.qwen_api_key or self.zai_api_key):
            logger.warning("🧾 Menu board uploaded with no typed items, but no vision model is configured — the menu cannot be read")
            return
        from app.services.menu_ocr import read_menu_from_image
        for url in posters[:2]:
            result = await read_menu_from_image(url, call_model=self._call_image_check_model)
            if result["is_menu"] and result["items"]:
                request.menu_items = [
                    {"name": it["name"], "price": it["price"], "category": it["category"]} for it in result["items"]
                ]
                self._last_menu_source = "ocr"
                priced = sum(1 for it in result["items"] if it["price"])
                logger.warning(
                    f"🧾 MENU READ FROM THE UPLOADED MENU BOARD: {len(result['items'])} item(s), {priced} priced "
                    f"— the merchant typed none. Review the page before publishing."
                )
                return

    def _enforce_brief_facts(self, html: str, request: WebsiteGenerationRequest, language: str = "ms") -> str:
        """Log every brief fact missing from the page and inject the
        merchant's own sentences as a notes block under the menu. Never
        raises; the missing list is kept on ``self._last_brief_facts``."""
        self._last_brief_facts = None
        try:
            from app.services import brief_facts as _bf
            facts = _bf.extract_key_facts(getattr(request, "description", None), getattr(request, "design_brief", None))
            if not facts:
                return html
            missing = _bf.missing_facts(html, facts)
            self._last_brief_facts = {"facts": len(facts), "missing": [f.text for f in missing]}
            if not missing:
                logger.info(f"📝 Brief facts: all {len(facts)} key fact(s) from the brief are on the page")
                return html
            for f in missing:
                logger.warning(f"📝 BRIEF FACT MISSING from the page ({f.kind}): {f.text!r}")
            html, injected = _bf.inject_notes_block(
                html, missing, language, items=self._normalize_supplied_menu_items(getattr(request, "menu_items", None)),
            )
            if injected:
                logger.warning(f"📝 Injected a notes block under the menu with {len(missing)} missing brief fact(s)")
            return html
        except Exception as err:
            logger.warning(f"📝 Brief facts check skipped: {err}")
            return html

    def _sells_food(self, request: WebsiteGenerationRequest) -> bool:
        """The same reading of the business the image auto-fill uses."""
        try:
            return self._autofill_prompt_category(request.description, getattr(request, "business_type", None)) == "food"
        except Exception:
            return True

    def _menu_item_image_pairs(self, request: WebsiteGenerationRequest, image_urls: Optional[Dict]) -> List[Tuple[str, str]]:
        """(item name, url) for every photo made or uploaded FOR an item:
        the auto-fill's ``gallery{i}``/``gallery{i}_name`` pairs, then named
        uploads. Poster uploads (menu boards) are never an item photo."""
        posters = list(getattr(self, "_last_poster_uploads", None) or [])
        try:
            from app.services.image_roles import same_image as _same
        except Exception:  # pragma: no cover - defensive
            _same = lambda a, b: a == b  # noqa: E731
        pairs: List[Tuple[str, str]] = []
        urls = image_urls or {}
        for prefix, top in (("gallery", 10), ("menuphoto", 60)):
            for i in range(1, top):
                url, name = urls.get(f"{prefix}{i}"), urls.get(f"{prefix}{i}_name")
                if isinstance(url, str) and url and name:
                    pairs.append((str(name), url))
        for img in (getattr(request, "uploaded_images", None) or []):
            if isinstance(img, dict) and img.get("url") and img.get("name"):
                pairs.append((str(img["name"]), str(img["url"])))
        return [(n, u) for n, u in pairs if not any(_same(u, p) for p in posters)]

    def _enforce_menu_fidelity(
        self,
        html: str,
        request: WebsiteGenerationRequest,
        *,
        wa_digits: str = "",
        language: str = "ms",
        model: str = "",
        image_urls: Optional[Dict] = None,
    ) -> str:
        """Fill the deterministic menu slot and reconcile the page's menu
        against the merchant's items. Never raises; the report is kept on
        ``self._last_menu_fidelity`` for the job diagnostics."""
        self._last_menu_fidelity = None
        try:
            items = _mf.normalize_items(self._normalize_supplied_menu_items(getattr(request, "menu_items", None)))
            if items and image_urls is not None:  # None = images off for this site
                items, _n_photos = _mf.attach_item_images(
                    items, self._menu_item_image_pairs(request, image_urls),
                    ai_urls=getattr(self, "_ai_image_urls", None) or (), food=self._sells_food(request),
                )
                if _n_photos:
                    logger.info(f"🍽️ Menu block: {_n_photos} item(s) carry their generated/uploaded photo")
            if not items:
                # Nothing supplied: nothing to reconcile, but an empty slot
                # must not ship as a blank box.
                html, _ = _mf.fill_menu_slot(html, "<!-- no menu data supplied -->")
                return html
            from app.services.whatsapp_prefill import order_prefill_for
            show_prices = bool(getattr(request, "show_prices", True))
            prefill = order_prefill_for(getattr(request, "description", ""), language, business_type="food")
            # A page styled with thick black outlines gets the bold/outline
            # menu block (square corners, 3px black borders).
            variant = "outline" if _mf.detect_outline_style(html) else "default"
            html, _font_var = _mf.ensure_font_heading_var(html)
            if _font_var:
                logger.info("🔤 Declared --font-heading on :root for the menu block")
            self._menu_photo_urls = [it.image_url for it in items if it.image_url]
            if _mf.use_deterministic_menu(items):
                block = _mf.render_menu_block(
                    items, language=language, wa_digits=wa_digits, show_prices=show_prices, order_prefill=prefill,
                    variant=variant,
                )
                html, filled = _mf.fill_menu_slot(html, block)
                logger.info(
                    f"🍽️ Deterministic menu: {len(items)} items "
                    f"{'rendered into the slot' if filled else 'SLOT MISSING — reconciling instead'} [model={model or 'unknown'}]"
                )
            html, report = _mf.reconcile_menu(
                html, items, language=language, wa_digits=wa_digits, show_prices=show_prices, order_prefill=prefill,
                variant=variant,
            )
            _mf.log_report(report, business=getattr(request, "business_name", ""), model=model)
            self._last_menu_fidelity = report.as_dict()
            # Per-item order links carry the ordering choices the brief
            # mentions (spice level, dine-in / take away) as blanks.
            from app.services.whatsapp_prefill import enrich_order_links
            html, _n_links = enrich_order_links(html, getattr(request, "description", ""), language, items=items)
            if _n_links:
                logger.info(f"💬 {_n_links} item order link(s) now carry the ordering choices from the brief")
            return html
        except Exception as err:
            logger.warning(f"🍽️ Menu fidelity skipped: {err}")
            return html

    # ------------------------------------------------------------------
    # Composed pages (quality system, stage 1)
    # ------------------------------------------------------------------

    async def _call_copy_model(self, prompt: str) -> Optional[str]:
        """One small text call for the page copy: GLM (when it is the copy
        writer), DeepSeek flash, then Qwen. Returns the raw reply or None;
        never raises."""
        from app.services.sections.copy import COPY_SYSTEM_PROMPT
        raw = None
        try:
            glm_timeout = min(AI_COPY_GLM_TIMEOUT_SECONDS, AI_COPY_TIMEOUT_SECONDS * GLM_FIRST_MAX_SHARE)
            glm_first = bool(AI_COPY_USE_GLM and self.zai_api_key)
            if glm_first:
                raw = await self._glm_json_call(
                    prompt, system_prompt=COPY_SYSTEM_PROMPT, temperature=AI_COPY_TEMPERATURE,
                    max_tokens=AI_COPY_GLM_MAX_TOKENS, reasoning_effort=AI_COPY_REASONING_EFFORT,
                    timeout=glm_timeout, step="copy",
                )
            if not raw and self.deepseek_api_key:
                raw = await self._call_deepseek(
                    prompt, temperature=AI_COPY_TEMPERATURE, model=self.deepseek_model,
                    system_prompt=COPY_SYSTEM_PROMPT, max_tokens=AI_COPY_MAX_TOKENS,
                )
            if not raw and not glm_first and self.zai_api_key:
                raw = await self._glm_json_call(
                    prompt, system_prompt=COPY_SYSTEM_PROMPT, temperature=AI_COPY_TEMPERATURE,
                    max_tokens=AI_COPY_GLM_MAX_TOKENS, reasoning_effort=AI_COPY_REASONING_EFFORT,
                    timeout=glm_timeout, step="copy",
                )
            if not raw and self.qwen_api_key:
                raw = await self._call_qwen(
                    COPY_SYSTEM_PROMPT + "\n\n" + prompt, temperature=AI_COPY_TEMPERATURE, max_tokens=AI_COPY_MAX_TOKENS,
                )
        except Exception as err:
            logger.warning(f"✍️ Copy model failed: {err}")
        return raw

    async def _write_copy(self, spec, *, timeout: Optional[float] = None):
        """The page copy as a validated ``Copy``; the deterministic fallback
        when no model answers in time. Never raises."""
        from app.services.sections.copy import build_copy_prompt, fallback_copy, parse_copy
        prompt = build_copy_prompt(spec)
        raw = None
        try:
            raw = await asyncio.wait_for(self._call_copy_model(prompt), timeout=timeout or AI_COPY_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            logger.warning(f"✍️ Copy step timed out after {timeout or AI_COPY_TIMEOUT_SECONDS:.0f}s — using fallback copy")
        except Exception as err:
            logger.warning(f"✍️ Copy step failed ({err}) — using fallback copy")
        copy = parse_copy(raw, spec) if raw else fallback_copy(spec)
        if copy.rejected:
            logger.info(f"✍️ Copy fields rejected (invented facts / placeholders): {copy.rejected}")
        logger.info(f"✍️ Copy ({copy.source}): headline={copy.headline!r} sub={copy.subheadline[:60]!r}")
        self._last_copy = copy.as_dict()
        return copy

    def _composed_spec_and_theme(
        self,
        request: WebsiteGenerationRequest,
        *,
        image_urls: Optional[Dict],
        plan: Optional[DesignPlan],
        color_mode: str,
        language: str,
        image_choice: str,
        poster_uploads: Sequence[str] = (),
    ):
        """The ``SiteSpec`` (merchant data + item photos) and the repaired
        ``Theme`` (from the plan) a composed page is built from."""
        from app.services.sections import build_spec, theme_from_plan
        wa_digits = self._normalize_wa_digits(request.whatsapp_number)
        urls = dict(image_urls or {}) if image_choice != "none" else {}
        items = _mf.normalize_items(self._normalize_supplied_menu_items(getattr(request, "menu_items", None)))
        if items and urls:
            items, _n_photos = _mf.attach_item_images(
                items, self._menu_item_image_pairs(request, urls), ai_urls=getattr(self, "_ai_image_urls", None) or (),
                food=self._sells_food(request),
            )
            if _n_photos:
                logger.info(f"🍽️ Composed menu: {_n_photos} item(s) carry their generated/uploaded photo")
        spec = build_spec(
            request, image_urls=urls, items=items, ai_image_urls=getattr(self, "_ai_image_urls", None) or (),
            poster_urls=poster_uploads, wa_digits=wa_digits, language=language, color_mode=color_mode,
        )
        if image_choice == "none":
            # "No images" means none: the merchant's uploads stay off the
            # page as a gallery too, not only as the hero and item photos.
            spec.gallery = []
        spec.gallery = self._checked_gallery(spec.gallery)
        theme = theme_from_plan(
            plan, color_mode=color_mode, design_style=getattr(request, "design_style", None),
            brand_colors=getattr(request, "colors", None),
        )
        self._last_theme = theme.as_dict()
        self._last_site_spec = spec.as_dict()
        self._menu_photo_urls = [it.image_url for it in items if it.image_url]
        return spec, theme

    def _checked_gallery(self, photos):
        """A generated gallery photo is shown only once the image check has
        looked at it and found no lettering.

        The check lets a picture through when it could not be reached, and
        the about / gallery text gate looks again after the page is built:
        a tile it then refuses is swapped for a picture already on the page
        or left empty under its label. A tile nobody has looked at stays
        off the page instead. With no image check configured nothing is
        looked at anywhere, and the photos stay as they are."""
        if not any(p.illustrative for p in photos) or not self._image_check_available():
            return photos
        from app.services.image_text_gate import _norm
        from app.services.sections.spec import drawn_gallery
        verdicts = {_norm(u): v for u, v in (getattr(self, "_image_verdicts", None) or {}).items()}

        def looked_at(url: str) -> bool:
            v = verdicts.get(_norm(url))
            return v is not None and v.checked and v.has_text is False

        kept = [p for p in photos if not p.illustrative or looked_at(p.url)]
        if len(kept) < len(photos):
            logger.info(f"🖼️ Gallery: {len(photos) - len(kept)} generated photo(s) left out, never checked for lettering")
        return drawn_gallery(kept)

    def _compose_html(self, spec, theme, copy, *, request: WebsiteGenerationRequest, language: str) -> str:
        """Compose the document and fill the menu slot. The maps / contact /
        WhatsApp slots are filled by ``TemplateService.inject_integrations``
        in the job worker, exactly as for a model-written page."""
        from app.services.sections import compose_page
        from app.services.whatsapp_prefill import enrich_order_links
        html = compose_page(spec, theme, copy, description=request.description)
        self._last_menu_fidelity = None
        if spec.items:
            from app.services.sections.render import cta_vertical, item_cta_label
            from app.services.whatsapp_prefill import item_prefill
            prefill = item_prefill(language, "food" if spec.is_food else cta_vertical(spec))
            block = _mf.render_menu_block(
                spec.items, language=language, wa_digits=spec.wa_digits, show_prices=spec.show_prices,
                order_prefill=prefill, order_label=item_cta_label(spec),
                variant=("outline" if theme.variant == "outline" else "default"),
                layout="smart",
            )
            html, filled = _mf.fill_menu_slot(html, block)
            logger.info(f"🍽️ Composed menu block: {len(spec.items)} items {'rendered' if filled else 'SLOT MISSING'}")
            html, _n_links = enrich_order_links(html, getattr(request, "description", ""), language, items=spec.items)
            self._last_menu_fidelity = {
                "supplied": len(spec.items), "matched": len(spec.items), "removed": 0, "corrected": 0,
                "appended": 0, "deterministic": True, "composed": True,
            }
        return html

    async def _generate_composed(
        self,
        request: WebsiteGenerationRequest,
        *,
        image_urls: Optional[Dict],
        plan: Optional[DesignPlan],
        color_mode: str,
        language: str,
        image_choice: str,
        ai_images_generated: int,
        poster_uploads: Sequence[str],
        step_timings: Dict[str, float],
        step_outcomes: Dict[str, str],
        update_progress,
        start_time: float,
        copy=None,
    ) -> AIGenerationResponse:
        """generate_website's tail for a COMPOSED page: spec + theme → copy →
        compose → menu block → brief-fact check → branding → SEO → quality
        floor → validation (no model repair). Nothing here rewrites layout."""
        import time
        self._last_plan_gate = None
        self._last_hierarchy = None
        spec, theme = self._composed_spec_and_theme(
            request, image_urls=image_urls, plan=plan, color_mode=color_mode, language=language,
            image_choice=image_choice, poster_uploads=poster_uploads,
        )
        logger.info(
            f"🧩 Composing page [mode={PAGE_MODE_DETERMINISTIC}] vertical={spec.vertical} items={len(spec.items)} "
            f"chips={len(spec.option_chips)} banners={len(spec.banners)} coming_soon={len(spec.coming_soon)} "
            f"theme={theme.variant}/{'dark' if theme.dark else 'light'} primary={theme.primary} "
            f"fonts={theme.display_font}+{theme.body_font} repairs={theme.repairs or 'none'}"
        )
        await update_progress(55, "Writing the copy")
        if copy is None:
            with _timed_step("copy", step_timings, step_outcomes):
                copy = await self._write_copy(spec)
        # The words of this build, kept so the page can be composed again
        # (the preview's words are the final page's words; late pictures).
        self._last_copy_obj = copy
        await update_progress(70, "Composing the page")
        with _timed_step("compose", step_timings, step_outcomes):
            html = self._compose_html(spec, theme, copy, request=request, language=language)
        # Safety nets that read the page rather than write layout.
        try:
            from app.services.data_consistency import reformat_prices
            html, _n_prices = reformat_prices(html)  # every RM amount as RM0.00 ("caj RM10." → "RM10.00.")
        except Exception as _price_err:
            logger.warning(f"💲 Price reformat skipped: {_price_err}")
        html = self._enforce_brief_facts(html, request, language)
        html = self._sanitize_sensitive_claims(html, request, image_urls)
        try:
            from app.services.branding import apply_branding
            html, _brand = apply_branding(
                html, business_name=request.business_name, primary=theme.primary, logo_url=getattr(request, "logo", None),
            )
            logger.info(f"🏷️ Branding applied: {_brand.as_dict()}")
        except Exception as _brand_err:
            logger.warning(f"🏷️ Branding skipped: {_brand_err}")
        html = self._inject_seo_metadata(
            html, request, image_urls if image_choice != "none" else None, operating_hours=self._structured_hours_for(request),
        )
        try:
            html, _floor = apply_quality_floor(html, language=language)
            if _floor.applied:
                logger.info(f"🧱 Quality floor applied: {_floor.applied}")
        except Exception as _floor_err:
            logger.warning(f"⚠️ Quality floor skipped: {_floor_err}")
        await update_progress(85, "Checking the page against your brief")
        html, _unbacked = self._enforce_copy_claims(html, request)
        with _timed_step("validation", step_timings, step_outcomes):
            # prompt="" → validate only; a composed page is never "repaired"
            # by a model rewrite.
            html, validation = await self._validate_and_repair(html, request, prompt="", model="composer")
        self._add_copy_claim_errors(validation, _unbacked)
        total_time = time.time() - start_time
        logger.info(f"✅ COMPOSED PAGE COMPLETE — {len(html)} chars in {total_time:.1f}s")
        self._log_timing_breakdown(step_timings, total_time)
        await update_progress(90, "Finalizing website")
        if request.include_ecommerce:
            integrations = ["Delivery System (to be injected)", "WhatsApp Contact", "Mobile Responsive", "Cloudinary Images"]
        else:
            integrations = ["WhatsApp", "Contact Form", "Mobile Responsive", "Cloudinary Images"]
        from app.services.sections.compose import section_order
        return AIGenerationResponse(
            html_content=html,
            css_content=None,
            js_content=None,
            meta_title=request.business_name,
            meta_description=f"{request.business_name} - {request.description[:150]}",
            sections=[n.replace("_", " ").title() for n in section_order(spec)],
            integrations_included=integrations,
            ai_images_count=ai_images_generated,
            validation_ok=validation.ok,
            validation_errors=validation.error_messages(),
            validation_warnings=[str(w) for w in validation.warnings],
            step_timings=step_timings,
            step_outcomes=step_outcomes,
            menu_fidelity=getattr(self, "_last_menu_fidelity", None),
        )

    def _inject_seo_metadata(
        self,
        html: str,
        request: WebsiteGenerationRequest,
        image_urls: Optional[Dict] = None,
        operating_hours: Optional[list] = None,
    ) -> str:
        """Add OG/Twitter/description tags and a schema.org JSON-LD block.

        Every field comes from merchant-supplied data or is omitted — a
        JSON-LD node asserting a fabricated address or price range would be
        the defect this pipeline was just fixed for, in the machine-readable
        form search engines actually trust.
        """
        if not html:
            return html
        try:
            subdomain = str(getattr(request, "subdomain", "") or "").strip()
            language = getattr(request, "language", "ms")
            language = getattr(language, "value", language) or "ms"
            try:
                biz_type = get_design_type(
                    detect_business_type(request.description), request.description
                )
            except Exception:
                biz_type = "general"

            meta = SeoMeta(
                business_name=request.business_name or "",
                description=request.description or "",
                subdomain=subdomain,
                site_url=f"https://{subdomain}.binaapp.my" if subdomain else "",
                hero_image=str((image_urls or {}).get("hero") or ""),
                address=str(getattr(request, "location_address", "") or ""),
                phone=self._normalize_wa_digits(
                    getattr(request, "whatsapp_number", None)
                ),
                language=language,
                business_type=biz_type,
                menu_items=self._normalize_supplied_menu_items(
                    getattr(request, "menu_items", None)
                ),
                operating_hours=operating_hours or [],
            )
            out = inject_seo_metadata(html, meta)
            if out != html:
                logger.info(
                    f"🔎 SEO metadata injected (og + json-ld, type={biz_type})"
                )
            return out
        except Exception as err:
            logger.warning(f"⚠️ SEO metadata injection failed: {err}")
            return html

    def _enforce_design_constraints(
        self, html: str, request: WebsiteGenerationRequest
    ) -> str:
        """Last line of defence for the two constraints a prompt cannot hold.

        Runs AFTER validation and its one repair attempt, so a model that can
        fix itself is given the chance first and this only ever touches output
        that is still wrong.

        1. Colour mode. "Gelap" is a toggle the merchant flipped, not a hint.
           A page that answers it with a cream background is repainted.
        2. Contrast. Palette tokens below WCAG AA are moved within their own
           hue, but only where a value exists that is readable on EVERY
           background the document paints — see contrast_guard.
        """
        if not html:
            return html

        # The mode the PROMPT was built with, not the raw toggle. The design
        # plan may overrule the toggle (the brief beats it; a gallery
        # template carries its own), and the generate path records that
        # resolution in _last_color_mode before the prompt is built. Reading
        # the toggle here instead is what split jojokitchen in two: plan →
        # dark, prompt → dark, model → a coherent dark page, guard → "the
        # merchant chose light" → neutrals repainted light under a dark nav,
        # dark hero scrims and white hairlines the repaint cannot see.
        requested = str(getattr(request, "color_mode", "") or "").lower()
        resolved = str(getattr(self, "_last_color_mode", "") or "").lower()
        color_mode = resolved if resolved in ("light", "dark") else requested
        if resolved in ("light", "dark") and requested in ("light", "dark") and resolved != requested:
            logger.info(
                f"🎨 Colour mode: toggle said {requested}, the design plan resolved "
                f"{resolved} — enforcing {resolved}, the mode the page was generated in"
            )
        if color_mode in ("light", "dark"):
            try:
                from app.services.color_mode_guard import detect_color_mode, enforce_color_mode
                palette = getattr(self, "_last_palette", None)
                # Logged on EVERY generation, agreement included. Silence used
                # to mean three different things — the guard agreed, the guard
                # never ran, or color_mode never arrived — and mkl shipped a
                # #FFFFFF page after a merchant picked Gelap with no line in
                # the log to say which of the three had happened.
                logger.info(
                    f"🎨 Colour mode requested={color_mode} "
                    f"page={detect_color_mode(html) or 'unstated'}"
                )
                html, report = enforce_color_mode(html, color_mode, palette)
                if report.repainted:
                    logger.warning(
                        f"🎨 Colour mode repaired: merchant chose {report.requested} "
                        f"but the page rendered {report.detected} "
                        f"(background {report.background}) — repainted deterministically"
                    )
                elif report.mismatch:
                    logger.warning(f"🎨 Colour mode mismatch not repaired: {report.notes}")
            except Exception as err:
                logger.warning(f"⚠️ Colour-mode enforcement failed: {err}")
        else:
            # Not a real choice, so nothing below can enforce one. Worth a
            # line: it is the difference between "the merchant wanted light"
            # and "the pick never reached generation".
            logger.info(
                f"🎨 Colour mode: no explicit pick on this request "
                f"(color_mode={getattr(request, 'color_mode', None)!r}) — not enforced"
            )

        try:
            from app.services.contrast_guard import enforce_contrast
            html, contrast = enforce_contrast(html)
            if contrast.repairs:
                logger.warning(
                    "🎨 Contrast repaired: "
                    + ", ".join(
                        f"{role} {old} → {new}"
                        for role, (old, new) in contrast.repairs.items()
                    )
                )
            for note in contrast.notes:
                logger.info(f"🎨 Contrast: {note}")
        except Exception as err:
            logger.warning(f"⚠️ Contrast enforcement failed: {err}")

        return html

    async def _validate_and_repair(
        self,
        html: str,
        request: WebsiteGenerationRequest,
        prompt: str = "",
        model: str = "",
    ) -> Tuple[str, ValidationResult]:
        """Validate generated HTML against the brief; one repair attempt.

        Returns (html, result). The html returned is the repaired version when
        the repair cleared the errors, otherwise the original — a repair that
        does not actually help is discarded rather than shipped.

        Every result is logged WITH the producing model, so after a few weeks
        of production data the fallback ordering can be tuned on evidence
        instead of intuition.
        """
        brief = brief_from_request(
            request,
            sanitizer_removals=getattr(self, "_last_sanitizer_trace", []),
            model=model,
        )
        result = validate_generated_site(html, brief)
        self._log_validation(result, request)

        if result.ok or not prompt:
            return html, result

        logger.warning(
            f"🧪 Validation failed ({len(result.errors)} error(s)) — "
            f"attempting ONE repair"
        )
        repair_prompt = (
            prompt
            + "\n\n=== VALIDATION FAILURES — THESE MUST BE FIXED ===\n"
            + "\n".join(f"- {e}" for e in result.errors)
            + "\n\nRegenerate the COMPLETE HTML with every failure above fixed. "
              "Do NOT invent data to satisfy a rule: if a value was not supplied, "
              "omit that element entirely. Output ONLY HTML."
        )
        try:
            repaired = await self._call_deepseek(
                repair_prompt, temperature=0.1, model=self.deepseek_model_pro
            )
        except Exception as err:
            logger.error(f"🧪 Validation repair call failed: {err}")
            return html, result

        if not repaired or "<" not in repaired:
            logger.error("🧪 Validation repair produced no usable HTML — keeping original")
            return html, result

        repaired = self._extract_html(repaired)
        # None means the repair pass came back truncated before any body content
        # — a blank page. Keep the original, which at least renders.
        if not repaired:
            logger.error("🧪 Validation repair returned no renderable page — keeping original")
            return html, result
        repaired = self._sanitize_sensitive_claims(repaired, request)
        brief_after = brief_from_request(
            request,
            sanitizer_removals=getattr(self, "_last_sanitizer_trace", []),
            model=model,
        )
        after = validate_generated_site(repaired, brief_after)
        self._log_validation(after, request, attempt="repair")

        if len(after.errors) < len(result.errors):
            logger.info(
                f"🧪 Repair improved validation: {len(result.errors)} → "
                f"{len(after.errors)} error(s)"
            )
            return repaired, after
        logger.warning("🧪 Repair did not improve validation — keeping original HTML")
        return html, result

    def _log_validation(
        self,
        result: ValidationResult,
        request: WebsiteGenerationRequest,
        attempt: str = "initial",
    ) -> None:
        """One structured line per validation, tagged with the producing model.

        This is the dataset that tells us which link in the GLM → DeepSeek →
        Qwen chain degrades most; do not make it conditional on failure.
        """
        payload = {
            "event": "generation_validation",
            "attempt": attempt,
            "model": result.model or "unknown",
            "business": getattr(request, "business_name", ""),
            "ok": result.ok,
            "error_codes": [e.code for e in result.errors],
            "warning_codes": [w.code for w in result.warnings],
        }
        if result.ok:
            logger.info(f"🧪 Validation PASSED {payload}")
        else:
            logger.error(f"🧪 Validation FAILED {payload}")
            for err in result.errors:
                logger.error(f"   ✗ {err}")
        for warn in result.warnings:
            logger.info(f"   ⚠ {warn}")

    def _sanitize_sensitive_claims(
        self,
        html: str,
        request: WebsiteGenerationRequest,
        image_urls: Optional[Dict] = None,
    ) -> str:
        """Deterministic sensitive-claim guard (Layer 2 of the invented-claims
        fix): strip religious/ownership identity, halal/certification,
        establishment-year and dietary claims that the merchant never
        provided, keeping any claim that IS present in the merchant's own
        data. Must run on EVERY generation path — GLM primary, DeepSeek
        fallback, and the template pipeline — because the prompt rules exist
        only on the GLM side and prompts cannot guarantee omission anyway.

        Source-of-truth fields: business name, description, address,
        uploaded-image names, and the gallery item names extracted from the
        merchant's own description (image_urls *_name keys).
        """
        if not html:
            return html
        sources: List[str] = [
            request.business_name or "",
            request.description or "",
            str(getattr(request, "location_address", "") or ""),
        ]
        for img in (request.uploaded_images or []):
            if isinstance(img, dict) and img.get("name"):
                sources.append(str(img["name"]))
        for key, value in (image_urls or {}).items():
            if key.endswith("_name") and value:
                sources.append(str(value))
        for item in self._normalize_supplied_menu_items(
            getattr(request, "menu_items", None)
        ):
            sources.append(item["name"])
            if item.get("description"):
                sources.append(item["description"])

        _lang = getattr(request, "language", "ms")
        _lang = getattr(_lang, "value", _lang) or "ms"
        sanitized, trace = sanitize_sensitive_claims_traced(html, sources, _lang)
        # The trace is what the post-generation validator asserts on (a bare
        # deletion is an ERROR), so keep the last one addressable.
        self._last_sanitizer_trace = trace
        if trace:
            _subbed = sum(1 for t in trace if t.get("substitution"))
            logger.info(
                f"🛡 Sensitive-claim sanitizer handled {len(trace)} unverified "
                f"claim(s) — {_subbed} substituted, {len(trace) - _subbed} removed: "
                f"{[t['claim'] for t in trace]}"
            )
        return sanitized

    def _resolve_autofill_image_cap(self, max_ai_images: Optional[int]) -> int:
        """Effective AI-image cap for the auto-fill pass.

        Caller quota None/absent → no plan constraint applies → the
        free-by-default budget (FREE_AI_IMAGES_PER_SITE, default 6). An
        EXPLICIT zero (or negative) means the plan system said no — quota
        exhausted this month, or the plan forbids AI images — so auto-fill
        generates NOTHING; the free default must never silently override
        that decision. A positive quota lower than the free budget still
        wins (min). Plan quota COMPUTATION (websites.py) is untouched: this
        only interprets the value it is handed.
        """
        free_default = free_ai_images_per_site()
        if max_ai_images is None:
            return free_default
        return min(max(0, max_ai_images), free_default)

    # Keywords marking creative-services businesses (photography, videography,
    # event coverage) whose sellable output is the WORK itself — a wedding
    # moment, a portrait session — not a physical good on a shelf.
    _CREATIVE_BUSINESS_KEYWORDS = (
        "photograph",      # photography / photographer
        "fotografi",
        "jurugambar",
        "videograf",       # videografi / videographer
        "videography",
        "cinematograph",
        "photo booth",
        "event coverage",
    )

    def _autofill_prompt_category(
        self, description: str, business_type: Optional[str] = None
    ) -> str:
        """Prompt-template category for auto-fill images.

        Returns 'food' | 'creative' | 'services' | 'retail' | 'generic'.
        The subject of every auto-fill image must be the business's OUTPUT —
        the dish, the shot, the service being performed, the product — never
        its premises or equipment, so the template set is chosen by what the
        business produces.

        Salon/barber/beauty and other service businesses map to 'services'
        (specialist-at-work compositions + service-name gallery cards), NOT
        'retail' or 'generic' — a hair salon must never get product-shot
        prompts or "Produk Pilihan"-style retail card names.
        """
        explicit = normalize_business_type(business_type)
        # 'general' ("Lain-lain — Custom, bercerita AI") is the one picker
        # value that is NOT an answer: the merchant is saying "none of these
        # fit, you figure it out". Treating that click as a positive vote for
        # retail reads more into it than they put there, and the risk is
        # asymmetric — this market is F&B-heavy, so a caterer, food truck,
        # kuih seller or home baker who doesn't see themselves as "Restoran"
        # is far more likely than a retailer skipping "Pakaian". So an
        # explicit 'general' defers to the scorer exactly as 'auto' does.
        # Every other explicit pick stays authoritative and un-overridable.
        authoritative = explicit if (explicit and explicit != "general") else None
        btype = authoritative or detect_business_type(description)
        low = (description or "").lower()

        def _creative() -> bool:
            return any(k in low for k in self._CREATIVE_BUSINESS_KEYWORDS)

        if btype in ("food", "bakery"):
            category = "food"
        elif btype == "clothing":
            category = "retail"
        elif btype == "salon":
            # A salon is never 'creative' — it sells the work done on a
            # client, not photographs of it.
            category = "services"
        elif btype == "services":
            # 'creative' has no value of its own in the create-page picker,
            # so a photographer/videographer picks "services". Let the
            # creative keywords refine that; never let food words touch it.
            category = "creative" if _creative() else "services"
        else:  # 'general' — the scorer found no vertical signal at all
            if _creative():
                category = "creative"
            elif self._is_food_business(description):
                # Nothing scored: a food word is the only evidence there is,
                # so it may decide. Reached for 'auto' AND for an explicit
                # 'lain-lain', which defers here by design (see above).
                category = "food"
            else:
                category = "retail"

        _source = "explicit" if authoritative else (
            "explicit-general → deferred to classifier" if explicit
            else "classified-from-description"
        )
        logger.info(
            f"🏷️ Image prompt category={category} "
            f"[business_type={btype} source={_source}]"
        )
        return category

    # Appended to EVERY AI-image prompt (hero, gallery/portfolio items,
    # food-pass images): glm-image renders text well only when deliberately
    # instructed — incidental scene signage (storefront signs, hanging
    # menus, product labels) comes out as garbled pseudo-text, so no
    # generated image may carry lettering at all. Originally applied to
    # hero prompts only; gallery/item prompts shipped without it and their
    # card-title subjects ("Produk Pilihan" etc.) came back baked into the
    # image as garbled text — hence the blanket enforcement now.
    # Round 2: the universal negative (image_subjects.NEGATIVE_PROMPT) — one
    # wording everywhere, including "no people's faces".
    _NO_TEXT_SUFFIX = image_subjects.NEGATIVE_PROMPT
    # Legacy alias — earlier code/tests reference the hero-specific name.
    _HERO_NO_TEXT_SUFFIX = _NO_TEXT_SUFFIX

    # Style clause for sites built with the Doodle Cartoon design
    # personality: their AI images must be cartoon illustrations, not
    # photographs — a photorealistic nasi lemak inside a hand-drawn page
    # breaks the whole look. Stated as a strong POSITIVE clause because the
    # Z.ai / GLM-Image endpoint accepts no negative prompt; the Stability
    # path adds photo-exclusion negatives as defence in depth.
    _DOODLE_IMAGE_STYLE = (
        "cute hand-drawn cartoon illustration, doodle art style, thick clean "
        "dark outlines, flat bright cheerful colors, playful sticker-like "
        "composition, simple cream paper background, kawaii charm, 2D flat "
        "vector illustration, NOT a photograph, no photorealism"
    )
    #: Extra Stability negatives for doodle images only.
    _DOODLE_NEGATIVE_TERMS = "photorealistic, photograph, realistic photo, 3d render"

    # Couple-composition clause baked into every wedding/creative image prompt
    # (hero + portfolio items). BinaApp serves Malaysian merchants — largely
    # Muslim wedding/photography vendors — and the image models were otherwise
    # free to render same-gender couples into generated wedding portfolios,
    # which does not fit this market. Enforced as an explicit POSITIVE clause
    # because the Z.ai / GLM-Image endpoint accepts no negative prompt, so the
    # only lever there is the prompt text itself. The Stability paths add the
    # matching exclusions via _IMAGE_NEGATIVE_PROMPT as defence in depth.
    _COUPLE_COMPOSITION_CLAUSE = (
        "any couple, newlyweds, or romantic pairing shown must be a bride and "
        "groom together — one woman and one man, a traditional opposite-gender "
        "couple"
    )

    # Negative-prompt terms shared by the Stability generation calls. Extends
    # the usual quality negatives with same-gender-couple exclusions so
    # generated wedding/portrait imagery never depicts a same-sex pairing
    # (see _COUPLE_COMPOSITION_CLAUSE). Harmless for non-couple subjects
    # (food, products, interiors) — the terms simply never apply.
    _IMAGE_NEGATIVE_PROMPT = (
        "text, letters, words, writing, typography, caption, subtitle, "
        "watermark, signature, logo, signage, menu board, price tag, label, "
        "blurry, bad quality, cartoon, illustration, anime, drawing, sketch, "
        "low resolution, same-sex couple, gay couple, lesbian couple, "
        "two brides, two grooms, two men as a romantic couple, "
        "two women as a romantic couple"
    )

    def _with_no_text_suffix(self, prompt: str) -> str:
        """Append the no-text suffix unless the prompt already carries one.

        Idempotent by substring check so prompts built by the template
        helpers (which embed the suffix) don't get it twice when they pass
        through the provider dispatchers, which apply it as a safety net.
        """
        if not prompt:
            return prompt
        if "no text" in prompt.lower():
            return prompt
        return f"{prompt}, {self._NO_TEXT_SUFFIX}"

    def _apply_doodle_image_style(self, prompt: str) -> str:
        """Restyle an image prompt from photography to cartoon illustration.

        Photography wording is REPLACED (not merely outweighed): diffusion
        models blend contradictory style words, and "professional food
        photography ... cartoon illustration" comes back as a half-real
        uncanny middle. Idempotent via the style-clause substring check.
        """
        if not prompt:
            return prompt
        if "doodle art style" in prompt:
            return prompt
        styled = re.sub(
            r"photorealistic|photography|photograph",
            "illustration",
            prompt,
            flags=re.IGNORECASE,
        )
        styled = re.sub(r"\brealistic\b", "charming", styled, flags=re.IGNORECASE)
        return f"{styled}, {self._DOODLE_IMAGE_STYLE}"

    def _shape_image_prompt(self, prompt: str, food: bool, doodle: bool = False) -> str:
        """The final prompt every provider path sends.

        food=True routes through the Malaysian-dish mapping (curated,
        appetizing, photo-styled); doodle=True then restyles whatever came
        out into a cartoon illustration — so a doodle site's nasi lemak is
        still recognisably nasi lemak, just drawn instead of shot.
        """
        shaped = (
            self._get_malaysian_prompt(prompt) if food
            else self._with_no_text_suffix(prompt)
        )
        if doodle:
            shaped = self._apply_doodle_image_style(shaped)
        return shaped

    @staticmethod
    def _is_doodle_request(request) -> bool:
        """True when this generation asked for the Doodle Cartoon design.

        Mirrors DesignSystem.build()'s resolution: the explicit picker choice
        (design_style) wins, else doodle words in the description. The seeded
        pools never produce doodle on their own, so nothing else can.
        """
        if getattr(request, "design_style", None) == "doodle":
            return True
        try:
            from app.services.design_system import extract_design_preferences

            description = getattr(request, "description", "") or ""
            return extract_design_preferences(description)["style_hint"] == "doodle"
        except Exception:
            return False

    @staticmethod
    def _autofill_business_context(business_name: str, description: str) -> str:
        """Short business-grounding clause for auto-fill image prompts.

        Every AI-image prompt must carry the business context (name +
        description) alongside the card title. Without it, a generic
        extracted/fallback card name ("Koleksi Terbaru", "Produk Pilihan")
        was the ENTIRE subject the image model saw — on the gogoo phone
        shop that produced a handbag, cosmetic bottles, a cream jar and a
        mug for the four product cards while the hero (whose prompt did
        carry the business type) came out correct.
        """
        parts = []
        name = (business_name or "").strip()
        desc = re.sub(r"\s+", " ", description or "").strip()
        # Skip the name when the description already opens with it — many
        # merchants write "Kedai X, jual …" and the doubled name is noise.
        if name and not desc.lower().startswith(name.lower()):
            parts.append(name)
        if desc:
            parts.append(desc[:100])
        return ", ".join(parts)

    #: Prompt-template category → the vertical the subject table is keyed on.
    _CATEGORY_TO_VERTICAL = {"services": "services", "creative": "services", "retail": "general", "generic": "general"}

    def _autofill_hero_prompt(
        self, category: str, biz_type: str, business_context: str = "",
        food_subtype: str = "general", merchant_prompt: Optional[str] = None,
        direction_cue: Optional[str] = None,
        subject: Optional["image_subjects.ImageSubject"] = None,
    ) -> str:
        """Hero banner prompt per category.

        Always a lively showcase of the business's output — never an empty
        premises or equipment shot. The food hero is deliberately
        food-centric (abundant dishes, close-up plating, hands serving)
        rather than a storefront/interior scene, where signboards naturally
        appear and render as garbled AI text. Every category carries the
        no-text suffix for the same reason, and every non-food category
        carries the business context (see _autofill_business_context) so
        the model knows what business the scene belongs to.

        Within food, `food_subtype` ('bakery' | 'drinks' | 'general') keeps
        the hero on-subject: a cake/pastry shop must not get a savoury
        nasi-lemak spread (the "kedai cake shows kuih" mismatch), and a drinks
        stall must not get a plate of rice.
        """
        # The merchant described the hero they want. That answer beats every
        # template below — they are guessing at intent, and the merchant is
        # not. Only the no-text suffix is appended (garbled AI lettering is
        # never wanted, whoever wrote the prompt).
        merchant_prompt = (merchant_prompt or "").strip()
        # Round 2 (§A1): every non-F&B image starts with the category's
        # subject clause, F&B wording is scrubbed, and the universal negative
        # is appended — a laundry never gets a chef or a handshake.
        if subject is None and category != "food":
            subject = image_subjects.subject_for(self._CATEGORY_TO_VERTICAL.get(category, "general"), business_context, biz_type)
        if subject is not None and category != "food":
            # The couple clause only belongs on a scene that has people in
            # it; on a people-free scene it is what puts a couple there.
            _extra = self._COUPLE_COMPOSITION_CLAUSE if (
                category == "creative" and "no people" not in subject.hero_clause
            ) else None
            locked = image_subjects.lock_prompt("hero", subject, context=business_context, extra=_extra)
            if merchant_prompt:
                # The merchant's own words lead; the category clause still
                # locks the subject behind them.
                # The merchant's own picture may have people in it, so the
                # couple clause stays with it.
                # couple clause stays with it, people are kept faceless, and
                # the clause's own "no people" does not contradict them.
                _couple = (
                    f"{self._COUPLE_COMPOSITION_CLAUSE}, any people only in silhouette or seen from behind, no visible faces"
                    if category == "creative" else None
                )
                _clause = subject.hero_clause.replace(", no people", "") if _couple else subject.hero_clause
                locked = image_subjects.with_negative(
                    f"{image_subjects.scrub_fnb_wording(merchant_prompt)}, {_clause}"
                    + (f", {_couple}" if _couple else "")
                )
            elif (direction_cue or "").strip():
                _cue = image_subjects.scrub_brands(image_subjects.scrub_fnb_wording(direction_cue.strip()))
                if subject.key == "clothing":
                    _cue = image_subjects.garment_words(_cue)
                locked = image_subjects.with_negative(
                    f"{subject.hero_clause}, {_cue}"
                    + (f", {_extra}" if _extra else "")
                )
            logger.info(f"🖼️ Hero prompt: CATEGORY-LOCKED [{subject.key}]: {locked!r}")
            return locked
        if merchant_prompt:
            logger.info(
                f"🖼️ Hero prompt: MERCHANT-SUPPLIED (overriding category="
                f"{category!r} template): {merchant_prompt!r}"
            )
            return f"{merchant_prompt}, {self._NO_TEXT_SUFFIX}"
        # Two-pass generation writes the hero prompt from the design plan:
        # the direction's dish-specific cue merged with the merchant's
        # signature items (see image_intelligence.direction_hero_cue).
        direction_cue = (direction_cue or "").strip()
        if direction_cue:
            logger.info(f"🖼️ Hero prompt: FROM DESIGN PLAN: {direction_cue!r}")
            return f"{direction_cue}, {self._HERO_NO_TEXT_SUFFIX}"

        ctx = f", for the business: {business_context}" if business_context else ""
        if category == "food":
            if food_subtype == "bakery":
                return (
                    "Beautiful display of freshly baked cakes and pastries, "
                    "elegant decorated celebration cake as the centrepiece, "
                    "cupcakes and sweet treats on a styled dessert table, soft "
                    "natural light, close-up, appetizing bakery food "
                    f"photography{ctx}, {self._HERO_NO_TEXT_SUFFIX}"
                )
            if food_subtype == "drinks":
                return (
                    "Refreshing display of colourful drinks and beverages in "
                    "glasses, fresh garnish, ice and condensation, bright "
                    "inviting light, close-up, appetizing beverage "
                    f"photography{ctx}, {self._HERO_NO_TEXT_SUFFIX}"
                )
            return (
                "Abundant spread of delicious Malaysian dishes covering a "
                "table, close-up plated food, hands serving food, warm "
                "ambience, shallow depth of field, appetizing food "
                f"photography{ctx}, {self._HERO_NO_TEXT_SUFFIX}"
            )
        if category == "creative":
            return (
                f"Artistic showcase of {biz_type} work{ctx}, cinematic silhouette "
                f"composition at golden hour, elegant venue backdrop, "
                f"professional photography, {self._COUPLE_COMPOSITION_CLAUSE}, "
                f"{self._NO_TEXT_SUFFIX}"
            )
        if category == "services":
            # The service being performed is the subject — a stylist mid-cut,
            # a specialist with a client — never products on shelves.
            return (
                f"Skilled {biz_type} professional at work with a client{ctx}, "
                f"dynamic in-action moment, warm modern interior, shallow "
                f"depth of field, professional photography, {self._NO_TEXT_SUFFIX}"
            )
        if category == "retail":
            return (
                f"Attractive arrangement of {biz_type} products{ctx}, lifestyle "
                f"commercial photography, warm inviting lighting, clean "
                f"modern styling, {self._NO_TEXT_SUFFIX}"
            )
        return (
            f"Professional photography showcasing {biz_type} work in action{ctx}, "
            f"warm lighting, high quality, {self._NO_TEXT_SUFFIX}"
        )

    def _autofill_item_prompt(
        self, category: str, name: str, biz_type: str, business_context: str = "",
        subject: Optional["image_subjects.ImageSubject"] = None,
        variant: int = 0,
    ) -> str:
        """Per-item prompt: the item itself is ALWAYS the subject.

        Never prompts for studios, equipment, or empty premises — those can
        only appear when the item name itself names them (the name IS the
        subject, verbatim).

        Every non-food template embeds the BUSINESS CONTEXT (name +
        description via _autofill_business_context) alongside the item name.
        The retail template used to send ONLY the card title — a generic
        fallback title like "Koleksi Terbaru" gave the image model no real
        subject, so a phone shop's product cards came back as a handbag,
        cosmetics, a cream jar and a mug (the gogoo bug). The business
        context anchors every card to what the shop actually sells.

        food returns the raw item name: _generate_image(food=True) maps it
        through _get_malaysian_prompt, which yields a curated appetizing
        plated-dish prompt for known dishes and a food-photography fallback
        otherwise (both carry the no-text suffix). Every non-food template
        below embeds the no-text suffix directly — gallery/portfolio images
        must never render lettering (see _NO_TEXT_SUFFIX).
        """
        ctx = f", for the business: {business_context}" if business_context else ""
        if category == "food":
            # The DISH, not the menu label: "Set Panglima Signature – Ayam
            # Gepuk Telur Mata" made glm-image letter the label into every
            # photo (rejected twice by the text gate, card left text-only).
            return image_subjects.food_dish_subject(name)
        if subject is None:
            # The business decides the subject (its words and vertical), not
            # the item name — a "Studio Lighting Kit" sold by a camera shop is
            # a product shot, not a photo studio.
            subject = image_subjects.subject_for(self._CATEGORY_TO_VERTICAL.get(category, "general"), business_context, biz_type)
        if subject is not None:
            # Round 2 (§A1): category-locked, F&B-scrubbed, negative appended.
            _people_free = bool(subject.scene_clauses) or "no people" in subject.item_clause
            return image_subjects.lock_prompt(
                "item", subject, item=name, context=business_context,
                extra=(self._COUPLE_COMPOSITION_CLAUSE if (category == "creative" and not _people_free) else None),
                variant=variant,
            )
        if category == "creative":
            # The type of work named by the item is the subject; favour
            # artistic compositions (silhouettes, candid details, venue)
            # over close-up faces.
            return (
                f"{name}, artistic professional photography{ctx}, cinematic "
                f"composition, silhouette and candid detail shots, beautiful "
                f"venue backdrop, golden hour lighting, emotional storytelling, "
                f"{self._COUPLE_COMPOSITION_CLAUSE}, {self._NO_TEXT_SUFFIX}"
            )
        if category == "services":
            # The named service being performed on a client is the subject
            # (e.g. "Pewarnaan Rambut" → stylist colouring a client's hair),
            # never a product shot.
            return (
                f"{name}, professional {biz_type} service photography{ctx}, "
                f"specialist performing the service on a client, candid "
                f"in-action shot, modern interior backdrop, shallow depth "
                f"of field, {self._NO_TEXT_SUFFIX}"
            )
        if category == "retail":
            # The item must be shown as a product THIS business sells — the
            # business type and context are what stop a generic card title
            # from producing an unrelated product shot.
            return (
                f"Professional product photography of {name}, a {biz_type} "
                f"product{ctx}, clean background, "
                f"soft studio lighting, high detail, commercial product shot, "
                f"{self._NO_TEXT_SUFFIX}"
            )
        return (
            f"Professional photography of {name}, {biz_type}{ctx}, high quality, "
            f"sharp focus, {self._NO_TEXT_SUFFIX}"
        )

    #: Vision models the provider said do not exist (404 model_not_found),
    #: skipped for the rest of the process instead of costing a round trip
    #: on every image. agp.binaapp.my: qwen-vl-max 404'd on every check.
    _missing_vision_models: set = set()

    async def _call_image_check_model(self, messages: List[Dict]) -> Optional[str]:
        """Vision call for the image check: Qwen-VL first (the brief's
        reviewer), GLM-4.5V as the fallback. None when neither answers.

        GLM-4.5V is a reasoning model: with thinking on and a 300-token cap
        it spent the whole budget reasoning and answered 200 with empty
        content, so every image "passed (unchecked)". Thinking is disabled
        for the check (a 400 about the field retries without it), the cap is
        IMAGE_CHECK_MAX_TOKENS, and a verdict left in ``reasoning_content``
        is still used."""
        attempts: List[Tuple[str, str, str, bool]] = []
        if self.qwen_api_key:
            attempts.append((self.qwen_base_url, self.qwen_api_key, os.getenv("IMAGE_CHECK_QWEN_MODEL", "qwen-vl-max"), False))
        if self.zai_api_key:
            attempts.append((self.zai_base_url, self.zai_api_key, DESIGN_CRITIQUE_MODEL, True))
        for base_url, key, model, is_glm in attempts:
            if (base_url, model) in self._missing_vision_models:
                continue
            body = {"model": model, "messages": messages, "temperature": 0.0, "max_tokens": IMAGE_CHECK_MAX_TOKENS}
            if is_glm:
                body["thinking"] = {"type": "disabled"}
            try:
                async with httpx.AsyncClient(timeout=IMAGE_CHECK_TIMEOUT_SECONDS) as client:
                    url = f"{base_url.rstrip('/')}/chat/completions"
                    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
                    r = await client.post(url, headers=headers, json=body)
                    if r.status_code == 400 and "thinking" in body and self._is_thinking_rejection(r):
                        body.pop("thinking", None)
                        r = await client.post(url, headers=headers, json=body)
                if r.status_code == 404 and re.search(r"model_not_found|model not exist|does not exist", r.text or "", re.IGNORECASE):
                    self._missing_vision_models.add((base_url, model))
                    logger.error(
                        f"👁️ Image check model {model} does not exist on {base_url} (404) — skipped from now on. "
                        f"Set IMAGE_CHECK_QWEN_MODEL to a vision model this key can use."
                    )
                    continue
                if r.status_code != 200:
                    logger.warning(f"👁️ Image check model {model} ❌ {r.status_code}: {r.text[:160]}")
                    continue
                choice = (r.json().get("choices") or [{}])[0]
                message = choice.get("message") or {}
                content = message.get("content", "")
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                if not (content and str(content).strip()):
                    reasoning = str(message.get("reasoning_content") or "")
                    if "{" in reasoning and "has_text" in reasoning:
                        content = reasoning[reasoning.rfind("{", 0, reasoning.rfind("has_text")):]
                if content and str(content).strip():
                    return str(content)
                logger.warning(
                    f"👁️ Image check model {model} answered with no usable content "
                    f"(finish_reason={choice.get('finish_reason')!r}) — image would pass unchecked"
                )
            except Exception as err:
                logger.warning(f"👁️ Image check model {model} failed: {err}")
        return None

    def _remember_image_verdict(self, url: str, verdict) -> None:
        cache = getattr(self, "_image_verdicts", None)
        if cache is None:
            cache = self._image_verdicts = {}
        if url and verdict is not None:
            cache[url] = verdict

    async def _gate_about_gallery_images(
        self, html: str, request: WebsiteGenerationRequest, image_urls: Optional[Dict] = None,
    ) -> str:
        """About / gallery images go through the same no-text check as the
        menu images (see image_text_gate). Never raises."""
        if not html or not self._image_check_available():
            return html
        try:
            from app.services.image_text_gate import gate_section_images

            async def _check(url: str):
                verdict = await image_vision_check.check_image(
                    url, "a photo for a business website", call_model=self._call_image_check_model,
                )
                self._remember_image_verdict(url, verdict)
                return verdict

            uploads = [
                (img.get("url") if isinstance(img, dict) else str(img))
                for img in (getattr(request, "uploaded_images", None) or [])
            ]
            urls = image_urls or {}
            pool = [urls.get("hero")] + [urls.get(f"gallery{i}") for i in range(1, 10)]
            pool = [u for u in pool if isinstance(u, str) and u]
            html, report = await gate_section_images(
                html, check=_check, verdicts=getattr(self, "_image_verdicts", None) or {},
                uploads=[u for u in uploads if u], clean_pool=pool,
                alt_fallback=str(getattr(request, "business_name", "") or ""),
            )
            if report.changed or report.unchecked:
                logger.info(
                    f"👁️ About/gallery text gate: checked={len(report.checked)} replaced={len(report.replaced)} "
                    f"removed={len(report.removed)} unchecked={len(report.unchecked)}"
                )
            return html
        except Exception as err:
            logger.warning(f"👁️ About/gallery text gate skipped: {err}")
            return html

    def _image_check_available(self) -> bool:
        return image_check_enabled() and bool(self.qwen_api_key or self.zai_api_key)

    async def _vision_gate_image(
        self,
        url: str,
        prompt: str,
        slot_key: str,
        *,
        subject: Optional["image_subjects.ImageSubject"],
        is_food: bool,
        zai_phase: Optional[Dict] = None,
        doodle: bool = False,
        final_prompt: Optional[str] = None,
        verbatim: bool = False,
        named: bool = True,
        item_name: Optional[str] = None,
    ) -> Optional[str]:
        """Round 2 (§A2): check a generated image; regenerate once with a
        stricter prompt on failure; drop it on a second failure. The
        rejection reason is always logged. Without a vision model the image
        passes (never blocks generation).

        ``final_prompt`` (first/"Set" category menu items) buys a THIRD
        attempt with a plain dish-only prompt, sent verbatim, before the
        photo is dropped — Set Panglima Krispy lost its photo to two
        lettered images."""
        if not self._image_check_available():
            return url
        # What the check expects is built from the same spec as the prompt
        # (the category's label + the scene this prompt asked for), so it
        # cannot ask for a picture the prompt did not draw.
        label = image_subjects.expected_subject(subject, prompt)
        note = subject.vision_note if subject is not None else ""
        # A fishmonger's goods are food: the category says so itself.
        _food_ok = is_food or bool(subject is not None and subject.food_allowed)
        verdict = await self._timed_image_check(zai_phase, url, label, note)
        self._remember_image_verdict(url, verdict)
        failures = verdict.failures(food_allowed=_food_ok)
        if not failures:
            logger.info(f"👁️ Image check {slot_key}: pass ({'checked' if verdict.checked else 'unchecked'})")
            return url
        logger.warning(f"👁️ Image check {slot_key}: REJECTED — {'; '.join(failures)} [{verdict.reason}] — regenerating stricter")
        self._last_image_rejections.append({"slot": slot_key, "reasons": failures, "reason": verdict.reason, "outcome": "retried"})
        _variant = image_subjects.slot_variant(slot_key)
        strict = image_subjects.stricter_prompt(prompt, subject, _variant, named=named, item=item_name)
        if subject is not None and final_prompt == strict:
            # A last attempt is never the picture that was just refused.
            final_prompt = image_subjects.plain_scene_prompt(subject, _variant + 2)
        try:
            if zai_phase is not None:
                zai_phase["regenerated"] = zai_phase.get("regenerated", 0) + 1
            retry = await self._generate_image(strict, food=(is_food and not verbatim), zai_phase=zai_phase, doodle=doodle)
        except Exception as err:
            logger.warning(f"👁️ Image check {slot_key}: stricter regeneration failed: {err}")
            retry = None
        if retry:
            label = image_subjects.expected_subject(subject, strict)
            verdict2 = await self._timed_image_check(zai_phase, retry, label, note)
            self._remember_image_verdict(retry, verdict2)
            failures2 = verdict2.failures(food_allowed=_food_ok)
            if not failures2:
                logger.info(f"👁️ Image check {slot_key}: pass on stricter retry")
                return retry
            logger.warning(
                f"👁️ Image check {slot_key}: REJECTED AGAIN — {'; '.join(failures2)} [{verdict2.reason}]"
                + (" — final dish-only attempt" if final_prompt else " — dropping image, typographic tile instead")
            )
        else:
            logger.warning(f"👁️ Image check {slot_key}: no stricter image produced"
                           + (" — final dish-only attempt" if final_prompt else " — dropping image, typographic tile instead"))
        if final_prompt:
            try:
                last = await self._generate_image(final_prompt, food=False, zai_phase=zai_phase, doodle=doodle)
            except Exception as err:
                logger.warning(f"👁️ Image check {slot_key}: dish-only regeneration failed: {err}")
                last = None
            if last:
                label = image_subjects.expected_subject(subject, final_prompt)
                verdict3 = await self._timed_image_check(zai_phase, last, label, note)
                self._remember_image_verdict(last, verdict3)
                failures3 = verdict3.failures(food_allowed=_food_ok)
                if not failures3:
                    logger.info(f"👁️ Image check {slot_key}: pass on the dish-only attempt (3/3)")
                    self._last_image_rejections.append({"slot": slot_key, "reasons": failures, "reason": verdict.reason, "outcome": "passed_on_attempt_3"})
                    return last
                logger.warning(f"👁️ Image check {slot_key}: REJECTED 3/3 — {'; '.join(failures3)} [{verdict3.reason}] — dropping image, typographic tile instead")
        self._last_image_rejections.append({"slot": slot_key, "reasons": failures, "reason": verdict.reason, "outcome": "dropped"})
        return None

    async def _autofill_missing_images(
        self,
        request: WebsiteGenerationRequest,
        image_urls: Dict,
        max_ai_images: Optional[int] = None,
        zai_phase: Optional[Dict] = None,
        hero_cue: Optional[str] = None,
        progress_callback: Optional[Callable[[int, int], Awaitable[None]]] = None,
        on_slots: Optional[Callable[[List[Tuple[str, Optional[str]]]], None]] = None,
        wall_seconds: Optional[float] = None,
    ) -> int:
        """Auto-fill hero/gallery slots that uploads didn't cover (free-by-default).

        ``progress_callback(done, total)`` is awaited after each image
        finishes (generated or failed) so the caller can report progress
        during the longest step of the pipeline. Its errors are swallowed.

        Mutates image_urls in place: the hero slot and any empty gallery1..4
        slots get AI-generated images via _generate_image (Z.ai GLM-Image),
        one image per REAL menu/product
        item. Item names come from request.menu_items when the merchant
        supplied them (source of truth), otherwise from extraction against
        the merchant's own description. Extraction that yields nothing leaves
        slot_names EMPTY — the gallery renders fewer cards and the prompt asks
        for a placeholder section, rather than naming cards after the
        business. Generation is hard-capped by
        _resolve_autofill_image_cap. A failed generation falls back to the
        Bug-2 stock-image pool so the slot never ships blank; pool-filled
        slots do NOT count toward the returned AI-image count.

        Returns the number of images actually AI-generated (for usage
        accounting upstream).
        """
        hero_missing = not image_urls.get("hero")
        missing_slots = [i for i in range(1, 5) if not image_urls.get(f"gallery{i}")]
        if not hero_missing and not missing_slots:
            logger.info("🖼️ All image slots covered by uploads — no auto-fill needed")
            return 0

        cap = self._resolve_autofill_image_cap(max_ai_images)
        if cap <= 0:
            logger.info("🚫 Auto-fill image cap is 0 — skipping AI image auto-fill")
            return 0

        category = self._autofill_prompt_category(
            request.description, getattr(request, "business_type", None)
        )
        is_food = category == "food"
        # Doodle Cartoon sites get cartoon ILLUSTRATIONS in their free image
        # slots — the photography prompts below are restyled at dispatch
        # (see _shape_image_prompt), so subjects stay identical, only the
        # rendering style changes.
        is_doodle = self._is_doodle_request(request)
        if is_doodle:
            logger.info("✏️ Doodle site — free AI images will be cartoon illustrations")

        # Item names already covered by uploads — never generate a duplicate
        # card for something the merchant photographed themselves.
        uploaded_names = set()
        for i in range(1, 5):
            _n = (image_urls.get(f"gallery{i}_name") or "").strip().lower()
            if _n:
                uploaded_names.add(_n)

        def _covered(name: str) -> bool:
            low = name.strip().lower()
            return any(low == u or low in u or u in low for u in uploaded_names)

        # STEP 0: real item/category names for the missing gallery slots so
        # names and images stay paired (same contract as the original
        # no-upload path).
        slot_names: List[str] = []
        # F&B items that go past the four gallery slots: photos the menu
        # block reads from menuphoto{n} slots.
        _menu_only_names: List[str] = []
        # Merchant-supplied items win outright: no extraction call, no
        # fallback, and the generated photography is of the merchant's REAL
        # items instead of whatever the extractor guessed.
        _supplied = self._normalize_supplied_menu_items(
            getattr(request, "menu_items", None)
        )
        if _supplied:
            # Spend the whole cap (minus the hero) on the menu: sets first,
            # then one item per category per round, so a café shows coffee,
            # tea, a dish and a dessert — not four coffees (_mf.photo_plan).
            # Drinks under a drinks heading, kids' items and add-ons stay
            # text-only cards. A shop's items are planned the same way (it
            # stopped at the four gallery slots: a boutique's first four
            # items had photos, its jubah and tudung had none); every one of
            # them may carry a photo.
            _budget = max(len(missing_slots), cap - (1 if hero_missing else 0))
            _plan = [
                it.name for it in _mf.photo_plan(_mf.normalize_items(_supplied), _budget + len(uploaded_names), food=is_food)
                if not _covered(it.name)
            ][:_budget]
            slot_names = _plan[:len(missing_slots)]
            _menu_only_names = _plan[len(missing_slots):]
            logger.info(
                f"📋 Auto-fill photo plan ({len(_plan)} of {_budget}) across categories — skipping AI "
                f"extraction: {', '.join(_plan) or '(none)'}"
            )
        elif missing_slots:
            if is_food:
                logger.info("🍽️ Auto-fill STEP 0: extracting menu item names...")
                extracted = await self.extract_menu_item_names(
                    request.description, n=4, business_name=request.business_name
                )
            elif category in ("services", "creative"):
                # Service/creative businesses sell WORK, not goods — gallery
                # cards must be named after their services (Potong Rambut,
                # Wedding Photography), never retail product categories.
                logger.info("💇 Auto-fill STEP 0: extracting service names...")
                extracted = await self.extract_service_names(
                    request.description, n=4, business_name=request.business_name
                )
            else:
                logger.info("🛍️ Auto-fill STEP 0: extracting product category names...")
                extracted = await self.extract_product_category_names(
                    request.description, n=4, business_name=request.business_name
                )
            slot_names = [n for n in (extracted or []) if n and not _covered(n)]
            logger.info(
                f"{'🍽️' if is_food else '🛍️'} Auto-fill items: {', '.join(slot_names) or '(none)'}"
            )

        # Human-readable business type for grounding the prompts. Detection
        # returning "general" used to fall back to a raw description slice —
        # needed when biz_type was the only grounding, but now _biz_context
        # below carries name + description into every prompt, so a neutral
        # noun keeps the templates grammatical instead of jamming a
        # sentence fragment into "a {biz_type} product".
        _biz_type = detect_business_type(request.description)
        if _biz_type == "general":
            _biz_type = "retail shop"

        # Business context (name + description) carried by EVERY prompt so
        # generic card titles can never be the whole subject (gogoo bug).
        _biz_context = self._autofill_business_context(
            request.business_name, request.description
        )

        # Hero is a banner/showcase shot — NEVER a menu/product card, and
        # never empty premises or equipment (see _autofill_hero_prompt). For
        # food, the sub-type (bakery/drinks/general) keeps the hero on-subject
        # — a cake shop gets a cake hero, not a savoury Malaysian spread.
        _food_subtype = self._food_subtype(request.description) if is_food else "general"
        # An explicit "bakery" pick names the sub-type directly — no need to
        # re-derive it from prose that may not mention cake at all.
        if normalize_business_type(getattr(request, "business_type", None)) == "bakery":
            _food_subtype = "bakery"
        # Round 2 (§A1): the image subject for non-F&B businesses, from the
        # merchant's own words and the vertical — the clause every prompt
        # starts with, and the label the vision check verifies against.
        _vertical = normalize_business_type(getattr(request, "business_type", None)) or detect_business_type(request.description)
        _subject = None if is_food else image_subjects.subject_for(_vertical, request.business_name, request.description)
        if _subject is not None:
            logger.info(f"🖼️ Image subject: {_subject.key} — {_subject.vision_label}")
            # The shop's name stays out of every non-F&B image prompt: the
            # model letters it across the picture and the text check then
            # drops the photo (three clothing drafts lost 11 of 15 images).
            _biz_context = image_subjects.without_business_name(_biz_context, request.business_name)
        hero_prompt = self._autofill_hero_prompt(
            category, _biz_type, _biz_context, food_subtype=_food_subtype,
            merchant_prompt=getattr(request, "hero_image_prompt", None),
            direction_cue=hero_cue,
            subject=_subject,
        )

        # Work list: hero first, then one image per (missing slot, real item
        # name) pair — truncated to the cap, so the hero always wins the
        # budget and later items are the ones dropped. Item prompts always
        # make the item itself the subject (see _autofill_item_prompt).
        work: List[Tuple[str, Optional[str], str]] = []  # (slot_key, item_name, prompt)
        _tier_is_set: Dict[str, bool] = {}  # first/"Set" category item → is a set meal
        if hero_missing:
            work.append(("hero", None, hero_prompt))
        for slot_no, name in zip(missing_slots, slot_names):
            work.append(
                (
                    f"gallery{slot_no}",
                    name,
                    self._autofill_item_prompt(category, name, _biz_type, _biz_context, subject=_subject, variant=slot_no),
                )
            )
        # Planned items past the four gallery slots go to menu-only slots
        # (menuphoto{n}) that the menu block reads; the cap still bounds the
        # total.
        if _supplied:
            if is_food:
                # First-category / "Set" items keep their third photo attempt
                # and set-meal prompts; the rest of the plan gets the normal two.
                _tier_is_set.update({
                    it.name: _mf.is_set_category(it.category) for it in _mf.photo_tier(_mf.normalize_items(_supplied))
                })
            for _n_extra, name in enumerate(_menu_only_names, 1):
                work.append(
                    (
                        f"menuphoto{_n_extra}",
                        name,
                        self._autofill_item_prompt(
                            category, name, _biz_type, _biz_context, subject=_subject, variant=4 + _n_extra,
                        ),
                    )
                )
            if _menu_only_names:
                logger.info(f"🍽️ {len(_menu_only_names)} more item(s) queued for menu-only photos: {', '.join(_menu_only_names)}")

        # F&B "Set" items: ONE single portion matching the set's contents,
        # from the item name + the merchant's own words (agp's Signature set
        # came back as a whole roast chicken; other sets as chicken piles).
        # Sent verbatim, never through the dish-name mapping.
        _verbatim_prompts: set = set()
        if is_food and _tier_is_set:
            _desc_by_name = {it["name"]: it.get("description", "") for it in (_supplied or [])}
            for _i, (_slot, _name, _prompt) in enumerate(work):
                if _name and _tier_is_set.get(_name):
                    _set_prompt = image_subjects.set_meal_prompt(
                        _name, _desc_by_name.get(_name, ""), request.description or "",
                        getattr(request, "hero_image_prompt", None) or "",
                    )
                    work[_i] = (_slot, _name, _set_prompt)
                    _verbatim_prompts.add(_set_prompt)

        # A name that describes nothing ("Set A", "Biasa", "Lain-lain") gets
        # no picture where the picture would be OF the item: the model
        # invents one (a fish shop's "Set A" came back as beef rendang).
        # The row keeps its name and price, and the image budget goes to
        # the items that can be shown. A set the merchant described keeps
        # its photo: the description says what is on the plate.
        if is_food or (_subject is not None and _subject.food_allowed):
            _described = {
                str(it.get("name") or "") for it in (_supplied or [])
                if isinstance(it, dict) and str(it.get("description") or "").strip()
            }
            _unshowable = [
                _name for _, _name, _ in work
                if _name and _name not in _described and image_subjects.names_nothing(_name)
            ]
            if _unshowable:
                work = [w for w in work if not (w[1] and w[1] in _unshowable)]
                logger.info(f"🖼️ No photo for item(s) whose name describes nothing: {', '.join(_unshowable)}")

        if len(work) > cap:
            logger.info(f"✂️ Auto-fill capped at {cap} of {len(work)} missing image slot(s)")
            work = work[:cap]
        if not work:
            return 0

        logger.info(
            f"🎨 Auto-filling {len(work)} image slot(s) in PARALLEL "
            f"[provider={image_provider()}, category={category}, cap={cap}]: "
            + ", ".join(slot for slot, _, _ in work)
        )

        # Every slot is its own pipeline (generate, check, and when the
        # check refuses it, draw again), all started together; the shared
        # image queue decides whose turn it is. A refused hero is redrawn
        # at once, not after every other first attempt has finished.
        if on_slots:
            try:
                on_slots([(slot, name) for slot, name, _ in work])
            except Exception as _slots_err:
                logger.warning(f"⚠️ Auto-fill slot callback failed: {_slots_err}")
        _gen_started = time.monotonic()
        _done = 0

        async def _generate_and_report(_p):
            nonlocal _done
            try:
                return await self._generate_image(
                    _p, food=(is_food and _p not in _verbatim_prompts), zai_phase=zai_phase, doodle=is_doodle
                )
            finally:
                _done += 1
                if progress_callback:
                    try:
                        await progress_callback(_done, len(work))
                    except Exception as _cb_err:
                        logger.warning(f"⚠️ Auto-fill progress callback failed: {_cb_err}")


        async def _checked(slot_key, item_name, _p, result):
            """(url, generated?) for one slot: the vision check (with its
            stricter retries) on a generated image, else the F&B pool."""
            url = result if (result and not isinstance(result, Exception)) else None
            if url:
                # Round 2 (§A2/§A3): every generated image is checked by the
                # vision model — text, food, a face, or the wrong subject
                # fails it. One stricter retry, then the slot is dropped so
                # the section renders a typographic tile instead.
                url = await self._vision_gate_image(
                    url, _p, slot_key, subject=_subject, is_food=is_food,
                    zai_phase=zai_phase, doodle=is_doodle,
                    # First/"Set" category items get a third, dish-only try.
                    final_prompt=(
                        (_p + ", simple composition, plain light background")
                        if _p in _verbatim_prompts else
                        image_subjects.plain_dish_prompt(item_name, set_meal=_tier_is_set.get(item_name, False))
                        if (is_food and item_name and item_name in _tier_is_set) else
                        # The hero is the picture the page is composed
                        # around: it gets a third, plain try as well.
                        image_subjects.plain_hero_prompt(_subject)
                        if (slot_key == "hero" and _subject is not None) else None
                    ),
                    verbatim=_p in _verbatim_prompts,
                    # With no item list a gallery picture has no card to
                    # match: its second attempt is the category's own scene.
                    named=bool(_supplied) or slot_key == "hero",
                    item_name=item_name,
                )
                return url, bool(url)
            if is_food:
                # Bug-2 pool fallback so a provider failure (rate limit, 500,
                # timeout) doesn't leave the slot empty. F&B only: a stock
                # pool photo on a laundry or salon site is exactly the wrong
                # image the vision check exists to stop.
                try:
                    url = self.get_matching_image(
                        item_name or _p, business_type=request.description
                    )
                    logger.info(f"   🔄 Auto-fill pool fallback for {slot_key}: {url[:60]}...")
                except Exception as fb_err:
                    logger.warning(f"   ⚠️ Auto-fill pool fallback failed for {slot_key}: {fb_err}")
                    url = None
            else:
                logger.info(f"   ⬜ Auto-fill {slot_key}: no image (provider failed) — typographic tile")
            return url, False

        async def _slot(slot_key, item_name, _p):
            try:
                result = await _generate_and_report(_p)
            except Exception as _gen_err:
                result = _gen_err
            return await _checked(slot_key, item_name, _p, result)

        _tasks = [asyncio.ensure_future(_slot(sk, nm, pr)) for sk, nm, pr in work]
        # The build waits this long for its pictures, then finishes with
        # the ones it has; the rest are added to the page when they arrive.
        _wall = image_phase_wall_seconds() if wall_seconds is None else max(0.0, wall_seconds)
        _late_sink = getattr(self, "_late_images", None)
        try:
            if _wall > 0 and _late_sink is not None:
                await asyncio.wait(_tasks, timeout=_wall)
            else:
                await asyncio.wait(_tasks)
        except asyncio.CancelledError:
            for _t in _tasks:
                _t.cancel()
            raise
        _gen_elapsed = time.monotonic() - _gen_started
        _checks: List[Any] = []
        _late: List[Tuple[str, Optional[str], "asyncio.Future"]] = []
        for (slot_key, item_name, _p), _t in zip(work, _tasks):
            if not _t.done():
                _late.append((slot_key, item_name, _t))
                _checks.append(_LATE)
            elif _t.cancelled():
                _checks.append((None, False))
            elif _t.exception() is not None:
                _checks.append(_t.exception())
            else:
                _checks.append(_t.result())
        if zai_phase is not None:
            zai_phase["late"] = len(_late)
        generated = 0
        for (slot_key, item_name, _p), checked in zip(work, _checks):
            if checked is _LATE:
                logger.info(f"   ⏳ Auto-fill {slot_key}: still generating after {_wall:.0f}s — will be added when it arrives")
                checked = (None, False)
            if isinstance(checked, Exception):
                logger.warning(f"   ⚠️ Image check for {slot_key} failed: {checked}")
                checked = (None, False)
            url, _is_generated = checked
            if _is_generated:
                generated += 1
                # Generated (not uploaded, not stock): "Gambar hiasan".
                self._note_ai_image(url)
            if url:
                image_urls[slot_key] = url
                if item_name:
                    # Same key contract as before: gallery{i}_name pairs the
                    # slot's image with its real item name for the HTML prompt.
                    image_urls[f"{slot_key}_name"] = item_name

        # A site that asked for pictures never ships with none: when the
        # hero (or the whole gallery of a page with no item list) came back
        # empty, the category's own stock photos stand in.
        _stock = 0
        if _subject is not None:
            _stock = await self._safe_category_fallback(
                image_urls, work, _subject, fill_gallery=not _supplied,
            )
        _slots_wanted = [sk for sk, _, _ in work if sk == "hero" or sk.startswith("gallery")]
        _slots_filled = [sk for sk in _slots_wanted if image_urls.get(sk)]
        if _late and _late_sink is not None:
            _late_sink.hand_over(_late, interim=dict(image_urls))
        self._last_image_outcome = {
            "wanted": len(work),
            "generated": generated,
            "late": len(_late),
            "stock_fallback": _stock,
            "hero_missing": "hero" in _slots_wanted and not image_urls.get("hero"),
            "none_on_page": bool(_slots_wanted) and not _slots_filled,
        }
        if self._last_image_outcome["none_on_page"]:
            logger.error(
                f"🔴 Auto-fill: NO image reached the page ({len(work)} wanted, "
                f"{len(self._last_image_rejections)} check verdict(s) logged) — flagged for review"
            )

        logger.info(
            f"🖼️ Auto-fill complete in {_gen_elapsed:.1f}s: {generated}/{len(work)} "
            f"AI-generated (cap={cap}), {_stock} safe stock fallback(s); "
            f"{len(image_urls)} image URL(s) ready for HTML generation"
        )
        return generated

    async def _safe_category_fallback(
        self,
        image_urls: Dict,
        work: List[Tuple[str, Optional[str], str]],
        subject: "image_subjects.ImageSubject",
        *,
        fill_gallery: bool,
    ) -> int:
        """Fill what generation left empty from the category's hand-checked
        stock photos (image_subjects.FALLBACK_PHOTOS). Returns how many
        slots it filled.

        * The hero, whenever it is empty: it is the picture the page is
          built around.
        * The gallery, only when ALL of it is empty and the page has no
          item list (``fill_gallery``): a card that names the merchant's
          own item keeps its text tile rather than a stock photo of
          something else.

        Each photo goes through the same vision check as a generated one
        (right category, no food on a non-food page, nothing written on
        it); one that fails is skipped. They are recorded as illustrative
        ("Gambar hiasan"), never counted as AI images."""
        slots = [sk for sk, _, _ in work if sk == "hero" or sk.startswith("gallery")]
        targets = ["hero"] if ("hero" in slots and not image_urls.get("hero")) else []
        if fill_gallery and not any(image_urls.get(f"gallery{i}") for i in range(1, 5)):
            targets += [sk for sk in slots if sk.startswith("gallery")]
        if not targets:
            return 0
        _used = {str(v) for v in image_urls.values() if v}
        candidates = [u for u in image_subjects.fallback_photo_urls(subject) if u not in _used]
        if not candidates:
            logger.warning(f"🖼️ Safe fallback: no stock photo on file for '{subject.key}' — {len(targets)} slot(s) stay empty")
            return 0
        names = {sk: nm for sk, nm, _ in work}
        filled = 0
        for slot_key in targets:
            while candidates:
                url = candidates.pop(0)
                if not await self._fallback_photo_passes(url, subject):
                    continue
                image_urls[slot_key] = url
                if names.get(slot_key):
                    image_urls[f"{slot_key}_name"] = names[slot_key]
                self._note_ai_image(url)
                filled += 1
                logger.warning(f"🖼️ Safe fallback: {slot_key} ← stock photo for '{subject.key}' ({url[:70]})")
                break
        return filled

    async def _fallback_photo_passes(self, url: str, subject: "image_subjects.ImageSubject") -> bool:
        """The same check a generated picture gets. With no vision model
        the hand-checked photo is used as it is."""
        if not self._image_check_available():
            return True
        try:
            verdict = await image_vision_check.check_image(
                url, subject.vision_label, call_model=self._call_image_check_model, note=subject.vision_note,
            )
        except Exception as err:
            logger.warning(f"🖼️ Safe fallback: check failed for {url[:60]}: {err} — using the photo")
            return True
        self._remember_image_verdict(url, verdict)
        failures = verdict.failures(food_allowed=subject.food_allowed)
        if failures:
            logger.warning(f"🖼️ Safe fallback: stock photo refused — {'; '.join(failures)} [{verdict.reason}]")
        return not failures

    async def _design_plan_step(
        self,
        request: WebsiteGenerationRequest,
        image_urls: Dict,
        *,
        color_mode: str,
        language: str,
        image_choice: str,
        design_brief,
        step_timings: Dict[str, float],
    ):
        """Pass 1 of two-pass generation: the design plan. Returns
        (plan, concept, color_mode). A picture that is still being drawn
        (the early preview) counts as a picture for the plan; only real
        pictures are measured for quality and colour."""
        _ordered_for_concept = self._ordered_prompt_image_urls(image_urls)
        with _timed_step("design_plan", step_timings):
            _hero_url = image_urls.get("hero") if isinstance(image_urls, dict) else None
            _real = [
                u for u in [_hero_url] + [image_urls.get(f"gallery{i}") for i in range(1, 5)]
                if u and not late_images_mod.is_pending_image(u)
            ]
            _hero_ok, _image_colours = True, []
            try:
                from app.services.image_intelligence import hero_quality, dominant_colours
                if _hero_url and not late_images_mod.is_pending_image(_hero_url):
                    _hero_ok = (await hero_quality(_hero_url)).full_bleed_ok
                if _real and _hero_url in _real:
                    _image_colours = await dominant_colours(_real)
            except Exception as _img_err:
                logger.warning(f"🖼️ Image intelligence skipped: {_img_err}")
            plan_brief = self._plan_brief_for(
                request,
                color_mode=color_mode,
                has_images=(image_choice != "none" and bool(_ordered_for_concept)),
                image_count=len(_ordered_for_concept),
                design_brief=design_brief,
                language=language,
                image_colours=_image_colours,
                hero_full_bleed_ok=_hero_ok,
                gallery_count=self._gallery_image_count(request),
            )
            # The resolved theme is the wall for everything downstream
            # (colour-mode guard included): the brief may have overruled
            # the toggle.
            color_mode = "dark" if plan_brief.theme == "dark" else "light"
            plans = await self._direct_design_plan(
                plan_brief, preferred_plan=getattr(request, "preferred_plan", None)
            )
            plan = plans[0]
            concept = plan.to_concept(language)
            self._last_design_concept = concept.as_dict()
        return plan, concept, color_mode

    async def _early_preview(
        self,
        request: WebsiteGenerationRequest,
        image_urls: Dict,
        slots: Sequence[Tuple[str, Optional[str]]],
        *,
        plan_mode: bool,
        color_mode: str,
        language: str,
        image_choice: str,
        step_timings: Dict[str, float],
        start_time: float,
        preview_callback: Callable[[str, Dict[str, Any]], Awaitable[None]],
    ) -> Dict[str, Any]:
        """The page as it will be, with a tidy placeholder where a picture
        is still being drawn: the plan and the words are written here,
        while the image phase runs, and handed to ``preview_callback``.
        Returns what the final compose reuses (plan, concept, colour mode,
        words), so nothing is written twice."""
        preview_urls = dict(image_urls)
        for slot, name in slots:
            if not preview_urls.get(slot):
                preview_urls[slot] = late_images_mod.pending_image_url()
                if name:
                    preview_urls[f"{slot}_name"] = name
        plan, concept, mode, planned = None, None, color_mode, False
        if plan_mode:
            plan, concept, mode = await self._design_plan_step(
                request, preview_urls, color_mode=color_mode, language=language, image_choice=image_choice,
                design_brief=normalize_design_brief(getattr(request, "design_brief", None)), step_timings=step_timings,
            )
            planned = True
        plan_state = getattr(self, "_last_design_plan", None)

        async def _quiet(*_a, **_k):
            return None

        _t: Dict[str, float] = {}
        response = await self._generate_composed(
            request, image_urls=preview_urls, plan=plan, color_mode=mode, language=language,
            image_choice=image_choice, ai_images_generated=0,
            poster_uploads=list(getattr(self, "_last_poster_uploads", None) or []),
            step_timings=_t, step_outcomes={}, update_progress=_quiet, start_time=start_time,
        )
        if "copy" in _t:
            step_timings["copy"] = _t["copy"]
        step_timings["preview_ready"] = round(time.time() - start_time, 3)
        logger.info(
            f"👀 Preview ready in {step_timings['preview_ready']:.1f}s "
            f"({len(slots)} picture(s) still being drawn)"
        )
        await preview_callback(response.html_content, {
            "images_total": len(slots),
            "seconds": step_timings["preview_ready"],
        })
        return {
            "plan": plan, "concept": concept, "color_mode": mode, "planned": planned,
            "plan_state": plan_state, "copy": getattr(self, "_last_copy_obj", None),
        }

    async def generate_website(
        self,
        request: WebsiteGenerationRequest,
        style: Optional[str] = None,
        image_choice: str = "upload",  # NEW: none, upload, or ai
        progress_callback: Optional[Callable[[int, str], Awaitable[None]]] = None,  # NEW: callback for progress updates
        max_ai_images: Optional[int] = None,  # NEW: hard cap on AI images (caller's remaining quota)
        reuse_images: Optional[Dict[str, Any]] = None,
        preview_callback: Optional[Callable[[str, Dict[str, Any]], Awaitable[None]]] = None,
        late_images: Optional["late_images_mod.LateImages"] = None,
    ) -> AIGenerationResponse:
        """Generate website with Stability AI + Cloudinary + DeepSeek + Qwen

        ``reuse_images``: an earlier build's ``response.image_bundle``. Its
        images are used as they are and no image is generated, checked or
        classified again (the visual gate's one regeneration re-ran the
        whole 4-5 minute image phase for mamak).

        Args:
            progress_callback: Optional async callback(progress_percent, status_message)
            max_ai_images: Optional hard cap on the number of AI images this build
                may generate (the user's remaining AI-image quota). For the
                hero/gallery AUTO-FILL pass, an absent quota (None) falls back
                to the free-by-default budget (FREE_AI_IMAGES_PER_SITE,
                default 6); an EXPLICIT zero disables auto-fill (the plan said
                no); a lower positive quota still wins — see
                _resolve_autofill_image_cap. For the food-image post-pass, None
                still means no cap; generation there is capped to whatever
                budget remains after the auto-fill, so a single build never
                overshoots the plan limit.
        """

        import time
        # This build's own state: another build running at the same
        # moment (another task) never reads or writes it.
        start_build_state()
        self._late_images = late_images
        start_time = time.time()

        # Step-by-step timing breakdown — instrumented to identify the bottleneck
        # behind the 651s generations seen in production (see Bug 3).
        step_timings: Dict[str, float] = {}
        #: What each measured step actually did ("success", "skipped",
        #: "fallback (error)"). A duration alone cannot tell a completed
        #: step from one that timed out and was discarded.
        step_outcomes: Dict[str, str] = {}

        # Helper to safely call progress callback
        async def update_progress(percent: int, message: str):
            if progress_callback:
                try:
                    await progress_callback(percent, message)
                except Exception as e:
                    logger.warning(f"Progress callback failed: {e}")

        await update_progress(25, "Starting website generation")

        # Image auto-fill is the longest step (Z.ai runs one image at a time,
        # ~80s each) and used to sit on one percentage for five minutes.
        # Reports each finished image on the way from `base` to 45%.
        def _image_progress_from(base: int):
            async def _report(done: int, total: int) -> None:
                pct = base + int((45 - base) * done / max(total, 1))
                await update_progress(min(pct, 44), f"AI image {done}/{total} ready")
            return _report

        logger.info("=" * 80)
        logger.info("🌐 WEBSITE GENERATION - FULL AI PIPELINE")
        logger.info(f"   Business: {request.business_name}")
        logger.info(f"   Style: {style or 'modern'}")
        logger.info(f"   🖼️ Image Choice: {image_choice}")
        logger.info(f"   User Images: {len(request.uploaded_images) if request.uploaded_images else 0}")
        logger.info(f"   ⏰ Start Time: {time.strftime('%H:%M:%S')}")
        logger.info("=" * 80)

        # A short place name in the location field ("bayumas klang") gives
        # way to the full street address in the brief, so the prompt, the
        # map, the Maps/Waze buttons and the JSON-LD all use the same one.
        try:
            from app.services.data_consistency import prefer_full_address
            _loc = getattr(request, "location_address", None)
            _full = prefer_full_address(_loc, request.description, getattr(request, "design_brief", None))
            if _full and _full != (_loc or "").strip():
                logger.info(f"📍 Location {_loc!r} is a place name — using the brief's full address {_full!r}")
                request.location_address = _full
        except Exception as _addr_err:
            logger.warning(f"📍 Address resolution skipped: {_addr_err}")

        self._ai_image_urls = set()
        self._last_image_outcome = {}
        self._menu_photo_urls = []
        # Check image_choice - skip ALL image generation if "none"
        image_urls = {}
        ai_images_generated = 0  # Track how many AI images were successfully generated
        self._last_image_rejections = []
        # One Z.ai image phase per build, shared by the auto-fill pass and the
        # food-image post-pass, so their combined Z.ai time is bounded by
        # ZAI_IMAGE_PHASE_BUDGET_SECONDS.
        _zai_image_phase = self._new_zai_image_phase()

        # Two-pass generation writes the hero image prompt from the plan
        # (§0/§6): resolved up front so the auto-fill below can use it.
        _plan_mode_requested = (
            design_plan_enabled()
            and not getattr(request, "template_id", None)
            and resolve_design_freedom(getattr(request, "design_freedom", None)) == FREEDOM_DESIGNER
        )
        _hero_cue = None
        if _plan_mode_requested and image_choice != "none":
            _hero_cue = self._hero_cue_for(
                request, getattr(request, "color_mode", "light") or "light",
                "en" if str(getattr(request, "language", "ms")).lower().endswith("en") else "ms",
            )

        # Which uploads are posters (tall or text-heavy) — classified ONCE,
        # here, before any slot is filled: a menu board must never become
        # the about photo, and when the merchant typed no items it IS the
        # menu, read into items by the vision model.
        _reused = bool(reuse_images and isinstance(reuse_images.get("image_urls"), dict))
        if request.uploaded_images and image_choice != "none" and not _reused:
            try:
                await self._classify_uploads_and_read_menu_board(request)
            except Exception as _roles_err:
                logger.warning(f"🖼️ Upload role classification skipped: {_roles_err}")

        # The pictures are the slow part (one image 47-79 s, a few at a
        # time for the whole server). With a preview callback the plan and
        # the words are written WHILE the pictures are drawn, and a preview
        # with tidy placeholders goes out as soon as those are ready.
        _early: Dict[str, Any] = {}
        _early_ok = bool(
            preview_callback and page_mode() == PAGE_MODE_DETERMINISTIC
            and not getattr(request, "template_id", None)
        )

        async def _fill_images(progress_base: int) -> int:
            _slots: "asyncio.Future" = asyncio.get_running_loop().create_future()

            def _on_slots(slots):
                if not _slots.done():
                    _slots.set_result(list(slots))

            _task = asyncio.ensure_future(self._autofill_missing_images(
                request, image_urls, max_ai_images, zai_phase=_zai_image_phase,
                hero_cue=_hero_cue, progress_callback=_image_progress_from(progress_base), on_slots=_on_slots,
            ))
            if _early_ok:
                try:
                    await asyncio.wait([_task, _slots], return_when=asyncio.FIRST_COMPLETED)
                    if _slots.done() and not _task.done():
                        _early.update(await self._early_preview(
                            request, image_urls, _slots.result(),
                            plan_mode=_plan_mode_requested,
                            # As resolved further down, for the final compose.
                            color_mode=("dark" if getattr(request, "color_mode", "light") == "dark" else "light"),
                            language=request.language.value if hasattr(request, "language") and request.language else "ms",
                            image_choice=image_choice, step_timings=step_timings, start_time=start_time,
                            preview_callback=preview_callback,
                        ))
                except asyncio.CancelledError:
                    _task.cancel()
                    raise
                except Exception as _early_err:
                    logger.warning(f"👀 Early preview skipped (the build goes on): {_early_err}")
            if not _slots.done():
                _slots.cancel()
            return await _task

        if _reused:
            image_urls = dict(reuse_images["image_urls"])
            self._ai_image_urls = set(reuse_images.get("ai_image_urls") or ())
            self._last_poster_uploads = list(reuse_images.get("poster_uploads") or [])
            ai_images_generated = int(reuse_images.get("ai_images_generated") or 0)
            self._last_image_outcome = dict(reuse_images.get("image_outcome") or {})
            logger.info(f"♻️ Reusing {len([k for k in image_urls if not k.endswith('_name')])} image(s) from the first build — no image generated")
            await update_progress(45, "Reusing the images")
        elif image_choice == "none":
            logger.info("🚫 Image choice='none' - SKIPPING ALL image generation")
            # Don't generate or use any images
            pass
        elif request.uploaded_images and len(request.uploaded_images) > 0:
            # User uploaded images - use them directly, skip AI generation
            logger.info(f"☁️ User uploaded {len(request.uploaded_images)} images - SKIPPING AI image generation")
            logger.info("   Using user-uploaded Cloudinary URLs...")

            # Helper function to extract URL from image (can be string or dict with 'url' key)
            def get_image_url(img):
                if isinstance(img, dict):
                    return img.get('url', img.get('URL', ''))
                return str(img)

            # Helper function to extract name from image metadata
            def get_image_name(img):
                if isinstance(img, dict):
                    return img.get('name', '')
                return ''

            # Map uploaded images to expected keys
            # IMPORTANT: Only treat an uploaded image as HERO if explicitly named as hero.
            gallery_start_index = 0
            first_name = (get_image_name(request.uploaded_images[0]) or "").strip().lower()
            if first_name == "hero image" or "hero" in first_name:
                image_urls["hero"] = get_image_url(request.uploaded_images[0])
                gallery_start_index = 1

            # Gallery images start after hero (if present)
            for i in range(1, 5):
                idx = gallery_start_index + (i - 1)
                if idx < len(request.uploaded_images):
                    image_urls[f"gallery{i}"] = get_image_url(request.uploaded_images[idx])
                    image_urls[f"gallery{i}_name"] = get_image_name(request.uploaded_images[idx])

            logger.info(f"   ✅ Using {len(image_urls)} user-uploaded images with metadata")
            await update_progress(35, "Processing uploaded images")

            # AUTO-FILL (free-by-default): a merchant who uploaded FEWER
            # images than the layout needs gets the remaining hero/gallery
            # slots AI-generated instead of shipping empty. Runs BEFORE the
            # has_images decision downstream so a partially-covered site
            # still takes the photo-slots prompt branch.
            with _timed_step("stability_images", step_timings):
                ai_images_generated = await _fill_images(35)
            if ai_images_generated:
                await update_progress(45, "AI images generated")

        else:
            # No user images — AUTO-FILL every slot (free-by-default): 1 hero
            # + 1 per real menu/product item, capped by FREE_AI_IMAGES_PER_SITE
            # (or a lower caller quota). Runs BEFORE the has_images decision so
            # zero-upload merchants get generated images and the photo-slots
            # prompt branch; the no-photo typography branch remains the final
            # fallback when image generation fails entirely.
            logger.info(
                f"🎨 No user images - auto-filling with AI-generated images... "
                f"[{time.time() - start_time:.1f}s elapsed]"
            )

            with _timed_step("stability_images", step_timings):
                ai_images_generated = await _fill_images(25)

            await update_progress(45, "AI images generated")

        _img = getattr(self, "_last_image_outcome", None) or {}
        if _img:
            step_outcomes["images"] = (
                "failed (no image reached the page)" if _img.get("none_on_page")
                else f"success ({_img.get('generated', 0)} generated, {_img.get('stock_fallback', 0)} stock fallback)"
            )

        # Which uploads are posters (tall or text-heavy): kept out of the
        # hero/about roles, fitted rather than filled, shown whole.
        _poster_uploads: List[str] = list(getattr(self, "_last_poster_uploads", None) or [])
        # What a regeneration needs to skip the image phase (before the
        # section crops below, which are idempotent and re-applied).
        _image_bundle = {
            "image_urls": dict(image_urls),
            "ai_image_urls": sorted(getattr(self, "_ai_image_urls", None) or ()),
            "poster_uploads": list(_poster_uploads),
            "ai_images_generated": ai_images_generated,
            "image_outcome": dict(_img),
        }

        # Consistent crop ratios per section (§6): hero 16:9, item tiles
        # 4:3 — applied as Cloudinary transforms on every resolved URL (and
        # the request's own list, so the exact-URL validation stays in
        # step). Non-Cloudinary URLs pass through untouched.
        if _plan_mode_requested and image_urls:
            try:
                from app.services.image_intelligence import apply_section_crops, crop_uploaded_images
                _item_role = "menu" if normalize_business_type(getattr(request, "business_type", None)) in ("food", "bakery", None, "") else "product"
                image_urls = apply_section_crops(image_urls, item_role=_item_role)
                if request.uploaded_images:
                    request.uploaded_images = crop_uploaded_images(request.uploaded_images, item_role=_item_role)
                if _poster_uploads:
                    from app.services.image_roles import fit_transform as _fit, same_image as _same
                    for _k, _v in list(image_urls.items()):
                        if isinstance(_v, str) and any(_same(_v, _p) for _p in _poster_uploads):
                            image_urls[_k] = _fit(_v)
                    request.uploaded_images = [
                        ({**_img, "url": _fit(_img["url"])} if isinstance(_img, dict) and _img.get("url") and any(_same(_img["url"], _p) for _p in _poster_uploads) else _img)
                        for _img in request.uploaded_images
                    ]
            except Exception as _crop_err:
                logger.warning(f"🖼️ Section crops skipped: {_crop_err}")

        # ===================================================================
        # PRE-BUILT TEMPLATE PATH: If user selected a template that has a
        # pre-built HTML file, use the template injection pipeline instead
        # of asking the AI to generate HTML/CSS from scratch.
        # ===================================================================
        _tpl_id = getattr(request, "template_id", None)
        if _tpl_id:
            try:
                from app.services.template_gallery import get_prebuilt_template_filename
                _prebuilt_file = get_prebuilt_template_filename(_tpl_id)
                if _prebuilt_file:
                    logger.info(f"📄 Pre-built template found for '{_tpl_id}': {_prebuilt_file}")
                    with _timed_step("template_pipeline", step_timings):
                        template_html = await self._generate_website_from_template(
                            request=request,
                            template_id=_tpl_id,
                            template_filename=_prebuilt_file,
                            image_choice=image_choice,
                            progress_callback=progress_callback,
                        )
                    if template_html:
                        # Post-processing: inject images if needed
                        if not (request.uploaded_images and len(request.uploaded_images) > 0):
                            with _timed_step("ai_food_images", step_timings):
                                _food_budget = (
                                    None if max_ai_images is None
                                    else max(0, max_ai_images - ai_images_generated)
                                )
                                template_html, food_images_count = await self._generate_ai_food_images(
                                    template_html,
                                    max_images=_food_budget,
                                    zai_phase=_zai_image_phase,
                                    business_description=request.description,
                                    doodle=self._is_doodle_request(request),
                                )
                                ai_images_generated += food_images_count
                        with _timed_step("final_cleanup", step_timings):
                            template_html = self._fix_broken_image_urls(template_html, request.description)
                            # Sensitive-claim guard — same protection as the
                            # AI-generation paths below.
                            template_html = self._sanitize_sensitive_claims(
                                template_html, request, image_urls
                            )
                            # Same SEO metadata as the AI path. This path has
                            # STRUCTURED hours from the copywriting JSON, so
                            # its JSON-LD also carries
                            # openingHoursSpecification — including both
                            # blocks of a Friday prayer-time split.
                            template_html = self._inject_seo_metadata(
                                template_html,
                                request,
                                image_urls,
                                operating_hours=getattr(
                                    self, "_last_template_hours", []
                                ),
                            )

                        total_time = time.time() - start_time
                        logger.info(f"✅ PRE-BUILT TEMPLATE PIPELINE COMPLETE in {total_time:.1f}s")
                        self._log_timing_breakdown(step_timings, total_time)

                        await update_progress(90, "Finalizing website")

                        if request.include_ecommerce:
                            integrations = ["Delivery System (to be injected)", "WhatsApp Contact", "Mobile Responsive", "Cloudinary Images"]
                        else:
                            integrations = ["WhatsApp", "Contact Form", "Mobile Responsive", "Cloudinary Images"]

                        return AIGenerationResponse(
                            html_content=template_html,
                            css_content=None,
                            js_content=None,
                            meta_title=request.business_name,
                            meta_description=f"{request.business_name} - {request.description[:150]}",
                            sections=["Header", "Hero", "About", "Services", "Gallery", "Contact", "Footer"],
                            integrations_included=integrations,
                            ai_images_count=ai_images_generated,
                            step_timings=step_timings,
                        )
                    else:
                        logger.warning(f"⚠️ Pre-built template pipeline failed for '{_tpl_id}', falling back to AI generation")
            except Exception as e:
                logger.warning(f"⚠️ Pre-built template check failed: {e}, falling back to AI generation")

        # ===================================================================
        # FALLBACK: Original AI generation pipeline (when no pre-built template
        # is available or the template pipeline failed)
        # ===================================================================

        # Build prompt WITH image URLs (or NO images if image_choice='none')
        await update_progress(50, "Generating website HTML")
        logger.info(f"🔷 STEP 2: DeepSeek generating HTML... [{time.time() - start_time:.1f}s elapsed]")
        _prompt_build_started = time.time()
        # Get language from request (default to "ms" for Bahasa Malaysia)
        language = request.language.value if hasattr(request, 'language') and request.language else "ms"
        logger.info(f"   Language: {language}")
        # Get color_mode from request (default to "light")
        color_mode = getattr(request, 'color_mode', 'light') or 'light'
        if color_mode not in ('light', 'dark'):
            color_mode = 'light'

        # CRITICAL: Override color_mode based on selected template's color_mode
        # Without this, a dark template like "matrix-code" gets a light DesignSystem palette
        if _tpl_id:
            try:
                from app.services.template_gallery import TEMPLATES, ANIMATED_TO_DESIGN_MAP
                _design_key = _tpl_id if _tpl_id in TEMPLATES else ANIMATED_TO_DESIGN_MAP.get(_tpl_id)
                _tpl_def = TEMPLATES.get(_design_key) if _design_key else None
                if _tpl_def and _tpl_def.get("color_mode"):
                    color_mode = _tpl_def["color_mode"]
                    logger.info(f"🎨 Template '{_tpl_id}' overrides color_mode to '{color_mode}'")
            except Exception as e:
                logger.warning(f"⚠️ Failed to read template color_mode: {e}")

        # ---- Senior Designer mode ----
        # Freedom mode: request override > env default; a gallery template
        # always runs guided (the merchant chose that exact look). In
        # designer mode the AI first writes its own design concept, which
        # the prompt builder then wires into the page tokens.
        design_freedom = resolve_design_freedom(
            getattr(request, "design_freedom", None), template_id=_tpl_id
        )
        design_brief = normalize_design_brief(getattr(request, "design_brief", None))
        designer_mode = design_freedom == FREEDOM_DESIGNER
        concept: Optional[DesignConcept] = None
        plan: Optional[DesignPlan] = None
        self._last_design_concept = None
        if not _early.get("planned"):
            self._last_design_plan = None
        self._last_plan_gate = None
        _ordered_for_concept = self._ordered_prompt_image_urls(image_urls)
        if designer_mode and not _tpl_id and design_plan_enabled() and _early.get("planned"):
            # Written while the pictures were being drawn (early preview).
            plan, concept, color_mode = _early["plan"], _early["concept"], _early["color_mode"]
            self._last_design_concept = concept.as_dict() if concept else None
            self._last_design_plan = _early.get("plan_state")
        elif designer_mode and not _tpl_id and design_plan_enabled():
            # Two-pass generation, Pass 1: the design plan. Replaces the
            # free-form concept step; the plan's concept adapter keeps the
            # palette/font wiring below unchanged.
            await update_progress(48, "Designer writing the plan")
            plan, concept, color_mode = await self._design_plan_step(
                request, image_urls, color_mode=color_mode, language=language, image_choice=image_choice,
                design_brief=design_brief, step_timings=step_timings,
            )
        elif designer_mode and design_concept_enabled():
            await update_progress(48, "Designer drafting the concept")
            with _timed_step("design_concept", step_timings):
                concept = await self._direct_design_concept(
                    request,
                    color_mode=color_mode,
                    has_images=(image_choice != "none" and bool(_ordered_for_concept)),
                    image_count=len(_ordered_for_concept),
                    design_brief=design_brief,
                    language=language,
                )
        logger.info(
            f"🎨 Design freedom: {design_freedom} | brief: {'yes' if design_brief else 'no'} | "
            f"plan: {plan.direction_name if plan else 'none'} | "
            f"concept: {concept.name if concept else 'none (seeded design system)'}"
        )

        # What the page is being generated IN. _enforce_design_constraints
        # holds the output to this, never to the raw toggle (see there).
        self._last_color_mode = color_mode

        # Stage 1 of the quality system: the page is COMPOSED from the
        # merchant's data; the model only chose the theme (plan above) and
        # writes the copy. No model-written layout, so none of the regex
        # guards below are needed. Freeform generation stays behind the flag.
        if page_mode() == PAGE_MODE_DETERMINISTIC:
            _composed = await self._generate_composed(
                request,
                image_urls=image_urls,
                plan=plan,
                color_mode=color_mode,
                language=language,
                image_choice=image_choice,
                ai_images_generated=ai_images_generated,
                poster_uploads=_poster_uploads,
                step_timings=step_timings,
                step_outcomes=step_outcomes,
                update_progress=update_progress,
                start_time=start_time,
                copy=_early.get("copy"),
            )
            _composed.image_bundle = _image_bundle
            _composed.image_metrics = self.image_metrics(_zai_image_phase)
            if _reused:
                _composed.ai_images_count = 0  # nothing new was generated
            if late_images is not None and late_images.count:
                # Pictures that were still being drawn: when they arrive
                # the page is composed again with them (same plan, same
                # words) and they are put into the stored page.
                _final_urls = dict(image_urls)
                _state = _BUILD_STATE.get()
                _copy_used = getattr(self, "_last_copy_obj", None)
                _crop = bool(_plan_mode_requested)

                async def _recompose(arrived, _plan=plan, _mode=color_mode):
                    if _state is not None:
                        _BUILD_STATE.set(dict(_state))  # this task's own copy
                    fresh = {slot: url for slot, (url, _n, _g) in arrived.items()}
                    for _slot, (_url, _n, _generated) in arrived.items():
                        if _generated:
                            self._note_ai_image(_url)
                    if _crop:
                        try:
                            from app.services.image_intelligence import apply_section_crops
                            _role = "menu" if normalize_business_type(getattr(request, "business_type", None)) in ("food", "bakery", None, "") else "product"
                            fresh = apply_section_crops(fresh, item_role=_role)
                        except Exception as _crop_err:
                            logger.warning(f"🖼️ Late image crops skipped: {_crop_err}")
                    merged = {**_final_urls, **fresh}
                    for _slot, (_url, _name, _g) in arrived.items():
                        if _name:
                            merged[f"{_slot}_name"] = _name

                    async def _quiet(*_a, **_k):
                        return None

                    _resp = await self._generate_composed(
                        request, image_urls=merged, plan=_plan, color_mode=_mode, language=language,
                        image_choice=image_choice, ai_images_generated=ai_images_generated,
                        poster_uploads=_poster_uploads, step_timings={}, step_outcomes={},
                        update_progress=_quiet, start_time=time.time(), copy=_copy_used,
                    )
                    _hero = "hero" in arrived
                    return {
                        "html": _resp.html_content, "slots": sorted(arrived),
                        "hero_from": _final_urls.get("hero") if _hero else None,
                        "hero_to": merged.get("hero") if _hero else None,
                    }

                late_images.set_recompose(_recompose)
            return self._flag_missing_images(_composed)

        prompt = self._build_strict_prompt(
            request.business_name,
            request.description,
            style or "modern",
            request.uploaded_images,
            language,
            whatsapp_number=request.whatsapp_number,
            location_address=request.location_address,
            image_choice=image_choice,  # CRITICAL: Pass image_choice to prompt builder
            images=image_urls,  # CRITICAL: feed generated hero+gallery URLs into the body
            include_ecommerce=request.include_ecommerce,  # CRITICAL: Pass delivery mode flag
            color_mode=color_mode,
            include_whatsapp=request.include_whatsapp,
            include_maps=request.include_maps,
            brand_colors=getattr(request, "colors", None),
            menu_items=getattr(request, "menu_items", None),
            show_prices=bool(getattr(request, "show_prices", True)),
            design_style=getattr(request, "design_style", None),
            design_brief=design_brief,
            design_freedom=design_freedom,
            concept=concept,
            plan=plan,
            hero_video=bool(getattr(request, "hero_video", False)),
            include_contact_form=bool(getattr(request, "include_contact_form", True)),
            include_social=bool(getattr(request, "include_social", False)),
            social_media=getattr(request, "social_media", None),
            payment_methods=getattr(request, "payment_methods", None),
            opening_hours=getattr(request, "opening_hours", None),
            gallery_count=self._gallery_image_count(request),
            logo_url=getattr(request, "logo", None),
            poster_urls=_poster_uploads,
        )

        # Add image URLs to prompt with STRONG emphasis.
        # gallery_count is logged right before the AI call (below) so prod
        # shows how many gallery URLs were actually wired into the prompt.
        gallery_count = 0
        if image_urls:
            # Label wording is conditional on business type (decision 2): food
            # businesses keep "Dish/Menu"; non-food shops use "Product". The
            # food-path strings below are byte-identical to the previous code so
            # food sites are unchanged.
            _is_food_biz = self._is_food_business(request.description)
            item_label = "Dish" if _is_food_biz else "Product"
            section_label = "MENU ITEMS" if _is_food_biz else "PRODUCT ITEMS"
            card_label = "menu card" if _is_food_biz else "product card"
            # Build gallery section with item names
            gallery_items = []
            dish_names_list = []
            menu_items_structured = []

            for i in range(1, 5):
                key = f'gallery{i}'
                name_key = f'gallery{i}_name'
                if key in image_urls:
                    dish_name = image_urls.get(name_key, '')
                    if dish_name:
                        gallery_items.append(f"- Product/Gallery image {i}: {image_urls[key]} ({item_label}: {dish_name})")
                        dish_names_list.append(dish_name)
                        menu_items_structured.append(f"""ITEM {i}:
- Image URL: {image_urls[key]}
- Title: "{dish_name}" (COPY EXACTLY - DO NOT MODIFY)
- Generate description in Malay based on the title""")
                    else:
                        gallery_items.append(f"- Product/Gallery image {i}: {image_urls[key]}")

            gallery_count = len(gallery_items)

            # Build structured items section (wording conditional on business type)
            menu_items_section = ""
            if menu_items_structured:
                if _is_food_biz:
                    _prefix_rule = '3. DO NOT add prefixes like "Nasi Kandar" if not in the original title'
                    _examples = (
                        '❌ WRONG: Title is "Ayam Penyet" → AI writes <h3>Nasi Kandar Ayam Goreng</h3>\n'
                        '✅ CORRECT: Title is "Ayam Penyet" → AI writes <h3>Ayam Penyet</h3>\n\n'
                        '❌ WRONG: Title is "Mee Goreng Mamak" → AI writes <h3>Nasi Kandar Ikan Bakar</h3>\n'
                        '✅ CORRECT: Title is "Mee Goreng Mamak" → AI writes <h3>Mee Goreng Mamak</h3>'
                    )
                else:
                    _prefix_rule = '3. DO NOT add prefixes or swap the category for a different product type'
                    _examples = (
                        '❌ WRONG: Title is "Mainan Edukatif" → AI writes <h3>Action Figures</h3>\n'
                        '✅ CORRECT: Title is "Mainan Edukatif" → AI writes <h3>Mainan Edukatif</h3>\n\n'
                        '❌ WRONG: Title is "Blok Binaan" → AI writes <h3>Mainan Lembut</h3>\n'
                        '✅ CORRECT: Title is "Blok Binaan" → AI writes <h3>Blok Binaan</h3>'
                    )
                menu_items_section = f"""

{section_label} - USE EXACTLY AS SPECIFIED:

{chr(10).join(menu_items_structured)}

CRITICAL RULES:
1. The HTML <h3> for each {card_label} MUST contain the EXACT title text specified above
2. DO NOT modify, translate, or change the title in any way
{_prefix_rule}
4. ONLY generate the description in Malay - the title stays EXACTLY as written
5. Copy-paste the title EXACTLY into your HTML <h3> tags

EXAMPLES:
{_examples}
"""

            # Explicit gallery block (Option A): list EVERY gallery/product
            # slot URL — whatever _slot_image() put there, real Cloudinary OR
            # pool fallback — so the model can never silently drop a slot to a
            # CSS placeholder. Emitted even with no dish names (the
            # AI-generation path), which is exactly the case that previously
            # lost all four gallery images.
            gallery_section = ""
            if gallery_items:
                gallery_section = (
                    "GALLERY/PRODUCT IMAGES — USE THESE EXACT URLS "
                    "(one per gallery/product card, in order):\n"
                    + "\n".join(gallery_items)
                )

            image_instructions = f"""
USE THESE EXACT IMAGE URLS IN THE HTML:
- Hero/Banner image: {image_urls.get('hero', 'generate appropriate image')}
{gallery_section}
{menu_items_section}

IMPORTANT INSTRUCTIONS:
1. Use these EXACT URLs in the img src attributes. Do NOT use placeholder or Unsplash URLs.
2. Every gallery/product card MUST render an <img> whose src is one of the GALLERY/PRODUCT IMAGE URLs above, used in the order given. Do NOT replace them with CSS gradients, icons, emojis, or placeholder divs.
3. Create EXACTLY {gallery_count} product/menu card(s) - one per GALLERY/PRODUCT IMAGE above. Do NOT invent extra cards, and do NOT reuse/duplicate an image across multiple cards.
4. Do NOT create any card for ambience, interior, atmosphere, decor, or storefront. The hero/banner image is for the page header ONLY - never use it as a product/menu card (e.g. no "Suasana Kedai" card).
5. Use the EXACT menu item titles shown above - DO NOT modify them, and do NOT append the business name or location to a title.
6. Write compelling descriptions in Malay for each dish, but keep the dish NAME/TITLE exactly as provided.
7. Make sure ALL images with URLs are displayed in the menu/gallery section.
8. Gallery/product card image areas MUST all use the IDENTICAL size classes `w-full aspect-[4/3] object-cover` — never per-card pixel heights (no h-48/h-56/h-60/h-64/h-72) — so the grid stays even on mobile (375px) and desktop.
9. If gallery cards show a small category/label tag, every tag MUST be distinct — never repeat the same label (e.g. two "Color" tags) unless there are genuinely more cards than distinct categories.
"""

            prompt += image_instructions

        # Template Gallery: inject design tokens if a template was selected
        # _tpl_id was already resolved above (before _build_strict_prompt)
        if _tpl_id:
            try:
                from app.services.template_gallery import get_template_prompt_injection
                _tpl_injection = get_template_prompt_injection(_tpl_id)
                if _tpl_injection:
                    prompt += "\n\nCRITICAL — OVERRIDE ALL DEFAULT DESIGN INSTRUCTIONS ABOVE.\nThe user selected a specific template. You MUST follow the template design system below.\nIGNORE any conflicting colors, fonts, or styles from earlier in this prompt.\n"
                    prompt += _tpl_injection
                    logger.info(f"🎨 Template gallery: injected design for '{_tpl_id}'")
                else:
                    logger.warning(f"⚠️ Template '{_tpl_id}' returned empty injection")
            except Exception as _tpl_err:
                logger.warning(f"⚠️ Template injection failed: {_tpl_err}")

        step_timings["prompt_build"] = round(time.time() - _prompt_build_started, 3)
        logger.info(f"⏱️  prompt_build: {step_timings['prompt_build']:.2f}s")

        # Visibility: how many image URLs were actually wired into the prompt.
        # If gallery drops below 4 here, the model never saw those slots.
        logger.info(
            f"🖼️ Image URLs wired into prompt: "
            f"hero={'yes' if image_urls.get('hero') else 'no'} gallery={gallery_count}/4"
        )

        await update_progress(55, "Calling AI to generate HTML")
        # Track truncation flags across the main AI call so they can be persisted
        # on generation_jobs (see Bug 1 fix).
        truncation_flags: Dict = {
            "was_truncated": False,
            "truncation_retries": 0,
            "needs_manual_review": False,
            "unclosed_tags": [],
        }

        with _timed_step("ai_html_generation", step_timings):
            # API-boundary truncation flag from the DeepSeek call.
            api_truncated_provider: Optional[str] = None
            api_finish_reason: Optional[str] = None

            # GLM (Z.ai) primary path — strictly PREPENDED to the DeepSeek
            # path below, gated by USE_GLM_FOR_HTML (ships dark). On ANY GLM
            # failure — no key, HTTP error, empty content, non-HTML output,
            # API-boundary truncation, or timeout — html_raw stays None and
            # the DeepSeek path below runs completely unchanged. Flipping the
            # env flag off restores pure-DeepSeek behaviour with no deploy.
            html_raw = None
            # Which model produced the final HTML — recorded on every
            # validation result so the fallback ordering can be tuned on
            # real degradation data rather than intuition.
            _html_model = ""
            if USE_GLM_FOR_HTML and self.zai_api_key:
                # Image availability picks GLM's prompt mode up front (GLM is
                # single-shot): with URLs, the PHOTO_SLOT contract; with none,
                # the no-photo typography-led instruction — otherwise empty
                # slots become grey fallback blocks downstream.
                _glm_image_urls = self._ordered_prompt_image_urls(image_urls)
                try:
                    html_raw = await asyncio.wait_for(
                        self._call_glm(
                            prompt,
                            has_images=bool(_glm_image_urls),
                            designer_mode=designer_mode,
                            plan_mode=plan is not None,
                        ),
                        timeout=AI_GLM_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    logger.error(
                        f"⏰ GLM timed out (budget={AI_GLM_TIMEOUT_SECONDS}s) "
                        f"— falling back to DeepSeek"
                    )
                    html_raw = None
                if html_raw and self._last_api_call.get("truncated"):
                    logger.error("🚨 GLM output truncated — discarding, falling back to DeepSeek")
                    html_raw = None
                if html_raw and "<" not in html_raw:
                    logger.error("🟣 GLM returned non-HTML output — discarding, falling back to DeepSeek")
                    html_raw = None
                if html_raw and plan is not None:
                    # Two-pass critique gate: anti-template lint + screenshot
                    # critique against the plan; Pass 2 is re-run with the
                    # notes (max 2 retries) and the best attempt is served.
                    html_raw = await self._run_plan_gate(
                        html_raw,
                        plan=plan,
                        prompt=prompt,
                        has_images=bool(_glm_image_urls),
                        designer_mode=designer_mode,
                        language=language,
                        hours_supplied=bool(getattr(request, "opening_hours", None)),
                    )
                elif html_raw:
                    # Premium design critique loop (PREMIUM_DESIGN_LOOP, ships
                    # dark): one DeepSeek review + at most one GLM revision.
                    # Runs before PHOTO_SLOT binding so a revision keeps the
                    # slot contract; no-op (zero calls) with the flag off.
                    html_raw = await self._run_premium_design_loop(
                        html_raw,
                        has_images=bool(_glm_image_urls),
                        design_brief=design_brief,
                        designer_mode=designer_mode,
                    )

                # Bind PHOTO_SLOT_N tokens to the real image URLs at the same
                # boundary where the DeepSeek pipeline's exact-URL contract is
                # enforced (before _extract_html/validation). No-op in no-photo
                # mode (no tokens to replace).
                #
                # This runs for BOTH review paths. It used to sit inside the
                # premium-loop branch only, so a GLM generation that went
                # through the plan gate (plan is not None — the normal case)
                # shipped its slots unbound: every <img> kept a literal
                # src="PHOTO_SLOT_1" and the merchant's own photos never made
                # it onto the page. The model attribution had the same hole,
                # leaving _html_model empty on every plan-gated GLM run.
                if html_raw:
                    html_raw = self._replace_photo_slots(html_raw, _glm_image_urls)
                    _html_model = self.zai_model
                    logger.info("🟣 GLM primary path succeeded — skipping DeepSeek")

            # DeepSeek primary path — DeepSeek-only as of the
            # deepseek-only-no-qwen branch. Bounded by
            # AI_PRIMARY_TIMEOUT_SECONDS so a hung provider doesn't burn
            # the entire endpoint budget. On timeout we raise
            # asyncio.TimeoutError straight up; the endpoint's existing
            # handler turns that into the user-facing "AI generation
            # timed out" message.
            if not html_raw:
                html_raw = await asyncio.wait_for(
                    self._call_deepseek(
                        prompt,
                        model=self.deepseek_model_pro,
                        system_prompt=DESIGNER_SYSTEM_PROMPT if designer_mode else None,
                    ),
                    timeout=AI_PRIMARY_TIMEOUT_SECONDS,
                )
                if html_raw:
                    _html_model = self.deepseek_model_pro
                if html_raw and plan is not None:
                    html_raw = await self._run_plan_gate(
                        html_raw,
                        plan=plan,
                        prompt=prompt,
                        has_images=False,
                        designer_mode=designer_mode,
                        language=language,
                        provider="deepseek",
                        hours_supplied=bool(getattr(request, "opening_hours", None)),
                    )

            if html_raw and self._last_api_call.get("truncated"):
                api_truncated_provider = self._last_api_call.get("provider")
                api_finish_reason = self._last_api_call.get("finish_reason")

            if not html_raw:
                # Say WHY. "Failed to generate website" on its own sent us to
                # the logs to discover the budget had been burned on reasoning;
                # the cause belongs on the job row where it is visible.
                if self._last_api_call.get("reasoning_burn"):
                    _cause = (
                        "the model spent its entire output budget on reasoning and "
                        "returned no HTML"
                    )
                elif self._last_api_call.get("empty_content"):
                    _cause = "the model returned an empty response"
                else:
                    _cause = (
                        f"no content from {self.deepseek_model_pro} "
                        f"(finish_reason={self._last_api_call.get('finish_reason')})"
                    )
                logger.error(f"❌ DeepSeek failed to generate — {_cause}")
                raise Exception(f"Failed to generate website: {_cause}")

            html = html_raw

            await update_progress(75, "Processing generated HTML")

            _bodyless_raw = html
            html = self._extract_html(html)
            if self._last_extract_info.get("was_truncated"):
                truncation_flags["was_truncated"] = True
                truncation_flags["unclosed_tags"] = self._last_extract_info.get("unclosed_tags", [])
                # A truncation the HTML scan caught is still a truncation: this
                # job shipped degraded markup and a human should look at it.
                # Previously only an *undetected* API-boundary hit set this, so
                # the loudest failures were the ones nobody was told about.
                truncation_flags["needs_manual_review"] = True

            # _extract_html returns None when the response was cut off before
            # any body content existed — auto-closing that would produce a blank
            # page. There is no salvage: fail loudly so the job is retried
            # rather than publishing an empty site under the merchant's name.
            if html is None and _bodyless_raw:
                _cut_at = len(_bodyless_raw)
                logger.error(
                    f"❌ Generated HTML had no renderable body (cut off at {_cut_at} chars, "
                    f"provider={api_truncated_provider or _html_model}) — refusing to publish a blank page"
                )
                raise Exception(
                    "Failed to generate website: the model's response was cut off before "
                    "the page content was written (output limit reached). Please retry."
                )

            # API-boundary signal: if the provider reported finish_reason=length
            # but the post-hoc HTML scan didn't catch it (model gracefully closed
            # </html> despite the cap hit), we still flag truncation. This is
            # exactly the silent-failure mode that put broken sites in prod.
            if api_truncated_provider and not truncation_flags["was_truncated"]:
                logger.error(
                    f"🚨 API-boundary truncation undetected by HTML scan — "
                    f"provider={api_truncated_provider} finish_reason={api_finish_reason}. "
                    f"Flagging was_truncated=True regardless."
                )
                truncation_flags["was_truncated"] = True
                # Mark for manual review — there's no retry path here yet for
                # DeepSeek (Item 4 deferred), so a human needs to look.
                truncation_flags["needs_manual_review"] = True

        # Validate and retry once if the model ignored hard constraints
        # Compute wa_digits up-front — used by both validation (R7 image check)
        # and _fix_placeholders (R6 WhatsApp link injection).
        # Empty when the merchant gave no usable number: _fix_placeholders
        # then skips WhatsApp-link injection instead of adding a fake one.
        wa_digits = self._normalize_wa_digits(request.whatsapp_number)

        if html:
            required_urls: List[str] = []
            if request.uploaded_images and len(request.uploaded_images) > 0:
                def _url(img):
                    if isinstance(img, dict):
                        return img.get("url", img.get("URL", ""))
                    return str(img) if img else ""

                def _name(img):
                    if isinstance(img, dict):
                        return img.get("name", "")
                    return ""

                gallery_start_index = 0
                first_name = (_name(request.uploaded_images[0]) or "").strip().lower()
                if first_name == "hero image" or "hero" in first_name:
                    required_urls.append(_url(request.uploaded_images[0]))
                    gallery_start_index = 1
                for i in range(4):
                    idx = gallery_start_index + i
                    if idx < len(request.uploaded_images):
                        required_urls.append(_url(request.uploaded_images[idx]))

            errors = self._validate_generated_html(
                html,
                required_image_urls=[u for u in required_urls if u],
                required_wa_digits=wa_digits,
            )
            if errors:
                logger.warning(f"⚠️ HTML validation failed; retrying once with stricter constraints — issues: {errors}")
                with _timed_step("validation_retry", step_timings):
                    retry_prompt = (
                        prompt
                        + "\n\n=== VALIDATION FAILURES (MUST FIX) ===\n"
                        + "\n".join(f"- {e}" for e in errors)
                        + "\nRegenerate the FULL HTML from scratch. Output ONLY HTML."
                    )
                    retry = await self._call_deepseek(retry_prompt, temperature=0.1, model=self.deepseek_model_pro)
                    if not retry:
                        retry = await self._call_qwen(retry_prompt, temperature=0.1)
                    retry_html = self._extract_html(retry) if retry else None
                    if retry_html:
                        html = retry_html

        # ── Qwen copywriting refinement (polish pass) ─────────────────────────
        # Runs AFTER DeepSeek has produced the HTML text but BEFORE the
        # deterministic image-binding steps below (_fix_menu_item_images,
        # _generate_ai_food_images, _fix_broken_image_urls). Those steps pair
        # real menu names with matching images and inject Cloudinary URLs
        # (commits 39c95e0 + ad0f4df); keeping them LAST guarantees Qwen can
        # never clobber the name↔image pairs or the Cloudinary URLs.
        #
        # Non-blocking by design: bounded by its own short timeout and wrapped
        # in try/except. If it's slow, errors, returns nothing, or returns a
        # truncated / materially-shorter result, we ship the un-refined DeepSeek
        # HTML. A polish pass must NEVER fail or delay a working generation.
        if html and not AI_QWEN_REFINE_ENABLED:
            logger.info("✨ Qwen refine: disabled (AI_QWEN_REFINE_ENABLED=false)")
            step_outcomes["qwen_refine"] = "skipped (disabled)"
        if AI_QWEN_REFINE_ENABLED and html:
            await update_progress(78, "Polishing the copy")
            with _timed_step("qwen_refine", step_timings, step_outcomes):
                original_html = html
                refine_status = "skipped"
                try:
                    refined_raw = await asyncio.wait_for(
                        self._improve_with_qwen(original_html, request.description),
                        timeout=AI_QWEN_REFINE_TIMEOUT_SECONDS,
                    )
                    # _improve_with_qwen returns the SAME object on its own
                    # internal None/error fallback — treat that as "skipped".
                    if not refined_raw or refined_raw is original_html:
                        refine_status = "skipped"
                    else:
                        # Same truncation gate we apply to primary output: the
                        # API-boundary finish_reason flag from the Qwen call AND
                        # the post-hoc HTML scan in _extract_html. Never publish
                        # a truncated refinement.
                        qwen_api_truncated = bool(self._last_api_call.get("truncated"))
                        refined_html = self._extract_html(refined_raw)
                        refined_truncated = bool(self._last_extract_info.get("was_truncated"))
                        if not refined_html or qwen_api_truncated or refined_truncated:
                            refine_status = "fallback (truncated)"
                        elif len(refined_html) < len(original_html) * 0.9:
                            # Materially shorter than the input — Qwen likely
                            # dropped sections. Discard, keep the DeepSeek HTML.
                            refine_status = "fallback (truncated)"
                        else:
                            html = refined_html
                            refine_status = "success"
                except asyncio.TimeoutError:
                    refine_status = "fallback (error)"
                except Exception as e:
                    logger.warning(f"✨ Qwen refine raised — keeping DeepSeek HTML ({e})")
                    refine_status = "fallback (error)"
                step_outcomes["qwen_refine"] = refine_status
                if refine_status.startswith("fallback"):
                    logger.warning(
                        f"✨ Qwen refine did NOT apply: {refine_status} — the page "
                        "ships un-refined (recorded on the job row, not a completion)"
                    )
                else:
                    logger.info(f"✨ Qwen refine: {refine_status}")

        # STEP 3b: Qwen CSS/visual refinement — sibling to the copy-refine above.
        # Runs on the SAME side of the image-binding boundary, so Cloudinary URLs
        # and name↔image pairs are never in Qwen's input. Same non-blocking
        # contract (own short timeout + truncation + length gates), PLUS a
        # structure-equivalence gate: if Qwen alters element counts, ids, image
        # srcs, hrefs, or drops a class a stylesheet/JS hooks onto, we discard its
        # version and keep the prior HTML — the safety net against the
        # "unstyled section" failure mode. Ships dark (flag default OFF).
        if AI_QWEN_CSS_REFINE_ENABLED and html:
            await update_progress(80, "Polishing the styling")
            with _timed_step("qwen_css_refine", step_timings, step_outcomes):
                original_html = html
                css_status = "skipped"
                try:
                    refined_raw = await asyncio.wait_for(
                        self._improve_css_with_qwen(original_html, request.description),
                        timeout=AI_QWEN_CSS_REFINE_TIMEOUT_SECONDS,
                    )
                    # _improve_css_with_qwen returns the SAME object on its own
                    # internal None/error fallback — treat that as "skipped".
                    if not refined_raw or refined_raw is original_html:
                        css_status = "skipped"
                    else:
                        # Same truncation gates as the primary output and the
                        # copy pass: API-boundary finish_reason flag plus the
                        # post-hoc _extract_html scan. Never publish a truncated
                        # refinement.
                        qwen_api_truncated = bool(self._last_api_call.get("truncated"))
                        refined_html = self._extract_html(refined_raw)
                        refined_truncated = bool(self._last_extract_info.get("was_truncated"))
                        if not refined_html or qwen_api_truncated or refined_truncated:
                            css_status = "fallback (truncated)"
                        elif len(refined_html) < len(original_html) * 0.9:
                            # Materially shorter — Qwen likely dropped sections.
                            css_status = "fallback (truncated)"
                        elif (
                            self._structure_signature(refined_html)
                            != self._structure_signature(original_html)
                        ):
                            # Structure changed — discard, keep the prior HTML.
                            css_status = "fallback (structure changed)"
                        else:
                            html = refined_html
                            css_status = "success"
                except asyncio.TimeoutError:
                    css_status = "fallback (error)"
                except Exception as e:
                    logger.warning(f"🎨 Qwen CSS refine raised — keeping prior HTML ({e})")
                    css_status = "fallback (error)"
                step_outcomes["qwen_css_refine"] = css_status
                if css_status.startswith("fallback"):
                    logger.warning(
                        f"🎨 Qwen CSS refine did NOT apply: {css_status} — the page "
                        "ships without it (recorded on the job row, not a completion)"
                    )
                else:
                    logger.info(f"🎨 Qwen CSS refine: {css_status}")

        # Fix any remaining issues
        with _timed_step("image_matching", step_timings):
            html = self._fix_placeholders(html, request.business_name, request.description, wa_digits=wa_digits)
            html = self._fix_menu_item_images(html, request.description)

        # CRITICAL FIX: Generate AI images for Malaysian food items
        # This replaces Unsplash URLs with Cloudinary URLs from Stability AI.
        # Never override user-provided images.
        if not (request.uploaded_images and len(request.uploaded_images) > 0):
            with _timed_step("ai_food_images", step_timings):
                _food_budget = (
                    None if max_ai_images is None
                    else max(0, max_ai_images - ai_images_generated)
                )
                html, food_images_count = await self._generate_ai_food_images(
                    html,
                    max_images=_food_budget,
                    zai_phase=_zai_image_phase,
                    business_description=request.description,
                    doodle=self._is_doodle_request(request),
                )
                ai_images_generated += food_images_count

        # FINAL SAFETY NET: Fix any remaining broken/empty image URLs
        # This ensures no images are left blank or with invalid URLs
        with _timed_step("final_cleanup", step_timings):
            html = self._fix_broken_image_urls(html, request.description)
            # Safety net: remove any remaining {{placeholder}} tokens so they
            # never appear on the published site (AI sometimes outputs these).
            html = re.sub(r'\{\{[a-zA-Z_]+\}\}', '', html)
            # Sensitive-claim guard: runs here, AFTER the GLM/DeepSeek paths
            # converge, so BOTH providers' output is sanitized (the prompt
            # rules exist only on the GLM side).
            html = self._sanitize_sensitive_claims(html, request, image_urls)
            # Round 2 (§B5/§B6): every RM amount through the one formatter;
            # a 24-hour business never reads "tutup 23:59" anywhere.
            html, _n_prices = reformat_prices(html)
            if _n_prices:
                logger.info(f"💸 Reformatted {_n_prices} price(s) to RM0.00 form")
            # Menu fidelity: the merchant's items, verbatim, grouped by their
            # categories — rendered into the slot for a large menu, and in
            # every case reconciled against the data (invented card removed,
            # wrong price corrected, missing item injected). Logged per
            # correction; an error line when more than 20% needed one.
            html = self._enforce_menu_fidelity(
                html, request, wa_digits=wa_digits, language=language, model=_html_model,
                image_urls=(image_urls if image_choice != "none" else None),
            )
            # The server owns the menu / map slots: a page script that
            # refills them on load (agp: menuSlot.innerHTML = <its own list,
            # invented descriptions, no photos>) is pointed at a hidden decoy.
            try:
                from app.services.slot_scripts import neutralize_slot_scripts
                html, _n_slot_js = neutralize_slot_scripts(html)
                if _n_slot_js:
                    logger.warning(f"🧯 {_n_slot_js} page script(s) tried to refill a server-owned slot — neutralised")
            except Exception as _slot_js_err:
                logger.warning(f"🧯 Slot-script guard skipped: {_slot_js_err}")
            if bool(getattr(request, "is_24h", False)):
                html, _n_24 = enforce_24h_copy(html, language)
                if _n_24:
                    logger.info(f"🕒 Rewrote {_n_24} hours string(s) to 'Buka 24 jam'")
            # Round 2 (§B8): no section may state a fact the merchant did not
            # supply. Invented sections are stripped; essential sections lose
            # only the element carrying the invented fact.
            try:
                from app.services.fact_guard import FactSources, guard_facts
                _fact_sources = FactSources.from_texts(
                    [
                        request.description, request.business_name, getattr(request, "location_address", None),
                        getattr(request, "opening_hours", None), getattr(request, "whatsapp_number", None),
                        self._normalize_wa_digits(getattr(request, "whatsapp_number", None)),
                        getattr(request, "design_brief", None),
                    ] + [f"{i.get('name', '')} {i.get('price', '')} {i.get('description', '')}" for i in self._normalize_supplied_menu_items(getattr(request, "menu_items", None))],
                    is_24h=bool(getattr(request, "is_24h", False)),
                )
                html, _fact_report = guard_facts(html, _fact_sources)
                if _fact_report.changed:
                    logger.warning(f"🧾 Fact guard: stripped sections={_fact_report.stripped_sections} elements={_fact_report.stripped_elements} facts={_fact_report.facts[:8]}")
                self._last_fact_guard = _fact_report.as_dict()
            except Exception as _fact_err:
                logger.warning(f"🧾 Fact guard skipped: {_fact_err}")
            # Example text from a form placeholder or a stripped brief
            # fill-in must not be on the page even if the model echoed it.
            try:
                from app.services.placeholder_guard import scrub_placeholder_echo
                html, _ph_hits = scrub_placeholder_echo(html, getattr(self, "_last_placeholder_examples", []) or [], language=language)
                if _ph_hits:
                    logger.warning(f"🧹 Placeholder echo removed from the page: {_ph_hits[:6]}")
            except Exception as _ph_err:
                logger.warning(f"🧹 Placeholder echo scrub skipped: {_ph_err}")
            # Nothing empty ships: a section the guards emptied, or a pair
            # of decorative dividers framing nothing, is removed.
            try:
                from app.services.section_hygiene import clean_sections
                html, _hyg = clean_sections(html)
                if _hyg.changed:
                    logger.info(f"🧽 Section hygiene: {_hyg.as_dict()}")
            except Exception as _hyg_err:
                logger.warning(f"🧽 Section hygiene skipped: {_hyg_err}")
            # Key facts in the merchant's brief (spice levels, free refill,
            # charges such as "Take away caj RM2.00", a Coming Soon list)
            # must be on the page. The deterministic menu block replaces the
            # model's menu section and has taken those lines with it before;
            # any still missing are added under the menu, verbatim.
            html = self._enforce_brief_facts(html, request, language)
            # About / gallery images: same no-baked-in-text gate as the menu
            # images (an about photo shipped with garbled rendered text).
            if image_choice != "none":
                html = await self._gate_about_gallery_images(html, request, image_urls)
            # A menu item's photo is not shown again in Tentang Kami (the
            # section goes text-only when nothing else is left), and every
            # AI-generated photo carries "Gambar hiasan".
            try:
                from app.services.illustrative_images import label_ai_images, remove_menu_photo_reuse
                html, _n_reuse = remove_menu_photo_reuse(html, getattr(self, "_menu_photo_urls", None) or [])
                if _n_reuse:
                    logger.info(f"🖼️ Removed {_n_reuse} menu photo(s) reused in the about section")
                html, _n_lab = label_ai_images(html, getattr(self, "_ai_image_urls", None) or (), language)
                if _n_lab:
                    logger.info(f"🏷️ 'Gambar hiasan' on {_n_lab} AI-generated photo(s) outside the menu")
            except Exception as _ill_err:
                logger.warning(f"🖼️ Illustrative-image pass skipped: {_ill_err}")
            # Round 2 (§D14): a single-letter logo badge takes the plan's
            # accent colour and display font, never a default blue square.
            if plan is not None:
                try:
                    from app.services.page_hierarchy import restyle_logo_badge
                    html, _n_badge = restyle_logo_badge(
                        html, initial=request.business_name, accent=plan.palette["accent"], display_font=plan.type["display"],
                    )
                    if _n_badge:
                        logger.info(f"🔤 Logo badge restyled to the plan accent ({_n_badge})")
                except Exception as _badge_err:
                    logger.warning(f"🔤 Logo badge restyle skipped: {_badge_err}")
            # Brand assets: theme-color = the page's primary, favicon from
            # the logo (or the primary + initial), the uploaded logo in the
            # header and footer instead of a letter badge.
            try:
                from app.services.branding import apply_branding
                _tokens = extract_theme_tokens(html)
                _primary = (plan.palette.get("primary") if plan is not None and isinstance(getattr(plan, "palette", None), dict) else None) or _tokens.get("primary")
                html, _brand = apply_branding(
                    html, business_name=request.business_name, primary=_primary, logo_url=getattr(request, "logo", None),
                )
                logger.info(f"🏷️ Branding applied: {_brand.as_dict()}")
            except Exception as _brand_err:
                logger.warning(f"🏷️ Branding skipped: {_brand_err}")
            # A light (Cerah) page keeps a light hero: scrim capped at 0.45,
            # a black panel behind the copy becomes brand-coloured or white.
            try:
                _mode = str(getattr(request, "color_mode", "") or "").lower()
                _is_light = _mode == "light" or (not _mode and plan is not None and getattr(plan, "theme", "") != "dark")
                if _is_light:
                    from app.services.hero_scrim import soften_light_hero
                    _tokens_for_hero = extract_theme_tokens(html)
                    _primary_for_hero = (plan.palette.get("primary") if plan is not None and isinstance(getattr(plan, "palette", None), dict) else None) or _tokens_for_hero.get("primary")
                    html, _scrim = soften_light_hero(html, _primary_for_hero)
                    if _scrim.changed:
                        logger.info(f"🌤️ Light hero kept light: {_scrim.as_dict()}")
            except Exception as _scrim_err:
                logger.warning(f"🌤️ Hero scrim guard skipped: {_scrim_err}")
            # A strip pinned to the bottom of the hero (agp's spice-level
            # chips) is docked into the hero's flow so it never covers the
            # hero's CTA buttons on a phone.
            try:
                from app.services.hero_strip import dock_hero_bottom_strip
                html, _n_strip = dock_hero_bottom_strip(html)
                if _n_strip:
                    logger.info("🦸 Hero bottom strip docked under the hero copy (it covered the CTA on mobile)")
            except Exception as _strip_err:
                logger.warning(f"🦸 Hero strip guard skipped: {_strip_err}")
            # An element the page's CSS hides on phones (a .desktop-nav in a
            # max-width media query) must not be shown again by a Tailwind
            # display class loaded after it (agp: 632px-wide page on a phone).
            try:
                from app.services.display_conflicts import fix_hidden_display_conflicts
                html, _n_disp = fix_hidden_display_conflicts(html)
                if _n_disp:
                    logger.info(f"📱 {_n_disp} element(s) the page hides on phones now hidden for real (hidden md:flex)")
            except Exception as _disp_err:
                logger.warning(f"📱 Display-conflict guard skipped: {_disp_err}")
            # Spice levels: one compact row of three chips, never three
            # full-width blocks on a phone.
            try:
                from app.services.spice_levels import compact_spice_levels
                html, _spice = compact_spice_levels(html)
                if _spice:
                    logger.info("🌶️ Spice levels laid out as one compact row")
            except Exception as _spice_err:
                logger.warning(f"🌶️ Spice-level layout skipped: {_spice_err}")
            # The mobile nav panel carries the WhatsApp / order CTA.
            try:
                if wa_digits:
                    from app.services.business_types import detect_business_type as _detect_biz
                    from app.services.mobile_nav import ensure_mobile_nav_cta
                    from app.services.site_strings import strings_for as _strings_for
                    from app.services.whatsapp_prefill import default_prefill
                    _S = _strings_for(language)
                    _biz_for_cta = _detect_biz(request.description)
                    _cta_label = _S.get("cta_order_whatsapp", "Pesan di WhatsApp") if _biz_for_cta in ("food", "bakery") else _S.get("cta_chat_whatsapp", "WhatsApp Kami")
                    html, _mob = ensure_mobile_nav_cta(
                        html, wa_digits, label=_cta_label, prefill=default_prefill(language, _biz_for_cta),
                    )
                    if _mob:
                        logger.info("📱 WhatsApp CTA added to the mobile nav panel")
            except Exception as _mob_err:
                logger.warning(f"📱 Mobile nav CTA skipped: {_mob_err}")
            # A Waze link beside the Google Maps link the model wrote (map
            # feature off): customers here navigate with Waze.
            try:
                _addr_for_waze = str(getattr(request, "location_address", "") or "").strip()
                if _addr_for_waze:
                    from app.services.map_embed import add_waze_beside_maps_links
                    html, _n_waze = add_waze_beside_maps_links(html, _addr_for_waze, language=language)
                    if _n_waze:
                        logger.info("🗺️ Waze link added beside the Google Maps link")
            except Exception as _waze_err:
                logger.warning(f"🗺️ Waze link skipped: {_waze_err}")
            # Every phone number printed as text is a tel: link.
            try:
                from app.services.contact_links import linkify_phones
                html, _n_tel = linkify_phones(html)
                if _n_tel:
                    logger.info(f"📞 {_n_tel} phone number(s) turned into tel: links")
            except Exception as _tel_err:
                logger.warning(f"📞 tel: linking skipped: {_tel_err}")
            # A tap-to-call link beside WhatsApp in the contact section and
            # the footer: restaurants take both messages and calls.
            try:
                if wa_digits:
                    from app.services.contact_links import add_call_links
                    html, _n_call = add_call_links(html, wa_digits, language=language)
                    if _n_call:
                        logger.info(f"📞 {_n_call} tap-to-call link(s) added beside WhatsApp")
            except Exception as _call_err:
                logger.warning(f"📞 Call links skipped: {_call_err}")
            # Every link that says WhatsApp shows the WhatsApp icon.
            try:
                from app.services.contact_links import ensure_whatsapp_icons
                html, _n_waicon = ensure_whatsapp_icons(html)
                if _n_waicon:
                    logger.info(f"💬 WhatsApp icon added to {_n_waicon} WhatsApp button(s)")
            except Exception as _waicon_err:
                logger.warning(f"💬 WhatsApp icon pass skipped: {_waicon_err}")
            # A poster-style upload that still ended up outside the menu is
            # shown whole rather than cropped.
            try:
                _posters = getattr(self, "_last_poster_uploads", None) or []
                if _posters:
                    from app.services.image_roles import fix_poster_images
                    html, _n_posters = fix_poster_images(html, _posters)
                    if _n_posters:
                        logger.info(f"🖼️ {_n_posters} poster image(s) switched to object-contain")
            except Exception as _poster_err:
                logger.warning(f"🖼️ Poster fix skipped: {_poster_err}")
            # SEO / social metadata, emitted deterministically from data the
            # pipeline already has. Malaysian SMEs share by pasting the link
            # into WhatsApp; with no OG tags that renders as a bare URL.
            # Runs BEFORE validation so its metadata warnings reflect reality.
            html = self._inject_seo_metadata(
                html, request, image_urls, operating_hours=self._structured_hours_for(request),
            )
            # Quality floor (§8): lang, viewport, reduced-motion, visible
            # focus, lazy-loading, image dimensions — deterministic and
            # idempotent, applied to every generated page.
            try:
                html, _floor = apply_quality_floor(html, language=language)
                if _floor.applied:
                    logger.info(f"🧱 Quality floor applied: {_floor.applied}")
                for _w in _floor.warnings:
                    logger.info(f"🧱 Quality floor: {_w}")
            except Exception as _floor_err:
                logger.warning(f"⚠️ Quality floor skipped: {_floor_err}")
            # An id-less hero is found by sibling order everywhere else
            # (layout guards, nav anchors, the video patcher). Name it once.
            try:
                from app.services.hero_video_patcher import ensure_hero_id
                html, _stamped = ensure_hero_id(html)
                if _stamped:
                    logger.info("🏷️ Hero section had no id — stamped id=\"home\"")
            except Exception as _hero_id_err:
                logger.warning(f"⚠️ Hero id stamp skipped: {_hero_id_err}")

        # POST-GENERATION VALIDATION — compares the OUTPUT against the merchant's
        # INPUT. Errors get exactly one repair attempt before being surfaced;
        # callers fail closed on a result that still has errors.
        await update_progress(85, "Checking the page against your brief")
        with _timed_step("validation", step_timings):
            html, validation = await self._validate_and_repair(
                html, request, prompt=prompt, model=_html_model
            )
            # Deterministic floor for the constraints the model keeps dropping.
            html = self._enforce_design_constraints(html, request)
            # Copy may only point at what is on the page.
            html, _unbacked = self._enforce_copy_claims(html, request)
            self._add_copy_claim_errors(validation, _unbacked)
            # P3 telemetry: which Layout Safety Guard rules still have work to
            # do on freshly generated HTML. Each firing guard is a generator
            # defect being patched at serve time; a guard that stops firing
            # across production traffic is one that can be retired. Logged,
            # never enforced — this must not change what ships.
            try:
                _guards = firing_guards(html)
                logger.info(
                    f"🧱 Layout guards that would fire: {_guards or 'none'} "
                    f"[model={_html_model or 'unknown'}]"
                )
            except Exception as _g_err:
                logger.warning(f"⚠️ Layout guard audit failed: {_g_err}")

        total_time = time.time() - start_time
        logger.info("✅ ALL STEPS COMPLETE")
        logger.info(f"   Final size: {len(html)} characters")
        logger.info(f"   ⏱️  Total generation time: {total_time:.1f}s")
        self._log_timing_breakdown(step_timings, total_time)

        await update_progress(90, "Finalizing website")

        # Determine integrations based on mode
        if request.include_ecommerce:
            integrations = ["Delivery System (to be injected)", "WhatsApp Contact", "Mobile Responsive", "Cloudinary Images"]
        else:
            integrations = ["WhatsApp", "Contact Form", "Mobile Responsive", "Cloudinary Images"]

        return self._flag_missing_images(AIGenerationResponse(
            html_content=html,
            css_content=None,
            js_content=None,
            meta_title=request.business_name,
            meta_description=f"{request.business_name} - {request.description[:150]}",
            sections=["Header", "Hero", "About", "Services", "Gallery", "Contact", "Footer"],
            integrations_included=integrations,
            ai_images_count=ai_images_generated,
            validation_ok=validation.ok,
            validation_errors=validation.error_messages(),
            validation_warnings=[str(w) for w in validation.warnings],
            step_outcomes=step_outcomes,
            menu_fidelity=getattr(self, "_last_menu_fidelity", None),
            was_truncated=truncation_flags.get("was_truncated", False),
            truncation_retries=truncation_flags.get("truncation_retries", 0),
            needs_manual_review=truncation_flags.get("needs_manual_review", False),
            step_timings=step_timings,
        ))

    @staticmethod
    def _add_copy_claim_errors(validation, messages: List[str]) -> None:
        from app.services.generation_validator import ValidationIssue
        for message in messages or []:
            validation.errors.append(ValidationIssue(code="copy_claim_unbacked", message=message))

    def _enforce_copy_claims(self, html: str, request: WebsiteGenerationRequest) -> Tuple[str, List[str]]:
        """Copy may only point at what is on the page (a portfolio, an
        email link, WhatsApp, a map, delivery, a way to book). Sentences
        that point at something missing are removed; what could not be
        removed is returned as validation errors. Never raises."""
        self._last_copy_claims = None
        try:
            from app.services import copy_claims
            items = self._normalize_supplied_menu_items(getattr(request, "menu_items", None)) or []
            brief = " ".join(
                [str(getattr(request, "description", "") or ""), str(getattr(request, "promo_text", "") or "")]
                + [f"{it.get('name', '')} {it.get('description', '')}" for it in items]
                + [str(t) for t in (getattr(request, "testimonials", None) or [])]
            )
            html, report = copy_claims.enforce_page(
                html,
                business_name=str(getattr(request, "business_name", "") or ""),
                item_names=[str(it.get("name") or "") for it in items],
                address=str(getattr(request, "location_address", "") or ""),
                delivery_on=bool(getattr(request, "delivery_enabled", False) or getattr(request, "include_ecommerce", False)),
                payment_methods=getattr(request, "payment_methods", None) or (),
                brief=brief,
            )
            self._last_copy_claims = report.as_dict()
            if report.removed:
                logger.warning(f"✂️ Copy claims removed (not on the page): {report.removed}")
            if report.remaining:
                logger.error(f"🔴 Copy still points at what the page lacks: {report.remaining}")
            return html, list(report.remaining)
        except Exception as err:
            logger.warning(f"✂️ Copy-claim check skipped: {err}")
            return html, []

    def _flag_missing_images(self, response: AIGenerationResponse) -> AIGenerationResponse:
        """A build that asked for AI pictures and has none on the page is
        not a pass: it is flagged for a human and says why."""
        outcome = getattr(self, "_last_image_outcome", None) or {}
        if outcome.get("none_on_page") and outcome.get("late"):
            # Not missing: still being drawn (a busy image queue). They are
            # added to the page as they arrive; the job is flagged later
            # only if none ever does (main.py, when the wait ends).
            response.validation_warnings = list(response.validation_warnings or []) + [
                f"images_late: {outcome['late']} AI image(s) were still being drawn when the build finished"
            ]
        elif outcome.get("none_on_page"):
            response.needs_manual_review = True
            response.validation_warnings = list(response.validation_warnings or []) + [
                f"images_missing: {outcome.get('wanted', 0)} AI image(s) were requested and none reached the page"
            ]
        elif outcome.get("stock_fallback"):
            response.validation_warnings = list(response.validation_warnings or []) + [
                f"images_stock_fallback: {outcome['stock_fallback']} slot(s) use a stock photo because the AI image failed"
            ]
        return response

    async def generate_plan_variants(
        self,
        request: WebsiteGenerationRequest,
        image_choice: str = "upload",
        n_plans: int = 3,
        progress_callback: Optional[Callable[[int, str], Awaitable[None]]] = None,
    ) -> List[Dict]:
        """Multi-style preview (§0): Pass 1 returns ``n_plans`` distinct
        plans and each gets ONE low-fidelity Pass 2 build — uploaded images
        only, lint repairs, no image generation, no critique, no widgets.
        The merchant picks one and that plan alone runs the full pipeline
        (``preferred_plan`` on a fresh generation).

        Returns a list of {style, name, description, html, plan} dicts; a
        variant whose HTML call failed is dropped."""
        async def _progress(pct: int, msg: str) -> None:
            if progress_callback:
                try:
                    await progress_callback(pct, msg)
                except Exception:
                    pass

        language = request.language.value if hasattr(request, "language") and request.language else "ms"
        language = "en" if str(language).lower().endswith("en") else "ms"
        color_mode = getattr(request, "color_mode", "light") or "light"
        design_brief = normalize_design_brief(getattr(request, "design_brief", None))
        uploaded = list(getattr(request, "uploaded_images", None) or []) if image_choice != "none" else []
        image_urls: Dict[str, str] = {}
        if uploaded:
            def _url(img):
                return img.get("url", img.get("URL", "")) if isinstance(img, dict) else (str(img) if img else "")

            def _name(img):
                return img.get("name", "") if isinstance(img, dict) else ""

            start = 0
            if "hero" in (_name(uploaded[0]) or "").lower():
                image_urls["hero"] = _url(uploaded[0])
                start = 1
            for i in range(1, 5):
                idx = start + i - 1
                if idx < len(uploaded):
                    image_urls[f"gallery{i}"] = _url(uploaded[idx])
                    image_urls[f"gallery{i}_name"] = _name(uploaded[idx])
        ordered = self._ordered_prompt_image_urls(image_urls)

        await _progress(40, "Designer writing three plans")
        brief = self._plan_brief_for(
            request, color_mode=color_mode, has_images=bool(ordered), image_count=len(ordered),
            design_brief=design_brief, language=language, gallery_count=self._gallery_image_count(request),
        )
        color_mode = "dark" if brief.theme == "dark" else "light"
        self._last_color_mode = color_mode
        plans = await self._direct_design_plan(brief, n_plans=n_plans)

        variants: List[Dict] = []
        wa_digits = self._normalize_wa_digits(request.whatsapp_number)
        if page_mode() == PAGE_MODE_DETERMINISTIC:
            # Composed previews: one copy call, then every plan's theme on
            # the same sections — seconds, not three HTML generations, and
            # what the merchant picks is exactly what the final build renders.
            await _progress(45, "Writing the copy")
            spec, _ = self._composed_spec_and_theme(
                request, image_urls=image_urls, plan=plans[0], color_mode=color_mode, language=language,
                image_choice=("upload" if uploaded else "none"),
            )
            copy = await self._write_copy(spec, timeout=min(AI_COPY_TIMEOUT_SECONDS, 30.0))
            from app.services.sections import theme_from_plan
            for i, plan in enumerate(plans):
                await _progress(60 + i * 10, f"Composing preview {i + 1} of {len(plans)}: {plan.direction_name}")
                theme = theme_from_plan(plan, color_mode=color_mode, design_style=getattr(request, "design_style", None),
                                        brand_colors=getattr(request, "colors", None))
                html = self._compose_html(spec, theme, copy, request=request, language=language)
                html, _ = apply_quality_floor(html, language=language)
                variants.append({
                    "style": plan.direction, "name": plan.direction_name, "description": plan.why,
                    "html": html, "plan": plan.as_dict(), "lint": {"ok": True, "errors": [], "composed": True},
                    "theme": theme.as_dict(),
                })
                logger.info(f"✅ Composed preview {i + 1}: {plan.direction_name} ({len(html)} chars, {theme.variant})")
            return variants
        for i, plan in enumerate(plans):
            await _progress(45 + i * 15, f"Building preview {i + 1} of {len(plans)}: {plan.direction_name}")
            concept = plan.to_concept(language)
            prompt = self._build_strict_prompt(
                request.business_name, request.description, "modern", uploaded, language,
                whatsapp_number=request.whatsapp_number, location_address=request.location_address,
                image_choice=("upload" if uploaded else "none"), images=image_urls,
                include_ecommerce=request.include_ecommerce, color_mode=color_mode,
                include_whatsapp=request.include_whatsapp, include_maps=request.include_maps,
                include_contact_form=bool(getattr(request, "include_contact_form", True)),
                brand_colors=getattr(request, "colors", None), menu_items=getattr(request, "menu_items", None),
                show_prices=bool(getattr(request, "show_prices", True)),
                design_style=getattr(request, "design_style", None), design_brief=design_brief,
                design_freedom=FREEDOM_DESIGNER, concept=concept, plan=plan,
                hero_video=bool(getattr(request, "hero_video", False)),
                include_social=bool(getattr(request, "include_social", False)),
                social_media=getattr(request, "social_media", None),
                payment_methods=getattr(request, "payment_methods", None),
                opening_hours=getattr(request, "opening_hours", None),
                gallery_count=self._gallery_image_count(request),
            )
            html_raw = None
            if USE_GLM_FOR_HTML and self.zai_api_key:
                try:
                    html_raw = await asyncio.wait_for(
                        self._call_glm(prompt, has_images=bool(ordered), designer_mode=True, plan_mode=True),
                        timeout=AI_GLM_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    html_raw = None
                if html_raw and (self._last_api_call.get("truncated") or "<" not in html_raw):
                    html_raw = None
                if html_raw:
                    html_raw = self._replace_photo_slots(html_raw, ordered)
            if not html_raw:
                try:
                    html_raw = await asyncio.wait_for(
                        self._call_deepseek(prompt, model=self.deepseek_model_pro, system_prompt=DESIGNER_SYSTEM_PROMPT),
                        timeout=AI_PRIMARY_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    html_raw = None
            if not html_raw:
                logger.error(f"❌ Preview {i + 1} ({plan.direction_name}) produced no HTML — dropped")
                continue
            html = self._extract_html(html_raw) or html_raw
            html, lint = lint_anti_template(html, allow_aos=False, hours_supplied=bool(getattr(request, "opening_hours", None)))
            html = self._fix_placeholders(html, request.business_name, request.description, wa_digits=wa_digits)
            html = self._fix_broken_image_urls(html, request.description)
            html = self._sanitize_sensitive_claims(html, request)
            html, _ = apply_quality_floor(html, language=language)
            variants.append({
                "style": plan.direction,
                "name": plan.direction_name,
                "description": plan.why,
                "html": html,
                "plan": plan.as_dict(),
                "lint": lint.as_dict(),
            })
            logger.info(f"✅ Preview {i + 1}: {plan.direction_name} ({len(html)} chars, lint {'clean' if lint.ok else 'issues'})")
        return variants

    async def generate_multi_style(
        self,
        request: WebsiteGenerationRequest
    ) -> Dict[str, AIGenerationResponse]:
        """Generate 3 style variations"""

        logger.info("=" * 80)
        logger.info("🎨 MULTI-STYLE GENERATION - 3 VARIATIONS")
        logger.info("=" * 80)

        results = {}

        for style in ("modern", "minimal", "bold"):
            logger.info(f"\n--- Generating {style.upper()} style ---")

            # Get language from request
            language = request.language.value if hasattr(request, 'language') and request.language else "ms"

            # Get color_mode from request
            color_mode = getattr(request, 'color_mode', 'light') or 'light'
            if color_mode not in ('light', 'dark'):
                color_mode = 'light'
            self._last_color_mode = color_mode

            # Senior Designer mode on the multi-style path: same freedom
            # mode + brief as generate_website, but no concept step — the
            # three named styles (modern/minimal/bold) ARE the direction here.
            _ms_freedom = resolve_design_freedom(
                getattr(request, "design_freedom", None),
                template_id=getattr(request, "template_id", None),
            )
            _ms_brief = normalize_design_brief(getattr(request, "design_brief", None))
            _ms_designer = _ms_freedom == FREEDOM_DESIGNER

            prompt = self._build_strict_prompt(
                request.business_name,
                request.description,
                style,
                request.uploaded_images,
                language,
                whatsapp_number=request.whatsapp_number,
                location_address=request.location_address,
                color_mode=color_mode,
                include_whatsapp=request.include_whatsapp,
                include_maps=request.include_maps,
                include_ecommerce=request.include_ecommerce,
                brand_colors=getattr(request, "colors", None),
                menu_items=getattr(request, "menu_items", None),
                show_prices=bool(getattr(request, "show_prices", True)),
                design_style=getattr(request, "design_style", None),
                design_brief=_ms_brief,
                design_freedom=_ms_freedom,
            )

            # GLM (Z.ai) primary path — strictly PREPENDED, gated by
            # USE_GLM_FOR_HTML. Any GLM failure (no key, error, empty/non-HTML
            # content, truncation, timeout) leaves html=None and the DeepSeek
            # path below runs unchanged. Mirrors generate_website.
            html = None
            if USE_GLM_FOR_HTML and self.zai_api_key:
                # Uploaded images are the only real URLs on the multi-style
                # path (no Stability step). Flattened up front because their
                # presence picks GLM's prompt mode: PHOTO_SLOT contract vs
                # no-photo typography-led design.
                _ordered_urls: List[str] = []
                for _img in (request.uploaded_images or []):
                    if isinstance(_img, dict):
                        _u = _img.get("url", _img.get("URL", ""))
                    else:
                        _u = str(_img) if _img else ""
                    if _u:
                        _ordered_urls.append(_u)
                try:
                    html = await asyncio.wait_for(
                        self._call_glm(
                            prompt,
                            has_images=bool(_ordered_urls),
                            designer_mode=_ms_designer,
                        ),
                        timeout=AI_GLM_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    logger.error(
                        f"⏰ GLM timed out (style={style}, "
                        f"budget={AI_GLM_TIMEOUT_SECONDS}s) — falling back to DeepSeek"
                    )
                    html = None
                if html and self._last_api_call.get("truncated"):
                    logger.error(f"🚨 GLM output truncated (style={style}) — falling back to DeepSeek")
                    html = None
                if html and "<" not in html:
                    logger.error(f"🟣 GLM returned non-HTML output (style={style}) — falling back to DeepSeek")
                    html = None
                if html:
                    # Premium design critique loop — same contract as the
                    # generate_website hook: one review, max one revision,
                    # zero calls with the flag off.
                    html = await self._run_premium_design_loop(
                        html,
                        has_images=bool(_ordered_urls),
                        design_brief=_ms_brief,
                        designer_mode=_ms_designer,
                    )
                    # Bind PHOTO_SLOT_N tokens to the uploaded image URLs in
                    # order of appearance. No-op in no-photo mode.
                    html = self._replace_photo_slots(html, _ordered_urls)
                    logger.info(f"🟣 GLM primary path succeeded (style={style}) — skipping DeepSeek")

            # DeepSeek-only path. The legacy Qwen fallback was removed
            # on the deepseek-only-no-qwen branch. wait_for still bounds
            # the call so a hung style doesn't burn the budget for the
            # other two — but on timeout we simply skip the style rather
            # than retrying with another provider.
            if not html:
                try:
                    html = await asyncio.wait_for(
                        self._call_deepseek(
                            prompt,
                            model=self.deepseek_model_pro,
                            system_prompt=DESIGNER_SYSTEM_PROMPT if _ms_designer else None,
                        ),
                        timeout=AI_PRIMARY_TIMEOUT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    logger.error(
                        f"⏰ DeepSeek timed out (style={style}, "
                        f"budget={AI_PRIMARY_TIMEOUT_SECONDS}s) — skipping this style"
                    )
                    html = None

            if html:
                html = self._extract_html(html)

                # Validate and retry once if constraints were ignored
                if html:
                    required_urls: List[str] = []
                    if request.uploaded_images and len(request.uploaded_images) > 0:
                        def _url(img):
                            if isinstance(img, dict):
                                return img.get("url", img.get("URL", ""))
                            return str(img) if img else ""

                        def _name(img):
                            if isinstance(img, dict):
                                return img.get("name", "")
                            return ""

                        gallery_start_index = 0
                        first_name = (_name(request.uploaded_images[0]) or "").strip().lower()
                        if first_name == "hero image" or "hero" in first_name:
                            required_urls.append(_url(request.uploaded_images[0]))
                            gallery_start_index = 1
                        for i in range(4):
                            idx = gallery_start_index + i
                            if idx < len(request.uploaded_images):
                                required_urls.append(_url(request.uploaded_images[idx]))

                    # Empty when unusable — validation then stops REQUIRING a
                    # wa.me link, instead of demanding the fake default.
                    wa_digits = self._normalize_wa_digits(request.whatsapp_number)

                    errors = self._validate_generated_html(
                        html,
                        required_image_urls=[u for u in required_urls if u],
                        required_wa_digits=wa_digits,
                    )
                    if errors:
                        logger.warning(f"⚠️ {style} HTML validation failed; retrying once")
                        retry_prompt = (
                            prompt
                            + "\n\n=== VALIDATION FAILURES (MUST FIX) ===\n"
                            + "\n".join(f"- {e}" for e in errors)
                            + "\nRegenerate the FULL HTML from scratch. Output ONLY HTML."
                        )
                        retry = await self._call_deepseek(retry_prompt, temperature=0.1, model=self.deepseek_model_pro)
                        if not retry:
                            retry = await self._call_qwen(retry_prompt, temperature=0.1)
                        retry_html = self._extract_html(retry) if retry else None
                        if retry_html:
                            html = retry_html

                # ── Qwen copywriting refinement (polish pass) ─────────────────
                # AFTER DeepSeek HTML, BEFORE the deterministic image steps below
                # (_fix_menu_item_images, _generate_ai_food_images,
                # _fix_broken_image_urls) so Qwen can never clobber the
                # name↔image pairs or Cloudinary URLs. Non-blocking: own short
                # timeout + try/except, and a truncation/short-output gate. On
                # anything other than a clean improvement we keep the DeepSeek
                # HTML. (Mirrors generate_website.)
                refine_status = "skipped"
                original_html = html
                try:
                    refined_raw = await asyncio.wait_for(
                        self._improve_with_qwen(original_html, request.description),
                        timeout=AI_QWEN_REFINE_TIMEOUT_SECONDS,
                    )
                    if not refined_raw or refined_raw is original_html:
                        refine_status = "skipped"
                    else:
                        qwen_api_truncated = bool(self._last_api_call.get("truncated"))
                        refined_html = self._extract_html(refined_raw)
                        refined_truncated = bool(self._last_extract_info.get("was_truncated"))
                        if not refined_html or qwen_api_truncated or refined_truncated:
                            refine_status = "fallback (truncated)"
                        elif len(refined_html) < len(original_html) * 0.9:
                            refine_status = "fallback (truncated)"
                        else:
                            html = refined_html
                            refine_status = "success"
                except asyncio.TimeoutError:
                    refine_status = "fallback (error)"
                except Exception as e:
                    logger.warning(f"✨ Qwen refine raised ({style}) — keeping DeepSeek HTML ({e})")
                    refine_status = "fallback (error)"
                logger.info(f"✨ Qwen refine ({style}): {refine_status}")

                html = self._fix_placeholders(html, request.business_name, request.description, wa_digits=wa_digits)
                html = self._fix_menu_item_images(html, request.description)

                # CRITICAL FIX: Generate AI images for Malaysian food items
                # This replaces Unsplash URLs with Cloudinary URLs from Stability AI
                style_ai_images = 0
                if not (request.uploaded_images and len(request.uploaded_images) > 0):
                    html, style_ai_images = await self._generate_ai_food_images(
                        html,
                        business_description=request.description,
                        doodle=self._is_doodle_request(request),
                    )

                # FINAL SAFETY NET: Fix any remaining broken/empty image URLs
                html = self._fix_broken_image_urls(html, request.description)

                # Sensitive-claim guard — same protection as generate_website.
                html = self._sanitize_sensitive_claims(html, request)

                results[style] = AIGenerationResponse(
                    html_content=html,
                    css_content=None,
                    js_content=None,
                    meta_title=f"{request.business_name} - {style.title()}",
                    meta_description=f"{request.business_name} - {request.description[:150]}",
                    sections=["Header", "Hero", "About", "Services", "Gallery", "Contact", "Footer"],
                    integrations_included=["WhatsApp", "Contact Form", "Mobile Responsive"],
                    ai_images_count=style_ai_images,
                )
                logger.info(f"✅ {style} style complete")
            else:
                logger.error(f"❌ {style} style failed")

        logger.info(f"\n✅ Generated {len(results)}/3 styles successfully")
        return results


# Create singleton instance
for _name in PER_BUILD_ATTRS:
    setattr(AIService, _name, _per_build(_name))
del _name

ai_service = AIService()
