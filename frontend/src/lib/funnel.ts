/**
 * Signup-to-publish funnel: tell the backend that a step was reached.
 *
 * In December 20 people signed up, 18 verified, 1 generated and 0
 * published, and nothing showed where the others stopped. Each step of the
 * create flow now reports itself, so the admin screen can show the drop.
 *
 * What is sent: the step's name, and nothing else — `{"event":"name_filled"}`.
 * No account, no cookie, no identifier, and never what was typed: there is
 * no parameter here to put it in. A step is reported once per browser tab
 * session; the "already sent" list in sessionStorage holds step names only
 * and is gone when the tab closes. Visitors who set Do-Not-Track or Global
 * Privacy Control are not counted (the backend drops them too).
 *
 * Fire-and-forget: a failed or blocked request never affects the page.
 */
import { API_BASE_URL } from '@/lib/env'

export const FUNNEL_EVENTS = [
  'create_viewed',
  'name_filled',
  'story_filled',
  'generate_clicked',
  'preview_ready',
  'publish_clicked',
  'payment_started',
  'payment_success',
] as const

/**
 * What a press on Generate led to: the build started, or which check
 * stopped it. The reason's name only, never the value that was wrong.
 */
export const GENERATE_OUTCOMES = [
  'generate_started',
  'stop_name',
  'stop_story',
  'stop_whatsapp_missing',
  'stop_whatsapp_invalid',
  'stop_menu',
  'stop_signed_out',
  'stop_account_loading',
  'stop_no_plan',
  'stop_site_limit',
  'stop_build_cap',
  'stop_location',
  'stop_questions',
  'stop_error',
] as const

const ALL_EVENTS: readonly string[] = [...FUNNEL_EVENTS, ...GENERATE_OUTCOMES]

export type FunnelEvent = (typeof FUNNEL_EVENTS)[number] | (typeof GENERATE_OUTCOMES)[number]

export const FUNNEL_SENT_KEY = 'binaapp:funnel:sent'
export const FUNNEL_ENDPOINT = '/api/v1/funnel/event'

type SessionLike = { getItem(k: string): string | null; setItem(k: string, v: string): void }
export type FunnelDeps = {
  session: SessionLike | null
  doNotTrack: boolean
  send: (url: string, body: string) => void
}

const sentThisPage = new Set<string>()

/** For tests. */
export function resetFunnelMemory(): void {
  sentThisPage.clear()
}

function alreadySent(event: string, session: SessionLike | null): boolean {
  if (sentThisPage.has(event)) return true
  try {
    const stored = JSON.parse(session?.getItem(FUNNEL_SENT_KEY) || '[]')
    return Array.isArray(stored) && stored.includes(event)
  } catch {
    return false
  }
}

function remember(event: string, session: SessionLike | null): void {
  sentThisPage.add(event)
  try {
    if (!session) return
    const stored = JSON.parse(session.getItem(FUNNEL_SENT_KEY) || '[]')
    const names = (Array.isArray(stored) ? stored : []).filter((e): e is string => ALL_EVENTS.includes(e))
    if (!names.includes(event)) names.push(event)
    session.setItem(FUNNEL_SENT_KEY, JSON.stringify(names))
  } catch { /* storage unavailable: once per page load is still enforced */ }
}

function browserDeps(): FunnelDeps | null {
  if (typeof window === 'undefined') return null
  const nav = navigator as Navigator & { globalPrivacyControl?: boolean }
  const win = window as Window & { doNotTrack?: string }
  let session: SessionLike | null = null
  try { session = window.sessionStorage } catch { session = null }
  return {
    session,
    doNotTrack: nav.doNotTrack === '1' || win.doNotTrack === '1' || nav.globalPrivacyControl === true,
    send: (url, body) => {
      // keepalive lets the request finish when the page is being left (the
      // payment redirect). No credentials: the endpoint needs none, and a
      // count must not travel with a cookie.
      void fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body,
        keepalive: true,
        credentials: 'omit',
      }).catch(() => { /* counted or not, the page carries on */ })
    },
  }
}

/** Report one step. Returns true when a request was made. Never throws. */
export function trackFunnel(event: FunnelEvent, deps: FunnelDeps | null = browserDeps()): boolean {
  try {
    if (!deps || !ALL_EVENTS.includes(event)) return false
    if (deps.doNotTrack) return false
    if (alreadySent(event, deps.session)) return false
    remember(event, deps.session)
    deps.send(`${API_BASE_URL}${FUNNEL_ENDPOINT}`, JSON.stringify({ event }))
    return true
  } catch {
    return false
  }
}
