import { apiUrl, authFetch, handleResponse } from './config';
import type { FaceLog, Alert, UnknownCapture, UnregisteredSubject, ProfileRole, CameraEpisode } from '../types';

import { adaptFaceLog, adaptAlert, adaptUnknownCapture, adaptUnregisteredSubject } from './adapters';

export const fetchCameraEpisodes = async (
  limit: number = 100,
  source?: string,
  batchId?: string,
  cameraId?: string,
  profileId?: string,
  gapThreshold: number = 45.0,
  minDwell: number = 0.0,
  minConfidence: number = 0.0,
  hideTransientNoise?: boolean,
): Promise<CameraEpisode[]> => {
  let qs = `?limit=${encodeURIComponent(String(limit))}&gap_threshold=${encodeURIComponent(String(gapThreshold))}`
  if (source) qs += `&source=${encodeURIComponent(source)}`
  if (batchId) qs += `&batch_id=${encodeURIComponent(batchId)}`
  if (cameraId) qs += `&camera_id=${encodeURIComponent(cameraId)}`
  if (profileId) qs += `&profile_id=${encodeURIComponent(profileId)}`
  if (minDwell > 0) qs += `&min_dwell=${encodeURIComponent(String(minDwell))}`
  if (minConfidence > 0) qs += `&min_confidence=${encodeURIComponent(String(minConfidence))}`
  if (hideTransientNoise !== undefined) qs += `&hide_transient_noise=${encodeURIComponent(String(hideTransientNoise))}`
  const response = await authFetch(`/api/logs/episodes${qs}`)
  const raw = await handleResponse<any>(response)
  try {
    const arr = Array.isArray(raw) ? raw : raw?.episodes ?? []
    return arr.map((item: any) => ({
      id: String(item.id),
      cameraId: String(item.camera_id),
      cameraName: String(item.camera_name),
      zone: item.zone ? String(item.zone) : undefined,
      subjectId: item.subject_id ? String(item.subject_id) : null,
      subjectName: String(item.subject_name || 'Unidentified'),
      role: item.role ? String(item.role) : 'visitor',
      status: (item.status as any) || 'unknown',
      inTime: String(item.in_time),
      outTime: String(item.out_time),
      dwellSeconds: Number(item.dwell_seconds || 0),
      detectionCount: Number(item.detection_count || 1),
      peakConfidence: Number(item.peak_confidence || 0),
      livenessScore: Number(item.liveness_score || 0),
      inFaceImage: item.in_face_image ? String(item.in_face_image) : null,
      outFaceImage: item.out_face_image ? String(item.out_face_image) : null,
      direction: String(item.direction || 'Stationary / Present'),
      source: (item.source as any) || 'live',
      batchId: item.batch_id ? String(item.batch_id) : null,
      snapshotTone: String(item.snapshot_tone || 'cyan'),
      isActive: Boolean(item.is_active),
      nextCameraId: item.next_camera_id ? String(item.next_camera_id) : null,
      nextCameraName: item.next_camera_name ? String(item.next_camera_name) : null,
      transitSeconds: item.transit_seconds != null ? Number(item.transit_seconds) : null,
      detectionIds: Array.isArray(item.detection_ids) ? item.detection_ids.map(String) : [],
    }))
  } catch (e) {
    console.error('fetchCameraEpisodes failed:', e)
    return []
  }
}

export const fetchFaceLogs = async (
  limit: number = 100,
  offset: number = 0,
  source?: string,
  batchId?: string,
): Promise<FaceLog[]> => {
  let qs = `?limit=${encodeURIComponent(String(limit))}&offset=${encodeURIComponent(String(offset))}`
  if (source) qs += `&source=${encodeURIComponent(source)}`
  if (batchId) qs += `&batch_id=${encodeURIComponent(batchId)}`
  const response = await authFetch(`/api/logs${qs}`)
  const raw = await handleResponse<any>(response)
  try {
    const arr = Array.isArray(raw) ? raw : raw?.logs ?? []
    return arr
      .map((item: unknown) => {
        try {
          return adaptFaceLog(item)
        } catch (e) {
          console.error('adaptFaceLog failed:', e)
          return null
        }
      })
      .filter(Boolean) as FaceLog[]
  } catch (e) {
    console.error('fetchFaceLogs adapter failed:', e)
    return []
  }
}

export interface AlertFilters {
  /** Only these severities. Applied server-side BEFORE `limit`. */
  severity?: Alert['severity'][]
  /** false = only open alerts, true = only acknowledged. */
  acknowledged?: boolean
}

export interface AlertsPage {
  alerts: Alert[]
  /** Alerts matching the filters, ignoring `limit`. null when the server did not say. */
  total: number | null
}

export const fetchAlertsPage = async (
  limit: number = 50,
  source?: string,
  batchId?: string,
  filters: AlertFilters = {},
  offset: number = 0,
): Promise<AlertsPage> => {
  let qs = `?limit=${encodeURIComponent(String(limit))}`
  if (offset > 0) qs += `&offset=${encodeURIComponent(String(offset))}`
  if (source) qs += `&source=${encodeURIComponent(source)}`
  if (batchId) qs += `&batch_id=${encodeURIComponent(batchId)}`
  if (filters.severity?.length) qs += `&severity=${encodeURIComponent(filters.severity.join(','))}`
  if (filters.acknowledged !== undefined) qs += `&acknowledged=${filters.acknowledged ? 'true' : 'false'}`
  const response = await authFetch(`/api/alerts${qs}`)
  const totalHeader = response.headers.get('X-Total-Count')
  const total = totalHeader !== null && totalHeader !== '' && !Number.isNaN(Number(totalHeader)) ? Number(totalHeader) : null
  const raw = await handleResponse<any>(response)
  try {
    const arr = Array.isArray(raw) ? raw : raw?.alerts ?? []
    const alerts = arr
      .map((item: unknown) => {
        try {
          return adaptAlert(item)
        } catch (e) {
          console.error('adaptAlert failed:', e)
          return null
        }
      })
      .filter(Boolean) as Alert[]
    return { alerts, total }
  } catch (e) {
    console.error('fetchAlerts adapter failed:', e)
    return { alerts: [], total: null }
  }
}

export const fetchAlerts = async (
  limit: number = 50,
  source?: string,
  batchId?: string,
  filters: AlertFilters = {},
): Promise<Alert[]> => (await fetchAlertsPage(limit, source, batchId, filters)).alerts

export const acknowledgeAlert = async (
  alertId: string,
  acknowledged: boolean = true,
): Promise<Alert> => {
  const response = await authFetch(
    apiUrl(`/api/alerts/${encodeURIComponent(alertId)}/acknowledge`),
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ acknowledged }),
    },
  )
  const raw = await handleResponse<any>(response)
  try {
    return adaptAlert(raw)
  } catch (e) {
    console.error('acknowledgeAlert adapt failed:', e)
    return adaptAlert({ id: alertId, acknowledged })
  }
}

export const fetchUnknownCaptures = async (): Promise<UnknownCapture[]> => {
  const logs = await fetchFaceLogs(100)
  try {
    return logs
      .filter((log) => log.status === 'unknown')
      .map((log) => {
        try {
          return adaptUnknownCapture({
            ...log,
            snapshot_tone: log.snapshotTone,
          })
        } catch {
          return null
        }
      })
      .filter(Boolean) as UnknownCapture[]
  } catch (e) {
    console.error('fetchUnknownCaptures adapt failed:', e)
    return []
  }
}

export interface UnregisteredPageParams {
  mode?: string
  camera?: string
  minSightings?: number
  minQuality?: number
  search?: string
  activeModelOnly?: boolean
  sortBy?: 'newest' | 'sightings' | 'quality'
  limit?: number
  offset?: number
}

export interface UnregisteredPageResult {
  subjects: UnregisteredSubject[]
  totalCount: number
  availableCameras: string[]
}

export const fetchUnregisteredSubjectsPage = async (
  opts: UnregisteredPageParams = {},
): Promise<UnregisteredPageResult> => {
  const params = new URLSearchParams()
  if (opts.mode) params.set('mode', opts.mode)
  if (opts.camera) params.set('camera', opts.camera)
  if (opts.minSightings && opts.minSightings > 1) params.set('min_sightings', String(opts.minSightings))
  if (opts.minQuality && opts.minQuality > 0) params.set('min_quality', String(opts.minQuality))
  if (opts.search?.trim()) params.set('search', opts.search.trim())
  if (opts.activeModelOnly) params.set('active_model_only', 'true')
  if (opts.sortBy) params.set('sort_by', opts.sortBy)
  if (opts.limit) params.set('limit', String(opts.limit))
  if (opts.offset) params.set('offset', String(opts.offset))

  const qs = params.toString()
  const url = qs ? `/api/unregistered-subjects?${qs}` : '/api/unregistered-subjects'
  const response = await authFetch(url)
  const totalHeader = response.headers.get('X-Total-Count')
  const camsHeader = response.headers.get('X-Available-Cameras')
  const raw = await handleResponse<any>(response)
  const arr = Array.isArray(raw) ? raw : []
  const subjects = arr
    .map((item: unknown) => {
      try {
        return adaptUnregisteredSubject(item)
      } catch (e) {
        console.error('adaptUnregisteredSubject failed:', e)
        return null
      }
    })
    .filter(Boolean) as UnregisteredSubject[]

  return {
    subjects,
    totalCount: totalHeader ? Number(totalHeader) || subjects.length : subjects.length,
    availableCameras: camsHeader
      ? camsHeader.split(',').map((s) => s.trim()).filter(Boolean)
      : [],
  }
}

export const fetchUnregisteredSubjects = async (mode?: string): Promise<UnregisteredSubject[]> => {
  const res = await fetchUnregisteredSubjectsPage({ mode })
  return res.subjects
}

export const bulkMergeUnregisteredSubjects = async (
  targetId: string,
  sourceIds: string[],
): Promise<void> => {
  const response = await authFetch('/api/unregistered-subjects/bulk-merge', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ target_id: targetId, source_ids: sourceIds }),
  })
  await handleResponse<any>(response)
}

export interface BulkDeleteUnregisteredPayload {
  subject_ids?: string[]
  purge_noise?: boolean
  purge_legacy?: boolean
  max_sightings?: number
  max_quality?: number | null
  older_than_days?: number | null
  mode?: string | null
  dry_run?: boolean
}

export interface BulkDeleteUnregisteredResult {
  dry_run: boolean
  matched_count: number
  deleted_count: number
}

export const bulkDeleteUnregisteredSubjects = async (
  payload: BulkDeleteUnregisteredPayload,
): Promise<BulkDeleteUnregisteredResult> => {
  const response = await authFetch('/api/unregistered-subjects/bulk-delete', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return handleResponse<BulkDeleteUnregisteredResult>(response)
}

export const assignUnregisteredSubject = async (
  id: string,
  profileId: string,
  detectionIds?: string[]
): Promise<void> => {
  const response = await authFetch(`/api/unregistered-subjects/${encodeURIComponent(id)}/assign`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ profileId, detectionIds }),
  })
  await handleResponse<any>(response)
}

export const deleteUnregisteredEvent = async (subjectId: string, eventId: string): Promise<void> => {
  const response = await authFetch(`/api/unregistered-subjects/${encodeURIComponent(subjectId)}/events/${encodeURIComponent(eventId)}`, {
    method: 'DELETE',
  })
  await handleResponse<any>(response)
}

export const deleteUnregisteredSubject = async (id: string): Promise<void> => {
  const response = await authFetch(`/api/unregistered-subjects/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  })
  await handleResponse<any>(response)
}

export const mergeUnregisteredSubjects = async (id: string, sourceId: string): Promise<void> => {
  const response = await authFetch(`/api/unregistered-subjects/${encodeURIComponent(id)}/merge`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sourceId }),
  })
  await handleResponse<any>(response)
}

export const registerUnregisteredSubject = async (
  id: string,
  { name, role, department }: { name: string; role: ProfileRole; department?: string },
): Promise<void> => {
  const response = await authFetch(`/api/unregistered-subjects/${encodeURIComponent(id)}/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, role, department }),
  })
  await handleResponse<unknown>(response)
}

export const renameUnregisteredSubject = async (id: string, name: string): Promise<void> => {
  const response = await authFetch(`/api/unregistered-subjects/${encodeURIComponent(id)}/rename`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  })
  await handleResponse<any>(response)
}

export const transferSightings = async (
  detectionIds: string[],
  targetSubjectId: string,
): Promise<{ status: string; transferred_count: number; target_type: string; target_name: string }> => {
  const response = await authFetch('/api/unregistered-subjects/transfer-sightings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      detection_ids: detectionIds,
      target_subject_id: targetSubjectId,
    }),
  })
  return handleResponse<{ status: string; transferred_count: number; target_type: string; target_name: string }>(response)
}

// ---------------------------------------------------------------------------
// Smart suggestions
// ---------------------------------------------------------------------------

export interface SubjectSuggestionEntry {
  id: string
  display_name: string
  capture_count: number
  thumbnail: string | null
}

export interface ProfileSuggestionEntry {
  id: string
  name: string
  role: string
  department: string
}

export interface AssignSuggestion {
  id: string
  subject: SubjectSuggestionEntry
  profile: ProfileSuggestionEntry
  similarity: number
  action: 'assign'
  confidence: 'high' | 'medium'
  model_version: string | null
}

export interface MergeSuggestion {
  id: string
  keep: SubjectSuggestionEntry
  drop: SubjectSuggestionEntry
  similarity: number
  /** 'merge' = high confidence same person; 'review' = needs human check */
  action: 'merge' | 'review'
  model_version: string | null
}

export interface SuggestionsSummary {
  active_subjects_scanned: number
  active_model_version?: string
  active_model_subjects_count?: number
  legacy_subjects_count?: number
  single_sighting_count?: number
  total_assign_candidates: number
  total_merge_candidates: number
  high_confidence_assign_count: number
  high_confidence_merge_count: number
}

export interface SuggestionsResponse {
  assign_suggestions: AssignSuggestion[]
  merge_suggestions: MergeSuggestion[]
  summary: SuggestionsSummary
}

export interface BatchMergeResult {
  merged_count: number
  pairs: Array<{
    keep_id: string
    keep_name: string
    drop_id: string
    drop_name: string
    similarity: number
  }>
}

export interface BatchAssignResult {
  assigned_count: number
  items: Array<{
    subject_id: string
    subject_name: string
    profile_id: string
    profile_name: string
    similarity: number
  }>
}

const EMPTY_SUGGESTIONS: SuggestionsResponse = {
  assign_suggestions: [],
  merge_suggestions: [],
  summary: {
    active_subjects_scanned: 0,
    active_model_subjects_count: 0,
    legacy_subjects_count: 0,
    single_sighting_count: 0,
    total_assign_candidates: 0,
    total_merge_candidates: 0,
    high_confidence_assign_count: 0,
    high_confidence_merge_count: 0,
  },
}

export const fetchSubjectSuggestions = async (
  mode?: string,
  limit = 30,
  minSimilarity: number | null = null,
  activeModelOnly = false,
): Promise<SuggestionsResponse> => {
  const params = new URLSearchParams({
    limit: String(limit),
  })
  if (minSimilarity !== null) params.set('min_similarity', String(minSimilarity))
  if (mode) params.set('mode', mode)
  if (activeModelOnly) params.set('active_model_only', 'true')
  const response = await authFetch(`/api/unregistered-subjects/suggestions?${params}`)
  const raw = await handleResponse<Partial<SuggestionsResponse>>(response)
  if (!raw || typeof raw !== 'object') return EMPTY_SUGGESTIONS
  return {
    assign_suggestions: Array.isArray(raw.assign_suggestions) ? raw.assign_suggestions : [],
    merge_suggestions: Array.isArray(raw.merge_suggestions) ? raw.merge_suggestions : [],
    summary: raw.summary ?? EMPTY_SUGGESTIONS.summary,
  }
}

export const batchAssignUnregisteredSubjects = async (opts: {
  min_confidence?: 'high' | 'medium'
  min_similarity?: number | null
  mode?: string
  active_model_only?: boolean
  max_assigns?: number
} = {}): Promise<BatchAssignResult> => {
  const response = await authFetch('/api/unregistered-subjects/suggestions/batch-assign', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      min_confidence: opts.min_confidence ?? 'high',
      min_similarity: opts.min_similarity ?? null,
      mode: opts.mode || null,
      active_model_only: opts.active_model_only ?? false,
      max_assigns: opts.max_assigns ?? 100,
    }),
  })
  return handleResponse<BatchAssignResult>(response)
}

export const batchMergeUnregisteredSubjects = async (
  minSimilarity: number | null = null,
  mode?: string,
  maxMerges = 100,
): Promise<BatchMergeResult> => {
  const response = await authFetch('/api/unregistered-subjects/suggestions/batch-merge', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      min_similarity: minSimilarity,
      mode: mode || null,
      max_merges: maxMerges,
    }),
  })
  return handleResponse<BatchMergeResult>(response)
}

