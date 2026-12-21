-- 7-day publish trial for Free-plan users.
--
-- The Free plan is preview-only. An admin can grant a Free user a trial that
-- lets them publish one site to *.binaapp.my. The 7 days start at their first
-- publish (started_at / ends_at are set then), so a user who comes back late
-- still gets the full week. An unused grant lapses at offer_expires_at.
-- When ends_at passes, the serve-time plan gate shows the upgrade page again.
--
-- Read and written only by the backend (service role). Safe to run more than once.

CREATE TABLE IF NOT EXISTS public.publish_trials (
    user_id           uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    trial_days        integer     NOT NULL DEFAULT 7 CHECK (trial_days BETWEEN 1 AND 30),
    granted_at        timestamptz NOT NULL DEFAULT now(),
    granted_by        uuid,
    offer_expires_at  timestamptz NOT NULL DEFAULT (now() + interval '30 days'),
    started_at        timestamptz,
    ends_at           timestamptz,
    emailed_at        timestamptz,
    email_error       text
);

ALTER TABLE public.publish_trials ENABLE ROW LEVEL SECURITY;
-- No policies: only the service role (which bypasses RLS) reads or writes it.
