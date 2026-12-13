/**
 * Server-side check that a request to one of this app's own API routes
 * comes from a signed-in account.
 *
 * The route forwards the caller's Bearer token to the backend, which is
 * the only place tokens are verified. No token, a rejected token or an
 * unreachable backend all mean "not signed in": the check fails closed.
 */

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'https://binaapp-backend.onrender.com'

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

export function bearerFrom(header: string | null | undefined): string | null {
  if (!header) return null
  const match = /^Bearer\s+(\S+)$/i.exec(header.trim())
  return match ? match[1] : null
}

export async function isSignedIn(
  authorizationHeader: string | null | undefined,
  fetchImpl: FetchLike = fetch,
): Promise<boolean> {
  const token = bearerFrom(authorizationHeader)
  if (!token) return false
  try {
    const res = await fetchImpl(`${API_URL}/api/v1/me`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: 'no-store',
      signal: AbortSignal.timeout(8000),
    })
    return res.ok
  } catch {
    return false
  }
}
