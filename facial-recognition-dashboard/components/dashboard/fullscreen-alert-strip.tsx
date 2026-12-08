'use client'

import { Check, TriangleAlert, WifiOff } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { useCurrentUser } from '@/lib/auth-context'
import { useConnectionStatus } from '@/lib/realtime/connection-store'
import { useNow } from '@/lib/realtime/use-now'
import { useAcknowledgeAlert } from '@/lib/use-acknowledge-alert'
import { useAttentionAlerts } from '@/lib/use-attention-alerts'
import { ageLabel } from '@/lib/alert-triage'
import { cn } from '@/lib/utils'

/**
 * Fullscreen CCTV removes the top nav, the alert sidebar and the connection chip, so this
 * strip is the only place an alert can appear there. It is deliberately quiet:
 *  - it needs attention only for OPEN critical / high alerts (routine medium sightings
 *    are not worth interrupting a full-screen wall for);
 *  - it also appears when the picture of the world cannot be trusted: the alert feed is
 *    failing, or the realtime link is stale/offline. A dead feed must never look like
 *    "no alerts".
 */
export function FullscreenAlertStrip({ onExit }: { onExit: () => void }) {
  const { canEdit } = useCurrentUser()
  const connection = useConnectionStatus()
  const now = useNow()
  const ack = useAcknowledgeAlert()
  // Open critical/high, selected server-side so none can hide behind routine alerts.
  const { query, critical, high, top, truncated } = useAttentionAlerts()
  const isError = query.isError
  const view = { critical, high, top }
  const more = truncated ? '+' : ''

  const linkDown = connection.state === 'stale' || connection.state === 'offline'
  const feedProblem = isError || linkDown
  const needsAttention = view.critical + view.high > 0

  if (!feedProblem && !needsAttention) return null

  const urgent = feedProblem || view.critical > 0
  const Icon = linkDown ? WifiOff : TriangleAlert

  const problem = isError
    ? 'Alert feed unavailable'
    : connection.state === 'offline'
      ? 'Live connection lost'
      : 'Live connection stale'

  return (
    <div
      role={urgent ? 'alert' : 'status'}
      className={cn(
        // Bottom centre: the wall toolbar occupies the top edge, and only two small chips
        // (camera IP, clock) sit in the bottom corners.
        'fixed bottom-3 left-1/2 z-[60] flex max-w-[min(94vw,720px)] -translate-x-1/2 items-center gap-2.5 rounded-md border px-3 py-1.5 text-xs shadow-lg',
        urgent
          ? 'border-destructive/60 bg-destructive/90 text-destructive-foreground'
          : 'border-amber-500/60 bg-card text-foreground',
      )}
    >
      <Icon className="size-4 shrink-0" aria-hidden="true" />
      <span className="min-w-0 truncate font-semibold">
        {feedProblem && (
          <>
            {problem}
            {needsAttention ? ' · ' : ' — new alerts may be missing'}
          </>
        )}
        {needsAttention && (
          <>
            {view.critical > 0 && `${view.critical}${more} critical`}
            {view.critical > 0 && view.high > 0 && ' · '}
            {view.high > 0 && `${view.high}${more} high`} open
          </>
        )}
        {needsAttention && view.top && (
          <span className="ml-2 font-normal opacity-90">
            {' '}
            {view.top.profileName || 'Unidentified target'} · {view.top.cameraName || view.top.cameraId}
            {ageLabel(view.top.timestamp, now) ? ` · ${ageLabel(view.top.timestamp, now)}` : ''}
          </span>
        )}
      </span>
      {needsAttention && view.top && (
        <Button
          type="button"
          size="xs"
          variant="outline"
          className="shrink-0 gap-1 border-current bg-transparent text-current hover:bg-white/15"
          disabled={!canEdit || ack.isPending}
          title={!canEdit ? 'Requires Operator or Admin role to acknowledge alerts' : undefined}
          onClick={() => canEdit && view.top && ack.mutate(view.top.id)}
        >
          <Check className="size-3" aria-hidden="true" />
          Acknowledge
        </Button>
      )}
      <Button
        type="button"
        size="xs"
        variant="outline"
        className="shrink-0 border-current bg-transparent text-current hover:bg-white/15"
        onClick={onExit}
      >
        Review
      </Button>
    </div>
  )
}
