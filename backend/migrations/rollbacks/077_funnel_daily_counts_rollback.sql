-- Rollback for 077_funnel_daily_counts.sql.
-- Removes the funnel counters. The app keeps working without them (events
-- are dropped with a log line; the admin funnel shows "no data yet").
BEGIN;
DROP FUNCTION IF EXISTS public.increment_funnel_count(date, text);
DROP TABLE IF EXISTS public.funnel_daily_counts;
COMMIT;
