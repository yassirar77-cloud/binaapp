import { describe, expect, it } from 'vitest'
import {
  POLL_HARD_CAP_MS, STAGE_LABELS, checkSummary, errorFrom, frameScale, intakePayload, intakeProblem, shouldKeepPolling, stageStates,
  type GenerationStatus,
} from './siteDocuments'

const ALL = ['reading', 'brief', 'concepts', 'checking', 'previews', 'saving']

function status(over: Partial<GenerationStatus>): GenerationStatus {
  return { id: 'g', site_id: 's', status: 'running', stage: 'queued', stages: [], all_stages: ALL, error: null, result: null, ...over }
}

describe('intake', () => {
  it('needs a real description', () => {
    expect(intakeProblem({ description: 'kedai makan' })).toBeTruthy()
    expect(intakeProblem({ description: 'x'.repeat(5001) })).toBeTruthy()
    expect(intakeProblem({ description: 'Restoran Haji Ali Maju di Shah Alam, roti canai RM1.50 dan teh tarik RM2.50.' })).toBeNull()
  })

  it('sends only what the merchant filled in', () => {
    expect(intakePayload({ description: '  Restoran kami  ', business_name: ' ', whatsapp_number: '019-274 5521' }))
      .toEqual({ description: 'Restoran kami', whatsapp_number: '019-274 5521' })
  })
})

describe('stages', () => {
  it('has wording for every stage the backend reports', () => {
    for (const key of ALL) expect(STAGE_LABELS[key as keyof typeof STAGE_LABELS].title).toBeTruthy()
  })

  it('shows nothing as started before the first report', () => {
    expect(stageStates(ALL, null).every(s => s.state === 'pending')).toBe(true)
  })

  it('marks the latest reported stage active and earlier ones done', () => {
    const states = stageStates(ALL, status({ stages: [{ key: 'reading', at: '' }, { key: 'brief', at: '' }, { key: 'concepts', at: '' }] }))
    expect(states.map(s => s.state)).toEqual(['done', 'done', 'active', 'pending', 'pending', 'pending'])
  })

  it('marks everything done only when the run completed', () => {
    expect(stageStates(ALL, status({ status: 'completed', stages: ALL.map(key => ({ key, at: '' })) })).every(s => s.state === 'done')).toBe(true)
  })

  it('does not show a stage as active after a failure', () => {
    const states = stageStates(ALL, status({ status: 'failed', stages: [{ key: 'reading', at: '' }] }))
    expect(states.some(s => s.state === 'active')).toBe(false)
  })
})

describe('polling', () => {
  it('continues while running and stops when finished or too long', () => {
    expect(shouldKeepPolling(null, 0, 1000)).toBe(true)
    expect(shouldKeepPolling(status({ status: 'running' }), 0, 1000)).toBe(true)
    expect(shouldKeepPolling(status({ status: 'completed' }), 0, 1000)).toBe(false)
    expect(shouldKeepPolling(status({ status: 'failed' }), 0, 1000)).toBe(false)
    expect(shouldKeepPolling(status({ status: 'running' }), 0, POLL_HARD_CAP_MS + 1)).toBe(false)
  })
})

describe('check summary', () => {
  it('reports errors before warnings, including the browser checks', () => {
    expect(checkSummary(undefined).tone).toBe('warn')
    expect(checkSummary({ passed: true, errors: 0, warnings: 0, issues: [] }).tone).toBe('ok')
    expect(checkSummary({ passed: true, errors: 0, warnings: 2, issues: [] }).tone).toBe('warn')
    expect(checkSummary({ passed: true, errors: 0, warnings: 0, issues: [], browser: { passed: false, errors: 1, warnings: 0, issues: [] } }).tone).toBe('error')
  })
})

describe('preview frame', () => {
  it('never upscales and fits a wide frame into a narrow column', () => {
    expect(frameScale('mobile', 800)).toBe(1)
    expect(frameScale('desktop', 720)).toBe(0.5)
    expect(frameScale('desktop', 0)).toBe(1)
    expect(frameScale('desktop', 100)).toBe(0.2)
  })
})

describe('errors', () => {
  it('prefers the server message and never dumps the body', () => {
    expect(errorFrom(429, { error: 'plan_limit_reached', message: 'Had dicapai.' }).message).toBe('Had dicapai.')
    expect(errorFrom(503, { detail: { error: 'site_documents_unavailable', message: 'Tidak tersedia.' } }).code).toBe('site_documents_unavailable')
    expect(errorFrom(401, null).message).toBe('Sila log masuk semula.')
    expect(errorFrom(500, '<html>stack trace</html>').message).toBe('Permintaan tidak berjaya. Sila cuba lagi.')
  })
})
