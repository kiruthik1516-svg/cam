'use client'

import React, { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Card, CardHeader, CardTitle, CardContent, CardDescription } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import {
  ShieldAlert,
  ShieldCheck,
  Bug,
  AlertTriangle,
  RotateCw,
  Clock,
  Eye,
  Maximize2,
  CheckCircle2,
  Radio,
  FileCheck,
  Flame,
  Zap,
  FlaskConical
} from 'lucide-react'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription
} from '@/components/ui/dialog'
import { authFetch, mediaUrl } from '@/lib/api/config'
import { fetchCameras } from '@/lib/api/cameras'
import { sentinelJson } from '@/lib/api/sentinel'
import { queryKeys } from '@/lib/query-keys'
import { useCurrentUser } from '@/lib/auth-context'
import { FeedErrorNotice } from '../shared'
import { DataFreshness } from '../data-freshness'
import type { Camera } from '@/lib/types'
import { WidgetBoundary } from '@/components/ui/widget-boundary'

interface MonitoredZone {
  zone_id: string
  name: string
  zone_type: string
  severity: string
  target_species: string[]
  schedule: string | [string, string]
}

interface HazardIncident {
  incident_id: string
  type: string
  severity: string
  species: string
  confidence: number
  zone_id: string
  zone_name: string
  zone_type: string
  native_crop_file: string
  file_path: string
  file_size_bytes: number
  sha256_hash: string
  patch_dimensions: string
  timestamp: string
  timestamp_epoch: number
}

interface HazardSummary {
  camera_id: string
  kpis: {
    active_alerts_count: number
    monitored_zones_count: number
    sanitary_compliance_pct: number
    sightings_30d_count: number
    active_schedule_count: number
    last_incident_species: string
    last_incident_time: string | null
  }
  monitored_zones: MonitoredZone[]
  recent_incidents: HazardIncident[]
}

const SPECIES_ICONS: Record<string, string> = {
  rodent: '🐀',
  snake: '🐍',
  bird: '🦅',
  stray_animal: '🐕',
  pest: '🪲',
  unauthorized_person: '👤'
}

export function HazardShieldTab() {
  const { canEdit } = useCurrentUser()
  const queryClient = useQueryClient()
  const [selectedCameraId, setSelectedCameraId] = useState<string>('lab')
  const [simulating, setSimulating] = useState(false)
  const [showSimulator, setShowSimulator] = useState(false)
  const [statusMessage, setStatusMessage] = useState<string | null>(null)
  const [selectedIncident, setSelectedIncident] = useState<HazardIncident | null>(null)

  const { data: cameras = [] } = useQuery<Camera[]>({
    queryKey: queryKeys.cameras(),
    queryFn: () => fetchCameras(),
  })

  // Once, when cameras first arrive: prefer an online camera if the default 'lab' isn't one.
  const autoPickedCamera = useRef(false)
  useEffect(() => {
    if (autoPickedCamera.current || cameras.length === 0) return
    autoPickedCamera.current = true
    if (!cameras.some((c) => c.id === 'lab' && c.status === 'online')) {
      const online = cameras.find((c) => c.status === 'online')
      if (online) setSelectedCameraId(online.id)
    }
  }, [cameras])

  // No push channel for the summary, so it keeps a fixed poll (hazard alarms also invalidate
  // the 'sentinel' prefix through RealtimeProvider for instant updates).
  const {
    data: summary,
    isLoading: loading,
    isError,
    isFetching,
    refetch,
    dataUpdatedAt: summaryUpdatedAt,
  } = useQuery<HazardSummary>({
    queryKey: queryKeys.sentinel.hazardSummary(selectedCameraId),
    queryFn: () =>
      sentinelJson<HazardSummary>(`/api/sentinel/hazards/summary?camera_id=${encodeURIComponent(selectedCameraId)}`),
    refetchInterval: 5000,
  })
  /** Failed with nothing to show: status is UNKNOWN, never "100% nominal". */
  const unavailable = isError && !summary
  const stale = isError && !!summary

  const handleSimulate = async (zone_id: string, species: string) => {
    try {
      setSimulating(true)
      setStatusMessage(null)
      const res = await authFetch(`/api/sentinel/hazards/simulate?camera_id=${encodeURIComponent(selectedCameraId)}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          zone_id,
          species,
          confidence: 0.95,
          consecutive_count: 2,
          force_after_hours: true
        })
      })

      if (res.ok) {
        const result = await res.json()
        setStatusMessage(`Simulated confirmed ${species.toUpperCase()} alarm in ${result.alarm?.zone_name || zone_id}`)
        void queryClient.invalidateQueries({ queryKey: queryKeys.sentinel.all })
      } else {
        setStatusMessage('Simulation rejected by temporal confirmation gate or schedule.')
      }
    } catch (err) {
      console.error('Simulation error:', err)
      setStatusMessage('Simulation request failed.')
    } finally {
      setSimulating(false)
    }
  }

  return (
    <div className="space-y-6">
      {/* Tab Header */}
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold tracking-tight flex items-center gap-2">
            <ShieldAlert className="h-6 w-6 text-amber-500" />
            Environmental, Small Pest &amp; Perimeter Hazard Shield
          </h2>
          <p className="text-sm text-muted-foreground">
            Native-resolution zone patch cropper (3K/2K), temporal confirmation gates, and after-hours schedule surveillance.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <DataFreshness updatedAt={summaryUpdatedAt} intervalMs={5000} failed={isError} />
          <select
            value={selectedCameraId}
            onChange={(e) => setSelectedCameraId(e.target.value)}
            className="h-8 text-xs rounded-md border border-input bg-background px-2.5 font-mono"
          >
            {cameras.length === 0 ? (
              <option value="lab">lab</option>
            ) : (
              cameras.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name || c.id} ({c.id})
                </option>
              ))
            )}
          </select>

          {canEdit && (
            <Button
              variant={showSimulator ? "secondary" : "outline"}
              size="sm"
              onClick={() => setShowSimulator(!showSimulator)}
              className="gap-1.5 text-xs"
            >
              <FlaskConical className="h-4 w-4" />
              <span>{showSimulator ? 'Hide Simulator' : 'Simulation Sandbox'}</span>
            </Button>
          )}

          <Button
            variant="outline"
            size="sm"
            onClick={() => void refetch()}
            disabled={isFetching}
            className="gap-2"
          >
            <RotateCw className={`h-4 w-4 ${isFetching ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        </div>
      </div>

      {statusMessage && (
        <div className="p-3 bg-amber-500/10 border border-amber-500/30 rounded-lg text-amber-400 text-sm flex items-center gap-2">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          <span>{statusMessage}</span>
        </div>
      )}

      {unavailable && (
        <FeedErrorNotice
          title="Hazard data unavailable"
          description="Compliance, alerts and sightings below are unknown, not clear. Retrying automatically."
          onRetry={() => void refetch()}
          retrying={isFetching}
        />
      )}
      {stale && (
        <FeedErrorNotice
          title="Showing last known hazard data"
          description="The latest refresh failed, so new sightings may be missing."
          onRetry={() => void refetch()}
          retrying={isFetching}
        />
      )}

      {/* KPI Stats Overview */}
      <WidgetBoundary name="Hazard summary tiles" render={() => (
      <>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <Card className="border-border/40 bg-card/60 backdrop-blur">
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm font-medium">Sanitary Compliance</CardTitle>
              <ShieldCheck className="h-4 w-4 text-emerald-500" />
            </CardHeader>
            <CardContent>
              {/* No invented numbers: with no data this is unknown, not 100%. */}
              <div className={`text-2xl font-bold ${summary ? 'text-emerald-500' : 'text-muted-foreground'}`}>
                {summary?.kpis?.sanitary_compliance_pct !== undefined && summary?.kpis?.sanitary_compliance_pct !== null
                  ? `${Number(summary.kpis.sanitary_compliance_pct).toFixed(1)}%`
                  : '—'}
              </div>
              <p className="text-xs text-muted-foreground mt-1">
                {!summary
                  ? loading
                    ? 'Loading…'
                    : 'Unknown — data unavailable'
                  : summary.kpis?.active_alerts_count
                    ? 'Action required on active sightings'
                    : 'Zero active infestation incidents'}
              </p>
            </CardContent>
          </Card>

          <Card className="border-border/40 bg-card/60 backdrop-blur">
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm font-medium">Monitored Zones</CardTitle>
              <Radio className="h-4 w-4 text-blue-500" />
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold">
                {summary?.monitored_zones ? summary.monitored_zones.length : (summary?.kpis?.monitored_zones_count ?? '—')}
              </div>
              <p className="text-xs text-muted-foreground mt-1">
                High-res native cropper active
              </p>
            </CardContent>
          </Card>

          <Card className="border-border/40 bg-card/60 backdrop-blur">
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm font-medium">Active Alerts</CardTitle>
              <AlertTriangle className={`h-4 w-4 ${summary?.kpis.active_alerts_count ? 'text-rose-500 animate-pulse' : 'text-muted-foreground'}`} />
            </CardHeader>
            <CardContent>
              <div className={`text-2xl font-bold ${summary?.kpis.active_alerts_count ? 'text-rose-500' : ''}`}>
                {summary ? (summary.kpis.active_alerts_count ?? 0) : '—'}
              </div>
              <p className="text-xs text-muted-foreground mt-1">
                {!summary
                  ? loading
                    ? 'Loading…'
                    : 'Unknown — data unavailable'
                  : summary.kpis.active_alerts_count
                    ? 'Requires immediate action'
                    : stale
                      ? 'None at last update'
                      : 'Perimeter nominal'}
              </p>
            </CardContent>
          </Card>

          <Card className="border-border/40 bg-card/60 backdrop-blur">
            <CardHeader className="flex flex-row items-center justify-between pb-2">
              <CardTitle className="text-sm font-medium">30-Day Sightings</CardTitle>
              <Bug className="h-4 w-4 text-amber-500" />
            </CardHeader>
            <CardContent>
              <div className="text-2xl font-bold">
                {summary ? (summary.kpis?.sightings_30d_count ?? 0) : '—'}
              </div>
              <p className="text-xs text-muted-foreground mt-1">
                Confirmed via temporal gate
              </p>
            </CardContent>
          </Card>
        </div>
      </>
      )} />

      {/* Collapsible Simulator Quick Action Toolbar */}
      {showSimulator && (
        <Card className="border-amber-500/30 bg-amber-500/5 rounded-xl border-dashed">
          <CardHeader className="pb-3">
            <CardTitle className="text-sm font-semibold flex items-center gap-2">
              <Zap className="h-4 w-4 text-amber-500" />
              Module D Hardware / Edge Simulator
            </CardTitle>
            <CardDescription className="text-xs">
              Test the Native High-Res Cropper and Temporal Confirmation Gate against simulated targets.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              className="gap-2 bg-background/50 hover:bg-background border-amber-500/30"
              disabled={simulating}
              onClick={() => handleSimulate('TRENCH_EAST', 'rodent')}
            >
              <span>🐀</span>
              Simulate Cable Trench Rodent (3K Crop)
            </Button>

            <Button
              size="sm"
              variant="outline"
              className="gap-2 bg-background/50 hover:bg-background border-amber-500/30"
              disabled={simulating}
              onClick={() => handleSimulate('CLEAN_ROOM_BAY', 'bird')}
            >
              <span>🦅</span>
              Simulate Clean Room Bird Breach
            </Button>

            <Button
              size="sm"
              variant="outline"
              className="gap-2 bg-background/50 hover:bg-background border-amber-500/30"
              disabled={simulating}
              onClick={() => handleSimulate('PERIMETER_WALL_NORTH', 'stray_animal')}
            >
              <span>🐕</span>
              Simulate Night Perimeter Intrusion
            </Button>
          </CardContent>
        </Card>
      )}

      {/* Monitored Zones Grid */}
      <WidgetBoundary name="Shield zones" render={() => (
      <>
        <div>
          <h3 className="text-lg font-semibold mb-3 flex items-center gap-2">
            <Radio className="h-5 w-5 text-blue-500" />
            Active Shield Zones & Schedules
          </h3>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {summary?.monitored_zones.map((zone) => (
              <Card key={zone.zone_id} className="border-border/40 bg-card/40">
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between">
                    <Badge variant={zone.severity === 'CRITICAL' ? 'destructive' : 'secondary'} className="text-[10px]">
                      {zone.severity}
                    </Badge>
                    <span className="text-xs text-muted-foreground font-mono">{zone.zone_id}</span>
                  </div>
                  <CardTitle className="text-base mt-2">{zone.name}</CardTitle>
                  <CardDescription className="text-xs font-mono">
                    Type: {zone.zone_type}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-2 text-xs">
                  <div className="flex items-center justify-between py-1 border-t border-border/20">
                    <span className="text-muted-foreground flex items-center gap-1">
                      <Clock className="h-3 w-3" /> Schedule:
                    </span>
                    <span className="font-semibold text-foreground">
                      {Array.isArray(zone.schedule) ? `${zone.schedule[0]} - ${zone.schedule[1]}` : zone.schedule}
                    </span>
                  </div>
                  <div className="flex items-center justify-between py-1 border-t border-border/20">
                    <span className="text-muted-foreground flex items-center gap-1">
                      <Bug className="h-3 w-3" /> Target Species:
                    </span>
                    <div className="flex gap-1">
                      {zone.target_species.map((sp) => (
                        <span key={sp} title={sp} className="cursor-default">
                          {SPECIES_ICONS[sp] || '⚠️'}
                        </span>
                      ))}
                    </div>
                  </div>
                  <div className="flex items-center justify-between py-1 border-t border-border/20">
                    <span className="text-muted-foreground">Cropper Engine:</span>
                    <Badge variant="outline" className="text-[10px] text-emerald-400 border-emerald-500/30">
                      Native 3K BBox Crop
                    </Badge>
                  </div>
                </CardContent>
              </Card>
            ))}
          </div>
        </div>
      </>
      )} />

      {/* Forensic Incidents Feed */}
      <WidgetBoundary name="Forensic incident feed" render={() => (
      <>
        <div>
          <h3 className="text-lg font-semibold mb-3 flex items-center gap-2">
            <Eye className="h-5 w-5 text-amber-500" />
            Confirmed Forensic Sightings & Cryptographic Proof
          </h3>

          {summary?.recent_incidents && summary.recent_incidents.length > 0 ? (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
              {summary.recent_incidents.slice(-6).reverse().map((inc) => (
                <Card
                  key={inc.incident_id}
                  className="overflow-hidden border-border/40 hover:border-amber-500/40 transition-colors cursor-pointer"
                  onClick={() => setSelectedIncident(inc)}
                >
                  <div className="relative aspect-video bg-muted overflow-hidden">
                    <img
                      src={mediaUrl(`/api/sentinel/hazards/evidence/${encodeURIComponent(inc.native_crop_file)}`)}
                      alt={inc.species}
                      className="w-full h-full object-cover object-center group-hover:scale-105 transition-transform duration-300"
                      onError={(e) => {
                        // Fallback placeholder
                        (e.target as HTMLImageElement).src = 'data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200" viewBox="0 0 300 200"><rect fill="%23222" width="300" height="200"/><text fill="%23888" x="50%" y="50%" text-anchor="middle" dominant-baseline="middle" font-family="sans-serif">Native Crop Preview</text></svg>'
                      }}
                    />
                    <div className="absolute top-2 left-2 flex gap-1">
                      <Badge variant="destructive" className="text-[10px] uppercase font-bold">
                        {inc.species}
                      </Badge>
                      <Badge variant="secondary" className="text-[10px] bg-black/60 backdrop-blur">
                        {(inc.confidence * 100).toFixed(0)}% Conf
                      </Badge>
                    </div>
                    <div className="absolute bottom-2 right-2">
                      <Badge variant="outline" className="text-[10px] bg-black/70 border-white/20 text-white font-mono">
                        {inc.patch_dimensions}
                      </Badge>
                    </div>
                  </div>

                  <CardContent className="p-3 space-y-2 text-xs">
                    <div className="flex items-center justify-between font-semibold">
                      <span className="truncate">{inc.zone_name}</span>
                      <span className="text-muted-foreground font-mono text-[10px]">
                        {new Date(inc.timestamp).toLocaleTimeString()}
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-muted-foreground">
                      <span className="flex items-center gap-1 font-mono text-[10px]">
                        <FileCheck className="h-3 w-3 text-emerald-400" />
                        SHA: {inc.sha256_hash.substring(0, 10)}...
                      </span>
                      <Button variant="ghost" size="sm" className="h-6 px-2 text-xs gap-1">
                        <Maximize2 className="h-3 w-3" /> Inspect
                      </Button>
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          ) : !summary ? (
            <Card className="p-8 text-center text-muted-foreground">
              <p>{loading ? 'Loading incidents…' : 'Incident feed unavailable — cannot confirm the facility is clear.'}</p>
            </Card>
          ) : (
            <Card className="p-8 text-center text-muted-foreground">
              <CheckCircle2 className="h-8 w-8 mx-auto mb-2 text-emerald-500" />
              <p>
                No pest or perimeter incidents recorded{stale ? ' as of the last update' : ''}. Facility operates at 100% nominal sanitary status.
              </p>
            </Card>
          )}
        </div>
      </>
      )} />

      {/* Forensic Inspection Modal Dialog */}
      {selectedIncident && (
        <Dialog open={!!selectedIncident} onOpenChange={() => setSelectedIncident(null)}>
          <DialogContent className="max-w-3xl">
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2 text-lg">
                <ShieldAlert className="h-5 w-5 text-amber-500" />
                Forensic Incident Evidence: {selectedIncident.incident_id}
              </DialogTitle>
              <DialogDescription>
                Cryptographically certified unscaled high-resolution patch captured from native CCTV stream.
              </DialogDescription>
            </DialogHeader>

            <div className="space-y-4">
              <div className="rounded-lg overflow-hidden border border-border/60 bg-black flex items-center justify-center max-h-[500px]">
                <img
                  src={mediaUrl(`/api/sentinel/hazards/evidence/${encodeURIComponent(selectedIncident.native_crop_file)}`)}
                  alt="Forensic Native Crop"
                  className="max-h-[500px] w-auto object-contain"
                />
              </div>

              <div className="grid grid-cols-2 md:grid-cols-3 gap-3 p-3 bg-muted/40 rounded-lg text-xs">
                <div>
                  <span className="text-muted-foreground block">Target Species:</span>
                  <span className="font-semibold uppercase flex items-center gap-1">
                    {SPECIES_ICONS[selectedIncident.species] || '⚠️'} {selectedIncident.species}
                  </span>
                </div>
                <div>
                  <span className="text-muted-foreground block">Detection Confidence:</span>
                  <span className="font-semibold font-mono">
                    {(selectedIncident.confidence * 100).toFixed(1)}%
                  </span>
                </div>
                <div>
                  <span className="text-muted-foreground block">Zone:</span>
                  <span className="font-semibold truncate block">
                    {selectedIncident.zone_name}
                  </span>
                </div>
                <div>
                  <span className="text-muted-foreground block">Unscaled Dimensions:</span>
                  <span className="font-semibold font-mono">
                    {selectedIncident.patch_dimensions}
                  </span>
                </div>
                <div>
                  <span className="text-muted-foreground block">Capture Timestamp:</span>
                  <span className="font-semibold font-mono">
                    {new Date(selectedIncident.timestamp).toLocaleString()}
                  </span>
                </div>
                <div>
                  <span className="text-muted-foreground block">Temporal Gate:</span>
                  <Badge variant="outline" className="text-[10px] text-emerald-400 border-emerald-500/30">
                    Confirmed (2+ frames)
                  </Badge>
                </div>
              </div>

              <div>
                <span className="text-xs text-muted-foreground block mb-1">SHA-256 Cryptographic Hash:</span>
                <div className="p-2 bg-background font-mono text-[11px] select-all rounded border border-border break-all">
                  {selectedIncident.sha256_hash}
                </div>
              </div>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  )
}
