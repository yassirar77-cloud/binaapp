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

/**
 * Where a new merchant lands once their email is verified (or right after
 * signing up, when no verification is asked for): the page where a site is
 * built. It used to be the dashboard — an empty screen with a menu, one
 * more step between a new account and its first site. In December 18
 * people verified and 1 built.
 */
export const NEW_ACCOUNT_LANDING = '/create'

/** After verification: back to the page that asked for it, else /create. */
export function afterVerifyPath(redirect: string | null | undefined): string {
  return safeRedirectTarget(redirect) || NEW_ACCOUNT_LANDING
}
