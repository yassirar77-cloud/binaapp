-- Signup-to-publish funnel: anonymous daily step counts.
--
-- In December 20 people signed up, 18 verified their email, 1 generated a
-- site and 0 published, and nothing recorded where the other 17 stopped.
-- This table counts how many times each step of the create flow is reached
-- per day (Asia/Kuala_Lumpur), so the admin screen can show the drop-off.
--
-- COUNTS ONLY. One row per (day, event) holding a number. There is no user
-- id, no email, no IP address, no user agent, no visitor hash and no text
-- the visitor typed — the table has no column that could hold one, and the
-- CHECK below refuses any event name that is not on the fixed list.
--
-- Written only through increment_funnel_count() by the backend (service
-- role); read only by the admin endpoint (service role). RLS is on with no
-- policies, so the anon and authenticated roles can neither read nor write.
--
-- HOW TO APPLY: run in the Supabase SQL editor. Not auto-applied. Safe to
-- run more than once. Until it is applied the app keeps working: events are
-- dropped with a log line and the admin funnel shows "no data yet".
-- Rollback: migrations/rollbacks/077_funnel_daily_counts_rollback.sql

BEGIN;

CREATE TABLE IF NOT EXISTS public.funnel_daily_counts (
    day         date        NOT NULL,
    event       text        NOT NULL CHECK (event IN (
                    'create_viewed', 'name_filled', 'story_filled',
                    'generate_clicked', 'preview_ready', 'publish_clicked',
                    'payment_started', 'payment_success')),
    count       integer     NOT NULL DEFAULT 0 CHECK (count >= 0),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (day, event)
);

ALTER TABLE public.funnel_daily_counts ENABLE ROW LEVEL SECURITY;
-- No policies: only the service role (which bypasses RLS) reads or writes it.
REVOKE ALL ON TABLE public.funnel_daily_counts FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE public.funnel_daily_counts TO service_role;

-- One atomic "add one" per event. A plain upsert through PostgREST cannot
-- express count = count + 1, and read-then-write would lose counts when two
-- visitors reach the same step at the same moment.
CREATE OR REPLACE FUNCTION public.increment_funnel_count(p_day date, p_event text)
RETURNS void
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$
    INSERT INTO public.funnel_daily_counts AS f (day, event, count)
    VALUES (p_day, p_event, 1)
    ON CONFLICT (day, event) DO UPDATE
        SET count = f.count + 1, updated_at = now();
$$;

-- Functions grant EXECUTE to PUBLIC on creation; take that away and give it
-- to the service role only.
REVOKE ALL ON FUNCTION public.increment_funnel_count(date, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.increment_funnel_count(date, text) TO service_role;

COMMIT;
