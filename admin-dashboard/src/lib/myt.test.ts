/**
 * "Today", "this week" and "this month" in Malaysia time.
 *
 * The dashboard cut its days at midnight UTC, 8 am in Malaysia: a payment
 * at 7 am was shown under yesterday, and on the 1st the month's total
 * still held the last eight hours of the month before.
 */
import { describe, expect, it } from 'vitest'
import { mytDay, mytStartOfDay, mytStartOfMonth, mytStartOfWeek } from './myt'
import { safeSearch } from './search'

const at = (iso: string) => new Date(iso)

describe('Malaysia day boundaries', () => {
  it('7 am in Malaysia belongs to that day, not the day before', () => {
    // 25 Dec 07:00 MYT = 24 Dec 23:00 UTC
    expect(mytStartOfDay(at('2026-12-24T23:00:00Z'))).toBe('2026-12-24T16:00:00.000Z')
    expect(mytDay('2026-12-24T23:00:00Z')).toBe('2026-12-25')
  })

  it('11 pm in Malaysia is still the same day', () => {
    expect(mytStartOfDay(at('2026-12-25T15:00:00Z'))).toBe('2026-12-24T16:00:00.000Z')
    expect(mytDay('2026-12-25T15:59:59Z')).toBe('2026-12-25')
    expect(mytDay('2026-12-25T16:00:00Z')).toBe('2026-12-26')
  })

  it('the week starts on Monday, Malaysia time', () => {
    // Friday 25 Dec 2026 -> Monday 21 Dec 00:00 MYT
    expect(mytStartOfWeek(at('2026-12-25T10:00:00Z'))).toBe('2026-12-20T16:00:00.000Z')
    // Sunday 27 Dec, 01:00 MYT, is still that week
    expect(mytStartOfWeek(at('2026-12-26T17:00:00Z'))).toBe('2026-12-20T16:00:00.000Z')
    // Monday 28 Dec, 00:30 MYT, starts the next
    expect(mytStartOfWeek(at('2026-12-27T16:30:00Z'))).toBe('2026-12-27T16:00:00.000Z')
  })

  it('the month starts on the 1st, Malaysia time', () => {
    // 1 Jan 2027 03:00 MYT = 31 Dec 19:00 UTC
    expect(mytStartOfMonth(at('2026-12-31T19:00:00Z'))).toBe('2026-12-31T16:00:00.000Z')
    expect(mytStartOfMonth(at('2026-12-31T15:00:00Z'))).toBe('2026-11-30T16:00:00.000Z')
  })
})

describe('the search box', () => {
  it('keeps ordinary words', () => {
    expect(safeSearch('  Nasi   Lemak ')).toBe('Nasi Lemak')
    expect(safeSearch('kedai-ikan_2')).toBe('kedai-ikan_2')
  })

  it('removes what would rewrite the database filter', () => {
    const cleaned = safeSearch('x%,phone.ilike.*01*),or(id.neq.0')
    expect(cleaned).not.toMatch(/[,()%*]/)
  })
})
