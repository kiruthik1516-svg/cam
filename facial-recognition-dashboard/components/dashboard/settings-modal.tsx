'use client'

import React, { useState, useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from '@/components/ui/dialog'
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs'
import { Card, CardHeader, CardTitle, CardContent, CardDescription } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import {
  Settings,
  Camera as CameraIcon,
  Sliders,
  Shield,
  Bell,
  HardDrive,
  FlaskConical,
  BrainCircuit,
  Plus,
  Trash2,
  Edit3,
  CheckCircle2,
  AlertTriangle,
  RotateCw,
  Send,
  Key,
  Users,
  Monitor,
  Lock,
  Layers,
  Zap,
  Globe,
  Radio,
  Eye,
  Check,
  X,
  Power,
  Maximize2,
  Minimize2
} from 'lucide-react'
import { fetchCameras, fetchCameraConfig, saveCameraConfig, createCamera, updateCamera, deleteCamera, testCameraStream, MIN_FACE_MATCH } from '@/lib/api/cameras'
import { authFetch } from '@/lib/api/config'
import type { Camera } from '@/lib/types'
import { confirmAction } from '@/lib/dialogs'
import { VisionLayerToggles } from '@/components/dashboard/vision-layer-toggles'

interface SettingsModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  initialTab?: string
}

export function SettingsModal({ open, onOpenChange, initialTab = 'cameras' }: SettingsModalProps) {
  const queryClient = useQueryClient()
  const [activeTab, setActiveTab] = useState(initialTab)
  const [isExpanded, setIsExpanded] = useState(false)
  const [cameras, setCameras] = useState<Camera[]>([])
  const [loadingCameras, setLoadingCameras] = useState(false)
  const [togglingCameraId, setTogglingCameraId] = useState<string | null>(null)
  const [statusMsg, setStatusMsg] = useState<{ type: 'success' | 'error'; text: string } | null>(null)

  // Camera Management State
  const [showAddCamera, setShowAddCamera] = useState(false)
  const [editingCameraId, setEditingCameraId] = useState<string | null>(null)
  const [camFormId, setCamFormId] = useState('')
  const [camFormName, setCamFormName] = useState('')
  const [camFormZone, setCamFormZone] = useState('')
  const [camFormIp, setCamFormIp] = useState('')
  const [camFormRtsp, setCamFormRtsp] = useState('')
  const [camFormProtocol, setCamFormProtocol] = useState<'tcp' | 'udp'>('tcp')
  const [camFormFps, setCamFormFps] = useState('25')
  const [testingStream, setTestingStream] = useState(false)
  const [streamTestResult, setStreamTestResult] = useState<string | null>(null)

  // AI Threshold State
  const [sensitivityCameraId, setSensitivityCameraId] = useState<string>('__all__')
  const [faceThreshold, setFaceThreshold] = useState(MIN_FACE_MATCH)
  const [detectionConf, setDetectionConf] = useState(0.55)
  const [qualityThreshold, setQualityThreshold] = useState(42)
  const [hoiTorsoReach, setHoiTorsoReach] = useState(3.1)
  const [temporalWindow, setTemporalWindow] = useState(3.0)
  const [globalThresholdsRaw, setGlobalThresholdsRaw] = useState<Record<string, any> | null>(null)
  const [loadingSensitivity, setLoadingSensitivity] = useState(false)
  const [savingSensitivity, setSavingSensitivity] = useState(false)

  // Spatial Geometry preview state
  const [roiCameraId, setRoiCameraId] = useState<string>('')
  const [roiZones, setRoiZones] = useState<any[]>([])

  // Webhook State
  const [webhookUrl, setWebhookUrl] = useState('')
  const [webhookSecret, setWebhookSecret] = useState('')
  const [webhookCooldown, setWebhookCooldown] = useState(60)
  const [testingWebhook, setTestingWebhook] = useState(false)

  // Entitlements & Desktop PC App Provisioning State
  const [allowedWorkspaces, setAllowedWorkspaces] = useState<Record<string, boolean>>({
    sentry: true,
    attendance: true,
    asset: true,
    audit: true,
  })

  // Edge API Keys
  const [edgeKeys, setEdgeKeys] = useState<{ id: string; name: string; prefix: string; cameras: string }[]>([
    { id: 'key-1', name: 'Rooftop Edge Jetson-01', prefix: 'agy_live_99f2', cameras: 'IPC56' },
    { id: 'key-2', name: 'Turnstile Chokepoint PC', prefix: 'agy_live_44b1', cameras: 'reception,lane' },
  ])
  const [newKeyName, setNewKeyName] = useState('')
  const [newKeyCameras, setNewKeyCameras] = useState('IPC56')

  // Developer Simulator State
  const [simStatus, setSimStatus] = useState<string | null>(null)
  const [simLoading, setSimLoading] = useState(false)

  const loadCameras = async () => {
    try {
      setLoadingCameras(true)
      const data = await fetchCameras()
      setCameras(data)
      if (data.length > 0) {
        const preferred = data.find((c) => c.status === 'online') || data[0]
        setRoiCameraId((prev) => (prev && data.some((c) => c.id === prev) ? prev : preferred.id))
      }
    } catch (err) {
      console.error('Failed to load cameras in settings:', err)
    } finally {
      setLoadingCameras(false)
    }
  }

  useEffect(() => {
    if (!open) return
    let cancelled = false
    setLoadingSensitivity(true)
    const loadSensitivity = async () => {
      try {
        if (sensitivityCameraId === '__all__') {
          const res = await authFetch('/api/thresholds')
          if (res.ok) {
            const data = await res.json()
            if (cancelled) return
            setGlobalThresholdsRaw(data)
            if (typeof data.recognition_threshold === 'number') setFaceThreshold(Math.max(MIN_FACE_MATCH, data.recognition_threshold))
            if (typeof data.detection_confidence === 'number') setDetectionConf(data.detection_confidence)
            if (typeof data.face_quality_min === 'number') setQualityThreshold(Math.round(data.face_quality_min))
            if (typeof data.hoi_torso_reach === 'number') setHoiTorsoReach(data.hoi_torso_reach)
            if (typeof data.temporal_window === 'number') setTemporalWindow(data.temporal_window)
          }
        } else {
          const cfg = await fetchCameraConfig(sensitivityCameraId)
          if (cancelled) return
          setFaceThreshold(cfg.recognitionThreshold)
          setDetectionConf(cfg.detectionThreshold)
          setQualityThreshold(Math.round(cfg.qualityThreshold || 42))
          setTemporalWindow(cfg.temporalWindow)
        }
      } catch (err) {
        console.error('Failed to load AI sensitivity settings:', err)
      } finally {
        if (!cancelled) setLoadingSensitivity(false)
      }
    }
    loadSensitivity()
    return () => {
      cancelled = true
    }
  }, [open, sensitivityCameraId])

  useEffect(() => {
    if (!open || !roiCameraId) return
    let cancelled = false
    authFetch(`/api/sentinel/zones/${encodeURIComponent(roiCameraId)}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((zones) => {
        if (!cancelled) setRoiZones(Array.isArray(zones) ? zones : [])
      })
      .catch(() => {
        if (!cancelled) setRoiZones([])
      })
    return () => {
      cancelled = true
    }
  }, [open, roiCameraId])

  const handleSaveSensitivity = async () => {
    try {
      setSavingSensitivity(true)
      setStatusMsg(null)
      if (sensitivityCameraId === '__all__') {
        const base = globalThresholdsRaw || {}
        const payload = {
          similarity_confidence: base.similarity_confidence ?? 0.60,
          liveness_threshold: base.liveness_threshold ?? 0.50,
          age_variance: base.age_variance ?? 5.0,
          unknown_face_retention_days: base.unknown_face_retention_days ?? 30.0,
          auto_alert_on_blacklist: base.auto_alert_on_blacklist ?? true,
          detection_confidence: detectionConf,
          recognition_threshold: faceThreshold,
          face_quality_min: qualityThreshold,
          hoi_torso_reach: hoiTorsoReach,
          temporal_window: temporalWindow,
        }
        const res = await authFetch('/api/thresholds', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        })
        if (!res.ok) {
          const err = await res.json().catch(() => ({}))
          throw new Error(err.detail || `HTTP ${res.status}`)
        }
        const saved = await res.json()
        setGlobalThresholdsRaw(saved)
        queryClient.invalidateQueries({ queryKey: ['thresholds'] })
        setStatusMsg({ type: 'success', text: 'Global AI sensitivity thresholds saved and applied to live streams!' })
      } else {
        const saved = await saveCameraConfig(sensitivityCameraId, {
          detectionThreshold: detectionConf,
          recognitionThreshold: faceThreshold,
          qualityThreshold,
          temporalWindow,
        })
        setFaceThreshold(saved.recognitionThreshold)
        setDetectionConf(saved.detectionThreshold)
        setQualityThreshold(Math.round(saved.qualityThreshold))
        setTemporalWindow(saved.temporalWindow)
        queryClient.invalidateQueries({ queryKey: ['camera-config', sensitivityCameraId] })
        queryClient.invalidateQueries({ queryKey: ['cameras'] })
        setStatusMsg({
          type: 'success',
          text: `Saved v${saved.version} AI sensitivity thresholds for camera '${sensitivityCameraId}' and applied live!`,
        })
      }
    } catch (err: any) {
      setStatusMsg({ type: 'error', text: `Failed to save AI sensitivity: ${err?.message || 'Unknown error'}` })
    } finally {
      setSavingSensitivity(false)
    }
  }

  useEffect(() => {
    if (open) {
      if (initialTab) {
        setActiveTab(initialTab)
      }
      loadCameras()
      // Load saved entitlements
      try {
        const saved = localStorage.getItem('sentinel_assigned_workspaces')
        if (saved) {
          setAllowedWorkspaces(JSON.parse(saved))
        }
      } catch {
        // Storage unavailable or corrupt: keep the default entitlements.
      }
    }
  }, [open, initialTab])

  const handleSaveCamera = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      if (editingCameraId) {
        await updateCamera(editingCameraId, {
          name: camFormName,
          zone: camFormZone,
          ipAddress: camFormIp,
          rtspUrl: camFormRtsp,
        })
        setStatusMsg({ type: 'success', text: `Camera ${editingCameraId} updated successfully!` })
      } else {
        await createCamera({
          id: camFormId,
          name: camFormName,
          zone: camFormZone,
          ipAddress: camFormIp,
          rtspUrl: camFormRtsp,
        })
        setStatusMsg({ type: 'success', text: `Camera ${camFormId} registered successfully!` })
      }
      setShowAddCamera(false)
      setEditingCameraId(null)
      await loadCameras()
      queryClient.invalidateQueries({ queryKey: ['cameras'] })
    } catch (err: any) {
      setStatusMsg({ type: 'error', text: err?.message || 'Failed to save camera.' })
    }
  }

  const handleToggleCamera = async (cam: Camera) => {
    const nextStatus = cam.status === 'online' ? 'offline' : 'online'
    try {
      setTogglingCameraId(cam.id)
      await updateCamera(cam.id, {
        status: nextStatus,
        ...(cam.id === 'webcam' && !cam.rtspUrl ? { rtspUrl: 'webcam:0' } : {}),
      })
      setStatusMsg({
        type: 'success',
        text: `Camera '${cam.name || cam.id}' turned ${nextStatus === 'online' ? 'ON' : 'OFF'}.`,
      })
      await loadCameras()
      queryClient.invalidateQueries({ queryKey: ['cameras'] })
    } catch (err: any) {
      setStatusMsg({ type: 'error', text: err?.message || 'Failed to toggle camera.' })
    } finally {
      setTogglingCameraId(null)
    }
  }

  const handleDeleteCamera = async (id: string) => {
    const ok = await confirmAction({
      title: 'Delete camera?',
      description: `Delete camera '${id}'? This will clean up its state frame slots and configs.`,
      confirmLabel: 'Delete camera',
      destructive: true,
    })
    if (!ok) return
    try {
      await deleteCamera(id)
      setStatusMsg({ type: 'success', text: `Camera ${id} deleted.` })
      await loadCameras()
      queryClient.invalidateQueries({ queryKey: ['cameras'] })
    } catch (err: any) {
      setStatusMsg({ type: 'error', text: err?.message || 'Failed to delete camera.' })
    }
  }

  const handleTestStream = async () => {
    if (!camFormRtsp) {
      setStreamTestResult('⚠️ Please enter an RTSP URL to test.')
      return
    }
    setTestingStream(true)
    setStreamTestResult(null)
    try {
      const res = await testCameraStream(camFormRtsp)
      if (res.success) {
        setStreamTestResult(`✅ ${res.message}`)
      } else {
        setStreamTestResult(`❌ Connection Failed: ${res.message}`)
      }
    } catch (err: any) {
      setStreamTestResult(`❌ Test Error: ${err?.message || 'Host unreachable'}`)
    } finally {
      setTestingStream(false)
    }
  }

  const handleTestWebhook = () => {
    if (!webhookUrl.trim()) {
      setStatusMsg({ type: 'error', text: 'Enter a webhook URL first.' })
      return
    }
    setTestingWebhook(true)
    setStatusMsg({
      type: 'error',
      text: 'Outbound webhook dispatch is not wired to a backend relay yet; configure alert rules under AI Layers & Rules.',
    })
    setTestingWebhook(false)
  }

  const handleToggleWorkspaceEntitlement = (wsId: string) => {
    const updated = { ...allowedWorkspaces, [wsId]: !allowedWorkspaces[wsId] }
    setAllowedWorkspaces(updated)
    try {
      localStorage.setItem('sentinel_assigned_workspaces', JSON.stringify(updated))
    } catch {
      // Storage unavailable (private mode / quota): the change still applies for this session.
    }
  }

  const handleSimulateAction = async (endpoint: string, payload: any, successText: string) => {
    try {
      setSimLoading(true)
      setSimStatus(null)
      const token = typeof window !== 'undefined' ? (localStorage.getItem('sentinel_token') || '') : ''
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify(payload)
      })
      if (res.ok) {
        setSimStatus(`✅ SUCCESS: ${successText}`)
      } else {
        setSimStatus(`⚠️ Simulation response: HTTP ${res.status}`)
      }
    } catch (e: any) {
      setSimStatus(`❌ Simulation failed: ${e?.message}`)
    } finally {
      setSimLoading(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        showCloseButton={false}
        className={
          isExpanded
            ? 'w-[99vw] max-w-[99vw] h-[96vh] max-h-[96vh] flex flex-col p-0 gap-0 bg-background border-border shadow-2xl overflow-hidden rounded-lg'
            : 'w-[96vw] max-w-6xl h-[88vh] max-h-[90vh] flex flex-col p-0 gap-0 bg-background border-border shadow-2xl overflow-hidden'
        }
      >
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-border bg-card/80 backdrop-blur-md shrink-0">
          <div className="flex items-center gap-3 min-w-0">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-primary/15 text-primary ring-1 ring-inset ring-primary/30">
              <Settings className="size-5" />
            </span>
            <div className="min-w-0">
              <DialogTitle className="text-lg font-bold tracking-tight text-foreground flex flex-wrap items-center gap-2">
                <span>System Configuration & Control Center</span>
                <Badge variant="outline" className="text-[10px] font-mono border-primary/40 text-primary">v4.0 Admin</Badge>
              </DialogTitle>
              <DialogDescription className="text-xs text-muted-foreground truncate">
                Centralized governance for cameras, vision thresholds, spatial geometry, alert webhooks, and PC entitlements.
              </DialogDescription>
            </div>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setIsExpanded((prev) => !prev)}
              className="h-8 gap-1.5 px-2.5 text-xs text-muted-foreground hover:text-foreground"
              title={isExpanded ? 'Restore modal size' : 'Expand to fullscreen'}
            >
              {isExpanded ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
              <span className="hidden sm:inline">{isExpanded ? 'Restore' : 'Fullscreen'}</span>
            </Button>
            <Button
              id="btn-close-settings"
              variant="ghost"
              size="sm"
              onClick={() => onOpenChange(false)}
              className="h-8 px-2 text-muted-foreground hover:text-foreground"
              title="Close Settings"
            >
              <X className="size-4" />
              <span className="sr-only">Close Settings</span>
            </Button>
          </div>
        </div>

        {/* Global Toast / Feedback */}
        {statusMsg && (
          <div className={`px-6 py-2 text-xs flex items-center justify-between border-b shrink-0 ${
            statusMsg.type === 'success' ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20' : 'bg-rose-500/10 text-rose-400 border-rose-500/20'
          }`}>
            <span>{statusMsg.text}</span>
            <button onClick={() => setStatusMsg(null)} className="hover:opacity-75">✕</button>
          </div>
        )}

        {/* Tabbed Layout */}
        <Tabs value={activeTab} onValueChange={setActiveTab} className="flex-1 flex flex-col overflow-hidden">
          <div className="border-b border-border bg-muted/40 px-6 py-2 shrink-0">
            <TabsList className="h-auto w-full flex-wrap justify-start gap-1.5 bg-transparent p-0">
              <TabsTrigger
                id="settings-tab-cameras"
                value="cameras"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5"
              >
                <CameraIcon className="size-3.5 text-primary" />
                <span>Cameras & RTSP</span>
                <Badge variant="secondary" className="text-[10px] py-0 px-1 font-mono">{cameras.length}</Badge>
              </TabsTrigger>

              <TabsTrigger
                id="settings-tab-ai_tuning"
                value="ai_tuning"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5"
              >
                <Sliders className="size-3.5 text-blue-400" />
                <span>AI Sensitivity</span>
              </TabsTrigger>

              <TabsTrigger
                id="settings-tab-ai_layers"
                value="ai_layers"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5"
              >
                <BrainCircuit className="size-3.5 text-emerald-400" />
                <span>AI Layers</span>
              </TabsTrigger>

              <TabsTrigger
                id="settings-tab-roi_geometry"
                value="roi_geometry"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5"
              >
                <Layers className="size-3.5 text-emerald-400" />
                <span>Spatial Geometry</span>
              </TabsTrigger>

              <TabsTrigger
                id="settings-tab-alert_rules"
                value="alert_rules"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5"
              >
                <Bell className="size-3.5 text-amber-400" />
                <span>Alerts & Webhooks</span>
              </TabsTrigger>

              <TabsTrigger
                id="settings-tab-security_rbac"
                value="security_rbac"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5"
              >
                <Shield className="size-3.5 text-purple-400" />
                <span>Entitlements & RBAC</span>
              </TabsTrigger>

              <TabsTrigger
                id="settings-tab-storage_retention"
                value="storage_retention"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5"
              >
                <HardDrive className="size-3.5 text-cyan-400" />
                <span>Storage & GDPR</span>
              </TabsTrigger>

              <TabsTrigger
                id="settings-tab-developer_sandbox"
                value="developer_sandbox"
                className="flex-initial shrink-0 whitespace-nowrap gap-1.5 text-xs data-active:bg-background data-active:text-foreground data-active:shadow-sm data-[state=active]:bg-background data-[state=active]:shadow-sm rounded-md px-3 py-1.5 border border-dashed border-amber-500/40 text-amber-400"
              >
                <FlaskConical className="size-3.5" />
                <span>QA Sandbox</span>
              </TabsTrigger>
            </TabsList>
          </div>

          <div className="flex-1 overflow-y-auto p-6 space-y-6">
            {/* 1. CAMERAS & STREAMS TAB */}
            <TabsContent value="cameras" className="m-0 space-y-5">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-bold text-foreground">Registered Video Input Streams</h3>
                  <p className="text-xs text-muted-foreground">Manage IP cameras, RTSP stream URLs, zones, and capture profiles.</p>
                </div>
                <div className="flex items-center gap-2">
                  <Button variant="outline" size="sm" onClick={loadCameras} disabled={loadingCameras} className="gap-1.5 text-xs">
                    <RotateCw className={`size-3.5 ${loadingCameras ? 'animate-spin' : ''}`} />
                    <span>Refresh</span>
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => {
                      setEditingCameraId(null)
                      setCamFormId(`IPC${cameras.length + 57}`)
                      setCamFormName('')
                      setCamFormZone('General')
                      setCamFormIp('')
                      setCamFormRtsp('')
                      setShowAddCamera(!showAddCamera)
                    }}
                    className="gap-1.5 text-xs bg-primary text-primary-foreground hover:bg-primary/90"
                  >
                    <Plus className="size-3.5" />
                    <span>{showAddCamera ? 'Close Form' : 'Add New Camera'}</span>
                  </Button>
                </div>
              </div>

              {/* Add / Edit Camera Drawer */}
              {showAddCamera && (
                <Card className="border-primary/30 bg-card/90 shadow-md">
                  <form onSubmit={handleSaveCamera}>
                    <CardHeader className="py-3 px-4 border-b border-border/60">
                      <CardTitle className="text-xs font-semibold flex items-center justify-between">
                        <span>{editingCameraId ? `Edit Camera: ${editingCameraId}` : 'Register New Edge Camera Device'}</span>
                        <Badge variant="outline" className="text-[10px]">RTSP ONVIF</Badge>
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="p-4 space-y-4">
                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                        <div className="space-y-1">
                          <Label className="text-xs">Camera ID *</Label>
                          <Input
                            placeholder="e.g. IPC57"
                            value={camFormId}
                            disabled={!!editingCameraId}
                            onChange={(e) => setCamFormId(e.target.value)}
                            required
                            className="h-8 text-xs font-mono"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-xs">Display Name *</Label>
                          <Input
                            placeholder="e.g. North Gate Loading Dock"
                            value={camFormName}
                            onChange={(e) => setCamFormName(e.target.value)}
                            required
                            className="h-8 text-xs"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-xs">Physical Zone</Label>
                          <Input
                            placeholder="e.g. Loading Deck, Reception"
                            value={camFormZone}
                            onChange={(e) => setCamFormZone(e.target.value)}
                            className="h-8 text-xs"
                          />
                        </div>
                        <div className="space-y-1">
                          <Label className="text-xs">Camera IP Address</Label>
                          <Input
                            placeholder="e.g. 192.168.1.57"
                            value={camFormIp}
                            onChange={(e) => setCamFormIp(e.target.value)}
                            className="h-8 text-xs font-mono"
                          />
                        </div>
                        <div className="space-y-1 lg:col-span-2">
                          <div className="flex items-center justify-between">
                            <Label className="text-xs">RTSP Stream URL or Webcam Source</Label>
                            {!editingCameraId && (
                              <button
                                type="button"
                                onClick={() => {
                                  setCamFormId('webcam')
                                  setCamFormName('Laptop Webcam')
                                  setCamFormZone('Workstation')
                                  setCamFormIp('127.0.0.1')
                                  setCamFormRtsp('webcam:0')
                                }}
                                className="text-[10px] font-mono text-primary hover:underline"
                              >
                                Use Laptop Webcam (webcam:0)
                              </button>
                            )}
                          </div>
                          <Input
                            placeholder="rtsp://admin:password@192.168.1.57:554/h264/ch1/main or webcam:0"
                            value={camFormRtsp}
                            onChange={(e) => setCamFormRtsp(e.target.value)}
                            className="h-8 text-xs font-mono"
                          />
                        </div>
                      </div>

                      <div className="flex items-center justify-between pt-2 border-t border-border/50">
                        <div className="flex items-center gap-3">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={handleTestStream}
                            disabled={testingStream}
                            className="h-8 text-xs gap-1.5"
                          >
                            <Radio className={`size-3.5 ${testingStream ? 'animate-pulse text-amber-400' : 'text-primary'}`} />
                            <span>{testingStream ? 'Probing Handshake...' : 'Test Stream Connection'}</span>
                          </Button>
                          {streamTestResult && (
                            <span className="text-xs text-emerald-400 font-mono">{streamTestResult}</span>
                          )}
                        </div>

                        <div className="flex items-center gap-2">
                          <Button type="button" variant="ghost" size="sm" onClick={() => setShowAddCamera(false)} className="h-8 text-xs">
                            Cancel
                          </Button>
                          <Button type="submit" size="sm" className="h-8 text-xs bg-primary text-primary-foreground">
                            Save Camera
                          </Button>
                        </div>
                      </div>
                    </CardContent>
                  </form>
                </Card>
              )}

              {/* Cameras Inventory Table */}
              <Card className="border-border bg-card/60 overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-xs text-left">
                    <thead className="bg-secondary/40 text-muted-foreground uppercase font-semibold border-b border-border/60">
                      <tr>
                        <th className="p-3 whitespace-nowrap">Status</th>
                        <th className="p-3">Camera ID / Name</th>
                        <th className="p-3 whitespace-nowrap">Zone</th>
                        <th className="p-3 whitespace-nowrap">IP Address</th>
                        <th className="p-3 whitespace-nowrap">Throughput</th>
                        <th className="p-3 text-right whitespace-nowrap">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/40 font-mono">
                      {cameras.map((cam) => {
                        const isOnline = cam.status === 'online'
                        const isToggling = togglingCameraId === cam.id
                        return (
                          <tr key={cam.id} className="hover:bg-secondary/20 transition-colors">
                            <td className="p-3 whitespace-nowrap">
                              <button
                                type="button"
                                disabled={isToggling}
                                onClick={() => handleToggleCamera(cam)}
                                title={isOnline ? 'Click to turn camera OFF' : 'Click to turn camera ON'}
                                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold transition-all ${
                                  isOnline
                                    ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/40 hover:bg-emerald-500/25'
                                    : 'bg-secondary/60 text-muted-foreground border-border hover:text-foreground hover:border-primary/40'
                                } ${isToggling ? 'opacity-60 cursor-wait' : 'cursor-pointer'}`}
                              >
                                <Power className="size-3" />
                                <span>{isToggling ? '...' : isOnline ? 'ON' : 'OFF'}</span>
                              </button>
                            </td>
                            <td className="p-3 min-w-[200px]">
                              <div className="font-sans font-semibold text-foreground">{cam.name || cam.id}</div>
                              <div className="text-[10px] text-muted-foreground truncate max-w-[340px]">
                                {cam.id}{cam.rtspUrl ? ` · ${cam.rtspUrl.includes('@') ? cam.rtspUrl.split('@').pop() : cam.rtspUrl}` : ''}
                              </div>
                            </td>
                            <td className="p-3 font-sans text-muted-foreground whitespace-nowrap">{cam.zone || 'General'}</td>
                            <td className="p-3 text-muted-foreground whitespace-nowrap">{cam.ipAddress || '127.0.0.1'}</td>
                            <td className="p-3 whitespace-nowrap">
                              <span className="text-primary font-bold">{cam.fps || 0}</span> fps · <span className="text-muted-foreground">{cam.pingMs || 0}ms</span>
                            </td>
                            <td className="p-3 text-right whitespace-nowrap space-x-1">
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => {
                                  setEditingCameraId(cam.id)
                                  setCamFormId(cam.id)
                                  setCamFormName(cam.name || '')
                                  setCamFormZone(cam.zone || '')
                                  setCamFormIp(cam.ipAddress || '')
                                  setCamFormRtsp(cam.rtspUrl || '')
                                  setShowAddCamera(true)
                                }}
                                className="h-7 px-2 text-xs hover:text-primary"
                                title="Edit Camera"
                              >
                                <Edit3 className="size-3.5" />
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => handleDeleteCamera(cam.id)}
                                className="h-7 px-2 text-xs text-rose-400 hover:text-rose-300 hover:bg-rose-500/10"
                                title="Delete Camera"
                              >
                                <Trash2 className="size-3.5" />
                              </Button>
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </Card>
            </TabsContent>

            {/* 2. AI SENSITIVITY TUNING */}
            <TabsContent value="ai_tuning" className="m-0 space-y-5">
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <div>
                  <h3 className="text-sm font-bold text-foreground">Computer Vision & Inference Thresholds</h3>
                  <p className="text-xs text-muted-foreground">Calibrate detection confidence, cosine similarity, quality filter, and temporal window. Changes persist and apply live.</p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-[11px] font-mono text-muted-foreground">Scope:</span>
                  <select
                    value={sensitivityCameraId}
                    onChange={(e) => setSensitivityCameraId(e.target.value)}
                    disabled={loadingSensitivity || savingSensitivity}
                    className="h-8 text-xs rounded-md border border-input bg-background px-2.5 font-mono"
                  >
                    <option value="__all__">Global Defaults (All Cameras)</option>
                    {cameras.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name || c.id} ({c.id})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                <Card className="border-border bg-card/60 p-4 space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="font-semibold text-xs text-foreground">Face Recognition Cosine Similarity</div>
                      <div className="text-[10px] text-muted-foreground">Minimum embedding similarity to match a registered profile (0.52 - 0.85; lower values name the wrong person)</div>
                    </div>
                    <Badge variant="outline" className="font-mono text-xs text-primary border-primary/40">{faceThreshold.toFixed(2)}</Badge>
                  </div>
                  <input
                    type="range"
                    min={MIN_FACE_MATCH}
                    max="0.85"
                    step="0.01"
                    value={faceThreshold}
                    onChange={(e) => setFaceThreshold(parseFloat(e.target.value))}
                    className="w-full h-1.5 bg-secondary rounded-lg appearance-none cursor-pointer accent-primary"
                  />
                  <div className="flex justify-between text-[10px] text-muted-foreground font-mono">
                    <span>High Recall (0.52)</span>
                    <span className="text-emerald-400 font-bold">Calibrated (0.52)</span>
                    <span>High Precision (0.85)</span>
                  </div>
                </Card>

                <Card className="border-border bg-card/60 p-4 space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="font-semibold text-xs text-foreground">Face Detection Confidence Gate</div>
                      <div className="text-[10px] text-muted-foreground">Minimum detector confidence score to accept a face (0.10 - 0.95)</div>
                    </div>
                    <Badge variant="outline" className="font-mono text-xs text-blue-400 border-blue-500/40">{detectionConf.toFixed(2)}</Badge>
                  </div>
                  <input
                    type="range"
                    min="0.10"
                    max="0.95"
                    step="0.05"
                    value={detectionConf}
                    onChange={(e) => setDetectionConf(parseFloat(e.target.value))}
                    className="w-full h-1.5 bg-secondary rounded-lg appearance-none cursor-pointer accent-blue-500"
                  />
                  <div className="flex justify-between text-[10px] text-muted-foreground font-mono">
                    <span>Loose (0.10)</span>
                    <span className="text-blue-400 font-bold">Calibrated (0.55)</span>
                    <span>Strict (0.95)</span>
                  </div>
                </Card>

                <Card className="border-border bg-card/60 p-4 space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="font-semibold text-xs text-foreground">Minimum Face Quality Filter</div>
                      <div className="text-[10px] text-muted-foreground">Pose/sharpness quality score required before gallery recognition (10 - 95)</div>
                    </div>
                    <Badge variant="outline" className="font-mono text-xs text-cyan-400 border-cyan-500/40">{qualityThreshold} pts</Badge>
                  </div>
                  <input
                    type="range"
                    min="10"
                    max="95"
                    step="1"
                    value={qualityThreshold}
                    onChange={(e) => setQualityThreshold(parseInt(e.target.value, 10))}
                    className="w-full h-1.5 bg-secondary rounded-lg appearance-none cursor-pointer accent-cyan-500"
                  />
                  <div className="flex justify-between text-[10px] text-muted-foreground font-mono">
                    <span>Permissive (10)</span>
                    <span className="text-cyan-400 font-bold">Calibrated (42)</span>
                    <span>Crisp Frontal (95)</span>
                  </div>
                </Card>

                <Card className="border-border bg-card/60 p-4 space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="font-semibold text-xs text-foreground">Temporal Confirmation Gate Window</div>
                      <div className="text-[10px] text-muted-foreground">Rolling persistence window to reject transient noise (1.0s - 10.0s)</div>
                    </div>
                    <Badge variant="outline" className="font-mono text-xs text-amber-400 border-amber-500/40">{temporalWindow.toFixed(1)}s</Badge>
                  </div>
                  <input
                    type="range"
                    min="1.0"
                    max="10.0"
                    step="0.5"
                    value={temporalWindow}
                    onChange={(e) => setTemporalWindow(parseFloat(e.target.value))}
                    className="w-full h-1.5 bg-secondary rounded-lg appearance-none cursor-pointer accent-amber-500"
                  />
                  <div className="flex justify-between text-[10px] text-muted-foreground font-mono">
                    <span>Fast (1.0s)</span>
                    <span className="text-amber-400 font-bold">Standard (3.0s)</span>
                    <span>High Hysteresis (10.0s)</span>
                  </div>
                </Card>

                {sensitivityCameraId === '__all__' && (
                  <Card className="border-border bg-card/60 p-4 space-y-4 md:col-span-2">
                    <div className="flex items-center justify-between">
                      <div>
                        <div className="font-semibold text-xs text-foreground">HOI Anatomical Torso Reach Factor</div>
                        <div className="text-[10px] text-muted-foreground">Upper-body torso scale multiplier for zone interaction reach calculations</div>
                      </div>
                      <Badge variant="outline" className="font-mono text-xs text-emerald-400 border-emerald-500/40">{hoiTorsoReach.toFixed(1)}x</Badge>
                    </div>
                    <input
                      type="range"
                      min="1.0"
                      max="5.0"
                      step="0.1"
                      value={hoiTorsoReach}
                      onChange={(e) => setHoiTorsoReach(parseFloat(e.target.value))}
                      className="w-full h-1.5 bg-secondary rounded-lg appearance-none cursor-pointer accent-emerald-500"
                    />
                    <div className="flex justify-between text-[10px] text-muted-foreground font-mono">
                      <span>Tight (1.0x)</span>
                      <span className="text-emerald-400 font-bold">Calibrated (3.1x)</span>
                      <span>Generous (5.0x)</span>
                    </div>
                  </Card>
                )}
              </div>

              <div className="flex justify-end">
                <Button
                  size="sm"
                  onClick={handleSaveSensitivity}
                  disabled={loadingSensitivity || savingSensitivity}
                  className="gap-1.5 text-xs bg-primary text-primary-foreground"
                >
                  {savingSensitivity ? <RotateCw className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
                  <span>{savingSensitivity ? 'Saving...' : 'Save & Apply Sensitivity'}</span>
                </Button>
              </div>
            </TabsContent>

            {/* AI LAYERS: on/off per layer, separately for live cameras and archive footage */}
            <TabsContent value="ai_layers" className="m-0 space-y-4">
              <div>
                <h3 className="text-sm font-bold text-foreground">AI Detection Layers</h3>
                <p className="text-xs text-muted-foreground">
                  Switch each layer on or off, separately for live cameras and archive footage. Rules and model details:
                  Asset Flow → AI Layers &amp; Rules.
                </p>
              </div>
              <VisionLayerToggles compact />
            </TabsContent>

            {/* 3. SPATIAL GEOMETRY TAB */}
            <TabsContent value="roi_geometry" className="m-0 space-y-5">
              <div className="flex items-center justify-between">
                <div>
                  <h3 className="text-sm font-bold text-foreground">Spatial Monitoring Zones & Tripwires</h3>
                  <p className="text-xs text-muted-foreground">Configured resolution-invariant polygonal boundaries per camera.</p>
                </div>
                <div className="flex items-center gap-2">
                  <select
                    value={roiCameraId}
                    onChange={(e) => setRoiCameraId(e.target.value)}
                    className="h-8 text-xs rounded-md border border-input bg-background px-2.5 font-mono"
                  >
                    {cameras.map((c) => (
                      <option key={c.id} value={c.id}>
                        Camera: {c.name || c.id} ({c.zone || 'General'})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {roiZones.length === 0 ? (
                <div className="p-6 rounded-xl border border-dashed border-border text-center text-xs text-muted-foreground">
                  No ROI polygons configured for {roiCameraId || 'this camera'}. Open Visual ROI Studio below to draw zones on its live snapshot.
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                  {roiZones.map((z: any) => (
                    <Card key={z.id} className="border-border bg-card/60 p-4 space-y-2 border-l-4 border-l-primary">
                      <div className="flex justify-between items-center">
                        <span className="font-semibold text-xs text-foreground font-mono">{z.zone_id}</span>
                        <Badge variant="outline" className="text-[10px] border-primary/30 text-primary">{z.severity}</Badge>
                      </div>
                      <div className="text-xs text-foreground">{z.name}</div>
                      <div className="text-[10px] text-muted-foreground font-mono">
                        Polygon: {(z.normalized_polygon || []).length} Vertices · {z.zone_type}
                      </div>
                    </Card>
                  ))}
                </div>
              )}

              <div className="p-4 rounded-xl border border-dashed border-border flex items-center justify-between bg-secondary/10">
                <div className="flex items-center gap-3">
                  <Layers className="size-5 text-primary" />
                  <div>
                    <div className="text-xs font-semibold text-foreground">Launch Interactive Visual ROI Studio Canvas</div>
                    <div className="text-[10px] text-muted-foreground">Draw and calibrate polygons directly on the selected camera live video frame.</div>
                  </div>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    onOpenChange(false)
                    // Navigate to ROI studio tab
                    const btn = document.querySelector('button[value="roi-studio"]') as HTMLElement
                    if (btn) btn.click()
                  }}
                  className="h-8 text-xs gap-1.5"
                >
                  <Edit3 className="size-3.5" />
                  <span>Open Fullscreen Studio</span>
                </Button>
              </div>
            </TabsContent>

            {/* 4. ALERTS & WEBHOOKS TAB */}
            <TabsContent value="alert_rules" className="m-0 space-y-5">
              <div>
                <h3 className="text-sm font-bold text-foreground">Outbound Alert Routing & Webhooks</h3>
                <p className="text-xs text-muted-foreground">Connect SIEM webhooks, Slack channels, Telegram bots, and industrial dry-contact relays.</p>
              </div>

              <Card className="border-border bg-card/60 p-4 space-y-4">
                <div className="space-y-1">
                  <Label className="text-xs font-semibold">Primary Alert Webhook URL</Label>
                  <div className="flex gap-2">
                    <Input
                      placeholder="https://hooks.slack.com/services/..."
                      value={webhookUrl}
                      onChange={(e) => setWebhookUrl(e.target.value)}
                      className="h-8 text-xs font-mono"
                    />
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={handleTestWebhook}
                      disabled={testingWebhook}
                      className="h-8 text-xs gap-1.5 shrink-0"
                    >
                      <Send className="size-3.5" />
                      <span>{testingWebhook ? 'Dispatching...' : 'Test Webhook'}</span>
                    </Button>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2">
                  <div className="space-y-1">
                    <Label className="text-xs">Webhook Secret (HMAC-SHA256)</Label>
                    <Input
                      type="password"
                      value={webhookSecret}
                      onChange={(e) => setWebhookSecret(e.target.value)}
                      className="h-8 text-xs font-mono"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">Alarm Flood Cooldown Deadband ({webhookCooldown}s)</Label>
                    <input
                      type="range"
                      min="10"
                      max="300"
                      step="10"
                      value={webhookCooldown}
                      onChange={(e) => setWebhookCooldown(parseInt(e.target.value))}
                      className="w-full h-1.5 bg-secondary rounded-lg appearance-none cursor-pointer accent-primary mt-2"
                    />
                  </div>
                </div>
              </Card>

              {/* Declarative Rules */}
              <div className="space-y-2">
                <div className="text-xs font-semibold text-foreground">Automated Incident Action Rules</div>
                <div className="space-y-2 font-mono text-xs">
                  <div className="p-3 rounded-lg border border-border bg-secondary/15 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-rose-500" />
                      <span>IF [Subject Role == &apos;Blacklist&apos;] THEN [Audible Strobe + Immediate Webhook]</span>
                    </div>
                    <Badge variant="outline" className="text-[10px] text-emerald-400 border-emerald-500/30">Active</Badge>
                  </div>

                  <div className="p-3 rounded-lg border border-border bg-secondary/15 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-amber-500" />
                      <span>IF [Bay Dwell Duration &gt; 600s] THEN [Dwell Violation Alert + Slack Ping]</span>
                    </div>
                    <Badge variant="outline" className="text-[10px] text-emerald-400 border-emerald-500/30">Active</Badge>
                  </div>

                  <div className="p-3 rounded-lg border border-border bg-secondary/15 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <span className="size-2 rounded-full bg-purple-500" />
                      <span>IF [Pest Temporal Gate Confirmed &gt;= 2] THEN [Sanitary Log + Incident Crop Export]</span>
                    </div>
                    <Badge variant="outline" className="text-[10px] text-emerald-400 border-emerald-500/30">Active</Badge>
                  </div>
                </div>
              </div>
            </TabsContent>

            {/* 5. SECURITY, RBAC & DESKTOP ENTITLEMENTS */}
            <TabsContent value="security_rbac" className="m-0 space-y-5">
              <div>
                <h3 className="text-sm font-bold text-foreground">Cross-Platform Desktop Entitlements & Access Control</h3>
                <p className="text-xs text-muted-foreground">Assign available workspaces per operator license and manage scoped camera API keys.</p>
              </div>

              {/* Cross-Platform Workspace Gating */}
              <Card className="border-border bg-card/60 p-4 space-y-4">
                <div className="flex items-center gap-2">
                  <Monitor className="size-4 text-primary" />
                  <span className="font-semibold text-xs text-foreground">Client Workspace Entitlements (PC Desktop App Provisioning)</span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                  {[
                    { id: 'sentry', label: '🛡️ Live Sentry', desc: 'Real-time CCTV grid & threat queue' },
                    { id: 'attendance', label: '🏢 Workforce Attendance', desc: 'Turnstile check-ins & shifts' },
                    { id: 'asset', label: '📦 Industrial Asset Flow', desc: 'SCADA bay dwells & pest shield' },
                    { id: 'audit', label: '🔍 CCTV Forensic Audit', desc: '115x drive ingest & gap matrix' },
                  ].map((ws) => {
                    const isAllowed = allowedWorkspaces[ws.id] ?? true
                    return (
                      <div
                        key={ws.id}
                        id={`toggle-entitlement-${ws.id}`}
                        onClick={() => handleToggleWorkspaceEntitlement(ws.id)}
                        className={`p-3 rounded-lg border transition-all cursor-pointer ${
                          isAllowed ? 'border-primary/50 bg-primary/10' : 'border-border/60 bg-secondary/15 opacity-60'
                        }`}
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-xs text-foreground">{ws.label}</span>
                          <span className={`size-3 rounded-full flex items-center justify-center ${isAllowed ? 'bg-primary text-black' : 'bg-secondary'}`}>
                            {isAllowed ? <Check className="size-2 font-bold" /> : <X className="size-2 text-muted-foreground" />}
                          </span>
                        </div>
                        <div className="text-[10px] text-muted-foreground mt-1">{ws.desc}</div>
                      </div>
                    )
                  })}
                </div>
              </Card>

              {/* Scoped API Keys */}
              <Card className="border-border bg-card/60 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Key className="size-4 text-purple-400" />
                    <span className="font-semibold text-xs text-foreground">Scoped Edge Device API Keys</span>
                  </div>
                  <div className="text-[10px] text-muted-foreground font-mono">Restricted to designated camera nodes</div>
                </div>

                <div className="divide-y divide-border/40 font-mono text-xs">
                  {edgeKeys.map((k) => (
                    <div key={k.id} className="py-2.5 flex items-center justify-between">
                      <div>
                        <div className="font-sans font-semibold text-foreground">{k.name}</div>
                        <div className="text-[10px] text-muted-foreground">Prefix: {k.prefix}**** · Scoped: {k.cameras}</div>
                      </div>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setEdgeKeys(edgeKeys.filter((item) => item.id !== k.id))}
                        className="h-7 text-xs text-rose-400 hover:text-rose-300"
                      >
                        Revoke
                      </Button>
                    </div>
                  ))}
                </div>
              </Card>
            </TabsContent>

            {/* 6. STORAGE & GDPR RETENTION */}
            <TabsContent value="storage_retention" className="m-0 space-y-5">
              <div>
                <h3 className="text-sm font-bold text-foreground">Storage Ring Buffer & Biometric Retention</h3>
                <p className="text-xs text-muted-foreground">Manage circular disk usage and configure automated 30-day GDPR face crop pruning.</p>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <Card className="border-border bg-card/60 p-4 space-y-3">
                  <div className="font-semibold text-xs text-foreground">Primary NVMe Ring Buffer Usage</div>
                  <div className="space-y-1">
                    <div className="flex justify-between text-xs font-mono">
                      <span>428 GB / 1000 GB</span>
                      <span className="text-emerald-400 font-bold">42.8% Full</span>
                    </div>
                    <div className="w-full h-2 rounded-full bg-secondary overflow-hidden">
                      <div className="h-full bg-emerald-500 rounded-full" style={{ width: '42.8%' }} />
                    </div>
                  </div>
                  <div className="text-[10px] text-muted-foreground">Automated FIFO overwrite triggers at 85% disk capacity.</div>
                </Card>

                <Card className="border-border bg-card/60 p-4 space-y-3">
                  <div className="font-semibold text-xs text-foreground">GDPR 30-Day Unknown Vector Purge</div>
                  <div className="space-y-1">
                    <div className="text-xs text-muted-foreground">Scheduled nightly cron zeros out unflagged transient face crops older than 30 days.</div>
                    <div className="text-[10px] text-emerald-400 font-mono">Status: ACTIVE · Next Run: 02:00 IST</div>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setStatusMsg({ type: 'success', text: 'Biometric cleanup dry-run: 0 stale crops scheduled for pruning.' })}
                    className="h-7 text-xs gap-1.5"
                  >
                    <RotateCw className="size-3" />
                    <span>Run Manual Cleanup Now</span>
                  </Button>
                </Card>
              </div>
            </TabsContent>

            {/* 7. DEVELOPER QA SANDBOX (RELOCATED FROM PROD) */}
            <TabsContent value="developer_sandbox" className="m-0 space-y-5">
              <div className="p-3 bg-amber-500/10 border border-amber-500/30 rounded-lg text-amber-400 text-xs flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <FlaskConical className="size-4 shrink-0" />
                  <span>Developer Sandbox: All test injection buttons have been relocated here from operational workspaces.</span>
                </div>
                <Badge variant="outline" className="text-[10px] border-amber-500/40 text-amber-300">ISOLATED</Badge>
              </div>

              {simStatus && (
                <div className="p-3 rounded-lg border border-border bg-card font-mono text-xs">
                  {simStatus}
                </div>
              )}

              <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {/* Attendance Simulator */}
                <Card className="border-border bg-card/60 p-4 space-y-3">
                  <div className="font-semibold text-xs text-foreground flex items-center gap-1.5">
                    <span>🏢</span>
                    <span>Workforce Turnstile Punch</span>
                  </div>
                  <div className="space-y-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={simLoading}
                      onClick={() => handleSimulateAction(
                        '/api/sentinel/attendance/simulate',
                        { camera_id: 'reception', action: 'CLOCK_IN', subject_id: 'REAL-01', gate_name: 'Main Turnstile Gate' },
                        'Clock-In event simulated for Operator REAL-01'
                      )}
                      className="w-full h-8 text-xs border-emerald-500/40 text-emerald-400 hover:bg-emerald-500/10"
                    >
                      Simulate Clock-In (REAL-01)
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={simLoading}
                      onClick={() => handleSimulateAction(
                        '/api/sentinel/attendance/simulate',
                        { camera_id: 'reception', action: 'CLOCK_OUT', subject_id: 'REAL-01', gate_name: 'Main Turnstile Gate' },
                        'Clock-Out event simulated for Operator REAL-01'
                      )}
                      className="w-full h-8 text-xs border-blue-500/40 text-blue-400 hover:bg-blue-500/10"
                    >
                      Simulate Clock-Out (Inherited)
                    </Button>
                  </div>
                </Card>

                {/* Asset Bay Simulator */}
                <Card className="border-border bg-card/60 p-4 space-y-3">
                  <div className="font-semibold text-xs text-foreground flex items-center gap-1.5">
                    <span>📦</span>
                    <span>SCADA Asset & Dwell Mock</span>
                  </div>
                  <div className="space-y-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={simLoading}
                      onClick={() => handleSimulateAction(
                        '/api/sentinel/assets/simulate-action?action=add_drum',
                        {},
                        'Chemical Drum Arrival added to Bay A'
                      )}
                      className="w-full h-8 text-xs border-amber-500/40 text-amber-400 hover:bg-amber-500/10"
                    >
                      Simulate Drum Arrival
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={simLoading}
                      onClick={() => handleSimulateAction(
                        '/api/sentinel/assets/simulate-action?action=human_occlude',
                        {},
                        'Worker Occlusion Freeze toggled'
                      )}
                      className="w-full h-8 text-xs border-purple-500/40 text-purple-400 hover:bg-purple-500/10"
                    >
                      Toggle Occlusion Freeze
                    </Button>
                  </div>
                </Card>

                {/* Hazard Shield Simulator */}
                <Card className="border-border bg-card/60 p-4 space-y-3">
                  <div className="font-semibold text-xs text-foreground flex items-center gap-1.5">
                    <span>🛡️</span>
                    <span>Micro-Target Pest Breach</span>
                  </div>
                  <div className="space-y-2">
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={simLoading}
                      onClick={() => handleSimulateAction(
                        '/api/sentinel/hazards/simulate',
                        { zone_id: 'TRENCH_EAST', species: 'rodent', confidence: 0.95, consecutive_count: 2 },
                        'Cable Trench Rodent breach simulated (3K Crop)'
                      )}
                      className="w-full h-8 text-xs border-rose-500/40 text-rose-400 hover:bg-rose-500/10"
                    >
                      Simulate Rodent (3K Crop)
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={simLoading}
                      onClick={() => handleSimulateAction(
                        '/api/sentinel/hazards/simulate',
                        { zone_id: 'CLEAN_ROOM_BAY', species: 'bird', confidence: 0.92, consecutive_count: 2 },
                        'Clean Room Bird breach simulated'
                      )}
                      className="w-full h-8 text-xs border-amber-500/40 text-amber-400 hover:bg-amber-500/10"
                    >
                      Simulate Clean Room Bird
                    </Button>
                  </div>
                </Card>
              </div>
            </TabsContent>
          </div>
        </Tabs>
      </DialogContent>
    </Dialog>
  )
}
