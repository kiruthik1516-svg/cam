'use client'

import React, { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { authFetch } from '@/lib/api/config'
import { sentinelJson } from '@/lib/api/sentinel'
import { fetchCameras } from '@/lib/api/cameras'
import { queryKeys } from '@/lib/query-keys'
import { FeedErrorNotice } from '../shared'
import { DataFreshness } from '../data-freshness'
import { useCurrentUser } from '@/lib/auth-context'
import type { Camera } from '@/lib/types'
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import {
  Package,
  RotateCw,
  AlertTriangle,
  Clock,
  Plus,
  FlaskConical,
  UserX,
  Compass,
  Radio,
} from 'lucide-react'
import { WidgetBoundary } from '@/components/ui/widget-boundary'

interface ActiveAsset {
  asset_id: string
  asset_class: string
  dwell_seconds: number
  is_occluded: boolean
  is_alarm: boolean
}

interface BayOccupancy {
  camera_id?: string | null
  zone_id: string
  name: string
  zone_type: string
  current_count: number
  max_capacity: number | null
  max_dwell_seconds?: number | null
  target_classes?: string[]
  occupancy_pct: number | null
  class_breakdown: Record<string, number>
  dwell_alarms_count: number
  transit_flow: { in: number; out: number }
  active_assets: ActiveAsset[]
}

const CLASS_ICONS: Record<string, string> = {
  chemical_drum: '🛢️',
  pallet: '📦',
  forklift: '🚜',
  truck: '🚚',
  car: '🚗',
  motorcycle: '🏍️',
  bus: '🚌',
  laptop: '💻',
  backpack: '🎒',
  suitcase: '🧳',
  handbag: '👜',
  bottle: '🍾',
  chair: '🪑',
  box: '📦',
}

export function AssetFlowTab() {
  const { canEdit } = useCurrentUser()
  const queryClient = useQueryClient()
  const [selectedCameraId, setSelectedCameraId] = useState<string>('all')
  const [showSimulator, setShowSimulator] = useState(false)
  const [statusMessage, setStatusMessage] = useState<string | null>(null)

  const { data: cameras = [] } = useQuery<Camera[]>({
    queryKey: queryKeys.cameras(),
    queryFn: () => fetchCameras(),
  })

  // Occupancy has no push channel, so this keeps a fixed poll (asset alarms also invalidate
  // the 'sentinel' prefix through RealtimeProvider for instant updates).
  const {
    data: baysData,
    isLoading: loading,
    isError,
    isFetching,
    refetch,
    dataUpdatedAt: baysUpdatedAt,
  } = useQuery<BayOccupancy[]>({
    queryKey: queryKeys.sentinel.assetBays(selectedCameraId),
    queryFn: () =>
      sentinelJson<BayOccupancy[]>(
        `/api/sentinel/assets/bays${selectedCameraId !== 'all' ? `?camera_id=${encodeURIComponent(selectedCameraId)}` : ''}`,
      ),
    refetchInterval: 3000,
  })
  const bays = useMemo(() => baysData ?? [], [baysData])
  /** No data at all and the request failed: counts are UNKNOWN, never zero. */
  const unavailable = isError && !baysData
  /** Have older data but the latest refresh failed. */
  const stale = isError && !!baysData

  const handleSimulate = async (action: 'add_drum' | 'dwell_alarm' | 'human_occlude') => {
    try {
      const camParam = selectedCameraId !== 'all' ? `&camera_id=${encodeURIComponent(selectedCameraId)}` : ''
      const res = await authFetch(`/api/sentinel/assets/simulate-action?action=${action}${camParam}`, {
        method: 'POST',
      })
      if (res.ok) {
        const data = await res.json()
        setStatusMessage(data.action || data.message || 'Simulation step triggered!')
        void queryClient.invalidateQueries({ queryKey: queryKeys.sentinel.all })
      } else {
        setStatusMessage(`Simulation failed (${res.status}).`)
      }
    } catch (err) {
      console.error('Simulate error:', err)
      setStatusMessage('Simulation request failed.')
    }
  }

  const totalAssets = bays.reduce((acc, b) => acc + b.current_count, 0)
  const totalAlarms = bays.reduce((acc, b) => acc + b.dwell_alarms_count, 0)

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-2xl font-bold tracking-tight">Asset Flow &amp; Inventory Dwell Intelligence</h2>
            <Badge variant="outline" className="bg-emerald-500/10 text-emerald-400 border-emerald-500/30 gap-1">
              <Radio className="size-3 animate-pulse" />
              Live ROI Sync
            </Badge>
            <DataFreshness updatedAt={baysUpdatedAt} intervalMs={3000} failed={isError} />
          </div>
          <p className="text-sm text-muted-foreground mt-1">
            Tracks objects inside Visual ROI Studio zones across live camera feeds with human occlusion freeze and dwell alarms.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selectedCameraId}
            onChange={(e) => setSelectedCameraId(e.target.value)}
            className="h-8 text-xs rounded-md border border-input bg-background px-2.5 font-mono"
          >
            <option value="all">All Cameras</option>
            {cameras.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name || c.id} ({c.id})
              </option>
            ))}
          </select>

          {canEdit && (
            <Button
              variant={showSimulator ? 'secondary' : 'outline'}
              size="sm"
              onClick={() => setShowSimulator(!showSimulator)}
              className="gap-1.5 text-xs"
            >
              <FlaskConical className="size-3.5" />
              <span>{showSimulator ? 'Hide Simulator' : 'Simulation Sandbox'}</span>
            </Button>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={() => void refetch()}
            className="gap-2"
          >
            <RotateCw className={`size-4 ${isFetching ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </Button>
        </div>
      </div>

      {statusMessage && (
        <div className="p-3 text-xs rounded-lg bg-muted/60 border border-border flex items-center justify-between">
          <span>{statusMessage}</span>
          <button onClick={() => setStatusMessage(null)} className="text-muted-foreground hover:text-foreground">✕</button>
        </div>
      )}

      {unavailable && (
        <FeedErrorNotice
          title="Asset bay data unavailable"
          description="The counts below are unknown, not zero. Retrying automatically."
          onRetry={() => void refetch()}
          retrying={isFetching}
        />
      )}
      {stale && (
        <FeedErrorNotice
          title="Showing last known asset data"
          description="The latest refresh failed, so these numbers may be out of date."
          onRetry={() => void refetch()}
          retrying={isFetching}
        />
      )}

      {/* KPI Cards */}
      <WidgetBoundary name="Asset summary tiles" render={() => (
      <>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Tracked Assets</div>
            <div className="text-3xl font-bold mt-1 text-foreground">{unavailable ? '—' : totalAssets}</div>
            <div className="text-[10px] text-muted-foreground mt-1">Anchored inside live ROI bays</div>
          </Card>

          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Monitored Bays</div>
            <div className="text-3xl font-bold mt-1 text-primary">{unavailable ? '—' : bays.length}</div>
            <div className="text-[10px] text-muted-foreground mt-1">Synced from Visual ROI Studio</div>
          </Card>

          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Dwell Alarms</div>
            <div
              className={`text-3xl font-bold mt-1 ${
                unavailable ? 'text-muted-foreground' : totalAlarms > 0 ? 'text-rose-400 animate-pulse' : 'text-emerald-400'
              }`}
            >
              {unavailable ? '—' : totalAlarms}
            </div>
            <div className="text-[10px] text-muted-foreground mt-1">
              {unavailable
                ? 'Unknown — data unavailable'
                : totalAlarms > 0
                  ? 'Exceeded allowed dwell'
                  : stale
                    ? 'None at last update'
                    : 'Corridors clear'}
            </div>
          </Card>

          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Occlusion Freeze</div>
            <div className="text-3xl font-bold mt-1 text-purple-400">Active</div>
            <div className="text-[10px] text-muted-foreground mt-1">Preserves anchors when blocked by people</div>
          </Card>
        </div>
      </>
      )} />

      {/* Empty State or Bay Occupancy Cards */}
      <WidgetBoundary name="Bay occupancy" render={() => (
      <>
        {unavailable ? null : !loading && bays.length === 0 ? (
          <Card className="border-dashed border-border bg-card/40 p-6 flex flex-col sm:flex-row items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <Compass className="size-6 text-primary shrink-0" />
              <div>
                <div className="text-sm font-semibold text-foreground">No Live Asset Bays Configured Yet</div>
                <div className="text-xs text-muted-foreground mt-0.5">
                  Draw a polygon zone on any active camera in <span className="text-amber-400 font-medium">Visual ROI Studio</span> to automatically start live object occupancy and dwell tracking.
                </div>
              </div>
            </div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                window.dispatchEvent(new CustomEvent('switch-dashboard-tab', { detail: 'roi-studio' }))
              }}
              className="gap-1.5 text-xs shrink-0"
            >
              <Compass className="size-3.5" />
              <span>Open Visual ROI Studio</span>
            </Button>
          </Card>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {bays.map((bay) => {
              const occPct = bay.occupancy_pct || 0
              const isNearFull = occPct >= 80

              return (
                <Card key={`${bay.camera_id || 'cam'}-${bay.zone_id}`} className="border-border bg-card/60 backdrop-blur-sm p-4 space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-sm text-foreground truncate">{bay.name}</span>
                        {bay.camera_id && (
                          <Badge variant="outline" className="text-[10px] font-mono py-0 h-4 shrink-0">
                            {bay.camera_id}
                          </Badge>
                        )}
                      </div>
                      <div className="text-[10px] text-muted-foreground font-mono">
                        {bay.zone_id} • {bay.zone_type}
                        {bay.max_dwell_seconds ? ` • Limit ${bay.max_dwell_seconds}s` : ''}
                      </div>
                    </div>
                    <Badge
                      variant="outline"
                      className={`text-xs shrink-0 ${
                        bay.dwell_alarms_count > 0
                          ? 'bg-rose-500/15 text-rose-400 border-rose-500/30'
                          : 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                      }`}
                    >
                      {bay.current_count} / {bay.max_capacity || '∞'} Items
                    </Badge>
                  </div>

                  {bay.max_capacity && (
                    <div className="space-y-1">
                      <div className="flex justify-between text-[10px] text-muted-foreground">
                        <span>Capacity: {occPct.toFixed(0)}%</span>
                        <span>{Math.max(0, bay.max_capacity - bay.current_count)} slots free</span>
                      </div>
                      <div className="w-full h-2 rounded-full bg-secondary/50 overflow-hidden">
                        <div
                          className={`h-full transition-all rounded-full ${
                            isNearFull ? 'bg-rose-500' : 'bg-primary'
                          }`}
                          style={{ width: `${Math.min(100, occPct)}%` }}
                        />
                      </div>
                    </div>
                  )}

                  <div className="flex items-center gap-2 flex-wrap pt-1">
                    {Object.entries(bay.class_breakdown).length === 0 ? (
                      <span className="text-[11px] text-muted-foreground">Waiting for tracked objects in ROI...</span>
                    ) : (
                      Object.entries(bay.class_breakdown).map(([cls, cnt]) => (
                        <Badge key={cls} variant="secondary" className="text-[11px] gap-1 font-mono">
                          <span>{CLASS_ICONS[cls] || '📦'}</span>
                          <span>{cls}: {cnt}</span>
                        </Badge>
                      ))
                    )}
                  </div>

                  <div className="text-[10px] text-muted-foreground pt-1 border-t border-border/40 flex justify-between">
                    <span>Entries: <span className="font-bold text-foreground">{bay.transit_flow.in}</span></span>
                    <span>Exits: <span className="font-bold text-foreground">{bay.transit_flow.out}</span></span>
                  </div>
                </Card>
              )
            })}
          </div>
        )}
      </>
      )} />

      {/* Collapsible Simulator Control Bar */}
      {showSimulator && (
        <Card className="border-border/80 bg-secondary/20 p-3.5 rounded-xl border-dashed">
          <div className="flex flex-col md:flex-row items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <FlaskConical className="size-4 text-purple-400" />
              <div className="text-xs font-semibold text-foreground">
                Asset &amp; Dwell Verification Sandbox:
              </div>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <Button
                size="sm"
                variant="outline"
                onClick={() => handleSimulate('add_drum')}
                className="h-8 text-xs border-amber-500/40 text-amber-400 hover:bg-amber-500/10"
              >
                <Plus className="size-3.5 mr-1" />
                Simulate Asset Entry
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => handleSimulate('human_occlude')}
                className="h-8 text-xs border-purple-500/40 text-purple-400 hover:bg-purple-500/10"
              >
                <UserX className="size-3.5 mr-1" />
                Toggle Worker Occlusion Freeze
              </Button>
              <Button
                size="sm"
                variant="destructive"
                onClick={() => handleSimulate('dwell_alarm')}
                className="h-8 text-xs"
              >
                <AlertTriangle className="size-3.5 mr-1" />
                Trigger Dwell Violation Alarm
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* Active Assets Table */}
      <WidgetBoundary name="Active assets table" render={() => (
      <>
        <Card className="border-border bg-card/60 backdrop-blur-sm overflow-hidden">
          <CardHeader className="py-3 px-4 border-b border-border/60">
            <CardTitle className="text-xs font-semibold flex items-center gap-2">
              <Package className="size-4 text-primary" />
              <span>Active Anchored Assets &amp; Dwell Timers</span>
            </CardTitle>
          </CardHeader>
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead className="bg-secondary/40 text-muted-foreground uppercase font-semibold border-b border-border/60">
                <tr>
                  <th className="p-3">Asset ID</th>
                  <th className="p-3">Camera</th>
                  <th className="p-3">Class</th>
                  <th className="p-3">Bay Zone</th>
                  <th className="p-3">Dwell Duration</th>
                  <th className="p-3">Human Occlusion State</th>
                  <th className="p-3">Dwell Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {loading ? (
                  <tr>
                    <td colSpan={7} className="text-center py-8 text-muted-foreground">Loading assets...</td>
                  </tr>
                ) : unavailable ? (
                  <tr>
                    <td colSpan={7} className="text-center py-8 text-muted-foreground">Asset data unavailable.</td>
                  </tr>
                ) : bays.flatMap((b) => b.active_assets).length === 0 ? (
                  <tr>
                    <td colSpan={7} className="text-center py-8 text-muted-foreground">No assets currently anchored in bays.</td>
                  </tr>
                ) : (
                  bays.flatMap((bay) =>
                    bay.active_assets.map((asset) => (
                      <tr key={`${bay.camera_id || 'cam'}-${bay.zone_id}-${asset.asset_id}`} className="hover:bg-secondary/20 transition-colors">
                        <td className="p-3 font-mono font-medium text-foreground">
                          {asset.asset_id}
                        </td>
                        <td className="p-3 font-mono text-muted-foreground">
                          {bay.camera_id || '—'}
                        </td>
                        <td className="p-3">
                          <span className="mr-1.5">{CLASS_ICONS[asset.asset_class] || '📦'}</span>
                          <span className="capitalize">{asset.asset_class.replace('_', ' ')}</span>
                        </td>
                        <td className="p-3 text-muted-foreground">{bay.name}</td>
                        <td className="p-3 font-mono font-medium">
                          <Clock className="size-3 inline mr-1 text-muted-foreground" />
                          {asset.dwell_seconds.toFixed(1)}s
                        </td>
                        <td className="p-3">
                          {asset.is_occluded ? (
                            <Badge variant="outline" className="text-[10px] py-0 h-4 border-purple-500/40 text-purple-400 bg-purple-500/15">
                              Occluded (Frozen)
                            </Badge>
                          ) : (
                            <Badge variant="outline" className="text-[10px] py-0 h-4 border-slate-600 text-muted-foreground">
                              Clear View
                            </Badge>
                          )}
                        </td>
                        <td className="p-3">
                          {asset.is_alarm ? (
                            <Badge variant="destructive" className="text-[10px] py-0 h-4 animate-pulse">
                              DWELL VIOLATION
                            </Badge>
                          ) : (
                            <Badge variant="outline" className="text-[10px] py-0 h-4 border-emerald-500/30 text-emerald-400 bg-emerald-500/10">
                              Normal
                            </Badge>
                          )}
                        </td>
                      </tr>
                    ))
                  )
                )}
              </tbody>
            </table>
          </div>
        </Card>
      </>
      )} />
    </div>
  )
}
