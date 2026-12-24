/**
 * /api/generate/start and /api/generate/refine take the merchant from the
 * Bearer token (the backend ignores the body's user_id/email). If the page
 * stops sending the token, every generation answers 401 — pin it.
 */

import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { CREATE_TEXT } from '@/lib/createText'

const src = readFileSync(resolve(__dirname, 'page.tsx'), 'utf-8')

describe('/create sends the auth token to generation', () => {
  it('start: token required, sent as Bearer', () => {
    expect(src).toMatch(/const startToken = \(await getApiAuthToken\(\)\) \|\| getStoredToken\(\)/)
    expect(src).toMatch(/if \(!startToken\) \{\s*setError\(tx\.signInAgain\)/)
    expect(CREATE_TEXT.ms.signInAgain).toMatch(/log masuk semula/)
    expect(src).toMatch(/api\/generate\/start`, \{\s*method: 'POST',\s*headers: \{ 'Content-Type': 'application\/json', Authorization: `Bearer \$\{startToken\}` \}/)
  })

  it('refine: sent as Bearer', () => {
    expect(src).toMatch(/api\/generate\/refine`, \{\s*method: 'POST',\s*headers: \{ 'Content-Type': 'application\/json', \.\.\.\(refineToken \? \{ Authorization: `Bearer \$\{refineToken\}` \} : \{\}\) \}/)
  })

  it('shows the 401 and 429 messages instead of a generic failure', () => {
    expect(src).toMatch(/startResponse\.status === 401 \|\| errorData\.error === 'auth_required'/)
    expect(src).toMatch(/startResponse\.status === 429 && \(errorData\.error === 'rate_limited' \|\| errorData\.error === 'too_many_running' \|\| errorData\.error === 'daily_build_limit'\)/)
  })
})

describe('/create tells a visitor without an account when sign-in is needed', () => {
  it('does not promise guest uploads in the banner', () => {
    expect(src).not.toMatch(/Continue as guest/)
    // The banner's words come from the dictionary, in the chosen language.
    expect(src).toContain('{tx.signedOutTitle}')
    expect(src).toContain('{tx.signedOutBody}')
    expect(CREATE_TEXT.en.signedOutBody).toMatch(/fill in your shop’s details without an account\. Uploading photos, building and saving need a free account\./)
    expect(CREATE_TEXT.ms.signedOutBody).toMatch(/tanpa akaun\. Memuat naik gambar, membina dan menyimpan memerlukan akaun percuma\./)
    for (const lang of ['ms', 'en'] as const) {
      expect(CREATE_TEXT[lang].signedOutTitle + CREATE_TEXT[lang].signedOutBody).not.toMatch(/guest|tetamu/i)
    }
  })

  it('asks for sign-in before a photo is picked, dropped or read', () => {
    expect(src).toMatch(/const guestBlockedFromUpload = \(\): boolean => \{\s*if \(authLoading \|\| user\) return false\s*toast\.error\(UPLOAD_SIGN_IN_MESSAGE/)
    for (const handler of ['handleHeroFile = async (file: File)', 'handleLogoFile = async (file: File)', 'handleMenuFile = async (idx: number, file: File)']) {
      const at = src.indexOf(`const ${handler} => {`)
      expect(at).toBeGreaterThan(-1)
      expect(src.slice(at, at + 160)).toContain('if (guestBlockedFromUpload()) return')
    }
    for (const id of ['id={`v3-menu-upload-${i}`}', 'id="v3-logo-upload"', 'id="v3-hero-upload"']) {
      const at = src.indexOf(`<input ${id} type="file"`)
      expect(at).toBeGreaterThan(-1)
      expect(src.slice(at, at + 220)).toContain('onClick={guardUploadClick}')
    }
  })

  it('still sends the session token with every upload', () => {
    expect(src).toMatch(/uploadImageFile\(file, async \(\) => \(await getApiAuthToken\(\)\) \|\| getStoredToken\(\)\)/)
  })
})
