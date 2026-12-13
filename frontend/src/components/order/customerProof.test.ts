// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest'
import { customerProofHeaders, readCustomerProof, saveCustomerProof } from './customerProof'

const SITE = '11111111-2222-3333-4444-555555555555'

describe('customerProof', () => {
  beforeEach(() => window.localStorage.clear())

  it('sends nothing when this browser has no proof', () => {
    expect(customerProofHeaders(SITE, '0123456789')).toEqual({})
  })

  it('stores a proof per restaurant and phone, whatever the phone format', () => {
    saveCustomerProof(SITE, '+60 12-345 6789', 'c1.1.a.b')
    expect(readCustomerProof(SITE, '60123456789')).toBe('c1.1.a.b')
    expect(readCustomerProof(SITE, '0123456789')).toBe('c1.1.a.b')
    expect(customerProofHeaders(SITE.toUpperCase(), '60123456789')).toEqual({
      Authorization: 'Customer c1.1.a.b',
    })
  })

  it('does not reuse a proof for another phone or restaurant', () => {
    saveCustomerProof(SITE, '0123456789', 'c1.1.a.b')
    expect(readCustomerProof(SITE, '0198765432')).toBeNull()
    expect(readCustomerProof('99999999-2222-3333-4444-555555555555', '0123456789')).toBeNull()
  })

  it('ignores empty values', () => {
    saveCustomerProof(SITE, '0123456789', null)
    saveCustomerProof(SITE, '', 'c1.1.a.b')
    expect(window.localStorage.length).toBe(0)
  })
})
