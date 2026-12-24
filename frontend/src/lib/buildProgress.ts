/**
 * What the build is doing right now, from the one number the backend
 * reports.
 *
 * The create page used to show a made-up animation while a site was built:
 * invented step names on a timer, a fake code editor, "LIVE · 4K · 60FPS".
 * It looked busy whether or not anything was happening. This table is the
 * opposite: each named step is tied to the progress value the backend
 * writes when it really reaches that step (generation_jobs.progress, read
 * through /api/generate/status). Nothing here moves on a clock.
 *
 * The thresholds are the backend's own:
 *   full build (ai_service.generate_website): 20/25 start, 25–44 pictures
 *     (each finished picture moves it), 45 pictures done, 48 design plan,
 *     50–75 writing the page, 78–80 polishing, 85–95 checks (brief check,
 *     then the phone-screen check at 93), 100 done;
 *   three previews (ai_service multi-style): 40 three plans, 45–80 the
 *     previews one after another, 100 done.
 *
 * To add or move a step (for example when a preview becomes available
 * before the pictures), edit the tables — the page renders whatever is
 * here and `buildProgress.test.ts` keeps them ordered.
 */

export type BuildKind = 'full' | 'previews'

export type BuildStageId =
  | 'brief' | 'photos' | 'design' | 'writing' | 'polish' | 'check'
  | 'plans' | 'previews'
  | 'ready'

export interface BuildStage {
  id: BuildStageId
  /** The step is the current one from this progress value (inclusive). */
  from: number
}

export const FULL_BUILD_STAGES: readonly BuildStage[] = [
  { id: 'brief', from: 0 },
  { id: 'photos', from: 25 },
  { id: 'design', from: 45 },
  { id: 'writing', from: 50 },
  { id: 'polish', from: 78 },
  { id: 'check', from: 85 },
  { id: 'ready', from: 100 },
]

export const PREVIEW_BUILD_STAGES: readonly BuildStage[] = [
  { id: 'brief', from: 0 },
  { id: 'plans', from: 40 },
  { id: 'previews', from: 45 },
  { id: 'ready', from: 100 },
]

export function buildStages(kind: BuildKind): readonly BuildStage[] {
  return kind === 'previews' ? PREVIEW_BUILD_STAGES : FULL_BUILD_STAGES
}

export function clampProgress(progress: unknown): number {
  const n = typeof progress === 'number' && Number.isFinite(progress) ? progress : 0
  return Math.max(0, Math.min(100, Math.round(n)))
}

/** The step the backend is on. */
export function currentStage(progress: unknown, kind: BuildKind = 'full'): BuildStageId {
  const p = clampProgress(progress)
  let current = buildStages(kind)[0].id
  for (const stage of buildStages(kind)) {
    if (p >= stage.from) current = stage.id
  }
  return current
}

export type BuildStepState = 'done' | 'active' | 'todo'
export interface BuildStep { id: BuildStageId; state: BuildStepState }

/** Every step with where it stands. At 100 they are all done. */
export function buildSteps(progress: unknown, kind: BuildKind = 'full'): BuildStep[] {
  const p = clampProgress(progress)
  const stages = buildStages(kind)
  const active = currentStage(p, kind)
  const activeIndex = stages.findIndex(s => s.id === active)
  return stages.map((stage, i) => ({
    id: stage.id,
    state: p >= 100 || i < activeIndex ? 'done' : i === activeIndex ? 'active' : 'todo',
  }))
}

/** "0:07", "4:32", "1:02:05" — time since the build started. */
export function formatElapsed(ms: number): string {
  const total = Math.max(0, Math.floor((Number.isFinite(ms) ? ms : 0) / 1000))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const ss = String(s).padStart(2, '0')
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}
