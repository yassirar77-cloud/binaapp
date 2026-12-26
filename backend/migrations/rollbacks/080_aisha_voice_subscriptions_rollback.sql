-- Rollback of migration 080 (Aisha Voice Order subscriptions).
-- Removes the subscribers and their payment records: export them first if any exist.
DROP TABLE IF EXISTS public.aisha_payments;
DROP TABLE IF EXISTS public.aisha_subscriptions;
