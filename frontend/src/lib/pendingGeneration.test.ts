import { describe, expect, it } from 'vitest'
import {
  clearPendingGeneration,
  loadPendingGeneration,
  PENDING_GENERATION_MAX_AGE_MS,
  savePendingGeneration,
} from './pendingGeneration'

function memoryStore() {
  const m = new Map<string, string>()
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
  }
}

describe('remembered website build', () => {
  const now = 1_800_000_000_000

  it('comes back after a reload for the same user', () => {
    const store = memoryStore()
    savePendingGeneration({ jobId: 'job-1', userId: 'u1', startedAt: now, businessName: 'Kedai Ali' }, store)
    expect(loadPendingGeneration('u1', now + 60_000, store)).toMatchObject({
      jobId: 'job-1',
      businessName: 'Kedai Ali',
    })
  })

  it('remembers which kind of build it is, so the right steps are shown on return', () => {
    const store = memoryStore()
    savePendingGeneration({ jobId: 'job-1', userId: 'u1', startedAt: now, kind: 'previews' }, store)
    expect(loadPendingGeneration('u1', now + 1, store)?.kind).toBe('previews')
    savePendingGeneration({ jobId: 'job-2', userId: 'u1', startedAt: now, kind: 'nonsense' as never }, store)
    expect(loadPendingGeneration('u1', now + 1, store)?.kind).toBeUndefined()
  })

  it('is not handed to another account on a shared phone', () => {
    const store = memoryStore()
    savePendingGeneration({ jobId: 'job-1', userId: 'u1', startedAt: now }, store)
    expect(loadPendingGeneration('u2', now, store)).toBeNull()
    expect(loadPendingGeneration(null, now, store)).toBeNull()
  })

  it('is dropped once too old', () => {
    const store = memoryStore()
    savePendingGeneration({ jobId: 'job-1', userId: 'u1', startedAt: now }, store)
    expect(loadPendingGeneration('u1', now + PENDING_GENERATION_MAX_AGE_MS + 1, store)).toBeNull()
    expect(store.getItem('binaapp_pending_generation')).toBeNull()
  })

  it('is forgotten when cleared and survives junk in storage', () => {
    const store = memoryStore()
    savePendingGeneration({ jobId: 'job-1', userId: 'u1', startedAt: now }, store)
    clearPendingGeneration(store)
    expect(loadPendingGeneration('u1', now, store)).toBeNull()
    store.setItem('binaapp_pending_generation', '{not json')
    expect(loadPendingGeneration('u1', now, store)).toBeNull()
  })
})
