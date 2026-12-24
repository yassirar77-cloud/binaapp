import { describe, it, expect } from 'vitest'
import { normalizeWhatsapp, whatsappProblem } from './whatsappNumber'

describe('normalizeWhatsapp', () => {
  it('accepts a Malaysian number however it is typed', () => {
    expect(normalizeWhatsapp('017-234 5678')).toBe('60172345678')
    expect(normalizeWhatsapp('+60 17-234 5678')).toBe('60172345678')
    expect(normalizeWhatsapp('60172345678')).toBe('60172345678')
    expect(normalizeWhatsapp('172345678')).toBe('60172345678')
    expect(normalizeWhatsapp('011-2345 6789')).toBe('601123456789')
    expect(normalizeWhatsapp('03-8765 4321')).toBe('60387654321')
  })

  it('refuses what is not a phone number', () => {
    for (const bad of ['', '   ', 'tiada', '12345', '01234', '0'.repeat(20), null, undefined]) {
      expect(normalizeWhatsapp(bad as string), String(bad)).toBe('')
    }
  })

  it('refuses the placeholders the backend refuses', () => {
    for (const fake of ['0123456789', '012-345 6789', '60123456789', '0111111111', '011-1111 1111', '0000000000', '0198765432', '019-876 5432']) {
      expect(normalizeWhatsapp(fake), fake).toBe('')
    }
  })
})

describe('whatsappProblem', () => {
  it('tells an empty box from a wrong number', () => {
    expect(whatsappProblem('')).toBe('empty')
    expect(whatsappProblem('   ')).toBe('empty')
    expect(whatsappProblem('abc')).toBe('invalid')
    expect(whatsappProblem('0123456789')).toBe('invalid')
    expect(whatsappProblem('017-234 5678')).toBeNull()
  })
})
