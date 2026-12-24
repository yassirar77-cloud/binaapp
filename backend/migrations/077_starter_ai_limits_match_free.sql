-- ==========================================================================
-- BINAAPP MIGRATION 077: Starter (RM5) gets at least Free's AI allowance
-- ==========================================================================
-- PROBLEM: subscription_plans says Free = 3 AI heroes + 10 AI images a
--          month (migration 025) but paid Starter = 1 + 5 (migration 005).
--          A merchant who pays RM5 is shown a smaller allowance than one
--          who pays nothing.
--
-- FIX:     Raise Starter's ai_hero_limit and ai_images_limit to Free's
--          values when they are lower. NULL means unlimited and is kept.
--
-- SCOPE:   Only the 'starter' row, only these two columns, only upward.
--          No other plan, price, feature flag or subscription is touched.
--
-- IDEMPOTENT: a second run changes nothing (the WHERE no longer matches).
--
-- NOTE:    The limits the backend ENFORCES come from TIER_LIMITS in
--          app/services/subscription_service.py (changed in the same pull
--          request). This table is what GET /api/v1/subscription/plans
--          returns, so it is what the billing page shows. Keep the two
--          the same.
-- ==========================================================================

BEGIN;

UPDATE public.subscription_plans AS s
SET ai_hero_limit = CASE
        WHEN s.ai_hero_limit IS NULL OR f.ai_hero_limit IS NULL THEN NULL
        ELSE GREATEST(s.ai_hero_limit, f.ai_hero_limit)
    END,
    ai_images_limit = CASE
        WHEN s.ai_images_limit IS NULL OR f.ai_images_limit IS NULL THEN NULL
        ELSE GREATEST(s.ai_images_limit, f.ai_images_limit)
    END,
    updated_at = NOW()
FROM public.subscription_plans AS f
WHERE s.plan_name = 'starter'
  AND f.plan_name = 'free'
  AND (
        (s.ai_hero_limit IS NOT NULL AND (f.ai_hero_limit IS NULL OR s.ai_hero_limit < f.ai_hero_limit))
     OR (s.ai_images_limit IS NOT NULL AND (f.ai_images_limit IS NULL OR s.ai_images_limit < f.ai_images_limit))
  );

COMMIT;

-- ==========================================================================
-- VERIFY (read-only). Expect starter >= free on both columns:
--   free    | 3 | 10
--   starter | 3 | 10
-- ==========================================================================
-- SELECT plan_name, ai_hero_limit, ai_images_limit
-- FROM public.subscription_plans
-- WHERE plan_name IN ('free', 'starter')
-- ORDER BY price;

-- ==========================================================================
-- DOWN MIGRATION (manual, copy-paste to revert to the values before 077)
-- ==========================================================================
-- UPDATE public.subscription_plans
-- SET ai_hero_limit = 1, ai_images_limit = 5, updated_at = NOW()
-- WHERE plan_name = 'starter';
