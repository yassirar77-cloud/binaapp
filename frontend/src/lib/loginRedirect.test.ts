import { describe, it, expect } from 'vitest'
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { afterVerifyPath, loginPath, safeRedirectTarget } from './loginRedirect'

const APP = resolve(__dirname, '../app')

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return sourceFiles(path)
    return /\.(tsx?|jsx?)$/.test(name) && !/\.test\./.test(name) ? [path] : []
  })
}

describe('safeRedirectTarget', () => {
  it('accepts a path on this site, with its query', () => {
    expect(safeRedirectTarget('/referrals')).toBe('/referrals')
    expect(safeRedirectTarget('/admin/tiktok?tab=posts')).toBe('/admin/tiktok?tab=posts')
    expect(safeRedirectTarget(' /dashboard ')).toBe('/dashboard')
  })
  it('refuses another website, however it is written', () => {
    for (const bad of [
      'https://evil.example', 'http://evil.example/login', '//evil.example', '/\\evil.example',
      '\\\\evil.example', 'javascript:alert(1)', 'evil.example', 'dashboard', '/a\\b', '/a\nb', '', '   ',
    ]) {
      expect(safeRedirectTarget(bad), bad).toBeNull()
    }
    expect(safeRedirectTarget(null)).toBeNull()
    expect(safeRedirectTarget(undefined)).toBeNull()
  })
})

describe('loginPath', () => {
  it('carries the page to come back to', () => {
    expect(loginPath('/referrals')).toBe('/login?redirect=%2Freferrals')
    expect(loginPath('https://evil.example')).toBe('/login')
  })
})

describe('after email verification', () => {
  it('a new account goes straight to /create', () => {
    expect(afterVerifyPath(null)).toBe('/create')
    expect(afterVerifyPath(undefined)).toBe('/create')
    expect(afterVerifyPath('')).toBe('/create')
  })
  it('a page that asked for the verification gets the visitor back', () => {
    expect(afterVerifyPath('/dashboard/billing')).toBe('/dashboard/billing')
    expect(afterVerifyPath('/my-projects?publish=abc')).toBe('/my-projects?publish=abc')
  })
  it('never another website', () => {
    for (const bad of ['https://evil.example', '//evil.example', '/\\evil.example', 'javascript:alert(1)']) {
      expect(afterVerifyPath(bad), bad).toBe('/create')
    }
  })
  it('the verify page, its skip link and a no-verification signup all use it', () => {
    const verify = readFileSync(join(APP, 'verify-email/page.tsx'), 'utf-8')
    expect(verify).toMatch(/const redirectUrl = afterVerifyPath\(safeRedirectTarget\(searchParams\.get\('redirect'\)\)\)/)
    expect(verify).toMatch(/await verifyEmail\(cleaned\)[\s\S]{0,120}router\.push\(redirectUrl\)/)
    expect(verify).toMatch(/<Link href=\{redirectUrl\}/)
    expect(verify).not.toContain("'/dashboard'")
    const register = readFileSync(join(APP, 'register/page.tsx'), 'utf-8')
    expect(register).toMatch(/router\.push\(afterVerifyPath\(redirectUrl\)\)/)
    expect(register).not.toContain("router.push('/dashboard')")
    // the redirect a page asked for still travels through the verification
    expect(register).toMatch(/if \(redirectUrl\) params\.set\('redirect', redirectUrl\)/)
  })
  it('signing in to an existing account still opens the dashboard', () => {
    const login = readFileSync(join(APP, 'login/page.tsx'), 'utf-8')
    expect(login).toMatch(/if \(redirectUrl\) \{\s*router\.push\(redirectUrl\)\s*\} else \{\s*router\.push\('\/dashboard'\)/)
  })
})

describe('pages send signed-out visitors to a login page that exists', () => {
  const files = sourceFiles(APP)

  it('nothing navigates to /auth/login (there is no such page)', () => {
    expect(existsSync(join(APP, 'auth/login'))).toBe(false)
    const offenders = files.filter((f) => /['"`]\/auth\/login['"`?]/.test(readFileSync(f, 'utf-8')))
    expect(offenders).toEqual([])
  })

  it('every /login?redirect= target is a real page', () => {
    const targets = new Set<string>()
    for (const f of files) {
      for (const m of readFileSync(f, 'utf-8').matchAll(/['"`]\/login\?redirect=(\/[a-z0-9/-]+)['"`]/g)) targets.add(m[1])
    }
    expect(targets.size).toBeGreaterThanOrEqual(8)
    for (const t of targets) expect(existsSync(join(APP, t, 'page.tsx')), t).toBe(true)
  })

  it('login, register and verify-email only return to a path on this site', () => {
    for (const page of ['login', 'register', 'verify-email']) {
      const src = readFileSync(join(APP, page, 'page.tsx'), 'utf-8')
      expect(src, page).toMatch(/safeRedirectTarget\(searchParams\.get\('redirect'\)\)/)
      expect(src, page).not.toMatch(/=\s*searchParams\.get\('redirect'\)/)
    }
  })

  it('an old /auth/login link still lands on the login page', () => {
    expect(readFileSync(resolve(__dirname, '../../next.config.js'), 'utf-8'))
      .toMatch(/source: '\/auth\/login', destination: '\/login', permanent: false/)
  })
})
