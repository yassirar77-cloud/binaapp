'use client'

/**
 * What is shown while a site is being built.
 *
 * Every step on this screen is one the backend has really reached: the
 * list comes from lib/buildProgress.ts, which maps the progress number the
 * job reports to a named step. The only thing that moves on a clock is the
 * elapsed time, and that is a clock. No invented steps, no fake code, no
 * promised finish time.
 */
import { useEffect, useState } from 'react'
import { Check } from 'lucide-react'
import { buildSteps, clampProgress, formatElapsed, type BuildKind } from '@/lib/buildProgress'
import type { CreateText } from '@/lib/createText'

interface Props {
  tx: CreateText
  progress: number
  kind: BuildKind
  /** When the build started (ms since epoch); null hides the elapsed time. */
  startedAt: number | null
  businessName?: string
  jobId?: string | null
  staleWarning?: boolean
}

export default function BuildProgress({ tx, progress, kind, startedAt, businessName, jobId, staleWarning }: Props) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(id)
  }, [])

  const pct = clampProgress(progress)
  const steps = buildSteps(pct, kind)
  const name = (businessName || '').trim()
  const title = kind === 'previews' ? tx.buildPreviewsTitle : name ? tx.buildTitleFor(name) : tx.buildTitle

  return (
    <div className="cr-card cr-card-hairline bp" data-testid="build-progress" role="status" aria-live="polite">
      <h3 className="bp-title">{title}</h3>

      <div className="bp-bar" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
        <div className="bp-bar-fill" style={{ width: `${pct}%` }} />
      </div>
      <div className="bp-meta">
        <span className="num">{pct}%</span>
        {startedAt ? (
          <span>{tx.buildElapsed}: <span className="num" data-testid="build-elapsed">{formatElapsed(now - startedAt)}</span></span>
        ) : null}
      </div>

      <ol className="bp-steps">
        {steps.map((step) => (
          <li key={step.id} className={`bp-step ${step.state}`} data-step={step.id} data-state={step.state}>
            <span className="bp-dot" aria-hidden="true">
              {step.state === 'done' ? <Check size={12} strokeWidth={3} /> : null}
            </span>
            <span className="bp-step-label">{tx.buildStage[step.id]}</span>
            <span className="bp-step-state">
              {step.state === 'done' ? tx.buildStepDone : step.state === 'active' ? tx.buildStepActive : tx.buildStepTodo}
            </span>
          </li>
        ))}
      </ol>

      {staleWarning ? <p className="bp-stale">{tx.buildStale}</p> : null}

      <p className="bp-note">{tx.buildExpect}</p>
      <p className="bp-note bp-leave">{kind === 'previews' ? tx.buildLeavePreviews : tx.buildLeave}</p>
      {jobId ? <p className="bp-job">{tx.buildJob}: <span className="num">{jobId.slice(0, 8)}</span></p> : null}
    </div>
  )
}
