-- ==========================================================================
-- BINAAPP MIGRATION 078: websites.noindex — hide a site from search engines
-- ==========================================================================
-- PURPOSE: Junk test sites ("Vbbbb", "gggggg", ...) are published on
--          <name>.binaapp.my and can be indexed by Google next to real
--          merchants. This flag hides a site from search engines WITHOUT
--          deleting, unpublishing or changing it.
--
-- WHEN noindex IS TRUE the subdomain middleware (app/middleware/
-- subdomain.py):
--   * adds <meta name="robots" content="noindex,nofollow"> to the page
--   * sends the header  X-Robots-Tag: noindex, nofollow
--   * serves an empty sitemap.xml and a robots.txt without a Sitemap line
--     (crawling stays allowed: a crawler must fetch the page to see
--     "noindex")
-- The stored HTML and everything a visitor sees stay exactly the same.
--
-- NULL or FALSE = indexable, as today. No default and no backfill, so no
-- existing row changes and the table is not rewritten.
--
-- The middleware works with or without this column (it retries the lookup
-- without it), so code and migration can go out in either order.
--
-- IDEMPOTENT: safe to run more than once.
-- ==========================================================================

ALTER TABLE public.websites
    ADD COLUMN IF NOT EXISTS noindex boolean;

COMMENT ON COLUMN public.websites.noindex IS
    'TRUE hides the published site from search engines (robots meta + X-Robots-Tag). NULL/FALSE = indexable.';

-- ==========================================================================
-- VERIFY (read-only): one row, data_type boolean, is_nullable YES
-- ==========================================================================
-- SELECT column_name, data_type, is_nullable, column_default
-- FROM information_schema.columns
-- WHERE table_schema = 'public' AND table_name = 'websites' AND column_name = 'noindex';

-- ==========================================================================
-- DOWN MIGRATION (manual). Every site becomes indexable again.
-- ==========================================================================
-- ALTER TABLE public.websites DROP COLUMN IF EXISTS noindex;
