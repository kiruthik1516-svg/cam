'use client'

import React, { useState, useEffect, useRef, useCallback } from 'react'
import { authFetch, mediaUrl } from '@/lib/api/config'
import { fetchCameras } from '@/lib/api/cameras'
import type { Camera } from '@/lib/types'
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Compass,
  RotateCw,
  Plus,
  Trash2,
  Activity,
  Eye,
  EyeOff,
  CameraOff,
} from 'lucide-react'
import { WidgetBoundary } from '@/components/ui/widget-boundary'

interface ZonePolicy {
  id: string
  camera_id: string
  zone_id: string
  name: string
  zone_type: string
  severity: string
  normalized_polygon: [number, number][]
  reach_mode: string
  reach_factor: number
  min_reach_norm: number
  config_version: number
  is_active: boolean
}

const ZONE_PALETTE = [
  { stroke: '#10b981', fill: 'rgba(16, 185, 129, 0.22)', badge: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30' },
  { stroke: '#f43f5e', fill: 'rgba(244, 63, 94, 0.22)', badge: 'bg-rose-500/10 text-rose-400 border-rose-500/30' },
  { stroke: '#f59e0b', fill: 'rgba(245, 158, 11, 0.22)', badge: 'bg-amber-500/10 text-amber-400 border-amber-500/30' },
  { stroke: '#3b82f6', fill: 'rgba(59, 130, 246, 0.22)', badge: 'bg-blue-500/10 text-blue-400 border-blue-500/30' },
]

function getZoneStyling(index: number) {
  return ZONE_PALETTE[index % ZONE_PALETTE.length]
}

export function RoiStudioTab() {
  const [cameras, setCameras] = useState<Camera[]>([])
  const [camerasLoaded, setCamerasLoaded] = useState(false)
  const [cameraId, setCameraId] = useState('')
  const [zones, setZones] = useState<ZonePolicy[]>([])
  const [loadingZones, setLoadingZones] = useState(false)
  const [selectedZone, setSelectedZone] = useState<ZonePolicy | null>(null)
  const [isDrawing, setIsDrawing] = useState(false)
  const [newPoints, setNewPoints] = useState<[number, number][]>([])
  const [newZoneId, setNewZoneId] = useState('')
  const [newZoneName, setNewZoneName] = useState('')
  const [newZoneType, setNewZoneType] = useState('INVENTORY_SHELF')
  const [newZoneSeverity, setNewZoneSeverity] = useState('CRITICAL')
  const [newMaxCapacity, setNewMaxCapacity] = useState('15')
  const [newMaxDwell, setNewMaxDwell] = useState('300')
  const [newTargetClasses, setNewTargetClasses] = useState('laptop, backpack, suitcase, bottle, chair, car, truck, motorcycle')
  const [statusMessage, setStatusMessage] = useState<string | null>(null)
  const [showBackgroundFrame, setShowBackgroundFrame] = useState(true)
  const [snapshotNonce, setSnapshotNonce] = useState(() => Date.now())
  const [frameDims, setFrameDims] = useState<{ width: number; height: number } | null>(null)
  const [frameError, setFrameError] = useState(false)
  const [frameLoading, setFrameLoading] = useState(false)

  const canvasRef = useRef<HTMLDivElement>(null)

  // Load real configured cameras on mount and select an active camera automatically
  useEffect(() => {
    let cancelled = false
    fetchCameras()
      .then((cams) => {
        if (cancelled) return
        setCameras(cams)
        if (cams.length > 0) {
          const preferred = cams.find((c) => c.status === 'online') || cams[0]
          setCameraId((prev) => (prev && cams.some((c) => c.id === prev) ? prev : preferred.id))
        }
      })
      .catch((err) => {
        console.error('Failed to load cameras for ROI Studio:', err)
      })
      .finally(() => {
        if (!cancelled) setCamerasLoaded(true)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const fetchZones = useCallback(async (targetCameraId: string) => {
    if (!targetCameraId) {
      setZones([])
      return
    }
    try {
      setLoadingZones(true)
      const res = await authFetch(`/api/sentinel/zones/${encodeURIComponent(targetCameraId)}`)
      if (res.ok) {
        const data: ZonePolicy[] = await res.json()
        setZones(data)
        setSelectedZone(data.length > 0 ? data[0] : null)
      }
    } catch (err) {
      console.error('Error fetching zones:', err)
    } finally {
      setLoadingZones(false)
    }
  }, [])

  useEffect(() => {
    setSelectedZone(null)
    setIsDrawing(false)
    setNewPoints([])
    setFrameDims(null)
    setFrameError(false)
    if (cameraId) {
      setFrameLoading(showBackgroundFrame)
      setSnapshotNonce(Date.now())
      fetchZones(cameraId)
    } else {
      setZones([])
      setFrameLoading(false)
    }
  }, [cameraId, fetchZones])

  const refreshSnapshot = () => {
    if (!cameraId) return
    setFrameError(false)
    setFrameLoading(true)
    setSnapshotNonce(Date.now())
  }

  // Handle clicking on canvas to add polygon vertices in normalized UV [0.0, 1.0]
  const handleCanvasClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isDrawing || !canvasRef.current) return

    const rect = canvasRef.current.getBoundingClientRect()
    const x = (e.clientX - rect.left) / rect.width
    const y = (e.clientY - rect.top) / rect.height

    const clampedX = Math.max(0, Math.min(1, Math.round(x * 1000) / 1000))
    const clampedY = Math.max(0, Math.min(1, Math.round(y * 1000) / 1000))

    setNewPoints((prev) => [...prev, [clampedX, clampedY]])
  }

  const handleSaveNewZone = async () => {
    if (!cameraId) return
    if (newPoints.length < 3 || !newZoneId.trim() || !newZoneName.trim()) {
      setStatusMessage('Please enter Zone ID, Name, and at least 3 vertices.')
      return
    }

    try {
      const parsedCap = parseInt(newMaxCapacity, 10)
      const parsedDwell = parseFloat(newMaxDwell)
      const parsedClasses = newTargetClasses
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)

      const payload = {
        zone_id: newZoneId.trim().toUpperCase(),
        name: newZoneName.trim(),
        zone_type: newZoneType,
        severity: newZoneSeverity,
        normalized_polygon: newPoints,
        reach_mode: 'ANATOMICAL_TORSO',
        reach_factor: 0.05,
        min_reach_norm: 0.008,
        max_capacity: Number.isFinite(parsedCap) && parsedCap > 0 ? parsedCap : 15,
        max_dwell_seconds: Number.isFinite(parsedDwell) && parsedDwell >= 5 ? parsedDwell : 300,
        target_classes: parsedClasses.length > 0 ? parsedClasses : undefined,
        is_active: true,
      }

      const res = await authFetch(`/api/sentinel/zones/${encodeURIComponent(cameraId)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })

      if (res.ok) {
        setStatusMessage(`Zone ${payload.zone_id} saved for ${cameraId}.`)
        setIsDrawing(false)
        setNewPoints([])
        setNewZoneId('')
        setNewZoneName('')
        fetchZones(cameraId)
      } else {
        setStatusMessage('Failed to save zone.')
      }
    } catch (err) {
      console.error('Save zone error:', err)
      setStatusMessage('Network error saving zone.')
    }
  }

  const handleDeleteZone = async (zone: ZonePolicy, e: React.MouseEvent) => {
    e.stopPropagation()
    if (!cameraId) return
    try {
      const res = await authFetch(
        `/api/sentinel/zones/${encodeURIComponent(cameraId)}/${encodeURIComponent(zone.zone_id)}`,
        { method: 'DELETE' },
      )
      if (res.ok) {
        setStatusMessage(`Zone ${zone.zone_id} deactivated.`)
        fetchZones(cameraId)
      } else {
        setStatusMessage(`Failed to delete zone ${zone.zone_id}.`)
      }
    } catch (err) {
      console.error('Delete zone error:', err)
      setStatusMessage('Network error removing zone.')
    }
  }

  const selectedCamera = cameras.find((c) => c.id === cameraId)
  const snapshotUrl = cameraId
    ? mediaUrl(`/api/cameras/${encodeURIComponent(cameraId)}/stream/snapshot?_t=${snapshotNonce}`)
    : ''

  return (
    <div className="space-y-6">
      {/* Top Header */}
      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-2xl font-bold tracking-tight">Interactive Visual ROI Studio</h2>
            <Badge variant="outline" className="bg-primary/10 text-primary border-primary/20">
              UV Zone Editor
            </Badge>
          </div>
          <p className="text-sm text-muted-foreground mt-1">
            Draw resolution-independent UV zones directly over any connected camera snapshot for AI rule targeting.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-1.5 text-xs bg-muted/60 px-2.5 py-1 rounded-md border border-border">
            <span className="text-muted-foreground font-mono text-[11px]">Target Camera:</span>
            <select
              value={cameraId}
              onChange={(e) => setCameraId(e.target.value)}
              disabled={!camerasLoaded || cameras.length === 0}
              className="bg-transparent font-semibold text-xs text-foreground focus:outline-none cursor-pointer"
            >
              {cameras.length === 0 ? (
                <option value="" className="bg-popover text-popover-foreground">
                  {camerasLoaded ? 'No cameras registered' : 'Loading cameras...'}
                </option>
              ) : (
                cameras.map((c) => (
                  <option key={c.id} value={c.id} className="bg-popover text-popover-foreground">
                    {c.name} ({c.id}) {c.status === 'online' ? '●' : ''}
                  </option>
                ))
              )}
            </select>
          </div>

          <Button
            variant="outline"
            size="sm"
            onClick={refreshSnapshot}
            disabled={!cameraId || frameLoading}
            className="gap-2"
          >
            <RotateCw className={`size-4 ${frameLoading ? 'animate-spin' : ''}`} />
            <span>Refresh Snapshot</span>
          </Button>

          {!isDrawing ? (
            <Button
              size="sm"
              disabled={!cameraId}
              onClick={() => { setIsDrawing(true); setNewPoints([]) }}
              className="gap-2 bg-gradient-to-r from-amber-500 to-amber-600 text-black font-semibold hover:from-amber-400 hover:to-amber-500"
            >
              <Plus className="size-4" />
              <span>Draw New Zone</span>
            </Button>
          ) : (
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="destructive"
                onClick={() => { setIsDrawing(false); setNewPoints([]) }}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                onClick={handleSaveNewZone}
                className="bg-emerald-600 text-white hover:bg-emerald-500"
              >
                Save Zone ({newPoints.length} pts)
              </Button>
            </div>
          )}
        </div>
      </div>

      {statusMessage && (
        <div className="p-3 text-xs rounded-lg bg-muted/60 border border-border flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Activity className="size-4 text-primary" />
            <span>{statusMessage}</span>
          </div>
          <button onClick={() => setStatusMessage(null)} className="text-muted-foreground hover:text-foreground">✕</button>
        </div>
      )}

      {/* Main Studio Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Interactive Canvas (8 Cols) */}
        <div className="lg:col-span-8 space-y-3">
          <WidgetBoundary name="ROI canvas" render={() => (
          <>
            <Card className="border-border bg-card/60 backdrop-blur-sm overflow-hidden">
              <CardHeader className="py-3 px-4 border-b border-border/50 flex flex-row items-center justify-between">
                <div className="flex items-center gap-2">
                  <Compass className="size-4 text-primary" />
                  <span className="font-semibold text-sm">
                    Camera Feed &amp; ROI Mesh {selectedCamera ? `(${selectedCamera.name} · ${selectedCamera.id})` : ''}
                  </span>
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      const next = !showBackgroundFrame
                      setShowBackgroundFrame(next)
                      if (next && cameraId) {
                        setFrameError(false)
                        setFrameLoading(true)
                        setSnapshotNonce(Date.now())
                      }
                    }}
                    className="h-7 px-2.5 text-xs gap-1.5 font-mono border-border/70"
                    title="Toggle camera reference frame backdrop"
                  >
                    {showBackgroundFrame ? <Eye className="size-3.5 text-primary" /> : <EyeOff className="size-3.5 text-muted-foreground" />}
                    <span>{showBackgroundFrame ? 'Camera Frame ON' : 'Camera Frame OFF'}</span>
                  </Button>
                  <Badge variant="outline" className="text-[11px] bg-secondary/50">
                    UV [0.0, 1.0]
                  </Badge>
                  {selectedCamera && (
                    <Badge
                      variant="outline"
                      className={`text-[11px] ${
                        selectedCamera.status === 'online'
                          ? 'text-emerald-400 border-emerald-500/30'
                          : 'text-muted-foreground border-border'
                      }`}
                    >
                      {selectedCamera.status === 'online' ? 'Stream Online' : 'Snapshot Standby'}
                    </Badge>
                  )}
                </div>
              </CardHeader>
              <CardContent className="p-0 relative">
                <div
                  ref={canvasRef}
                  onClick={handleCanvasClick}
                  className={`relative w-full bg-slate-950 flex items-center justify-center select-none overflow-hidden ${
                    isDrawing ? 'cursor-crosshair' : 'cursor-default'
                  }`}
                  style={{
                    aspectRatio: frameDims ? `${frameDims.width} / ${frameDims.height}` : '16 / 9',
                    backgroundImage: `radial-gradient(circle at 1px 1px, rgba(255,255,255,0.08) 1px, transparent 0)`,
                    backgroundSize: '24px 24px',
                  }}
                >
                  {/* Live Camera Reference Snapshot */}
                  {showBackgroundFrame && cameraId && !frameError && (
                    <img
                      key={`${cameraId}-${snapshotNonce}`}
                      src={snapshotUrl}
                      alt={`${selectedCamera?.name || cameraId} snapshot`}
                      className="absolute inset-0 w-full h-full object-fill opacity-80 pointer-events-none"
                      onLoad={(e) => {
                        const img = e.currentTarget
                        setFrameError(false)
                        setFrameLoading(false)
                        if (img.naturalWidth > 0 && img.naturalHeight > 0) {
                          setFrameDims({ width: img.naturalWidth, height: img.naturalHeight })
                        }
                      }}
                      onError={() => {
                        setFrameLoading(false)
                        setFrameError(true)
                      }}
                    />
                  )}

                  {showBackgroundFrame && cameraId && frameLoading && !frameDims && !frameError && (
                    <div className="z-10 text-xs font-mono text-muted-foreground bg-black/70 px-3 py-1.5 rounded border border-border/50">
                      Loading live snapshot from {cameraId}...
                    </div>
                  )}

                  {showBackgroundFrame && cameraId && frameError && (
                    <div className="z-10 flex flex-col items-center gap-2 text-xs text-muted-foreground bg-black/75 px-4 py-3 rounded-lg border border-border/60">
                      <CameraOff className="size-5 text-amber-400" />
                      <span>Snapshot unavailable for {selectedCamera?.name || cameraId}</span>
                      <Button variant="outline" size="sm" onClick={refreshSnapshot} className="h-7 text-xs">
                        Retry Snapshot
                      </Button>
                    </div>
                  )}

                  {/* SVG Polygon Overlay */}
                  <svg className="absolute inset-0 w-full h-full pointer-events-none" viewBox="0 0 1000 562.5" preserveAspectRatio="none">
                    {zones.map((z, idx) => {
                      const styling = getZoneStyling(idx)
                      const pointsStr = z.normalized_polygon
                        .map(([x, y]) => `${x * 1000},${y * 562.5}`)
                        .join(' ')

                      const isSel = selectedZone?.id === z.id
                      return (
                        <g key={z.id}>
                          <polygon
                            points={pointsStr}
                            fill={styling.fill}
                            stroke={styling.stroke}
                            strokeWidth={isSel ? 3.5 : 2}
                            strokeDasharray={z.is_active ? 'none' : '4 4'}
                            className="transition-all"
                          />
                          {z.normalized_polygon.length > 0 && (
                            <text
                              x={z.normalized_polygon[0][0] * 1000 + 6}
                              y={Math.max(18, z.normalized_polygon[0][1] * 562.5 - 6)}
                              fill={styling.stroke}
                              fontSize="13"
                              fontWeight="bold"
                            >
                              {z.name}
                            </text>
                          )}
                        </g>
                      )
                    })}

                    {isDrawing && newPoints.length > 0 && (
                      <g>
                        <polyline
                          points={newPoints.map(([x, y]) => `${x * 1000},${y * 562.5}`).join(' ')}
                          fill="rgba(245, 158, 11, 0.2)"
                          stroke="#f59e0b"
                          strokeWidth="2.5"
                          strokeDasharray="4 4"
                        />
                        {newPoints.map(([x, y], idx) => (
                          <circle
                            key={idx}
                            cx={x * 1000}
                            cy={y * 562.5}
                            r="5"
                            fill="#f59e0b"
                            stroke="#ffffff"
                            strokeWidth="1.5"
                          />
                        ))}
                      </g>
                    )}
                  </svg>

                  {/* Real Frame Dimension Readout */}
                  <div className="absolute bottom-2 left-3 text-[10px] text-muted-foreground/90 font-mono bg-black/70 px-2 py-0.5 rounded">
                    {frameDims
                      ? `Frame: ${frameDims.width}×${frameDims.height} (${(frameDims.width / frameDims.height).toFixed(2)} AR) | UV [0.0–1.0]`
                      : 'UV Normalized [0.0–1.0]'}
                  </div>

                  {isDrawing && (
                    <div className="absolute top-3 left-3 bg-amber-500/90 text-black px-3 py-1 rounded text-xs font-semibold shadow">
                      Drawing Mode: Click to place polygon vertices ({newPoints.length} placed)
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>
          </>
          )} />
        </div>

        {/* Zone Controls & Metadata (4 Cols) */}
        <div className="lg:col-span-4 space-y-4">
          <WidgetBoundary name="Zone controls" render={() => (
          <>
            <Card className="border-border bg-card/60 backdrop-blur-sm">
              <CardHeader className="py-3 px-4 border-b border-border/50">
                <CardTitle className="text-sm font-semibold flex items-center justify-between">
                  <span>Active Camera Zones</span>
                  <Badge variant="secondary" className="font-mono text-xs">{zones.length} Configured</Badge>
                </CardTitle>
              </CardHeader>
              <CardContent className="p-3 space-y-2">
                {loadingZones ? (
                  <div className="py-6 text-center text-xs text-muted-foreground">Loading zones...</div>
                ) : zones.length === 0 ? (
                  <div className="py-6 px-3 text-center text-xs text-muted-foreground border border-dashed border-border/60 rounded-lg">
                    No ROI zones configured for {selectedCamera?.name || cameraId || 'this camera'}. Click{' '}
                    <span className="text-amber-400 font-medium">Draw New Zone</span> to define a polygon.
                  </div>
                ) : (
                  zones.map((z, idx) => {
                    const colors = getZoneStyling(idx)
                    const isSel = selectedZone?.id === z.id
                    return (
                      <div
                        key={z.id}
                        onClick={() => setSelectedZone(z)}
                        className={`p-3 rounded-lg border transition-all cursor-pointer ${
                          isSel
                            ? 'border-primary bg-primary/10 shadow-sm ring-1 ring-primary/40'
                            : 'border-border/60 bg-secondary/20 hover:bg-secondary/40 hover:border-border'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <span
                              className="size-2.5 rounded-full shrink-0 shadow-sm"
                              style={{ backgroundColor: colors.stroke }}
                            />
                            <span className="font-medium text-xs text-foreground truncate">{z.name}</span>
                          </div>
                          <div className="flex items-center gap-1.5 shrink-0">
                            <Badge variant="outline" className={`text-[10px] py-0 h-4 border ${colors.badge}`}>
                              {z.severity}
                            </Badge>
                            <button
                              type="button"
                              title={`Remove ${z.zone_id}`}
                              onClick={(e) => handleDeleteZone(z, e)}
                              className="text-muted-foreground hover:text-rose-400 p-0.5 rounded"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </div>
                        </div>
                        <div className="flex items-center justify-between text-[11px] text-muted-foreground mt-2">
                          <span className="font-mono">{z.zone_id}</span>
                          <span>{z.zone_type} · {z.normalized_polygon.length} pts</span>
                        </div>
                      </div>
                    )
                  })
                )}
              </CardContent>
            </Card>

            {/* New Zone Creation Form */}
            {isDrawing && (
              <Card className="border-amber-500/40 bg-amber-500/5 backdrop-blur-sm">
                <CardHeader className="py-3 px-4 border-b border-amber-500/20">
                  <CardTitle className="text-xs font-semibold text-amber-400">Configure New Zone</CardTitle>
                </CardHeader>
                <CardContent className="p-4 space-y-3">
                  <div className="space-y-1">
                    <Label className="text-xs">Zone ID</Label>
                    <Input
                      placeholder="e.g. ZONE_RECEPTION_DESK"
                      value={newZoneId}
                      onChange={(e) => setNewZoneId(e.target.value)}
                      className="h-8 text-xs font-mono"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">Display Name</Label>
                    <Input
                      placeholder="e.g. Front Entry Desk"
                      value={newZoneName}
                      onChange={(e) => setNewZoneName(e.target.value)}
                      className="h-8 text-xs"
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div className="space-y-1">
                      <Label className="text-xs">Zone Type</Label>
                      <select
                        value={newZoneType}
                        onChange={(e) => setNewZoneType(e.target.value)}
                        className="w-full h-8 text-xs rounded-md border border-input bg-background px-2"
                      >
                        <option value="INVENTORY_SHELF">INVENTORY_SHELF (Asset Bay)</option>
                        <option value="EQUIPMENT">EQUIPMENT (Actuator / Reach)</option>
                        <option value="LOADING_DOCK">LOADING_DOCK</option>
                        <option value="ATTENDANCE_GATE">ATTENDANCE_GATE (Tripwire)</option>
                        <option value="HAZARD_PERIMETER">HAZARD_PERIMETER (Pest / Intrusion)</option>
                      </select>
                    </div>
                    <div className="space-y-1">
                      <Label className="text-xs">Severity</Label>
                      <select
                        value={newZoneSeverity}
                        onChange={(e) => setNewZoneSeverity(e.target.value)}
                        className="w-full h-8 text-xs rounded-md border border-input bg-background px-2"
                      >
                        <option value="CRITICAL">CRITICAL</option>
                        <option value="HIGH">HIGH</option>
                        <option value="ELEVATED">ELEVATED</option>
                        <option value="INFORMATIONAL">INFORMATIONAL</option>
                      </select>
                    </div>
                  </div>

                  {(newZoneType === 'INVENTORY_SHELF' || newZoneType === 'LOADING_DOCK') && (
                    <>
                      <div className="grid grid-cols-2 gap-2">
                        <div className="space-y-1">
                          <Label className="text-xs">Bay Capacity</Label>
                          <Input
                            type="number"
                            min={1}
                            max={500}
                            value={newMaxCapacity}
                            onChange={(e) => setNewMaxCapacity(e.target.value)}
                            className="h-8 text-xs font-mono"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-xs">Max Dwell (sec)</Label>
                          <Input
                            type="number"
                            min={5}
                            max={86400}
                            value={newMaxDwell}
                            onChange={(e) => setNewMaxDwell(e.target.value)}
                            className="h-8 text-xs font-mono"
                          />
                        </div>
                      </div>
                      <div className="space-y-1">
                        <Label className="text-xs">Tracked Object Classes (comma-separated)</Label>
                        <Input
                          value={newTargetClasses}
                          onChange={(e) => setNewTargetClasses(e.target.value)}
                          placeholder="laptop, backpack, suitcase, car, truck"
                          className="h-8 text-xs font-mono"
                        />
                      </div>
                    </>
                  )}

                  {newZoneType === 'EQUIPMENT' && (
                    <p className="rounded-md border border-border/60 bg-background/50 p-2 text-[11px] text-muted-foreground">
                      Live 17-keypoint skeletal wrist tracking checks hand contact with 2-frame dwell confirmation and captures snapshot evidence on trigger.
                    </p>
                  )}

                  {newZoneType === 'ATTENDANCE_GATE' && (
                    <p className="rounded-md border border-border/60 bg-background/50 p-2 text-[11px] text-muted-foreground">
                      Uses the polygon midline as a signed hysteresis tripwire to log CLOCK_IN / CLOCK_OUT shifts with exit identity inheritance.
                    </p>
                  )}

                  {newZoneType === 'HAZARD_PERIMETER' && (
                    <div className="space-y-1">
                      <Label className="text-xs">Target Hazard Species (comma-separated)</Label>
                      <Input
                        value={newTargetClasses}
                        onChange={(e) => setNewTargetClasses(e.target.value)}
                        placeholder="rodent, snake, stray_animal, bird"
                        className="h-8 text-xs font-mono"
                      />
                    </div>
                  )}
                  <div className="pt-2 text-[11px] text-muted-foreground">
                    Vertices placed: <span className="font-bold text-foreground">{newPoints.length}</span>
                  </div>
                </CardContent>
              </Card>
            )}
          </>
          )} />
        </div>
      </div>
    </div>
  )
}
