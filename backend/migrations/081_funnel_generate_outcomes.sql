-- Funnel: count why "Generate" did not start a build.
--
-- On 28 December somebody filled in the create form, pressed Generate and
-- never got a build. Nothing recorded which check stopped them. The create
-- page now reports the outcome of a press: the build started, or the name of
-- the check that stopped it.
--
-- Still COUNTS ONLY: one number per (day, name), same table, same columns,
-- same row level security as 079. This only widens the fixed list of names.
--
-- HOW TO APPLY: run in the Supabase SQL editor, after 079. Not auto-applied.
-- Safe to run more than once. Until it is applied the new names are refused
-- by the old CHECK and dropped with a log line; the eight steps keep counting.
-- Rollback: migrations/rollbacks/081_funnel_generate_outcomes_rollback.sql

BEGIN;

ALTER TABLE public.funnel_daily_counts
    DROP CONSTRAINT IF EXISTS funnel_daily_counts_event_check;
ALTER TABLE public.funnel_daily_counts
    ADD CONSTRAINT funnel_daily_counts_event_check CHECK (event IN (
        'create_viewed', 'name_filled', 'story_filled', 'generate_clicked',
        'preview_ready', 'publish_clicked', 'payment_started', 'payment_success',
        'generate_started', 'stop_name', 'stop_story', 'stop_whatsapp_missing',
        'stop_whatsapp_invalid', 'stop_menu', 'stop_signed_out', 'stop_account_loading',
        'stop_no_plan', 'stop_site_limit', 'stop_build_cap', 'stop_location',
        'stop_questions', 'stop_error'
    ));

COMMIT;
