-- Migration 080: Aisha Voice Order subscriptions
--
-- Aisha is the voice waiter of the Khulafa voice-order app: a diner scans the
-- table QR, orders by voice, and the order rings on the restaurant's cashier
-- app. Any restaurant can subscribe from binaapp.my/aisha without a BinaApp
-- account: it pays by ToyyibPay (monthly or yearly) and manages its
-- subscription with a secret link sent by e-mail.
--
-- Flow (aisha_subscriptions.status):
--   awaiting_payment -> paid -> awaiting_menu -> live
--   "paid"          the money arrived, the shop is being made in the voice app
--   "awaiting_menu" the shop exists (shop_code), the owner still has to send
--                   the menu from the setup page
--   "live"          the menu is in; diners can order
-- A renewal is one more aisha_payments row for the same subscription; every
-- paid row moves paid_until forward by its plan's period.
--
-- Only the backend (service role) touches these tables; RLS is on with no
-- policies, so the anon/authenticated keys cannot read owner e-mails, phones
-- or setup tokens.

CREATE TABLE IF NOT EXISTS public.aisha_subscriptions (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    status             TEXT NOT NULL DEFAULT 'awaiting_payment'
                       CHECK (status IN ('awaiting_payment', 'paid', 'awaiting_menu', 'live', 'cancelled')),
    restaurant_name    TEXT NOT NULL,
    table_count        INTEGER NOT NULL CHECK (table_count BETWEEN 1 AND 90),
    owner_name         TEXT NOT NULL,
    email              TEXT NOT NULL,
    phone              TEXT NOT NULL,
    plan               TEXT NOT NULL CHECK (plan IN ('monthly', 'yearly')),
    -- The secret in the owner's setup link (binaapp.my/aisha/setup/<token>).
    setup_token        TEXT NOT NULL UNIQUE,
    -- The restaurant's code in the voice app, once it has been made there.
    shop_code          TEXT,
    paid_until         DATE,
    menu_items         JSONB,
    -- The paid_until a renewal reminder was last sent for (one per stage).
    reminded_early_for DATE,
    reminded_due_for   DATE,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS aisha_subscriptions_status_idx ON public.aisha_subscriptions (status);
CREATE INDEX IF NOT EXISTS aisha_subscriptions_paid_until_idx ON public.aisha_subscriptions (paid_until);

CREATE TABLE IF NOT EXISTS public.aisha_payments (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    subscription_id          UUID NOT NULL REFERENCES public.aisha_subscriptions (id) ON DELETE CASCADE,
    status                   TEXT NOT NULL DEFAULT 'awaiting_payment'
                             CHECK (status IN ('awaiting_payment', 'paid')),
    plan                     TEXT NOT NULL CHECK (plan IN ('monthly', 'yearly')),
    amount_rm                NUMERIC(8, 2) NOT NULL,
    bill_code                TEXT UNIQUE,
    paid_at                  TIMESTAMPTZ,
    toyyibpay_transaction_id TEXT,
    last_checked_at          TIMESTAMPTZ,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS aisha_payments_subscription_idx ON public.aisha_payments (subscription_id, created_at DESC);

ALTER TABLE public.aisha_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.aisha_payments ENABLE ROW LEVEL SECURITY;

COMMENT ON TABLE public.aisha_subscriptions IS
    'Aisha Voice Order subscribers (binaapp.my/aisha). Backend-only; see migration 080.';
COMMENT ON TABLE public.aisha_payments IS
    'ToyyibPay bills of Aisha Voice Order subscriptions (first payment and renewals). Backend-only.';
