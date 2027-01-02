/**
 * Admin → Corong (the signup-to-payment funnel).
 *
 * The panel is a thin view over GET /api/v1/admin/funnel; what must not
 * drift is that it sits behind the admin page's own authenticated fetch,
 * names every step the backend counts, and shows counts only.
 */
import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { FUNNEL_EVENTS, GENERATE_OUTCOMES } from '@/lib/funnel'

const panel = readFileSync(resolve(__dirname, 'FunnelPanel.tsx'), 'utf-8')
const page = readFileSync(resolve(__dirname, '../../app/admin/page.tsx'), 'utf-8')

describe('admin funnel view', () => {
  it('is a tab of the admin page and uses its authenticated fetch', () => {
    expect(page).toMatch(/\{ key: 'funnel', label: 'Corong' \}/)
    expect(page).toMatch(/\{activeTab === 'funnel' && <FunnelPanel apiFetch=\{apiFetch\} \/>\}/)
    expect(panel).toContain("apiFetch('/api/v1/admin/funnel?days=30')")
    // no fetch of its own, so no way around the admin token
    expect(panel).not.toMatch(/\bfetch\(/)
  })

  it('has a Malay label for every step that is counted', () => {
    const labels = panel.slice(panel.indexOf('FUNNEL_STEP_LABELS'), panel.indexOf('const label'))
    for (const event of FUNNEL_EVENTS) {
      expect(labels).toMatch(new RegExp(`${event}: '[^']{4,}'`))
    }
  })

  it('has a Malay label for every Generate outcome', () => {
    const labels = panel.slice(panel.indexOf('GENERATE_OUTCOME_LABELS'), panel.indexOf('const label'))
    for (const event of GENERATE_OUTCOMES) {
      expect(labels).toMatch(new RegExp(`${event}: '[^']{4,}'`))
    }
  })

  it('says so when the counts table does not exist yet, instead of showing zeros as fact', () => {
    expect(panel).toMatch(/!data\.available/)
    expect(panel).toContain('079_funnel_daily_counts.sql')
  })

  it('shows the step-to-step conversion and the biggest drop', () => {
    expect(panel).toContain('from_previous_pct')
    expect(panel).toContain('from_first_pct')
    expect(panel).toMatch(/const worst = steps/)
  })
})
