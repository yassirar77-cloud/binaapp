/**
 * The create page's words (lib/createText.ts).
 *
 * A merchant who chose Bahasa Malaysia was reading "Sign in to upload
 * photos", "Browse templates", "Ready to bina?", "Add item" and
 * "RECOMMENDED". These tests keep English interface words out of the Malay
 * column, Malay out of the English one, and two claims out of both: a
 * build time in seconds, and the name of a model.
 */
import { describe, it, expect } from 'vitest'
import { CREATE_EXAMPLES, CREATE_TEXT, createText, type CreateLang } from './createText'

/** Every string a language can show: plain values, records, and what the
 *  function-valued entries return for ordinary arguments. */
function strings(lang: CreateLang): { key: string; text: string }[] {
  const out: { key: string; text: string }[] = []
  const walk = (key: string, value: unknown) => {
    if (typeof value === 'string') out.push({ key, text: value })
    else if (typeof value === 'function') {
      for (const args of [[1, 1], [3, 2], ['Zeta', 'x']]) {
        const text = (value as (...a: unknown[]) => unknown)(...args)
        if (typeof text === 'string') out.push({ key, text })
      }
    } else if (value && typeof value === 'object') {
      for (const [k, v] of Object.entries(value)) walk(`${key}.${k}`, v)
    }
  }
  for (const [k, v] of Object.entries(CREATE_TEXT[lang])) walk(k, v)
  return out
}

/** Examples of what a merchant might type are in the merchant's own words
 *  (dish names, a shop name, an address), whatever the page language. */
const MERCHANT_SAMPLE = /(Placeholder|Example)$|^needMenuPlaceholder$|^menuPaste/

describe('create page text', () => {
  it('has the same entries in both languages', () => {
    const keys = (lang: CreateLang) => strings(lang).map(s => s.key).sort()
    expect(keys('en')).toEqual(keys('ms'))
    expect(Object.keys(CREATE_TEXT.ms).length).toBeGreaterThan(300)
    for (const lang of ['ms', 'en'] as const) {
      for (const s of strings(lang)) expect(s.text.trim(), `${lang}.${s.key}`).not.toBe('')
    }
    expect(createText('en')).toBe(CREATE_TEXT.en)
    expect(createText('xx' as CreateLang)).toBe(CREATE_TEXT.ms)
  })

  it('the Malay column never shows the English lines the owner found', () => {
    const all = strings('ms').map(s => s.text).join('\n')
    for (const phrase of ['Sign in to upload photos', 'Browse templates', 'Ready to bina', 'Add item', 'RECOMMENDED']) {
      expect(all.toLowerCase()).not.toContain(phrase.toLowerCase())
    }
  })

  it('the Malay column has no English interface words', () => {
    // Words that are English and not Malay. Loanwords the product itself
    // uses as names stay: Subdomain, Domain, Editor, Starter, QR, HTML, AI.
    const english = /\b(sign in|log ?in|logout|upload(ed|ing)?|generat(e|ed|ing)|download|publish(ed|ing)?|cop(y|ied)|cancel|close|share|preview|browse|templates?|ready|add(ed)?|remove|recommended|click|view|create|website|check(ing)?|availab(le|ility)|try|your|you|the|and|with|for|from|free|optional|coming soon|loading|step|live|credit|settings|features?|delivery|payment|language|theme|light|dark|business|story|photo|image|hero|header|footer|favicon|layout|designer|concept|prompt|dashboard|order|phone|screenshot|rotate|scroll|desktop|mobile)\b/i
    const offenders = strings('ms')
      .filter(s => !MERCHANT_SAMPLE.test(s.key.split('.')[0]))
      .filter(s => english.test(s.text))
      .map(s => `${s.key}: ${s.text}`)
    expect(offenders).toEqual([])
  })

  it('the English column has no stray Malay', () => {
    const malay = /\b(anda|dan|untuk|yang|dengan|sila|laman|gambar|tidak|sudah|akan|boleh|pilih|tambah|muat naik|terbitkan|pratonton|bina|jana|pilihan|percuma|bahasa(?! malaysia)|harga|kedai(?! mak teh)|pelanggan|pesanan|penghantaran|bayaran|alamat|cerita|contoh|cth)\b/i
    const offenders = strings('en')
      .filter(s => !MERCHANT_SAMPLE.test(s.key.split('.')[0]))
      .filter(s => malay.test(s.text))
      .map(s => `${s.key}: ${s.text}`)
    expect(offenders).toEqual([])
  })

  it('promises minutes, never seconds, and names no model', () => {
    for (const lang of ['ms', 'en'] as const) {
      const all = strings(lang).map(s => s.text).join('\n')
      expect(all).not.toMatch(/\b60\s*(saat|s\b|sec|seconds)/i)
      expect(all).not.toMatch(/\b\d+\s*[–-]\s*\d+\s*(saat|seconds)\b/i)
      expect(all).not.toMatch(/claude|gpt|glm|gemini|qwen|deepseek|stability/i)
    }
    expect(CREATE_TEXT.ms.poweredBy).toBe('Dikuasakan oleh AI')
    expect(CREATE_TEXT.en.poweredBy).toBe('Powered by AI')
    expect(CREATE_TEXT.ms.heroLede).toContain('dalam beberapa minit')
    expect(CREATE_TEXT.en.heroLede).toContain('in a few minutes')
    expect(CREATE_TEXT.ms.buildExpect).toMatch(/beberapa minit/)
  })

  it('the payment choices name only what the page really offers', () => {
    for (const lang of ['ms', 'en'] as const) {
      const all = strings(lang).map(s => s.text).join('\n')
      expect(all).not.toMatch(/stripe/i)
      expect(all).not.toMatch(/stock library|2,400/i)
    }
  })
})

describe('one-tap examples', () => {
  it('offer the same shops in both languages, with a name and a story', () => {
    expect(CREATE_EXAMPLES.ms.map(e => e.id)).toEqual(CREATE_EXAMPLES.en.map(e => e.id))
    expect(CREATE_EXAMPLES.ms.length).toBeGreaterThanOrEqual(3)
    for (const lang of ['ms', 'en'] as const) {
      for (const e of CREATE_EXAMPLES[lang]) {
        expect(e.label.trim()).not.toBe('')
        expect(e.name.trim().length).toBeGreaterThan(2)
        // long enough to pass the page's own minimum, short enough to edit
        expect(e.story.length).toBeGreaterThan(60)
        expect(e.story.length).toBeLessThan(700)
      }
    }
  })

  it('carry no phone number, email or link — an example must not be published as a contact', () => {
    for (const lang of ['ms', 'en'] as const) {
      for (const e of CREATE_EXAMPLES[lang]) {
        const text = `${e.name} ${e.story}`
        expect(text).not.toMatch(/\d{7,}/)
        expect(text).not.toMatch(/\b0\d{1,2}[\s-]?\d{3,4}[\s-]?\d{3,4}\b/)
        expect(text).not.toMatch(/\+?60\s?1/)
        expect(text).not.toMatch(/@|https?:|www\.|\.com\b|\.my\b/i)
      }
    }
  })
})
