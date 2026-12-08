/**
 * Central query-key factory.
 *
 * Why: realtime invalidation works by key PREFIX (`invalidateQueries({ queryKey: [k] })`), so
 * a typo or a re-shaped key silently turns push updates into no-ops. Keys that sockets
 * invalidate live here, next to the list the provider uses.
 *
 * Existing queries elsewhere still use inline keys with the same prefixes; migrate them
 * here as their files are touched.
 */
export const queryKeys = {
  alerts: (mode?: string, batchId?: string | null) => ['alerts', mode, batchId] as const,
  faceLogs: (mode?: string, batchId?: string | null) => ['face-logs', mode, batchId] as const,
  kpis: (mode?: string, batchId?: string | null) => ['kpis', mode, batchId] as const,
  /** Shared by the wall, settings, forensic and system tabs — keep this exact key. */
  cameras: () => ['cameras'] as const,

  /** Everything under `sentinel` is invalidated together by asset/hazard alert pushes. */
  sentinel: {
    all: ['sentinel'] as const,
    assetBays: (cameraId: string) => ['sentinel', 'asset-bays', cameraId] as const,
    attendanceToday: () => ['sentinel', 'attendance-today'] as const,
    attendanceArchive: () => ['sentinel', 'attendance-archive'] as const,
    stats: () => ['sentinel', 'stats'] as const,
    hazardSummary: (cameraId: string) => ['sentinel', 'hazard-summary', cameraId] as const,
    sessions: (filters: Record<string, string | number | boolean>) => ['sentinel', 'sessions', filters] as const,
  },
}

/** Prefixes the sockets invalidate (kept in one place so it can be asserted/tested). */
export const REALTIME_ALERT_KEYS = ['alerts', 'face-logs', 'camera-episodes'] as const
export const REALTIME_KPI_KEYS = ['kpis', 'footfall', 'attendance', 'gender-dist'] as const
/**
 * NOTE: the backend currently never broadcasts on the `cameras` channel, so this invalidation
 * is a no-op until it does. Camera status therefore cannot rely on push.
 */
export const REALTIME_CAMERA_KEYS = ['cameras'] as const
