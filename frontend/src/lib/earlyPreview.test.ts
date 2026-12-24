import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { imagesLateText, previewBannerText, readEarlyPreview, readImagesLate, stillBuildingMessage, watchLateImages } from './earlyPreview'

const PAGE = `<html><body>${'<section>Kedai Ali</section>'.repeat(20)}</body></html>`

describe('early preview of a build that is still running', () => {
  it('is read from a processing status answer', () => {
    const p = readEarlyPreview({ status: 'processing', preview_html: PAGE, preview: { ready: true, images_pending: 5 } })
    expect(p).toEqual({ html: PAGE, imagesPending: 5 })
  })

  it('is not taken from a finished, failed or empty answer', () => {
    expect(readEarlyPreview({ status: 'completed', preview_html: PAGE })).toBeNull()
    expect(readEarlyPreview({ status: 'failed', preview_html: PAGE })).toBeNull()
    expect(readEarlyPreview({ status: 'processing' })).toBeNull()
    expect(readEarlyPreview({ status: 'processing', preview_html: '<html></html>' })).toBeNull()
    expect(readEarlyPreview(null)).toBeNull()
  })

  it('tolerates a missing or odd picture count', () => {
    expect(readEarlyPreview({ status: 'processing', preview_html: PAGE })?.imagesPending).toBe(0)
    expect(readEarlyPreview({ status: 'processing', preview_html: PAGE, preview: { images_pending: 'x' } })?.imagesPending).toBe(0)
  })

  it('says in the chosen language that pictures are still coming and publishing waits', () => {
    const ms = previewBannerText('ms', 4)
    expect(ms.title).toBe('Pratonton awal')
    expect(ms.body).toContain('4 gambar masih sedang dijana')
    expect(ms.body).toContain('terbitkan sebaik sahaja')
    const en = previewBannerText('en', 1)
    expect(en.body).toContain('1 picture is still being made')
    expect(previewBannerText('en', 3).body).toContain('3 pictures are still being made')
    expect(previewBannerText('ms', 0).body).toContain('Gambar masih sedang dijana')
  })
})

describe('pictures added after the build', () => {
  it('are counted only on a completed job', () => {
    expect(readImagesLate({ status: 'completed', images_late: 2 })).toBe(2)
    expect(readImagesLate({ status: 'processing', images_late: 2 })).toBe(0)
    expect(readImagesLate({ status: 'completed' })).toBe(0)
  })

  it('are announced in the chosen language', () => {
    expect(imagesLateText('ms', 2)).toContain('2 gambar lagi akan ditambah')
    expect(imagesLateText('en', 1)).toContain('1 more picture will be added')
  })
})

describe('a different site started while one is still building', () => {
  it('shows the server message, not the first job', () => {
    expect(stillBuildingMessage({ error: 'build_in_progress', message: 'Satu laman "Kedai Ali" masih sedang dibina.' }, 'ms'))
      .toBe('Satu laman "Kedai Ali" masih sedang dibina.')
    expect(stillBuildingMessage({ error: 'build_in_progress' }, 'en')).toContain('still being built')
    expect(stillBuildingMessage({ error: 'build_in_progress' }, 'ms')).toContain('masih sedang dibina')
  })

  it('is not triggered by other errors', () => {
    expect(stillBuildingMessage({ error: 'rate_limited', message: 'x' }, 'ms')).toBeNull()
    expect(stillBuildingMessage(null, 'ms')).toBeNull()
  })
})

describe('the page after the build, while late pictures arrive', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('hands over the page each time more pictures are on it, then stops', async () => {
    const answers = [
      { status: 'completed', html: '<html>one</html>', images_late: 3 },
      { status: 'completed', html: '<html>two</html>', images_late: 2 },
      { status: 'completed', html: '<html>two</html>', images_late: 2 },   // nothing new
      { status: 'completed', html: '<html>four</html>' },                  // the last ones are in
      { status: 'completed', html: '<html>never asked</html>' },
    ]
    const fetchStatus = vi.fn(async () => answers.shift())
    const seen: Array<[string, number]> = []
    watchLateImages({ fetchStatus, onHtml: (html, left) => seen.push([html, left]), initialHtml: '<html>one</html>', intervalMs: 1000 })
    await vi.advanceTimersByTimeAsync(10000)
    expect(seen).toEqual([['<html>two</html>', 2], ['<html>four</html>', 0]])
    expect(fetchStatus).toHaveBeenCalledTimes(4)
  })

  it('survives a failed request and can be stopped', async () => {
    let calls = 0
    const fetchStatus = vi.fn(async () => {
      calls += 1
      if (calls === 1) throw new Error('offline')
      return { status: 'completed', html: '<html>new</html>', images_late: 1 }
    })
    const seen: string[] = []
    const stop = watchLateImages({ fetchStatus, onHtml: html => seen.push(html), intervalMs: 1000 })
    await vi.advanceTimersByTimeAsync(2500)
    expect(seen).toEqual(['<html>new</html>'])
    stop()
    await vi.advanceTimersByTimeAsync(5000)
    expect(fetchStatus).toHaveBeenCalledTimes(2)
  })

  it('stops when the job is gone or time is up', async () => {
    const gone = vi.fn(async () => null)
    watchLateImages({ fetchStatus: gone, onHtml: () => {}, intervalMs: 1000 })
    await vi.advanceTimersByTimeAsync(5000)
    expect(gone).toHaveBeenCalledTimes(1)
    const forever = vi.fn(async () => ({ status: 'completed', html: '<html>x</html>', images_late: 1 }))
    watchLateImages({ fetchStatus: forever, onHtml: () => {}, intervalMs: 1000, maxMs: 3500 })
    await vi.advanceTimersByTimeAsync(20000)
    expect(forever.mock.calls.length).toBeLessThanOrEqual(4)
  })
})

describe('the early preview frame', () => {
  it('shows the page without running its scripts, like the finished preview', async () => {
    const { readFileSync } = await import('node:fs')
    const { resolve } = await import('node:path')
    const source = readFileSync(resolve(__dirname, '../app/create/components/EarlyPreview.tsx'), 'utf-8')
    expect(source).toMatch(/sandbox="allow-same-origin"/)
    expect(source).not.toMatch(/sandbox="[^"]*allow-scripts/)
  })
})
