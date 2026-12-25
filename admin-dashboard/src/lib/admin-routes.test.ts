/**
 * The admin dashboard's own /api routes.
 *
 * Found 25 Dec 2026: seven of the eight routes answered anyone on the
 * internet, with no sign-in. They read the database with the service key,
 * so /api/users gave out customers' names and phone numbers, and
 * /api/revenue and /api/websites gave out the rest. Only /api/wishes
 * checked who was asking; the login screen only hid the buttons.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { beforeEach, describe, expect, it, vi } from 'vitest'

process.env.NEXT_PUBLIC_SUPABASE_URL = 'https://example.supabase.co'
process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = 'anon'

const API_DIR = join(__dirname, '..', 'app', 'api')
const SRC_DIR = join(__dirname, '..')

function files(dir: string, name: RegExp): string[] {
  return readdirSync(dir).flatMap(entry => {
    const full = join(dir, entry)
    if (statSync(full).isDirectory()) return files(full, name)
    return name.test(entry) ? [full] : []
  })
}

describe('every admin data route checks the sign-in first', () => {
  const routes = files(API_DIR, /^route\.ts$/)

  it('finds the routes', () => {
    expect(routes.length).toBeGreaterThanOrEqual(8)
  })

  it.each(routes.map(r => [r.replace(API_DIR, '')]))('%s', short => {
    const source = readFileSync(join(API_DIR, short), 'utf8')
    const handlers = source.match(/export async function (GET|POST|PUT|PATCH|DELETE)\([^)]*\)\s*{[^]*?(?=\nexport |$)/g) ?? []
    expect(handlers.length).toBeGreaterThan(0)
    for (const handler of handlers) {
      const guard = handler.indexOf('await requireFounder(request)')
      const firstRead = handler.search(/supabaseAdmin|searchParams/)
      expect(guard, 'no sign-in check').toBeGreaterThan(-1)
      expect(handler).toMatch(/if \(denied\) return denied/)
      if (firstRead > -1) expect(guard, 'reads before the check').toBeLessThan(firstRead)
    }
  })

  it('no screen calls one of those routes without the sign-in', () => {
    for (const file of files(join(SRC_DIR, 'components'), /\.tsx$/)) {
      const source = readFileSync(file, 'utf8')
      const bare = source.match(/[^a-zA-Z]fetch\(\s*[`'"]\/api\/[^\n]*/g) ?? []
      for (const call of bare) expect(call, file).toMatch(/authHeaders\(\)/)
    }
  })
})

describe('requireFounder', () => {
  const request = (token?: string) =>
    new Request('https://admin.example/api/users', { headers: token ? { Authorization: `Bearer ${token}` } : {} })

  beforeEach(() => {
    vi.resetModules()
    vi.unstubAllGlobals()
  })

  async function load(me: { ok: boolean; email?: string } | 'down') {
    const fetchMock = vi.fn(async () => {
      if (me === 'down') throw new Error('network')
      return { ok: me.ok, json: async () => ({ email: me.email }) } as Response
    })
    vi.stubGlobal('fetch', fetchMock)
    const { requireFounder } = await import('./require-founder')
    const { FOUNDER_EMAIL } = await import('./supabase')
    return { requireFounder, fetchMock, FOUNDER_EMAIL }
  }

  it('refuses a request with no sign-in, without asking the backend', async () => {
    const { requireFounder, fetchMock } = await load({ ok: true, email: 'x@example.com' })
    expect((await requireFounder(request()))?.status).toBe(401)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('refuses a sign-in that is not the founder', async () => {
    const { requireFounder } = await load({ ok: true, email: 'someone@example.com' })
    expect((await requireFounder(request('t1')))?.status).toBe(401)
  })

  it('refuses a sign-in the backend rejects', async () => {
    const { requireFounder } = await load({ ok: false })
    expect((await requireFounder(request('expired')))?.status).toBe(401)
  })

  it('does not let anyone in when the backend cannot be reached', async () => {
    const { requireFounder } = await load('down')
    expect((await requireFounder(request('t1')))?.status).toBe(503)
  })

  it('lets the founder in, and asks the backend once a minute, not every refresh', async () => {
    const first = await load({ ok: true, email: 'placeholder' })
    const { requireFounder, fetchMock } = await load({ ok: true, email: first.FOUNDER_EMAIL.toUpperCase() })
    expect(await requireFounder(request('founder-token'))).toBeNull()
    expect(await requireFounder(request('founder-token'))).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('never remembers a refused sign-in', async () => {
    const { requireFounder, fetchMock } = await load({ ok: true, email: 'someone@example.com' })
    await requireFounder(request('t2'))
    await requireFounder(request('t2'))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})
