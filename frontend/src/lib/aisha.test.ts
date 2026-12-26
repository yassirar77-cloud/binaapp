import { describe, expect, it } from 'vitest'

import { formatAishaDay, parseTypedMenu } from './aisha'

describe('parseTypedMenu', () => {
  it('reads a name and the price at the end of each line', () => {
    expect(parseTypedMenu('Nasi Lemak 5.50\nTeh Tarik - RM 2,50\nRoti Canai: 1.5\nSet A 2 Ayam 12')).toEqual([
      { name: 'Nasi Lemak', price: '5.50' },
      { name: 'Teh Tarik', price: '2.50' },
      { name: 'Roti Canai', price: '1.5' },
      { name: 'Set A 2 Ayam', price: '12' },
    ])
  })

  it('skips lines without a price', () => {
    expect(parseTypedMenu('MINUMAN\n\nKopi O 2\n7')).toEqual([{ name: 'Kopi O', price: '2' }])
  })
})

describe('formatAishaDay', () => {
  it('writes the day in Malay', () => {
    expect(formatAishaDay('2027-01-26')).toBe('26 Januari 2027')
    expect(formatAishaDay(null)).toBe('')
  })
})
