// Where a visitor goes after signing in.
//
// Pages that need an account send the visitor to /login?redirect=<page>,
// and the login, register and verify-email pages send them back there.
// The address comes from the URL, so anyone can write it: only a path on
// this site is accepted, never another website.

/** The return address if it is a path on this site, otherwise null. */
export function safeRedirectTarget(raw: string | null | undefined): string | null {
  if (!raw) return null
  const target = raw.trim()
  // "/page" only. "//host" and "/\host" are other sites to a browser.
  if (!/^\/(?![/\\])/.test(target)) return null
  // No control characters or stray backslashes a browser might reinterpret.
  if (/[\u0000-\u001f\u007f\\]/.test(target)) return null
  return target
}

/** The login page's address, coming back to `page` afterwards. */
export function loginPath(page: string): string {
  const target = safeRedirectTarget(page)
  return target ? `/login?redirect=${encodeURIComponent(target)}` : '/login'
}
