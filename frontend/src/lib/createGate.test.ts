import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { subscriptionGate, websiteLimitGate } from './createGate'

describe('subscriptionGate', () => {
  it('yes for an active subscription that has not expired', () => {
    expect(subscriptionGate(true, { status: 'active', is_expired: false, tier: 'free' })).toBe('yes')
    expect(subscriptionGate(true, { status: 'active' })).toBe('yes')
  })

  it('no only when the server answered and the answer is no', () => {
    expect(subscriptionGate(true, { status: 'expired', is_expired: true })).toBe('no')
    expect(subscriptionGate(true, { status: 'active', is_expired: true })).toBe('no')
    expect(subscriptionGate(true, { status: 'cancelled' })).toBe('no')
  })

  it('unknown when the check itself failed — a cold backend is not "please subscribe"', () => {
    expect(subscriptionGate(false, { detail: 'Internal Server Error' })).toBe('unknown')
    expect(subscriptionGate(false, null)).toBe('unknown')
    expect(subscriptionGate(false, { status: 'active' })).toBe('unknown')
    expect(subscriptionGate(true, null)).toBe('unknown')
    expect(subscriptionGate(true, 'ok')).toBe('unknown')
    expect(subscriptionGate(true, {})).toBe('unknown')
  })
})

describe('websiteLimitGate', () => {
  it('yes when the server allows it', () => {
    expect(websiteLimitGate(true, { allowed: true, current_usage: 0, limit: 1 })).toBe('yes')
  })

  it('no when the server says the limit is reached, whatever the status code', () => {
    expect(websiteLimitGate(true, { allowed: false, current_usage: 1, limit: 1 })).toBe('no')
    expect(websiteLimitGate(false, { allowed: false, requires_renewal: true })).toBe('no')
  })

  it('unknown when the check failed — never a "limit reached 0/0" window', () => {
    expect(websiteLimitGate(false, { detail: 'Gagal menyemak had' })).toBe('unknown')
    expect(websiteLimitGate(false, null)).toBe('unknown')
    expect(websiteLimitGate(true, {})).toBe('unknown')
    expect(websiteLimitGate(true, undefined)).toBe('unknown')
  })
})

describe('/create uses the gates', () => {
  const src = readFileSync(resolve(__dirname, '../app/create/page.tsx'), 'utf-8')

  it('a failed subscription check leaves the answer open instead of asking for payment', () => {
    const fn = src.slice(src.indexOf('async function checkSubscriptionStatus'), src.indexOf('async function checkUser'))
    expect(fn).toMatch(/const gate = subscriptionGate\(response\.ok, data\)/)
    expect(fn).toMatch(/setHasActiveSubscription\(gate === 'unknown' \? null : gate === 'yes'\)/)
    // the catch branch no longer says "no"
    expect(fn).toMatch(/catch \(error\) \{[\s\S]{0,200}setHasActiveSubscription\(null\)/)
    // the banner and the Generate gate still act only on a real "no"
    expect(src).toMatch(/!subscriptionLoading && hasActiveSubscription === false && user &&/)
    expect(src).toMatch(/if \(hasActiveSubscription === false\) \{\s*setError\(tx\.needSubscription\)/)
  })

  it('a failed limit check lets Generate go on; the server still enforces the limit', () => {
    const fn = src.slice(src.indexOf('async function checkWebsiteLimit'), src.indexOf('async function checkWebsiteLimit') + 2600)
    expect(fn).toMatch(/const gate = websiteLimitGate\(response\.ok, data\)/)
    expect(fn).toMatch(/if \(gate === 'unknown' && failSoft\) return true/)
    expect(src).toMatch(/const canCreate = await checkWebsiteLimit\(\{ failSoft: true \}\)\s*if \(!canCreate\) \{\s*(?:trackFunnel\('stop_site_limit'\)\s*)?return/)
    // the server's own refusals are still shown
    expect(src).toMatch(/startResponse\.status === 403 && errorData\.error === 'subscription_limit_reached'/)
    // publishing keeps its stricter check
    const publish = src.slice(src.indexOf('const handlePublish'))
    expect(publish).toMatch(/const canCreate = await checkWebsiteLimit\(\)/)
  })
})
