'use client'

/**
 * RealtimeProvider — the ONE place that owns the dashboard's websockets.
 *
 * - Opens the alerts / cameras / kpis sockets exactly once for the lifetime of the dashboard
 *   (never per tab, never on Live/Archive toggle).
 * - Turns socket events into coalesced React Query invalidations (300 ms batches).
 * - Fans alert payloads out to subscribers via `useRealtimeAlerts` so UI code never touches a socket.
 * - Reports connection state to `connectionStore` (read with `useConnectionStatus`).
 * - Runs a light freshness probe: the backend sends no heartbeat, so a dedicated KPI
 *   observer refetches every PROBE_INTERVAL_MS while the tab is visible. A success proves the
 *   API is reachable and current; failures flip the header chip to STALE.
 */
import { createContext, useCallback, useContext, useEffect, useRef, type ReactNode } from 'react'
import { QueryObserver, useQueryClient } from '@tanstack/react-query'
import { fetchKpis } from '@/lib/api'
import {
  connectAlertsWebSocket,
  connectCamerasWebSocket,
  connectKpisWebSocket,
  type SocketObserver,
} from '@/lib/api/websockets'
import { queryKeys, REALTIME_ALERT_KEYS, REALTIME_CAMERA_KEYS, REALTIME_KPI_KEYS } from '@/lib/query-keys'
import { connectionStore, type Channel } from './connection-store'

export const PROBE_INTERVAL_MS = 15_000
const INVALIDATE_BATCH_MS = 300

type AlertListener = (data: unknown) => void

interface RealtimeContextValue {
  subscribeAlerts: (listener: AlertListener) => () => void
}

const RealtimeContext = createContext<RealtimeContextValue | null>(null)

export function RealtimeProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const alertListeners = useRef(new Set<AlertListener>())

  const subscribeAlerts = useCallback((listener: AlertListener) => {
    alertListeners.current.add(listener)
    return () => {
      alertListeners.current.delete(listener)
    }
  }, [])

  useEffect(() => {
    // --- coalesced invalidation -------------------------------------------------------
    const pending = new Set<string>()
    let batchTimer: ReturnType<typeof setTimeout> | null = null
    const scheduleInvalidate = (...keys: string[]) => {
      keys.forEach((k) => pending.add(k))
      if (batchTimer) return
      batchTimer = setTimeout(() => {
        batchTimer = null
        const batch = Array.from(pending)
        pending.clear()
        batch.forEach((k) => queryClient.invalidateQueries({ queryKey: [k] }))
      }, INVALIDATE_BATCH_MS)
    }

    // --- sockets ----------------------------------------------------------------------
    const observe =
      (channel: Channel): SocketObserver =>
      (event) =>
        connectionStore.reportSocket(channel, event)

    const wsAlerts = connectAlertsWebSocket((data) => {
      alertListeners.current.forEach((listener) => {
        try {
          listener(data)
        } catch (e) {
          console.error('Realtime alert listener failed:', e)
        }
      })
      scheduleInvalidate(...REALTIME_ALERT_KEYS)
      // Asset / hazard alarms also change what those tabs show (they have no socket of their own).
      const type = (data as { type?: unknown } | null)?.type
      if (typeof type === 'string' && /^(ASSET|HAZARD)/.test(type)) {
        scheduleInvalidate(...queryKeys.sentinel.all)
      }
    }, observe('alerts'))

    const wsCameras = connectCamerasWebSocket(() => {
      scheduleInvalidate(...REALTIME_CAMERA_KEYS)
    }, observe('cameras'))

    const wsKpis = connectKpisWebSocket(() => {
      scheduleInvalidate(...REALTIME_KPI_KEYS)
    }, observe('kpis'))

    // --- freshness probe --------------------------------------------------------------
    // A dedicated observer (own cache key) so the probe keeps running even when no tab that
    // shows KPIs is mounted, e.g. the fullscreen wall. It does not pause on a closed header.
    const probeObserver = new QueryObserver(queryClient, {
      queryKey: ['realtime-probe'],
      queryFn: () => fetchKpis('live'),
      refetchInterval: PROBE_INTERVAL_MS, // pauses by itself while the tab is hidden
      staleTime: 0,
      retry: 1,
    })
    const unsubscribeProbe = probeObserver.subscribe((result) => {
      connectionStore.reportData(result.dataUpdatedAt > 0 ? result.dataUpdatedAt : null, result.isError)
    })
    // Re-check immediately when the tab becomes visible or the network returns, instead of
    // showing stale data until the next interval.
    const recheck = () => {
      if (document.visibilityState === 'visible') void probeObserver.refetch()
    }
    document.addEventListener('visibilitychange', recheck)
    window.addEventListener('online', recheck)

    return () => {
      if (batchTimer) clearTimeout(batchTimer)
      document.removeEventListener('visibilitychange', recheck)
      window.removeEventListener('online', recheck)
      unsubscribeProbe()
      wsAlerts.close()
      wsCameras.close()
      wsKpis.close()
      connectionStore.reset()
    }
  }, [queryClient])

  return <RealtimeContext.Provider value={{ subscribeAlerts }}>{children}</RealtimeContext.Provider>
}

/**
 * Subscribe to raw alert payloads from the alerts socket. The handler may change every
 * render; the subscription itself is stable, so this never reopens a socket.
 */
export function useRealtimeAlerts(handler: (data: unknown) => void) {
  const ctx = useContext(RealtimeContext)
  const handlerRef = useRef(handler)
  useEffect(() => {
    handlerRef.current = handler
  }, [handler])

  useEffect(() => {
    if (!ctx) return
    return ctx.subscribeAlerts((data) => handlerRef.current(data))
  }, [ctx])
}
