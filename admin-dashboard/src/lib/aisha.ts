/**
 * Aisha Voice Order subscribers (binaapp.my/aisha), shaped for the Aisha tab.
 *
 * The rows come from aisha_subscriptions and aisha_payments. The owner's
 * setup token is the secret in their e-mailed link: it is never selected.
 */
import { mytDay } from './myt'

export const AISHA_SUB_FIELDS =
  'id, status, restaurant_name, table_count, owner_name, email, phone, plan, shop_code, paid_until, menu_items, created_at'
export const AISHA_PAYMENT_FIELDS = 'subscription_id, plan, amount_rm, paid_at'

export type AishaSubRow = {
  id: string
  status: string
  restaurant_name: string
  table_count: number
  owner_name: string
  email: string
  phone: string
  plan: string
  shop_code: string | null
  paid_until: string | null
  menu_items: { name?: string; price?: number }[] | null
  created_at: string
}

export type AishaPaymentRow = {
  subscription_id: string
  plan: string
  amount_rm: number | string
  paid_at: string | null
}

export type AishaCustomer = Omit<AishaSubRow, 'menu_items'> & {
  expired: boolean
  menu_items: { name: string; price: number | null }[]
  payments: { plan: string; amount_rm: number; paid_at: string | null }[]
  paid_total_rm: number
  /** Started with the free first month and has not paid anything yet. */
  trial: boolean
}

export type AishaSummary = {
  total: number
  /** Customers who have paid money. */
  paid: number
  /** Customers on the free first month who have not paid yet. */
  trial: number
  live: number
  awaiting_menu: number
  expired: number
  not_paid: number
  revenue_rm: number
}

const round2 = (n: number) => Math.round(n * 100) / 100

/** `payments` are the paid bills only. `now` decides what has lapsed (Malaysia day). */
export function summarizeAisha(
  subs: AishaSubRow[],
  payments: AishaPaymentRow[],
  now: Date = new Date(),
): { summary: AishaSummary; customers: AishaCustomer[] } {
  const today = mytDay(now)
  const bySub = new Map<string, AishaPaymentRow[]>()
  for (const p of payments) bySub.set(p.subscription_id, [...(bySub.get(p.subscription_id) ?? []), p])

  const summary: AishaSummary = { total: 0, paid: 0, trial: 0, live: 0, awaiting_menu: 0, expired: 0, not_paid: 0, revenue_rm: 0 }
  const customers = subs.map(sub => {
    const paid = (bySub.get(sub.id) ?? [])
      .map(p => ({ plan: p.plan, amount_rm: Number(p.amount_rm) || 0, paid_at: p.paid_at }))
      .sort((a, b) => (b.paid_at ?? '').localeCompare(a.paid_at ?? ''))
    const total = round2(paid.reduce((sum, p) => sum + p.amount_rm, 0))
    const expired = paid.length > 0 && !!sub.paid_until && sub.paid_until < today
    const { menu_items, ...rest } = sub

    summary.total += 1
    summary.revenue_rm = round2(summary.revenue_rm + total)
    if (paid.length === 0) summary.not_paid += 1
    else {
      if (total > 0) summary.paid += 1
      else summary.trial += 1
      if (expired) summary.expired += 1
      else if (sub.status === 'live') summary.live += 1
      else if (sub.status === 'awaiting_menu' || sub.status === 'paid') summary.awaiting_menu += 1
    }
    return {
      ...rest,
      expired,
      menu_items: (menu_items ?? []).map(i => ({
        name: String(i?.name ?? ''),
        price: typeof i?.price === 'number' ? i.price : null,
      })),
      payments: paid,
      paid_total_rm: total,
      trial: paid.length > 0 && total === 0,
    }
  })
  return { summary, customers }
}
