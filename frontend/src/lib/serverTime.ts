/**
 * Server times are UTC, but some arrive without an offset, and browsers read
 * those as local time (8 hours off in Malaysia). Treat a missing offset as UTC.
 */
export function parseServerTime(value: string): Date {
  const hasTime = /\d[T ]\d{2}:\d{2}/.test(value)
  const hasOffset = /(Z|[+-]\d{2}(:?\d{2})?)$/i.test(value)
  return new Date(hasTime && !hasOffset ? `${value.replace(' ', 'T')}Z` : value)
}
