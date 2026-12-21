import { describe, expect, it } from 'vitest'
import {
  formatPhoneDisplay,
  fromStorageFormat,
  isValidTyped,
  normalizeTyped,
  toStorageFormat,
} from './phone'

describe('customer phone number', () => {
  it('keeps a number typed after the +60 prefix', () => {
    expect(toStorageFormat('123456789')).toBe('0123456789')
  })

  it('does not cut the last digit when the leading 0 is typed', () => {
    expect(toStorageFormat('0123456789')).toBe('0123456789')
  })

  it('does not cut a pasted number that carries the country code', () => {
    expect(toStorageFormat('+60 12-345 6789')).toBe('0123456789')
    expect(toStorageFormat('60111234 5678')).toBe('01112345678')
  })

  it('keeps all the digits of an 011 number', () => {
    expect(normalizeTyped('1112345678')).toBe('1112345678')
    expect(toStorageFormat('011-1234 5678')).toBe('01112345678')
    expect(formatPhoneDisplay('1112345678')).toBe('11-1234 5678')
    expect(fromStorageFormat('01112345678')).toBe('1112345678')
  })

  it('waits for the tenth digit of an 011 number', () => {
    expect(isValidTyped('111234567')).toBe(false)
    expect(isValidTyped('1112345678')).toBe(true)
    expect(isValidTyped('123456789')).toBe(true)
    expect(isValidTyped('12345678')).toBe(false)
  })

  it('stops other mobile numbers at nine digits', () => {
    expect(normalizeTyped('1234567890')).toBe('123456789')
    expect(formatPhoneDisplay('123456789')).toBe('12-345 6789')
  })
})
