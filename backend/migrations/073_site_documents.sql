-- Migration 073: site documents (structured restaurant sites)
--
-- The site-document pipeline (services/sitedoc/) does not store a page of
-- HTML. It stores a validated, versioned SiteDocument - theme tokens,
-- sections, copy, asset and integration references - and the application
-- renders the page from it with its own components. See
-- docs/SITE_DOCUMENTS.md.
--
--   site_documents           one restaurant site a merchant is designing
--   site_document_versions   every saved SiteDocument, numbered per site;
--                            a version is never updated, only added
--   site_generations         one generation run and the stage it is at
--   site_document_events     audit log (generation, selection, publish)
--
-- Only the backend (service role) touches these tables; RLS is on with no
-- policies so the anon/authenticated keys cannot read a merchant's sites.
-- Ownership is enforced in the service (site.user_id == caller) on every
-- read and write.
--
-- Additive only: nothing existing is altered. Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.site_documents (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id              UUID NOT NULL,
    website_id           UUID REFERENCES public.websites(id) ON DELETE SET NULL,
    name                 TEXT NOT NULL CHECK (char_length(name) <= 120),
    status               TEXT NOT NULL DEFAULT 'draft'
                         CHECK (status IN ('draft', 'selected', 'published', 'archived')),
    selected_version_id  UUID,
    intake               JSONB NOT NULL DEFAULT '{}'::jsonb,
    brief                JSONB,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_site_documents_user
    ON public.site_documents (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_site_documents_website
    ON public.site_documents (website_id) WHERE website_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS public.site_document_versions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id         UUID NOT NULL REFERENCES public.site_documents(id) ON DELETE CASCADE,
    version_no      INTEGER NOT NULL CHECK (version_no > 0),
    concept_key     TEXT,
    concept_name    TEXT,
    rationale       TEXT,
    source          TEXT NOT NULL DEFAULT 'generate'
                    CHECK (source IN ('generate', 'edit', 'restore', 'import')),
    label           TEXT CHECK (label IS NULL OR char_length(label) <= 80),
    document        JSONB NOT NULL,
    schema_version  INTEGER NOT NULL DEFAULT 1,
    checks          JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by      UUID,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (site_id, version_no)
);

CREATE INDEX IF NOT EXISTS idx_site_document_versions_site
    ON public.site_document_versions (site_id, version_no DESC);

CREATE TABLE IF NOT EXISTS public.site_generations (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID NOT NULL,
    site_id     UUID REFERENCES public.site_documents(id) ON DELETE CASCADE,
    status      TEXT NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'completed', 'failed')),
    stage       TEXT NOT NULL DEFAULT 'queued',
    stages      JSONB NOT NULL DEFAULT '[]'::jsonb,
    error       TEXT,
    result      JSONB,
    usage       JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_site_generations_user
    ON public.site_generations (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.site_document_events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id     UUID REFERENCES public.site_documents(id) ON DELETE CASCADE,
    user_id     UUID NOT NULL,
    action      TEXT NOT NULL CHECK (char_length(action) <= 60),
    detail      JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_site_document_events_site
    ON public.site_document_events (site_id, created_at DESC);

ALTER TABLE public.site_documents          ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.site_document_versions  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.site_generations        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.site_document_events    ENABLE ROW LEVEL SECURITY;

COMMENT ON TABLE public.site_documents IS
    'A restaurant site being designed as a structured SiteDocument. Service role only.';
COMMENT ON TABLE public.site_document_versions IS
    'Immutable, numbered SiteDocument versions of a site. Service role only.';
COMMENT ON TABLE public.site_generations IS
    'Concept generation runs and their current stage. Service role only.';
COMMENT ON TABLE public.site_document_events IS
    'Audit log for site documents: ids, counts and outcomes, never merchant text.';
