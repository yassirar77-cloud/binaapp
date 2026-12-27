/**
 * Aisha Voice Order: API calls for /aisha (sales page + checkout) and
 * /aisha/setup/<token> (the owner's setup page). No login; the token in the
 * setup link is the secret. Backend: app/api/v1/endpoints/aisha.py.
 */
import { API_BASE_URL } from '@/lib/env'

export type AishaPlanKey = 'monthly' | 'yearly'

export interface AishaPlans {
  available: boolean
  plans: { key: AishaPlanKey; price_rm: number; label: string }[]
  max_tables: number
  /** The free first month for the first restaurants; `left` is 0 once they are gone. */
  free_trial?: { total: number; left: number; months: number }
}

export interface AishaMenuRow {
  name: string
  price: string
  category?: string
}

export interface AishaSetup {
  status: 'awaiting_payment' | 'paid' | 'awaiting_menu' | 'live'
  restaurant_name: string
  table_count: number
  plan: AishaPlanKey
  paid_until: string | null
  items: { name: string; price: number; category: string }[]
  prices: Record<AishaPlanKey, number>
  shop?: {
    code: string
    pin: string
    active: boolean
    links: { cashier: string; qr_sheet: string; apk: string; install?: string }
  }
}

const base = `${API_BASE_URL}/api/v1/aisha`

/** The server's own message (they are written for the customer), or a plain fallback. */
async function answer<T>(res: Response): Promise<T> {
  if (res.ok) return res.json()
  let detail = ''
  try {
    detail = (await res.json()).detail
  } catch {
    /* not JSON */
  }
  throw new Error(typeof detail === 'string' && detail ? detail : 'Ada masalah sambungan. Sila cuba lagi.')
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const getAishaPlans = () => fetch(`${base}/plans`).then((r) => answer<AishaPlans>(r))

export const aishaCheckout = (body: {
  restaurant_name: string
  table_count: number
  owner_name: string
  email: string
  phone: string
  plan: AishaPlanKey
  consent: boolean
  /** Ask for the free first month instead of a bill. */
  trial?: boolean
}) => fetch(`${base}/checkout`, json(body)).then((r) => answer<{ payment_url?: string; setup_url: string; free?: boolean }>(r))

export const resendAishaLink = (email: string) =>
  fetch(`${base}/resend-link`, json({ email })).then((r) => answer<{ ok: boolean }>(r))

export const getAishaSetup = (token: string) =>
  fetch(`${base}/setup/${encodeURIComponent(token)}`, { cache: 'no-store' }).then((r) => answer<AishaSetup>(r))

export const readAishaMenuPhoto = (token: string, photo: File) => {
  const form = new FormData()
  form.append('photo', photo)
  return fetch(`${base}/setup/${encodeURIComponent(token)}/read-menu`, { method: 'POST', body: form }).then((r) =>
    answer<{ available: boolean; is_menu: boolean; items: AishaMenuRow[] }>(r),
  )
}

export const saveAishaMenu = (token: string, items: AishaMenuRow[]) =>
  fetch(`${base}/setup/${encodeURIComponent(token)}/menu`, json({ items })).then((r) => answer<{ ok: boolean; count: number }>(r))

export const renewAisha = (token: string, plan: AishaPlanKey) =>
  fetch(`${base}/setup/${encodeURIComponent(token)}/renew`, json({ plan })).then((r) => answer<{ payment_url: string }>(r))

/** "Nasi Lemak 5.50" per line -> rows. A line without a price at its end is skipped. */
export function parseTypedMenu(text: string): AishaMenuRow[] {
  return text
    .split('\n')
    .map((line) => line.trim().match(/^(.+?)[\s:\-–|]*(?:rm\s*)?(\d+(?:[.,]\d{1,2})?)$/i))
    .filter((m): m is RegExpMatchArray => Boolean(m && m[1].trim().length >= 2))
    .map((m) => ({ name: m[1].trim(), price: m[2].replace(',', '.') }))
}

export function formatAishaDay(day: string | null): string {
  if (!day) return ''
  const [y, m, d] = day.slice(0, 10).split('-').map(Number)
  const months = ['Januari', 'Februari', 'Mac', 'April', 'Mei', 'Jun', 'Julai', 'Ogos', 'September', 'Oktober', 'November', 'Disember']
  return `${d} ${months[m - 1]} ${y}`
}
