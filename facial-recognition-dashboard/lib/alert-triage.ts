import type { Alert } from '@/lib/types'
import { parseDateSafe } from '@/lib/format'

/**
 * Alert triage: order by what needs a human first, and collapse repeats.
 *
 * Alerts are grouped when the same subject trips the same rule on the same camera,
 * so 40 "Unknown / MEDIUM" sightings become one row "x40", not 40 cards.
 * A group is never merged across acknowledged / unacknowledged: handled alerts must not
 * hide a new unhandled one.
 */
export type Severity = Alert['severity']

export const SEVERITY_RANK: Record<Severity, number> = { critical: 3, high: 2, medium: 1 }

export interface AlertGroup {
  key: string
  /** Newest first. */
  alerts: Alert[]
  latest: Alert
  oldest: Alert
  severity: Severity
  acknowledged: boolean
  /** Ids still needing acknowledgement (empty for an acknowledged group). */
  unackedIds: string[]
}

export interface SeverityCounts {
  critical: number
  high: number
  medium: number
}

function timeOf(a: Alert): number {
  return parseDateSafe(a.timestamp)?.getTime() ?? 0
}

function groupKey(a: Alert): string {
  const who = a.profileId || a.profileName || 'unidentified'
  return [who, a.cameraId, a.reason.trim().toLowerCase(), a.severity, a.acknowledged ? 'ack' : 'open'].join('|')
}

/** Order: unacknowledged first, then severity, then newest. */
export function compareGroups(a: AlertGroup, b: AlertGroup): number {
  if (a.acknowledged !== b.acknowledged) return a.acknowledged ? 1 : -1
  const sev = SEVERITY_RANK[b.severity] - SEVERITY_RANK[a.severity]
  if (sev !== 0) return sev
  return timeOf(b.latest) - timeOf(a.latest)
}

export function groupAlerts(alerts: Alert[]): AlertGroup[] {
  const map = new Map<string, Alert[]>()
  for (const a of alerts) {
    const key = groupKey(a)
    const list = map.get(key)
    if (list) list.push(a)
    else map.set(key, [a])
  }
  const groups: AlertGroup[] = []
  for (const [key, list] of map) {
    const sorted = [...list].sort((x, y) => timeOf(y) - timeOf(x))
    const first = sorted[0]
    groups.push({
      key,
      alerts: sorted,
      latest: first,
      oldest: sorted[sorted.length - 1],
      severity: first.severity,
      acknowledged: first.acknowledged,
      unackedIds: first.acknowledged ? [] : sorted.map((x) => x.id),
    })
  }
  return groups.sort(compareGroups)
}

export function countUnacked(alerts: Alert[]): SeverityCounts {
  const c: SeverityCounts = { critical: 0, high: 0, medium: 0 }
  for (const a of alerts) if (!a.acknowledged) c[a.severity] += 1
  return c
}

/** "just now", "42s ago", "12m ago", "3h ago", "2d ago". Empty when the time is unknown. */
export function ageLabel(iso: string, now: number): string {
  const t = parseDateSafe(iso)?.getTime()
  if (!t || !now) return ''
  const s = Math.max(0, Math.floor((now - t) / 1000))
  if (s < 5) return 'just now'
  if (s < 60) return `${s}s ago`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ago`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h}h ago`
  return `${Math.floor(h / 24)}d ago`
}
