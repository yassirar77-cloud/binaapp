/**
 * Malaysian phone-number helpers for the customer-facing /order flow.
 *
 * Storage convention (matches chat.py and the existing order flow):
 *   - Malaysian local format, digits only, e.g. `0176119872`
 *     (10 digits; 011 numbers have 11, e.g. `01112345678`)
 *   - The leading `0` IS included
 *   - Country code (+60) is NOT stored — it's a UI affordance only
 *
 * Display convention:
 *   - User types into a field locked with a `+60` prefix
 *   - Digits-as-typed get formatted live: `12-345 6789`
 *   - The `0` prefix is added back when we save / send to the backend
 */

/** Strip every non-digit and trim whitespace. */
export function digitsOnly(raw: string): string {
  return (raw || '').replace(/\D/g, '')
}

/**
 * Turn whatever was typed or pasted into the digits after the `+60`
 * prefix: no country code, no leading 0, no formatting.
 *
 *   `012-345 6789`     → `123456789`
 *   `+60 12-345 6789`  → `123456789`
 *   `011-1234 5678`    → `1112345678`  (011 numbers are one digit longer)
 */
export function normalizeTyped(raw: string): string {
  let d = digitsOnly(raw).replace(/^0+/, '')
  if (d.startsWith('60') && d.length >= 11) d = d.slice(2).replace(/^0+/, '')
  // 01x mobile numbers have 9 digits after the 0, except 011 which has 10.
  const max = d.startsWith('1') && !d.startsWith('11') ? 9 : 10
  return d.slice(0, max)
}

/**
 * Format the digits the user has typed (with NO leading 0 — they're
 * implied by the `+60` prefix in the UI) for live display.
 *
 *   2  → `12`
 *   5  → `12-345`
 *   9  → `12-345 6789`
 *   10 → `11-1234 5678`
 */
export function formatPhoneDisplay(typed: string): string {
  const d = normalizeTyped(typed)
  if (d.length <= 2) return d
  if (d.length <= 5) return `${d.slice(0, 2)}-${d.slice(2)}`
  if (d.length <= 9) return `${d.slice(0, 2)}-${d.slice(2, 5)} ${d.slice(5)}`
  return `${d.slice(0, 2)}-${d.slice(2, 6)} ${d.slice(6)}`
}

/**
 * Convert what the user typed into the storage form `0XXXXXXXXX`.
 */
export function toStorageFormat(typed: string): string {
  return `0${normalizeTyped(typed)}`
}

/**
 * Inverse of `toStorageFormat` — strip the leading 0 from a stored
 * phone so it can be displayed inside the +60-prefixed input.
 */
export function fromStorageFormat(stored: string): string {
  return normalizeTyped(stored)
}

/**
 * A typed phone is complete at 9 digits past the leading 0, or 10 for an
 * 011 number.
 */
export function isValidTyped(typed: string): boolean {
  const d = normalizeTyped(typed)
  return d.startsWith('11') ? d.length === 10 : d.length >= 9
}

/** Initials for the returning-customer avatar — first letters of up to 2 words. */
export function nameInitials(name: string): string {
  return (name || '')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? '')
    .join('')
}
