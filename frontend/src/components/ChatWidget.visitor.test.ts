/**
 * The support chat counts each visitor's allowance under the id returned
 * here (visitors reach the backend through one proxy address, so the
 * address cannot tell them apart). Pin its shape and that it is stable
 * for the visit.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

function fakeWindow(initial: Record<string, string> = {}, broken = false) {
  const store = new Map(Object.entries(initial))
  return {
    sessionStorage: {
      getItem: (k: string) => { if (broken) throw new Error('blocked'); return store.get(k) ?? null },
      setItem: (k: string, v: string) => { if (broken) throw new Error('blocked'); store.set(k, v) },
    },
    crypto: { getRandomValues: (a: Uint8Array) => { for (let i = 0; i < a.length; i++) a[i] = (i * 37 + 11) % 256; return a } },
    __store: store,
  }
}

describe('supportVisitorId', () => {
  let supportVisitorId: () => string | undefined
  beforeEach(async () => {
    vi.resetModules()
    vi.stubGlobal('window', fakeWindow())
    ;({ supportVisitorId } = await import('./ChatWidget'))
  })
  afterEach(() => { vi.unstubAllGlobals() })

  it('is 32 hex characters and the same for the whole visit', () => {
    const id = supportVisitorId()
    expect(id).toMatch(/^[0-9a-f]{32}$/)
    expect(supportVisitorId()).toBe(id)
  })

  it('replaces a stored value that is not shaped like an id', () => {
    vi.stubGlobal('window', fakeWindow({ binaapp_support_visitor: '<script>' }))
    expect(supportVisitorId()).toMatch(/^[0-9a-f]{32}$/)
  })

  it('sends nothing when the browser blocks storage', () => {
    vi.stubGlobal('window', fakeWindow({}, true))
    expect(supportVisitorId()).toBeUndefined()
  })

  it('is sent with every support message', () => {
    const src = readFileSync(resolve(__dirname, 'ChatWidget.tsx'), 'utf-8')
    expect(src).toMatch(/history: messages\.slice\(-10\),[^\n]*\n\s*visitor_id: supportVisitorId\(\)/)
  })
})
