-- Rollback for 081_funnel_generate_outcomes.sql.
-- Deletes the counted Generate outcomes (the old CHECK does not allow them)
-- and restores the eight-step list of 079. The eight steps are untouched.
BEGIN;
DELETE FROM public.funnel_daily_counts WHERE event NOT IN (
        'create_viewed', 'name_filled', 'story_filled', 'generate_clicked',
        'preview_ready', 'publish_clicked', 'payment_started', 'payment_success'
);
ALTER TABLE public.funnel_daily_counts
    DROP CONSTRAINT IF EXISTS funnel_daily_counts_event_check;
ALTER TABLE public.funnel_daily_counts
    ADD CONSTRAINT funnel_daily_counts_event_check CHECK (event IN (
        'create_viewed', 'name_filled', 'story_filled', 'generate_clicked',
        'preview_ready', 'publish_clicked', 'payment_started', 'payment_success'
    ));
COMMIT;
