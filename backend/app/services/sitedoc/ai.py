"""Provider-neutral model access for the site-document pipeline.

Everything here runs on the server. A provider is anything that can turn a
(system, user) pair into one JSON object; the pipeline never sees which
vendor answered. Two roles are configured separately so a cheap fast model
can write and a different one can review:

    AI_TEXT_PROVIDER    AI_TEXT_API_KEY    AI_TEXT_BASE_URL    AI_TEXT_MODEL
    AI_REVIEW_PROVIDER  AI_REVIEW_API_KEY  AI_REVIEW_BASE_URL  AI_REVIEW_MODEL

``*_PROVIDER`` is ``zai`` (default: the Z.ai GLM account the app already
uses), ``openai`` (any OpenAI-compatible ``/chat/completions`` endpoint),
or ``mock`` (no network; the pipeline's deterministic output). An unset
text role falls back to ``ZAI_API_KEY`` / ``ZAI_API_URL`` / ``ZAI_MODEL``;
an unset review role falls back to the text role.

Rules this module keeps:

* a key is read from the environment at call time, sent only in the
  ``Authorization`` header, and never logged, returned or put in an error;
* every call has a timeout and a bounded number of attempts;
* a response is only ever parsed as JSON data - nothing is evaluated;
* usage is logged as counts and timings, never prompt or response text
  (a prompt carries the merchant's description).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol

import httpx
from loguru import logger

ROLES = ("text", "review")
DEFAULT_TIMEOUT_SECONDS = 90.0
DEFAULT_MAX_ATTEMPTS = 2
RETRY_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


class AIError(Exception):
    """A model call that did not produce usable JSON. ``code`` is stable
    and safe to show; ``message`` never contains a key or a prompt."""

    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class Usage:
    provider: str = ""
    model: str = ""
    purpose: str = ""
    attempts: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    elapsed_ms: int = 0

    def as_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class AIResult:
    data: Dict[str, Any]
    usage: Usage


class TextProvider(Protocol):
    name: str
    model: str

    async def complete_json(self, *, system: str, user: str, purpose: str, max_tokens: int = 2000,
                            temperature: float = 0.6) -> AIResult: ...


@dataclass(frozen=True)
class ProviderConfig:
    role: str
    provider: str
    base_url: str
    model: str
    api_key: str = field(repr=False, default="")
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_attempts: int = DEFAULT_MAX_ATTEMPTS

    @property
    def configured(self) -> bool:
        return self.provider == "mock" or bool(self.api_key and self.base_url and self.model)

    def public(self) -> Dict[str, Any]:
        """What may be shown to an operator: never the key."""
        return {"role": self.role, "provider": self.provider, "model": self.model, "configured": self.configured}


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name) or default)
    except ValueError:
        return default


def config_for(role: str = "text") -> ProviderConfig:
    """The provider settings for ``role``, read now (so an env change or a
    test patch takes effect without a restart)."""
    if role not in ROLES:
        raise ValueError(f"unknown AI role {role!r}")
    prefix = f"AI_{role.upper()}_"
    provider = _env(prefix + "PROVIDER").lower()
    key, base, model = _env(prefix + "API_KEY"), _env(prefix + "BASE_URL"), _env(prefix + "MODEL")
    if role == "review" and not (provider or key or base or model):
        text = config_for("text")
        return ProviderConfig("review", text.provider, text.base_url, text.model, text.api_key, text.timeout_seconds, text.max_attempts)
    if not provider:
        provider = "zai" if (not base or "z.ai" in base) else "openai"
    if provider == "zai":
        from app.core.config import settings
        key = key or _env("ZAI_API_KEY") or settings.ZAI_API_KEY
        base = base or _env("ZAI_API_URL") or _env("ZAI_BASE_URL") or settings.ZAI_API_URL
        model = model or _env("ZAI_MODEL") or settings.ZAI_MODEL
    timeout = _env_float(prefix + "TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS)
    attempts = max(1, min(4, int(_env_float(prefix + "MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS))))
    return ProviderConfig(role, provider, base.rstrip("/"), model, key, timeout, attempts)


# ---------------------------------------------------------------------------
# JSON out of a completion
# ---------------------------------------------------------------------------

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)


def parse_json_object(text: str) -> Dict[str, Any]:
    """The one JSON object in ``text``. Tolerates a code fence and prose
    around the object; anything else is an ``AIError``."""
    if not isinstance(text, str) or not text.strip():
        raise AIError("empty_response", "The model returned nothing.", retryable=True)
    body = _FENCE.sub("", text.strip())
    candidates = [body]
    start, end = body.find("{"), body.rfind("}")
    if 0 <= start < end:
        candidates.append(body[start:end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict):
            return data
    raise AIError("invalid_json", "The model did not return a JSON object.", retryable=True)


# ---------------------------------------------------------------------------
# OpenAI-compatible provider (Z.ai, DeepSeek, Qwen, OpenAI, a local gateway)
# ---------------------------------------------------------------------------

class OpenAICompatibleProvider:
    def __init__(self, config: ProviderConfig, *, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.config = config
        self.name = config.provider
        self.model = config.model
        self._transport = transport

    def _bodies(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Request shapes to try in order. GLM needs its reasoning switched
        on explicitly; a gateway that rejects the extra fields gets the
        plain OpenAI shape."""
        if self.name == "zai":
            effort = _env("AI_TEXT_REASONING_EFFORT") or "low"
            return [{**base, "thinking": {"type": "enabled"}, "reasoning_effort": effort}, base]
        return [{**base, "response_format": {"type": "json_object"}}, base]

    async def complete_json(self, *, system: str, user: str, purpose: str, max_tokens: int = 2000,
                            temperature: float = 0.6) -> AIResult:
        cfg = self.config
        if not cfg.configured:
            raise AIError("not_configured", "No AI provider is configured for this server.")
        usage = Usage(provider=self.name, model=self.model, purpose=purpose)
        base = {
            "model": cfg.model, "temperature": temperature, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        bodies = self._bodies(base)
        shape = 0
        started = time.monotonic()
        last: AIError = AIError("failed", "The model call failed.")
        for attempt in range(1, cfg.max_attempts + 1):
            usage.attempts = attempt
            try:
                async with httpx.AsyncClient(timeout=cfg.timeout_seconds, transport=self._transport) as client:
                    response = await client.post(
                        f"{cfg.base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
                        json=bodies[shape],
                    )
                    if response.status_code == 400 and shape + 1 < len(bodies):
                        shape += 1
                        response = await client.post(
                            f"{cfg.base_url}/chat/completions",
                            headers={"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"},
                            json=bodies[shape],
                        )
                if response.status_code != 200:
                    retryable = response.status_code in RETRY_STATUS
                    last = AIError("provider_error", f"The AI provider answered {response.status_code}.", retryable=retryable)
                    if not retryable:
                        break
                else:
                    payload = response.json()
                    stats = payload.get("usage") or {}
                    usage.prompt_tokens += int(stats.get("prompt_tokens") or 0)
                    usage.completion_tokens += int(stats.get("completion_tokens") or 0)
                    choice = (payload.get("choices") or [{}])[0]
                    content = (choice.get("message") or {}).get("content") or ""
                    data = parse_json_object(content)
                    usage.elapsed_ms = int((time.monotonic() - started) * 1000)
                    _log_usage(usage, ok=True)
                    return AIResult(data=data, usage=usage)
            except AIError as err:
                last = err
                if not err.retryable:
                    break
            except httpx.TimeoutException:
                last = AIError("timeout", f"The AI provider did not answer within {int(cfg.timeout_seconds)}s.", retryable=True)
            except (httpx.HTTPError, ValueError):
                last = AIError("network", "The AI provider could not be reached.", retryable=True)
            if attempt < cfg.max_attempts:
                await asyncio.sleep(min(4.0, 0.6 * 2 ** (attempt - 1)))
        usage.elapsed_ms = int((time.monotonic() - started) * 1000)
        _log_usage(usage, ok=False, code=last.code)
        raise last


def _log_usage(usage: Usage, *, ok: bool, code: str = "") -> None:
    logger.info(
        f"🧩 SITEDOC_AI purpose={usage.purpose} provider={usage.provider} model={usage.model} ok={ok} "
        f"attempts={usage.attempts} in={usage.prompt_tokens} out={usage.completion_tokens} ms={usage.elapsed_ms}"
        + (f" error={code}" if code else "")
    )


# ---------------------------------------------------------------------------
# Mock provider: tests and offline runs
# ---------------------------------------------------------------------------

Handler = Callable[[str, str, str], "Dict[str, Any] | str | Exception | Awaitable[Any]"]


class MockProvider:
    """Answers from a handler ``(purpose, system, user) -> dict | str |
    Exception``. A ``str`` goes through the same JSON parsing as a real
    completion, so malformed-response tests exercise the real path. With
    no handler every call fails with ``mock_no_answer`` and the pipeline
    uses its deterministic output - no network, no cost."""

    name = "mock"
    model = "mock"

    def __init__(self, handler: Optional[Handler] = None):
        self.handler = handler
        self.calls: List[Dict[str, str]] = []

    async def complete_json(self, *, system: str, user: str, purpose: str, max_tokens: int = 2000,
                            temperature: float = 0.6) -> AIResult:
        self.calls.append({"purpose": purpose, "system": system, "user": user})
        usage = Usage(provider=self.name, model=self.model, purpose=purpose, attempts=1)
        if self.handler is None:
            raise AIError("mock_no_answer", "The mock provider has no answer for this call.")
        answer = self.handler(purpose, system, user)
        if asyncio.iscoroutine(answer):
            answer = await answer
        if isinstance(answer, Exception):
            raise answer
        data = parse_json_object(answer) if isinstance(answer, str) else answer
        if not isinstance(data, dict):
            raise AIError("invalid_json", "The model did not return a JSON object.", retryable=True)
        return AIResult(data=data, usage=usage)


def get_provider(role: str = "text") -> TextProvider:
    config = config_for(role)
    if config.provider == "mock":
        return MockProvider()
    return OpenAICompatibleProvider(config)
