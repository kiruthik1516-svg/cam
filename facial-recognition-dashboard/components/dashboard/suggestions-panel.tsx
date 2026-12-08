'use client'

/**
 * SuggestionsPanel
 * ─────────────────
 * Auto-surfaces actionable vector suggestions for unregistered face clusters:
 *   1. Assign to Enrolled Profile ("Looks like <Employee> (74%+)")
 *   2. Merge Duplicate Unknown Clusters ("<Person A> ≈ <Person B> (85%)")
 *   3. One-click Batch Merge for high-confidence duplicates (>= 80%)
 */

import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  assignUnregisteredSubject,
  batchAssignUnregisteredSubjects,
  batchMergeUnregisteredSubjects,
  fetchSubjectSuggestions,
  mergeUnregisteredSubjects,
  type AssignSuggestion,
  type MergeSuggestion,
  type SubjectSuggestionEntry,
} from '@/lib/api/logs'
import { useCurrentUser } from '@/lib/auth-context'
import { FaceTile } from '@/components/dashboard/shared'
import { Card } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { cn } from '@/lib/utils'
import {
  Sparkles,
  GitMerge,
  UserCheck,
  X,
  ChevronDown,
  ChevronUp,
  Loader2,
  RefreshCw,
  ArrowRight,
  Zap,
} from 'lucide-react'

type PendingConfirm =
  | { kind: 'assign'; item: AssignSuggestion }
  | { kind: 'merge'; item: MergeSuggestion }
  | { kind: 'batch-assign' }
  | { kind: 'batch-merge' }

function SubjectMiniCard({
  entry,
  compact,
}: {
  entry: SubjectSuggestionEntry
  compact?: boolean
}) {
  const shortName = entry.display_name.replace('Unknown Person ', 'Person ')
  return (
    <div className={cn('flex flex-col items-center gap-1', compact ? 'w-16' : 'w-20')}>
      <FaceTile
        image={entry.thumbnail}
        tone="rose"
        size={compact ? 'md' : 'lg'}
        className={cn(compact ? 'size-11' : 'size-14', 'rounded-xl border border-border/60')}
      />
      <span
        className="text-[10px] font-mono text-foreground leading-tight truncate w-full text-center"
        title={entry.display_name}
      >
        {shortName}
      </span>
      <span className="text-[9px] text-muted-foreground">
        {entry.capture_count}x
      </span>
    </div>
  )
}

/** Preview of the pairs visible in this panel that a batch action will (at least) include. */
function PairList({ lines }: { lines: string[] }) {
  const shown = lines.slice(0, 8)
  return (
    <div className="max-h-48 overflow-y-auto rounded-md border border-border/60 bg-muted/20 p-2 font-mono text-xs">
      {shown.length === 0 ? (
        <p className="text-muted-foreground">No pairs listed in this panel; the server decides the final set.</p>
      ) : (
        <ul className="space-y-1">
          {shown.map((line) => (
            <li key={line} className="truncate" title={line}>
              {line}
            </li>
          ))}
        </ul>
      )}
      {lines.length > shown.length && (
        <p className="mt-1.5 text-muted-foreground">…and {lines.length - shown.length} more</p>
      )}
    </div>
  )
}

function SimilarityMeter({ value }: { value: number }) {
  const pct = Math.round(value * 100)
  const colour =
    value >= 0.80
      ? 'bg-emerald-500'
      : value >= 0.72
        ? 'bg-amber-400'
        : 'bg-sky-400'
  const textTone =
    value >= 0.80
      ? 'text-emerald-400'
      : value >= 0.72
        ? 'text-amber-400'
        : 'text-sky-400'
  return (
    <div className="flex flex-col items-center gap-0.5 w-12 shrink-0">
      <span className={cn('text-xs font-bold num', textTone)}>{pct}%</span>
      <div className="w-full h-1.5 rounded-full bg-muted/60 overflow-hidden">
        <div className={cn('h-full rounded-full transition-all', colour)} style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

function AssignSuggestionRow({
  item,
  compact,
  busy,
  canEdit,
  onAssign,
  onDismiss,
}: {
  item: AssignSuggestion
  compact?: boolean
  busy: boolean
  canEdit: boolean
  onAssign: () => void
  onDismiss: () => void
}) {
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-cyan-500/25 bg-card/60 p-2.5 hover:border-cyan-500/45 transition-colors">
      <div className="flex items-center gap-2.5">
        <SubjectMiniCard entry={item.subject} compact={compact} />
        <div className="flex flex-col items-center gap-1 shrink-0">
          <ArrowRight className="size-3.5 text-cyan-400" />
          <SimilarityMeter value={item.similarity} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 flex-wrap">
            <Badge
              variant="outline"
              className="text-[9px] uppercase tracking-wider border-cyan-500/40 bg-cyan-500/10 text-cyan-400"
            >
              Match Profile
            </Badge>
            <Badge variant="outline" className="text-[9px] capitalize">
              {item.profile.role}
            </Badge>
          </div>
          <p className="mt-1 text-xs font-semibold text-foreground truncate" title={item.profile.name}>
            {item.profile.name}
          </p>
          {item.profile.department && (
            <p className="text-[10px] text-muted-foreground truncate">{item.profile.department}</p>
          )}
        </div>
      </div>

      <div className="flex items-center gap-1.5">
        <Button
          size="xs"
          variant="outline"
          className="flex-1 h-7 gap-1 text-[11px] border-cyan-500/40 text-cyan-400 hover:bg-cyan-500/10"
          disabled={busy || !canEdit}
          title={!canEdit ? 'Requires Operator or Admin role' : `Assign ${item.subject.display_name} to ${item.profile.name}`}
          onClick={onAssign}
        >
          {busy ? <Loader2 className="size-3 animate-spin" /> : <UserCheck className="size-3" />}
          <span className="truncate">Assign to {item.profile.name}</span>
        </Button>
        <Button
          size="xs"
          variant="ghost"
          className="h-7 w-7 p-0 text-muted-foreground hover:text-destructive shrink-0"
          onClick={onDismiss}
          title="Dismiss suggestion"
          aria-label="Dismiss suggestion"
        >
          <X className="size-3" />
        </Button>
      </div>
    </div>
  )
}

function MergeSuggestionRow({
  item,
  compact,
  busy,
  canEdit,
  onMerge,
  onDismiss,
}: {
  item: MergeSuggestion
  compact?: boolean
  busy: boolean
  canEdit: boolean
  onMerge: () => void
  onDismiss: () => void
}) {
  const highConf = item.action === 'merge'
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border/70 bg-card/60 p-2.5 hover:border-emerald-500/40 transition-colors">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <SubjectMiniCard entry={item.keep} compact={compact} />
          <div className="flex flex-col items-center gap-1 shrink-0">
            <GitMerge className="size-3.5 text-emerald-400" />
            <SimilarityMeter value={item.similarity} />
          </div>
          <SubjectMiniCard entry={item.drop} compact={compact} />
        </div>
        <Badge
          variant="outline"
          className={cn(
            'text-[9px] font-bold uppercase tracking-wider shrink-0 self-start',
            highConf
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-400'
              : 'border-amber-400/40 bg-amber-400/10 text-amber-400',
          )}
        >
          {highConf ? 'Merge' : 'Review'}
        </Badge>
      </div>

      <div className="flex items-center gap-1.5">
        <Button
          size="xs"
          variant="outline"
          className="flex-1 h-7 gap-1 text-[11px] border-emerald-500/40 text-emerald-400 hover:bg-emerald-500/10"
          disabled={busy || !canEdit}
          title={!canEdit ? 'Requires Operator or Admin role' : `Merge ${item.drop.display_name} into ${item.keep.display_name}`}
          onClick={onMerge}
        >
          {busy ? <Loader2 className="size-3 animate-spin" /> : <GitMerge className="size-3" />}
          <span className="truncate">
            Merge into {item.keep.display_name.replace('Unknown Person ', 'P')}
          </span>
        </Button>
        <Button
          size="xs"
          variant="ghost"
          className="h-7 w-7 p-0 text-muted-foreground hover:text-destructive shrink-0"
          onClick={onDismiss}
          title="Dismiss suggestion"
          aria-label="Dismiss suggestion"
        >
          <X className="size-3" />
        </Button>
      </div>
    </div>
  )
}

export function SuggestionsPanel({
  mode,
  compact = false,
}: {
  mode?: string
  compact?: boolean
}) {
  const { canEdit } = useCurrentUser()
  const queryClient = useQueryClient()
  const [collapsed, setCollapsed] = useState(false)
  const [filter, setFilter] = useState<'all' | 'assign' | 'merge'>('all')
  const [activeModelOnly, setActiveModelOnly] = useState(true)
  const [dismissed, setDismissed] = useState<Set<string>>(new Set())
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [batchBusy, setBatchBusy] = useState(false)
  const [assignBatchBusy, setAssignBatchBusy] = useState(false)
  const [notification, setNotification] = useState<string | null>(null)
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirm | null>(null)

  const {
    data,
    isLoading,
    isFetching,
    refetch,
  } = useQuery({
    queryKey: ['unregistered-suggestions', mode ?? 'all', activeModelOnly ? 'active' : 'all'],
    queryFn: () => fetchSubjectSuggestions(mode, 30, null, activeModelOnly),
    staleTime: 2 * 60 * 1000,
    refetchOnWindowFocus: false,
  })

  const assignList = useMemo(
    () => (data?.assign_suggestions ?? []).filter((s) => !dismissed.has(s.id)),
    [data, dismissed],
  )
  const mergeList = useMemo(
    () => (data?.merge_suggestions ?? []).filter((s) => !dismissed.has(s.id)),
    [data, dismissed],
  )
  const highConfAssignCount = data?.summary?.high_confidence_assign_count ?? 0
  const highConfMergeCount = data?.summary?.high_confidence_merge_count ?? 0
  const legacyCount = data?.summary?.legacy_subjects_count ?? 0
  const totalVisible = assignList.length + mergeList.length

  const invalidateAll = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['unregistered-suggestions'] }),
      queryClient.invalidateQueries({ queryKey: ['unregistered-vectors'] }),
      queryClient.invalidateQueries({ queryKey: ['unregistered-subjects'] }),
      queryClient.invalidateQueries({ queryKey: ['profiles'] }),
      queryClient.invalidateQueries({ queryKey: ['face-logs'] }),
    ])
  }

  const notify = (msg: string) => {
    setNotification(msg)
    setTimeout(() => setNotification(null), 5000)
  }

  const handleAssign = async (item: AssignSuggestion) => {
    setBusyKey(item.id)
    try {
      await assignUnregisteredSubject(item.subject.id, item.profile.id)
      setDismissed((prev) => new Set([...prev, item.id]))
      await invalidateAll()
      notify(`Assigned ${item.subject.display_name} to ${item.profile.name}.`)
    } catch (err) {
      notify(`Assign failed: ${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBusyKey(null)
    }
  }

  const handleMerge = async (item: MergeSuggestion) => {
    setBusyKey(item.id)
    try {
      await mergeUnregisteredSubjects(item.keep.id, item.drop.id)
      setDismissed((prev) => new Set([...prev, item.id]))
      await invalidateAll()
      notify(`Merged ${item.drop.display_name} into ${item.keep.display_name}.`)
    } catch (err) {
      notify(`Merge failed: ${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBusyKey(null)
    }
  }

  const handleBatchMerge = async () => {
    setBatchBusy(true)
    try {
      const res = await batchMergeUnregisteredSubjects(null, mode)
      await invalidateAll()
      notify(`Auto-merged ${res.merged_count} high-confidence duplicate pair(s).`)
    } catch (err) {
      notify(`Batch merge failed: ${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setBatchBusy(false)
    }
  }

  const handleBatchAssign = async () => {
    setAssignBatchBusy(true)
    try {
      const res = await batchAssignUnregisteredSubjects({
        min_confidence: 'high',
        mode,
        active_model_only: activeModelOnly,
      })
      await invalidateAll()
      notify(`Auto-assigned ${res.assigned_count} high-confidence cluster(s) to enrolled profiles.`)
    } catch (err) {
      notify(`Batch assign failed: ${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setAssignBatchBusy(false)
    }
  }

  const handleDismiss = (id: string) => {
    setDismissed((prev) => new Set([...prev, id]))
  }

  if (isLoading) {
    return (
      <Card className="border-violet-500/20 bg-violet-500/5 p-4">
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin text-violet-400" />
          Scanning vector space for similar captures &amp; profile matches…
        </div>
      </Card>
    )
  }

  if (totalVisible === 0) {
    return (
      <Card className="border-violet-500/20 bg-violet-500/5 p-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Sparkles className="size-3.5 text-violet-400 shrink-0" />
            <span>No similar unregistered pairs or profile matches ≥ 65% found.</span>
          </div>
          <Button size="sm" variant="ghost" className="h-7 gap-1 text-[10px] shrink-0" onClick={() => refetch()}>
            <RefreshCw className={cn('size-3', isFetching && 'animate-spin')} />
            Scan
          </Button>
        </div>
      </Card>
    )
  }

  const showAssign = filter === 'all' || filter === 'assign'
  const showMerge = filter === 'all' || filter === 'merge'

  return (
    <Card className="border-violet-500/30 bg-gradient-to-b from-violet-500/5 via-card to-card shadow-sm overflow-hidden">
      {/* Header */}
      <div className="flex items-center justify-between px-3.5 py-2.5 border-b border-border/60 gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="flex size-6 items-center justify-center rounded-md bg-violet-500/15 shrink-0">
            <Sparkles className="size-3.5 text-violet-400" />
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 flex-wrap">
              <span className="text-xs font-semibold text-foreground">Smart Action Suggestions</span>
              <Badge variant="outline" className="border-violet-500/30 bg-violet-500/10 text-[10px] text-violet-400">
                {totalVisible}
              </Badge>
            </div>
            {!compact && (
              <p className="text-[10px] text-muted-foreground">
                Auto-detected matches across enrolled profiles and unregistered captures
              </p>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <Button
            size="sm"
            variant="ghost"
            className="h-7 w-7 p-0 text-muted-foreground"
            onClick={() => refetch()}
            disabled={isFetching}
            title="Re-scan vector space"
            aria-label="Re-scan vector space"
          >
            <RefreshCw className={cn('size-3', isFetching && 'animate-spin')} />
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-7 w-7 p-0 text-muted-foreground"
            onClick={() => setCollapsed((c) => !c)}
            title={collapsed ? 'Expand' : 'Collapse'}
            aria-label={collapsed ? 'Expand suggestions' : 'Collapse suggestions'}
            aria-expanded={!collapsed}
          >
            {collapsed ? <ChevronDown className="size-3.5" /> : <ChevronUp className="size-3.5" />}
          </Button>
        </div>
      </div>

      <ConfirmDialog
        open={pendingConfirm !== null}
        onOpenChange={(open) => {
          if (!open) setPendingConfirm(null)
        }}
        destructive={pendingConfirm?.kind === 'merge' || pendingConfirm?.kind === 'batch-merge'}
        title={
          pendingConfirm?.kind === 'merge'
            ? 'Merge these two identities?'
            : pendingConfirm?.kind === 'assign'
              ? 'Assign this capture to an enrolled profile?'
              : pendingConfirm?.kind === 'batch-merge'
                ? `Auto-merge ${highConfMergeCount} duplicate pair${highConfMergeCount !== 1 ? 's' : ''}?`
                : `Auto-assign ${highConfAssignCount} cluster${highConfAssignCount !== 1 ? 's' : ''}?`
        }
        description={
          pendingConfirm?.kind === 'merge'
            ? `All sightings of ${pendingConfirm.item.drop.display_name} move to ${pendingConfirm.item.keep.display_name}. There is no undo on this screen.`
            : pendingConfirm?.kind === 'assign'
              ? `${pendingConfirm.item.subject.display_name} becomes a sighting of ${pendingConfirm.item.profile.name}. Check the faces match before confirming.`
              : pendingConfirm?.kind === 'batch-merge'
                ? 'The server merges every pair it rates high-confidence. There is no undo on this screen.'
                : 'The server assigns every cluster it rates high-confidence to its closest enrolled profile.'
        }
        confirmLabel={
          pendingConfirm?.kind === 'merge' || pendingConfirm?.kind === 'batch-merge' ? 'Merge' : 'Assign'
        }
        onConfirm={async () => {
          if (!pendingConfirm) return
          if (pendingConfirm.kind === 'merge') await handleMerge(pendingConfirm.item)
          else if (pendingConfirm.kind === 'assign') await handleAssign(pendingConfirm.item)
          else if (pendingConfirm.kind === 'batch-merge') await handleBatchMerge()
          else await handleBatchAssign()
        }}
      >
        {pendingConfirm?.kind === 'merge' && (
          <div className="flex items-center justify-center gap-3 rounded-md border border-border/60 bg-muted/20 p-3">
            <SubjectMiniCard entry={pendingConfirm.item.keep} />
            <div className="flex flex-col items-center gap-1 text-xs text-muted-foreground">
              <span>keep</span>
              <GitMerge className="size-4 text-emerald-400" aria-hidden="true" />
              <span className="tabular-nums">{Math.round(pendingConfirm.item.similarity * 100)}%</span>
            </div>
            <SubjectMiniCard entry={pendingConfirm.item.drop} />
          </div>
        )}
        {pendingConfirm?.kind === 'assign' && (
          <div className="flex items-center justify-center gap-3 rounded-md border border-border/60 bg-muted/20 p-3 text-xs">
            <SubjectMiniCard entry={pendingConfirm.item.subject} />
            <ArrowRight className="size-4 text-cyan-400" aria-hidden="true" />
            <div className="min-w-0">
              <p className="truncate font-semibold">{pendingConfirm.item.profile.name}</p>
              <p className="text-muted-foreground tabular-nums">
                {Math.round(pendingConfirm.item.similarity * 100)}% similarity
              </p>
            </div>
          </div>
        )}
        {pendingConfirm?.kind === 'batch-merge' && (
          <PairList
            lines={mergeList
              .filter((m) => m.action === 'merge')
              .map((m) => `${m.drop.display_name} → ${m.keep.display_name} (${Math.round(m.similarity * 100)}%)`)}
          />
        )}
        {pendingConfirm?.kind === 'batch-assign' && (
          <PairList
            lines={assignList
              .filter((a) => a.confidence === 'high')
              .map((a) => `${a.subject.display_name} → ${a.profile.name} (${Math.round(a.similarity * 100)}%)`)}
          />
        )}
      </ConfirmDialog>

      {!collapsed && (
        <div className="p-3 space-y-2.5">
          {/* Active-model vs legacy scope toggle */}
          {legacyCount > 0 && (
            <div className="flex items-center justify-between gap-2 rounded-md border border-border/60 bg-muted/20 px-2.5 py-1.5 text-[10px]">
              <span className="text-muted-foreground">
                {activeModelOnly
                  ? `Active model only (${legacyCount} legacy hidden)`
                  : `Showing all models (${legacyCount} legacy)`}
              </span>
              <button
                type="button"
                className="font-semibold text-violet-400 hover:underline cursor-pointer"
                onClick={() => setActiveModelOnly((v) => !v)}
              >
                {activeModelOnly ? 'Include Legacy' : 'Active Only'}
              </button>
            </div>
          )}

          {/* 1-click Auto-Assign CTA when high-confidence profile matches exist */}
          {highConfAssignCount > 0 && canEdit && (
            <Button
              size="xs"
              className="w-full h-8 gap-1.5 bg-cyan-600 hover:bg-cyan-500 text-white text-[11px] font-semibold"
              disabled={assignBatchBusy}
              onClick={() => setPendingConfirm({ kind: 'batch-assign' })}
            >
              {assignBatchBusy ? <Loader2 className="size-3.5 animate-spin" /> : <UserCheck className="size-3.5" />}
              Auto-Assign {highConfAssignCount} High-Confidence Match{highConfAssignCount !== 1 ? 'es' : ''}
            </Button>
          )}

          {/* Batch auto-merge CTA when high-confidence duplicates exist */}
          {highConfMergeCount > 0 && canEdit && (
            <Button
              size="xs"
              className="w-full h-8 gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-semibold"
              disabled={batchBusy}
              onClick={() => setPendingConfirm({ kind: 'batch-merge' })}
            >
              {batchBusy ? <Loader2 className="size-3.5 animate-spin" /> : <Zap className="size-3.5" />}
              Auto-Merge {highConfMergeCount} High-Confidence Duplicate{highConfMergeCount !== 1 ? 's' : ''}
            </Button>
          )}

          {/* Filter pills */}
          <div className="flex items-center gap-1 rounded-md border border-border/60 bg-muted/30 p-0.5">
            <Button
              size="xs"
              variant={filter === 'all' ? 'secondary' : 'ghost'}
              className="flex-1 h-6 text-[10px]"
              onClick={() => setFilter('all')}
            >
              All ({totalVisible})
            </Button>
            <Button
              size="xs"
              variant={filter === 'assign' ? 'secondary' : 'ghost'}
              className="flex-1 h-6 text-[10px]"
              onClick={() => setFilter('assign')}
            >
              Assign ({assignList.length})
            </Button>
            <Button
              size="xs"
              variant={filter === 'merge' ? 'secondary' : 'ghost'}
              className="flex-1 h-6 text-[10px]"
              onClick={() => setFilter('merge')}
            >
              Merge ({mergeList.length})
            </Button>
          </div>

          {notification && (
            <div role="status" className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-[11px] text-emerald-400">
              {notification}
            </div>
          )}

          <div className={cn('space-y-2 overflow-y-auto pr-0.5', compact ? 'max-h-[540px]' : 'max-h-[420px]')}>
            {showAssign &&
              assignList.map((item) => (
                <AssignSuggestionRow
                  key={item.id}
                  item={item}
                  compact={compact}
                  busy={busyKey === item.id}
                  canEdit={canEdit}
                  onAssign={() => setPendingConfirm({ kind: 'assign', item })}
                  onDismiss={() => handleDismiss(item.id)}
                />
              ))}
            {showMerge &&
              mergeList.map((item) => (
                <MergeSuggestionRow
                  key={item.id}
                  item={item}
                  compact={compact}
                  busy={busyKey === item.id}
                  canEdit={canEdit}
                  onMerge={() => setPendingConfirm({ kind: 'merge', item })}
                  onDismiss={() => handleDismiss(item.id)}
                />
              ))}
          </div>
        </div>
      )}
    </Card>
  )
}
