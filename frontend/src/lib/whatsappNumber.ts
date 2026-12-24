/**
 * The WhatsApp number on the create page's first view.
 *
 * A site without a way to reach the shop is useless to its customers, so
 * Generate asks for a number before it starts. The rules mirror the
 * backend's (`normalize_my_phone_digits` in generation_validator.py): a
 * Malaysian number in any spelling, and not an obvious placeholder —
 * "0123456789" on a published site sends customers to a stranger.
 */

const PLACEHOLDERS = new Set([
  '60123456789', '0123456789', '123456789', '601234567890', '60111111111', '60000000000',
  '1234567890', '60123456780', '60112345678', '60198765432', '60123456788',
])

/** Digits in international form ("60123456789"), or '' when it is not a usable number. */
export function normalizeWhatsapp(raw: string | null | undefined): string {
  let digits = String(raw ?? '').replace(/\D/g, '')
  if (!digits) return ''
  if (digits.startsWith('0')) digits = `6${digits}`
  else if (digits.startsWith('1')) digits = `60${digits}`
  if (digits.length < 10 || digits.length > 15) return ''
  if (PLACEHOLDERS.has(digits)) return ''
  const body = digits.startsWith('60') ? digits.slice(2) : digits
  if (new Set(body).size <= 1) return ''
  if ('0123456789'.includes(body) || '9876543210'.includes(body)) return ''
  return digits
}

export type WhatsappProblem = 'empty' | 'invalid' | null

export function whatsappProblem(raw: string | null | undefined): WhatsappProblem {
  if (!String(raw ?? '').trim()) return 'empty'
  return normalizeWhatsapp(raw) ? null : 'invalid'
}
