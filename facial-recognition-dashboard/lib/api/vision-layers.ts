import { authFetch, handleResponse } from './config'

export interface VisionDetectorLayer {
  id: string
  name: string
  description: string
  category: 'safety' | 'hazard' | 'logistics' | 'compliance' | 'perimeter' | 'custom'
  target: 'person_crop' | 'full_frame' | 'polygon_zone'
  model_path: string
  labels: string[]
  confidence_threshold: number
  frame_stride: number
  /** Master switch. */
  enabled: boolean
  /** Runs on live camera streams (only when the master switch is on). */
  enabled_live?: boolean
  /** Runs during archive / CCTV footage ingestion (only when the master switch is on). */
  enabled_archive?: boolean
  is_builtin: boolean
  /** Server-side: whether the model weights for this layer are installed. */
  model_available?: boolean
  model_file?: string | null
  /** Server-side: whether the live/archive pipelines actually call this layer. */
  pipeline_connected?: boolean
}

export interface PpeDetectorStatus {
  model_loaded: boolean
  model_file: string | null
  model_items: string[]
  model_negative_items: string[]
  confidence_threshold: number
  helmet_color_heuristic: boolean
  vest_color_heuristic: boolean
}

export interface CameraRoiZone {
  zone_id: string
  name: string
  zone_type: string
  camera_id: string
}

export const fetchPpeStatus = async (): Promise<PpeDetectorStatus> => {
  const res = await authFetch('/api/vision-layers/status/ppe')
  return handleResponse<PpeDetectorStatus>(res)
}

export const fetchCameraRoiZones = async (cameraId: string): Promise<CameraRoiZone[]> => {
  const res = await authFetch(`/api/sentinel/zones/${encodeURIComponent(cameraId)}`)
  return handleResponse<CameraRoiZone[]>(res)
}

export interface VisionPolicyRule {
  id: string
  name: string
  description: string
  camera_ids: string[]
  zone_ids: string[]
  rule_type: 'REQUIRED_OBJECTS' | 'PROHIBITED_OBJECTS' | 'HAZARD_PRESENCE'
  target_detector?: string | null
  required_labels: string[]
  prohibited_labels: string[]
  hazard_labels: string[]
  severity: 'critical' | 'high' | 'medium' | 'low'
  cooldown_sec: number
  enabled: boolean
}

export const fetchVisionLayers = async (): Promise<VisionDetectorLayer[]> => {
  const res = await authFetch('/api/vision-layers')
  return handleResponse<VisionDetectorLayer[]>(res)
}

export const updateVisionLayer = async (
  detectorId: string,
  updates: Partial<Pick<VisionDetectorLayer, 'enabled' | 'enabled_live' | 'enabled_archive' | 'confidence_threshold' | 'frame_stride' | 'labels'>>
): Promise<any> => {
  const res = await authFetch(`/api/vision-layers/${encodeURIComponent(detectorId)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(updates),
  })
  return handleResponse<any>(res)
}

export const registerVisionLayer = async (spec: Omit<VisionDetectorLayer, 'is_builtin'>): Promise<any> => {
  const res = await authFetch('/api/vision-layers', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(spec),
  })
  return handleResponse<any>(res)
}

export const deleteVisionLayer = async (detectorId: string): Promise<any> => {
  const res = await authFetch(`/api/vision-layers/${encodeURIComponent(detectorId)}`, {
    method: 'DELETE',
  })
  return handleResponse<any>(res)
}

export const fetchVisionRules = async (): Promise<VisionPolicyRule[]> => {
  const res = await authFetch('/api/vision-layers/rules/all')
  return handleResponse<VisionPolicyRule[]>(res)
}

export const upsertVisionRule = async (rule: VisionPolicyRule): Promise<any> => {
  const res = await authFetch('/api/vision-layers/rules', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(rule),
  })
  return handleResponse<any>(res)
}

export const deleteVisionRule = async (ruleId: string): Promise<any> => {
  const res = await authFetch(`/api/vision-layers/rules/${encodeURIComponent(ruleId)}`, {
    method: 'DELETE',
  })
  return handleResponse<any>(res)
}

export interface VisionRuntimeStatus {
  gpu_enabled: boolean
  cuda_available: boolean
  openvino_devices: string[]
  active_execution_backend: string
  models_installed: { id: string; model_path: string }[]
  models_missing: { id: string; model_path: string }[]
}

export const fetchVisionRuntimeStatus = async (): Promise<VisionRuntimeStatus> => {
  const res = await authFetch('/api/vision-layers/status/runtime')
  return handleResponse<VisionRuntimeStatus>(res)
}
