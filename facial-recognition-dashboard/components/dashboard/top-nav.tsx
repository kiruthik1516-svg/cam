import { useQuery } from '@tanstack/react-query'
import { fetchKpis, fetchVersionBundle } from '@/lib/api'
import { formatNumber, healthLabel } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  Camera as CameraIcon,
  ScanFace,
  ShieldAlert,
  Activity,
  Layers,
  CheckCircle2,
  HardDrive,
  LogOut,
  Shield,
  UserCog,
  Eye,
  Settings,
} from 'lucide-react'
import type { SystemHealth } from '@/lib/types'
import { useDashboardMode } from '@/lib/mode-context'
import { useCurrentUser } from '@/lib/auth-context'
import { SettingsModal } from './settings-modal'
import { ConnectionChip } from './connection-chip'
import { useConnectionStatus } from '@/lib/realtime/connection-store'
import { useState, useEffect } from 'react'

function VersionBundleBadge() {
  const { data: bundle, isLoading, isError } = useQuery({
    queryKey: ['version-bundle'],
    queryFn: () => fetchVersionBundle(),
    staleTime: 60000,
  })

  if (isLoading) {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-muted/60 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground animate-pulse">
        <Layers className="size-3" />
        <span>hash: ...</span>
      </span>
    )
  }

  if (isError || !bundle) {
    return (
      <span className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground" title="Version metadata currently offline">
        <Layers className="size-3 opacity-60" />
        <span>v3.0</span>
      </span>
    )
  }

  const shortHash = bundle.versionBundleHash ? bundle.versionBundleHash.slice(0, 8) : 'v3.0'

  return (
    <div className="group relative inline-block">
      <span
        tabIndex={0}
        aria-label={`AI model version bundle ${shortHash}`}
        className="inline-flex cursor-help items-center gap-1.5 rounded-md border border-border/80 bg-muted/70 px-2 py-0.5 font-mono text-[11px] font-medium text-foreground transition-colors hover:border-primary/40 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        <Layers className="size-3 text-primary" />
        <span className="tracking-tight">{shortHash}</span>
        {bundle.isProductionReady && (
          <CheckCircle2 className="size-3 text-success" />
        )}
      </span>

      {/* Hover popover tooltip */}
      <div className="pointer-events-none absolute left-0 top-full z-50 mt-1 hidden w-64 rounded-lg border border-border bg-popover/95 p-3 shadow-xl backdrop-blur-md group-hover:block group-focus-within:block">
        <p className="text-xs font-semibold text-foreground">AI Model Version Bundle</p>
        <div className="mt-2 space-y-1 font-mono text-[10px] text-muted-foreground">
          <div className="flex justify-between">
            <span>Detection:</span>
            <span className="text-foreground">{bundle.detectionModelVersion}</span>
          </div>
          <div className="flex justify-between">
            <span>Embedding:</span>
            <span className="text-foreground">{bundle.embeddingModelVersion}</span>
          </div>
          <div className="flex justify-between">
            <span>Gallery / Thresh:</span>
            <span className="text-foreground">v{bundle.galleryVersion} / v{bundle.thresholdVersion}</span>
          </div>
          <div className="flex justify-between">
            <span>Algorithm:</span>
            <span className="text-foreground">{bundle.algorithmVersion}</span>
          </div>
          <div className="mt-1 flex items-center justify-between border-t border-border/60 pt-1">
            <span>Full Hash:</span>
            <span className="truncate max-w-[120px] text-primary" title={bundle.versionBundleHash}>
              {bundle.versionBundleHash}
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}

/** `unknown` = the KPI feed has not answered (loading or failed). Never render that as healthy. */
type HealthState = SystemHealth | 'unknown'

function HealthDot({ health }: { health: HealthState }) {
  const styles: Record<HealthState, string> = {
    green: 'bg-success shadow-[0_0_0_3px_var(--success)]/20',
    yellow: 'bg-warning',
    red: 'bg-destructive',
    unknown: 'bg-transparent ring-2 ring-inset ring-muted-foreground/70',
  }
  return (
    <span className="relative flex size-2.5" aria-hidden="true">
      {health !== 'green' && health !== 'unknown' && (
        <span
          className={cn(
            'absolute inline-flex size-full animate-ping rounded-full opacity-60',
            health === 'red' ? 'bg-destructive' : 'bg-warning',
          )}
        />
      )}
      <span className={cn('relative inline-flex size-2.5 rounded-full', styles[health])} />
    </span>
  )
}

function Kpi({
  icon: Icon,
  label,
  value,
  tone,
  badge,
}: {
  icon: React.ComponentType<{ className?: string }>
  label: string
  value: string
  tone?: string
  badge?: number
}) {
  return (
    <div className="flex items-center gap-2.5 sm:gap-3 px-3 sm:px-4 py-1 sm:py-0">
      <span
        className={cn(
          'relative flex size-8 sm:size-9 items-center justify-center rounded-md bg-muted text-muted-foreground shrink-0',
          tone,
        )}
      >
        <Icon className="size-4 sm:size-4.5" />
        {badge ? (
          <span className="absolute -right-1.5 -top-1.5 flex min-w-4.5 items-center justify-center rounded-full bg-destructive px-1 py-0.5 font-mono text-[10px] font-bold leading-none text-destructive-foreground ring-2 ring-background">
            {badge}
          </span>
        ) : null}
      </span>
      <div className="leading-tight min-w-0">
        <p className="font-mono text-base sm:text-lg font-semibold tabular-nums tracking-tight truncate">
          {value}
        </p>
        <p className="text-[10px] sm:text-[11px] uppercase tracking-wide text-muted-foreground truncate">
          {label}
        </p>
      </div>
    </div>
  )
}

function UserBadge() {
  const { username, role, logout } = useCurrentUser()

  const roleStyles = {
    admin: 'border-primary/40 bg-primary/10 text-primary',
    operator: 'border-info/40 bg-info/10 text-info',
    viewer: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-400',
  }[role] || 'border-border bg-muted text-muted-foreground'

  const RoleIcon = role === 'admin' ? Shield : role === 'operator' ? UserCog : Eye

  return (
    <div className="flex items-center gap-2.5 rounded-lg border border-border/80 bg-card/70 px-3 py-1.5 shadow-sm backdrop-blur-sm">
      <div className="flex size-7 items-center justify-center rounded-full bg-primary/15 font-mono text-xs font-bold text-primary ring-1 ring-primary/30">
        {username.slice(0, 2).toUpperCase()}
      </div>
      <div className="flex flex-col text-left leading-none">
        <span className="font-semibold text-xs text-foreground tracking-tight max-w-[120px] truncate" title={username}>
          {username}
        </span>
        <span className={cn('mt-0.5 inline-flex items-center gap-1 rounded border px-1 py-0.5 font-mono text-[9px] font-bold uppercase tracking-wider', roleStyles)}>
          <RoleIcon className="size-2.5" />
          {role}
        </span>
      </div>
      <button
        type="button"
        onClick={() => logout()}
        title={`Log out (${username})`}
        aria-label={`Log out ${username}`}
        className="ml-1 flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-destructive/15 hover:text-destructive transition-colors"
      >
        <LogOut className="size-3.5" />
      </button>
    </div>
  )
}

const WORKSPACES = [
  { id: 'sentry', label: 'Live Sentry', icon: '🛡️' },
  { id: 'attendance', label: 'Attendance', icon: '🏢' },
  { id: 'asset', label: 'Asset Flow', icon: '📦' },
  { id: 'audit', label: 'CCTV Audit', icon: '🔍' },
] as const

export function TopNav() {
  const { mode, setMode, workspace, setWorkspace, selectedBatchId } = useDashboardMode()
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState('cameras')
  const [assignedWorkspaces, setAssignedWorkspaces] = useState<Record<string, boolean>>({
    sentry: true,
    attendance: true,
    asset: true,
    audit: true,
  })

  useEffect(() => {
    const handleOpenSettings = (event: Event) => {
      const detail = (event as CustomEvent<{ tab?: string }>).detail
      if (detail?.tab) {
        setSettingsTab(detail.tab)
      } else {
        setSettingsTab('cameras')
      }
      setSettingsOpen(true)
    }
    window.addEventListener('sentinel:open-settings', handleOpenSettings)
    return () => window.removeEventListener('sentinel:open-settings', handleOpenSettings)
  }, [])

  useEffect(() => {
    try {
      const saved = localStorage.getItem('sentinel_assigned_workspaces')
      if (saved) {
        setAssignedWorkspaces(JSON.parse(saved))
      }
    } catch {
      // Storage unavailable or corrupt: keep the default workspaces.
    }
  }, [settingsOpen])

  const { data: kpis, isError: kpisError } = useQuery({
    queryKey: ['kpis', mode, selectedBatchId],
    queryFn: () => fetchKpis(mode, selectedBatchId ?? undefined),
  })

  // Fail closed: a missing/failed KPI feed is "unknown", never "nominal".
  // A cached "Nominal" must not read as verified while the connection is stale or down.
  const { state: connectionState } = useConnectionStatus()
  const connectionUnverified = connectionState === 'stale' || connectionState === 'offline'
  const health: HealthState =
    !connectionUnverified &&
    (kpis?.systemHealth === 'green' || kpis?.systemHealth === 'yellow' || kpis?.systemHealth === 'red')
      ? kpis.systemHealth
      : 'unknown'
  const healthText =
    health === 'unknown'
      ? connectionUnverified
        ? 'Unverified'
        : kpisError
          ? 'No data'
          : 'Checking…'
      : healthLabel[health]
  const connectedCameras =
    typeof kpis?.connectedCameras === 'number' ? kpis.connectedCameras : null
  const totalCameras = typeof kpis?.totalCameras === 'number' ? kpis.totalCameras : null
  const detectionsToday =
    typeof kpis?.detectionsToday === 'number' ? kpis.detectionsToday : null
  const activeAlerts = typeof kpis?.activeAlerts === 'number' ? kpis.activeAlerts : null

  return (
    <header className="sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur-md">
      <div className="flex flex-col gap-2.5 px-4 py-2.5 lg:flex-row lg:items-center lg:justify-between lg:px-6">
        {/* Left: Brand + 4 Workspaces */}
        <div className="flex flex-col sm:flex-row sm:items-center gap-3 min-w-0">
          <div className="flex items-center justify-between sm:justify-start gap-2.5">
            <div className="flex items-center gap-2.5">
              <span className="flex size-8 items-center justify-center rounded-lg bg-primary/15 text-primary ring-1 ring-inset ring-primary/30 shrink-0">
                <ScanFace className="size-4.5" />
              </span>
              <div className="leading-tight">
                <div className="flex items-center gap-1.5">
                  <p className="text-sm font-bold tracking-tight text-foreground">SENTINEL</p>
                  <VersionBundleBadge />
                </div>
                <p className="text-[10px] text-muted-foreground whitespace-nowrap">
                  Vision Operations OS
                </p>
              </div>
            </div>

            <div className="sm:hidden">
              <UserBadge />
            </div>
          </div>

          <div className="hidden sm:block h-5 w-px bg-border/80" />

          {/* 4 Core Workspaces Segmented Control */}
          <div className="flex items-center rounded-lg border border-border/80 bg-muted/50 p-1 shadow-inner shrink-0 overflow-x-auto scrollbar-none w-full sm:w-auto">
            {WORKSPACES.filter(({ id }) => assignedWorkspaces[id] !== false).map(({ id, label, icon }) => {
              const isActive = workspace === id
              return (
                <button
                  key={id}
                  type="button"
                  id={`ws-btn-${id}`}
                  aria-pressed={isActive}
                  onClick={() => setWorkspace(id)}
                  className={cn(
                    "flex-1 sm:flex-initial flex items-center justify-center gap-1.5 rounded-md px-3 py-1 text-xs font-semibold transition-all whitespace-nowrap",
                    isActive
                      ? "bg-background text-foreground shadow-sm ring-1 ring-border font-bold text-primary"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <span className="text-sm" aria-hidden="true">{icon}</span>
                  <span>{label}</span>
                </button>
              )
            })}
          </div>

          {/* Global Surveillance Mode Switch */}
          <div className="flex items-center rounded-lg border border-border/80 bg-muted/50 p-0.5 shadow-inner shrink-0 w-full sm:w-auto">
            <button
              type="button"
              onClick={() => setMode('live')}
              aria-pressed={mode === 'live'}
              className={cn(
                "flex-1 sm:flex-initial flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-semibold transition-all whitespace-nowrap",
                mode === 'live'
                  ? "bg-background text-foreground shadow-sm ring-1 ring-border"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              <span className={cn("size-2 rounded-full", mode === 'live' ? "bg-emerald-500 animate-pulse" : "bg-muted-foreground/40")} />
              <span>Live</span>
            </button>
            <button
              type="button"
              onClick={() => setMode('archive')}
              aria-pressed={mode === 'archive'}
              className={cn(
                "flex-1 sm:flex-initial flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-semibold transition-all whitespace-nowrap",
                mode === 'archive'
                  ? "bg-background text-amber-500 shadow-sm ring-1 ring-amber-500/40"
                  : "text-muted-foreground hover:text-foreground"
              )}
            >
              <HardDrive className={cn("size-3", mode === 'archive' ? "text-amber-500" : "text-muted-foreground")} />
              <span>Archive</span>
            </button>
          </div>
        </div>

        {/* Right: Compact KPI Ticker + User Badge */}
        <div className="flex items-center justify-between lg:justify-end gap-3 shrink-0">
          <div className="flex items-center gap-2 sm:gap-3 px-3 py-1 rounded-lg border border-border/80 bg-card/60 shadow-sm backdrop-blur-sm font-mono text-xs">
            <div className="flex items-center gap-1.5 text-muted-foreground" title={mode === 'live' ? "Live Cameras Online" : "Archive Cameras"}>
              <CameraIcon className="size-3.5 text-foreground" />
              <span className="font-semibold text-foreground">
                {connectedCameras !== null && totalCameras !== null ? `${connectedCameras}/${totalCameras}` : '—/—'}
              </span>
            </div>
            <span className="text-border">|</span>
            <div className="flex items-center gap-1.5 text-muted-foreground" title="Detections">
              <ScanFace className="size-3.5 text-foreground" />
              <span className="font-semibold text-foreground">{formatNumber(detectionsToday)}</span>
            </div>
            <span className="text-border">|</span>
            <div className="flex items-center gap-1.5" title="Active Security Alerts">
              <ShieldAlert className={cn("size-3.5", activeAlerts && activeAlerts > 0 ? "text-destructive animate-pulse" : "text-muted-foreground")} />
              <span className={cn("font-semibold", activeAlerts && activeAlerts > 0 ? "text-destructive" : "text-foreground")}>
                {activeAlerts !== null ? activeAlerts : '0'}
              </span>
            </div>
            <span className="text-border">|</span>
            <div
              className="flex items-center gap-1.5"
              title={
                health === 'unknown'
                  ? connectionUnverified
                    ? 'System health cannot be verified: the connection is stale or down'
                    : 'System health unknown: KPI feed not responding'
                  : 'System Health'
              }
              role="status"
              aria-label={`System health: ${healthText}`}
            >
              <HealthDot health={health} />
              <span
                className={cn(
                  'text-[11px] font-sans font-medium capitalize',
                  health === 'unknown' ? 'text-muted-foreground' : 'text-foreground',
                )}
              >
                {healthText}
              </span>
            </div>
            <span className="text-border">|</span>
            <ConnectionChip />
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              id="btn-open-settings"
              onClick={() => {
                setSettingsTab('cameras')
                setSettingsOpen(true)
              }}
              className="flex items-center justify-center size-8 rounded-lg border border-border/80 bg-card hover:bg-muted text-muted-foreground hover:text-foreground transition-all shadow-sm"
              title="System Settings & Configuration Control Center"
              aria-label="Open system settings"
            >
              <Settings className="size-4" />
            </button>
            <div className="hidden sm:flex">
              <UserBadge />
            </div>
          </div>
        </div>
      </div>

      {/* Centralized Settings & Configuration Modal */}
      <SettingsModal open={settingsOpen} onOpenChange={setSettingsOpen} initialTab={settingsTab} />
    </header>
  )
}
