'use client'

import { useMemo } from 'react'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { fetchAlerts, fetchAlertsPage, type AlertsPage } from '@/lib/api'
import { useDashboardMode } from '@/lib/mode-context'
import { useRealtimeInterval } from '@/lib/realtime/use-realtime-interval'
import type { Alert } from '@/lib/types'

const PAGE = 50
const RECENT = 50

export interface SeverityTotals {
  critical: number | null
  high: number | null
  medium: number | null
}

/**
 * The alert list the operator actually triages.
 *
 *  1. OPEN critical + high, newest first, paged from the server ("Load more"). Selected
 *     server-side before paging, so none hide behind routine alerts.
 *  2. The newest {RECENT} alerts of any severity, so routine and recently handled ones are
 *     still visible. Rows already in (1) are not duplicated.
 *  3. True open totals per severity from the server (not "within what was loaded").
 *
 * The list is sorted and grouped by AlertTriageList (open first, then critical > high >
 * medium, then newest), so section 2 only ever fills in below section 1.
 */
export function useAlertFeed() {
  const { mode, selectedBatchId } = useDashboardMode()
  const pollMs = useRealtimeInterval(3000, mode === 'live')
  const batch = selectedBatchId ?? undefined

  // Same key as the sidebar's original query, so the cache is shared with anything else
  // that reads the newest alerts.
  const recent = useQuery({
    queryKey: ['alerts', mode, selectedBatchId],
    queryFn: () => fetchAlerts(RECENT, mode, batch),
    refetchInterval: pollMs,
  })

  const attention = useInfiniteQuery({
    queryKey: ['alerts', mode, selectedBatchId, 'attention-feed'],
    initialPageParam: 0,
    queryFn: ({ pageParam }): Promise<AlertsPage> =>
      fetchAlertsPage(PAGE, mode, batch, { severity: ['critical', 'high'], acknowledged: false }, pageParam),
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.alerts.length, 0)
      // Stop when the server says everything is loaded, or a page came back empty.
      if (last.alerts.length === 0) return undefined
      if (last.total !== null) return loaded < last.total ? loaded : undefined
      return last.alerts.length === PAGE ? loaded : undefined
    },
    refetchInterval: pollMs,
  })

  const totalsQuery = useQuery({
    queryKey: ['alerts', mode, selectedBatchId, 'totals'],
    queryFn: async (): Promise<SeverityTotals> => {
      const count = (severity: Alert['severity']) =>
        fetchAlertsPage(1, mode, batch, { severity: [severity], acknowledged: false }).then((p) => p.total)
      const [critical, high, medium] = await Promise.all([count('critical'), count('high'), count('medium')])
      return { critical, high, medium }
    },
    refetchInterval: pollMs,
  })

  const alerts = useMemo(() => {
    const seen = new Set<string>()
    const out: Alert[] = []
    for (const page of attention.data?.pages ?? []) {
      for (const a of page.alerts) {
        if (!seen.has(a.id)) {
          seen.add(a.id)
          out.push(a)
        }
      }
    }
    const attentionIds = new Set(seen)
    for (const a of recent.data ?? []) {
      if (!attentionIds.has(a.id)) out.push(a)
    }
    return out
  }, [attention.data, recent.data])

  // The older of the two feeds: the list is only as fresh as its stalest source.
  const updated = [recent.dataUpdatedAt, attention.dataUpdatedAt].filter((t) => t > 0)
  const dataUpdatedAt = updated.length ? Math.min(...updated) : 0

  const lastPage = attention.data?.pages[attention.data.pages.length - 1]
  const loadedAttention = attention.data?.pages.reduce((n, p) => n + p.alerts.length, 0) ?? 0

  return {
    alerts,
    totals: totalsQuery.data ?? null,
    /** Open critical + high on the server, and how many of those are loaded in the list. */
    attention: { total: lastPage?.total ?? null, loaded: loadedAttention },
    hasMore: !!attention.hasNextPage,
    loadingMore: attention.isFetchingNextPage,
    loadMore: () => attention.fetchNextPage(),
    // Loading until the first answer of the primary list; error when the feed that
    // matters most (or the recent list) cannot be read.
    isLoading: recent.isLoading || attention.isLoading,
    isError: recent.isError || attention.isError,
    hasData: recent.data !== undefined || attention.data !== undefined,
    isFetching: recent.isFetching || attention.isFetching,
    refetch: () => {
      void recent.refetch()
      void attention.refetch()
      void totalsQuery.refetch()
    },
    dataUpdatedAt,
    pollMs,
  }
}
