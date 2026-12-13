import { describe, expect, it, vi } from 'vitest'
import { accessFromStatus, checkFounderAccess } from './founderAccess'

const respond = (status: number) =>
  vi.fn().mockResolvedValue({ status }) as unknown as typeof fetch

describe('checkFounderAccess', () => {
  it('is signed_out without a token and never calls the backend', async () => {
    const fetchImpl = respond(200)
    expect(await checkFounderAccess(null, fetchImpl)).toBe('signed_out')
    expect((fetchImpl as any).mock.calls.length).toBe(0)
  })

  it('asks the backend with the Bearer token', async () => {
    const fetchImpl = respond(200)
    expect(await checkFounderAccess('tok', fetchImpl)).toBe('admin')
    const [url, init] = (fetchImpl as any).mock.calls[0]
    expect(String(url)).toContain('/api/v1/me/admin')
    expect(init.headers.Authorization).toBe('Bearer tok')
  })

  it('maps 401 and 403 apart', async () => {
    expect(await checkFounderAccess('tok', respond(401))).toBe('signed_out')
    expect(await checkFounderAccess('tok', respond(403))).toBe('not_admin')
  })

  it('never grants access on an error', async () => {
    expect(await checkFounderAccess('tok', respond(500))).toBe('error')
    const failing = vi.fn().mockRejectedValue(new Error('offline')) as unknown as typeof fetch
    expect(await checkFounderAccess('tok', failing)).toBe('error')
  })
})

describe('accessFromStatus', () => {
  it('only 200 is admin', () => {
    for (const s of [201, 204, 302, 400, 404, 500]) expect(accessFromStatus(s)).toBe('error')
    expect(accessFromStatus(200)).toBe('admin')
  })
})
