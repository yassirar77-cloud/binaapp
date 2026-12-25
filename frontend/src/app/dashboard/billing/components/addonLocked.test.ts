/**
 * Delivery add-ons on the billing page.
 *
 * Found by the owner on 25 Dec 2026: an RM5 account could still press
 * "Beli" on "Zon Penghantaran Tambahan" and reach the payment page, after
 * delivery had become a Bisnes (RM49) feature.
 */
import { describe, expect, it } from 'vitest'
import { addonLocked } from './AddonsGrid'

const zone = { type: 'zone', name: 'Zon', description: '', price: 2, requires_plan: 'pro' }
const rider = { type: 'rider', name: 'Rider', description: '', price: 3, requires_plan: 'pro' }
const website = { type: 'website', name: 'Laman', description: '', price: 5 }

describe('delivery add-ons are locked below the Bisnes plan', () => {
  it.each(['starter', 'free', '', null, undefined])('plan %s cannot buy a zone or a rider', (plan) => {
    expect(addonLocked(zone, plan)).toBe(true)
    expect(addonLocked(rider, plan)).toBe(true)
  })

  it.each(['pro', 'PRO', 'basic'])('plan %s can', (plan) => {
    expect(addonLocked(zone, plan)).toBe(false)
    expect(addonLocked(rider, plan)).toBe(false)
  })

  it('other add-ons are never locked by this rule', () => {
    expect(addonLocked(website, 'starter')).toBe(false)
    expect(addonLocked(website, null)).toBe(false)
  })
})
