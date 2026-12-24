/**
 * The AI providers table on the privacy policy has screen-reader labels
 * inside its cells. They are absolutely positioned, so unless the
 * scrolling box around the table is their container they sit outside it
 * and the whole page scrolls sideways on a phone (it was 281 px too wide
 * at 390 px).
 */
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

describe('the AI providers table', () => {
  it('keeps its screen-reader labels inside its own scrolling box', () => {
    const source = readFileSync(resolve(__dirname, 'LegalAIVendorTable.tsx'), 'utf-8')
    expect(source).toMatch(/<span className="sr-only">/)
    const wrapper = source.match(/<div className="([^"]*overflow-x-auto[^"]*)"/)
    expect(wrapper).not.toBeNull()
    expect(wrapper![1].split(/\s+/)).toContain('relative')
  })
})
