# Site documents

A restaurant site as structured, validated data instead of a page of
generated HTML. This is the pipeline behind `/create/konsep`: one
description in Bahasa Malaysia or Manglish goes in, three design concepts
come out, the merchant picks one, and it is saved as a version.

Status: **Milestone 1** (end-to-end foundation). It runs beside the
existing generator and does not replace it. Nothing here publishes,
charges, or touches orders, payments, subscriptions or delivery.

## Pipeline

```
description (+ optional form fields, uploads)
  └─ intake            facts only: name, menu + prices, WhatsApp, address, hours   app
  └─ creative brief    positioning, voice, lead dishes; grounded or dropped        model
  └─ 3 concept plans   sections, approved variants, copy, 3 brand colours          model, in parallel
  └─ build + repair    plan → valid SiteDocument; anything unusable is left out    app
  └─ checks            deterministic (links, prices, numbers) + real browser        app
  └─ versions          each concept saved; the merchant selects one                 app
```

The model **may** choose sections and their order, pick approved
variants, write copy, and tune three brand colours. It **cannot** write
HTML, CSS or script, name a component that is not in the registry, change
a price, a phone number, an address or opening hours, or add a dish, a
review or a claim the merchant did not make. If every model call fails,
the result is still three complete concepts written from the merchant's
own sentences.

## Code map (`backend/app/services/sitedoc/`)

| File | What it owns |
| --- | --- |
| `schema.py` | The versioned `SiteDocument` (Pydantic v2, `extra="forbid"` everywhere): theme tokens, pages, sections (stable id, approved type, approved variant, validated props, tone), SEO, assets, integrations, publish state. JSON is camelCase so a TypeScript editor can read it. |
| `tokens.py` | Approved font library, colour maths, `resolve(theme)` → CSS custom properties with contrast repaired to WCAG AA. |
| `worlds.py` | Design worlds and directions. World 1 "Modern Mamak / Nasi Kandar": `papan_tanda` (expressive), `meja_marmar` (editorial), `kaunter` (conversion-first). |
| `render.py`, `css.py` | The controlled renderer: `SiteDocument` → one static HTML page. Every string is escaped; WhatsApp links are built by the app; sections with no merchant facts render nothing. |
| `content.py` | Intake → facts. Reads a menu, phone, address and hours out of free text; a model-suggested dish is kept only if the text names it with that price. |
| `brief.py` | The creative brief and its grounding checks. |
| `compose.py` | `build_document`: lays an untrusted plan over a direction, repairs it, guards the copy. |
| `ai.py` | Provider-neutral model access (OpenAI-compatible HTTP, mock). Timeouts, bounded retries, usage logging without content. |
| `generate.py` | The pipeline and its real stage names. |
| `checks.py` | Deterministic checks on a document and its HTML. |
| `preview.py` | Chromium screenshots at 390 / 768 / 1440 and measured checks (overflow, broken images, tap targets, console errors). |
| `store.py` | Sites, immutable versions, generation runs, audit events. Ownership is filtered in every query. |
| `service.py` | A generation run's side effects; plan caps; asset-host allowlist. |

API: `backend/app/api/v1/endpoints/site_documents.py`, mounted at
`/api/v1/site-documents`. Frontend: `frontend/src/app/create/konsep/page.tsx`
and `frontend/src/lib/siteDocuments.ts`.

## API

All routes need a signed-in merchant. Another merchant's site, version or
generation answers 404.

| Method | Path | |
| --- | --- | --- |
| POST | `/api/v1/site-documents/generate` | Start three concepts. Body: `description` (required) and optional `business_name`, `whatsapp_number`, `location_address`, `opening_hours`, `menu_items`, `uploaded_images`, ... Returns `site_id`, `generation_id`, `stages`. |
| GET | `/api/v1/site-documents/generations/{id}` | Stage reached so far, then the three concepts (name, rationale, checks, version id). |
| GET | `/api/v1/site-documents` | My sites. |
| GET | `/api/v1/site-documents/{site_id}` | Site and its versions (metadata). |
| GET | `/api/v1/site-documents/{site_id}/versions/{vid}` | The `SiteDocument` JSON. |
| GET | `/api/v1/site-documents/{site_id}/versions/{vid}/preview` | The rendered page (`{"html": ...}`, or the page itself with `?html=1`). |
| POST | `/api/v1/site-documents/{site_id}/select` | Choose a version. No re-generation. |

Limits on `generate`: the shared generation rate limits
(`GENERATE_RATE_USER_PER_10MIN`, `GENERATE_RATE_USER_PER_DAY`,
`GENERATE_RATE_IP_PER_HOUR`), one run at a time per merchant, and a daily
cap per plan (`SITEDOC_DAILY_GENERATIONS`).

## Configuration

Server-side only. None of these is ever sent to the browser, logged, or
put in an error message.

| Variable | Default | |
| --- | --- | --- |
| `AI_TEXT_PROVIDER` | `zai` | `zai`, `openai` (any OpenAI-compatible endpoint) or `mock` (no network). |
| `AI_TEXT_API_KEY` | `ZAI_API_KEY` | |
| `AI_TEXT_BASE_URL` | `ZAI_API_URL` | Base URL up to, not including, `/chat/completions`. |
| `AI_TEXT_MODEL` | `ZAI_MODEL` | |
| `AI_REVIEW_PROVIDER` / `_API_KEY` / `_BASE_URL` / `_MODEL` | the text role | For the screenshot critique (Milestone 3). Read today, not yet called. |
| `AI_TEXT_TIMEOUT_SECONDS` | `90` | Per call. |
| `AI_TEXT_MAX_ATTEMPTS` | `2` | Bounded, 1 to 4. |
| `SITE_DOCUMENTS_ENABLED` | `true` | `false` makes every route answer 404. |
| `SITEDOC_DAILY_GENERATIONS` | `starter=5,basic=15,pro=30,default=5` | Concept generations per merchant per 24 hours, by plan. |
| `SITEDOC_PREVIEW_CHECKS` | `true` | Measure each concept in Chromium during a run. Skipped automatically when the container has no memory for a browser. |
| `SITEDOC_ASSET_HOSTS` | (none) | Extra hosts images may be served from, besides Cloudinary and the project's Supabase storage. |

With no extra configuration the pipeline uses the Z.ai account the app
already has.

## Database

`backend/migrations/073_site_documents.sql` adds four tables
(`site_documents`, `site_document_versions`, `site_generations`,
`site_document_events`). It is additive and idempotent, RLS is on with no
policies (service role only), and it must be applied by hand like the
other migrations before the API is used. Until then the API answers 503
`site_documents_unavailable`; nothing else is affected.

## Running it

```bash
# backend tests for this feature (no network, no paid calls)
cd backend
PLAYWRIGHT_CHROMIUM_EXECUTABLE=/path/to/chromium \
  python -m pytest tests/test_sitedoc_core.py tests/test_sitedoc_api.py tests/test_sitedoc_preview.py

# render the three directions for the golden mamak fixture
python scripts/sitedoc_render.py --shots --out ./sitedoc-preview
# the same, from a free-text description, with the configured model
python scripts/sitedoc_render.py --describe "Restoran ... nasi lemak RM4.50 ..." --live

# frontend
cd ../frontend && npx vitest run src/lib/siteDocuments.test.ts
```

Screenshots of the three directions are in `docs/site-documents/`.

## What is deliberately not here yet

- **Publishing.** A selected version is saved, not live. Milestone 2
  routes a rendered document through the existing `/api/publish` path so
  quota, menu persistence, the order widget and SEO keep working as they
  do today.
- **Editing.** The schema, stable section ids and `data-sd-section`
  attributes are in place; the edit operations and the editor UI are
  Milestone 2.
- **Generated images, screenshot critique, design lab, more worlds.**
  Milestones 3 and 4. Screenshots are measured during a run but not
  stored.
