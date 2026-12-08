'use client'

import { Clock, RefreshCw } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useNow } from '@/lib/realtime/use-now'

/** A widget is stale once it is older than this many of its own refresh intervals. */
const STALE_FACTOR = 2
/** Never call something stale faster than this, however short its poll interval. */
const MIN_STALE_MS = 10_000

export function formatAge(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m`
  return `${Math.floor(m / 60)}h`
}

/**
 * Age + staleness of a query result.
 * `intervalMs` is the interval the widget actually refreshes at (false = not polling,
 * e.g. Archive mode, where the data is historical and never "goes stale").
 */
export function useFreshness(updatedAt: number, intervalMs: number | false, failed = false) {
  const now = useNow()
  if (intervalMs === false || !updatedAt || !now) return { tracked: false as const }
  const age = Math.max(0, now - updatedAt)
  const stale = failed || age > Math.max(STALE_FACTOR * intervalMs, MIN_STALE_MS)
  return { tracked: true as const, age, stale }
}

/** Boolean form of useFreshness, for muting a panel body with staleClass(). */
export function useIsStale(updatedAt: number, intervalMs: number | false, failed = false): boolean {
  const f = useFreshness(updatedAt, intervalMs, failed)
  return f.tracked && f.stale
}

/**
 * "Updated 4s ago" for a data panel. Turns into an amber "Stale" chip, with an icon and
 * the word (never colour alone), once the data is older than 2x its refresh interval or
 * the latest refresh failed. Pair with `staleClass(stale)` on the panel body to mute it.
 */
export function DataFreshness({
  updatedAt,
  intervalMs,
  failed = false,
  className,
}: {
  updatedAt: number
  intervalMs: number | false
  failed?: boolean
  className?: string
}) {
  const f = useFreshness(updatedAt, intervalMs, failed)
  if (!f.tracked) return null
  const Icon = f.stale ? Clock : RefreshCw
  const label = f.stale ? 'Stale' : 'Updated'
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium leading-none',
        f.stale
          ? 'border-amber-500/50 bg-amber-500/10 text-amber-300'
          : 'border-border bg-muted/40 text-muted-foreground',
        className,
      )}
      title={
        f.stale
          ? `This panel has not refreshed for ${formatAge(f.age)}${failed ? ' (the last refresh failed)' : ''}. What you see may be out of date.`
          : `Last refreshed ${formatAge(f.age)} ago`
      }
    >
      <Icon className="size-3" aria-hidden="true" />
      <span>
        {label} <span className="tabular-nums">{formatAge(f.age)}</span> ago
      </span>
    </span>
  )
}

/** Mutes a panel body whose data is stale, so it stops looking authoritative. */
export function staleClass(stale: boolean): string {
  return stale ? 'opacity-60 saturate-50 transition-opacity' : 'transition-opacity'
}
