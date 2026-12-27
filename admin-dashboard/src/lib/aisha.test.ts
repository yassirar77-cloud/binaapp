import { describe, expect, it } from 'vitest'
import { AISHA_SUB_FIELDS, summarizeAisha, type AishaPaymentRow, type AishaSubRow } from './aisha'

const sub = (over: Partial<AishaSubRow>): AishaSubRow => ({
  id: 's1', status: 'live', restaurant_name: 'Warung Mak Teh', table_count: 12, owner_name: 'Puan Teh',
  email: 'teh@example.com', phone: '0123456789', plan: 'monthly', shop_code: 'abc123', paid_until: '2027-01-26',
  menu_items: [{ name: 'Nasi Lemak', price: 5.5 }], created_at: '2026-12-26T02:00:00Z', ...over,
})
const pay = (over: Partial<AishaPaymentRow>): AishaPaymentRow => ({
  subscription_id: 's1', plan: 'monthly', amount_rm: '99.00', paid_at: '2026-12-26T02:05:00Z', ...over,
})
const NOW = new Date('2026-12-27T04:00:00Z')

describe('summarizeAisha', () => {
  it('never asks the database for the setup token', () => {
    expect(AISHA_SUB_FIELDS).not.toMatch(/token/)
  })

  it('adds up what each customer paid, newest payment first', () => {
    const { summary, customers } = summarizeAisha(
      [sub({})],
      [pay({}), pay({ plan: 'yearly', amount_rm: 990, paid_at: '2027-01-20T01:00:00Z' })],
      NOW,
    )
    expect(customers[0].paid_total_rm).toBe(1089)
    expect(customers[0].payments.map(p => p.amount_rm)).toEqual([990, 99])
    expect(customers[0].menu_items).toEqual([{ name: 'Nasi Lemak', price: 5.5 }])
    expect(summary).toEqual({ total: 1, paid: 1, trial: 0, live: 1, awaiting_menu: 0, expired: 0, not_paid: 0, revenue_rm: 1089 })
    expect(customers[0].trial).toBe(false)
  })

  it('counts someone who filled the form and never paid as not paid', () => {
    const { summary, customers } = summarizeAisha(
      [sub({ id: 's2', status: 'awaiting_payment', paid_until: null, shop_code: null, menu_items: null })], [], NOW)
    expect(summary).toMatchObject({ total: 1, paid: 0, not_paid: 1, revenue_rm: 0 })
    expect(customers[0]).toMatchObject({ payments: [], paid_total_rm: 0, expired: false, menu_items: [] })
  })

  it('counts a free first month as a trial, not as money or a paying customer', () => {
    const { summary, customers } = summarizeAisha([sub({})], [pay({ amount_rm: '0.00' })], NOW)
    expect(customers[0]).toMatchObject({ trial: true, paid_total_rm: 0 })
    expect(summary).toMatchObject({ paid: 0, trial: 1, live: 1, not_paid: 0, revenue_rm: 0 })
    const later = summarizeAisha([sub({})], [pay({ amount_rm: 0 }), pay({ amount_rm: 99, paid_at: '2027-01-25T01:00:00Z' })], NOW)
    expect(later.customers[0].trial).toBe(false)
    expect(later.summary).toMatchObject({ paid: 1, trial: 0, revenue_rm: 99 })
  })

  it('counts a paid customer who has not sent the menu as waiting for menu', () => {
    const { summary } = summarizeAisha([sub({ status: 'awaiting_menu', menu_items: null })], [pay({})], NOW)
    expect(summary).toMatchObject({ paid: 1, live: 0, awaiting_menu: 1 })
  })

  it('marks a subscription whose paid-until day has passed in Malaysia', () => {
    const lapsed = sub({ paid_until: '2026-12-27' })
    // 27 Dec 15:59 UTC is still 27 Dec in Malaysia; 16:00 UTC is 28 Dec there.
    expect(summarizeAisha([lapsed], [pay({})], new Date('2026-12-27T15:59:00Z')).customers[0].expired).toBe(false)
    const after = summarizeAisha([lapsed], [pay({})], new Date('2026-12-27T16:00:00Z'))
    expect(after.customers[0].expired).toBe(true)
    expect(after.summary).toMatchObject({ paid: 1, live: 0, expired: 1 })
  })
})
