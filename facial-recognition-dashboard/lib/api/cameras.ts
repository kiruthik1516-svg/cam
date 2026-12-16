import { authFetch, handleResponse, strOrEmpty, numOrZero, boolOrFalse } from './config';
import type { Camera, CameraConfigProfile } from '../types';

import { adaptCamera } from './adapters';

/** Lowest face-match score the recogniser accepts for the installed model (backend: LIVE_RECOGNITION_THRESHOLD). */
export const MIN_FACE_MATCH = 0.52

export const fetchCameras = async (): Promise<Camera[]> => {
  const response = await authFetch('/api/cameras')
  const raw = await handleResponse<any>(response)
  try {
    const arr = Array.isArray(raw) ? raw : raw?.cameras ?? []
    return arr
      .map((item: unknown) => {
        try {
          return adaptCamera(item)
        } catch (e) {
          console.error('adaptCamera failed:', e)
          return null
        }
      })
      .filter(Boolean) as Camera[]
  } catch (e) {
    console.error('fetchCameras adapter failed:', e)
    return []
  }
}

function adaptCameraConfig(raw: any): CameraConfigProfile {
  const qt = raw.quality_thresholds ?? raw.qualityThresholds
  const minQuality =
    typeof qt === 'object' && qt !== null && qt.min_quality !== undefined
      ? numOrZero(qt.min_quality)
      : numOrZero(raw.quality_threshold ?? raw.qualityThreshold ?? 42)
  const samplingFrac =
    typeof qt === 'object' && qt !== null && qt.sampling_rate_frac !== undefined
      ? Number(qt.sampling_rate_frac)
      : numOrZero(raw.sampling_rate ?? raw.samplingRate ?? 1)
  return {
    id: strOrEmpty(raw.id),
    cameraId: strOrEmpty(raw.camera_id ?? raw.cameraId),
    version: numOrZero(raw.version),
    detectionThreshold: numOrZero(raw.detection_threshold ?? raw.detectionThreshold ?? 0.55),
    // the recogniser never matches below MIN_FACE_MATCH, so show the value that is really applied
    recognitionThreshold: Math.max(MIN_FACE_MATCH, numOrZero(raw.recognition_threshold ?? raw.recognitionThreshold ?? MIN_FACE_MATCH)),
    qualityThreshold: minQuality,
    samplingRate: samplingFrac > 0 ? samplingFrac : 1,
    temporalWindow: numOrZero(raw.temporal_window ?? raw.temporalWindow ?? 3.0),
    isActive: boolOrFalse(raw.is_active ?? raw.isActive ?? true),
    createdAt: strOrEmpty(raw.created_at ?? raw.createdAt),
    updatedAt: strOrEmpty(raw.updated_at ?? raw.updatedAt) || undefined,
  }
}

export const fetchCameraConfig = async (cameraId: string): Promise<CameraConfigProfile> => {
  const response = await authFetch(`/api/cameras/${encodeURIComponent(cameraId)}/config`)
  const raw = await handleResponse<any>(response)
  try {
    return adaptCameraConfig(raw)
  } catch (e) {
    console.error('fetchCameraConfig adapt failed:', e)
    throw e
  }
}

export const saveCameraConfig = async (cameraId: string, config: Partial<CameraConfigProfile>): Promise<CameraConfigProfile> => {
  const qualityThresholds: Record<string, number> = {}
  if (config.qualityThreshold !== undefined) {
    qualityThresholds.min_quality = config.qualityThreshold
  }
  if (config.samplingRate !== undefined) {
    qualityThresholds.sampling_rate_frac = config.samplingRate
  }

  const response = await authFetch(`/api/cameras/${encodeURIComponent(cameraId)}/config`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      detection_threshold: config.detectionThreshold,
      recognition_threshold: config.recognitionThreshold,
      quality_thresholds: Object.keys(qualityThresholds).length > 0 ? qualityThresholds : undefined,
      sampling_rate: config.samplingRate !== undefined ? Math.max(1, Math.round(config.samplingRate)) : undefined,
      temporal_window: config.temporalWindow,
    }),
  })
  const raw = await handleResponse<any>(response)
  try {
    return adaptCameraConfig(raw)
  } catch (e) {
    console.error('saveCameraConfig adapt failed:', e)
    throw e
  }
}

export const rollbackCameraConfig = async (cameraId: string): Promise<CameraConfigProfile> => {
  const response = await authFetch(`/api/cameras/${encodeURIComponent(cameraId)}/config/rollback`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
  })
  const raw = await handleResponse<any>(response)
  return adaptCameraConfig(raw)
}

export const createCamera = async (data: {
  id: string
  name: string
  zone?: string
  ipAddress?: string
  rtspUrl?: string
}): Promise<Camera> => {
  const response = await authFetch('/api/cameras', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      id: data.id,
      name: data.name,
      zone: data.zone || 'General',
      ip_address: data.ipAddress || null,
      rtsp_url: data.rtspUrl || null,
    }),
  })
  const raw = await handleResponse<any>(response)
  return adaptCamera(raw)
}

export const updateCamera = async (
  id: string,
  data: {
    name?: string
    zone?: string
    ipAddress?: string
    rtspUrl?: string
    status?: 'online' | 'offline'
  }
): Promise<Camera> => {
  const response = await authFetch(`/api/cameras/${encodeURIComponent(id)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      name: data.name,
      zone: data.zone,
      ip_address: data.ipAddress,
      rtsp_url: data.rtspUrl,
      status: data.status,
    }),
  })
  const raw = await handleResponse<any>(response)
  return adaptCamera(raw)
}

export const deleteCamera = async (id: string): Promise<boolean> => {
  const response = await authFetch(`/api/cameras/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  })
  if (response.ok) {
    return true
  }
  const raw = await handleResponse<any>(response)
  return raw?.status === 'success'
}

export const testCameraStream = async (
  rtspUrl: string
): Promise<{ success: boolean; resolution?: string; latency_ms?: number; message: string }> => {
  const response = await authFetch('/api/cameras/test-stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ rtsp_url: rtspUrl }),
  })
  return handleResponse(response)
}
