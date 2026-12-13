/**
 * Founder access is decided by the backend, from the signed-in account.
 *
 * GET /api/v1/me/admin answers 200 for an admin, 401 without a valid
 * session and 403 for any other account. Nothing here is a secret: the old
 * founder page compared the typed password with one compiled into its own
 * JavaScript and then set a cookie anyone could set by hand.
 */
import { API_BASE_URL } from '@/lib/env'

export type FounderAccess = 'admin' | 'signed_out' | 'not_admin' | 'error'

export function accessFromStatus(status: number): FounderAccess {
  if (status === 200) return 'admin'
  if (status === 401) return 'signed_out'
  if (status === 403) return 'not_admin'
  return 'error'
}

export async function checkFounderAccess(
  token: string | null,
  fetchImpl: typeof fetch = fetch,
): Promise<FounderAccess> {
  if (!token) return 'signed_out'
  try {
    const res = await fetchImpl(`${API_BASE_URL}/api/v1/me/admin`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
    })
    return accessFromStatus(res.status)
  } catch {
    return 'error'
  }
}
