import { describe, it, expect } from 'vitest'
import { parseServerTime } from './serverTime'

describe('parseServerTime', () => {
  it.each([
    '2026-12-22T16:31:00',
    '2026-12-22T16:31:00.000000',
    '2026-12-22 16:31:00',
    '2026-12-22T16:31:00Z',
    '2026-12-22T16:31:00+00:00',
    '2026-12-23T00:31:00+08:00',
  ])('reads %s as the same moment', (value) => {
    expect(parseServerTime(value).toISOString()).toBe('2026-12-22T16:31:00.000Z')
  })
})
