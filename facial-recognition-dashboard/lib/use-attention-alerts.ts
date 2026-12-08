'use client'

import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchAlertsPage } from '@/lib/api'
import { groupAlerts } from '@/lib/alert-triage'
import { useDashboardMode } from '@/lib/mode-context'
import { useRealtimeInterval } from '@/lib/realtime/use-realtime-interval'

/** Rows fetched; the true open total comes from the server's X-Total-Count. */
const ATTENTION_LIMIT = 100

/**
 * The alerts that need a human: OPEN critical + high, newest first, selected server-side.
 * Because the server filters before it applies the limit, an old open critical can never be
 * hidden behind a burst of newer routine (medium) alerts, which the plain "newest 50" feed
 * cannot guarantee. Shared by the fullscreen strip and the Live Alerts KPI card (same query
 * key, so one request serves both).
 */
export function useAttentionAlerts(enabled = true) {
  const { mode, selectedBatchId } = useDashboardMode()
  const pollMs = useRealtimeInterval(3000, mode === 'live')

  const query = useQuery({
    queryKey: ['alerts', mode, selectedBatchId, 'attention'],
    queryFn: () =>
      fetchAlertsPage(ATTENTION_LIMIT, mode, selectedBatchId ?? undefined, {
        severity: ['critical', 'high'],
        acknowledged: false,
      }),
    refetchInterval: pollMs,
    enabled,
  })

  const view = useMemo(() => {
    const rows = query.data?.alerts ?? []
    // Re-check on the client: an optimistic acknowledge must drop out immediately, and an
    // older server that ignores the filters must still give the right answer.
    const open = rows.filter((a) => !a.acknowledged && (a.severity === 'critical' || a.severity === 'high'))
    const critical = open.filter((a) => a.severity === 'critical').length
    const high = open.length - critical
    const total = query.data?.total ?? null
    // More open critical/high alerts exist on the server than were fetched.
    const truncated = total !== null && total > rows.length
    return { critical, high, top: groupAlerts(open)[0]?.latest, truncated, total }
  }, [query.data])

  return { query, pollMs, ...view }
}
