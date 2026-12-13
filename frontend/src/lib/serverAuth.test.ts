import { describe, expect, it, vi } from 'vitest'
import { bearerFrom, isSignedIn } from './serverAuth'

const ok = () => Promise.resolve(new Response('{}', { status: 200 }))
const refused = () => Promise.resolve(new Response('{}', { status: 401 }))

describe('bearerFrom', () => {
  it('reads a bearer token', () => {
    expect(bearerFrom('Bearer abc.def')).toBe('abc.def')
    expect(bearerFrom('bearer abc')).toBe('abc')
  })

  it('refuses anything else', () => {
    expect(bearerFrom(null)).toBeNull()
    expect(bearerFrom('')).toBeNull()
    expect(bearerFrom('Basic abc')).toBeNull()
    expect(bearerFrom('Bearer')).toBeNull()
    expect(bearerFrom('Bearer a b')).toBeNull()
  })
})

describe('isSignedIn', () => {
  it('is false without a token, and the backend is not asked', async () => {
    const fetchImpl = vi.fn(ok)
    expect(await isSignedIn(null, fetchImpl)).toBe(false)
    expect(await isSignedIn('Basic abc', fetchImpl)).toBe(false)
    expect(fetchImpl).not.toHaveBeenCalled()
  })

  it('is true when the backend accepts the token', async () => {
    const fetchImpl = vi.fn(ok)
    expect(await isSignedIn('Bearer good', fetchImpl)).toBe(true)
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toMatch(/\/api\/v1\/me$/)
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer good')
  })

  it('is false when the backend rejects the token', async () => {
    expect(await isSignedIn('Bearer bad', refused)).toBe(false)
  })

  it('fails closed when the backend cannot be reached', async () => {
    const down = () => Promise.reject(new Error('network'))
    expect(await isSignedIn('Bearer good', down)).toBe(false)
  })
})
