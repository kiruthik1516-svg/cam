'use client'

import React, { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { formatTime } from '@/lib/format'
import { authFetch } from '@/lib/api/config'
import { sentinelJson } from '@/lib/api/sentinel'
import { queryKeys } from '@/lib/query-keys'
import { useCurrentUser } from '@/lib/auth-context'
import { FeedErrorNotice } from '../shared'
import { DataFreshness } from '../data-freshness'
import {
  Users,
  UserCheck,
  Clock,
  Download,
  RotateCw,
  LogOut,
  LogIn,
  Search,
  CheckCircle2,
  Calendar,
  Layers,
  ArrowRight,
  FlaskConical,
  ShieldCheck,
} from 'lucide-react'
import { WidgetBoundary } from '@/components/ui/widget-boundary'

interface RosterItem {
  session_id: string
  subject_id: string
  operator_name: string
  department: string
  camera_id: string
  clock_in_time: string
  clock_out_time: string | null
  duration_minutes: number
  status: string
  attribution_tier: string
  biometric_confidence: number | null
}

interface AttendanceSummary {
  date_str: string
  currently_on_site: number
  total_clocked_in_today: number
  total_completed_shifts_today: number
  roster: RosterItem[]
}

const TIER_BADGES: Record<string, { label: string; className: string }> = {
  DIRECT_MATCH: { label: 'Direct Biometric', className: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30' },
  TRAJECTORY_ASSISTED: { label: 'Trajectory-Assisted', className: 'bg-blue-500/15 text-blue-400 border-blue-500/30' },
  TRACK_INHERITED: { label: 'Track-Inherited', className: 'bg-purple-500/15 text-purple-400 border-purple-500/30' },
  UNVERIFIED: { label: 'Unverified', className: 'bg-rose-500/15 text-rose-400 border-rose-500/30' }
}

export function AttendanceTab() {
  const { canEdit } = useCurrentUser()
  const queryClient = useQueryClient()
  const [attendanceView, setAttendanceView] = useState<'live' | 'archive'>('live')
  const [showSimulator, setShowSimulator] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [simulatedSubject, setSimulatedSubject] = useState('REAL-01')
  const [statusMessage, setStatusMessage] = useState<string | null>(null)

  // Live roster. No push channel for tripwire clock-ins, so a fixed poll stays
  // (the 'sentinel' prefix is also invalidated by attendance mutations below).
  const {
    data,
    isLoading: loading,
    isError,
    isFetching,
    refetch: refetchToday,
    dataUpdatedAt: todayUpdatedAt,
  } = useQuery<AttendanceSummary>({
    queryKey: queryKeys.sentinel.attendanceToday(),
    queryFn: () => sentinelJson<AttendanceSummary>('/api/sentinel/attendance/today'),
    refetchInterval: 5000,
  })
  /** Failed with nothing to show: headcount is UNKNOWN, not 0. */
  const unavailable = isError && !data
  const stale = isError && !!data

  // Archive shifts from telemetry sessions (loaded once, refreshed on demand).
  const {
    data: archiveSessions = [],
    isError: archiveError,
    refetch: refetchArchive,
  } = useQuery<RosterItem[]>({
    queryKey: queryKeys.sentinel.attendanceArchive(),
    queryFn: async () => {
      const sessions = await sentinelJson<any[]>('/api/sentinel/sessions?session_type=WORKFORCE_ATTENDANCE&limit=100')
      return sessions.map((s) => ({
        session_id: s.id,
        subject_id: s.matched_operator_id || `SUBJ-${s.day}`,
        operator_name: s.matched_operator_id ? `Operator ${s.matched_operator_id}` : `Worker Day-${String(s.day).padStart(2, '0')}`,
        department: 'Operations',
        camera_id: s.camera_id || 'reception',
        clock_in_time: formatTime(s.start_time),
        clock_out_time: s.end_time ? formatTime(s.end_time) : null,
        duration_minutes: Math.max(1, Math.round((s.duration_sec || s.duration_seconds || 60) / 60)),
        status: 'COMPLETED',
        attribution_tier: s.attribution_tier || 'DIRECT_MATCH',
        biometric_confidence: s.biometric_confidence || 0.85,
      }))
    },
  })

  // Enrolled staff count. Unknown stays unknown (previously defaulted to a made-up 52).
  const { data: sentinelStats } = useQuery<{ total_profiles?: number }>({
    queryKey: queryKeys.sentinel.stats(),
    queryFn: () => sentinelJson<{ total_profiles?: number }>('/api/sentinel/stats'),
  })
  const totalStaff = typeof sentinelStats?.total_profiles === 'number' ? sentinelStats.total_profiles : null

  const refreshAll = () => {
    void refetchToday()
    void refetchArchive()
  }

  const handleExportCsv = async () => {
    try {
      const res = await authFetch('/api/sentinel/attendance/export')
      if (!res.ok) {
        setStatusMessage(`Export failed (${res.status})`)
        return
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `sentinel_attendance_${new Date().toISOString().slice(0, 10)}.csv`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    } catch {
      setStatusMessage('Network error exporting CSV.')
    }
  }

  // Simulate Clock In / Clock Out
  const handleSimulateClock = async (action: 'CLOCK_IN' | 'CLOCK_OUT') => {
    try {
      const payload = {
        camera_id: 'reception',
        action: action,
        subject_id: simulatedSubject,
        attribution_tier: action === 'CLOCK_OUT' ? 'TRACK_INHERITED' : 'DIRECT_MATCH',
        biometric_confidence: 0.82,
        gate_name: 'Main Turnstile Gate'
      }

      const res = await authFetch('/api/sentinel/attendance/clock', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload)
      })

      if (res.ok) {
        setStatusMessage(`Successfully recorded ${action} for ${simulatedSubject}!`)
        void queryClient.invalidateQueries({ queryKey: queryKeys.sentinel.all })
      } else {
        setStatusMessage(`Failed to record ${action}.`)
      }
    } catch (err) {
      console.error('Simulate error:', err)
      setStatusMessage('Network error recording clock event.')
    }
  }

  const activeRosterList = attendanceView === 'live' ? (data?.roster || []) : archiveSessions
  const filteredRoster = activeRosterList.filter((item) => {
    if (!searchQuery) return true
    const q = searchQuery.toLowerCase()
    return (
      item.operator_name.toLowerCase().includes(q) ||
      item.subject_id.toLowerCase().includes(q) ||
      item.department.toLowerCase().includes(q)
    )
  })

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-2xl font-bold tracking-tight">Workforce Attendance & Shifts</h2>
            <Badge variant="outline" className="bg-primary/10 text-primary border-primary/20">
              Live Tripwire Sync
            </Badge>
            <DataFreshness updatedAt={todayUpdatedAt} intervalMs={5000} failed={isError} />
          </div>
          <p className="text-sm text-muted-foreground mt-1">
            Signed hysteresis tripwire entry/exit tracking with exit track identity inheritance and loitering suppression.
          </p>
        </div>

        <div className="flex items-center gap-2">
          {canEdit && (
            <Button
              variant={showSimulator ? "secondary" : "outline"}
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
            onClick={refreshAll}
            className="gap-2"
          >
            <RotateCw className={cn('size-4', isFetching && 'animate-spin')} />
            <span>Refresh</span>
          </Button>

          <Button
            size="sm"
            onClick={handleExportCsv}
            className="gap-2 bg-gradient-to-r from-blue-600 to-blue-700 text-white hover:from-blue-500 hover:to-blue-600"
          >
            <Download className="size-4" />
            <span>Export CSV</span>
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
          title="Attendance data unavailable"
          description="Headcount and roster are unknown, not zero. Retrying automatically."
          onRetry={() => void refetchToday()}
          retrying={isFetching}
        />
      )}
      {stale && (
        <FeedErrorNotice
          title="Showing last known attendance"
          description="The latest refresh failed, so the headcount may be out of date."
          onRetry={() => void refetchToday()}
          retrying={isFetching}
        />
      )}

      {/* KPI Cards */}
      <WidgetBoundary name="Attendance summary tiles" render={() => (
      <>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Currently On-Site</div>
            <div className={cn('text-3xl font-bold mt-1', unavailable ? 'text-muted-foreground' : 'text-emerald-400')}>
              {unavailable ? '—' : (data?.currently_on_site ?? '—')}
            </div>
            <div className="text-[10px] text-emerald-400 mt-1 flex items-center gap-1">
              <span className="size-2 rounded-full bg-emerald-400 animate-pulse" /> Live Active Headcount
            </div>
          </Card>

          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Today Total Sign-Ins</div>
            <div className="text-3xl font-bold mt-1 text-foreground">{data?.total_clocked_in_today ?? '—'}</div>
            <div className="text-[10px] text-muted-foreground mt-1">Unique entries logged</div>
          </Card>

          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Completed Shifts</div>
            <div className="text-3xl font-bold mt-1 text-blue-400">{data?.total_completed_shifts_today ?? '—'}</div>
            <div className="text-[10px] text-blue-400 mt-1">Paired exit departures</div>
          </Card>

          <Card className="border-border bg-card/60 backdrop-blur-sm p-4">
            <div className="text-[11px] text-muted-foreground uppercase font-semibold">Registered Staff</div>
            <div className="text-3xl font-bold mt-1 text-foreground">{totalStaff ?? '—'}</div>
            <div className="text-[10px] text-muted-foreground mt-1">Enrolled Operator Profiles</div>
          </Card>
        </div>
      </>
      )} />

      {/* Simulation Sandbox Drawer (collapsible) */}
      {showSimulator && (
        <Card className="border-border/60 bg-secondary/15 p-3 animate-in fade-in-50">
          <div className="flex flex-col md:flex-row items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-foreground flex items-center gap-1">
                <FlaskConical className="size-3.5 text-primary" /> Tripwire Gate Simulator:
              </span>
              <select
                value={simulatedSubject}
                onChange={(e) => setSimulatedSubject(e.target.value)}
                className="h-8 text-xs rounded-md border border-input bg-background px-2"
              >
                <option value="REAL-01">Operator REAL-01 (Frontal Anchor)</option>
                <option value="REAL-02">Operator REAL-02</option>
                <option value="REAL-19">Operator REAL-19</option>
                <option value="REAL-25">Operator REAL-25</option>
                <option value="UNKNOWN_PERSON_99">Visitor (Unknown Person)</option>
              </select>
            </div>

            <div className="flex items-center gap-2">
              <Button
                size="sm"
                onClick={() => handleSimulateClock('CLOCK_IN')}
                className="h-8 gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-xs"
              >
                <LogIn className="size-3.5" />
                <span>Simulate Clock-In</span>
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => handleSimulateClock('CLOCK_OUT')}
                className="h-8 gap-1.5 border-blue-500/40 text-blue-400 hover:bg-blue-500/10 text-xs"
              >
                <LogOut className="size-3.5" />
                <span>Simulate Clock-Out (Inherited)</span>
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* Roster View Switcher & Search Bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-center gap-1 rounded-lg border border-border bg-muted/40 p-1">
          <button
            type="button"
            onClick={() => setAttendanceView('live')}
            className={cn(
              "px-3 py-1 text-xs font-semibold rounded-md transition-all flex items-center gap-1.5",
              attendanceView === 'live' ? "bg-background text-foreground shadow-sm font-bold" : "text-muted-foreground hover:text-foreground"
            )}
          >
            <span className={cn("size-2 rounded-full", attendanceView === 'live' ? "bg-emerald-500 animate-pulse" : "bg-muted-foreground/40")} />
            <span>Live Turnstile Today ({data ? data.roster?.length ?? 0 : '—'})</span>
          </button>
          <button
            type="button"
            onClick={() => setAttendanceView('archive')}
            className={cn(
              "px-3 py-1 text-xs font-semibold rounded-md transition-all flex items-center gap-1.5",
              attendanceView === 'archive' ? "bg-background text-foreground shadow-sm font-bold" : "text-muted-foreground hover:text-foreground"
            )}
          >
            <Calendar className="size-3.5" />
            <span>30-Day Master Shifts Archive ({archiveSessions.length})</span>
          </button>
        </div>

        <div className="relative w-full sm:w-64">
          <Search className="absolute left-2.5 top-2.5 size-3.5 text-muted-foreground" />
          <Input
            placeholder="Search operator or department..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="h-8 pl-8 text-xs"
          />
        </div>
      </div>

      {/* Roster Table */}
      <WidgetBoundary name="Attendance roster" render={() => (
      <>
        <Card className="border-border bg-card/60 backdrop-blur-sm overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-xs text-left">
              <thead className="bg-secondary/40 text-muted-foreground uppercase font-semibold border-b border-border/60">
                <tr>
                  <th className="p-3">Operator</th>
                  <th className="p-3">Department</th>
                  <th className="p-3">Clock-In</th>
                  <th className="p-3">Clock-Out</th>
                  <th className="p-3">Duration</th>
                  <th className="p-3">Status</th>
                  <th className="p-3">Attribution Tier</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {loading ? (
                  <tr>
                    <td colSpan={7} className="text-center py-8 text-muted-foreground">Loading attendance roster...</td>
                  </tr>
                ) : (attendanceView === 'live' ? unavailable : archiveError && archiveSessions.length === 0) ? (
                  <tr>
                    <td colSpan={7} className="text-center py-8 text-muted-foreground">Attendance records unavailable.</td>
                  </tr>
                ) : filteredRoster.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="text-center py-8 text-muted-foreground">No attendance records logged today yet. Use the simulator above to log an entry.</td>
                  </tr>
                ) : (
                  filteredRoster.map((item) => {
                    const tier = TIER_BADGES[item.attribution_tier] || TIER_BADGES['UNVERIFIED']
                    const isOnSite = item.status === 'ON_SITE'

                    return (
                      <tr key={item.session_id} className="hover:bg-secondary/20 transition-colors">
                        <td className="p-3 font-medium text-foreground">
                          <div>{item.operator_name}</div>
                          <div className="text-[10px] text-muted-foreground font-mono">{item.subject_id}</div>
                        </td>
                        <td className="p-3 text-muted-foreground">{item.department}</td>
                        <td className="p-3 font-mono font-medium">{item.clock_in_time}</td>
                        <td className="p-3 font-mono">
                          {item.clock_out_time || <span className="text-emerald-400 italic">Active On-Site</span>}
                        </td>
                        <td className="p-3 font-mono">
                          {isOnSite ? 'In Progress' : `${item.duration_minutes} min`}
                        </td>
                        <td className="p-3">
                          <Badge
                            variant="outline"
                            className={`text-[10px] py-0 h-4 border ${
                              isOnSite
                                ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                                : 'bg-blue-500/15 text-blue-400 border-blue-500/30'
                            }`}
                          >
                            {isOnSite ? 'On Site' : 'Departed'}
                          </Badge>
                        </td>
                        <td className="p-3">
                          <Badge variant="outline" className={`text-[10px] py-0 h-4 border ${tier.className}`}>
                            {tier.label}
                          </Badge>
                        </td>
                      </tr>
                    )
                  })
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
