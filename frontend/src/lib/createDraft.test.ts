import { describe, it, expect } from 'vitest'
import {
  CREATE_DRAFT_MAX_AGE_MS, CREATE_DRAFT_STORAGE_KEY, CREATE_DRAFT_VERSION, EMPTY_CREATE_DRAFT,
  clearCreateDraft, isEmptyCreateDraft, loadCreateDraft, sanitizeCreateDraft, saveCreateDraft,
  type CreateDraft,
} from './createDraft'

function memoryStore(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial))
  return {
    data,
    getItem: (k: string) => (data.has(k) ? data.get(k)! : null),
    setItem: (k: string, v: string) => { data.set(k, v) },
    removeItem: (k: string) => { data.delete(k) },
  }
}

const TYPED: CreateDraft = {
  ...EMPTY_CREATE_DRAFT,
  businessName: 'Kedai Mak Teh',
  description: 'Kami jual nasi lemak di Shah Alam sejak 1998.',
  whatsappNumber: '017-234 5678',
  language: 'en',
  advancedOpen: true,
  businessType: 'food',
  fullAddress: 'No 3, Jalan Plumbum, Seksyen 7, Shah Alam',
  selectedFeatures: { ...EMPTY_CREATE_DRAFT.selectedFeatures, googleMap: true },
  testimonials: [{ text: 'Sedap!', name: 'Aina', rating: '5' }],
  heroImageUrl: 'https://cdn.example.com/hero.jpg',
  logoUrl: 'https://cdn.example.com/logo.png',
  paymentMethods: { cod: false, qr: true },
  codTouched: true,
}

describe('saveCreateDraft / loadCreateDraft', () => {
  it('gives back exactly what was typed — after a refresh, a sign-in or a verification', () => {
    const store = memoryStore()
    saveCreateDraft(TYPED, 1_000, store)
    expect(loadCreateDraft(2_000, store)).toEqual(TYPED)
  })

  it('needs no account: nothing in the stored draft names a user', () => {
    const store = memoryStore()
    saveCreateDraft(TYPED, 1_000, store)
    const stored = JSON.parse(store.data.get(CREATE_DRAFT_STORAGE_KEY)!)
    expect(Object.keys(stored).sort()).toEqual(['draft', 'savedAt', 'v'])
    expect(JSON.stringify(stored)).not.toMatch(/token|user_?id|email/i)
  })

  it('nothing saved → nothing restored', () => {
    expect(loadCreateDraft(1, memoryStore())).toBeNull()
  })

  it('an untouched form is not stored at all', () => {
    const store = memoryStore()
    saveCreateDraft(TYPED, 1, store)
    saveCreateDraft({ ...EMPTY_CREATE_DRAFT, advancedOpen: true }, 2, store)
    expect(store.data.has(CREATE_DRAFT_STORAGE_KEY)).toBe(false)
  })

  it('the language choice alone is remembered', () => {
    const store = memoryStore()
    saveCreateDraft({ ...EMPTY_CREATE_DRAFT, language: 'en' }, 1, store)
    expect(loadCreateDraft(2, store)?.language).toBe('en')
  })

  it('damaged JSON is thrown away, not thrown', () => {
    for (const bad of ['{not json', 'null', '"text"', '[]', '42', '{"v":1}', '{"v":1,"savedAt":1,"draft":"x"}']) {
      const store = memoryStore({ [CREATE_DRAFT_STORAGE_KEY]: bad })
      expect(loadCreateDraft(10, store), bad).toBeNull()
      expect(store.data.has(CREATE_DRAFT_STORAGE_KEY), bad).toBe(false)
    }
  })

  it('a draft from another version of the form is dropped rather than guessed at', () => {
    for (const v of [0, CREATE_DRAFT_VERSION + 1, '1', undefined]) {
      const store = memoryStore({
        [CREATE_DRAFT_STORAGE_KEY]: JSON.stringify({ v, savedAt: 5, draft: TYPED }),
      })
      expect(loadCreateDraft(10, store), String(v)).toBeNull()
      expect(store.data.has(CREATE_DRAFT_STORAGE_KEY)).toBe(false)
    }
  })

  it('a draft nobody came back to for a month is dropped', () => {
    const store = memoryStore()
    saveCreateDraft(TYPED, 1_000, store)
    expect(loadCreateDraft(1_000 + CREATE_DRAFT_MAX_AGE_MS - 1, store)).not.toBeNull()
    expect(loadCreateDraft(1_000 + CREATE_DRAFT_MAX_AGE_MS + 1, store)).toBeNull()
    expect(store.data.has(CREATE_DRAFT_STORAGE_KEY)).toBe(false)
  })

  it('clear removes it', () => {
    const store = memoryStore()
    saveCreateDraft(TYPED, 1, store)
    clearCreateDraft(store)
    expect(loadCreateDraft(2, store)).toBeNull()
  })

  it('a browser without storage (private mode, quota) never throws', () => {
    const broken = {
      getItem: () => { throw new Error('denied') },
      setItem: () => { throw new Error('quota') },
      removeItem: () => { throw new Error('denied') },
    }
    expect(() => saveCreateDraft(TYPED, 1, broken)).not.toThrow()
    expect(loadCreateDraft(1, broken)).toBeNull()
    expect(() => clearCreateDraft(broken)).not.toThrow()
    expect(() => saveCreateDraft(TYPED, 1, null)).not.toThrow()
    expect(loadCreateDraft(1, null)).toBeNull()
  })
})

describe('cash on delivery: the default, or what the merchant chose', () => {
  it('a fresh form has not chosen it; a draft saved before this field existed has not either', () => {
    expect(EMPTY_CREATE_DRAFT.paymentMethods.cod).toBe(true)
    expect(EMPTY_CREATE_DRAFT.codTouched).toBe(false)
    expect(sanitizeCreateDraft({ paymentMethods: { cod: true, qr: false } }).codTouched).toBe(false)
    expect(sanitizeCreateDraft({ codTouched: 'yes' }).codTouched).toBe(false)
  })

  it('the choice survives a refresh', () => {
    const store = memoryStore()
    saveCreateDraft({ ...EMPTY_CREATE_DRAFT, businessName: 'Kedai', codTouched: true }, 1_000, store)
    expect(loadCreateDraft(2_000, store)?.codTouched).toBe(true)
  })
})

describe('sanitizeCreateDraft', () => {
  it('wrong types fall back to the form defaults', () => {
    const d = sanitizeCreateDraft({
      businessName: 42, description: null, language: 'fr', businessType: 'casino', imageChoice: 'stock',
      colorMode: 'neon', designFreedom: 'wild', selectedFeatures: 'yes', paymentMethods: [], fulfillment: 7,
      multiStyle: 'true', testimonials: 'none', designStyle: 9,
    })
    expect(d).toEqual(EMPTY_CREATE_DRAFT)
  })

  it('keeps picture addresses, never picture data', () => {
    const d = sanitizeCreateDraft({
      heroImageUrl: 'data:image/png;base64,AAAA', logoUrl: 'blob:https://x/1',
    })
    expect(d.heroImageUrl).toBeNull()
    expect(d.logoUrl).toBe('')
    expect(sanitizeCreateDraft({ heroImageUrl: 'https://cdn.example.com/a.jpg' }).heroImageUrl).toBe('https://cdn.example.com/a.jpg')
  })

  it('clips to the lengths the form itself allows and drops unknown keys', () => {
    const d = sanitizeCreateDraft({
      businessName: 'a'.repeat(500), description: 'b'.repeat(9000), token: 'secret', password: 'x',
      testimonials: Array.from({ length: 20 }, () => ({ text: 'ok', name: 'n', rating: '9' })),
    }) as unknown as Record<string, unknown>
    expect((d.businessName as string).length).toBe(80)
    expect((d.description as string).length).toBe(5000)
    expect(d.token).toBeUndefined()
    expect(d.password).toBeUndefined()
    expect((d.testimonials as unknown[]).length).toBe(6)
    expect((d.testimonials as { rating: string }[])[0].rating).toBe('')
  })

  it('isEmptyCreateDraft ignores the language and the open/closed panel', () => {
    expect(isEmptyCreateDraft({ ...EMPTY_CREATE_DRAFT, language: 'en', advancedOpen: true })).toBe(true)
    expect(isEmptyCreateDraft({ ...EMPTY_CREATE_DRAFT, whatsappNumber: '017' })).toBe(false)
  })
})
