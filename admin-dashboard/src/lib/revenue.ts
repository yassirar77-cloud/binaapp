/**
 * What counts as money received, in the two tables the admin pages read.
 *
 * These live in one place because the queries used to spell them by hand
 * and got them wrong: they asked `addon_purchases` for an `amount` column
 * and a `paid` status it does not have (every request failed with a 400),
 * and asked `payments` for `paid` when the backend writes `successful`.
 * Either way the dashboard showed RM 0.
 */

/** `payments.status` once the money is in. The backend writes 'successful';
 *  'paid' is kept for rows written by older code. */
export const PAID_PAYMENT_STATUSES = ['successful', 'paid']

/** `addon_purchases` rows are only created after a successful payment.
 *  The status then tracks the credit (in use, used up, lapsed) — every one
 *  of these was paid for. Only 'cancelled' is not revenue. */
export const PAID_ADDON_STATUSES = ['active', 'depleted', 'expired']

/** The price column of `addon_purchases` (it has no `amount`). */
export const ADDON_AMOUNT_COLUMN = 'total_price'

type Money = number | string | null | undefined

const toNumber = (value: Money) => Number(value) || 0

export function sumPayments(rows: { amount?: Money }[] | null | undefined): number {
  return (rows ?? []).reduce((total, row) => total + toNumber(row.amount), 0)
}

export function sumAddons(rows: { total_price?: Money }[] | null | undefined): number {
  return (rows ?? []).reduce((total, row) => total + toNumber(row.total_price), 0)
}

export function isPaidPayment(status: string | null | undefined): boolean {
  return PAID_PAYMENT_STATUSES.includes(status ?? '')
}

/** The status the Revenue page's badge understands ('success' | 'pending' |
 *  'failed'); anything else is shown as written. */
export function paymentDisplayStatus(status: string | null | undefined): string {
  return isPaidPayment(status) ? 'success' : (status ?? '')
}

export function addonDisplayStatus(status: string | null | undefined): string {
  return PAID_ADDON_STATUSES.includes(status ?? '') ? 'success' : (status ?? '')
}
