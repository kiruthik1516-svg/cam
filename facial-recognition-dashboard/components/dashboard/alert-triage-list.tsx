'use client'

import { useMemo, useState } from 'react'
import { Check, ChevronDown, ChevronRight, ScanFace, Video } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { RoleBadge } from '@/components/dashboard/shared'
import { useCurrentUser } from '@/lib/auth-context'
import { confirmAction } from '@/lib/dialogs'
import { formatTime } from '@/lib/format'
import { ageLabel, countUnacked, groupAlerts, type AlertGroup, type Severity } from '@/lib/alert-triage'
import { useAcknowledgeAlerts } from '@/lib/use-acknowledge-alert'
import { useNow } from '@/lib/realtime/use-now'
import type { SeverityTotals } from '@/lib/use-alert-feed'
import { cn } from '@/lib/utils'
import type { Alert } from '@/lib/types'

const SIGHTINGS_SHOWN = 8

const SEVERITY_STYLE: Record<Severity, { badge: string; icon: string; card: string }> = {
  // Red is reserved for unacknowledged critical; high is amber; medium stays neutral so a
  // pile of routine sightings cannot drown out the few that matter.
  critical: {
    badge: 'bg-destructive/15 text-destructive border-destructive/40',
    icon: 'bg-destructive/20 text-destructive ring-destructive/40',
    card: 'border-destructive/50 bg-destructive/5 ring-destructive/40',
  },
  high: {
    badge: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
    icon: 'bg-amber-500/15 text-amber-400 ring-amber-500/40',
    card: 'border-amber-500/40 bg-amber-500/5 ring-amber-500/30',
  },
  medium: {
    badge: 'bg-muted text-muted-foreground border-border',
    icon: 'bg-muted text-muted-foreground ring-border',
    card: 'border-border bg-card/60 ring-border',
  },
}

function AlertGroupCard({
  group,
  now,
  roomy,
  canEdit,
  busy,
  onAck,
}: {
  group: AlertGroup
  now: number
  roomy: boolean
  canEdit: boolean
  busy: boolean
  onAck: (group: AlertGroup) => void
}) {
  const [open, setOpen] = useState(false)
  const { latest, oldest, alerts } = group
  const count = alerts.length
  const style = SEVERITY_STYLE[group.severity]
  const label = latest.profileName || 'Unidentified Target'
  const dimmed = group.acknowledged

  return (
    <div
      className={cn(
        'rounded-lg border ring-1 ring-inset transition-colors',
        roomy ? 'p-3.5' : 'p-3',
        dimmed ? 'border-border bg-card/40 ring-border opacity-60' : style.card,
      )}
    >
      <div className="flex items-start gap-3">
        <div
          className={cn(
            'flex size-10 shrink-0 items-center justify-center rounded-lg ring-1 ring-inset',
            dimmed ? 'bg-muted text-muted-foreground ring-border' : style.icon,
          )}
        >
          <ScanFace className="size-5" aria-hidden="true" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <p className="truncate text-xs font-bold text-foreground">{label}</p>
            <div className="flex shrink-0 items-center gap-1.5">
              {count > 1 && (
                <Badge variant="outline" className="rounded px-1.5 font-mono text-[10px]" title={`${count} repeated sightings`}>
                  ×{count}
                </Badge>
              )}
              <Badge variant="outline" className={cn('rounded px-1.5 font-mono text-[9px] uppercase', style.badge)}>
                {group.severity}
              </Badge>
            </div>
          </div>
          <p className={cn('mt-0.5 text-[11px] text-muted-foreground', roomy ? 'line-clamp-2' : 'line-clamp-1')}>
            {latest.reason}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5 font-mono text-[10px] text-muted-foreground">
            <span className="flex items-center gap-1 font-semibold text-foreground/80">
              <Video className="size-3" aria-hidden="true" />
              {latest.cameraName || latest.cameraId}
            </span>
            <span title={`${formatTime(latest.timestamp)} IST`}>
              {ageLabel(latest.timestamp, now) || `${formatTime(latest.timestamp)} IST`}
            </span>
            <span className="font-semibold text-foreground">{latest.confidence.toFixed(1)}%</span>
          </div>
          {count > 1 && (
            <p className="mt-1 text-[10px] text-muted-foreground">
              First seen {formatTime(oldest.timestamp)} · last {formatTime(latest.timestamp)} IST
            </p>
          )}
        </div>
      </div>

      <div className="mt-2.5 flex items-center gap-2 border-t border-border/40 pt-2">
        <RoleBadge role={latest.role} />
        {count > 1 && (
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="inline-flex items-center gap-0.5 rounded text-[10px] font-medium text-muted-foreground hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2"
          >
            {open ? <ChevronDown className="size-3" aria-hidden="true" /> : <ChevronRight className="size-3" aria-hidden="true" />}
            {open ? 'Hide' : 'Show'} {count} sightings
          </button>
        )}
        <Button
          size="xs"
          variant={group.acknowledged ? 'ghost' : 'outline'}
          className="ml-auto h-6 gap-1 text-[10px]"
          disabled={group.acknowledged || !canEdit || busy}
          title={!canEdit ? 'Requires Operator or Admin role to acknowledge alerts' : undefined}
          onClick={() => canEdit && onAck(group)}
        >
          <Check className="size-3" aria-hidden="true" />
          {group.acknowledged ? 'Acknowledged' : count > 1 ? `Acknowledge all ${count}` : 'Acknowledge'}
        </Button>
      </div>

      {open && count > 1 && (
        <ul className="mt-2 space-y-0.5 border-t border-border/40 pt-2 font-mono text-[10px] text-muted-foreground">
          {alerts.slice(0, SIGHTINGS_SHOWN).map((a) => (
            <li key={a.id} className="flex justify-between gap-2">
              <span>{formatTime(a.timestamp)} IST</span>
              <span>{ageLabel(a.timestamp, now)}</span>
              <span className="text-foreground">{a.confidence.toFixed(1)}%</span>
            </li>
          ))}
          {count > SIGHTINGS_SHOWN && <li>+ {count - SIGHTINGS_SHOWN} older</li>}
        </ul>
      )}
    </div>
  )
}

/**
 * Triage view of an alert list, shared by the sidebar and the Live Alerts tab.
 * Open alerts first (critical > high > medium, newest first), repeats collapsed into one
 * row with a count, acknowledged alerts folded away. Acknowledging a repeat group, or all
 * routine (medium) alerts, asks for confirmation and names the number affected.
 */
export function AlertTriageList({
  alerts,
  density = 'compact',
  totals,
  attention,
  hasMore = false,
  loadingMore = false,
  onLoadMore,
}: {
  alerts: Alert[]
  density?: 'compact' | 'roomy'
  /** True open totals per severity from the server (preferred over counting what is loaded). */
  totals?: SeverityTotals | null
  /** Open critical/high: total on the server vs loaded here, for the "Showing X of Y" footer. */
  attention?: { total: number | null; loaded: number }
  hasMore?: boolean
  loadingMore?: boolean
  onLoadMore?: () => void
}) {
  const { canEdit } = useCurrentUser()
  const now = useNow()
  const ack = useAcknowledgeAlerts()
  const [showAcked, setShowAcked] = useState(false)

  const groups = useMemo(() => groupAlerts(alerts), [alerts])
  const open = useMemo(() => groups.filter((g) => !g.acknowledged), [groups])
  const acked = useMemo(() => groups.filter((g) => g.acknowledged), [groups])
  const counts = useMemo(() => countUnacked(alerts), [alerts])
  const ackedTotal = acked.reduce((n, g) => n + g.alerts.length, 0)
  const mediumIds = useMemo(
    () => open.filter((g) => g.severity === 'medium').flatMap((g) => g.unackedIds),
    [open],
  )

  const handleAck = async (group: AlertGroup) => {
    const n = group.unackedIds.length
    if (n > 1) {
      const ok = await confirmAction({
        title: `Acknowledge ${n} alerts?`,
        description: `${group.latest.profileName || 'Unidentified Target'} · ${group.latest.cameraName || group.latest.cameraId} · ${group.severity}. All ${n} repeated sightings will be marked as handled.`,
        confirmLabel: `Acknowledge ${n}`,
      })
      if (!ok) return
    }
    ack.mutate(group.unackedIds)
  }

  // True open totals from the server when we have them; otherwise what is loaded.
  const nCritical = totals?.critical ?? counts.critical
  const nHigh = totals?.high ?? counts.high
  const nMedium = totals?.medium ?? counts.medium
  // "Exact" only when the server reported all three; a missing header (older backend)
  // must fall back to counting what is loaded, with the original wording.
  const exact = !!totals && totals.critical !== null && totals.high !== null && totals.medium !== null
  const fmt = (n: number) => n.toLocaleString('en-IN')

  const handleAckMedium = async () => {
    const others = exact ? Math.max(0, nMedium - mediumIds.length) : 0
    const ok = await confirmAction({
      title: exact
        ? `Acknowledge the ${mediumIds.length} medium alerts shown?`
        : `Acknowledge all ${mediumIds.length} medium alerts?`,
      description: `Critical and high alerts are not affected and stay open.${
        others > 0 ? ` ${fmt(others)} other open medium alerts that are not listed here also stay open.` : ''
      }`,
      confirmLabel: `Acknowledge ${mediumIds.length}`,
    })
    if (ok) ack.mutate(mediumIds)
  }

  const roomy = density === 'roomy'
  const openTotal = nCritical + nHigh + nMedium

  return (
    <div className="flex flex-col gap-2.5">
      {(alerts.length > 0 || exact) && (
        <div className="flex flex-wrap items-center gap-1.5 text-[11px]" role="group" aria-label="Open alerts by severity">
          <span className="font-semibold text-foreground">{fmt(openTotal)} open</span>
          <span className="text-muted-foreground">·</span>
          <span className={cn('font-mono', nCritical > 0 ? 'font-bold text-destructive' : 'text-muted-foreground')}>
            {fmt(nCritical)} critical
          </span>
          <span className={cn('font-mono', nHigh > 0 ? 'font-semibold text-amber-300' : 'text-muted-foreground')}>
            {fmt(nHigh)} high
          </span>
          <span className="font-mono text-muted-foreground">{fmt(nMedium)} medium</span>
          {canEdit && mediumIds.length > 1 && (
            <Button
              size="xs"
              variant="ghost"
              className="ml-auto h-5 px-1.5 text-[10px]"
              disabled={ack.isPending}
              onClick={handleAckMedium}
            >
              {exact ? `Acknowledge listed medium (${mediumIds.length})` : `Acknowledge all medium (${mediumIds.length})`}
            </Button>
          )}
        </div>
      )}

      {open.length === 0 && alerts.length > 0 && (
        <p role="status" className="py-3 text-center text-xs text-muted-foreground">
          No open alerts in the latest {alerts.length}.
        </p>
      )}

      {open.map((g) => (
        <AlertGroupCard key={g.key} group={g} now={now} roomy={roomy} canEdit={canEdit} busy={ack.isPending} onAck={handleAck} />
      ))}

      {hasMore && (
        <div className="flex flex-col items-center gap-1 rounded-lg border border-dashed border-border py-2.5">
          <p className="text-[11px] text-muted-foreground" role="status">
            {attention && attention.total !== null
              ? `Showing ${fmt(attention.loaded)} of ${fmt(attention.total)} open critical / high`
              : 'More open critical / high alerts are available'}
          </p>
          <Button size="xs" variant="outline" className="h-6 text-[11px]" disabled={loadingMore} onClick={onLoadMore}>
            {loadingMore ? 'Loading…' : 'Load more'}
          </Button>
        </div>
      )}

      {acked.length > 0 && (
        <div className="mt-1">
          <button
            type="button"
            onClick={() => setShowAcked((v) => !v)}
            aria-expanded={showAcked}
            className="inline-flex items-center gap-1 rounded text-[11px] font-medium text-muted-foreground hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2"
          >
            {showAcked ? <ChevronDown className="size-3" aria-hidden="true" /> : <ChevronRight className="size-3" aria-hidden="true" />}
            Acknowledged ({ackedTotal})
          </button>
          {showAcked && (
            <div className="mt-2 flex flex-col gap-2.5">
              {acked.map((g) => (
                <AlertGroupCard key={g.key} group={g} now={now} roomy={roomy} canEdit={canEdit} busy onAck={handleAck} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
