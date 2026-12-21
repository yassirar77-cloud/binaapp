-- Day-5 reminder for the 7-day publish trial (see 075_publish_trials.sql).
-- Set when the "your trial ends in 2 days" email is sent, so it goes once.
-- Safe to run more than once.

ALTER TABLE public.publish_trials
    ADD COLUMN IF NOT EXISTS reminder_sent_at timestamptz;
