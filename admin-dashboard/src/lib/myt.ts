/**
 * Day, week and month boundaries in Malaysia time (UTC+8, no daylight saving).
 *
 * The server runs in UTC. "Today" used to start at midnight UTC, which is
 * 8 am in Malaysia: a sale at 7 am was counted as yesterday's, and the
 * month began eight hours late.
 */
const MYT_OFFSET_MS = 8 * 60 * 60 * 1000
const DAY_MS = 24 * 60 * 60 * 1000

/** A Date whose UTC fields read as the Malaysia wall clock of `at`. */
function wallClock(at: Date): Date {
  return new Date(at.getTime() + MYT_OFFSET_MS)
}

/** The instant (ISO, UTC) at which the Malaysia day of `at` began. */
export function mytStartOfDay(at: Date = new Date()): string {
  const wall = wallClock(at)
  const midnight = Date.UTC(wall.getUTCFullYear(), wall.getUTCMonth(), wall.getUTCDate())
  return new Date(midnight - MYT_OFFSET_MS).toISOString()
}

/** Monday 00:00 Malaysia time of the week `at` falls in. */
export function mytStartOfWeek(at: Date = new Date()): string {
  const wall = wallClock(at)
  const sinceMonday = (wall.getUTCDay() + 6) % 7
  return new Date(new Date(mytStartOfDay(at)).getTime() - sinceMonday * DAY_MS).toISOString()
}

/** The 1st, 00:00 Malaysia time, of the month `at` falls in. */
export function mytStartOfMonth(at: Date = new Date()): string {
  const wall = wallClock(at)
  return new Date(Date.UTC(wall.getUTCFullYear(), wall.getUTCMonth(), 1) - MYT_OFFSET_MS).toISOString()
}

/** The Malaysia calendar day (YYYY-MM-DD) of an instant. */
export function mytDay(at: string | Date): string {
  return wallClock(new Date(at)).toISOString().slice(0, 10)
}
