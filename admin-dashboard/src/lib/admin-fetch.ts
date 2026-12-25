import { authHeaders } from './require-founder'

/**
 * Fetch one of the dashboard's own /api routes as the signed-in founder.
 *
 * Every route checks the sign-in on the server. When it says the sign-in
 * is missing or has run out, the stored one is dropped and the page goes
 * back to the login screen, instead of drawing an empty dashboard.
 */
export async function adminFetch(url: string): Promise<any> {
  const res = await fetch(url, { headers: authHeaders(), cache: 'no-store' })
  if (res.status === 401) {
    try {
      localStorage.removeItem('binaapp_admin_token')
      localStorage.removeItem('binaapp_admin_user')
    } catch {
      // storage unavailable: the reload below still shows the login screen
    }
    if (typeof window !== 'undefined') window.location.reload()
    throw new Error('Signed out')
  }
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  return res.json()
}
