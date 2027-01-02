import { describe, it, expect, beforeEach } from 'vitest'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { FUNNEL_EVENTS, FUNNEL_SENT_KEY, GENERATE_OUTCOMES, resetFunnelMemory, trackFunnel, type FunnelDeps } from './funnel'

function deps(over: Partial<FunnelDeps> = {}) {
  const store = new Map<string, string>()
  const calls: { url: string; body: string }[] = []
  const d: FunnelDeps = {
    session: { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => { store.set(k, v) } },
    doNotTrack: false,
    send: (url, body) => { calls.push({ url, body }) },
    ...over,
  }
  return { d, calls, store }
}

beforeEach(() => resetFunnelMemory())

describe('trackFunnel', () => {
  it('knows the eight steps, in order', () => {
    expect([...FUNNEL_EVENTS]).toEqual([
      'create_viewed', 'name_filled', 'story_filled', 'generate_clicked',
      'preview_ready', 'publish_clicked', 'payment_started', 'payment_success',
    ])
  })

  it('sends the step name and nothing else', () => {
    const { d, calls } = deps()
    expect(trackFunnel('name_filled', d)).toBe(true)
    expect(calls).toHaveLength(1)
    expect(calls[0].url.endsWith('/api/v1/funnel/event')).toBe(true)
    expect(JSON.parse(calls[0].body)).toEqual({ event: 'name_filled' })
  })

  it('has no way to carry what was typed', () => {
    // One parameter besides the test seam: the step name.
    expect(trackFunnel.length).toBe(1)
    const { d, calls } = deps()
    // @ts-expect-error extra arguments are not part of the function
    trackFunnel('story_filled', d, 'Kedai Mak Teh, 0172345678')
    expect(calls[0].body).toBe('{"event":"story_filled"}')
  })

  it('reports a step once per tab session, however often it happens', () => {
    const { d, calls } = deps()
    expect(trackFunnel('create_viewed', d)).toBe(true)
    expect(trackFunnel('create_viewed', d)).toBe(false)
    resetFunnelMemory() // a reload: memory is gone, the tab's session is not
    expect(trackFunnel('create_viewed', d)).toBe(false)
    expect(trackFunnel('generate_clicked', d)).toBe(true)
    expect(calls.map(c => JSON.parse(c.body).event)).toEqual(['create_viewed', 'generate_clicked'])
  })

  it('keeps only step names in the session, no identifier', () => {
    const { d, store } = deps()
    trackFunnel('create_viewed', d)
    trackFunnel('payment_started', d)
    expect([...store.keys()]).toEqual([FUNNEL_SENT_KEY])
    expect(JSON.parse(store.get(FUNNEL_SENT_KEY)!)).toEqual(['create_viewed', 'payment_started'])
  })

  it('does not count Do-Not-Track / Global Privacy Control visitors', () => {
    const { d, calls, store } = deps({ doNotTrack: true })
    expect(trackFunnel('create_viewed', d)).toBe(false)
    expect(calls).toHaveLength(0)
    expect(store.size).toBe(0)
  })

  it('refuses a step that is not on the list', () => {
    const { d, calls } = deps()
    // @ts-expect-error not a funnel step
    expect(trackFunnel('Kedai Mak Teh', d)).toBe(false)
    expect(calls).toHaveLength(0)
  })

  it('never throws: no browser, no storage, a failing sender', () => {
    expect(trackFunnel('create_viewed', null)).toBe(false)
    const broken = deps({ session: { getItem: () => { throw new Error('x') }, setItem: () => { throw new Error('x') } } })
    expect(trackFunnel('create_viewed', broken.d)).toBe(true)
    expect(trackFunnel('create_viewed', broken.d)).toBe(false) // still once per page load
    const noStore = deps({ session: null })
    expect(trackFunnel('name_filled', noStore.d)).toBe(true)
    const failing = deps({ send: () => { throw new Error('offline') } })
    expect(() => trackFunnel('story_filled', failing.d)).not.toThrow()
  })
})

describe('funnel tracking in the pages', () => {
  const SRC = resolve(__dirname, '..')
  const files = (dir: string): string[] => readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return files(path)
    return /\.tsx?$/.test(name) && !/\.test\./.test(name) ? [path] : []
  })
  const all = files(SRC).map(f => ({ f, src: readFileSync(f, 'utf-8') }))

  it('every step is reported from somewhere', () => {
    for (const event of [...FUNNEL_EVENTS, ...GENERATE_OUTCOMES]) {
      const users = all.filter(({ src }) => src.includes(`trackFunnel('${event}')`))
      expect(users.length, event).toBeGreaterThan(0)
    }
  })

  it('handleGenerate never returns early without saying why', () => {
    const page = all.find(({ f }) => f.endsWith('app/create/page.tsx'))!.src
    const from = page.indexOf('const handleGenerate = async')
    const body = page.slice(from, page.indexOf('const handleSelectVariation', from))
    const lines = body.split('\n')
    const silent: string[] = []
    let exits = 0
    lines.forEach((line, i) => {
      if (!/^\s*return\b(?! \()/.test(line)) return
      exits++
      const before = lines.slice(Math.max(0, i - 14), i).join('\n')
      // The pasted menu is taken and the build carries on by itself.
      if (/generateAfterMenu\.current = true\s*$/.test(before)) return
      if (!/trackFunnel\('stop_[a-z_]+'\)/.test(before)) silent.push(`${i}: ${line}`)
    })
    expect(exits).toBeGreaterThan(12)
    expect(silent).toEqual([])
    expect(body).toMatch(/if \(!buildStarted\) trackFunnel\('stop_error'\)/)
  })

  it('every call passes a fixed step name — never a variable, never form text', () => {
    for (const { f, src } of all) {
      if (f.endsWith('lib/funnel.ts')) continue
      for (const m of src.matchAll(/trackFunnel\(([^)]*)\)/g)) {
        expect(m[1], f).toMatch(/^'[a-z_]+'$/)
      }
    }
  })

  it('payment steps are reported from the pages, around the redirect and the success screen', () => {
    const starts = all.filter(({ src }) => src.includes("trackFunnel('payment_started')")).map(({ f }) => f.replace(SRC, ''))
    expect(starts.sort()).toEqual([
      '/app/dashboard/billing/page.tsx', '/components/AddonPurchaseModal.tsx', '/components/UpgradeModal.tsx',
    ])
    for (const { f, src } of all) {
      if (!src.includes("trackFunnel('payment_started')")) continue
      // each one sits directly before the browser leaves for the payment page
      const redirects = src.match(/window\.location\.href = data\.payment_url/g)?.length ?? 0
      const tracked = src.match(/trackFunnel\('payment_started'\)\s*\n\s*window\.location\.href = data\.payment_url/g)?.length ?? 0
      expect(tracked, f).toBe(redirects)
    }
    const success = readFileSync(join(SRC, 'app/payment/success/page.tsx'), 'utf-8')
    expect(success).toMatch(/if \(status === 'success'\) trackFunnel\('payment_success'\)/)
  })
})
