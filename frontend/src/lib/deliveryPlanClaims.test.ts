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
})
