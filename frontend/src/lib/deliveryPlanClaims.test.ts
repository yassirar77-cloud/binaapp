/**
 * Delivery is sold with the Bisnes plan (RM49). The site must not say the
 * RM5 Permulaan plan includes it.
 *
 * Live test, 25 Dec 2026 (nasi-lemak-mak-jah): the create page offered the
 * delivery switch with no word about plans, an RM5 site went live with a
 * "Pesan Delivery" button, and one FAQ answer said Permulaan "merangkumi
 * satu zon penghantaran dengan troli pesanan". The button is now served
 * only on the plans sold with delivery (backend: can_use_delivery).
 */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, it, expect } from 'vitest'
import { CREATE_TEXT } from './createText'
import { termsBM } from './legal/terms-content-bm'
import { termsEN } from './legal/terms-content-en'

const seoPages = readFileSync(join(__dirname, 'landing', 'seoPages.ts'), 'utf8')
const upgradeModal = readFileSync(join(__dirname, '..', 'components', 'UpgradeModal.tsx'), 'utf8')

describe('what the site says about delivery and plans', () => {
  it('names the plan on the create page delivery switch, in both languages', () => {
    expect(CREATE_TEXT.ms.featDeliverySub).toMatch(/Bisnes/)
    expect(CREATE_TEXT.ms.featDeliverySub).toMatch(/RM\s?49/)
    expect(CREATE_TEXT.en.featDeliverySub).toMatch(/Bisnes/)
    expect(CREATE_TEXT.en.featDeliverySub).toMatch(/RM\s?49/)
  })

  it('does not say Permulaan includes a delivery zone or the order cart', () => {
    expect(seoPages).not.toMatch(/Permulaan merangkumi satu zon/i)
    const sentences = seoPages.split(/(?<=[.!?])\s+/)
    const wrong = sentences.filter(
      (s) => /Permulaan/.test(s) && /(zon penghantaran|troli)/i.test(s) && !/Bisnes/.test(s),
    )
    expect(wrong).toEqual([])
  })

  it('does not list a delivery zone under Starter in the upgrade pop-up', () => {
    const starter = upgradeModal.slice(upgradeModal.indexOf('starter: ['), upgradeModal.indexOf('basic: ['))
    expect(starter).toMatch(/Butang pesanan WhatsApp/)
    expect(starter).not.toMatch(/delivery zone|zon penghantaran|troli/i)
  })

  it('says where delivery ordering comes from', () => {
    expect(seoPages).toMatch(/Butang Pesan Delivery dengan troli pesanan datang dengan pelan Bisnes/)
    expect(seoPages).toMatch(/Pada pelan Permulaan, pelanggan memesan melalui WhatsApp/)
  })

  // The Terms listed "1 zon penghantaran" under Starter after delivery had
  // become a Bisnes (Pro) feature. Removing it is a material change under
  // section 22: a new version, a changelog entry, and at least 30 days
  // between the announcement and the day it takes effect.
  it('does not list a delivery zone under Starter in the Terms, in either language', () => {
    for (const terms of [termsBM, termsEN]) {
      const text = JSON.stringify(terms)
      const row = text.slice(text.indexOf('"tier":"Starter"'), text.indexOf('"tier":"Basic"'))
      expect(row.length).toBeGreaterThan(50)
      expect(row).not.toMatch(/1 zon penghantaran|1 delivery zone/)
      expect(row).toMatch(/WhatsApp/)
      expect(row).toMatch(/Pro/)
    }
  })

  it('records the change as version 3.2 with 30 days of notice', () => {
    for (const terms of [termsBM, termsEN]) {
      expect(terms.version).toBe('3.2')
      expect(terms.changelog[0].version).toBe('3.2')
      expect(terms.changelog[0].changes[0]).toMatch(/^MATERIAL/)
      expect(terms.changelog[1].version).toBe('3.1')
    }
    expect(termsBM.effectiveDate).toBe('1 Februari 2027')
    expect(termsEN.effectiveDate).toBe('1 February 2027')
    const announced = Date.UTC(2026, 11, 25)
    const effective = Date.UTC(2027, 1, 1)
    expect((effective - announced) / 86400000).toBeGreaterThanOrEqual(30)
  })
})
