"""Where site documents, their versions and generation runs are kept.

Tables (migration 073_site_documents.sql, service role only):

``site_documents``          one restaurant site a merchant is designing
``site_document_versions``  every saved SiteDocument, numbered per site;
                            a version is immutable once written
``site_generations``        one generation run and the stage it is at
``site_document_events``    audit log: generations, selections, publishes

Ownership is enforced here, not only at the API: every read and write of
a site takes the caller's ``user_id`` and filters on it, so a site id
guessed from another merchant reads as "not found".

Storage goes through one small backend object (PostgREST with the service
role in production, a dict of lists in tests) so the suite needs no
database and no network.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from loguru import logger

from app.services.sitedoc.schema import SCHEMA_VERSION, SiteDocument, parse_document

SITES = "site_documents"
VERSIONS = "site_document_versions"
GENERATIONS = "site_generations"
EVENTS = "site_document_events"

MAX_VERSIONS_PER_SITE = 60
VERSION_SOURCES = ("generate", "edit", "restore", "import")
VERSION_META = "id,site_id,version_no,concept_key,concept_name,rationale,source,label,checks,schema_version,created_by,created_at"
SITE_COLUMNS = "id,user_id,website_id,name,status,selected_version_id,brief,created_at,updated_at"


class StoreError(RuntimeError):
    """The store could not be reached or refused the write."""


class NotFound(LookupError):
    """No such row for this user (it may exist for someone else)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Backends
# ---------------------------------------------------------------------------

class RestBackend:
    """PostgREST with the service role key (RLS is bypassed; the functions
    below add the ownership filters)."""

    def _url(self, table: str) -> str:
        from app.services.supabase_client import supabase_service
        return f"{supabase_service.url}/rest/v1/{table}"

    async def select(self, table: str, params: Dict[str, str]) -> List[Dict[str, Any]]:
        from app.services.supabase_client import supabase_service
        async with supabase_service._client() as client:
            response = await client.get(self._url(table), headers=supabase_service.headers, params=params)
        if response.status_code != 200:
            raise StoreError(f"{table} select failed: {response.status_code}")
        return response.json() or []

    async def insert(self, table: str, row: Dict[str, Any]) -> Dict[str, Any]:
        from app.services.supabase_client import supabase_service
        async with supabase_service._client() as client:
            response = await client.post(
                self._url(table), headers={**supabase_service.headers, "Prefer": "return=representation"}, json=row,
            )
        if response.status_code not in (200, 201):
            raise StoreError(f"{table} insert failed: {response.status_code}")
        data = response.json()
        return data[0] if isinstance(data, list) and data else (data or row)

    async def update(self, table: str, filters: Dict[str, str], data: Dict[str, Any]) -> List[Dict[str, Any]]:
        from app.services.supabase_client import supabase_service
        async with supabase_service._client() as client:
            response = await client.patch(
                self._url(table), headers={**supabase_service.headers, "Prefer": "return=representation"},
                params={k: f"eq.{v}" for k, v in filters.items()}, json=data,
            )
        if response.status_code not in (200, 204):
            raise StoreError(f"{table} update failed: {response.status_code}")
        return response.json() if response.content else []


class MemoryBackend:
    """Tables as lists. Understands the PostgREST operators this module
    uses (eq., gte., order, limit, select)."""

    def __init__(self) -> None:
        self.tables: Dict[str, List[Dict[str, Any]]] = {}

    @staticmethod
    def _match(row: Dict[str, Any], key: str, expr: str) -> bool:
        op, _, value = expr.partition(".")
        actual = row.get(key)
        if op == "eq":
            return str(actual) == value
        if op == "gte":
            return str(actual or "") >= value
        if op == "is" and value == "null":
            return actual is None
        raise ValueError(f"unsupported filter {expr!r}")

    async def select(self, table: str, params: Dict[str, str]) -> List[Dict[str, Any]]:
        rows = list(self.tables.get(table, []))
        for key, expr in params.items():
            if key in ("select", "order", "limit"):
                continue
            rows = [r for r in rows if self._match(r, key, expr)]
        if params.get("order"):
            column, _, direction = params["order"].partition(".")
            rows.sort(key=lambda r: (r.get(column) is None, r.get(column)), reverse=direction == "desc")
        if params.get("limit"):
            rows = rows[: int(params["limit"])]
        columns = [c for c in (params.get("select") or "*").split(",") if c]
        if columns != ["*"]:
            rows = [{c: r.get(c) for c in columns} for r in rows]
        return [dict(r) for r in rows]

    async def insert(self, table: str, row: Dict[str, Any]) -> Dict[str, Any]:
        stored = {"id": str(uuid.uuid4()), "created_at": _now(), **row}
        self.tables.setdefault(table, []).append(stored)
        return dict(stored)

    async def update(self, table: str, filters: Dict[str, str], data: Dict[str, Any]) -> List[Dict[str, Any]]:
        out = []
        for row in self.tables.get(table, []):
            if all(str(row.get(k)) == str(v) for k, v in filters.items()):
                row.update(data)
                out.append(dict(row))
        return out


backend: Any = RestBackend()


def use_backend(new_backend: Any) -> Any:
    """Swap the storage backend (tests). Returns the previous one."""
    global backend
    previous, backend = backend, new_backend
    return previous


# ---------------------------------------------------------------------------
# Sites
# ---------------------------------------------------------------------------

async def create_site(user_id: str, name: str, *, website_id: Optional[str] = None, intake: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return await backend.insert(SITES, {
        "user_id": user_id, "website_id": website_id, "name": name[:120] or "Restoran", "status": "draft",
        "selected_version_id": None, "intake": intake or {}, "brief": None, "updated_at": _now(),
    })


async def get_site(site_id: str, user_id: str) -> Dict[str, Any]:
    """The site, only if it is this user's. Raises ``NotFound`` otherwise:
    another merchant's site is indistinguishable from a missing one."""
    rows = await backend.select(SITES, {"id": f"eq.{site_id}", "user_id": f"eq.{user_id}", "select": SITE_COLUMNS, "limit": "1"})
    if not rows:
        raise NotFound(site_id)
    return rows[0]


async def list_sites(user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    return await backend.select(SITES, {"user_id": f"eq.{user_id}", "select": SITE_COLUMNS, "order": "created_at.desc", "limit": str(limit)})


async def update_site(site_id: str, user_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    rows = await backend.update(SITES, {"id": site_id, "user_id": user_id}, {**data, "updated_at": _now()})
    if not rows:
        raise NotFound(site_id)
    return rows[0]


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------

async def save_version(site_id: str, user_id: str, document: SiteDocument, *, source: str = "generate", label: str = "",
                       checks: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Store ``document`` as the site's next version. The document is
    re-validated here: nothing reaches the table that the schema refuses."""
    if source not in VERSION_SOURCES:
        raise ValueError(f"unknown version source {source!r}")
    await get_site(site_id, user_id)
    document = parse_document(document.to_json())
    newest = await backend.select(VERSIONS, {"site_id": f"eq.{site_id}", "select": "version_no", "order": "version_no.desc", "limit": "1"})
    number = (int(newest[0]["version_no"]) if newest else 0) + 1
    row = await backend.insert(VERSIONS, {
        "site_id": site_id, "version_no": number, "concept_key": document.concept.key, "concept_name": document.concept.name,
        "rationale": document.concept.rationale, "source": source, "label": (label or "")[:80] or None, "document": document.to_json(),
        "schema_version": SCHEMA_VERSION, "checks": checks or {}, "created_by": user_id,
    })
    return {k: row.get(k) for k in VERSION_META.split(",")}


async def list_versions(site_id: str, user_id: str) -> List[Dict[str, Any]]:
    await get_site(site_id, user_id)
    return await backend.select(VERSIONS, {
        "site_id": f"eq.{site_id}", "select": VERSION_META, "order": "version_no.desc", "limit": str(MAX_VERSIONS_PER_SITE),
    })


async def get_version(site_id: str, version_id: str, user_id: str) -> Dict[str, Any]:
    """Version metadata plus the parsed ``document``."""
    await get_site(site_id, user_id)
    rows = await backend.select(VERSIONS, {"id": f"eq.{version_id}", "site_id": f"eq.{site_id}", "select": "*", "limit": "1"})
    if not rows:
        raise NotFound(version_id)
    row = rows[0]
    return {**{k: row.get(k) for k in VERSION_META.split(",")}, "document": parse_document(row["document"])}


async def select_version(site_id: str, version_id: str, user_id: str) -> Dict[str, Any]:
    """Make ``version_id`` the site's chosen design."""
    version = await get_version(site_id, version_id, user_id)
    site = await update_site(site_id, user_id, {"selected_version_id": version_id, "status": "selected"})
    await record_event(site_id, user_id, "version_selected", {"version_id": version_id, "version_no": version["version_no"],
                                                              "concept_key": version["concept_key"]})
    return site


# ---------------------------------------------------------------------------
# Generation runs
# ---------------------------------------------------------------------------

async def create_generation(user_id: str, site_id: str) -> Dict[str, Any]:
    return await backend.insert(GENERATIONS, {
        "user_id": user_id, "site_id": site_id, "status": "running", "stage": "queued", "stages": [], "error": None,
        "result": None, "usage": [], "updated_at": _now(),
    })


async def update_generation(generation_id: str, data: Dict[str, Any]) -> None:
    try:
        await backend.update(GENERATIONS, {"id": generation_id}, {**data, "updated_at": _now()})
    except Exception as err:                       # progress is best-effort; the run itself must go on
        logger.warning(f"sitedoc generation {generation_id} progress not saved: {err}")


async def get_generation(generation_id: str, user_id: str) -> Dict[str, Any]:
    rows = await backend.select(GENERATIONS, {"id": f"eq.{generation_id}", "user_id": f"eq.{user_id}", "select": "*", "limit": "1"})
    if not rows:
        raise NotFound(generation_id)
    return rows[0]


async def count_generations_since(user_id: str, hours: float = 24.0) -> int:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    rows = await backend.select(GENERATIONS, {"user_id": f"eq.{user_id}", "created_at": f"gte.{since}", "select": "id", "limit": "200"})
    return len(rows)


async def count_running(user_id: str, stale_minutes: float = 10.0) -> int:
    since = (datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)).isoformat()
    rows = await backend.select(GENERATIONS, {
        "user_id": f"eq.{user_id}", "status": "eq.running", "created_at": f"gte.{since}", "select": "id", "limit": "20",
    })
    return len(rows)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

async def record_event(site_id: Optional[str], user_id: str, action: str, detail: Optional[Dict[str, Any]] = None) -> None:
    """Append to the audit log. Never raises and never stores the
    merchant's text: ids, counts, model names and outcomes only."""
    try:
        await backend.insert(EVENTS, {"site_id": site_id, "user_id": user_id, "action": action[:60], "detail": detail or {}})
    except Exception as err:
        logger.warning(f"sitedoc audit event {action} not saved: {err}")
