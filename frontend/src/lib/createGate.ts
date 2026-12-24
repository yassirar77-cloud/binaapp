/**
 * What the two checks before a build may conclude.
 *
 * The create page asks the backend twice before it lets a signed-in
 * merchant build: "is the subscription active?" when the page opens, and
 * "is there room for another website?" when Generate is pressed. Both used
 * to treat a request that FAILED (a cold backend, a timeout, an expired
 * token) the same as the answer "no": the first put a "subscription
 * needed — from RM5" banner over the form of a merchant who had just
 * signed up, the second opened a "limit reached 0/0" upgrade window. No
 * build request was ever sent, so the server saw a visitor who "did not
 * press Generate" and then opened billing.
 *
 * A failed check is not an answer. The backend enforces both rules itself
 * when the build starts (403 `no_active_subscription`,
 * `subscription_limit_reached`), so "unknown" lets the build go on and the
 * server has the last word.
 */

export type GateAnswer = 'yes' | 'no' | 'unknown'

/** GET /api/v1/subscription/status → may this account build? */
export function subscriptionGate(responseOk: boolean, data: unknown): GateAnswer {
  if (!responseOk || !data || typeof data !== 'object') return 'unknown'
  const d = data as { status?: unknown; is_expired?: unknown }
  if (typeof d.status !== 'string') return 'unknown'
  return d.status === 'active' && !d.is_expired ? 'yes' : 'no'
}

/** POST /api/v1/subscription/check-limit → is there room for another website? */
export function websiteLimitGate(responseOk: boolean, data: unknown): GateAnswer {
  const allowed = data && typeof data === 'object' ? (data as { allowed?: unknown }).allowed : undefined
  // The server said no in so many words — whatever the status code.
  if (allowed === false) return 'no'
  if (responseOk && allowed === true) return 'yes'
  return 'unknown'
}
