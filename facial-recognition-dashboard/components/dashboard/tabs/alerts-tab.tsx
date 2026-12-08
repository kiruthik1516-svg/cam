'use client'

import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  fetchAlerts,
  fetchFaceLogs,
  fetchCameraEpisodes,
  fetchCameras,
  updateCamera,
  getCameraStreamUrl,
  getCameraSnapshotUrl,
  getCameraStreamTicket,
} from '@/lib/api'
import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import {
  ConfidenceMeter,
  FaceTile,
  FeedErrorNotice,
  RoleBadge,
  SectionHeading,
  StatusBadge,
} from '@/components/dashboard/shared'
import { useAcknowledgeAlert } from '@/lib/use-acknowledge-alert'
import { CAMERA_STATUS_POLL_MS, useRealtimeInterval } from '@/lib/realtime/use-realtime-interval'
import { formatTime, formatDateTime, statusLabel, toIstIsoString } from '@/lib/format'
import { cn } from '@/lib/utils'
import { DataFreshness, staleClass, useIsStale } from '../data-freshness'
import type { Alert, DetectionStatus, CameraEpisode } from '@/lib/types'
import { useDashboardMode } from '@/lib/mode-context'
import { useCurrentUser } from '@/lib/auth-context'
import {
  BellRing,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  Compass,
  Footprints,
  Layers,
  LogIn,
  LogOut,
  Maximize2,
  Minimize2,
  ScanFace,
  Search,
  SlidersHorizontal,
  Sparkles,
  ArrowRight,
  ArrowLeft,
  ArrowUpDown,
  UserPlus,
  UserRoundPlus,
  Video,
  Workflow,
  X,
  Minus,
  Plus,
  Crop,
  RotateCcw,
  LayoutGrid,
  Radio,
  Eye,
  Power,
  Settings2,
} from 'lucide-react'
import { LineageDrawer } from '@/components/dashboard/lineage-drawer'

const PAGE_SIZE = 8

// --- Alert sidebar ---------------------------------------------------------

function AlertCard({
  alert,
  onAck,
}: {
  alert: Alert
  onAck: (id: string) => void
}) {
  const { canEdit } = useCurrentUser()
  const severityRing =
    alert.severity === 'critical'
      ? 'ring-destructive/40 border-destructive/40'
      : alert.severity === 'high'
        ? 'ring-warning/40 border-warning/40'
        : 'ring-border'
  return (
    <div
      className={cn(
        'rounded-lg border bg-card/60 p-3 ring-1 ring-inset transition-colors',
        severityRing,
        alert.acknowledged && 'opacity-55',
      )}
    >
      <div className="flex items-start gap-3">
        <div className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-destructive/15 text-destructive ring-1 ring-inset ring-destructive/30">
          <ScanFace className="size-5" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <p className="truncate text-xs font-bold text-foreground">
              {alert.profileName || 'Unidentified Target'}
            </p>
            <Badge
              variant="outline"
              className={cn(
                'rounded font-mono uppercase text-[9px] px-1.5 py-0.2',
                alert.severity === 'critical'
                  ? 'bg-destructive/15 text-destructive border-destructive/30'
                  : alert.severity === 'high'
                    ? 'bg-warning/15 text-warning border-warning/30'
                    : 'bg-muted text-muted-foreground',
              )}
            >
              {alert.severity}
            </Badge>
          </div>
          <p className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground">
            {alert.reason}
          </p>
          <div className="mt-1.5 flex items-center justify-between font-mono text-[10px] text-muted-foreground">
            <span>{alert.cameraName || alert.cameraId}</span>
            <span>{formatTime(alert.timestamp)} IST</span>
            <span className="font-semibold text-foreground">{alert.confidence.toFixed(1)}%</span>
          </div>
        </div>
      </div>
      <div className="mt-2.5 flex items-center gap-2 border-t border-border/40 pt-2">
        <RoleBadge role={alert.role} />
        <Button
          size="xs"
          variant={alert.acknowledged ? 'ghost' : 'outline'}
          className="ml-auto h-6 text-[10px]"
          disabled={alert.acknowledged || !canEdit}
          title={!canEdit ? 'Requires Operator or Admin role to acknowledge alerts' : undefined}
          onClick={() => canEdit && onAck(alert.id)}
        >
          <Check className="size-3" /> {alert.acknowledged ? 'Acknowledged' : 'Acknowledge'}
        </Button>
      </div>
    </div>
  )
}

function AlertSidebar() {
  const { mode, selectedBatchId } = useDashboardMode()
  const alertsPollMs = useRealtimeInterval(3000, mode === 'live')
  const {
    data: alerts,
    isLoading,
    isError,
    isFetching,
    refetch,
    dataUpdatedAt,
  } = useQuery({
    queryKey: ['alerts', mode, selectedBatchId],
    queryFn: () => fetchAlerts(50, mode, selectedBatchId ?? undefined),
    refetchInterval: alertsPollMs,
  })
  const ackMutation = useAcknowledgeAlert()

  const list = alerts ?? []
  const activeCount = list.filter((a) => !a.acknowledged).length
  const stale = useIsStale(dataUpdatedAt, alertsPollMs, isError)

  return (
    <Card className="h-full gap-0 py-0">
      <CardHeader className="border-b border-border py-3">
        <SectionHeading
          icon={BellRing}
          title="Priority Alerts"
          count={isError && !alerts ? undefined : activeCount}
          description="Watchlist & blacklist hits requiring review"
          action={<DataFreshness updatedAt={dataUpdatedAt} intervalMs={alertsPollMs} failed={isError} />}
        />
      </CardHeader>
      <CardContent className="flex max-h-[720px] flex-col gap-2.5 overflow-y-auto p-3">
        {ackMutation.isError && (
          <FeedErrorNotice
            title="Acknowledge failed"
            description="The alert is still unacknowledged. Try again."
          />
        )}
        {isError && (
          <FeedErrorNotice
            title={alerts ? 'Alert feed not updating' : 'Alert feed unavailable'}
            description={
              alerts
                ? 'Showing the last known alerts. New alerts may be missing.'
                : 'Alerts could not be loaded. Do not assume there are none.'
            }
            onRetry={() => refetch()}
            retrying={isFetching}
          />
        )}
        {/* Only the data is muted when stale; warnings above stay at full strength. */}
        <div className={cn('flex flex-col gap-2.5', staleClass(stale))}>
          {isLoading ? (
            <p role="status" className="py-8 text-center font-mono text-xs text-muted-foreground">
              Loading alerts…
            </p>
          ) : !isError && list.length === 0 ? (
            <p role="status" className="py-8 text-center text-xs text-muted-foreground">
              No alerts in this view.
            </p>
          ) : (
            list.map((alert) => (
              <AlertCard
                key={alert.id}
                alert={alert}
                onAck={(id) => ackMutation.mutate(id)}
              />
            ))
          )}
        </div>
      </CardContent>
    </Card>
  )
}

// --- Live camera feeds ----------------------------------------------------

function CCTVTimestamp() {
  const [time, setTime] = useState(() => new Date())

  useEffect(() => {
    const id = setInterval(() => setTime(new Date()), 1000)
    return () => clearInterval(id)
  }, [])

  return <span suppressHydrationWarning>{formatTime(toIstIsoString(time))} IST</span>
}

// --- Single camera tile with live MJPEG feed --------------------------------

function CameraStreamTile({
  camera,
  initialLive = true,
  fitMode = 'cover',
}: {
  camera: { id: string; name: string; ipAddress?: string; zone?: string; status: string }
  initialLive?: boolean
  fitMode?: 'cover' | 'contain'
}) {
  const tileRef = useRef<HTMLDivElement>(null)
  const imgRef = useRef<HTMLImageElement>(null)
  const [streamError, setStreamError] = useState(false)
  const [isFullscreen, setIsFullscreen] = useState(false)
  const [isLive, setIsLive] = useState(initialLive)
  const [snapshotTs, setSnapshotTs] = useState<number>(() => Date.now())

  // Periodic real-time snapshot refresh loop (800ms intervals when in snapshot mode)
  useEffect(() => {
    if (isLive || camera.status === 'offline') return
    const interval = setInterval(() => {
      setSnapshotTs(Date.now())
    }, 800)
    return () => clearInterval(interval)
  }, [isLive, camera.status])

  useEffect(() => {
    function syncFullscreenState() {
      const active = document.fullscreenElement === tileRef.current
      setIsFullscreen(active)
      if (active) setIsLive(true)
    }

    document.addEventListener('fullscreenchange', syncFullscreenState)
    return () => document.removeEventListener('fullscreenchange', syncFullscreenState)
  }, [])

  async function toggleFullscreen() {
    if (!tileRef.current) return

    if (document.fullscreenElement === tileRef.current) {
      await document.exitFullscreen()
      return
    }

    await tileRef.current.requestFullscreen()
  }

  const streamSrc = useMemo(() => {
    if (isLive) {
      return getCameraStreamUrl(camera.id)
    }
    const base = getCameraSnapshotUrl(camera.id)
    const sep = base.includes('?') ? '&' : '?'
    return `${base}${sep}_t=${snapshotTs}`
  }, [camera.id, isLive, snapshotTs])

  return (
    <div
      ref={tileRef}
      className="group relative h-full w-full overflow-hidden rounded-sm border border-border/80 bg-black shadow-inner [&:fullscreen]:h-screen [&:fullscreen]:w-screen [&:fullscreen]:rounded-none [&:fullscreen]:border-0"
    >
      {/* Live CCTV Video Frame */}
      {!streamError ? (
        <img
          ref={imgRef}
          src={streamSrc}
          alt={`Camera feed – ${camera.name}`}
          className={cn(
            "absolute inset-0 h-full w-full",
            fitMode === 'contain' ? "object-contain" : "object-cover"
          )}
          onError={() => {
            if (isLive) {
              setIsLive(false)
              setSnapshotTs(Date.now())
            } else {
              setStreamError(true)
            }
          }}
        />
      ) : (
        /* Fallback when stream is unreachable */
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-muted/10">
          <Video className="size-8 text-muted-foreground/40" />
          <p className="font-mono text-[11px] text-muted-foreground/60">Stream unavailable</p>
          <button
            className="rounded border border-border px-2 py-0.5 font-mono text-[10px] text-muted-foreground hover:bg-muted/30 transition-colors"
            onClick={() => {
              setStreamError(false)
              setSnapshotTs(Date.now())
            }}
          >
            Retry
          </button>
        </div>
      )}

      {/* Scanlines overlay — preserved for CCTV aesthetic */}
      <div className="absolute inset-0 pointer-events-none opacity-10 bg-[linear-gradient(rgba(255,255,255,0)_50%,rgba(0,0,0,0.35)_50%)] bg-[length:100%_3px]" />

      <Button
        type="button"
        size="icon-sm"
        variant="ghost"
        aria-label={isFullscreen ? 'Exit fullscreen camera feed' : 'Open fullscreen camera feed'}
        title={isFullscreen ? 'Exit fullscreen' : 'Fullscreen'}
        className="absolute right-2 top-1/2 z-10 -translate-y-1/2 border border-white/15 bg-black/55 text-white/80 shadow-lg backdrop-blur-sm hover:bg-black/80 hover:text-white focus-visible:border-white/40 focus-visible:ring-white/25"
        onClick={(event) => {
          event.stopPropagation()
          void toggleFullscreen()
        }}
      >
        {isFullscreen ? <Minimize2 /> : <Maximize2 />}
      </Button>

      {/* Top HUD */}
      <div className="absolute top-2 left-2 right-2 flex items-center justify-between font-mono text-[10px] sm:text-[11px] font-semibold text-white/90 drop-shadow-md">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              setIsLive((prev) => !prev)
            }}
            title={isLive ? 'Live stream active (click to switch to Snapshot mode)' : 'Snapshot mode active (click for 25 FPS live stream)'}
            className={cn(
              'flex items-center gap-1.5 rounded-sm px-2 py-0.5 border cursor-pointer select-none transition-colors backdrop-blur-sm',
              isLive
                ? 'bg-rose-950/70 border-rose-500/50 text-rose-200 hover:bg-rose-900/80'
                : 'bg-cyan-950/70 border-cyan-500/50 text-cyan-200 hover:bg-cyan-900/80',
            )}
          >
            <div className={cn('size-1.5 rounded-full', isLive ? 'bg-rose-500 animate-pulse' : 'bg-cyan-400')} />
            {isLive ? 'LIVE' : 'SNAPSHOT'}
          </button>
          <div className="rounded-sm bg-black/60 px-2 py-0.5 border border-white/10 truncate max-w-[120px]">
            {camera.name}
          </div>
        </div>
        <div
          className={cn(
            'rounded-sm px-2 py-0.5 border border-white/10 uppercase text-[9px] tracking-wide',
            camera.status === 'online'
              ? 'bg-emerald-900/60 text-emerald-300'
              : camera.status === 'degraded'
                ? 'bg-amber-900/60 text-amber-300'
                : 'bg-black/60 text-white/40',
          )}
        >
          {camera.status}
        </div>
      </div>

      {/* Bottom HUD */}
      <div className="absolute bottom-2 left-2 right-2 flex items-center justify-between font-mono text-[10px] text-white/70 drop-shadow-md">
        <div className="rounded-sm bg-black/60 px-2 py-0.5 border border-white/10 truncate max-w-[60%]">
          {camera.ipAddress ? `IP: ${camera.ipAddress}` : camera.id} | {camera.zone || 'General'}
        </div>
        <div className="rounded-sm bg-black/60 px-2 py-0.5 border border-white/10">
          <CCTVTimestamp />
        </div>
      </div>
    </div>
  )
}

function CameraPowerStrip({
  cameras,
  togglingId,
  canEdit,
  errorMsg,
  onToggleCamera,
  onOpenSettings,
  onClose,
}: {
  cameras: Array<{ id: string; name: string; zone?: string; ipAddress?: string; status: string; rtspUrl?: string; fps?: number }>
  togglingId: string | null
  canEdit: boolean
  errorMsg: string | null
  onToggleCamera: (cam: { id: string; name: string; status: string; rtspUrl?: string }) => void
  onOpenSettings: () => void
  onClose?: () => void
}) {
  const onlineCount = cameras.filter((c) => c.status === 'online').length

  return (
    <div className="border-b border-border/80 bg-card/95 px-3 py-2.5 backdrop-blur-md shrink-0">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
        <div className="flex items-center gap-2 text-xs">
          <Power className="size-3.5 text-emerald-400" />
          <span className="font-semibold text-foreground">Camera Feeds Power Control</span>
          <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
            {onlineCount}/{cameras.length} ON
          </span>
          {!canEdit && (
            <span className="text-[11px] text-muted-foreground">
              (Sign in as Operator/Admin to toggle cameras)
            </span>
          )}
        </div>
        <div className="flex items-center gap-1.5">
          <Button
            type="button"
            size="xs"
            variant="outline"
            onClick={onOpenSettings}
            className="h-7 gap-1.5 text-xs"
          >
            <Settings2 className="size-3" />
            <span>Configure Cameras</span>
          </Button>
          {onClose && (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              onClick={onClose}
              className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
              title="Hide camera controls"
            >
              <X className="size-3.5" />
            </Button>
          )}
        </div>
      </div>

      {errorMsg && (
        <p className="mb-2 rounded border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-[11px] text-rose-300">
          {errorMsg}
        </p>
      )}

      {cameras.length === 0 ? (
        <p className="text-xs text-muted-foreground py-1">
          No RTSP or webcam streams configured yet. Click <strong>Configure Cameras</strong> to add one.
        </p>
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
          {cameras.map((cam) => {
            const isOn = cam.status === 'online'
            const busy = togglingId === cam.id
            return (
              <button
                key={cam.id}
                type="button"
                disabled={busy || !canEdit}
                onClick={() => onToggleCamera(cam)}
                title={`${cam.name || cam.id} (${cam.id === 'webcam' ? 'Laptop Webcam' : cam.ipAddress || cam.zone || 'Camera'}) — click to turn ${isOn ? 'OFF' : 'ON'}`}
                className={cn(
                  'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-all',
                  isOn
                    ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25'
                    : 'border-border bg-background/80 text-muted-foreground hover:text-foreground hover:border-primary/40',
                  (busy || !canEdit) && 'opacity-60 cursor-not-allowed',
                  canEdit && !busy && 'cursor-pointer',
                )}
              >
                <Power className="size-3 shrink-0" />
                <span className="truncate max-w-[150px]">{cam.name || cam.id}</span>
                <span className="font-mono text-[10px] font-bold opacity-85">
                  {busy ? '...' : isOn ? 'ON' : 'OFF'}
                </span>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

// --- Presence & Passage Event Trail -----------------------------------------

const STATUS_FILTERS: Array<'all' | DetectionStatus> = [
  'all',
  'recognized',
  'flagged',
  'unknown',
]

const EPISODE_FILTERS = [
  { value: 'all', label: 'All Camera Visits' },
  { value: 'confirmed', label: '✓ Confirmed Only (>1s)' },
  { value: 'sustained', label: '⏱️ Sustained Dwell (>10s)' },
  { value: 'glance', label: '⚡ Instant Glances (<1s)' },
  { value: 'flagged', label: '🚨 Flagged / Alerts' },
] as const

function PresenceEventTrail() {
  const { mode, selectedBatchId } = useDashboardMode()
  const [viewMode, setViewMode] = useState<'episodes' | 'raw'>('episodes')
  const [gapThreshold, setGapThreshold] = useState<number>(300) // Default 5m Desk/Room aggregation for CCTV
  const [showTransientNoise, setShowTransientNoise] = useState(false)
  const [episodeFilter, setEpisodeFilter] = useState<'all' | 'confirmed' | 'sustained' | 'glance' | 'flagged'>('all')
  const [rawStatus, setRawStatus] = useState<'all' | DetectionStatus>('all')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(0)
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null)
  const [expandedEpisodeId, setExpandedEpisodeId] = useState<string | null>(null)

  // Sorting state
  type SortField = 'in_time' | 'out_time' | 'dwell' | 'subject' | 'camera' | 'confidence' | 'detections'
  const [sortField, setSortField] = useState<SortField>('in_time')
  const [sortDirection, setSortDirection] = useState<'asc' | 'desc'>('desc') // desc = newest / longest first

  const handleToggleSort = (field: SortField) => {
    if (sortField === field) {
      setSortDirection((prev) => (prev === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortField(field)
      setSortDirection(field === 'subject' || field === 'camera' ? 'asc' : 'desc')
    }
    setPage(0)
  }

  // Socket-pushed data: slow reconcile while realtime is healthy, fast poll when it is not.
  const trailPollMs = useRealtimeInterval(3000, mode === 'live')

  // 1. Fetch Aggregated Camera Presence Episodes (In/Out & Dwell)
  const { data: episodes = [], isLoading: episodesLoading } = useQuery({
    queryKey: ['camera-episodes', mode, selectedBatchId, gapThreshold, showTransientNoise],
    queryFn: () => fetchCameraEpisodes(150, mode, selectedBatchId ?? undefined, undefined, undefined, gapThreshold, 0, 0, !showTransientNoise),
    refetchInterval: trailPollMs,
  })

  // 2. Fetch Granular Raw Detection Logs
  const { data: rawLogs = [], isLoading: logsLoading } = useQuery({
    queryKey: ['face-logs', mode, selectedBatchId],
    queryFn: () => fetchFaceLogs(150, 0, mode, selectedBatchId ?? undefined),
    refetchInterval: trailPollMs,
  })

  // Base episodes respecting transient noise filter
  const baseEpisodes = useMemo(() => {
    return episodes.filter((ep) => {
      if (!showTransientNoise) {
        const isTransientNoise =
          (ep.subjectName.startsWith('Transient ') || ep.subjectName.startsWith('Subject ') || ep.role === 'visitor') &&
          ep.detectionCount < 2 &&
          ep.peakConfidence < 52
        if (isTransientNoise) return false
      }
      return true
    })
  }, [episodes, showTransientNoise])

  // Confirmed vs Glance metrics based on base episodes
  const confirmedCount = useMemo(() => baseEpisodes.filter(e => e.dwellSeconds >= 1.0).length, [baseEpisodes])
  const glanceCount = useMemo(() => baseEpisodes.filter(e => e.dwellSeconds < 1.0).length, [baseEpisodes])

  // Filter Episodes
  const filteredEpisodes = useMemo(() => {
    return baseEpisodes.filter((ep) => {
      if (episodeFilter === 'flagged' && ep.status !== 'flagged') return false
      if (episodeFilter === 'confirmed' && ep.dwellSeconds < 1.0) return false
      if (episodeFilter === 'sustained' && ep.dwellSeconds < 10.0) return false
      if (episodeFilter === 'glance' && ep.dwellSeconds >= 1.0) return false
      if (query) {
        const q = query.toLowerCase()
        return (
          ep.id.toLowerCase().includes(q) ||
          ep.cameraName.toLowerCase().includes(q) ||
          ep.cameraId.toLowerCase().includes(q) ||
          ep.subjectName.toLowerCase().includes(q) ||
          (ep.zone?.toLowerCase().includes(q) ?? false) ||
          ep.direction.toLowerCase().includes(q)
        )
      }
      return true
    })
  }, [baseEpisodes, episodeFilter, query])

  // Filter Raw Logs
  const filteredRawLogs = useMemo(() => {
    return rawLogs.filter((l) => {
      if (rawStatus !== 'all' && l.status !== rawStatus) return false
      if (query) {
        const q = query.toLowerCase()
        return (
          l.id.toLowerCase().includes(q) ||
          l.cameraName.toLowerCase().includes(q) ||
          l.cameraId.toLowerCase().includes(q) ||
          (l.profileName?.toLowerCase().includes(q) ?? false)
        )
      }
      return true
    })
  }, [rawLogs, rawStatus, query])

  // Sort Episodes
  const sortedEpisodes = useMemo(() => {
    return [...filteredEpisodes].sort((a, b) => {
      let cmp = 0
      switch (sortField) {
        case 'in_time':
          cmp = new Date(a.inTime).getTime() - new Date(b.inTime).getTime()
          break
        case 'out_time':
          cmp = new Date(a.outTime).getTime() - new Date(b.outTime).getTime()
          break
        case 'dwell':
          cmp = a.dwellSeconds - b.dwellSeconds
          break
        case 'subject':
          cmp = a.subjectName.localeCompare(b.subjectName)
          break
        case 'camera':
          cmp = a.cameraName.localeCompare(b.cameraName)
          break
        case 'confidence':
          cmp = a.peakConfidence - b.peakConfidence
          break
        case 'detections':
          cmp = a.detectionCount - b.detectionCount
          break
      }
      return sortDirection === 'asc' ? cmp : -cmp
    })
  }, [filteredEpisodes, sortField, sortDirection])

  // Sort Raw Logs
  const sortedRawLogs = useMemo(() => {
    return [...filteredRawLogs].sort((a, b) => {
      let cmp = 0
      switch (sortField) {
        case 'in_time':
        case 'out_time':
          cmp = new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
          break
        case 'subject':
          cmp = (a.profileName || 'Unregistered').localeCompare(b.profileName || 'Unregistered')
          break
        case 'camera':
          cmp = a.cameraName.localeCompare(b.cameraName)
          break
        case 'confidence':
          cmp = (a.confidence || 0) - (b.confidence || 0)
          break
        default:
          cmp = new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
      }
      return sortDirection === 'asc' ? cmp : -cmp
    })
  }, [filteredRawLogs, sortField, sortDirection])

  const totalCount = viewMode === 'episodes' ? sortedEpisodes.length : sortedRawLogs.length
  const pageCount = Math.max(1, Math.ceil(totalCount / PAGE_SIZE))
  const current = Math.min(page, pageCount - 1)
  const episodeRows = sortedEpisodes.slice(current * PAGE_SIZE, current * PAGE_SIZE + PAGE_SIZE)
  const rawRows = sortedRawLogs.slice(current * PAGE_SIZE, current * PAGE_SIZE + PAGE_SIZE)

  const handleInvestigateInForensic = (ep: CameraEpisode) => {
    // Dispatch tab switch to Forensic Search
    window.dispatchEvent(new CustomEvent('switch-dashboard-tab', { detail: 'forensic' }))
  }

  return (
    <Card className="gap-0 py-0 border-border/70 shadow-lg">
      <LineageDrawer eventId={selectedEventId} onClose={() => setSelectedEventId(null)} />
      
      <CardHeader className="border-b border-border py-3">
        <SectionHeading
          icon={Footprints}
          title={mode === 'archive' ? 'Archive Event Trail' : 'Camera Presence & Event Trail'}
          count={viewMode === 'episodes' ? episodes.length : rawLogs.length}
          description="Subject spatial tracking across cameras: discrete Entry (IN), Exit (OUT), and Dwell duration episodes"
          action={
            <div className="flex items-center gap-2">
              {/* Search input */}
              <div className="relative">
                <Search className="absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
                <Input
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value)
                    setPage(0)
                  }}
                  placeholder={viewMode === 'episodes' ? 'Search subject / camera / zone...' : 'Search raw event ID / subject...'}
                  className="h-8 w-56 pl-8 text-xs"
                />
              </div>

              {/* View Switcher: Episodes vs Raw */}
              <div className="flex rounded-md bg-muted p-0.5 border border-border/60">
                <button
                  type="button"
                  onClick={() => { setViewMode('episodes'); setPage(0); }}
                  className={cn(
                    "text-[11px] px-2.5 py-1 rounded transition-colors font-medium flex items-center gap-1.5",
                    viewMode === 'episodes'
                      ? "bg-background text-foreground shadow-sm font-semibold"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Footprints className="size-3 text-info" />
                  <span>In / Out Events</span>
                  <Badge variant="secondary" className="px-1 text-[9px] h-4 font-mono ml-0.5">
                    {episodes.length}
                  </Badge>
                </button>
                <button
                  type="button"
                  onClick={() => { setViewMode('raw'); setPage(0); }}
                  className={cn(
                    "text-[11px] px-2.5 py-1 rounded transition-colors font-medium flex items-center gap-1.5",
                    viewMode === 'raw'
                      ? "bg-background text-foreground shadow-sm font-semibold"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Layers className="size-3" />
                  <span>Raw Frames</span>
                  <Badge variant="outline" className="px-1 text-[9px] h-4 font-mono ml-0.5">
                    {rawLogs.length}
                  </Badge>
                </button>
              </div>
            </div>
          }
        />

        {/* Sub-Filters */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border/40">
          <div className="flex flex-wrap items-center gap-1.5">
            {viewMode === 'episodes' ? (
              [
                { value: 'all' as const, label: 'All Visits', count: baseEpisodes.length },
                { value: 'confirmed' as const, label: '✓ Confirmed Only (>1s)', count: confirmedCount },
                { value: 'glance' as const, label: '⚡ Instant Glances (<1s)', count: glanceCount },
                { value: 'sustained' as const, label: '⏱️ Sustained Dwell (>10s)', count: baseEpisodes.filter(e => e.dwellSeconds >= 10.0).length },
                { value: 'flagged' as const, label: '🚨 Flagged', count: baseEpisodes.filter(e => e.status === 'flagged').length },
              ].map((f) => (
                <Button
                  key={f.value}
                  size="xs"
                  variant={episodeFilter === f.value ? 'secondary' : 'ghost'}
                  className={cn(
                    'text-[11px] h-7 gap-1.5',
                    episodeFilter === f.value && 'ring-1 ring-inset ring-border font-medium bg-muted'
                  )}
                  onClick={() => {
                    setEpisodeFilter(f.value)
                    setPage(0)
                  }}
                >
                  <span>{f.label}</span>
                  <span className={cn(
                    "text-[9px] font-mono px-1 rounded",
                    episodeFilter === f.value ? "bg-background text-foreground font-semibold" : "text-muted-foreground bg-muted/60"
                  )}>
                    {f.count}
                  </span>
                </Button>
              ))
            ) : (
              STATUS_FILTERS.map((s) => (
                <Button
                  key={s}
                  size="xs"
                  variant={rawStatus === s ? 'secondary' : 'ghost'}
                  className={cn('capitalize text-[11px] h-7', rawStatus === s && 'ring-1 ring-inset ring-border font-medium')}
                  onClick={() => {
                    setRawStatus(s)
                    setPage(0)
                  }}
                >
                  {s === 'all' ? 'All Raw Logs' : statusLabel[s]}
                </Button>
              ))
            )}
          </div>

          <div className="flex items-center gap-2">
            {/* Sort Dropdown */}
            <div className="flex items-center gap-1.5 text-[11px] bg-muted/40 px-2 py-0.5 rounded border border-border/50">
              <ArrowUpDown className="size-3 text-info shrink-0" />
              <span className="text-muted-foreground font-mono text-[10px]">Sort:</span>
              <select
                value={`${sortField}-${sortDirection}`}
                onChange={(e) => {
                  const [f, d] = e.target.value.split('-') as [SortField, 'asc' | 'desc']
                  setSortField(f)
                  setSortDirection(d)
                  setPage(0)
                }}
                className="bg-transparent text-[11px] font-mono text-foreground focus:outline-none cursor-pointer"
              >
                <option value="in_time-desc" className="bg-popover text-popover-foreground">🕒 Recent First (Newest Entry)</option>
                <option value="in_time-asc" className="bg-popover text-popover-foreground">⏳ Timeline Order (Oldest Entry)</option>
                <option value="dwell-desc" className="bg-popover text-popover-foreground">⏱️ Longest Dwell (High Presence)</option>
                <option value="dwell-asc" className="bg-popover text-popover-foreground">⚡ Shortest Dwell</option>
                <option value="confidence-desc" className="bg-popover text-popover-foreground">🎯 Peak Confidence (High → Low)</option>
                <option value="detections-desc" className="bg-popover text-popover-foreground">🎞️ Frame Count (Most Frames)</option>
                <option value="subject-asc" className="bg-popover text-popover-foreground">👤 Subject Name (A → Z)</option>
                <option value="camera-asc" className="bg-popover text-popover-foreground">📹 Camera Name (A → Z)</option>
              </select>
            </div>

            {viewMode === 'episodes' && (
              <div className="flex items-center gap-1.5 text-[11px] bg-muted/40 px-2 py-0.5 rounded border border-border/50">
                <SlidersHorizontal className="size-3 text-info shrink-0" />
                <span className="text-muted-foreground font-mono text-[10px]">Gap:</span>
                <select
                  value={gapThreshold}
                  onChange={(e) => {
                    setGapThreshold(parseInt(e.target.value))
                    setPage(0)
                  }}
                  className="bg-transparent text-[11px] font-mono text-foreground focus:outline-none cursor-pointer"
                >
                  <option value={15} className="bg-popover text-popover-foreground">15s Walk</option>
                  <option value={45} className="bg-popover text-popover-foreground">45s Transit</option>
                  <option value={90} className="bg-popover text-popover-foreground">90s Area</option>
                  <option value={300} className="bg-popover text-popover-foreground">5m Desk</option>
                  <option value={900} className="bg-popover text-popover-foreground">15m Room</option>
                  <option value={1800} className="bg-popover text-popover-foreground">30m Shift</option>
                </select>
              </div>
            )}

            {viewMode === 'episodes' && (
              <Button
                size="xs"
                variant={showTransientNoise ? "secondary" : "ghost"}
                onClick={() => {
                  setShowTransientNoise(!showTransientNoise)
                  setPage(0)
                }}
                className={cn(
                  "text-[10px] h-6 px-2 gap-1 font-mono transition-colors border",
                  showTransientNoise
                    ? "bg-amber-500/10 text-amber-400 border-amber-500/30 font-semibold"
                    : "text-muted-foreground hover:text-foreground border-border/40"
                )}
                title={showTransientNoise ? "Click to suppress fleeting 1-frame background noise" : "Click to view raw single-frame background noise"}
              >
                <Sparkles className="size-2.5" />
                {showTransientNoise ? "Showing Forensic Noise" : "Hide Transient Noise"}
              </Button>
            )}

            <div className="text-[11px] text-muted-foreground font-mono flex items-center gap-1.5">
              {viewMode === 'episodes' ? (
                <span className="flex items-center gap-1 text-info/90">
                  <Sparkles className="size-3 text-info" />
                  Aggregated {rawLogs.length} frames into {baseEpisodes.length} visits
                  {!showTransientNoise && episodes.length > baseEpisodes.length && (
                    <span className="text-[10px] text-muted-foreground/80">
                      ({episodes.length - baseEpisodes.length} fleeting glances suppressed)
                    </span>
                  )}
                </span>
              ) : (
                <span>Showing individual frame-by-frame audit logs</span>
              )}
            </div>
          </div>
        </div>
      </CardHeader>

      <CardContent className="p-0">
        {/* ================= VIEW MODE 1: In / Out Camera Presence Episodes ================= */}
        {viewMode === 'episodes' ? (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent bg-muted/20 text-[11px]">
                <TableHead
                  className="pl-4 cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('subject')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>Subject</span>
                    {sortField === 'subject' ? (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    ) : (
                      <ArrowUpDown className="size-2.5 text-muted-foreground/40" />
                    )}
                  </div>
                </TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('camera')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>Camera & Zone</span>
                    {sortField === 'camera' ? (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    ) : (
                      <ArrowUpDown className="size-2.5 text-muted-foreground/40" />
                    )}
                  </div>
                </TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('in_time')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>🟢 IN (Entry)</span>
                    {sortField === 'in_time' ? (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    ) : (
                      <ArrowUpDown className="size-2.5 text-muted-foreground/40" />
                    )}
                  </div>
                </TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('out_time')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>🔴 OUT (Exit)</span>
                    {sortField === 'out_time' ? (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    ) : (
                      <ArrowUpDown className="size-2.5 text-muted-foreground/40" />
                    )}
                  </div>
                </TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('dwell')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>Dwell Duration</span>
                    {sortField === 'dwell' ? (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    ) : (
                      <ArrowUpDown className="size-2.5 text-muted-foreground/40" />
                    )}
                  </div>
                </TableHead>
                <TableHead>Movement Flow</TableHead>
                <TableHead>Transit Handoff</TableHead>
                <TableHead className="pr-4 text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {episodeRows.map((ep) => {
                const isExpanded = expandedEpisodeId === ep.id
                return (
                  <Fragment key={ep.id}>
                    <TableRow key={`${ep.id}-main`} className={cn("transition-colors", ep.isActive && "bg-info/5")}>
                      {/* 1. Subject */}
                      <TableCell className="pl-4">
                        <div className="flex items-center gap-2.5">
                          <FaceTile
                            tone={ep.snapshotTone}
                            image={ep.inFaceImage || ep.outFaceImage}
                            size="md"
                            flagged={ep.status === 'flagged'}
                          />
                          <div className="flex flex-col min-w-0">
                            <div className="flex items-center gap-1.5">
                              <span className="text-sm font-semibold text-foreground truncate">
                                {ep.subjectName}
                              </span>
                              <RoleBadge role={ep.role as any} />
                            </div>
                            <span className="text-[10px] font-mono text-muted-foreground truncate">
                              {ep.subjectId ? ep.subjectId.slice(0, 16) : 'Unregistered'}
                            </span>
                          </div>
                        </div>
                      </TableCell>

                      {/* 2. Camera & Zone */}
                      <TableCell>
                        <div className="flex flex-col">
                          <span className="text-xs font-medium text-foreground">{ep.cameraName}</span>
                          <span className="text-[10px] font-mono text-muted-foreground">{ep.zone || ep.cameraId}</span>
                        </div>
                      </TableCell>

                      {/* 3. IN (Entry) */}
                      <TableCell>
                        <div className="flex items-center gap-2">
                          {ep.inFaceImage ? (
                            <img
                              src={ep.inFaceImage.startsWith('data:') ? ep.inFaceImage : `data:image/jpeg;base64,${ep.inFaceImage}`}
                              alt="Entry crop"
                              className="size-7 rounded object-cover ring-1 ring-emerald-500/50 shrink-0"
                            />
                          ) : (
                            <div className="size-7 rounded bg-emerald-500/10 border border-emerald-500/30 flex items-center justify-center shrink-0">
                              <LogIn className="size-3.5 text-emerald-400" />
                            </div>
                          )}
                          <div className="flex flex-col">
                            <span className="inline-flex items-center gap-1 font-mono text-xs font-semibold text-emerald-400">
                              <LogIn className="size-2.5" /> {formatTime(ep.inTime)}
                            </span>
                            <span className="text-[9px] text-muted-foreground">Entry Detected</span>
                          </div>
                        </div>
                      </TableCell>

                      {/* 4. OUT (Exit) */}
                      <TableCell>
                        {ep.isActive ? (
                          <div className="flex items-center gap-1.5">
                            <span className="relative flex size-2">
                              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-info opacity-75" />
                              <span className="relative inline-flex rounded-full size-2 bg-info" />
                            </span>
                            <span className="text-xs font-semibold text-info font-mono">Present Now</span>
                          </div>
                        ) : ep.dwellSeconds === 0 ? (
                          <div className="flex items-center gap-2">
                            <div className="size-7 rounded bg-muted/30 border border-border/40 flex items-center justify-center shrink-0">
                              <Clock className="size-3 text-muted-foreground/60" />
                            </div>
                            <div className="flex flex-col">
                              <span className="font-mono text-xs text-muted-foreground">
                                --:--:--
                              </span>
                              <span className="text-[9px] text-muted-foreground/80">Single sighting</span>
                            </div>
                          </div>
                        ) : (
                          <div className="flex items-center gap-2">
                            {ep.outFaceImage ? (
                              <img
                                src={ep.outFaceImage.startsWith('data:') ? ep.outFaceImage : `data:image/jpeg;base64,${ep.outFaceImage}`}
                                alt="Exit crop"
                                className="size-7 rounded object-cover ring-1 ring-rose-500/50 shrink-0"
                              />
                            ) : (
                              <div className="size-7 rounded bg-rose-500/10 border border-rose-500/30 flex items-center justify-center shrink-0">
                                <LogOut className="size-3.5 text-rose-400" />
                              </div>
                            )}
                            <div className="flex flex-col">
                              <span className="inline-flex items-center gap-1 font-mono text-xs font-semibold text-rose-400">
                                <LogOut className="size-2.5" /> {formatTime(ep.outTime)}
                              </span>
                              <span className="text-[9px] text-muted-foreground">Exit Detected</span>
                            </div>
                          </div>
                        )}
                      </TableCell>

                      {/* 5. Dwell Duration */}
                      <TableCell>
                        <div className="flex flex-col gap-1">
                          <div className="flex items-center gap-1.5">
                            {ep.dwellSeconds === 0 ? (
                              <Badge
                                variant="outline"
                                className="font-mono text-[10px] px-1.5 py-0 border-border/60 text-muted-foreground bg-muted/20 flex items-center gap-1"
                              >
                                <Sparkles className="size-2.5 text-amber-400" />
                                ⚡ Instant Glance (&lt;1s)
                              </Badge>
                            ) : (
                              <Badge
                                variant="outline"
                                className={cn(
                                  "font-mono text-[11px] px-1.5 py-0 flex items-center gap-1 font-semibold",
                                  ep.dwellSeconds > 60 ? "border-amber-500/40 text-amber-400 bg-amber-500/10" :
                                  ep.dwellSeconds >= 5 ? "border-info/40 text-info bg-info/10" :
                                  "border-emerald-500/40 text-emerald-400 bg-emerald-500/10"
                                )}
                              >
                                <Clock className="size-2.5" />
                                {ep.dwellSeconds >= 60
                                  ? `${(ep.dwellSeconds / 60).toFixed(1)}m dwell`
                                  : `${ep.dwellSeconds.toFixed(1)}s dwell`}
                              </Badge>
                            )}
                          </div>
                          <span className="text-[10px] text-muted-foreground font-mono">
                            {ep.detectionCount} {ep.detectionCount === 1 ? 'frame' : 'frames'} · {ep.peakConfidence.toFixed(0)}% peak
                          </span>
                        </div>
                      </TableCell>

                      {/* 6. Movement Flow */}
                      <TableCell>
                        <div className="flex items-center gap-1.5">
                          {ep.dwellSeconds === 0 ? (
                            <span className="text-[11px] text-muted-foreground font-medium flex items-center gap-1 bg-muted/20 px-2 py-0.5 rounded border border-border/30">
                              <Sparkles className="size-2.5 text-amber-400/80" /> Fleeting Sighting
                            </span>
                          ) : (
                            <span className="text-xs text-foreground font-medium flex items-center gap-1 bg-muted/40 px-2 py-0.5 rounded border border-border/40">
                              <Compass className="size-3 text-info" /> {ep.direction}
                            </span>
                          )}
                        </div>
                      </TableCell>

                      {/* 7. Transit Handoff */}
                      <TableCell>
                        {ep.nextCameraName ? (
                          <div className="flex items-center gap-1 text-[11px] font-mono text-info bg-info/10 border border-info/30 px-2 py-0.5 rounded">
                            <ArrowRight className="size-3 text-info shrink-0" />
                            <span className="truncate max-w-[110px] font-medium">{ep.nextCameraName}</span>
                            {ep.transitSeconds != null && (
                              <span className="text-[9px] text-muted-foreground">({ep.transitSeconds}s)</span>
                            )}
                          </div>
                        ) : (
                          <span className="text-[11px] text-muted-foreground/60 font-mono">End of route</span>
                        )}
                      </TableCell>

                      {/* 8. Actions */}
                      <TableCell className="pr-4 text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          <Button
                            size="xs"
                            variant="outline"
                            className="h-7 gap-1 font-mono text-[11px] hover:border-info hover:text-info"
                            title="Trace subject trajectory across all cameras"
                            onClick={() => handleInvestigateInForensic(ep)}
                          >
                            <Search className="size-3 text-info" />
                            <span>Trajectory</span>
                          </Button>
                          <Button
                            size="xs"
                            variant="ghost"
                            className="h-7 px-2 font-mono text-[11px]"
                            title="Toggle individual frame detections"
                            onClick={() => setExpandedEpisodeId(isExpanded ? null : ep.id)}
                          >
                            {isExpanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                          </Button>
                        </div>
                      </TableCell>
                    </TableRow>

                    {/* Inline Expandable Frame Chips */}
                    {isExpanded && (
                      <TableRow className="bg-muted/30 border-y border-border/80">
                        <TableCell colSpan={8} className="p-3 pl-8">
                          <div className="space-y-2">
                            <div className="flex items-center justify-between">
                              <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider flex items-center gap-1.5">
                                <Layers className="size-3 text-info" /> Frame Detections Inside This Passage Episode ({ep.detectionIds.length})
                              </span>
                              <Button
                                size="xs"
                                variant="outline"
                                className="h-6 gap-1 text-[10px]"
                                onClick={() => setSelectedEventId(ep.detectionIds[0])}
                              >
                                <Workflow className="size-2.5 text-primary" /> View Lineage Audit
                              </Button>
                            </div>
                            <div className="flex flex-wrap gap-2 pt-1">
                              {ep.detectionIds.map((dId, idx) => (
                                <div
                                  key={dId}
                                  className="flex items-center gap-1.5 bg-card border border-border px-2 py-1 rounded text-[10px] font-mono text-muted-foreground hover:border-info/50 cursor-pointer"
                                  onClick={() => setSelectedEventId(dId)}
                                >
                                  <span className="size-1.5 rounded-full bg-info" />
                                  <span>Frame #{idx + 1}</span>
                                  <span className="text-foreground/80">({dId.slice(0, 8)})</span>
                                </div>
                              ))}
                            </div>
                          </div>
                        </TableCell>
                      </TableRow>
                    )}
                  </Fragment>
                )
              })}
              {episodeRows.length === 0 && (
                <TableRow className="hover:bg-transparent">
                  <TableCell colSpan={8} className="py-12 text-center text-muted-foreground">
                    No camera presence episodes match the current filter.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        ) : (
          /* ================= VIEW MODE 2: Granular Raw Detection Log ================= */
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent bg-muted/20 text-[11px]">
                <TableHead className="pl-4">Snapshot</TableHead>
                <TableHead>Event ID</TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('subject')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>Subject</span>
                    {sortField === 'subject' && (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    )}
                  </div>
                </TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('camera')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>Camera</span>
                    {sortField === 'camera' && (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    )}
                  </div>
                </TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('in_time')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>Time (IST)</span>
                    {sortField === 'in_time' && (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    )}
                  </div>
                </TableHead>
                <TableHead
                  className="cursor-pointer select-none hover:text-foreground transition-colors"
                  onClick={() => handleToggleSort('confidence')}
                >
                  <div className="flex items-center gap-1 font-semibold">
                    <span>Confidence</span>
                    {sortField === 'confidence' && (
                      sortDirection === 'asc' ? <ChevronUp className="size-3 text-info" /> : <ChevronDown className="size-3 text-info" />
                    )}
                  </div>
                </TableHead>
                <TableHead>Liveness</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="pr-4 text-right">Lineage</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rawRows.map((l) => (
                <TableRow key={l.id}>
                  <TableCell className="pl-4">
                    <FaceTile
                      tone={l.snapshotTone}
                      size="sm"
                      flagged={l.status === 'flagged'}
                    />
                  </TableCell>
                  <TableCell className="font-mono text-xs text-muted-foreground">
                    {l.id}
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2.5">
                      <FaceTile tone={l.snapshotTone} image={l.faceImage} size="sm" />
                      <span className="text-sm">
                        {l.profileName ?? (
                          <span className="text-muted-foreground">Unidentified</span>
                        )}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell className="text-sm text-muted-foreground">
                    <span className="font-mono text-xs">{l.cameraId}</span>{' '}
                    {l.cameraName}
                  </TableCell>
                  <TableCell className="font-mono text-xs tabular-nums text-muted-foreground" title={formatDateTime(l.timestamp)}>
                    {formatTime(l.timestamp)} <span className="text-[10px] text-muted-foreground/60 font-sans">IST</span>
                  </TableCell>
                  <TableCell>
                    <ConfidenceMeter value={l.confidence} />
                  </TableCell>
                  <TableCell className="font-mono text-xs tabular-nums text-muted-foreground">
                    {l.livenessScore}
                  </TableCell>
                  <TableCell>
                    <StatusBadge status={l.status} />
                  </TableCell>
                  <TableCell className="pr-4 text-right">
                    <Button
                      size="xs"
                      variant="outline"
                      className="h-7 gap-1 font-mono text-[11px]"
                      onClick={() => setSelectedEventId(l.id)}
                    >
                      <Workflow className="size-3 text-primary" />
                      <span>Lineage</span>
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
              {rawRows.length === 0 && (
                <TableRow className="hover:bg-transparent">
                  <TableCell colSpan={9} className="py-10 text-center text-muted-foreground">
                    No raw events match the current filters.
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        )}
      </CardContent>

      {/* Pagination Footer */}
      <div className="flex items-center justify-between border-t border-border px-4 py-2.5 bg-card/40">
        <p className="font-mono text-xs text-muted-foreground">
          Page {current + 1} / {pageCount} · {totalCount} {viewMode === 'episodes' ? 'presence episodes' : 'raw detections'}
        </p>
        <div className="flex gap-1.5">
          <Button
            size="icon-sm"
            variant="outline"
            disabled={current === 0}
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            aria-label="Previous page"
          >
            <ChevronLeft />
          </Button>
          <Button
            size="icon-sm"
            variant="outline"
            disabled={current >= pageCount - 1}
            onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}
            aria-label="Next page"
          >
            <ChevronRight />
          </Button>
        </div>
      </div>
    </Card>
  )
}

// --- Professional CCTV DVR Station (Full-Screen CCTV Live, Focus & Marquee Zoom) ---

function calculateOptimalGrid(
  width: number,
  height: number,
  count: number,
): { cols: number; rows: number } {
  if (count <= 1) return { cols: 1, rows: 1 }
  if (width <= 0 || height <= 0) {
    if (count <= 2) return { cols: count, rows: 1 }
    if (count <= 4) return { cols: 2, rows: 2 }
    if (count <= 6) return { cols: 3, rows: 2 }
    const c = Math.ceil(Math.sqrt(count))
    return { cols: c, rows: Math.ceil(count / c) }
  }

  const targetAspect = 16 / 9
  let bestCols = 1
  let bestRows = count
  let bestScore = Infinity

  for (let cols = 1; cols <= count; cols++) {
    const rows = Math.ceil(count / cols)
    const cellW = width / cols
    const cellH = height / rows
    const cellAspect = cellW / cellH

    const aspectDiff = Math.abs(Math.log(cellAspect / targetAspect))
    const emptySlots = (cols * rows) - count

    // Score balances optimal aspect ratio and minimum empty cells
    const score = aspectDiff * 10 + emptySlots * 2.5

    if (score < bestScore) {
      bestScore = score
      bestCols = cols
      bestRows = rows
    }
  }

  return { cols: bestCols, rows: bestRows }
}

function FocusedCameraView({
  camera,
  cameras,
  onBackToGrid,
  onSelectCamera,
  fitMode,
  onToggleFitMode,
  isFullscreen,
  onToggleFullscreen,
  onlineCount,
  totalCameraCount,
  showCameraBar,
  onToggleCameraBar,
  showAlertsSidebar,
  onToggleAlertsSidebar,
  renderCameraBar,
}: {
  camera: { id: string; name: string; ipAddress?: string; zone?: string; status: string }
  cameras: Array<{ id: string; name: string; ipAddress?: string; zone?: string; status: string }>
  onBackToGrid: () => void
  onSelectCamera: (id: string) => void
  fitMode: 'cover' | 'contain'
  onToggleFitMode: () => void
  isFullscreen?: boolean
  onToggleFullscreen?: () => void
  onlineCount?: number
  totalCameraCount?: number
  showCameraBar?: boolean
  onToggleCameraBar?: () => void
  showAlertsSidebar?: boolean
  onToggleAlertsSidebar?: () => void
  renderCameraBar?: React.ReactNode
}) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [ticket, setTicket] = useState<string | null>(null)
  const [streamError, setStreamError] = useState(false)
  const [useSnapshotFallback, setUseSnapshotFallback] = useState(false)
  const [isLive, setIsLive] = useState(true)
  const [snapshotTs, setSnapshotTs] = useState<number>(() => Date.now())

  // Digital PTZ Zoom & Pan
  const [zoom, setZoom] = useState(1.0)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [isBoxZoomMode, setIsBoxZoomMode] = useState(false)
  const [boxSelection, setBoxSelection] = useState<{
    startX: number
    startY: number
    currentX: number
    currentY: number
  } | null>(null)
  const [isPanning, setIsPanning] = useState(false)
  const [panStart, setPanStart] = useState<{ x: number; y: number } | null>(null)

  // Periodic CCTV frame refresh loop when snapshot fallback/mode is active
  useEffect(() => {
    if ((isLive && !useSnapshotFallback) || camera.status === 'offline') return
    const interval = setInterval(() => {
      setSnapshotTs(Date.now())
    }, 500)
    return () => clearInterval(interval)
  }, [isLive, useSnapshotFallback, camera.status])

  // Current camera index for Prev/Next navigation
  const currentIndex = cameras.findIndex((c) => c.id === camera.id)
  const prevCamera = cameras[(currentIndex - 1 + cameras.length) % cameras.length]
  const nextCamera = cameras[(currentIndex + 1) % cameras.length]

  // Fetch ticket for stream
  useEffect(() => {
    let cancelled = false
    setStreamError(false)
    setUseSnapshotFallback(false)
    getCameraStreamTicket(camera.id).then((t) => {
      if (!cancelled && t) setTicket(t)
    })
    return () => {
      cancelled = true
    }
  }, [camera.id, isLive])

  // Reset zoom & pan on camera switch
  useEffect(() => {
    setZoom(1.0)
    setPan({ x: 0, y: 0 })
    setIsBoxZoomMode(false)
    setBoxSelection(null)
  }, [camera.id])

  // Keyboard navigation
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (zoom > 1.0) {
          setZoom(1.0)
          setPan({ x: 0, y: 0 })
        } else {
          onBackToGrid()
        }
      } else if (e.key === 'ArrowLeft') {
        if (prevCamera) onSelectCamera(prevCamera.id)
      } else if (e.key === 'ArrowRight') {
        if (nextCamera) onSelectCamera(nextCamera.id)
      } else if (e.key === '+' || e.key === '=') {
        setZoom((z) => Math.min(8.0, +(z + 0.5).toFixed(1)))
      } else if (e.key === '-' || e.key === '_') {
        setZoom((z) => {
          const next = Math.max(1.0, +(z - 0.5).toFixed(1))
          if (next === 1.0) setPan({ x: 0, y: 0 })
          return next
        })
      } else if (e.key === '0') {
        setZoom(1.0)
        setPan({ x: 0, y: 0 })
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [zoom, prevCamera, nextCamera, onBackToGrid, onSelectCamera])

  const streamSrc = useMemo(() => {
    if (isLive && !useSnapshotFallback) {
      return getCameraStreamUrl(camera.id, ticket)
    }
    const base = getCameraSnapshotUrl(camera.id)
    const sep = base.includes('?') ? '&' : '?'
    return `${base}${sep}_t=${snapshotTs}`
  }, [camera.id, isLive, useSnapshotFallback, ticket, snapshotTs])

  const handleZoomIn = () => {
    setZoom((z) => Math.min(8.0, +(z + 0.5).toFixed(1)))
  }

  const handleZoomOut = () => {
    setZoom((z) => {
      const next = Math.max(1.0, +(z - 0.5).toFixed(1))
      if (next === 1.0) setPan({ x: 0, y: 0 })
      return next
    })
  }

  const handleResetZoom = () => {
    setZoom(1.0)
    setPan({ x: 0, y: 0 })
    setIsBoxZoomMode(false)
    setBoxSelection(null)
  }

  // Mouse handlers for Marquee Box Zoom & Pan
  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!containerRef.current) return
    const rect = containerRef.current.getBoundingClientRect()
    const x = e.clientX - rect.left
    const y = e.clientY - rect.top

    if (isBoxZoomMode || e.shiftKey) {
      setBoxSelection({ startX: x, startY: y, currentX: x, currentY: y })
    } else if (zoom > 1.0) {
      setIsPanning(true)
      setPanStart({ x: e.clientX - pan.x, y: e.clientY - pan.y })
    }
  }

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!containerRef.current) return
    const rect = containerRef.current.getBoundingClientRect()

    if (boxSelection) {
      const x = Math.max(0, Math.min(rect.width, e.clientX - rect.left))
      const y = Math.max(0, Math.min(rect.height, e.clientY - rect.top))
      setBoxSelection((prev) => (prev ? { ...prev, currentX: x, currentY: y } : null))
    } else if (isPanning && panStart) {
      const newPanX = e.clientX - panStart.x
      const newPanY = e.clientY - panStart.y
      const maxPanX = ((zoom - 1) * rect.width) / 2
      const maxPanY = ((zoom - 1) * rect.height) / 2
      setPan({
        x: Math.max(-maxPanX, Math.min(maxPanX, newPanX)),
        y: Math.max(-maxPanY, Math.min(maxPanY, newPanY)),
      })
    }
  }

  const handleMouseUp = () => {
    if (boxSelection && containerRef.current) {
      const rect = containerRef.current.getBoundingClientRect()
      const boxW = Math.abs(boxSelection.currentX - boxSelection.startX)
      const boxH = Math.abs(boxSelection.currentY - boxSelection.startY)

      if (boxW > 25 && boxH > 25) {
        const scaleMultiplier = Math.min(rect.width / boxW, rect.height / boxH)
        const targetZoom = Math.min(8.0, +(zoom * scaleMultiplier).toFixed(1))

        const boxCenterX = Math.min(boxSelection.startX, boxSelection.currentX) + boxW / 2
        const boxCenterY = Math.min(boxSelection.startY, boxSelection.currentY) + boxH / 2
        const offsetX = (rect.width / 2 - boxCenterX) * (targetZoom / zoom)
        const offsetY = (rect.height / 2 - boxCenterY) * (targetZoom / zoom)

        const maxPanX = ((targetZoom - 1) * rect.width) / 2
        const maxPanY = ((targetZoom - 1) * rect.height) / 2

        setZoom(targetZoom)
        setPan({
          x: Math.max(-maxPanX, Math.min(maxPanX, offsetX)),
          y: Math.max(-maxPanY, Math.min(maxPanY, offsetY)),
        })
        setIsBoxZoomMode(false)
      }
      setBoxSelection(null)
    }
    setIsPanning(false)
    setPanStart(null)
  }

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    e.preventDefault()
    if (!containerRef.current) return
    const rect = containerRef.current.getBoundingClientRect()
    const delta = -e.deltaY

    setZoom((curZoom) => {
      const nextZoom = delta > 0 ? Math.min(8.0, +(curZoom + 0.3).toFixed(1)) : Math.max(1.0, +(curZoom - 0.3).toFixed(1))
      if (nextZoom === 1.0) {
        setPan({ x: 0, y: 0 })
      } else {
        const maxPanX = ((nextZoom - 1) * rect.width) / 2
        const maxPanY = ((nextZoom - 1) * rect.height) / 2
        setPan((p) => ({
          x: Math.max(-maxPanX, Math.min(maxPanX, p.x)),
          y: Math.max(-maxPanY, Math.min(maxPanY, p.y)),
        }))
      }
      return nextZoom
    })
  }

  const handleDoubleClick = () => {
    if (zoom > 1.0) {
      handleResetZoom()
    } else {
      setZoom(2.5)
    }
  }

  return (
    <div className="flex flex-col h-full w-full bg-black overflow-hidden select-none">
      {/* Top DVR Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/80 bg-background/95 px-3 py-1.5 backdrop-blur-md shrink-0">
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={onBackToGrid}
            className="gap-1.5 font-semibold text-xs border-primary/40 bg-primary/10 text-primary hover:bg-primary/20"
            title="Return to Multi-Camera Grid (Esc)"
          >
            <ArrowLeft className="size-3.5" />
            <span>All Cameras</span>
            <span className="font-mono text-[10px] opacity-70">(Esc)</span>
          </Button>

          <div className="flex items-center rounded-md border border-border/80 bg-muted/60 p-0.5">
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => onSelectCamera(prevCamera.id)}
              title={`Previous Camera: ${prevCamera.name} (←)`}
              aria-label={`Previous camera: ${prevCamera.name}`}
              className="h-7 w-7 text-muted-foreground hover:text-foreground"
            >
              <ChevronLeft className="size-4" />
            </Button>
            <div className="px-2 font-mono text-xs font-bold text-foreground">
              <span>{currentIndex + 1}</span>
              <span className="text-muted-foreground">/{cameras.length}</span>
            </div>
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={() => onSelectCamera(nextCamera.id)}
              title={`Next Camera: ${nextCamera.name} (→)`}
              aria-label={`Next camera: ${nextCamera.name}`}
              className="h-7 w-7 text-muted-foreground hover:text-foreground"
            >
              <ChevronRight className="size-4" />
            </Button>
          </div>

          <div className="flex items-center gap-2 pl-1">
            <span className="font-bold text-sm text-foreground">{camera.name}</span>
            <span className="hidden sm:inline-block rounded-sm bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              {camera.ipAddress || camera.id} • {camera.zone || 'General'}
            </span>
            <button
              type="button"
              onClick={() => {
                setStreamError(false)
                setUseSnapshotFallback(false)
                setIsLive((prev) => !prev)
                setSnapshotTs(Date.now())
              }}
              className={cn(
                'inline-flex items-center gap-1 rounded px-2 py-0.5 border font-mono text-[10px] font-semibold cursor-pointer transition-colors',
                isLive && !useSnapshotFallback
                  ? 'bg-rose-950/70 border-rose-500/50 text-rose-200 hover:bg-rose-900/80'
                  : 'bg-cyan-950/70 border-cyan-500/50 text-cyan-200 hover:bg-cyan-900/80',
              )}
              title={isLive && !useSnapshotFallback ? 'Live MJPEG stream active (click for Snapshot mode)' : 'Snapshot mode active (click for Live stream)'}
            >
              <span className={cn('size-1.5 rounded-full', isLive && !useSnapshotFallback ? 'bg-rose-500 animate-pulse' : 'bg-cyan-400')} />
              <span>{isLive && !useSnapshotFallback ? 'LIVE' : 'SNAPSHOT'}</span>
            </button>
          </div>
        </div>

        {/* Right: Digital PTZ Controls, Cameras Toggle, Alerts Toggle, Fit/Fill Toggle & Fullscreen */}
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="flex items-center rounded-md border border-border/80 bg-muted/70 px-2 py-1 font-mono text-xs font-bold text-foreground">
            <Sparkles className="size-3 text-cyan-400 mr-1.5" />
            <span>{zoom.toFixed(1)}x</span>
            {zoom > 1.0 && <span className="ml-1 text-[10px] text-cyan-400 font-semibold">(PTZ)</span>}
          </div>

          <Button
            variant="outline"
            size="icon-sm"
            onClick={handleZoomOut}
            disabled={zoom <= 1.0}
            title="Zoom Out (-)"
            aria-label="Zoom out"
            className="h-8 w-8"
          >
            <Minus className="size-3.5" />
          </Button>

          <Button
            variant="outline"
            size="icon-sm"
            onClick={handleZoomIn}
            disabled={zoom >= 8.0}
            title="Zoom In (+)"
            aria-label="Zoom in"
            className="h-8 w-8"
          >
            <Plus className="size-3.5" />
          </Button>

          <Button
            variant="outline"
            size="sm"
            onClick={() => setIsBoxZoomMode((prev) => !prev)}
            className={cn(
              'h-8 gap-1.5 px-2.5 text-xs font-semibold transition-all',
              isBoxZoomMode
                ? 'border-cyan-500 bg-cyan-950/80 text-cyan-300 ring-1 ring-cyan-500 shadow-sm shadow-cyan-500/20'
                : 'hover:border-cyan-500/50 text-muted-foreground hover:text-foreground',
            )}
            title="Click and drag a box on the camera to zoom into that region"
          >
            <Crop className="size-3.5" />
            <span className="hidden sm:inline">Box Zoom</span>
          </Button>

          {zoom > 1.0 && (
            <Button
              variant="ghost"
              size="sm"
              onClick={handleResetZoom}
              className="h-8 gap-1 text-xs text-muted-foreground hover:text-foreground"
              title="Reset Zoom to 1.0x (0 / Double Click)"
            >
              <RotateCcw className="size-3.5" />
              <span className="hidden md:inline">Reset</span>
            </Button>
          )}

          {onToggleCameraBar && (
            <Button
              type="button"
              variant={showCameraBar ? 'secondary' : 'outline'}
              size="sm"
              onClick={onToggleCameraBar}
              className={cn(
                'h-8 gap-1.5 text-xs font-semibold',
                showCameraBar
                  ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-300'
                  : 'border-border hover:border-primary/40',
              )}
              title="Turn cameras ON/OFF or open camera settings"
            >
              <Power className="size-3.5 text-emerald-400" />
              <span className="hidden sm:inline">Cameras ({onlineCount ?? cameras.length}/{totalCameraCount ?? cameras.length})</span>
            </Button>
          )}

          {!isFullscreen && onToggleAlertsSidebar && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onToggleAlertsSidebar}
              className={cn(
                'hidden lg:inline-flex h-8 gap-1.5 text-xs font-semibold',
                showAlertsSidebar ? 'border-amber-500/40 bg-amber-500/10 text-amber-300' : 'border-border text-muted-foreground',
              )}
              title={showAlertsSidebar ? 'Hide Priority Alerts Panel' : 'Show Priority Alerts Panel'}
            >
              <BellRing className="size-3.5 text-amber-400" />
              <span>{showAlertsSidebar ? 'Hide Alerts' : 'Priority Alerts'}</span>
            </Button>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={onToggleFitMode}
            className="h-8 gap-1.5 text-xs font-semibold border-border hover:border-primary/40"
            title={fitMode === 'cover' ? "Filling display (zero empty bands). Click for Aspect Fit." : "Aspect fit active. Click to Fill Display."}
          >
            <Layers className="size-3.5" />
            <span className="hidden sm:inline">{fitMode === 'cover' ? 'Fill Display' : 'Aspect Fit'}</span>
          </Button>

          {onToggleFullscreen && (
            <Button
              variant="outline"
              size="sm"
              onClick={onToggleFullscreen}
              className="h-8 gap-1.5 font-semibold text-xs border-amber-500/40 bg-amber-500/10 text-amber-400 hover:bg-amber-500/20 ml-1"
              title={isFullscreen ? 'Exit Fullscreen (Esc)' : 'Enter Edge-to-Edge Fullscreen (removes header)'}
            >
              {isFullscreen ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
              <span className="hidden sm:inline">{isFullscreen ? 'Exit Fullscreen' : 'Fullscreen'}</span>
            </Button>
          )}
        </div>
      </div>

      {showCameraBar && renderCameraBar}

      {/* Main Focus Camera Canvas: edge-to-edge, zero empty bands */}
      <div
        ref={containerRef}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onWheel={handleWheel}
        onDoubleClick={handleDoubleClick}
        className={cn(
          'relative flex-1 w-full h-full bg-black flex items-center justify-center overflow-hidden select-none',
          isBoxZoomMode ? 'cursor-crosshair' : zoom > 1.0 ? (isPanning ? 'cursor-grabbing' : 'cursor-grab') : 'cursor-default',
        )}
      >
        {!streamError ? (
          <img
            src={streamSrc}
            alt={`Focused camera feed – ${camera.name}`}
            draggable={false}
            className={cn(
              "pointer-events-none transition-transform duration-75",
              fitMode === 'contain' ? "max-h-full max-w-full object-contain" : "h-full w-full object-cover"
            )}
            style={{
              transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
              transformOrigin: 'center center',
            }}
            onError={() => {
              if (isLive && !useSnapshotFallback) {
                setUseSnapshotFallback(true)
                setSnapshotTs(Date.now())
              } else {
                setStreamError(true)
              }
            }}
          />
        ) : (
          <div className="flex flex-col items-center justify-center gap-2 bg-muted/10 p-8 rounded-lg">
            <Video className="size-12 text-muted-foreground/40" />
            <p className="font-mono text-sm text-muted-foreground/60">Stream unavailable for {camera.name}</p>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setStreamError(false)
                setUseSnapshotFallback(true)
                setSnapshotTs(Date.now())
              }}
            >
              Retry
            </Button>
          </div>
        )}

        {/* Marquee Box Selection Overlay */}
        {boxSelection && (
          <div
            className="pointer-events-none absolute z-30 border-2 border-dashed border-cyan-400 bg-cyan-500/20 shadow-[0_0_15px_rgba(6,182,212,0.5)]"
            style={{
              left: Math.min(boxSelection.startX, boxSelection.currentX),
              top: Math.min(boxSelection.startY, boxSelection.currentY),
              width: Math.abs(boxSelection.currentX - boxSelection.startX),
              height: Math.abs(boxSelection.currentY - boxSelection.startY),
            }}
          >
            <div className="absolute -top-6 left-0 rounded bg-cyan-950/90 px-1.5 py-0.5 font-mono text-[9px] font-bold text-cyan-200 border border-cyan-500/40">
              RELEASE TO ZOOM
            </div>
          </div>
        )}

        {/* Scanlines overlay for CCTV aesthetic */}
        <div className="pointer-events-none absolute inset-0 opacity-10 bg-[linear-gradient(rgba(255,255,255,0)_50%,rgba(0,0,0,0.35)_50%)] bg-[length:100%_3px]" />

        {/* Floating Bottom HUD */}
        <div className="pointer-events-none absolute bottom-3 left-3 right-3 flex items-center justify-between font-mono text-[11px] text-white/80 drop-shadow-md">
          <div className="flex items-center gap-2">
            <div className="rounded bg-black/70 px-2 py-1 border border-white/10 backdrop-blur-sm">
              <span className="text-emerald-400 font-bold uppercase">{camera.status}</span> • {camera.name}
            </div>
            {zoom > 1.0 && (
              <div className="rounded bg-cyan-950/80 px-2 py-1 border border-cyan-500/40 text-cyan-300 font-bold backdrop-blur-sm">
                PTZ: {zoom.toFixed(1)}x
              </div>
            )}
          </div>
          <div className="flex items-center gap-2">
            <div className="hidden md:block rounded bg-black/60 px-2 py-1 border border-white/10 text-muted-foreground/90 backdrop-blur-sm text-[10px]">
              Drag box or wheel to zoom · Drag to pan · Double-click reset
            </div>
            <div className="rounded bg-black/70 px-2 py-1 border border-white/10 backdrop-blur-sm">
              <CCTVTimestamp />
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

function GridCameraView({
  cameras,
  onFocusCamera,
  fitMode,
  onToggleFitMode,
  isFullscreen,
  onToggleFullscreen,
  totalCameraCount,
  showCameraBar,
  onToggleCameraBar,
  showAlertsSidebar,
  onToggleAlertsSidebar,
  renderCameraBar,
}: {
  cameras: Array<{ id: string; name: string; ipAddress?: string; zone?: string; status: string; fps?: number }>
  onFocusCamera: (id: string) => void
  fitMode: 'cover' | 'contain'
  onToggleFitMode: () => void
  isFullscreen?: boolean
  onToggleFullscreen?: () => void
  totalCameraCount?: number
  showCameraBar?: boolean
  onToggleCameraBar?: () => void
  showAlertsSidebar?: boolean
  onToggleAlertsSidebar?: () => void
  renderCameraBar?: React.ReactNode
}) {
  const gridRef = useRef<HTMLDivElement>(null)
  const [containerSize, setContainerSize] = useState({ width: 0, height: 0 })
  const [showActivityLog, setShowActivityLog] = useState(false)
  const [logSearchQuery, setLogSearchQuery] = useState('')
  const [logCameraFilter, setLogCameraFilter] = useState('all')

  const ledgerPollMs = useRealtimeInterval(3000)
  const { data: rawLogs = [] } = useQuery({
    queryKey: ['face-logs', 'live'],
    queryFn: () => fetchFaceLogs(100, 0, 'live'),
    refetchInterval: ledgerPollMs,
  })

  const filteredLogs = useMemo(() => {
    return rawLogs.filter((l) => {
      if (logCameraFilter !== 'all' && l.cameraId !== logCameraFilter) return false
      if (logSearchQuery) {
        const q = logSearchQuery.toLowerCase()
        return (
          l.id.toLowerCase().includes(q) ||
          l.cameraName.toLowerCase().includes(q) ||
          l.cameraId.toLowerCase().includes(q) ||
          (l.profileName?.toLowerCase().includes(q) ?? false) ||
          (l.status?.toLowerCase().includes(q) ?? false)
        )
      }
      return true
    })
  }, [rawLogs, logCameraFilter, logSearchQuery])

  useEffect(() => {
    if (!gridRef.current) return
    const updateSize = () => {
      if (gridRef.current) {
        setContainerSize({
          width: gridRef.current.clientWidth,
          height: gridRef.current.clientHeight,
        })
      }
    }
    updateSize()
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const { width, height } = entry.contentRect
        setContainerSize({ width, height })
      }
    })
    ro.observe(gridRef.current)
    return () => ro.disconnect()
  }, [])

  // `cameras` includes offline ones. Only live feeds get grid slots; offline ones (switched off in Settings) are only counted in the header.
  const liveCameras = useMemo(() => cameras.filter((c) => c.status !== 'offline'), [cameras])
  const liveCount = liveCameras.length

  const { cols, rows } = useMemo(
    () => calculateOptimalGrid(containerSize.width, containerSize.height, Math.max(1, liveCameras.length)),
    [containerSize.width, containerSize.height, liveCameras.length],
  )

  const totalFps = useMemo(
    () => liveCameras.reduce((sum, c) => sum + (c.fps || 0), 0),
    [liveCameras],
  )

  return (
    <div className="flex flex-col h-full w-full bg-black overflow-hidden">
      {/* Top DVR Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/80 bg-background/95 px-3 py-1.5 backdrop-blur-md shrink-0">
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2">
            <span className="size-2.5 rounded-full bg-rose-500 animate-pulse" />
            <span className="font-bold text-xs sm:text-sm tracking-tight text-foreground uppercase">
              Live CCTV Station
            </span>
          </div>
          <span className="rounded-md border border-border/80 bg-muted/60 px-2 py-0.5 font-mono text-[10px] text-muted-foreground font-semibold">
            {liveCount}{totalCameraCount !== undefined ? `/${totalCameraCount}` : ''} Feeds ON
          </span>
          <span
            className={cn(
              'hidden sm:inline-flex items-center gap-1 rounded border px-2 py-0.5 text-[10px] font-semibold',
              totalFps > 0
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                : 'bg-amber-500/10 border-amber-500/30 text-amber-300',
            )}
          >
            <Radio className={cn('size-3', totalFps > 0 && 'animate-pulse')} />
            <span>{totalFps > 0 ? `${totalFps} FPS Active` : 'Standby / Waiting'}</span>
          </span>
        </div>

        {/* Right: Dynamic Matrix Info, Cameras Toggle, Alerts Toggle, Activity Log Toggle, Fit/Fill Toggle & Fullscreen */}
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="hidden sm:flex items-center rounded-md border border-border/80 bg-muted/60 px-2.5 py-1 text-[11px] font-mono text-muted-foreground font-semibold">
            <span>Adaptive Grid:</span>
            <span className="text-foreground ml-1 font-bold">{cols}×{rows}</span>
          </div>

          {onToggleCameraBar && (
            <Button
              type="button"
              variant={showCameraBar ? 'secondary' : 'outline'}
              size="sm"
              onClick={onToggleCameraBar}
              className={cn(
                'h-8 gap-1.5 text-xs font-semibold',
                showCameraBar
                  ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-300'
                  : 'border-border hover:border-primary/40',
              )}
              title="Turn cameras ON/OFF or open camera settings"
            >
              <Power className="size-3.5 text-emerald-400" />
              <span>Cameras ({liveCount}/{totalCameraCount ?? cameras.length})</span>
            </Button>
          )}

          {!isFullscreen && onToggleAlertsSidebar && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onToggleAlertsSidebar}
              className={cn(
                'hidden lg:inline-flex h-8 gap-1.5 text-xs font-semibold',
                showAlertsSidebar ? 'border-amber-500/40 bg-amber-500/10 text-amber-300' : 'border-border text-muted-foreground',
              )}
              title={showAlertsSidebar ? 'Hide Priority Alerts Panel' : 'Show Priority Alerts Panel'}
            >
              <BellRing className="size-3.5 text-amber-400" />
              <span>{showAlertsSidebar ? 'Hide Alerts' : 'Priority Alerts'}</span>
            </Button>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowActivityLog((v) => !v)}
            className={cn(
              "h-8 gap-1.5 text-xs font-semibold border-border hover:border-primary/40",
              showActivityLog ? "bg-cyan-500/20 text-cyan-300 border-cyan-500/40" : "text-muted-foreground"
            )}
            title="Toggle Live Detection Activity Ledger"
          >
            <Clock className="size-3.5" />
            <span className="hidden sm:inline">{showActivityLog ? "Hide Activity Log" : "Detection Log"}</span>
            {rawLogs.length > 0 && (
              <span className="ml-1 rounded bg-cyan-950 px-1.5 py-0.2 text-[10px] font-mono font-bold text-cyan-300 border border-cyan-500/30">
                {rawLogs.length}
              </span>
            )}
          </Button>

          <Button
            variant="outline"
            size="sm"
            onClick={onToggleFitMode}
            className="h-8 gap-1.5 text-xs font-semibold border-border hover:border-primary/40"
            title={fitMode === 'cover' ? "Filling display (zero empty bands). Click for Aspect Fit." : "Aspect fit active. Click to Fill Display."}
          >
            <Layers className="size-3.5" />
            <span className="hidden sm:inline">{fitMode === 'cover' ? 'Fill Display' : 'Aspect Fit'}</span>
          </Button>

          {onToggleFullscreen && (
            <Button
              variant="outline"
              size="sm"
              onClick={onToggleFullscreen}
              className="h-8 gap-1.5 font-semibold text-xs border-amber-500/40 bg-amber-500/10 text-amber-400 hover:bg-amber-500/20 ml-1"
              title={isFullscreen ? 'Exit Fullscreen (Esc)' : 'Enter Edge-to-Edge Fullscreen (removes header)'}
            >
              {isFullscreen ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
              <span className="hidden sm:inline">{isFullscreen ? 'Exit Fullscreen' : 'Fullscreen'}</span>
            </Button>
          )}
        </div>
      </div>

      {showCameraBar && renderCameraBar}

      {/* Grid of Cameras: 100% dynamic, zero empty space */}
      <div
        ref={gridRef}
        className="flex-1 w-full h-full grid gap-1 p-1 bg-black overflow-hidden select-none"
        style={{
          gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`,
          gridTemplateRows: `repeat(${rows}, minmax(0, 1fr))`,
        }}
      >
        {liveCameras.map((camera) => (
          <div
            key={camera.id}
            onClick={() => onFocusCamera(camera.id)}
            className="group relative cursor-pointer overflow-hidden rounded-sm border border-white/15 bg-black transition-all hover:border-cyan-400 hover:shadow-[0_0_12px_rgba(6,182,212,0.4)] select-none w-full h-full"
            title={`Click to focus on ${camera.name}`}
          >
            <CameraStreamTile camera={camera} initialLive={true} fitMode={fitMode} />

            {/* Click to Focus Overlay on Hover */}
            <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-cyan-950/20 opacity-0 transition-opacity group-hover:opacity-100">
              <div className="rounded-full border border-cyan-400/80 bg-black/85 px-3 py-1 text-xs font-bold text-cyan-300 shadow-xl backdrop-blur-md flex items-center gap-1.5">
                <Maximize2 className="size-3.5" />
                <span>Focus Camera</span>
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Collapsible Detection Activity Ledger Drawer */}
      {showActivityLog && (
        <div className="h-64 border-t border-border/80 bg-background/95 backdrop-blur-md flex flex-col shrink-0 overflow-hidden animate-in slide-in-from-bottom duration-200">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 px-3 py-1.5 bg-muted/40 shrink-0">
            <div className="flex items-center gap-2">
              <span className="size-2 rounded-full bg-emerald-400 animate-pulse" />
              <span className="font-bold text-xs uppercase tracking-wider text-foreground">
                Live Detection Activity Ledger
              </span>
              <span className="text-[11px] font-mono text-muted-foreground">
                ({filteredLogs.length} events logged)
              </span>
            </div>
            <div className="flex items-center gap-2">
              <select
                value={logCameraFilter}
                onChange={(e) => setLogCameraFilter(e.target.value)}
                className="h-7 rounded border border-border bg-background px-2 text-xs font-mono text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              >
                <option value="all">All Cameras ({cameras.length})</option>
                {cameras.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
              <div className="relative">
                <Search className="absolute left-2 top-1.5 size-3.5 text-muted-foreground" />
                <Input
                  placeholder="Filter by person, camera, ID..."
                  value={logSearchQuery}
                  onChange={(e) => setLogSearchQuery(e.target.value)}
                  className="h-7 w-48 pl-7 text-xs bg-background"
                />
              </div>
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setShowActivityLog(false)}
                className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" />
              </Button>
            </div>
          </div>

          <div className="flex-1 overflow-auto">
            {filteredLogs.length === 0 ? (
              <div className="flex h-full items-center justify-center p-4 text-xs font-mono text-muted-foreground">
                No detections matching filters in this timeframe.
              </div>
            ) : (
              <Table>
                <TableHeader className="sticky top-0 bg-muted/90 backdrop-blur-sm z-10">
                  <TableRow className="border-border/60 hover:bg-transparent">
                    <TableHead className="w-[180px] text-[11px] font-semibold">Timestamp (IST)</TableHead>
                    <TableHead className="text-[11px] font-semibold">Camera</TableHead>
                    <TableHead className="text-[11px] font-semibold">Person / Identity</TableHead>
                    <TableHead className="text-[11px] font-semibold">Confidence</TableHead>
                    <TableHead className="text-[11px] font-semibold">Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredLogs.map((log) => {
                    const isRec = log.status === 'recognized' && log.profileName
                    return (
                      <TableRow key={log.id} className="border-border/40 hover:bg-muted/30 font-mono text-xs">
                        <TableCell className="py-1.5 font-mono text-xs text-foreground">
                          {formatDateTime(log.timestamp)}
                        </TableCell>
                        <TableCell className="py-1.5 font-semibold text-foreground">
                          {log.cameraName || log.cameraId}
                        </TableCell>
                        <TableCell className="py-1.5">
                          {isRec ? (
                            <span className="inline-flex items-center gap-1.5 rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-xs font-bold text-emerald-400">
                              <span className="size-1.5 rounded-full bg-emerald-400" />
                              {log.profileName}
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1.5 rounded bg-amber-500/10 border border-amber-500/30 px-2 py-0.5 text-xs text-amber-300">
                              <span className="size-1.5 rounded-full bg-amber-400" />
                              {log.profileName || 'Unknown Subject'}
                            </span>
                          )}
                        </TableCell>
                        <TableCell className="py-1.5">
                          <ConfidenceMeter value={log.confidence} className="w-20" />
                        </TableCell>
                        <TableCell className="py-1.5">
                          <StatusBadge status={log.status} />
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function CctvDvrStation({
  isFullscreen,
  onToggleFullscreen,
}: {
  isFullscreen?: boolean
  onToggleFullscreen?: () => void
}) {
  const queryClient = useQueryClient()
  const { canEdit } = useCurrentUser()
  const { data: cameras = [], isLoading } = useQuery({
    queryKey: ['cameras'],
    queryFn: () => fetchCameras(),
    // No push for camera status (see CAMERA_STATUS_POLL_MS); without this a dropped camera
    // stayed "online" on the wall until the page was reloaded.
    refetchInterval: CAMERA_STATUS_POLL_MS,
  })

  const streamableCameras = useMemo(
    () => cameras.filter((c) => Boolean(c.rtspUrl) || c.id === 'webcam'),
    [cameras],
  )

  const onlineCameras = useMemo(
    () => streamableCameras.filter((c) => c.status === 'online'),
    [streamableCameras],
  )

  // The grid shows every configured camera so offline ones stay visible as blind spots.
  // Focus view and the empty-state logic still use onlineCameras only.
  const wallCameras = streamableCameras

  const [focusedCameraId, setFocusedCameraId] = useState<string | null>(null)
  const [fitMode, setFitMode] = useState<'cover' | 'contain'>('cover')
  const [showAlertsSidebar, setShowAlertsSidebar] = useState(true)
  const [showCameraBar, setShowCameraBar] = useState(false)
  const [togglingCameraId, setTogglingCameraId] = useState<string | null>(null)
  const [toggleError, setToggleError] = useState<string | null>(null)

  const openCameraSettings = () => {
    window.dispatchEvent(new CustomEvent('sentinel:open-settings', { detail: { tab: 'cameras' } }))
  }

  const handleToggleCamera = async (cam: {
    id: string
    name: string
    status: string
    rtspUrl?: string
  }) => {
    const nextStatus = cam.status === 'online' ? 'offline' : 'online'
    try {
      setToggleError(null)
      setTogglingCameraId(cam.id)
      await updateCamera(cam.id, {
        status: nextStatus,
        ...(cam.id === 'webcam' && !cam.rtspUrl ? { rtspUrl: 'webcam:0' } : {}),
      })
      await queryClient.invalidateQueries({ queryKey: ['cameras'] })
      await queryClient.invalidateQueries({ queryKey: ['kpis'] })
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : null
      setToggleError(msg || `Failed to turn camera ${cam.name || cam.id} ${nextStatus.toUpperCase()}.`)
    } finally {
      setTogglingCameraId(null)
    }
  }

  const focusedCamera = useMemo(
    () => onlineCameras.find((c) => c.id === focusedCameraId) || null,
    [onlineCameras, focusedCameraId],
  )

  const cameraBarNode = (
    <CameraPowerStrip
      cameras={streamableCameras}
      togglingId={togglingCameraId}
      canEdit={canEdit}
      errorMsg={toggleError}
      onToggleCamera={handleToggleCamera}
      onOpenSettings={openCameraSettings}
      onClose={() => setShowCameraBar(false)}
    />
  )

  if (isLoading) {
    return (
      <div className="flex h-[calc(100vh-118px)] min-h-[420px] w-full items-center justify-center bg-black text-muted-foreground">
        <div className="flex items-center gap-2 font-mono text-xs">
          <div className="size-3 animate-spin rounded-full border-2 border-primary border-t-transparent" />
          <span>Synchronizing CCTV Matrix...</span>
        </div>
      </div>
    )
  }

  const dvrContainerClasses = cn(
    'w-full flex-1 flex flex-row gap-2 transition-all',
    isFullscreen
      ? 'fixed inset-0 z-50 h-screen w-screen p-0 m-0 bg-black'
      : 'h-[calc(100vh-118px)] min-h-[420px]',
  )

  if (onlineCameras.length === 0) {
    return (
      <div className={dvrContainerClasses}>
        <div className="flex-1 min-w-0 flex flex-col justify-center items-center bg-zinc-950 border border-border/60 rounded-md p-6 overflow-y-auto">
          <div className="w-full max-w-3xl space-y-4">
            <div className="flex flex-col items-center text-center gap-2">
              <Video className="size-10 text-muted-foreground/40" />
              <p className="text-sm font-semibold text-foreground">No Online Cameras Active</p>
              <p className="text-xs text-muted-foreground max-w-md">
                Turn ON a camera below to start its live video feed, or open Camera Settings to check RTSP stream URLs and DVR connectivity.
              </p>
            </div>
            <div className="rounded-lg border border-border overflow-hidden shadow-lg">
              <CameraPowerStrip
                cameras={streamableCameras}
                togglingId={togglingCameraId}
                canEdit={canEdit}
                errorMsg={toggleError}
                onToggleCamera={handleToggleCamera}
                onOpenSettings={openCameraSettings}
              />
            </div>
          </div>
        </div>
        {!isFullscreen && showAlertsSidebar && (
          <div className="hidden lg:block w-80 shrink-0 h-full overflow-hidden">
            <AlertSidebar />
          </div>
        )}
      </div>
    )
  }

  return (
    <div className={dvrContainerClasses}>
      <div className="relative flex-1 min-w-0 flex flex-col h-full">
        {focusedCamera ? (
          <FocusedCameraView
            camera={focusedCamera}
            cameras={onlineCameras}
            onBackToGrid={() => setFocusedCameraId(null)}
            onSelectCamera={(id) => setFocusedCameraId(id)}
            fitMode={fitMode}
            onToggleFitMode={() => setFitMode((m) => (m === 'cover' ? 'contain' : 'cover'))}
            isFullscreen={isFullscreen}
            onToggleFullscreen={onToggleFullscreen}
            onlineCount={onlineCameras.length}
            totalCameraCount={streamableCameras.length}
            showCameraBar={showCameraBar}
            onToggleCameraBar={() => setShowCameraBar((v) => !v)}
            showAlertsSidebar={showAlertsSidebar}
            onToggleAlertsSidebar={() => setShowAlertsSidebar((s) => !s)}
            renderCameraBar={cameraBarNode}
          />
        ) : (
          <GridCameraView
            cameras={wallCameras}
            onFocusCamera={(id) => setFocusedCameraId(id)}
            fitMode={fitMode}
            onToggleFitMode={() => setFitMode((m) => (m === 'cover' ? 'contain' : 'cover'))}
            isFullscreen={isFullscreen}
            onToggleFullscreen={onToggleFullscreen}
            totalCameraCount={streamableCameras.length}
            showCameraBar={showCameraBar}
            onToggleCameraBar={() => setShowCameraBar((v) => !v)}
            showAlertsSidebar={showAlertsSidebar}
            onToggleAlertsSidebar={() => setShowAlertsSidebar((s) => !s)}
            renderCameraBar={cameraBarNode}
          />
        )}
      </div>
      {!isFullscreen && showAlertsSidebar && (
        <div className="hidden lg:block w-80 shrink-0 h-full overflow-hidden">
          <AlertSidebar />
        </div>
      )}
    </div>
  )
}

export function AlertsTab({
  isFullscreen,
  onToggleFullscreen,
}: {
  isFullscreen?: boolean
  onToggleFullscreen?: () => void
}) {
  return <CctvDvrStation isFullscreen={isFullscreen} onToggleFullscreen={onToggleFullscreen} />
}
