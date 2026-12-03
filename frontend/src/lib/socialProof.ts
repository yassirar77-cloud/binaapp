/**
 * Testimonials and the promotion line a merchant types on the create page.
 *
 * Both reach the generated site word for word or not at all: the generator
 * never writes a testimonial, never rates one and never cuts one short. So
 * the limits are enforced here, while the merchant is still typing.
 */

export const TESTIMONIAL_MAX_ROWS = 6
export const TESTIMONIAL_MAX_TEXT = 320
export const TESTIMONIAL_MIN_TEXT = 4
export const TESTIMONIAL_MAX_NAME = 40
export const PROMO_MAX_TEXT = 200

export interface TestimonialRow {
  text: string
  name: string
  /** '' = the merchant gave no rating, so the site shows no stars. */
  rating: string
}

export interface TestimonialPayload {
  text: string
  name?: string
  rating?: number
}

export const emptyTestimonialRow = (): TestimonialRow => ({ text: '', name: '', rating: '' })

const oneLine = (value: string): string => value.replace(/\s+/g, ' ').trim()

/** The rows worth sending: blank rows dropped, whitespace tidied. */
export function testimonialsForRequest(rows: TestimonialRow[]): TestimonialPayload[] {
  const out: TestimonialPayload[] = []
  for (const row of rows || []) {
    const text = oneLine(row?.text || '')
    if (text.length < TESTIMONIAL_MIN_TEXT || text.length > TESTIMONIAL_MAX_TEXT) continue
    const item: TestimonialPayload = { text }
    const name = oneLine(row?.name || '').slice(0, TESTIMONIAL_MAX_NAME)
    if (name) item.name = name
    const rating = Number.parseInt(row?.rating || '', 10)
    if (rating >= 1 && rating <= 5) item.rating = rating
    out.push(item)
    if (out.length >= TESTIMONIAL_MAX_ROWS) break
  }
  return out
}

/** The promotion line, or undefined when the merchant left it empty. */
export function promoForRequest(value: string): string | undefined {
  const text = oneLine(value || '').slice(0, PROMO_MAX_TEXT)
  return text || undefined
}
