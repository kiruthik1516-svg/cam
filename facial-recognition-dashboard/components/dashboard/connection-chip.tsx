'use client'

import { Radio, WifiOff, TriangleAlert, Loader2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useConnectionStatus, type ConnectionState } from '@/lib/realtime/connection-store'

const LABEL: Record<ConnectionState, string> = {
  live: 'Live',
  connecting: 'Connecting',
  reconnecting: 'Reconnecting',
  stale: 'Stale',
  offline: 'Offline',
}

const STYLE: Record<ConnectionState, string> = {
  live: 'border-success/40 bg-success/10 text-success',
  connecting: 'border-border bg-muted/50 text-muted-foreground',
  reconnecting: 'border-warning/50 bg-warning/10 text-warning',
  stale: 'border-warning/50 bg-warning/10 text-warning',
  offline: 'border-destructive/50 bg-destructive/10 text-destructive',
}

function formatAge(seconds: number) {
  if (seconds < 60) return `${seconds}s`
  const m = Math.floor(seconds / 60)
  if (m < 60) return `${m}m`
  return `${Math.floor(m / 60)}h`
}

function describe(state: ConnectionState, down: string[]) {
  switch (state) {
    case 'live':
      return 'Realtime connected and data is current.'
    case 'connecting':
      return 'Opening realtime connection…'
    case 'reconnecting':
      return `Realtime connection lost (${down.join(', ')}). Retrying; what you see may be out of date.`
    case 'stale':
      return 'Realtime is connected but the server has not returned fresh data. What you see may be out of date.'
    case 'offline':
      return 'No realtime connection. What you see is out of date until it recovers.'
  }
}

/**
 * Header connection indicator. Status is never colour-only: icon + word + age.
 * Fails closed — it only says LIVE when sockets are open AND the freshness probe is succeeding.
 */
export function ConnectionChip({ className }: { className?: string }) {
  const { state, attempt, seconds, down } = useConnectionStatus()
  const Icon =
    state === 'live' ? Radio : state === 'offline' ? WifiOff : state === 'stale' ? TriangleAlert : Loader2
  const detail =
    state === 'reconnecting' && attempt > 0
      ? `×${attempt}`
      : (state === 'stale' || state === 'offline') && seconds !== null
        ? formatAge(seconds)
        : null

  return (
    <div
      role="status"
      aria-label={`Connection: ${LABEL[state]}`}
      title={describe(state, down)}
      className={cn(
        'inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide',
        STYLE[state],
        className,
      )}
    >
      <Icon
        className={cn('size-3', (state === 'connecting' || state === 'reconnecting') && 'animate-spin')}
        aria-hidden="true"
      />
      <span>{LABEL[state]}</span>
      {detail && (
        <span className="num font-mono normal-case" aria-hidden="true">
          {detail}
        </span>
      )}
    </div>
  )
}
