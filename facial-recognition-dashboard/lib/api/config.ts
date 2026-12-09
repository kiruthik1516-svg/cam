import type { ProfileRole } from '../types';

/**
 * "same-origin" (NEXT_PUBLIC_API_URL / NEXT_PUBLIC_WS_URL) means: the API and WebSockets are served from the same
 * host and port as this page (a reverse proxy routes /api and /ws). The build then contains no host name at all,
 * so one image runs on any machine, domain or IP.
 */
export const SAME_ORIGIN_MODE = 'same-origin'
const RAW_API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:1223'
export const IS_SAME_ORIGIN = RAW_API_URL === SAME_ORIGIN_MODE

export const API_URL = IS_SAME_ORIGIN ? '' : RAW_API_URL

const RAW_WS_URL = process.env.NEXT_PUBLIC_WS_URL || 'ws://localhost:1223'
export const WS_URL = RAW_WS_URL === SAME_ORIGIN_MODE ? '' : RAW_WS_URL

/** Base of the WebSocket endpoints, e.g. "wss://host" (derived from the page address in same-origin mode). */
export function getWsBase(): string {
  if (WS_URL === '' && typeof window !== 'undefined') {
    return `${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}`
  }
  return WS_URL
}

export function getBackendUrl(path: string): string {
  if (path.startsWith('http')) return path
  const uri = path.startsWith('/') ? path : `/${path}`
  if (IS_SAME_ORIGIN) {
    // Browsers use the page's own origin. Server-side rendering has no page, so it talks to the backend directly.
    return typeof window === 'undefined'
      ? `${process.env.INTERNAL_BACKEND_URL || 'http://localhost:1223'}${uri}`
      : uri
  }
  const base = API_URL.endsWith('/') ? API_URL.slice(0, -1) : API_URL
  return `${base}${uri}`
}

export function apiUrl(path: string): string {
  if (path.startsWith('http')) return path
  if (typeof window !== 'undefined') {
    const isLocalhostBackend = API_URL.includes('localhost:1223') || API_URL.includes('127.0.0.1:1223')
    if (isLocalhostBackend) {
      return path.startsWith('/') ? path : `/${path}`
    }
  }
  return getBackendUrl(path)
}

const SESSION_KEYS = ['sentinel_token', 'sentinel_username', 'sentinel_role', 'sentinel_user_id', 'token']

/** The current session token (single storage key). */
export function getStoredToken(): string | null {
  if (typeof window === 'undefined') return null
  return localStorage.getItem('sentinel_token')
}

/** Remove every local copy of the session, including the legacy "token" key. */
export function clearStoredSession(): void {
  if (typeof window === 'undefined') return
  for (const key of SESSION_KEYS) localStorage.removeItem(key)
}

/**
 * URL for media loaded by <img>/<video>/<a> tags, which cannot send an Authorization header.
 * Same-origin requests also carry the HttpOnly session cookie; the ?token= fallback covers
 * deployments where the API is on another origin.
 */
export function mediaUrl(path: string): string {
  const url = apiUrl(path)
  const token = getStoredToken()
  if (!token) return url
  return `${url}${url.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`
}

export async function handleResponse<T>(res: Response): Promise<T> {
  if (res.status === 401 && typeof window !== 'undefined' && window.location.pathname !== '/login') {
    console.error("401 detected, redirecting to login...");
    window.location.assign('/login')
    // Wait a bit to prevent further execution while navigating
    await new Promise(r => setTimeout(r, 1000));
    throw new Error('Unauthorized')
  }
  
  if (!res.ok) {
    let msg = res.statusText
    try {
      const err = await res.json()
      if (err.detail) msg = err.detail
    } catch {
      // Ignore JSON parse errors for non-JSON responses
    }
    throw new Error(`API Error ${res.status}: ${msg}`)
  }
  return res.json()
}

export async function authFetch(path: string, options?: RequestInit): Promise<Response> {
  const token = getStoredToken()
  const headers = new Headers(options?.headers || {})
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  const reqOptions: RequestInit = {
    credentials: 'include',
    ...options,
    headers,
  }
  const targetUrl = apiUrl(path)
  try {
    const res = await fetch(targetUrl, reqOptions)
    if (res.status === 401 && typeof window !== 'undefined') {
      clearStoredSession()
      if (window.location.pathname !== '/login') {
        window.location.href = '/login'
      }
    }
    return res
  } catch (err: unknown) {
    // Single fast retry for transient socket congestion
    if (typeof window !== 'undefined') {
      try {
        await new Promise((r) => setTimeout(r, 200))
        return await fetch(targetUrl, reqOptions)
      } catch {
        // Fall through to error reporting
      }
    }
    const msg = err instanceof Error ? err.message : String(err)
    console.error(`authFetch network error for ${path}:`, msg)
    throw new Error(`Network request failed to ${targetUrl}: ${msg}`)
  }
}

export async function logout(): Promise<void> {
  try {
    await authFetch('/api/auth/logout', { method: 'POST' })
  } catch (err) {
    console.warn('Logout request warning:', err)
  } finally {
    if (typeof window !== 'undefined') {
      clearStoredSession()
      window.location.href = '/login'
    }
  }
}

const VALID_ROLES: ProfileRole[] = [
  'employee',
  'vip',
  'visitor',
  'blacklist',
  'watchlist',
]

export const AVATAR_TONES = [
  'sky',
  'amber',
  'rose',
  'violet',
  'emerald',
  'cyan',
  'orange',
  'indigo',
]

// ── Helper functions for safe data adaptation ──

export function strOrEmpty(v: unknown): string {
  if (v === null || v === undefined) return ''
  return String(v)
}

export function numOrZero(v: unknown): number {
  if (v === null || v === undefined) return 0
  const n = Number(v)
  return Number.isFinite(n) ? n : 0
}

export function boolOrFalse(v: unknown): boolean {
  return v === true || v === 'true' || v === 1 || v === '1'
}

export function scaleToPercent(v: unknown): number {
  const n = numOrZero(v)
  return Math.round(n * 100)
}

// ── Types used locally ──

export interface NodeHealthReport {
  nodeId: string
  hostname?: string
  status: string
  cpuPercent: number
  gpuPercent: number
  memoryPercent: number
  temperatureC?: number
  diskUsagePercent: number
  diskFreeMb: number
  cameraFps: number
  inferenceFps: number
  networkLatencyMs: number
  syncQueueLength: number
  eventBacklog: number
  recognitionLatencyMs: number
  runtimeMode: string
  frameSamplingRate: number
  syncBatchSize: number
  syncIntervalSeconds: number
  reportedAt: string
}

export interface VersionBundle {
  detectionModelVersion: string
  embeddingModelVersion: string
  galleryVersion: number
  thresholdVersion: number
  cameraConfigVersion: number
  algorithmVersion: string
  versionBundleHash: string
  isProductionReady: boolean
  createdAt: string
}

export const fetchNodeHealth = async (): Promise<NodeHealthReport[]> => {
  const response = await authFetch('/api/nodes/health')
  const raw = await handleResponse<any>(response)
  try {
    const arr = Array.isArray(raw) ? raw : raw?.nodes ?? []
    return arr
      .map((item: any) => {
        try {
          return {
            nodeId: strOrEmpty(item.node_id ?? item.nodeId),
            hostname: strOrEmpty(item.hostname) || undefined,
            status: strOrEmpty(item.status),
            cpuPercent: numOrZero(item.cpu_percent ?? item.cpuPercent),
            gpuPercent: numOrZero(item.gpu_percent ?? item.gpuPercent),
            memoryPercent: numOrZero(item.memory_percent ?? item.memoryPercent),
            temperatureC: numOrZero(item.temperature_c ?? item.temperatureC) || undefined,
            diskUsagePercent: numOrZero(item.disk_usage_percent ?? item.diskUsagePercent),
            diskFreeMb: numOrZero(item.disk_free_mb ?? item.diskFreeMb),
            cameraFps: numOrZero(item.camera_fps ?? item.cameraFps),
            inferenceFps: numOrZero(item.inference_fps ?? item.inferenceFps),
            networkLatencyMs: numOrZero(item.network_latency_ms ?? item.networkLatencyMs),
            syncQueueLength: numOrZero(item.sync_queue_length ?? item.syncQueueLength),
            eventBacklog: numOrZero(item.event_backlog ?? item.eventBacklog),
            recognitionLatencyMs: numOrZero(item.recognition_latency_ms ?? item.recognitionLatencyMs),
            runtimeMode: strOrEmpty(item.runtime_mode ?? item.runtimeMode),
            frameSamplingRate: numOrZero(item.frame_sampling_rate ?? item.frameSamplingRate),
            syncBatchSize: numOrZero(item.sync_batch_size ?? item.syncBatchSize),
            syncIntervalSeconds: numOrZero(item.sync_interval_seconds ?? item.syncIntervalSeconds),
            reportedAt: strOrEmpty(item.reported_at ?? item.reportedAt),
          }
        } catch (e) {
          console.error('adaptNodeHealth failed:', e)
          return null
        }
      })
      .filter(Boolean) as NodeHealthReport[]
  } catch (e) {
    console.error('fetchNodeHealth adapter failed:', e)
    return []
  }
}

export const fetchVersionBundle = async (): Promise<VersionBundle> => {
  const response = await authFetch('/api/system/version-bundle')
  const raw = await handleResponse<any>(response)
  try {
    return {
      detectionModelVersion: strOrEmpty(raw.detection_model_version ?? raw.detectionModelVersion),
      embeddingModelVersion: strOrEmpty(raw.embedding_model_version ?? raw.embeddingModelVersion),
      galleryVersion: numOrZero(raw.gallery_version ?? raw.galleryVersion),
      thresholdVersion: numOrZero(raw.threshold_version ?? raw.thresholdVersion),
      cameraConfigVersion: numOrZero(raw.camera_config_version ?? raw.cameraConfigVersion),
      algorithmVersion: strOrEmpty(raw.algorithm_version ?? raw.algorithmVersion),
      versionBundleHash: strOrEmpty(raw.version_bundle_hash ?? raw.versionBundleHash),
      isProductionReady: boolOrFalse(raw.is_production_ready ?? raw.isProductionReady),
      createdAt: strOrEmpty(raw.created_at ?? raw.createdAt),
    }
  } catch (e) {
    console.error('fetchVersionBundle adapt failed:', e)
    throw e
  }
}

export async function getCameraStreamTicket(cameraId: string): Promise<string | null> {
  try {
    const res = await authFetch(`/api/cameras/${encodeURIComponent(cameraId)}/stream-ticket`, {
      method: 'POST',
    })
    if (res.ok) {
      const data = await res.json()
      return data.ticket || null
    }
  } catch (e) {
    console.warn(`Failed to acquire stream ticket for camera ${cameraId}:`, e)
  }
  return null
}

export function getCameraStreamUrl(cameraId: string, ticket?: string | null): string {
  if (ticket) {
    return apiUrl(`/api/cameras/${encodeURIComponent(cameraId)}/stream?ticket=${encodeURIComponent(ticket)}`)
  }
  return mediaUrl(`/api/cameras/${encodeURIComponent(cameraId)}/stream`)
}

export function getCameraSnapshotUrl(cameraId: string, ticket?: string | null): string {
  if (ticket) {
    return apiUrl(`/api/cameras/${encodeURIComponent(cameraId)}/stream/snapshot?ticket=${encodeURIComponent(ticket)}`)
  }
  return mediaUrl(`/api/cameras/${encodeURIComponent(cameraId)}/stream/snapshot`)
}

export function hashString(s: string): number {
  let h = 0
  for (let i = 0; i < s.length; i++) {
    h = (h << 5) - h + s.charCodeAt(i)
    h |= 0
  }
  return Math.abs(h)
}

export function isValidProfileRole(v: unknown): v is ProfileRole {
  return typeof v === 'string' && VALID_ROLES.includes(v as ProfileRole)
}

export function normalizeRole(raw: unknown, fallback: ProfileRole = 'visitor'): ProfileRole {
  if (isValidProfileRole(raw)) return raw
  if (raw === 'unknown') return fallback
  return fallback
}
