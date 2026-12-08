'use client'

import React, { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { mediaUrl } from '@/lib/api/config'
import { sentinelJson } from '@/lib/api/sentinel'
import { queryKeys } from '@/lib/query-keys'
import { FeedErrorNotice } from '../shared'
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import {
  ShieldCheck,
  Search,
  Filter,
  Layers,
  ChevronDown,
  ChevronRight,
  UserCheck,
  AlertTriangle,
  FileCheck2,
  Calendar,
  Clock,
  ExternalLink,
  Eye
} from 'lucide-react'
import { WidgetBoundary } from '@/components/ui/widget-boundary'

interface TelemetryAtom {
  id: string
  session_id: string
  zone_id: string
  timestamp: string
  interaction_type: string
  active_hand: string | null
  min_wrist_distance_px: number
  normalization_branch: string
  reach_threshold_used: number
}

interface EventEvidence {
  id: string
  session_id: string
  evidence_type: string
  file_path: string
  file_name: string
  file_size_bytes: number
  sha256_hash: string | null
  view_type: string | null
  face_quality_score: number | null
}

interface TelemetrySession {
  id: string
  camera_id: string
  session_type: string
  day: number
  start_time: string
  end_time: string
  duration_sec: number
  total_actions: number
  primary_target: string
  all_targets_operated: string | null
  is_compound: boolean
  severity: string
  matched_operator_id: string | null
  biometric_confidence: number | null
  attribution_tier: string
  atoms: TelemetryAtom[]
  evidence: EventEvidence[]
}

const TIER_BADGES: Record<string, { label: string; className: string }> = {
  DIRECT_MATCH: { label: 'Direct Biometric Match', className: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30' },
  TRAJECTORY_ASSISTED: { label: 'Trajectory-Assisted', className: 'bg-blue-500/15 text-blue-400 border-blue-500/30' },
  UNVERIFIED: { label: 'Unverified Operator', className: 'bg-rose-500/15 text-rose-400 border-rose-500/30' }
}

interface PlatformStats {
  total_sessions: number
  total_atoms: number
  total_evidence: number
  compound_sessions: number
  attribution_breakdown: Record<string, number>
  zone_interaction_breakdown: Record<string, number>
}

export function OperationalVisitsTab() {
  const [selectedDay, setSelectedDay] = useState<number | 'ALL'>('ALL')
  const [selectedSessionType, setSelectedSessionType] = useState<string>('ALL')
  const [selectedTier, setSelectedTier] = useState<string>('ALL')
  const [compoundOnly, setCompoundOnly] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [expandedSessionId, setExpandedSessionId] = useState<string | null>(null)
  const [previewEvidence, setPreviewEvidence] = useState<EventEvidence | null>(null)

  // No push channel for telemetry sessions, so both queries keep a fixed poll.
  const { data: stats } = useQuery<PlatformStats>({
    queryKey: queryKeys.sentinel.stats(),
    queryFn: () => sentinelJson<PlatformStats>('/api/sentinel/stats'),
    refetchInterval: 5000,
  })

  const sessionFilters = {
    day: selectedDay,
    sessionType: selectedSessionType,
    tier: selectedTier,
    compoundOnly,
  }
  const {
    data: sessionsData,
    isLoading: loading,
    isError,
    isFetching,
    refetch,
  } = useQuery<TelemetrySession[]>({
    queryKey: queryKeys.sentinel.sessions(sessionFilters),
    queryFn: () => {
      let url = '/api/sentinel/sessions?limit=300'
      if (selectedDay !== 'ALL') url += `&day=${selectedDay}`
      if (selectedSessionType !== 'ALL') url += `&session_type=${encodeURIComponent(selectedSessionType)}`
      if (selectedTier !== 'ALL') url += `&attribution_tier=${selectedTier}`
      if (compoundOnly) url += `&is_compound=true`
      return sentinelJson<TelemetrySession[]>(url)
    },
    refetchInterval: 5000,
  })
  const sessions = useMemo(() => sessionsData ?? [], [sessionsData])
  /** Failed with nothing to show: "no visits" would be a false statement. */
  const unavailable = isError && !sessionsData
  const stale = isError && !!sessionsData

  // Filtered by search query
  const filteredSessions = sessions.filter((s) => {
    if (!searchQuery) return true
    const q = searchQuery.toLowerCase()
    return (
      s.id.toLowerCase().includes(q) ||
      s.primary_target.toLowerCase().includes(q) ||
      (s.matched_operator_id && s.matched_operator_id.toLowerCase().includes(q))
    )
  })

  // Dynamic KPI computation: DB aggregated totals when unfiltered, or filtered set
  const isFiltered = selectedDay !== 'ALL' || selectedTier !== 'ALL' || compoundOnly || searchQuery.trim().length > 0
  const totalVisitsCount = isFiltered ? filteredSessions.length : (stats?.total_sessions ?? sessions.length)
  const atomsCount = isFiltered
    ? filteredSessions.reduce((acc, s) => acc + (s.atoms?.length || 0), 0)
    : (stats?.total_atoms ?? sessions.reduce((acc, s) => acc + (s.atoms?.length || 0), 0))
  const directMatchesCount = isFiltered
    ? filteredSessions.filter((s) => s.attribution_tier === 'DIRECT_MATCH').length
    : (stats?.attribution_breakdown?.DIRECT_MATCH ?? filteredSessions.filter((s) => s.attribution_tier === 'DIRECT_MATCH').length)
  const trajectoryAssistedCount = isFiltered
    ? filteredSessions.filter((s) => s.attribution_tier === 'TRAJECTORY_ASSISTED').length
    : (stats?.attribution_breakdown?.TRAJECTORY_ASSISTED ?? filteredSessions.filter((s) => s.attribution_tier === 'TRAJECTORY_ASSISTED').length)
  const freshCropsCount = isFiltered
    ? filteredSessions.reduce((acc, s) => acc + (s.evidence?.length || 0), 0)
    : (stats?.total_evidence ?? sessions.reduce((acc, s) => acc + (s.evidence?.length || 0), 0))

  const directPct = totalVisitsCount > 0 ? ((directMatchesCount / totalVisitsCount) * 100).toFixed(1) : '0.0'
  const trajectoryPct = totalVisitsCount > 0 ? ((trajectoryAssistedCount / totalVisitsCount) * 100).toFixed(1) : '0.0'

  return (
    <div className="space-y-6">
      {/* Top Banner / KPIs */}
      <WidgetBoundary name="Visit summary tiles" render={() => (
      <>
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Total Visits</div>
            <div className="text-2xl font-bold mt-1 text-foreground">{totalVisitsCount}</div>
            <div className="text-[10px] text-emerald-400 mt-1">100% Calibrated Parity</div>
          </Card>
          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Micro-Atoms</div>
            <div className="text-2xl font-bold mt-1 text-foreground">{atomsCount}</div>
            <div className="text-[10px] text-muted-foreground mt-1">Physical contacts logged</div>
          </Card>
          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Direct Matches</div>
            <div className="text-2xl font-bold mt-1 text-emerald-400">{directMatchesCount}</div>
            <div className="text-[10px] text-emerald-400 mt-1">{directPct}% Confident Biometrics</div>
          </Card>
          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Trajectory-Assisted</div>
            <div className="text-2xl font-bold mt-1 text-blue-400">{trajectoryAssistedCount}</div>
            <div className="text-[10px] text-blue-400 mt-1">{trajectoryPct}% Spatial Continuity</div>
          </Card>
          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Fresh Face Crops</div>
            <div className="text-2xl font-bold mt-1 text-foreground">{freshCropsCount}</div>
            <div className="text-[10px] text-muted-foreground mt-1">Clean unannotated crops</div>
          </Card>
        </div>
      </>
      )} />

      {/* Control Bar: Filters & Search */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-secondary/20 rounded-xl border border-border/60">
        <div className="flex items-center gap-2 flex-wrap">
          {/* Day selector */}
          <select
            value={selectedDay}
            onChange={(e) => setSelectedDay(e.target.value === 'ALL' ? 'ALL' : Number(e.target.value))}
            className="h-8 text-xs rounded-md border border-input bg-background px-2.5"
          >
            <option value="ALL">All 30 Days</option>
            {Array.from({ length: 30 }, (_, i) => i + 1).map((d) => (
              <option key={d} value={d}>Day {String(d).padStart(2, '0')}</option>
            ))}
          </select>

          {/* Session Type */}
          <select
            value={selectedSessionType}
            onChange={(e) => setSelectedSessionType(e.target.value)}
            className="h-8 text-xs rounded-md border border-input bg-background px-2.5"
          >
            <option value="ALL">All Incident Types</option>
            <option value="EQUIPMENT_OPERATION">Actuator / Equipment</option>
            <option value="ASSET_INVENTORY_FLOW">Asset Flow / Bays</option>
            <option value="WORKFORCE_ATTENDANCE">Attendance Gate</option>
            <option value="ENVIRONMENTAL_HAZARD">Hazard Shield</option>
            <option value="SAFETY_POLICY_ALERT">Safety / PPE Rules</option>
          </select>

          {/* Attribution Tier */}
          <select
            value={selectedTier}
            onChange={(e) => setSelectedTier(e.target.value)}
            className="h-8 text-xs rounded-md border border-input bg-background px-2.5"
          >
            <option value="ALL">All Attribution Tiers</option>
            <option value="DIRECT_MATCH">Direct Match (Sim &ge; 0.60)</option>
            <option value="TRAJECTORY_ASSISTED">Trajectory Assisted (Sim &ge; 0.45)</option>
            <option value="UNVERIFIED">Unverified Operator</option>
          </select>

          {/* Compound Filter */}
          <Button
            size="sm"
            variant={compoundOnly ? 'default' : 'outline'}
            onClick={() => setCompoundOnly(!compoundOnly)}
            className="h-8 text-xs gap-1.5"
          >
            <Layers className="size-3.5" />
            <span>Compound Only ({compoundOnly ? 'Active' : 'Off'})</span>
          </Button>
        </div>

        {/* Search Input */}
        <div className="relative w-64">
          <Search className="absolute left-2.5 top-2.5 size-3.5 text-muted-foreground" />
          <Input
            placeholder="Search visit, operator, target..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="h-8 pl-8 text-xs"
          />
        </div>
      </div>

      {unavailable && (
        <FeedErrorNotice
          title="Operational visits unavailable"
          description="The list and totals are unknown, not empty. Retrying automatically."
          onRetry={() => void refetch()}
          retrying={isFetching}
        />
      )}
      {stale && (
        <FeedErrorNotice
          title="Showing last known visits"
          description="The latest refresh failed, so new visits may be missing."
          onRetry={() => void refetch()}
          retrying={isFetching}
        />
      )}

      {/* Visits List */}
      <WidgetBoundary name="Visits list" render={() => (
      <>
        <div className="space-y-3">
          {loading ? (
            <div className="text-center py-12 text-sm text-muted-foreground">Loading operational visits...</div>
          ) : unavailable ? null : filteredSessions.length === 0 ? (
            <div className="text-center py-12 text-sm text-muted-foreground">No visits match current filters.</div>
          ) : (
            filteredSessions.map((session) => {
              const isExpanded = expandedSessionId === session.id
              const tierConfig = TIER_BADGES[session.attribution_tier] || TIER_BADGES['UNVERIFIED']
              const faceCrop = session.evidence?.find((e) => e.evidence_type === 'FRESH_FACE_CROP')
              const snapshot = session.evidence?.find((e) => e.evidence_type === 'CLEAN_SNAPSHOT')

              return (
                <Card key={session.id} className="border-border bg-card/60 backdrop-blur-sm overflow-hidden transition-all">
                  <div
                    onClick={() => setExpandedSessionId(isExpanded ? null : session.id)}
                    className="p-4 flex flex-col md:flex-row md:items-center justify-between gap-4 cursor-pointer hover:bg-secondary/10 transition-colors"
                  >
                    {/* Left: Thumbnail & Session Info */}
                    <div className="flex items-center gap-4">
                      {/* Face Crop Thumbnail */}
                      <div className="size-14 rounded-lg bg-slate-900 border border-border/80 overflow-hidden flex items-center justify-center shrink-0">
                        {faceCrop ? (
                          <img
                            src={mediaUrl(`/api/sentinel/evidence/${encodeURIComponent(faceCrop.id)}/file`)}
                            alt="Face Crop"
                            className="size-full object-cover"
                            onError={(e) => { (e.target as HTMLElement).style.display = 'none' }}
                          />
                        ) : (
                          <UserCheck className="size-6 text-muted-foreground/40" />
                        )}
                      </div>

                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-bold text-sm text-foreground">{session.id}</span>
                          <Badge variant="outline" className={`text-[10px] py-0 h-4 border ${tierConfig.className}`}>
                            {tierConfig.label}
                          </Badge>
                          {session.is_compound && (
                            <Badge variant="outline" className="text-[10px] py-0 h-4 border-amber-500/30 text-amber-400 bg-amber-500/10">
                              Compound ({session.total_actions} actions)
                            </Badge>
                          )}
                        </div>

                        <div className="text-xs font-semibold text-foreground/90 mt-1">
                          {session.primary_target}
                        </div>

                        <div className="flex items-center gap-3 text-[11px] text-muted-foreground mt-1">
                          <span className="flex items-center gap-1 font-mono">
                            <Calendar className="size-3" /> Day {String(session.day).padStart(2, '0')}
                          </span>
                          <span className="flex items-center gap-1 font-mono">
                            <Clock className="size-3" /> {session.start_time.split(' ')[1] || session.start_time}
                          </span>
                          <span>Duration: {session.duration_sec.toFixed(1)}s</span>
                        </div>
                      </div>
                    </div>

                    {/* Right: Operator Attribution & Expand */}
                    <div className="flex items-center gap-4">
                      <div className="text-right">
                        <div className="text-xs font-medium text-foreground">
                          {session.matched_operator_id || 'Unidentified'}
                        </div>
                        <div className="text-[10px] text-muted-foreground font-mono">
                          {session.biometric_confidence ? `Score: ${(session.biometric_confidence * 100).toFixed(1)}%` : 'No score'}
                        </div>
                      </div>

                      <div className="size-8 rounded-full bg-secondary/50 flex items-center justify-center text-muted-foreground">
                        {isExpanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
                      </div>
                    </div>
                  </div>

                  {/* Expanded Details: 1:N Sub-Incident Atoms & Clean Snapshot */}
                  {isExpanded && (
                    <div className="px-4 pb-4 pt-1 border-t border-border/40 bg-secondary/5 space-y-4">
                      {/* Sub-Incident Atoms */}
                      <div>
                        <div className="text-xs font-semibold text-foreground mb-2 flex items-center gap-1.5">
                          <Layers className="size-3.5 text-primary" />
                          <span>Telemetry Atoms ({session.atoms?.length || 0} Micro-Interactions)</span>
                        </div>

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                          {session.atoms?.map((atom) => (
                            <div key={atom.id} className="p-2.5 rounded-lg border border-border/60 bg-background/50 text-xs space-y-1">
                              <div className="flex items-center justify-between">
                                <span className="font-mono font-medium text-primary">{atom.id}</span>
                                <Badge variant="outline" className="text-[9px] h-3.5 px-1.5">
                                  {atom.interaction_type}
                                </Badge>
                              </div>
                              <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                                <span>Zone: {atom.zone_id}</span>
                                <span>Hand: {atom.active_hand || 'BOTH'}</span>
                              </div>
                              <div className="flex items-center justify-between text-[10px] text-muted-foreground font-mono">
                                <span>Dist: {atom.min_wrist_distance_px.toFixed(1)}px</span>
                                <span>Scale: {atom.normalization_branch}</span>
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>

                      {/* Evidence Gallery */}
                      {session.evidence && session.evidence.length > 0 && (
                        <div>
                          <div className="text-xs font-semibold text-foreground mb-2 flex items-center gap-1.5">
                            <Eye className="size-3.5 text-emerald-400" />
                            <span>Forensic Evidence ({session.evidence.length} Records with SHA-256 Hashes)</span>
                          </div>

                          <div className="flex items-center gap-3 overflow-x-auto pb-1">
                            {session.evidence.map((ev) => (
                              <div
                                key={ev.id}
                                onClick={() => setPreviewEvidence(ev)}
                                className="w-36 p-2 rounded-lg border border-border bg-background cursor-pointer hover:border-primary transition-all shrink-0"
                              >
                                <div className="w-full aspect-[4/3] bg-slate-900 rounded overflow-hidden flex items-center justify-center">
                                  <img
                                    src={mediaUrl(`/api/sentinel/evidence/${encodeURIComponent(ev.id)}/file`)}
                                    alt={ev.file_name}
                                    className="size-full object-cover"
                                  />
                                </div>
                                <div className="mt-1.5 truncate text-[10px] font-medium text-foreground">
                                  {ev.file_name}
                                </div>
                                <div className="text-[9px] text-muted-foreground font-mono truncate">
                                  SHA: {ev.sha256_hash ? ev.sha256_hash.substring(0, 10) : 'none'}...
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </Card>
              )
            })
          )}
        </div>
      </>
      )} />

      {/* Evidence Preview Modal */}
      {previewEvidence && (
        <div
          className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
          onClick={() => setPreviewEvidence(null)}
        >
          <div
            className="max-w-3xl w-full bg-card border border-border rounded-xl overflow-hidden shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="p-3 border-b border-border flex items-center justify-between">
              <div>
                <div className="font-semibold text-sm">{previewEvidence.file_name}</div>
                <div className="text-[10px] text-muted-foreground font-mono">
                  SHA-256: {previewEvidence.sha256_hash || 'Uncomputed'}
                </div>
              </div>
              <Button size="sm" variant="ghost" onClick={() => setPreviewEvidence(null)}>✕</Button>
            </div>
            <div className="p-4 bg-slate-950 flex items-center justify-center max-h-[70vh] overflow-hidden">
              <img
                src={mediaUrl(`/api/sentinel/evidence/${encodeURIComponent(previewEvidence.id)}/file`)}
                alt="Evidence Preview"
                className="max-h-[65vh] w-auto object-contain rounded"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
