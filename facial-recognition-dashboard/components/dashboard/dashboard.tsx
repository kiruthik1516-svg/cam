'use client'

import { useState, useEffect, useRef } from 'react'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { TopNav } from './top-nav'
import { AlertsTab } from './tabs/alerts-tab'
import { ForensicTab } from './tabs/forensic-tab'
import { ProfilesTab } from './tabs/profiles-tab'
import { AnalyticsTab } from './tabs/analytics-tab'
import { AttendanceTab } from './tabs/attendance-tab'
import { SystemTab } from './tabs/system-tab'
import { CctvAuditPanel } from './cctv-audit-panel'
import { CctvPersonsTab } from './tabs/cctv-persons-tab'
import { RoiStudioTab } from './tabs/roi-studio'
import { OperationalVisitsTab } from './tabs/operational-visits-tab'
import { AssetFlowTab } from './tabs/asset-flow-tab'
import { HazardShieldTab } from './tabs/hazard-shield-tab'
import { LiveAlertsAndDetectionsTab } from './tabs/alerts-and-detections-tab'
import { VisionLayersTab } from './tabs/vision-layers-tab'
import { ErrorBoundary } from '@/components/ui/error-boundary'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  connectAlertsWebSocket,
  connectCamerasWebSocket,
  connectKpisWebSocket,
  adaptFaceLog,
  fetchAlerts,
} from '@/lib/api'
import {
  DashboardModeProvider,
  useDashboardMode,
  type WorkspaceType,
} from '@/lib/mode-context'
import {
  Siren,
  Search,
  HardDrive,
  UsersRound,
  ChartColumnBig,
  ServerCog,
  Radio,
  ScanFace,
  FileText,
  Compass,
  ShieldCheck,
  ShieldAlert,
  UserCheck,
  Package,
  BellRing,
  BrainCircuit,
  TriangleAlert,
} from 'lucide-react'
import { ExportReportModal } from './export-report-modal'

/**
 * Fullscreen CCTV mode removes the top nav and the alert sidebar, so alerts would
 * have nowhere to appear. This compact strip stays visible there: it only renders
 * when there are unacknowledged alerts, or when the alert feed itself is failing
 * (a dead feed must not look the same as "no alerts").
 */
function FullscreenAlertStrip({ onExit }: { onExit: () => void }) {
  const { mode, selectedBatchId } = useDashboardMode()
  const { data, isError } = useQuery({
    queryKey: ['alerts', mode, selectedBatchId],
    queryFn: () => fetchAlerts(50, mode, selectedBatchId ?? undefined),
    refetchInterval: mode === 'live' ? 3000 : false,
  })

  const unacked = (data ?? []).filter((a) => !a.acknowledged)
  const critical = unacked.filter((a) => a.severity === 'critical')
  const latest = critical[0] ?? unacked[0]

  if (!isError && unacked.length === 0) return null

  const urgent = isError || critical.length > 0
  return (
    <div
      role={urgent ? 'alert' : 'status'}
      className={cn(
        'fixed left-1/2 top-1 z-[60] flex max-w-[min(92vw,640px)] -translate-x-1/2 items-center gap-2.5 rounded-md border px-3 py-1.5 text-xs shadow-lg',
        urgent
          ? 'border-destructive/60 bg-destructive/90 text-destructive-foreground'
          : 'border-warning/50 bg-card text-foreground',
      )}
    >
      <TriangleAlert className="size-4 shrink-0" aria-hidden="true" />
      <span className="min-w-0 truncate font-semibold">
        {isError
          ? 'Alert feed unavailable'
          : `${unacked.length} unacknowledged${critical.length ? ` · ${critical.length} critical` : ''}`}
        {!isError && latest ? (
          <span className="ml-2 font-normal opacity-90">
            {latest.profileName || 'Unidentified target'} · {latest.cameraName || latest.cameraId}
          </span>
        ) : null}
      </span>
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

interface TabDefinition {
  value: string
  label: string
  icon: React.ComponentType<{ className?: string }>
}

const WORKSPACE_TABS: Record<WorkspaceType, TabDefinition[]> = {
  sentry: [
    { value: 'alerts', label: 'Live CCTV Wall', icon: Siren },
    { value: 'activity-alerts', label: 'Live Alerts & Detections', icon: BellRing },
    { value: 'system', label: 'System Health', icon: ServerCog },
  ],
  attendance: [
    { value: 'attendance', label: 'Workforce Attendance', icon: UserCheck },
    { value: 'analytics', label: 'Analytics & Insights', icon: ChartColumnBig },
    { value: 'forensic', label: 'Forensic Analysis', icon: Search },
    { value: 'profiles', label: 'Vector Management', icon: UsersRound },
  ],
  asset: [
    { value: 'asset-flow', label: 'Asset & Bay Dwells', icon: Package },
    { value: 'hazard-shield', label: 'Hazard & Pest Shield', icon: ShieldAlert },
    { value: 'roi-studio', label: 'Visual ROI Studio', icon: Compass },
    { value: 'ai-layers', label: 'AI Layers & Rules', icon: BrainCircuit },
  ],
  audit: [
    { value: 'audit', label: 'CCTV Audit & Ingest', icon: HardDrive },
    { value: 'operational-visits', label: 'Operational Visits Ledger', icon: ShieldCheck },
    { value: 'footage-persons', label: 'Footage Detected Persons', icon: ScanFace },
  ],
}

const TAB_TO_WORKSPACE: Record<string, WorkspaceType> = {
  alerts: 'sentry',
  'activity-alerts': 'sentry',
  system: 'sentry',

  attendance: 'attendance',
  forensic: 'attendance',
  profiles: 'attendance',
  analytics: 'attendance',

  'asset-flow': 'asset',
  'hazard-shield': 'asset',
  'roi-studio': 'asset',
  'ai-layers': 'asset',

  audit: 'audit',
  'operational-visits': 'audit',
  'footage-persons': 'audit',
}

const WORKSPACE_LABELS: Record<WorkspaceType, { title: string; badge: string }> = {
  sentry: { title: 'Live Sentry', badge: 'Surveillance' },
  attendance: { title: 'Workforce Attendance', badge: 'Roster & Shifts' },
  asset: { title: 'Asset Flow', badge: 'Inventory & Bay Dwells' },
  audit: { title: 'CCTV Forensic Audit', badge: '415 Parity' },
}

function DashboardInner() {
  const { mode, setMode, workspace, setWorkspace } = useDashboardMode()
  const [tab, setTab] = useState<string>('alerts')
  const [showExportModal, setShowExportModal] = useState<boolean>(false)
  const [isDvrFullscreen, setIsDvrFullscreen] = useState<boolean>(false)
  const [liveSentryAlert, setLiveSentryAlert] = useState<{
    id: string
    cameraName: string
    profileName: string | null
    status: string
    timestamp: string
  } | null>(null)

  const handleToggleDvrFullscreen = () => {
    setIsDvrFullscreen((prev) => {
      const next = !prev
      if (typeof document !== 'undefined') {
        if (next && document.documentElement.requestFullscreen) {
          document.documentElement.requestFullscreen().catch(() => {})
        } else if (!next && document.fullscreenElement && document.exitFullscreen) {
          document.exitFullscreen().catch(() => {})
        }
      }
      return next
    })
  }

  useEffect(() => {
    const handleFsChange = () => {
      if (!document.fullscreenElement && isDvrFullscreen) {
        setIsDvrFullscreen(false)
      }
    }
    document.addEventListener('fullscreenchange', handleFsChange)
    return () => document.removeEventListener('fullscreenchange', handleFsChange)
  }, [isDvrFullscreen])

  const queryClient = useQueryClient()

  // Ensure active tab is within current workspace
  useEffect(() => {
    const tabsForWs = WORKSPACE_TABS[workspace] || WORKSPACE_TABS.sentry
    const isCurrentTabInWs = tabsForWs.some((t) => t.value === tab)
    if (!isCurrentTabInWs && tabsForWs.length > 0) {
      setTab(tabsForWs[0].value)
    }
  }, [workspace])

  // Sync mode changes with workspace
  useEffect(() => {
    if (mode === 'archive' && workspace === 'sentry') {
      setWorkspace('audit')
    } else if (mode === 'live' && workspace === 'audit') {
      setWorkspace('sentry')
    }
  }, [mode, workspace, setWorkspace])

  // Custom event listener for inter-tab deep navigation
  useEffect(() => {
    const handleTabSwitch = (e: Event) => {
      const detail = (e as CustomEvent).detail
      if (detail && typeof detail === 'string') {
        const targetWs = TAB_TO_WORKSPACE[detail]
        if (targetWs && targetWs !== workspace) {
          setWorkspace(targetWs)
        }
        setTab(detail)
      }
    }
    window.addEventListener('switch-dashboard-tab', handleTabSwitch)
    return () => window.removeEventListener('switch-dashboard-tab', handleTabSwitch)
  }, [workspace, setWorkspace])

  // `mode` is read through a ref so toggling Live/Archive does NOT tear down and
  // reopen the sockets (events were being lost during the reconnect gap).
  const modeRef = useRef(mode)
  useEffect(() => {
    modeRef.current = mode
  }, [mode])

  // Global WebSocket Sentry listener (always listening regardless of mode)
  useEffect(() => {
    // Coalesce bursts of socket events into one refetch per query-key group.
    // (Previously this wrote to ['face-logs'] / ['unknown-captures'] directly, but
    // every real query uses a longer key, so those writes landed in caches nobody reads.)
    const pending = new Set<string>()
    let timer: ReturnType<typeof setTimeout> | null = null
    const scheduleInvalidate = (...keys: string[]) => {
      keys.forEach((k) => pending.add(k))
      if (timer) return
      timer = setTimeout(() => {
        timer = null
        const batch = Array.from(pending)
        pending.clear()
        batch.forEach((k) => queryClient.invalidateQueries({ queryKey: [k] }))
      }, 300)
    }

    const wsAlerts = connectAlertsWebSocket((data: unknown) => {
      const alertData = data as Record<string, unknown> | null
      if (alertData && alertData.id) {
        try {
          const newLog = adaptFaceLog(alertData)

          // If in Archive mode and an alert comes from a live camera, trigger Live Sentry banner
          if (
            modeRef.current === 'archive' &&
            (newLog.status === 'flagged' || (newLog as any).role === 'blacklist' || (newLog as any).role === 'watchlist')
          ) {
            setLiveSentryAlert({
              id: newLog.id,
              cameraName: newLog.cameraName,
              profileName: newLog.profileName,
              status: newLog.status,
              timestamp: newLog.timestamp,
            })
          }
        } catch (e) {
          console.error('WebSocket adaptation error:', e)
        }
      }
      scheduleInvalidate('alerts', 'face-logs')
    })

    const wsCameras = connectCamerasWebSocket(() => {
      scheduleInvalidate('cameras')
    })

    const wsKpis = connectKpisWebSocket(() => {
      scheduleInvalidate('kpis', 'footfall', 'attendance', 'gender-dist')
    })

    return () => {
      if (timer) clearTimeout(timer)
      wsAlerts.close()
      wsCameras.close()
      wsKpis.close()
    }
  }, [queryClient])

  const currentTabs = WORKSPACE_TABS[workspace] || WORKSPACE_TABS.sentry

  const isDvrActive = isDvrFullscreen && tab === 'alerts'

  return (
    <div className={cn("min-h-screen", isDvrActive && "overflow-hidden")}>
      {!isDvrActive && <TopNav />}
      {isDvrActive && <FullscreenAlertStrip onExit={handleToggleDvrFullscreen} />}

      {/* Floating Live Sentry Alert Banner (Interruption if live alert happens while viewing archive) */}
      {!isDvrActive && liveSentryAlert && mode === 'archive' && (
        <div role="alert" className="fixed bottom-6 right-6 z-50 flex max-w-md items-center gap-3 rounded-xl border border-destructive/50 bg-card/95 p-4 shadow-2xl backdrop-blur-md animate-in slide-in-from-bottom-5">
          <div className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-destructive/20 text-destructive ring-1 ring-destructive/40">
            <Radio className="size-5 animate-pulse" />
          </div>
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-destructive animate-ping" />
              <p className="text-[11px] font-bold uppercase tracking-wider text-destructive">
                Live Security Alert
              </p>
            </div>
            <p className="text-xs font-semibold text-foreground truncate mt-0.5">
              {liveSentryAlert.profileName ? `${liveSentryAlert.profileName} Flagged` : 'Suspicious Target Detected'}
            </p>
            <p className="text-[10px] text-muted-foreground truncate">
              Camera: {liveSentryAlert.cameraName} &bull; Just now
            </p>
          </div>
          <div className="flex flex-col gap-1 shrink-0">
            <Button
              size="sm"
              variant="destructive"
              className="h-7 text-xs font-semibold px-2.5"
              onClick={() => {
                setWorkspace('sentry')
                setMode('live')
                setTab('alerts')
                setLiveSentryAlert(null)
              }}
            >
              View Live
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className="h-6 text-[10px] text-muted-foreground hover:text-foreground"
              onClick={() => setLiveSentryAlert(null)}
            >
              Dismiss
            </Button>
          </div>
        </div>
      )}

      <Tabs
        value={tab}
        onValueChange={(v) => {
          setTab(v as string)
          const targetWs = TAB_TO_WORKSPACE[v]
          if (targetWs && targetWs !== workspace) {
            setWorkspace(targetWs)
          }
        }}
        className="gap-0"
      >
        {!isDvrActive && (
          <div className="border-b border-border bg-background/95 px-3 backdrop-blur-md lg:px-6">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-2 min-w-0 flex-1 overflow-x-auto scrollbar-none py-0.5">
                <TabsList
                  variant="line"
                  className="h-auto w-max justify-start gap-1 p-0 bg-transparent"
                >
                  {currentTabs.map(({ value, label, icon: Icon }) => (
                    <TabsTrigger
                      key={value}
                      value={value}
                      className="h-9 shrink-0 flex-initial gap-1.5 px-3 text-xs font-medium text-muted-foreground transition-all hover:text-foreground data-active:text-foreground data-active:font-semibold"
                    >
                      <Icon className="size-3.5 shrink-0" />
                      <span className="whitespace-nowrap">{label}</span>
                    </TabsTrigger>
                  ))}
                </TabsList>
              </div>

              <div className="flex shrink-0 items-center gap-2">
                <Button
                  size="sm"
                  onClick={() => setShowExportModal(true)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-xs font-semibold text-amber-400 hover:bg-amber-500/20 hover:text-amber-300 transition-all shadow-sm cursor-pointer"
                  title="Export Compliance Report"
                >
                  <FileText className="size-3.5 shrink-0" />
                  <span className="hidden sm:inline">Export Report</span>
                </Button>
                {workspace === 'audit' && (
                  <span className="hidden xl:inline-flex items-center gap-1.5 rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 text-[10px] font-medium text-amber-500">
                    <HardDrive className="size-3" />
                    <span>Forensic Audit Mode</span>
                  </span>
                )}
              </div>
            </div>
          </div>
        )}

        <main
          className={cn(
            isDvrActive
              ? "fixed inset-0 z-50 bg-black p-0 m-0 w-screen h-screen overflow-hidden"
              : tab === 'alerts'
                ? "w-full p-2"
                : "mx-auto w-full p-4 lg:p-6"
          )}
        >
          <TabsContent value="alerts" className="m-0 p-0 h-full">
            <ErrorBoundary>
              <AlertsTab
                isFullscreen={isDvrFullscreen}
                onToggleFullscreen={handleToggleDvrFullscreen}
              />
            </ErrorBoundary>
          </TabsContent>
          <TabsContent value="activity-alerts">
            <ErrorBoundary><LiveAlertsAndDetectionsTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="attendance">
            <ErrorBoundary><AttendanceTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="asset-flow">
            <ErrorBoundary><AssetFlowTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="hazard-shield">
            <ErrorBoundary><HazardShieldTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="operational-visits">
            <ErrorBoundary><OperationalVisitsTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="roi-studio">
            <ErrorBoundary><RoiStudioTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="ai-layers">
            <ErrorBoundary><VisionLayersTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="forensic">
            <ErrorBoundary><ForensicTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="audit">
            <ErrorBoundary><CctvAuditPanel /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="footage-persons">
            <ErrorBoundary><CctvPersonsTab onNavigateToForensic={() => setTab('forensic')} /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="profiles">
            <ErrorBoundary><ProfilesTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="analytics">
            <ErrorBoundary><AnalyticsTab /></ErrorBoundary>
          </TabsContent>
          <TabsContent value="system">
            <ErrorBoundary><SystemTab /></ErrorBoundary>
          </TabsContent>
        </main>
      </Tabs>

      <ExportReportModal
        isOpen={showExportModal}
        onClose={() => setShowExportModal(false)}
      />
    </div>
  )
}

export function Dashboard() {
  return (
    <DashboardModeProvider>
      <DashboardInner />
    </DashboardModeProvider>
  )
}
