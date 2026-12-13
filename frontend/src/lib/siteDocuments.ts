/**
 * Site documents: three design concepts for one restaurant description.
 *
 * The backend (services/sitedoc) owns everything that matters: it reads
 * the facts, calls the model, validates the result and renders the page
 * with its own components. This module is the thin client for it, plus
 * the pure rules the page needs (stage wording, progress, polling), kept
 * free of React and fetch-at-import so they can be unit tested.
 *
 * No provider key or prompt ever reaches the browser: the API returns
 * concept names, a rationale, check results and rendered HTML only.
 */
import { API_BASE_URL } from '@/lib/env'
import { getApiAuthToken } from '@/lib/supabase'

export const SITE_DOCUMENTS_API = `${API_BASE_URL}/api/v1/site-documents`

export const POLL_INTERVAL_MS = 1500
/** A run is a handful of model calls; past this something is wrong. */
export const POLL_HARD_CAP_MS = 4 * 60_000

export type StageKey = 'reading' | 'brief' | 'concepts' | 'checking' | 'previews' | 'saving'
export type StageState = 'done' | 'active' | 'pending'

export interface ConceptIssue { code: string; severity: 'error' | 'warning'; message: string }
export interface ConceptChecks {
  passed: boolean
  errors: number
  warnings: number
  issues: ConceptIssue[]
  browser?: { passed: boolean; errors: number; warnings: number; issues: ConceptIssue[] } | null
}
export interface ConceptSummary {
  version_id: string
  version_no: number
  key: string
  name: string
  rationale: string
  direction: string
  source: 'model' | 'fallback'
  checks: ConceptChecks
}
export interface GenerationStatus {
  id: string
  site_id: string
  status: 'running' | 'completed' | 'failed'
  stage: string
  stages: Array<{ key: string; at: string }>
  all_stages: string[]
  error: { code: string; message: string } | null
  result: { concepts: ConceptSummary[]; restaurant: string; menu_items: number; browser_checks: string } | null
}
export interface StartResponse { success: boolean; site_id: string; generation_id: string; stages: string[] }

export interface ConceptIntake {
  description: string
  business_name?: string
  whatsapp_number?: string
  location_address?: string
  opening_hours?: string
}

/** What each real backend stage is called on screen. */
export const STAGE_LABELS: Record<StageKey, { title: string; detail: string }> = {
  reading: { title: 'Membaca maklumat restoran', detail: 'Nama, menu, harga, nombor WhatsApp dan alamat diambil daripada penerangan anda.' },
  brief: { title: 'Menulis ringkasan kreatif', detail: 'Satu ringkasan tentang restoran anda yang dikongsi oleh ketiga-tiga konsep.' },
  concepts: { title: 'Mereka tiga konsep', detail: 'Tiga arah reka bentuk berbeza disediakan serentak.' },
  checking: { title: 'Menyemak setiap konsep', detail: 'Harga, pautan pesanan dan kandungan disemak dengan maklumat anda.' },
  previews: { title: 'Menguji paparan telefon dan desktop', detail: 'Setiap konsep dibuka dalam pelayar sebenar.' },
  saving: { title: 'Menyimpan versi', detail: 'Setiap konsep disimpan sebagai versi yang boleh dipilih.' },
}

export const MIN_DESCRIPTION = 30
export const MAX_DESCRIPTION = 5000

/** Why the form cannot be submitted yet, or null when it can. */
export function intakeProblem(intake: ConceptIntake): string | null {
  const text = intake.description.trim()
  if (text.length < MIN_DESCRIPTION) return 'Ceritakan sedikit lagi tentang restoran anda (sekurang-kurangnya beberapa ayat).'
  if (text.length > MAX_DESCRIPTION) return `Penerangan terlalu panjang (maksimum ${MAX_DESCRIPTION} aksara).`
  return null
}

/** Only the fields the merchant filled in; blanks are not sent. */
export function intakePayload(intake: ConceptIntake): Record<string, string> {
  const out: Record<string, string> = { description: intake.description.trim() }
  for (const key of ['business_name', 'whatsapp_number', 'location_address', 'opening_hours'] as const) {
    const value = (intake[key] || '').trim()
    if (value) out[key] = value
  }
  return out
}

/**
 * The state of every stage, from what the backend has reported so far.
 * A stage is done once a later one has started (or the run completed);
 * there are no percentages because the backend does not report any.
 */
export function stageStates(all: string[], status: Pick<GenerationStatus, 'status' | 'stages'> | null): Array<{ key: string; state: StageState }> {
  const reached = new Set((status?.stages || []).map(s => s.key))
  const completed = status?.status === 'completed'
  const last = status?.stages?.length ? status.stages[status.stages.length - 1].key : null
  return all.map(key => {
    if (completed) return { key, state: 'done' as StageState }
    if (key === last && status?.status === 'running') return { key, state: 'active' as StageState }
    if (reached.has(key)) return { key, state: 'done' as StageState }
    return { key, state: 'pending' as StageState }
  })
}

export function shouldKeepPolling(status: GenerationStatus | null, startedAt: number, now: number): boolean {
  if (now - startedAt > POLL_HARD_CAP_MS) return false
  return !status || status.status === 'running'
}

/** One line under a concept's name: what the checks found. */
export function checkSummary(checks: ConceptChecks | undefined): { tone: 'ok' | 'warn' | 'error'; text: string } {
  if (!checks) return { tone: 'warn', text: 'Belum disemak' }
  const errors = checks.errors + (checks.browser?.errors || 0)
  const warnings = checks.warnings + (checks.browser?.warnings || 0)
  if (errors > 0) return { tone: 'error', text: `${errors} masalah perlu dibaiki` }
  if (warnings > 0) return { tone: 'warn', text: `Lulus semakan, ${warnings} nota` }
  return { tone: 'ok', text: 'Lulus semua semakan' }
}

export type Device = 'mobile' | 'tablet' | 'desktop'
export const DEVICE_WIDTHS: Record<Device, number> = { mobile: 390, tablet: 768, desktop: 1440 }

/** Scale that fits a device-width frame into the space available. */
export function frameScale(device: Device, available: number): number {
  const width = DEVICE_WIDTHS[device]
  if (!available || available >= width) return 1
  return Math.max(0.2, Math.floor((available / width) * 1000) / 1000)
}

export class SiteDocumentsError extends Error {
  code: string
  status: number
  constructor(code: string, message: string, status: number) {
    super(message)
    this.code = code
    this.status = status
  }
}

/** The message to show for a failed request; never a raw server dump. */
export function errorFrom(status: number, body: unknown): SiteDocumentsError {
  const data = (body && typeof body === 'object' ? body : {}) as Record<string, unknown>
  const detail = (data.detail && typeof data.detail === 'object' ? data.detail : {}) as Record<string, unknown>
  const code = String(data.error || detail.error || (status === 401 ? 'unauthorized' : 'request_failed'))
  const message = String(
    data.message || detail.message ||
    (status === 401 || status === 403 ? 'Sila log masuk semula.' :
      status === 422 ? 'Sila semak semula maklumat yang diisi.' :
        status === 404 ? 'Tidak dijumpai.' : 'Permintaan tidak berjaya. Sila cuba lagi.')
  )
  return new SiteDocumentsError(code, message, status)
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = await getApiAuthToken()
  if (!token) throw new SiteDocumentsError('unauthorized', 'Sila log masuk semula.', 401)
  const response = await fetch(`${SITE_DOCUMENTS_API}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...(init.headers || {}) },
  })
  let body: unknown = null
  try { body = await response.json() } catch { body = null }
  if (!response.ok) throw errorFrom(response.status, body)
  return body as T
}

export const startConcepts = (intake: ConceptIntake) =>
  request<StartResponse>('/generate', { method: 'POST', body: JSON.stringify(intakePayload(intake)) })
export const getGeneration = (id: string) => request<GenerationStatus>(`/generations/${encodeURIComponent(id)}`)
export const getPreviewHtml = (siteId: string, versionId: string) =>
  request<{ version_id: string; html: string }>(`/${encodeURIComponent(siteId)}/versions/${encodeURIComponent(versionId)}/preview`)
export const selectVersion = (siteId: string, versionId: string) =>
  request<{ success: boolean; site: { id: string; selected_version_id: string; status: string } }>(
    `/${encodeURIComponent(siteId)}/select`, { method: 'POST', body: JSON.stringify({ version_id: versionId }) })
