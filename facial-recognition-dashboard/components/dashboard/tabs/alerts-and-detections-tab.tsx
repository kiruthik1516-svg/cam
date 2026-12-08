'use client'

import { Fragment, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  fetchFaceLogs,
  fetchCameraEpisodes,
  fetchCameras,
} from '@/lib/api'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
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
  PpeBadge,
  SectionHeading,
  StatusBadge,
} from '@/components/dashboard/shared'
import { AlertTriageList } from '../alert-triage-list'
import { useAttentionAlerts } from '@/lib/use-attention-alerts'
import { useAlertFeed } from '@/lib/use-alert-feed'
import { useRealtimeInterval } from '@/lib/realtime/use-realtime-interval'
import { formatTime, formatDateTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import { DataFreshness, staleClass, useIsStale } from '../data-freshness'
import { WidgetBoundary } from '@/components/ui/widget-boundary'
import type { DetectionStatus } from '@/lib/types'
import { useDashboardMode } from '@/lib/mode-context'
import { useCurrentUser } from '@/lib/auth-context'
import {
  BellRing,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  Footprints,
  ScanFace,
  Search,
  Sparkles,
  ArrowRight,
  ArrowUpDown,
  Workflow,
  ShieldAlert,
  Video,
  Layers,
  CheckCircle2,
} from 'lucide-react'
import { LineageDrawer } from '@/components/dashboard/lineage-drawer'

const PAGE_SIZE = 12

// --- Main Live Alerts & Detections Tab Component ----------------------------

export function LiveAlertsAndDetectionsTab() {
  const { mode, selectedBatchId } = useDashboardMode()
  const { canEdit } = useCurrentUser()
  // Sockets push these; polling only reconciles (slow) or covers for a degraded connection (fast).
  const feedPollMs = useRealtimeInterval(5000, mode === 'live')

  // Alerts: open critical/high first (paged, server-selected), then the newest of the rest.
  const alertFeed = useAlertFeed()
  const alertsPollMs = alertFeed.pollMs
  const alertsLoading = alertFeed.isLoading
  const alertsError = alertFeed.isError
  const alertsFetching = alertFeed.isFetching
  const refetchAlerts = alertFeed.refetch
  const alertsUpdatedAt = alertFeed.dataUpdatedAt
  const alerts = alertFeed.alerts
  const alertsData = alertFeed.hasData ? alerts : undefined

  const { data: cameras = [] } = useQuery({
    queryKey: ['cameras'],
    queryFn: () => fetchCameras(),
  })

  // Detections & Episodes view states
  const [viewMode, setViewMode] = useState<'episodes' | 'raw'>('episodes')
  const [gapThreshold, setGapThreshold] = useState<number>(300)
  const [showTransientNoise, setShowTransientNoise] = useState(true)
  const [episodeFilter, setEpisodeFilter] = useState<'all' | 'confirmed' | 'sustained' | 'glance' | 'flagged'>('all')
  const [rawStatus, setRawStatus] = useState<'all' | DetectionStatus>('all')
  const [ppeFilter, setPpeFilter] = useState<'all' | 'compliant' | 'violation' | 'missing_hat' | 'missing_vest'>('all')
  const [cameraFilter, setCameraFilter] = useState<string>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const [page, setPage] = useState(0)
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null)
  const [expandedEpisodeId, setExpandedEpisodeId] = useState<string | null>(null)

  // Sorting state
  type SortField = 'in_time' | 'out_time' | 'dwell' | 'subject' | 'camera' | 'confidence' | 'detections'
  const [sortField, setSortField] = useState<SortField>('in_time')
  const [sortDirection, setSortDirection] = useState<'asc' | 'desc'>('desc')

  const handleToggleSort = (field: SortField) => {
    if (sortField === field) {
      setSortDirection((prev) => (prev === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortField(field)
      setSortDirection(field === 'subject' || field === 'camera' ? 'asc' : 'desc')
    }
    setPage(0)
  }

  // Fetch Aggregated Camera Presence Episodes
  const {
    data: episodes = [],
    isLoading: episodesLoading,
    isError: episodesError,
    dataUpdatedAt: episodesUpdatedAt,
  } = useQuery({
    queryKey: ['camera-episodes', mode, selectedBatchId, gapThreshold],
    queryFn: () => fetchCameraEpisodes(50, mode, selectedBatchId ?? undefined, undefined, undefined, gapThreshold, 0, 0, false),
    refetchInterval: feedPollMs,
  })

  // Fetch Granular Raw Detection Logs
  const {
    data: rawLogs = [],
    isLoading: logsLoading,
    isError: logsError,
    dataUpdatedAt: logsUpdatedAt,
  } = useQuery({
    queryKey: ['face-logs', mode, selectedBatchId],
    queryFn: () => fetchFaceLogs(50, 0, mode, selectedBatchId ?? undefined),
    refetchInterval: feedPollMs,
  })

  const alertsStale = useIsStale(alertsUpdatedAt, alertsPollMs, alertsError)
  const ledgerUpdatedAt = viewMode === 'episodes' ? episodesUpdatedAt : logsUpdatedAt
  const ledgerFailed = viewMode === 'episodes' ? episodesError : logsError
  const ledgerStale = useIsStale(ledgerUpdatedAt, feedPollMs, ledgerFailed)


  const mergedAlerts = alerts

  // Open critical/high straight from the server's filtered query (not "within the newest 50").
  const attention = useAttentionAlerts()
  const criticalCount = attention.critical
  // KPI: the server's exact open totals when available; else what the attention query loaded
  // (marked "+" when more exist than were fetched). Never 0 when the answer is unknown.
  const exactTotals = alertFeed.totals && alertFeed.totals.critical !== null && alertFeed.totals.high !== null
  const kpiCritical = exactTotals ? (alertFeed.totals!.critical as number) : attention.critical
  const kpiHigh = exactTotals ? (alertFeed.totals!.high as number) : attention.high
  const kpiApprox = !exactTotals && attention.truncated
  const kpiUnavailable = !exactTotals && attention.query.isError && !attention.query.data

  // Base episodes respecting transient noise filter
  const baseEpisodes = useMemo(() => {
    return episodes.filter((ep) => {
      if (!showTransientNoise) {
        const confPct = ep.peakConfidence <= 1.0 ? ep.peakConfidence * 100 : ep.peakConfidence
        const isTransientNoise =
          (ep.subjectName.startsWith('Transient ') || ep.subjectName.startsWith('Subject ') || ep.role === 'visitor') &&
          ep.detectionCount < 2 &&
          confPct < 30
        if (isTransientNoise) return false
      }
      return true
    })
  }, [episodes, showTransientNoise])

  // Filter Episodes
  const filteredEpisodes = useMemo(() => {
    return baseEpisodes.filter((ep) => {
      if (cameraFilter !== 'all' && ep.cameraId !== cameraFilter && ep.cameraName !== cameraFilter) return false
      if (episodeFilter === 'flagged' && ep.status !== 'flagged') return false
      if (episodeFilter === 'confirmed' && ep.dwellSeconds < 1.0) return false
      if (episodeFilter === 'sustained' && ep.dwellSeconds < 10.0) return false
      if (episodeFilter === 'glance' && ep.dwellSeconds >= 1.0) return false
      if (searchQuery) {
        const q = searchQuery.toLowerCase()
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
  }, [baseEpisodes, cameraFilter, episodeFilter, searchQuery])

  // Filter Raw Logs
  const filteredRawLogs = useMemo(() => {
    return rawLogs.filter((l) => {
      if (cameraFilter !== 'all' && l.cameraId !== cameraFilter && l.cameraName !== cameraFilter) return false
      if (rawStatus !== 'all' && l.status !== rawStatus) return false
      // PPE filters only match rows that were actually evaluated (null = not evaluated)
      if (ppeFilter === 'compliant' && l.ppeCompliant !== true) return false
      if (ppeFilter === 'violation' && l.ppeCompliant !== false) return false
      if (ppeFilter === 'missing_hat' && l.wearingHelmet !== false) return false
      if (ppeFilter === 'missing_vest' && l.wearingVest !== false) return false
      if (searchQuery) {
        const q = searchQuery.toLowerCase()
        return (
          l.id.toLowerCase().includes(q) ||
          l.cameraName.toLowerCase().includes(q) ||
          l.cameraId.toLowerCase().includes(q) ||
          (l.profileName?.toLowerCase().includes(q) ?? false)
        )
      }
      return true
    })
  }, [rawLogs, cameraFilter, rawStatus, ppeFilter, searchQuery])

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
          cmp = (a.profileName || 'Unknown').localeCompare(b.profileName || 'Unknown')
          break
        case 'camera':
          cmp = a.cameraName.localeCompare(b.cameraName)
          break
        case 'confidence':
          cmp = a.confidence - b.confidence
          break
        default:
          cmp = new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()
      }
      return sortDirection === 'asc' ? cmp : -cmp
    })
  }, [filteredRawLogs, sortField, sortDirection])

  // Pagination
  const activeItems = viewMode === 'episodes' ? sortedEpisodes : sortedRawLogs
  const pageCount = Math.max(1, Math.ceil(activeItems.length / PAGE_SIZE))
  const current = Math.min(page, pageCount - 1)
  const pagedItems = activeItems.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE)

  return (
    <div className="flex flex-col gap-4 p-4 max-w-[1720px] mx-auto">
      {/* Top Telemetry / KPI Summary Bar */}
      <WidgetBoundary name="Summary tiles" resetKeys={[mode, selectedBatchId]} render={() => (
      <>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Card className="border-border/60 bg-card/60 backdrop-blur-sm">
          <CardContent className="p-3.5 flex items-center justify-between">
            <div>
              <p className="text-[11px] font-mono text-muted-foreground uppercase">Open Critical + High</p>
              <p className="text-xl font-bold font-mono text-foreground mt-0.5">
                {kpiUnavailable ? '—' : `${kpiCritical + kpiHigh}${kpiApprox ? '+' : ''}`}
                <span className="text-xs font-normal text-muted-foreground ml-1.5 font-sans">
                  {kpiUnavailable
                    ? '(unavailable)'
                    : `(${kpiCritical.toLocaleString('en-IN')}${kpiApprox ? '+' : ''} critical · ${kpiHigh.toLocaleString('en-IN')}${kpiApprox ? '+' : ''} high)`}
                </span>
              </p>
            </div>
            <div className="size-9 rounded-lg bg-destructive/15 text-destructive flex items-center justify-center">
              <ShieldAlert className="size-5" />
            </div>
          </CardContent>
        </Card>

        <Card className="border-border/60 bg-card/60 backdrop-blur-sm">
          <CardContent className="p-3.5 flex items-center justify-between">
            <div>
              <p className="text-[11px] font-mono text-muted-foreground uppercase">Presence Episodes</p>
              <p className="text-xl font-bold font-mono text-cyan-400 mt-0.5">
                {baseEpisodes.length}
                <span className="text-xs font-normal text-muted-foreground ml-1.5 font-sans">
                  active visits
                </span>
              </p>
            </div>
            <div className="size-9 rounded-lg bg-cyan-500/15 text-cyan-400 flex items-center justify-center">
              <Footprints className="size-5" />
            </div>
          </CardContent>
        </Card>

        <Card className="border-border/60 bg-card/60 backdrop-blur-sm">
          <CardContent className="p-3.5 flex items-center justify-between">
            <div>
              <p className="text-[11px] font-mono text-muted-foreground uppercase">Total Face Detections</p>
              <p className="text-xl font-bold font-mono text-emerald-400 mt-0.5">
                {rawLogs.length}
                <span className="text-xs font-normal text-muted-foreground ml-1.5 font-sans">
                  audited frames
                </span>
              </p>
            </div>
            <div className="size-9 rounded-lg bg-emerald-500/15 text-emerald-400 flex items-center justify-center">
              <ScanFace className="size-5" />
            </div>
          </CardContent>
        </Card>

        <Card className="border-border/60 bg-card/60 backdrop-blur-sm">
          <CardContent className="p-3.5 flex items-center justify-between">
            <div>
              <p className="text-[11px] font-mono text-muted-foreground uppercase">Active Video Feeds</p>
              <p className="text-xl font-bold font-mono text-foreground mt-0.5">
                {cameras.filter((c) => c.status === 'online').length}
                <span className="text-xs font-normal text-muted-foreground ml-1.5 font-sans">
                  / {cameras.length} cameras
                </span>
              </p>
            </div>
            <div className="size-9 rounded-lg bg-primary/15 text-primary flex items-center justify-center">
              <Video className="size-5" />
            </div>
          </CardContent>
        </Card>
      </div>
      </>
      )} />

      {/* Main Dual-Column Content */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Left Column: Real-Time Alerts Feed (4 cols) */}
        <div className="lg:col-span-4 flex flex-col gap-3">
          <WidgetBoundary name="Active Sentry Alerts" resetKeys={[mode, selectedBatchId]} render={() => (
          <>
          <Card className="border-border/80 bg-card/80 flex-1 flex flex-col">
            <CardHeader className="p-3.5 border-b border-border/60 pb-3">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  {/* Red + motion only while an unacknowledged critical alert is open. */}
                  <div
                    className={cn(
                      'size-2 rounded-full',
                      criticalCount > 0 ? 'bg-destructive motion-safe:animate-pulse' : 'bg-muted-foreground/40',
                    )}
                    aria-hidden="true"
                  />
                  <CardTitle className="text-sm font-bold tracking-tight">Active Sentry Alerts</CardTitle>
                </div>
                <div className="flex items-center gap-1.5">
                  <DataFreshness updatedAt={alertsUpdatedAt} intervalMs={alertsPollMs} failed={alertsError} />
                  <Badge variant="outline" className="font-mono text-[10px]">
                    {alertFeed.totals
                      ? `${(
                          (alertFeed.totals.critical ?? 0) + (alertFeed.totals.high ?? 0) + (alertFeed.totals.medium ?? 0)
                        ).toLocaleString('en-IN')} open`
                      : `${mergedAlerts.filter((a) => !a.acknowledged).length} open`}
                  </Badge>
                </div>
              </div>
              <CardDescription className="text-xs text-muted-foreground">
                High-priority security triggers and watchlist sightings
              </CardDescription>
            </CardHeader>

            <CardContent className="p-3 flex-1 flex flex-col gap-2.5 overflow-y-auto max-h-[760px]">
              {alertsError && (
                <FeedErrorNotice
                  title={alertsData ? 'Alert feed not updating' : 'Alert feed unavailable'}
                  description={
                    alertsData
                      ? 'Showing the last known alerts. New alerts may be missing.'
                      : 'Alerts could not be loaded. Do not assume there are none.'
                  }
                  onRetry={() => refetchAlerts()}
                  retrying={alertsFetching}
                />
              )}
              {/* Only the data is muted when stale; warnings above stay at full strength. */}
              <div className={cn('flex flex-col gap-2.5', staleClass(alertsStale))}>
                {alertsLoading ? (
                  <div role="status" className="flex py-12 items-center justify-center text-xs font-mono text-muted-foreground">
                    Loading live alerts...
                  </div>
                ) : !alertsError && mergedAlerts.length === 0 ? (
                  <div role="status" className="flex flex-col items-center justify-center py-16 gap-2 text-center text-muted-foreground">
                    <CheckCircle2 className="size-8 text-muted-foreground/60" />
                    <p className="text-xs font-semibold text-foreground">No alerts in this view</p>
                    <p className="text-[11px]">The alert feed responded with no active alerts.</p>
                  </div>
                ) : (
                  <AlertTriageList
                    alerts={mergedAlerts}
                    density="roomy"
                    totals={alertFeed.totals}
                    attention={alertFeed.attention}
                    hasMore={alertFeed.hasMore}
                    loadingMore={alertFeed.loadingMore}
                    onLoadMore={alertFeed.loadMore}
                  />
                )}
              </div>
            </CardContent>
          </Card>
          </>
          )} />
        </div>

        {/* Right Column: Historical / Live Detection Audit Ledger (8 cols) */}
        <div className="lg:col-span-8 flex flex-col gap-3">
          <WidgetBoundary name="Detections ledger" resetKeys={[mode, selectedBatchId]} render={() => (
          <>
          <Card className="border-border/80 bg-card/80 flex flex-col">
            <CardHeader className="p-3.5 border-b border-border/60 pb-3 flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="text-sm font-bold tracking-tight flex items-center gap-2">
                    <Footprints className="size-4 text-cyan-400" />
                    <span>Detections & Camera Presence Ledger</span>
                  </CardTitle>
                  <CardDescription className="text-xs text-muted-foreground">
                    Chronological audit log of face recognition events and dwell periods across all cameras
                  </CardDescription>
                  <DataFreshness
                    updatedAt={ledgerUpdatedAt}
                    intervalMs={feedPollMs}
                    failed={ledgerFailed}
                    className="mt-1.5"
                  />
                </div>

                {/* View Mode Toggle */}
                <div className="flex items-center rounded-md border border-border/80 bg-muted/60 p-0.5">
                  <Button
                    size="xs"
                    variant={viewMode === 'episodes' ? 'secondary' : 'ghost'}
                    onClick={() => {
                      setViewMode('episodes')
                      setPage(0)
                    }}
                    className={cn(
                      "text-xs h-7 px-3 gap-1.5 font-semibold transition-all",
                      viewMode === 'episodes' && "bg-cyan-950/80 text-cyan-300 border border-cyan-500/40 shadow-sm"
                    )}
                  >
                    <Footprints className="size-3" />
                    <span>Presence Episodes</span>
                  </Button>
                  <Button
                    size="xs"
                    variant={viewMode === 'raw' ? 'secondary' : 'ghost'}
                    onClick={() => {
                      setViewMode('raw')
                      setPage(0)
                    }}
                    className={cn(
                      "text-xs h-7 px-3 gap-1.5 font-semibold transition-all",
                      viewMode === 'raw' && "bg-cyan-950/80 text-cyan-300 border border-cyan-500/40 shadow-sm"
                    )}
                  >
                    <Layers className="size-3" />
                    <span>Raw Frames ({rawLogs.length})</span>
                  </Button>
                </div>
              </div>

              {/* Filters Bar: Search, Camera Filter, Status, Noise Toggle */}
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-border/40">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative">
                    <Search className="absolute left-2.5 top-2 size-3.5 text-muted-foreground" />
                    <Input
                      placeholder="Search person, camera, ID..."
                      value={searchQuery}
                      onChange={(e) => {
                        setSearchQuery(e.target.value)
                        setPage(0)
                      }}
                      className="h-8 w-52 pl-8 text-xs bg-background/80"
                    />
                  </div>

                  <select
                    value={cameraFilter}
                    onChange={(e) => {
                      setCameraFilter(e.target.value)
                      setPage(0)
                    }}
                    className="h-8 rounded-md border border-border bg-background px-2.5 text-xs font-mono text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  >
                    <option value="all">All Cameras ({cameras.length})</option>
                    {cameras.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name}
                      </option>
                    ))}
                  </select>

                  {viewMode === 'episodes' ? (
                    <select
                      value={episodeFilter}
                      onChange={(e) => {
                        setEpisodeFilter(e.target.value as any)
                        setPage(0)
                      }}
                      className="h-8 rounded-md border border-border bg-background px-2.5 text-xs font-mono text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                    >
                      <option value="all">All Episodes</option>
                      <option value="confirmed">Confirmed Visits (≥1s)</option>
                      <option value="sustained">Sustained Presence (≥10s)</option>
                      <option value="glance">Instant Glances (&lt;1s)</option>
                      <option value="flagged">Flagged / Alerts</option>
                    </select>
                  ) : (
                    <>
                      <select
                        value={rawStatus}
                        onChange={(e) => {
                          setRawStatus(e.target.value as any)
                          setPage(0)
                        }}
                        className="h-8 rounded-md border border-border bg-background px-2.5 text-xs font-mono text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                      >
                        <option value="all">All Statuses</option>
                        <option value="recognized">Recognized</option>
                        <option value="unrecognized">Unknown</option>
                        <option value="flagged">Flagged</option>
                      </select>

                      <select
                        value={ppeFilter}
                        onChange={(e) => {
                          setPpeFilter(e.target.value as any)
                          setPage(0)
                        }}
                        className="h-8 rounded-md border border-border bg-background px-2.5 text-xs font-mono text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                      >
                        <option value="all">All Safety PPE</option>
                        <option value="compliant">Compliant (⛑️ & 🦺 OK)</option>
                        <option value="violation">Violations (Missing Gear)</option>
                        <option value="missing_hat">Missing Hard Hat</option>
                        <option value="missing_vest">Missing Safety Vest</option>
                      </select>
                    </>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  {viewMode === 'episodes' && (
                    <Button
                      size="xs"
                      variant={showTransientNoise ? "secondary" : "ghost"}
                      onClick={() => {
                        setShowTransientNoise(!showTransientNoise)
                        setPage(0)
                      }}
                      className={cn(
                        "text-[11px] h-7 px-2.5 gap-1.5 font-mono border",
                        showTransientNoise
                          ? "bg-amber-500/10 text-amber-400 border-amber-500/30"
                          : "text-muted-foreground hover:text-foreground border-border/40"
                      )}
                      title={showTransientNoise ? "Suppress fleeting 1-frame background noise" : "Show raw single-frame background noise"}
                    >
                      <Sparkles className="size-3" />
                      {showTransientNoise ? "Showing Forensic Noise" : "Hide Fleeting Noise"}
                    </Button>
                  )}
                  <span className="text-[11px] font-mono text-muted-foreground">
                    {activeItems.length} records
                  </span>
                </div>
              </div>
            </CardHeader>

            {ledgerFailed && (
              <FeedErrorNotice
                className="m-3"
                title={activeItems.length > 0 ? 'Ledger not updating' : 'Ledger unavailable'}
                description={
                  activeItems.length > 0
                    ? 'Showing the last known entries. Recent detections may be missing.'
                    : 'Detections could not be loaded. Do not assume nothing was detected.'
                }
              />
            )}
            <CardContent className={cn('p-0 overflow-x-auto min-h-[460px]', staleClass(ledgerStale))}>
              {/* ================= VIEW 1: Presence Episodes Table ================= */}
              {viewMode === 'episodes' ? (
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent bg-muted/30 text-xs">
                      <TableHead
                        className="pl-4 cursor-pointer select-none hover:text-foreground transition-colors"
                        onClick={() => handleToggleSort('subject')}
                      >
                        <div className="flex items-center gap-1 font-semibold">
                          <span>Subject</span>
                          {sortField === 'subject' ? (
                            sortDirection === 'asc' ? <ChevronUp className="size-3 text-cyan-400" /> : <ChevronDown className="size-3 text-cyan-400" />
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
                            sortDirection === 'asc' ? <ChevronUp className="size-3 text-cyan-400" /> : <ChevronDown className="size-3 text-cyan-400" />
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
                            sortDirection === 'asc' ? <ChevronUp className="size-3 text-cyan-400" /> : <ChevronDown className="size-3 text-cyan-400" />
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
                            sortDirection === 'asc' ? <ChevronUp className="size-3 text-cyan-400" /> : <ChevronDown className="size-3 text-cyan-400" />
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
                            sortDirection === 'asc' ? <ChevronUp className="size-3 text-cyan-400" /> : <ChevronDown className="size-3 text-cyan-400" />
                          ) : (
                            <ArrowUpDown className="size-2.5 text-muted-foreground/40" />
                          )}
                        </div>
                      </TableHead>
                      <TableHead>Movement Flow</TableHead>
                      <TableHead className="pr-4 text-right">Actions</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {pagedItems.length === 0 ? (
                      <TableRow>
                        <TableCell colSpan={7} className="py-12 text-center text-xs font-mono text-muted-foreground">
                          No camera presence episodes matching the current filters.
                        </TableCell>
                      </TableRow>
                    ) : (
                      (pagedItems as typeof episodes).map((ep) => {
                        const isExpanded = expandedEpisodeId === ep.id
                        return (
                          <Fragment key={ep.id}>
                            <TableRow className="border-border/40 hover:bg-muted/30 font-mono text-xs">
                              <TableCell className="pl-4 font-semibold text-foreground">
                                <div className="flex items-center gap-2">
                                  <FaceTile tone={ep.snapshotTone} size="sm" />
                                  <div>
                                    <p className="font-bold text-foreground text-xs">{ep.subjectName}</p>
                                    <p className="text-[10px] text-muted-foreground">{ep.role}</p>
                                  </div>
                                </div>
                              </TableCell>
                              <TableCell>
                                <span className="font-bold text-foreground">{ep.cameraName}</span>
                                <span className="block text-[10px] text-muted-foreground font-sans">{ep.zone || 'General Zone'}</span>
                              </TableCell>
                              <TableCell className="text-emerald-400 font-semibold">
                                {formatTime(ep.inTime)} IST
                              </TableCell>
                              <TableCell className="text-rose-400 font-semibold">
                                {formatTime(ep.outTime)} IST
                              </TableCell>
                              <TableCell>
                                <Badge variant="outline" className="font-mono text-xs bg-muted/40">
                                  {ep.dwellFormatted || `${ep.dwellSeconds.toFixed(1)}s`}
                                </Badge>
                              </TableCell>
                              <TableCell>
                                <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                                  <ArrowRight className="size-3 text-cyan-400" />
                                  {ep.direction}
                                </span>
                              </TableCell>
                              <TableCell className="pr-4 text-right">
                                <Button
                                  size="xs"
                                  variant="ghost"
                                  onClick={() => setExpandedEpisodeId(isExpanded ? null : ep.id)}
                                  className="h-7 text-xs font-mono text-primary hover:text-primary/80"
                                >
                                  {isExpanded ? 'Hide' : 'Details'}
                                </Button>
                              </TableCell>
                            </TableRow>
                            {isExpanded && (
                              <TableRow className="bg-muted/15 border-border/60">
                                <TableCell colSpan={7} className="p-3 pl-8">
                                  <div className="flex flex-wrap gap-4 text-xs font-mono text-muted-foreground">
                                    <span>Peak Confidence: <strong className="text-foreground">{ep.peakConfidence.toFixed(1)}%</strong></span>
                                    <span>Total Frame Detections: <strong className="text-foreground">{ep.detectionCount}</strong></span>
                                    <span>Episode ID: <strong className="text-foreground">{ep.id}</strong></span>
                                    <span>Camera ID: <strong className="text-foreground">{ep.cameraId}</strong></span>
                                  </div>
                                </TableCell>
                              </TableRow>
                            )}
                          </Fragment>
                        )
                      })
                    )}
                  </TableBody>
                </Table>
              ) : (
                /* ================= VIEW 2: Raw Detection Logs Table ================= */
                <Table>
                  <TableHeader>
                    <TableRow className="hover:bg-transparent bg-muted/30 text-xs">
                      <TableHead className="pl-4">Identity / Profile</TableHead>
                      <TableHead>Camera</TableHead>
                      <TableHead>Timestamp (IST)</TableHead>
                      <TableHead>Confidence</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Safety PPE</TableHead>
                      <TableHead className="pr-4 text-right">Lineage</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {pagedItems.length === 0 ? (
                      <TableRow>
                        <TableCell colSpan={7} className="py-12 text-center text-xs font-mono text-muted-foreground">
                          No raw detection events matching the current filters.
                        </TableCell>
                      </TableRow>
                    ) : (
                      (pagedItems as typeof rawLogs).map((log) => {
                        const isRec = log.status === 'recognized' && log.profileName
                        return (
                          <TableRow key={log.id} className="border-border/40 hover:bg-muted/30 font-mono text-xs">
                            <TableCell className="pl-4">
                              <div className="flex items-center gap-2.5">
                                <FaceTile tone={log.snapshotTone} image={log.faceImage} size="sm" />
                                <div>
                                  <p className="font-bold text-xs text-foreground">
                                    {log.profileName || 'Unknown Subject'}
                                  </p>
                                  <p className="text-[10px] text-muted-foreground">{log.id.slice(0, 8)}...</p>
                                </div>
                              </div>
                            </TableCell>
                            <TableCell>
                              <span className="font-semibold text-foreground">{log.cameraName || log.cameraId}</span>
                            </TableCell>
                            <TableCell className="tabular-nums text-foreground/90">
                              {formatDateTime(log.timestamp)}
                            </TableCell>
                            <TableCell>
                              <ConfidenceMeter value={log.confidence} className="w-24" />
                            </TableCell>
                            <TableCell>
                              <StatusBadge status={log.status} />
                            </TableCell>
                            <TableCell>
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <PpeBadge value={log.wearingHelmet} label="Hat" icon="⛑️" />
                                <PpeBadge value={log.wearingVest} label="Vest" icon="🦺" />
                              </div>
                            </TableCell>
                            <TableCell className="pr-4 text-right">
                              <Button
                                size="xs"
                                variant="outline"
                                className="h-6 gap-1 font-mono text-[10px] border-border hover:border-primary/50"
                                onClick={() => setSelectedEventId(log.id)}
                              >
                                <Workflow className="size-2.5 text-primary" />
                                <span>Lineage</span>
                              </Button>
                            </TableCell>
                          </TableRow>
                        )
                      })
                    )}
                  </TableBody>
                </Table>
              )}
            </CardContent>

            {/* Pagination Controls */}
            <div className="flex items-center justify-between border-t border-border px-4 py-2.5 bg-card/40">
              <p className="font-mono text-xs text-muted-foreground">
                Page {current + 1} of {pageCount} · {activeItems.length} {viewMode === 'episodes' ? 'episodes' : 'raw detections'}
              </p>
              <div className="flex gap-1.5">
                <Button
                  size="icon-sm"
                  variant="outline"
                  disabled={current === 0}
                  onClick={() => setPage((p) => Math.max(0, p - 1))}
                  aria-label="Previous page"
                  className="h-7 w-7"
                >
                  <ChevronLeft className="size-3.5" />
                </Button>
                <Button
                  size="icon-sm"
                  variant="outline"
                  disabled={current >= pageCount - 1}
                  onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}
                  aria-label="Next page"
                  className="h-7 w-7"
                >
                  <ChevronRight className="size-3.5" />
                </Button>
              </div>
            </div>
          </Card>
          </>
          )} />
        </div>
      </div>

      {/* Forensic Lineage Drawer */}
      {selectedEventId && (
        <LineageDrawer
          eventId={selectedEventId}
          open={Boolean(selectedEventId)}
          onClose={() => setSelectedEventId(null)}
        />
      )}
    </div>
  )
}
