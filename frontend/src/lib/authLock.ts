/**
 * The lock supabase-js takes around every read of its auth session.
 *
 * supabase-js guards its session with a browser-wide Web Lock so that two
 * tabs don't refresh the same token at once. Every database call from the
 * browser waits for that lock first. The library's own version gives up
 * after 10 seconds and fails the call — without ever sending a request.
 *
 * A phone makes that easy to hit: Chrome freezes a background tab, and a tab
 * frozen while it holds the lock never lets go. The next tab (or the same
 * site reopened after reading a code in the mail app) then waits, times out,
 * and the dashboard says "Failed to load projects" for an account whose data
 * is fine.
 *
 * This version waits a short while and then takes the lock over, which the
 * Web Locks API allows (`steal`). A holder that was only slow keeps its own
 * result; it just stops excluding others.
 */

/** How long to wait for another holder before taking the lock over. */
export const LOCK_WAIT_MS = 3000

type LockFn<R> = () => Promise<R>

class LockUnavailableError extends Error {
  /** supabase-js reads this flag to tell "busy" from a real failure. */
  readonly isAcquireTimeout = true
}

function isAbort(e: unknown): boolean {
  return typeof e === 'object' && e !== null && (e as { name?: string }).name === 'AbortError'
}

export async function resilientAuthLock<R>(
  name: string,
  acquireTimeout: number,
  fn: LockFn<R>
): Promise<R> {
  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined
  if (!locks) return fn()

  // Once fn has started, its result is what the caller gets — even if another
  // tab takes the lock over while it runs (the request then rejects, fn does not).
  let started: Promise<R> | null = null
  const run = () => {
    started = fn()
    return started
  }

  // "Only if it is free right now" — used by the background refresh timer.
  if (acquireTimeout === 0) {
    try {
      return await locks.request(name, { mode: 'exclusive', ifAvailable: true }, (lock) => {
        if (!lock) throw new LockUnavailableError(`Lock "${name}" is held elsewhere`)
        return run()
      })
    } catch (e) {
      if (started && isAbort(e)) return started
      throw e
    }
  }

  const wait =
    acquireTimeout > 0 ? Math.min(acquireTimeout, LOCK_WAIT_MS) : LOCK_WAIT_MS
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), wait)

  try {
    return await locks.request(name, { mode: 'exclusive', signal: controller.signal }, () => {
      clearTimeout(timer)
      return run()
    })
  } catch (e) {
    clearTimeout(timer)
    if (!isAbort(e)) throw e
    if (started) return started
    if (!controller.signal.aborted) throw e
  }

  // Nobody released the lock in time: the holder is stuck. Take it over.
  console.warn(`[Auth] Lock "${name}" not released after ${wait}ms — taking it over`)
  try {
    return await locks.request(name, { mode: 'exclusive', steal: true }, run)
  } catch (e) {
    if (started && isAbort(e)) return started
    throw e
  }
}
