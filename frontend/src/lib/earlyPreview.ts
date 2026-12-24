/**
 * The preview of a site that is still being built.
 *
 * Pictures are the slow part of a build (about a minute each). The server
 * now hands out the page as soon as the layout and the words are ready,
 * with tidy placeholders where the pictures will go:
 *
 *   GET /api/generate/status/{job}  while status is "processing"
 *     preview_html   the page, to look at
 *     preview        { ready, images_pending, seconds }
 *   and once "completed"
 *     images_late    pictures still being drawn; they are added to the
 *                    draft and to the live page when they arrive
 *
 * A preview is never publishable: the page offers Publish only once the
 * job is completed, and the server refuses a page that still carries a
 * placeholder (409 images_still_generating).
 */

export interface EarlyPreview {
  html: string
  imagesPending: number
}

export type Lang = 'ms' | 'en'

/** The preview carried by a status answer, or null. */
export function readEarlyPreview(status: unknown): EarlyPreview | null {
  if (!status || typeof status !== 'object') return null
  const s = status as Record<string, unknown>
  if (s.status !== 'processing') return null
  const html = s.preview_html
  if (typeof html !== 'string' || html.length < 200) return null
  const info = (s.preview && typeof s.preview === 'object' ? s.preview : {}) as Record<string, unknown>
  const pending = Number(info.images_pending)
  return { html, imagesPending: Number.isFinite(pending) && pending > 0 ? Math.floor(pending) : 0 }
}

/** Pictures that will still be added to a finished page. */
export function readImagesLate(status: unknown): number {
  if (!status || typeof status !== 'object') return 0
  const s = status as Record<string, unknown>
  const n = Number(s.images_late)
  return s.status === 'completed' && Number.isFinite(n) && n > 0 ? Math.floor(n) : 0
}

export function previewBannerText(lang: Lang, imagesPending: number): { title: string; body: string } {
  if (lang === 'en') {
    return {
      title: 'Early preview',
      body: imagesPending > 0
        ? `The layout and text are ready. ${imagesPending} picture${imagesPending === 1 ? ' is' : 's are'} still being made. You can publish as soon as they are done.`
        : 'The layout and text are ready. The pictures are still being made. You can publish as soon as they are done.',
    }
  }
  return {
    title: 'Pratonton awal',
    body: imagesPending > 0
      ? `Susun atur dan teks sudah siap. ${imagesPending} gambar masih sedang dijana. Anda boleh terbitkan sebaik sahaja semuanya siap.`
      : 'Susun atur dan teks sudah siap. Gambar masih sedang dijana. Anda boleh terbitkan sebaik sahaja semuanya siap.',
  }
}

export function imagesLateText(lang: Lang, count: number): string {
  if (lang === 'en') {
    return `${count} more picture${count === 1 ? '' : 's'} will be added to your site automatically in a few minutes. You do not need to wait.`
  }
  return `${count} gambar lagi akan ditambah ke laman anda secara automatik dalam beberapa minit. Anda tidak perlu menunggu.`
}

/**
 * The server's answer when a different site is started while one is still
 * building (409 build_in_progress): it used to hand back the first job as
 * if it were the new one.
 */
export function stillBuildingMessage(error: unknown, lang: Lang): string | null {
  if (!error || typeof error !== 'object') return null
  const e = error as Record<string, unknown>
  if (e.error !== 'build_in_progress') return null
  if (typeof e.message === 'string' && e.message.trim()) return e.message
  return lang === 'en'
    ? 'One site is still being built. Please wait for it to finish, then start the next one.'
    : 'Satu laman masih sedang dibina. Sila tunggu sehingga ia siap, kemudian mulakan laman seterusnya.'
}

/**
 * After a build finished with pictures still being drawn: ask the server
 * now and then, and hand over the page each time more pictures are on it.
 * Stops when none is left, when the job is gone, or after `maxMs`.
 * Returns the function that stops it.
 */
export function watchLateImages(opts: {
  fetchStatus: () => Promise<unknown>
  onHtml: (html: string, imagesLeft: number) => void
  initialHtml?: string
  intervalMs?: number
  maxMs?: number
}): () => void {
  const interval = opts.intervalMs ?? 15000
  const stopAt = Date.now() + (opts.maxMs ?? 65 * 60 * 1000)
  let last = opts.initialHtml ?? ''
  let stopped = false
  let timer: ReturnType<typeof setTimeout> | null = null

  const tick = async () => {
    if (stopped) return
    let left = 0
    let gone = false
    try {
      const data = (await opts.fetchStatus()) as Record<string, unknown> | null
      if (stopped) return
      if (!data || data.status !== 'completed') {
        gone = true
      } else {
        const n = Number(data.images_late)
        left = Number.isFinite(n) && n > 0 ? Math.floor(n) : 0
        const html = typeof data.html === 'string' ? data.html : ''
        if (html && html !== last) {
          last = html
          opts.onHtml(html, left)
        }
      }
    } catch {
      left = 1 // a failed request is not the end: try again
    }
    if (stopped || gone || left <= 0 || Date.now() >= stopAt) {
      stopped = true
      return
    }
    timer = setTimeout(tick, interval)
  }

  timer = setTimeout(tick, interval)
  return () => {
    stopped = true
    if (timer) clearTimeout(timer)
  }
}
