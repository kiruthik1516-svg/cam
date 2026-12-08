import { useRealtimeHealthy } from './connection-store'

/**
 * Camera online/offline has no push: the backend never broadcasts on the `cameras` channel.
 * Views that show camera status poll at this fixed rate (React Query pauses it while the tab
 * is hidden, and uses the smallest interval when several views observe the same query).
 * Drop this once the backend actually emits camera status changes.
 */
export const CAMERA_STATUS_POLL_MS = 15_000

/** While realtime is healthy, push does the work; this slow poll only reconciles drift. */
export const RECONCILE_MS = 30_000

/**
 * `refetchInterval` for queries the sockets already invalidate (alerts, face-logs, kpis…).
 *
 * - realtime healthy  → slow reconcile poll (catches other operators' acks, missed pushes)
 * - realtime degraded → `fastMs`, so the screen keeps moving without the sockets
 * - `active === false` → no polling (e.g. Archive mode)
 *
 * Do NOT use this for data with no push channel (camera status, node health, ingest jobs,
 * asset/attendance/hazard/visit tabs): the backend never broadcasts for those, so they must
 * keep their own fixed interval.
 */
export function useRealtimeInterval(fastMs: number, active = true): number | false {
  const healthy = useRealtimeHealthy()
  if (!active) return false
  return healthy ? Math.max(RECONCILE_MS, fastMs) : fastMs
}
