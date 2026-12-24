/**
 * The website build a merchant started on /create, remembered across a
 * reload.
 *
 * A build takes 9–15 minutes. On a phone the merchant switches back to
 * TikTok or WhatsApp meanwhile, and the in-app browser often discards the
 * tab. The job id used to live only in component state, so they came back
 * to an empty form, and a free account is not shown its unpublished draft
 * anywhere else. The id is kept here until the site is published, the
 * build fails, or the merchant starts over, and the page resumes it.
 */

export const PENDING_GENERATION_KEY = 'binaapp_pending_generation'

/** After this, a remembered build is dropped rather than resumed. */
export const PENDING_GENERATION_MAX_AGE_MS = 24 * 60 * 60 * 1000

export interface PendingGeneration {
  jobId: string
  userId: string
  startedAt: number
  businessName?: string
  description?: string
  businessType?: string
  /** Which build it is: the full site, or the quick design previews. The
   *  progress steps differ (lib/buildProgress.ts). */
  kind?: 'full' | 'previews'
}

type StorageLike = { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void }

function storage(): StorageLike | null {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null
    return window.localStorage
  } catch {
    return null
  }
}

export function savePendingGeneration(
  pending: PendingGeneration,
  store: StorageLike | null = storage(),
): void {
  if (!store || !pending.jobId || !pending.userId) return
  try {
    store.setItem(PENDING_GENERATION_KEY, JSON.stringify(pending))
  } catch { /* storage full / private mode: the build still runs */ }
}

/** The remembered build for this user, or null. Drops one that belongs to
 *  someone else (shared phone) or is too old. */
export function loadPendingGeneration(
  userId: string | null | undefined,
  now: number = Date.now(),
  store: StorageLike | null = storage(),
): PendingGeneration | null {
  if (!store || !userId) return null
  try {
    const raw = store.getItem(PENDING_GENERATION_KEY)
    if (!raw) return null
    const p = JSON.parse(raw) as Partial<PendingGeneration> | null
    if (!p || typeof p.jobId !== 'string' || !p.jobId || typeof p.userId !== 'string') return null
    if (p.userId !== userId) return null
    const startedAt = typeof p.startedAt === 'number' ? p.startedAt : 0
    if (now - startedAt > PENDING_GENERATION_MAX_AGE_MS) {
      store.removeItem(PENDING_GENERATION_KEY)
      return null
    }
    return {
      jobId: p.jobId,
      userId: p.userId,
      startedAt,
      businessName: typeof p.businessName === 'string' ? p.businessName : undefined,
      description: typeof p.description === 'string' ? p.description : undefined,
      businessType: typeof p.businessType === 'string' ? p.businessType : undefined,
      kind: p.kind === 'previews' || p.kind === 'full' ? p.kind : undefined,
    }
  } catch {
    return null
  }
}

export function clearPendingGeneration(store: StorageLike | null = storage()): void {
  try {
    store?.removeItem(PENDING_GENERATION_KEY)
  } catch { /* ignore */ }
}
