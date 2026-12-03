import { describe, expect, it } from 'vitest'
import { emptyTestimonialRow, promoForRequest, testimonialsForRequest, TESTIMONIAL_MAX_ROWS } from './socialProof'

describe('testimonialsForRequest', () => {
  it('drops blank rows and tidies whitespace', () => {
    const rows = [
      emptyTestimonialRow(),
      { text: '  Sambal dia\n memang padu  ', name: ' Kak Ana ', rating: '5' },
      { text: 'ok', name: 'Terlalu pendek', rating: '' },
    ]
    expect(testimonialsForRequest(rows)).toEqual([{ text: 'Sambal dia memang padu', name: 'Kak Ana', rating: 5 }])
  })

  it('sends no rating and no name the merchant did not give', () => {
    expect(testimonialsForRequest([{ text: 'Servis laju', name: '', rating: '' }])).toEqual([{ text: 'Servis laju' }])
    expect(testimonialsForRequest([{ text: 'Servis laju', name: '', rating: '9' }])).toEqual([{ text: 'Servis laju' }])
  })

  it('never sends a quote too long to be shown whole', () => {
    expect(testimonialsForRequest([{ text: 'a'.repeat(321), name: 'A', rating: '' }])).toEqual([])
  })

  it('keeps at most six', () => {
    const rows = Array.from({ length: 9 }, (_, i) => ({ text: `Testimoni nombor ${i}`, name: '', rating: '' }))
    expect(testimonialsForRequest(rows)).toHaveLength(TESTIMONIAL_MAX_ROWS)
  })
})

describe('promoForRequest', () => {
  it('is undefined when empty', () => {
    expect(promoForRequest('   ')).toBeUndefined()
  })
  it('tidies whitespace', () => {
    expect(promoForRequest(' Beli 2 set,\n percuma 1 air ')).toBe('Beli 2 set, percuma 1 air')
  })
})
