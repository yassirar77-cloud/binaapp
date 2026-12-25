// @vitest-environment jsdom
/**
 * The dashboard mounts usePlanFeatures in several components at once. Each
 * used to send its own GET /subscription/usage (0.5-1.5 s each on the
 * server) because the cache only held finished answers.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'

vi.mock('@/lib/supabase', () => ({ getStoredToken: vi.fn(() => 'token') }))

function usageResponse(limit: number) {
  return {
    ok: true,
    json: async () => ({ plan: { name: 'pro' }, usage: { riders: { limit, unlimited: false, addon_credits: 0 } } }),
  }
}

async function load() {
  vi.resetModules() // the hook keeps a module-level cache
  const { usePlanFeatures } = await import('./usePlanFeatures')
  function Probe({ id }: { id: string }) {
    const { hasRiderFeatures, planName } = usePlanFeatures()
    return <div data-testid={id}>{`${String(hasRiderFeatures)}:${String(planName)}`}</div>
  }
  return Probe
}

describe('usePlanFeatures', () => {
  let fetchMock: ReturnType<typeof vi.fn>

  beforeEach(() => {
    fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
  })
  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
  })

  it('sends one request for components that mount together', async () => {
    fetchMock.mockResolvedValue(usageResponse(10))
    const Probe = await load()
    render(
      <>
        <Probe id="a" />
        <Probe id="b" />
        <Probe id="c" />
      </>
    )
    await waitFor(() => expect(screen.getByTestId('c').textContent).toBe('true:pro'))
    expect(screen.getByTestId('a').textContent).toBe('true:pro')
    expect(screen.getByTestId('b').textContent).toBe('true:pro')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('answers a later mount from the cache', async () => {
    fetchMock.mockResolvedValue(usageResponse(0))
    const Probe = await load()
    const first = render(<Probe id="a" />)
    await waitFor(() => expect(screen.getByTestId('a').textContent).toBe('false:pro'))
    first.unmount()
    render(<Probe id="b" />)
    expect(screen.getByTestId('b').textContent).toBe('false:pro')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('does not remember a failed attempt', async () => {
    fetchMock.mockResolvedValueOnce({ ok: false }).mockResolvedValue(usageResponse(10))
    const Probe = await load()
    const first = render(<Probe id="a" />)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    await new Promise((r) => setTimeout(r, 0))
    expect(screen.getByTestId('a').textContent).toBe('null:null') // unknown: UI stays unlocked
    first.unmount()
    render(<Probe id="b" />)
    await waitFor(() => expect(screen.getByTestId('b').textContent).toBe('true:pro'))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})
