import { describe, it, expect } from 'vitest'
import {
  FULL_BUILD_STAGES, PREVIEW_BUILD_STAGES, buildSteps, clampProgress, currentStage, formatElapsed,
} from './buildProgress'

describe('stage tables', () => {
  it.each([['full', FULL_BUILD_STAGES], ['previews', PREVIEW_BUILD_STAGES]] as const)(
    '%s: starts at 0, rises, ends with ready at 100, no step twice', (_name, stages) => {
      expect(stages[0].from).toBe(0)
      expect(stages[stages.length - 1]).toEqual({ id: 'ready', from: 100 })
      for (let i = 1; i < stages.length; i++) expect(stages[i].from).toBeGreaterThan(stages[i - 1].from)
      expect(new Set(stages.map(s => s.id)).size).toBe(stages.length)
    })
})

describe('currentStage follows the backend, not a clock', () => {
  it('full build: the values the backend writes', () => {
    const at = (p: number) => currentStage(p, 'full')
    expect(at(0)).toBe('brief')
    expect(at(20)).toBe('brief')      // job started
    expect(at(25)).toBe('photos')     // "Starting website generation" → pictures
    expect(at(31)).toBe('photos')     // "AI image 2/6 ready"
    expect(at(45)).toBe('design')     // "AI images generated"
    expect(at(48)).toBe('design')     // "Designer writing the plan"
    expect(at(50)).toBe('writing')    // "Generating website HTML"
    expect(at(75)).toBe('writing')    // "Processing generated HTML"
    expect(at(78)).toBe('polish')     // "Polishing the copy"
    expect(at(80)).toBe('polish')     // "Polishing the styling"
    expect(at(85)).toBe('check')      // "Checking the page against your brief"
    expect(at(93)).toBe('check')      // phone-screen check
    expect(at(99)).toBe('check')
    expect(at(100)).toBe('ready')
  })

  it('three previews: the values the backend writes', () => {
    const at = (p: number) => currentStage(p, 'previews')
    expect(at(20)).toBe('brief')
    expect(at(40)).toBe('plans')      // "Designer writing three plans"
    expect(at(45)).toBe('previews')   // "Building preview 1 of 3"
    expect(at(80)).toBe('previews')
    expect(at(100)).toBe('ready')
  })

  it('the same number always gives the same step (no time input at all)', () => {
    expect(currentStage.length).toBeLessThanOrEqual(2)
    expect(currentStage(60)).toBe(currentStage(60))
  })

  it('odd input is treated as "not started", never as progress', () => {
    for (const bad of [undefined, null, NaN, 'fifty', -5, {}]) expect(currentStage(bad), String(bad)).toBe('brief')
    expect(clampProgress(250)).toBe(100)
    expect(clampProgress(49.6)).toBe(50)
  })
})

describe('buildSteps', () => {
  it('marks what is finished, what is running and what is still to come', () => {
    expect(buildSteps(60, 'full').map(s => `${s.id}:${s.state}`)).toEqual([
      'brief:done', 'photos:done', 'design:done', 'writing:active', 'polish:todo', 'check:todo', 'ready:todo',
    ])
  })

  it('nothing is ticked before the backend reports it', () => {
    expect(buildSteps(0, 'full').filter(s => s.state === 'done')).toEqual([])
    expect(buildSteps(0, 'full')[0]).toEqual({ id: 'brief', state: 'active' })
  })

  it('everything is done only at 100', () => {
    expect(buildSteps(99, 'full').at(-1)).toEqual({ id: 'ready', state: 'todo' })
    expect(buildSteps(100, 'full').every(s => s.state === 'done')).toBe(true)
    expect(buildSteps(100, 'previews').every(s => s.state === 'done')).toBe(true)
  })
})

describe('formatElapsed', () => {
  it('reads like a stopwatch', () => {
    expect(formatElapsed(0)).toBe('0:00')
    expect(formatElapsed(7_400)).toBe('0:07')
    expect(formatElapsed(272_000)).toBe('4:32')
    expect(formatElapsed(3_725_000)).toBe('1:02:05')
    expect(formatElapsed(-50)).toBe('0:00')
    expect(formatElapsed(NaN)).toBe('0:00')
  })
})
