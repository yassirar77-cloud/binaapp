-- Row-level security: remove policies that applied to every caller.
--
-- These tables are written and read by the backend, which connects with the
-- service role and is not subject to row-level security. The policies removed
-- here had no condition and applied to all roles, so they also applied to
-- callers that are not the backend. The per-owner policies on the same tables
-- ("Users view own ...", "Owners update own ...") are kept as they are.
--
-- Safe to run more than once.

DROP POLICY IF EXISTS "System insert chat responses" ON public.ai_chat_responses;
DROP POLICY IF EXISTS "System manage chat settings" ON public.ai_chat_settings;
DROP POLICY IF EXISTS "System insert audit logs" ON public.ai_decisions_log;
DROP POLICY IF EXISTS "Allow all on ai_escalations" ON public.ai_escalations;
DROP POLICY IF EXISTS "System insert monitor events" ON public.ai_monitor_events;
DROP POLICY IF EXISTS "System update monitor events" ON public.ai_monitor_events;
DROP POLICY IF EXISTS "System update support chats" ON public.ai_support_chats;
DROP POLICY IF EXISTS "System insert support messages" ON public.ai_support_messages;
DROP POLICY IF EXISTS "Public can insert messages" ON public.chat_messages;
DROP POLICY IF EXISTS "Public can update messages" ON public.chat_messages;
DROP POLICY IF EXISTS "Public can view messages" ON public.chat_messages;
DROP POLICY IF EXISTS "Service role full access messages" ON public.chat_messages;
DROP POLICY IF EXISTS "System insert transactions" ON public.credit_transactions;
DROP POLICY IF EXISTS "Anyone can create orders" ON public.delivery_orders;
DROP POLICY IF EXISTS "Insert dispute messages" ON public.dispute_messages;
DROP POLICY IF EXISTS "Read dispute messages" ON public.dispute_messages;
DROP POLICY IF EXISTS "Update dispute messages" ON public.dispute_messages;
DROP POLICY IF EXISTS "Allow all on email_messages" ON public.email_messages;
DROP POLICY IF EXISTS "Allow all on email_threads" ON public.email_threads;
DROP POLICY IF EXISTS "Create notifications" ON public.notifications;
DROP POLICY IF EXISTS "Update notifications" ON public.notifications;
DROP POLICY IF EXISTS "View notifications" ON public.notifications;
DROP POLICY IF EXISTS "System manage verifications" ON public.order_verifications;
DROP POLICY IF EXISTS "System manage referral codes" ON public.referral_codes;
DROP POLICY IF EXISTS "System insert referral history" ON public.referral_history;
DROP POLICY IF EXISTS "System manage penalties" ON public.restaurant_penalties;
DROP POLICY IF EXISTS "System insert breaches" ON public.sla_breaches;
DROP POLICY IF EXISTS "Service role can manage all email logs" ON public.subscription_email_logs;
DROP POLICY IF EXISTS "System manage trust scores" ON public.user_trust_scores;
DROP POLICY IF EXISTS "System insert webhook logs" ON public.webhook_logs;
DROP POLICY IF EXISTS "Allow customer creation" ON public.website_customers;
DROP POLICY IF EXISTS "Allow customer viewing" ON public.website_customers;
DROP POLICY IF EXISTS "System insert fixes" ON public.website_fixes;
DROP POLICY IF EXISTS "System insert scans" ON public.website_health_scans;
DROP POLICY IF EXISTS "System update scans" ON public.website_health_scans;
DROP POLICY IF EXISTS "Anyone can check website lock status" ON public.website_lock_status;
DROP POLICY IF EXISTS "Service role can manage all website lock status" ON public.website_lock_status;
DROP POLICY IF EXISTS "System manage rebuilds" ON public.website_rebuilds;
