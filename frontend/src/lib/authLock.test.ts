import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { LOCK_WAIT_MS, resilientAuthLock } from './authLock'

/**
 * A small stand-in for the browser's LockManager: one exclusive lock per
 * name, a queue behind it, and the three options the real one honours here
 * (ifAvailable, signal, steal).
 */
function fakeLockManager() {
  type Holder = { reject: (e: unknown) => void }
  const held = new Map<string, Holder>()
  const queues = new Map<string, Array<() => void>>()

  const abortError = () => Object.assign(new Error('aborted'), { name: 'AbortError' })

  const grant = (name: string, cb: (lock: unknown) => unknown) =>
    new Promise((resolve, reject) => {
      const me: Holder = { reject }
      held.set(name, me)
      Promise.resolve()
        .then(() => cb({ name }))
        .then(resolve, reject)
        .finally(() => {
          if (held.get(name) !== me) return
          held.delete(name)
          queues.get(name)?.shift()?.()
        })
    })

  return {
    request(name: string, opts: any, cb: (lock: unknown) => unknown) {
      if (opts.steal) {
        held.get(name)?.reject(abortError())
        held.delete(name)
        return grant(name, cb)
      }
      if (!held.has(name)) return grant(name, cb)
      if (opts.ifAvailable) return Promise.resolve().then(() => cb(null))
      return new Promise((resolve, reject) => {
        const start = () => grant(name, cb).then(resolve, reject)
        const queue = queues.get(name) ?? []
        queues.set(name, queue)
        queue.push(start)
        opts.signal?.addEventListener('abort', () => {
          const i = queue.indexOf(start)
          if (i >= 0) queue.splice(i, 1)
          reject(abortError())
        })
      })
    },
  }
}

/** A holder that never lets go — a tab frozen in the background. */
function holdForever(locks: ReturnType<typeof fakeLockManager>, name: string) {
  locks.request(name, {}, () => new Promise(() => {})).catch(() => {})
}

describe('resilientAuthLock', () => {
  let locks: ReturnType<typeof fakeLockManager>

  beforeEach(() => {
    vi.useFakeTimers()
    locks = fakeLockManager()
    vi.stubGlobal('navigator', { locks })
    vi.spyOn(console, 'warn').mockImplementation(() => {})
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('runs straight away when nobody holds the lock', async () => {
    await expect(resilientAuthLock('k', 10000, async () => 'ok')).resolves.toBe('ok')
  })

  it('runs without a lock where the browser has no LockManager', async () => {
    vi.stubGlobal('navigator', {})
    await expect(resilientAuthLock('k', 10000, async () => 'ok')).resolves.toBe('ok')
  })

  it('takes the lock over when a stuck holder never releases it', async () => {
    holdForever(locks, 'k')
    const fn = vi.fn(async () => 'ok')
    const result = resilientAuthLock('k', 10000, fn)

    await vi.advanceTimersByTimeAsync(LOCK_WAIT_MS - 1)
    expect(fn).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(1)
    await expect(result).resolves.toBe('ok')
    expect(fn).toHaveBeenCalledTimes(1)
  })

  it('still takes over when asked to wait without limit', async () => {
    holdForever(locks, 'k')
    const result = resilientAuthLock('k', -1, async () => 'ok')
    await vi.advanceTimersByTimeAsync(LOCK_WAIT_MS)
    await expect(result).resolves.toBe('ok')
  })

  it('waits its turn behind a holder that is only briefly busy', async () => {
    const order: string[] = []
    const first = resilientAuthLock('k', 10000, async () => {
      await new Promise((r) => setTimeout(r, 500))
      order.push('first')
      return 1
    })
    const second = resilientAuthLock('k', 10000, async () => {
      order.push('second')
      return 2
    })
    await vi.advanceTimersByTimeAsync(500)
    await expect(first).resolves.toBe(1)
    await expect(second).resolves.toBe(2)
    expect(order).toEqual(['first', 'second'])
  })

  it('keeps the result of a slow holder whose lock was taken over', async () => {
    const slow = resilientAuthLock('k', 10000, async () => {
      await new Promise((r) => setTimeout(r, LOCK_WAIT_MS + 2000))
      return 'slow-done'
    })
    const next = resilientAuthLock('k', 10000, async () => 'next-done')

    await vi.advanceTimersByTimeAsync(LOCK_WAIT_MS)
    await expect(next).resolves.toBe('next-done')

    await vi.advanceTimersByTimeAsync(2000)
    await expect(slow).resolves.toBe('slow-done')
  })

  it('tells the background refresh "busy" rather than waiting', async () => {
    holdForever(locks, 'k')
    const fn = vi.fn(async () => 'ok')
    await expect(resilientAuthLock('k', 0, fn)).rejects.toMatchObject({ isAcquireTimeout: true })
    expect(fn).not.toHaveBeenCalled()
  })

  it('passes on an error thrown by the work itself', async () => {
    await expect(
      resilientAuthLock('k', 10000, async () => {
        throw new Error('boom')
      })
    ).rejects.toThrow('boom')
  })
})
