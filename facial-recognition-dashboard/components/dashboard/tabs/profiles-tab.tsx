'use client'

import { useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  addProfileEmbeddings,
  assignUnregisteredSubject,
  bulkDeleteUnregisteredSubjects,
  bulkMergeUnregisteredSubjects,
  deleteProfile,
  deleteProfileEmbeddings,
  deleteUnregisteredEvent,
  deleteUnregisteredSubject,
  fetchDuplicates,
  fetchProfiles,
  fetchSubjectSuggestions,
  fetchUnregisteredSubjectsPage,
  mergeProfiles,
  mergeUnregisteredSubjects,
  registerUnregisteredSubject,
  reindexProfilesFromDetections,
  renameUnregisteredSubject,
  updateProfile,
} from '@/lib/api'
import { SuggestionsPanel } from '@/components/dashboard/suggestions-panel'
import { Card, CardContent, CardHeader } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { errorMessage, notify } from '@/lib/notify'
import { confirmAction, promptText } from '@/lib/dialogs'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import {
  FaceTile,
  RoleBadge,
  SectionHeading,
} from '@/components/dashboard/shared'
import { formatTime } from '@/lib/format'
import { cn } from '@/lib/utils'
import type { EmbeddingStatus, Profile, ProfileRole, UnregisteredSubject } from '@/lib/types'
import { useCurrentUser } from '@/lib/auth-context'
import { useDashboardMode } from '@/lib/mode-context'
import {
  CircleCheck,
  CircleDashed,
  CircleSlash,
  Copy,
  Check,
  Pencil,
  Trash2,
  GitMerge,
  ImagePlus,
  RefreshCw,
  ScanFace,
  Sparkles,
  TriangleAlert,
  UserRoundPlus,
  UsersRound,
  X,
} from 'lucide-react'
import { WidgetBoundary } from '@/components/ui/widget-boundary'

const embeddingMeta: Record<
  EmbeddingStatus,
  { label: string; className: string; icon: React.ComponentType<{ className?: string }> }
> = {
  indexed: {
    label: 'Indexed',
    className: 'text-success',
    icon: CircleCheck,
  },
  pending: {
    label: 'Pending',
    className: 'text-warning',
    icon: CircleDashed,
  },
  stale: {
    label: 'Stale',
    className: 'text-warning',
    icon: TriangleAlert,
  },
  missing: {
    label: 'No embedding',
    className: 'text-destructive',
    icon: CircleSlash,
  },
}

const ROLE_FILTERS: Array<'all' | ProfileRole> = [
  'all',
  'employee',
  'vip',
  'visitor',
  'watchlist',
  'blacklist',
]

function ProfileCard({
  profile,
  onSave,
  onClearVectors,
  onDelete,
  onAddPhotos,
  addingPhotos,
}: {
  profile: Profile
  onSave: (changes: { name: string; role: ProfileRole; department: string }) => void
  onClearVectors: () => void
  onDelete: () => void
  onAddPhotos: (files: File[]) => void
  addingPhotos?: boolean
}) {
  const { canEdit, canAdmin } = useCurrentUser()
  const meta = embeddingMeta[profile.embeddingStatus]
  const Icon = meta.icon
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(profile.name)
  const [department, setDepartment] = useState(profile.department)
  const [draftRole, setDraftRole] = useState<ProfileRole>(profile.role)

  const startEditing = () => {
    setName(profile.name)
    setDepartment(profile.department)
    setDraftRole(profile.role)
    setEditing(true)
  }

  const cancelEditing = () => setEditing(false)

  const confirmEditing = () => {
    if (!name.trim()) return
    onSave({ name: name.trim(), role: draftRole, department: department.trim() })
    setEditing(false)
  }

  return (
    <Card
      className={cn(
        'gap-0 py-0',
        profile.role === 'blacklist' && 'ring-1 ring-inset ring-destructive/30',
        profile.needsReindexing && 'border-amber-500/40',
      )}
    >
      <CardContent className="flex flex-col items-center gap-3 p-4 text-center">
        <FaceTile
          label={profile.name}
          tone={profile.avatarTone}
          size="lg"
          flagged={profile.role === 'blacklist'}
        />
        <div className="w-full">
          {editing ? (
            <Input aria-label={`Name for ${profile.name}`} value={name} onChange={(event) => setName(event.target.value)} className="h-8 text-xs" />
          ) : <p className="text-sm font-semibold">{profile.name}</p>}
          <p className="font-mono text-[11px] text-muted-foreground truncate">{profile.id}</p>
          {profile.needsReindexing && (
            <Badge
              variant="outline"
              className="mt-1.5 border-amber-500/40 bg-amber-500/10 text-[10px] text-amber-400"
              title={`Missing active model (${profile.activeModelVersion || 'omz_reid_0095_v1'}) vectors — won't match live cameras`}
            >
              <TriangleAlert className="size-2.5 mr-1" />
              Needs Re-Index
            </Badge>
          )}
        </div>
        {editing ? (
          <div className="w-full space-y-2">
            <select aria-label={`Role for ${profile.name}`} value={draftRole} onChange={(event) => setDraftRole(event.target.value as ProfileRole)} className="h-8 w-full rounded-md border border-border bg-background px-2 text-xs capitalize">
              {ROLE_FILTERS.slice(1).map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
            <Input aria-label={`Department for ${profile.name}`} value={department} onChange={(event) => setDepartment(event.target.value)} placeholder="Department" className="h-8 text-xs" />
            <div className="flex gap-2">
              <Button size="xs" className="flex-1" onClick={confirmEditing} disabled={!name.trim()}><Check /> Confirm</Button>
              <Button size="xs" variant="outline" onClick={cancelEditing}><X /></Button>
            </div>
            {canAdmin && (
              <Button size="xs" variant="ghost" className="w-full text-muted-foreground" disabled={profile.embeddingCount === 0} onClick={onClearVectors}>
                Clear {profile.embeddingCount} vectors
              </Button>
            )}
          </div>
        ) : (
          <div className="flex w-full items-center justify-between gap-1.5">
            <RoleBadge role={profile.role} />
            {canEdit && (
              <div className="flex items-center gap-1">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/*"
                  multiple
                  className="hidden"
                  onChange={(e) => {
                    const files = Array.from(e.target.files ?? [])
                    if (files.length > 0) onAddPhotos(files)
                    e.target.value = ''
                  }}
                />
                <Button
                  size="xs"
                  variant="outline"
                  disabled={addingPhotos}
                  title={`Add photo to index ${profile.name} under active model`}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <ImagePlus className="size-3" />
                </Button>
                <Button size="xs" variant="outline" onClick={startEditing}><Pencil /> Edit</Button>
                {canAdmin && (
                  <Button
                    size="icon"
                    variant="ghost"
                    title={`Delete ${profile.name}`}
                    aria-label={`Delete ${profile.name}`}
                    className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                    onClick={onDelete}
                  >
                    <Trash2 className="size-3.5" />
                  </Button>
                )}
              </div>
            )}
          </div>
        )}
        <div className="w-full space-y-1.5 border-t border-border pt-3 text-left">
          <div className="flex items-center justify-between text-xs">
            <span className="text-muted-foreground">Department</span>
            <span>{profile.department}</span>
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className="text-muted-foreground">Embeddings</span>
            <span className="font-mono">
              {profile.activeModelEmbeddingCount != null
                ? `${profile.activeModelEmbeddingCount} live / ${profile.embeddingCount} total`
                : profile.embeddingCount}
            </span>
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className="text-muted-foreground">Last seen</span>
            <span className="font-mono">
              {profile.lastSeen ? `${formatTime(profile.lastSeen)} IST` : '—'}
            </span>
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className="text-muted-foreground">Vector status</span>
            <span className={cn('flex items-center gap-1 font-medium', profile.needsReindexing ? 'text-amber-400' : meta.className)}>
              <Icon className="size-3.5" />
              {profile.needsReindexing ? 'Legacy Only' : meta.label}
            </span>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

function EnrolmentModal() {
  const { canEdit } = useCurrentUser()
  const [role, setRole] = useState<ProfileRole>('employee')
  const [open, setOpen] = useState(false)

  if (!canEdit) {
    return null
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger
        render={
          <Button size="sm">
            <UserRoundPlus /> Enrol Individual
          </Button>
        }
      />
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Enrol New Individual</DialogTitle>
          <DialogDescription>
            Upload a reference image — the embedding is generated automatically and
            written to the pgvector index.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <div className="flex items-center justify-center rounded-lg border-2 border-dashed border-border bg-card/40 p-6">
            <div className="flex flex-col items-center gap-2 text-center">
              <span className="flex size-11 items-center justify-center rounded-full bg-muted text-muted-foreground">
                <ImagePlus className="size-5" />
              </span>
              <p className="text-xs text-muted-foreground">
                Drop reference face or click to upload
              </p>
              <Button size="xs" variant="outline">
                Select image
              </Button>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label className="text-xs">Full name</Label>
              <Input placeholder="e.g. Jane Doe" className="h-8 text-xs" />
            </div>
            <div className="space-y-1.5">
              <Label className="text-xs">Department</Label>
              <Input placeholder="e.g. Engineering" className="h-8 text-xs" />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">Role</Label>
            <div className="flex flex-wrap gap-1.5">
              {(['employee', 'vip', 'visitor', 'watchlist', 'blacklist'] as const).map(
                (r) => (
                  <button
                    key={r}
                    type="button"
                    onClick={() => setRole(r)}
                    className={cn(
                      'rounded-md border px-2.5 py-1 text-xs capitalize transition-colors',
                      role === r
                        ? 'border-info/40 bg-info/15 text-info'
                        : 'border-border bg-card/50 text-muted-foreground hover:text-foreground',
                    )}
                  >
                    {r}
                  </button>
                ),
              )}
            </div>
          </div>
          <div className="rounded-md bg-muted/50 p-2.5 text-xs text-muted-foreground">
            Auto-embedding: 512-d vector · model{' '}
            <span className="font-mono text-foreground">arcface-r100</span>
          </div>
        </div>
        <DialogFooter showCloseButton>
          <Button onClick={() => setOpen(false)}>
            <UserRoundPlus /> Generate embedding & enrol
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function DedupPanel({ mode }: { mode: string }) {
  const { canEdit } = useCurrentUser()
  const queryClient = useQueryClient()
  const { data: dupes = [] } = useQuery({
    queryKey: ['duplicates'],
    queryFn: () => fetchDuplicates(),
  })
  const [merged, setMerged] = useState<string[]>([])
  const [pendingMerge, setPendingMerge] = useState<(typeof dupes)[number] | null>(null)
  const mergeProfilesMutation = useMutation({
    mutationFn: ({ aId, bId, dupeId }: { aId: string; bId: string; dupeId: string }) =>
      mergeProfiles(aId, bId, aId).then(() => dupeId),
    onSuccess: (dupeId) => {
      setMerged((prev) => [...prev, dupeId])
      queryClient.invalidateQueries({ queryKey: ['duplicates'] })
      queryClient.invalidateQueries({ queryKey: ['profiles'] })
      queryClient.invalidateQueries({ queryKey: ['unregistered-suggestions'] })
    },
    onError: (err: any) => notify.error(errorMessage('Failed to merge profiles', err)),
  })

  return (
    <div className="flex flex-col gap-4">
      <SuggestionsPanel mode={mode} compact />

      <ConfirmDialog
        open={pendingMerge !== null}
        onOpenChange={(open) => {
          if (!open) setPendingMerge(null)
        }}
        destructive
        title="Merge these enrolled profiles?"
        description={
          pendingMerge
            ? `${pendingMerge.profileB.name} is merged into ${pendingMerge.profileA.name}, which is kept. There is no undo on this screen.`
            : undefined
        }
        confirmLabel="Merge profiles"
        onConfirm={async () => {
          if (!pendingMerge) return
          try {
            await mergeProfilesMutation.mutateAsync({
              aId: pendingMerge.profileA.id,
              bId: pendingMerge.profileB.id,
              dupeId: pendingMerge.id,
            })
          } catch {
            // onError already reported it; keep this dialog open so the merge doesn't look done.
            throw new Error('merge failed')
          }
        }}
      >
        {pendingMerge && (
          <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-3 rounded-md border border-border/60 bg-muted/20 p-3 text-xs">
            <div className="min-w-0">
              <p className="text-[10px] uppercase tracking-wide text-emerald-400">Kept</p>
              <p className="truncate font-semibold">{pendingMerge.profileA.name}</p>
            </div>
            <div className="text-center text-muted-foreground">
              <GitMerge className="mx-auto size-4" aria-hidden="true" />
              <span className="num">{(pendingMerge.cosineSimilarity * 100).toFixed(1)}%</span>
            </div>
            <div className="min-w-0 text-right">
              <p className="text-[10px] uppercase tracking-wide text-destructive">Merged away</p>
              <p className="truncate font-semibold">{pendingMerge.profileB.name}</p>
            </div>
            <p className="col-span-3 border-t border-border/50 pt-2 text-muted-foreground">
              <span className="num">{pendingMerge.sharedSightings}</span> shared sightings. Compare the faces in the
              Profiles list before confirming; similarity alone is not proof of identity.
            </p>
          </div>
        )}
      </ConfirmDialog>

      <Card className="gap-0 py-0">
        <CardHeader className="border-b border-border py-3">
          <SectionHeading
            icon={Copy}
            title="Profile Deduplication"
            count={dupes.filter((d) => !merged.includes(d.id)).length}
            description="Potential duplicate enrolled profiles by cosine similarity"
          />
        </CardHeader>
        <CardContent className="flex flex-col gap-2.5 p-3">
          {dupes.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 py-6 text-center text-muted-foreground">
              <Copy className="size-5 opacity-40" />
              <p className="text-xs">No duplicate enrolled profiles detected above 90% similarity.</p>
            </div>
          ) : (
            dupes.map((d) => {
            const isMerged = merged.includes(d.id)
            return (
              <div
                key={d.id}
                className={cn(
                  'rounded-lg border border-border bg-card/50 p-3',
                  isMerged && 'opacity-55',
                )}
              >
                <div className="flex items-center gap-3">
                  <div className="flex items-center">
                    <FaceTile tone={d.profileA.avatarTone} size="md" />
                    <FaceTile tone={d.profileB.avatarTone} size="md" className="-ml-3 ring-2 ring-background" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm">
                      <span className="font-medium">{d.profileA.name}</span>
                      <span className="text-muted-foreground"> ≈ </span>
                      <span className="font-medium">{d.profileB.name}</span>
                    </p>
                    <p className="font-mono text-[11px] text-muted-foreground">
                      {d.sharedSightings} shared sightings
                    </p>
                  </div>
                  <Badge className="rounded-md bg-warning/15 font-mono text-warning">
                    {(d.cosineSimilarity * 100).toFixed(1)}%
                  </Badge>
                </div>
                <Button
                  size="xs"
                  variant={isMerged ? 'ghost' : 'outline'}
                  className="mt-2.5 w-full"
                  disabled={isMerged || !canEdit || mergeProfilesMutation.isPending}
                  title={!canEdit ? 'Requires Operator or Admin role' : undefined}
                  onClick={() => setPendingMerge(d)}
                >
                  <GitMerge /> {isMerged ? 'Profiles merged' : 'Merge Profiles'}
                </Button>
              </div>
            )
          }))}
        </CardContent>
      </Card>
    </div>
  )
}

type InlineSuggestion =
  | { kind: 'assign'; profileId: string; profileName: string; similarity: number }
  | { kind: 'merge'; keepId: string; dropId: string; otherName: string; similarity: number }

function UnregisteredVectorsPanel({ profiles }: { profiles: Profile[] }) {
  const { mode } = useDashboardMode()
  const { canEdit, canAdmin } = useCurrentUser()
  const queryClient = useQueryClient()

  const [cameraFilter, setCameraFilter] = useState('')
  const [minSightings, setMinSightings] = useState(1)
  const [minQuality, setMinQuality] = useState(0)
  const [searchQuery, setSearchQuery] = useState('')
  const [activeModelOnly, setActiveModelOnly] = useState(true)
  const [sortBy, setSortBy] = useState<'newest' | 'sightings' | 'quality'>('newest')
  const [offset, setOffset] = useState(0)
  const PAGE_LIMIT = 50
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [bulkAssignProfileId, setBulkAssignProfileId] = useState('')

  const { data: pageData, isLoading } = useQuery({
    queryKey: ['unregistered-vectors', mode, cameraFilter, minSightings, minQuality, searchQuery, activeModelOnly, sortBy, offset],
    queryFn: () =>
      fetchUnregisteredSubjectsPage({
        mode,
        camera: cameraFilter || undefined,
        minSightings,
        minQuality: minQuality > 0 ? minQuality : undefined,
        search: searchQuery || undefined,
        activeModelOnly,
        sortBy,
        limit: PAGE_LIMIT,
        offset,
      }),
    refetchInterval: mode === 'live' && offset === 0 ? 8000 : undefined,
  })
  const subjects = pageData?.subjects ?? []
  const totalCount = pageData?.totalCount ?? subjects.length
  const availableCameras = pageData?.availableCameras ?? []

  const { data: suggestionsData } = useQuery({
    queryKey: ['unregistered-suggestions', mode ?? 'all', activeModelOnly ? 'active' : 'all'],
    queryFn: () => fetchSubjectSuggestions(mode, 30, null, activeModelOnly),
    staleTime: 2 * 60 * 1000,
    refetchOnWindowFocus: false,
  })
  const legacyCount = suggestionsData?.summary?.legacy_subjects_count ?? 0
  const suggestionBySubjectId = useMemo(() => {
    const map = new Map<string, InlineSuggestion>()
    for (const a of suggestionsData?.assign_suggestions ?? []) {
      if (!map.has(a.subject.id)) {
        map.set(a.subject.id, {
          kind: 'assign',
          profileId: a.profile.id,
          profileName: a.profile.name,
          similarity: a.similarity,
        })
      }
    }
    for (const m of suggestionsData?.merge_suggestions ?? []) {
      if (!map.has(m.drop.id)) {
        map.set(m.drop.id, {
          kind: 'merge',
          keepId: m.keep.id,
          dropId: m.drop.id,
          otherName: m.keep.display_name,
          similarity: m.similarity,
        })
      }
      if (!map.has(m.keep.id)) {
        map.set(m.keep.id, {
          kind: 'merge',
          keepId: m.keep.id,
          dropId: m.drop.id,
          otherName: m.drop.display_name,
          similarity: m.similarity,
        })
      }
    }
    return map
  }, [suggestionsData])
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['unregistered-vectors'] })
    queryClient.invalidateQueries({ queryKey: ['unregistered-suggestions'] })
    queryClient.invalidateQueries({ queryKey: ['face-logs'] })
  }
  const renameMutation = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => renameUnregisteredSubject(id, name),
    onSuccess: refresh,
    onError: (err: any) => notify.error(errorMessage('Failed to rename subject', err)),
  })
  const registerMutation = useMutation({
    mutationFn: ({ id, name, role, department }: { id: string; name: string; role: ProfileRole; department?: string }) =>
      registerUnregisteredSubject(id, { name, role, department }),
    onSuccess: () => {
      refresh()
      queryClient.invalidateQueries({ queryKey: ['profiles'] })
      setSelectedSubject(null)
    },
    onError: (err: any) => notify.error(errorMessage('Failed to register profile', err)),
  })
  const assignMutation = useMutation({
    mutationFn: ({ id, profileId }: { id: string; profileId: string }) => assignUnregisteredSubject(id, profileId),
    onSuccess: () => {
      refresh()
      queryClient.invalidateQueries({ queryKey: ['profiles'] })
      setSelectedSubject(null)
    },
    onError: (err: any) => notify.error(errorMessage('Failed to assign to profile', err)),
  })
  const mergeMutation = useMutation({
    mutationFn: ({ id, sourceId }: { id: string; sourceId: string }) => mergeUnregisteredSubjects(id, sourceId),
    onSuccess: refresh,
    onError: (err: any) => notify.error(errorMessage('Failed to merge subjects', err)),
  })
  const deleteEventMutation = useMutation({
    mutationFn: ({ subjectId, eventId }: { subjectId: string; eventId: string }) => deleteUnregisteredEvent(subjectId, eventId),
    onSuccess: refresh,
    onError: (err: any) => notify.error(errorMessage('Failed to delete event', err)),
  })
  const deleteSubjectMutation = useMutation({
    mutationFn: deleteUnregisteredSubject,
    onSuccess: refresh,
    onError: (err: any) => notify.error(errorMessage('Failed to delete subject', err)),
  })
  const bulkMergeMutation = useMutation({
    mutationFn: ({ targetId, sourceIds }: { targetId: string; sourceIds: string[] }) =>
      bulkMergeUnregisteredSubjects(targetId, sourceIds),
    onSuccess: () => {
      setSelectedIds([])
      refresh()
    },
    onError: (err: any) => notify.error(errorMessage('Bulk merge failed', err)),
  })
  const bulkDeleteMutation = useMutation({
    mutationFn: bulkDeleteUnregisteredSubjects,
    onSuccess: (res) => {
      if (!res.dry_run) {
        setSelectedIds([])
        refresh()
      }
    },
    onError: (err: any) => notify.error(errorMessage('Bulk delete failed', err)),
  })

  const [selectedSubject, setSelectedSubject] = useState<UnregisteredSubject | null>(null)
  const [modalMode, setModalMode] = useState<'register' | 'assign'>('register')
  const [regName, setRegName] = useState('')
  const [regRole, setRegRole] = useState<ProfileRole>('visitor')
  const [regDept, setRegDept] = useState('')
  const [assignProfileId, setAssignProfileId] = useState('')
  // One confirmation for every identity-changing action in this panel (merge / bulk assign).
  const [confirmOp, setConfirmOp] = useState<{
    title: string
    description: string
    label: string
    destructive: boolean
    run: () => void | Promise<void>
  } | null>(null)

  const openActionModal = (subject: UnregisteredSubject, mode: 'register' | 'assign' = 'register') => {
    setSelectedSubject(subject)
    setModalMode(mode)
    setRegName(subject.displayName.startsWith('Unknown') ? '' : subject.displayName)
    setRegRole('visitor')
    setRegDept('')
    setAssignProfileId(profiles[0]?.id || '')
  }

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const allPageSelected = subjects.length > 0 && subjects.every((s) => selectedIds.includes(s.id))
  const toggleSelectPage = () => {
    const pageIds = subjects.map((s) => s.id)
    if (allPageSelected) {
      setSelectedIds((prev) => prev.filter((id) => !pageIds.includes(id)))
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...pageIds])))
    }
  }

  const handleBulkAssign = async () => {
    const targetProf = bulkAssignProfileId || profiles[0]?.id
    if (!targetProf || selectedIds.length === 0) return
    for (const sid of selectedIds) {
      await assignUnregisteredSubject(sid, targetProf)
    }
    setSelectedIds([])
    refresh()
    queryClient.invalidateQueries({ queryKey: ['profiles'] })
  }

  // The mutation's onError already reports the failure; swallow the rethrow so the
  // click handler doesn't also raise an unhandled promise rejection.
  const handlePurgeNoise = () => {
    purgeNoise().catch(() => {})
  }
  const handlePurgeLegacy = () => {
    purgeLegacy().catch(() => {})
  }

  const purgeNoise = async () => {
    const preview = await bulkDeleteMutation.mutateAsync({
      purge_noise: true,
      max_sightings: 1,
      max_quality: 55,
      older_than_days: 1,
      mode,
      dry_run: true,
    })
    if (preview.matched_count === 0) {
      notify.info('No low-quality (<=55%) single-sighting captures older than 1 day found in this view.')
      return
    }
    const ok = await confirmAction({
      title: 'Purge low-quality captures?',
      description: `Purge ${preview.matched_count} single-sighting capture(s) with quality <= 55% older than 1 day? This frees up the Unregistered Vectors list without touching multi-sighting subjects.`,
      confirmLabel: `Purge ${preview.matched_count}`,
      destructive: true,
    })
    if (ok) {
      await bulkDeleteMutation.mutateAsync({
        purge_noise: true,
        max_sightings: 1,
        max_quality: 55,
        older_than_days: 1,
        mode,
        dry_run: false,
      })
    }
  }

  const purgeLegacy = async () => {
    const preview = await bulkDeleteMutation.mutateAsync({
      purge_legacy: true,
      mode,
      dry_run: true,
    })
    if (preview.matched_count === 0) {
      notify.info('No obsolete legacy-model unknown clusters found.')
      return
    }
    const ok = await confirmAction({
      title: 'Clean legacy clusters?',
      description: `Clean ${preview.matched_count} obsolete legacy-model (e.g. w600k_mbf_v1) unknown cluster(s)? Active-model (${suggestionsData?.summary?.active_model_version || 'omz_reid_0095_v1'}) clusters and all enrolled profiles remain untouched.`,
      confirmLabel: `Clean ${preview.matched_count}`,
      destructive: true,
    })
    if (ok) {
      await bulkDeleteMutation.mutateAsync({
        purge_legacy: true,
        mode,
        dry_run: false,
      })
    }
  }

  return (
    <Card className="gap-0 py-0">
      <ConfirmDialog
        open={confirmOp !== null}
        onOpenChange={(open) => {
          if (!open) setConfirmOp(null)
        }}
        title={confirmOp?.title ?? ''}
        description={confirmOp?.description}
        confirmLabel={confirmOp?.label}
        destructive={confirmOp?.destructive}
        onConfirm={async () => {
          await confirmOp?.run()
        }}
      />
      <CardHeader className="border-b border-border py-3 space-y-3">
        <SectionHeading
          icon={ScanFace}
          title="Unregistered Vectors"
          count={totalCount}
          description={`Showing ${subjects.length} of ${totalCount} ${activeModelOnly ? 'active-model' : 'total'} clusters${legacyCount > 0 && activeModelOnly ? ` (${legacyCount} legacy hidden)` : ''}`}
          action={
            canAdmin ? (
              <div className="flex items-center gap-1.5 flex-wrap">
                {legacyCount > 0 && (
                  <Button
                    size="xs"
                    variant="outline"
                    className="gap-1 text-rose-400 border-rose-500/40 hover:bg-rose-500/10"
                    disabled={bulkDeleteMutation.isPending}
                    onClick={handlePurgeLegacy}
                  >
                    <Trash2 className="size-3" /> Clean {legacyCount} Legacy
                  </Button>
                )}
                <Button
                  size="xs"
                  variant="outline"
                  className="gap-1 text-amber-400 border-amber-500/40 hover:bg-amber-500/10"
                  disabled={bulkDeleteMutation.isPending}
                  onClick={handlePurgeNoise}
                >
                  <Trash2 className="size-3" /> Purge 1x Noise
                </Button>
              </div>
            ) : undefined
          }
        />

        {/* Filter & Sort Toolbar */}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="xs"
            variant={activeModelOnly ? 'secondary' : 'outline'}
            className="h-8 text-xs"
            onClick={() => {
              setActiveModelOnly((v) => !v)
              setOffset(0)
            }}
          >
            {activeModelOnly ? 'Active Model Only' : 'All Models'}
          </Button>
          <Input
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value)
              setOffset(0)
            }}
            placeholder="Search person or camera..."
            className="h-8 w-44 text-xs"
          />
          <select
            aria-label="Filter by camera"
            value={cameraFilter}
            onChange={(e) => {
              setCameraFilter(e.target.value)
              setOffset(0)
            }}
            className="h-8 rounded-md border border-border bg-background px-2 text-xs"
          >
            <option value="">All cameras</option>
            {availableCameras.map((cam) => (
              <option key={cam} value={cam}>{cam}</option>
            ))}
          </select>
          <select
            aria-label="Minimum sightings"
            value={minSightings}
            onChange={(e) => {
              setMinSightings(Number(e.target.value))
              setOffset(0)
            }}
            className="h-8 rounded-md border border-border bg-background px-2 text-xs"
          >
            <option value={1}>All sightings</option>
            <option value={2}>2+ sightings (Recurring)</option>
            <option value={5}>5+ sightings (Frequent)</option>
          </select>
          <select
            aria-label="Minimum quality"
            value={minQuality}
            onChange={(e) => {
              setMinQuality(Number(e.target.value))
              setOffset(0)
            }}
            className="h-8 rounded-md border border-border bg-background px-2 text-xs"
          >
            <option value={0}>Any quality</option>
            <option value={60}>Quality ≥ 60%</option>
            <option value={70}>Quality ≥ 70%</option>
          </select>
          <select
            aria-label="Sort order"
            value={sortBy}
            onChange={(e) => {
              setSortBy(e.target.value as 'newest' | 'sightings' | 'quality')
              setOffset(0)
            }}
            className="h-8 rounded-md border border-border bg-background px-2 text-xs"
          >
            <option value="newest">Sort: Newest</option>
            <option value="sightings">Sort: Most Sightings</option>
            <option value="quality">Sort: Highest Quality</option>
          </select>
          {canEdit && subjects.length > 0 && (
            <Button size="xs" variant="ghost" className="ml-auto text-xs" onClick={toggleSelectPage}>
              {allPageSelected ? 'Deselect Page' : 'Select Page'}
            </Button>
          )}
        </div>

        {/* Floating Bulk Action Bar */}
        {selectedIds.length > 0 && canEdit && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-primary/40 bg-primary/10 px-3 py-2 text-xs">
            <span className="font-semibold text-primary">{selectedIds.length} selected</span>
            <div className="flex items-center gap-1.5 ml-auto flex-wrap">
              <select
                aria-label="Bulk assign target profile"
                value={bulkAssignProfileId || profiles[0]?.id || ''}
                onChange={(e) => setBulkAssignProfileId(e.target.value)}
                className="h-7 rounded-md border border-border bg-background px-2 text-xs"
              >
                {profiles.map((p) => (
                  <option key={p.id} value={p.id}>{p.name} ({p.role})</option>
                ))}
              </select>
              <Button
                size="xs"
                variant="secondary"
                onClick={() => {
                  const target = profiles.find((p) => p.id === (bulkAssignProfileId || profiles[0]?.id))
                  setConfirmOp({
                    title: `Assign ${selectedIds.length} cluster${selectedIds.length !== 1 ? 's' : ''} to ${target?.name ?? 'this profile'}?`,
                    description:
                      'Every selected cluster becomes sightings of this enrolled profile. Check that they are all the same person.',
                    label: 'Assign',
                    destructive: false,
                    run: handleBulkAssign,
                  })
                }}
              >
                <UsersRound className="size-3 mr-1" /> Assign Selected
              </Button>
              {selectedIds.length >= 2 && (
                <Button
                  size="xs"
                  variant="outline"
                  disabled={bulkMergeMutation.isPending}
                  onClick={() => {
                    const chosen = subjects.filter((s) => selectedIds.includes(s.id))
                    chosen.sort((a, b) => b.captureCount - a.captureCount)
                    const targetId = chosen[0]?.id ?? selectedIds[0]
                    const sourceIds = selectedIds.filter((id) => id !== targetId)
                    const targetName = chosen[0]?.displayName ?? targetId
                    setConfirmOp({
                      title: `Merge ${selectedIds.length} clusters into ${targetName}?`,
                      description: `${targetName} (most captures) is kept; ${sourceIds.length} other cluster${sourceIds.length !== 1 ? 's are' : ' is'} merged into it. There is no undo on this screen.`,
                      label: 'Merge',
                      destructive: true,
                      run: () => bulkMergeMutation.mutateAsync({ targetId, sourceIds }),
                    })
                  }}
                >
                  <GitMerge className="size-3 mr-1" /> Merge ({selectedIds.length})
                </Button>
              )}
              {canAdmin && (
                <Button
                  size="xs"
                  variant="destructive"
                  disabled={bulkDeleteMutation.isPending}
                  onClick={async () => {
                    const ok = await confirmAction({
                      title: 'Delete selected clusters?',
                      description: `Delete ${selectedIds.length} selected unregistered cluster(s)?`,
                      confirmLabel: `Delete ${selectedIds.length}`,
                      destructive: true,
                    })
                    if (ok) bulkDeleteMutation.mutate({ subject_ids: selectedIds })
                  }}
                >
                  <Trash2 className="size-3 mr-1" /> Delete
                </Button>
              )}
              <Button size="xs" variant="ghost" onClick={() => setSelectedIds([])}>
                Clear
              </Button>
            </div>
          </div>
        )}
      </CardHeader>
      <CardContent className="p-4">
        {isLoading ? (
          <p className="py-8 text-center text-sm text-muted-foreground">Loading captures...</p>
        ) : subjects.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 py-12 text-center text-muted-foreground">
            <ScanFace className="size-8 opacity-50" />
            <p className="text-sm font-medium">No {mode === 'live' ? 'live' : 'archive'} unknown subjects match these filters</p>
            <p className="text-xs text-muted-foreground max-w-sm">
              {mode === 'live'
                ? 'Adjust filters above or switch to Archive Mode to inspect historical unknown faces.'
                : 'No unknown subjects match your current filter criteria.'}
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {subjects.map((subject) => {
              const suggestion = suggestionBySubjectId.get(subject.id)
              const isChecked = selectedIds.includes(subject.id)
              return (
              <div
                key={subject.id}
                className={cn(
                  'rounded-lg border bg-card/50 p-3 transition-colors',
                  isChecked ? 'border-primary/60 bg-primary/5' : 'border-border hover:border-border/80',
                )}
              >
                <div className="flex items-start gap-3">
                  {canEdit && (
                    <input
                      type="checkbox"
                      aria-label={`Select ${subject.displayName}`}
                      checked={isChecked}
                      onChange={() => toggleSelect(subject.id)}
                      className="mt-1 size-4 accent-primary cursor-pointer shrink-0"
                    />
                  )}
                  <div
                    className="cursor-pointer group relative"
                    title="Click to view & register"
                    onClick={() => openActionModal(subject, 'register')}
                  >
                    <FaceTile
                      image={subject.thumbnail}
                      tone="rose"
                      size="lg"
                      flagged
                      className="size-20 shadow-sm transition-transform duration-200 group-hover:scale-105"
                    />
                    <span className="absolute inset-0 flex items-center justify-center rounded-md bg-black/40 opacity-0 group-hover:opacity-100 transition-opacity text-[10px] font-semibold text-white">
                      Inspect
                    </span>
                  </div>

                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <p className="text-sm font-semibold">{subject.displayName}</p>
                      {subject.thumbnail ? (
                        <Badge variant="outline" className="text-[10px] bg-emerald-500/10 text-emerald-400 border-emerald-500/30">
                          Photo Captured
                        </Badge>
                      ) : (
                        <Badge variant="outline" className="text-[10px] text-muted-foreground">
                          Vector Only
                        </Badge>
                      )}
                      {subject.qualityScore != null && (
                        <Badge variant="outline" className="text-[10px] bg-cyan-500/10 text-cyan-400 border-cyan-500/30 font-mono">
                          Quality {Math.round(subject.qualityScore)}%
                        </Badge>
                      )}
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {subject.captureCount} sightings · {subject.cameras.join(', ') || 'Camera 0'}
                    </p>
                    <p className="font-mono text-[11px] text-muted-foreground">
                      {formatTime(subject.firstSeen)} - {formatTime(subject.lastSeen)} IST · best {(subject.bestConfidence * 100).toFixed(1)}%
                    </p>
                    <p className="mt-1 truncate font-mono text-[10px] text-muted-foreground/80">
                      Vector {subject.vectorDimension}D · SHA-256 {subject.representativeFingerprint.slice(0, 16)}...
                    </p>
                  </div>

                  {canAdmin && (
                    <Button
                      size="icon"
                      variant="ghost"
                      title="Delete subject group"
                      aria-label={`Delete ${subject.displayName}`}
                      className="text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                      onClick={async () => {
                        const ok = await confirmAction({
                          title: 'Delete subject?',
                          description: `Delete ${subject.displayName} and all ${subject.captureCount} events?`,
                          confirmLabel: 'Delete subject',
                          destructive: true,
                        })
                        if (ok) deleteSubjectMutation.mutate(subject.id)
                      }}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  )}
                </div>

                {suggestion && canEdit && (
                  <div className={cn(
                    'mt-2.5 flex items-center justify-between gap-2 rounded-md border px-2.5 py-1.5 text-xs',
                    suggestion.kind === 'assign'
                      ? 'border-cyan-500/30 bg-cyan-500/10 text-cyan-300'
                      : 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
                  )}>
                    <div className="flex items-center gap-1.5 min-w-0">
                      <Sparkles className="size-3.5 shrink-0" />
                      <span className="truncate">
                        {suggestion.kind === 'assign'
                          ? `Looks like ${suggestion.profileName} (${Math.round(suggestion.similarity * 100)}% match)`
                          : `Similar to ${suggestion.otherName} (${Math.round(suggestion.similarity * 100)}% match)`}
                      </span>
                    </div>
                    {suggestion.kind === 'assign' ? (
                      <Button
                        size="xs"
                        variant="outline"
                        className="h-6 shrink-0 border-cyan-500/40 bg-cyan-500/15 text-cyan-200 hover:bg-cyan-500/25"
                        disabled={assignMutation.isPending}
                        onClick={() => assignMutation.mutate({ id: subject.id, profileId: suggestion.profileId })}
                      >
                        Assign to {suggestion.profileName}
                      </Button>
                    ) : (
                      <Button
                        size="xs"
                        variant="outline"
                        className="h-6 shrink-0 border-emerald-500/40 bg-emerald-500/15 text-emerald-200 hover:bg-emerald-500/25"
                        disabled={mergeMutation.isPending}
                        onClick={() => {
                          const keepName = suggestion.keepId === subject.id ? subject.displayName : suggestion.otherName
                          const dropName = suggestion.keepId === subject.id ? suggestion.otherName : subject.displayName
                          setConfirmOp({
                            title: `Merge ${dropName} into ${keepName}?`,
                            description: `Suggested at ${Math.round(suggestion.similarity * 100)}% similarity. ${keepName} is kept. There is no undo on this screen.`,
                            label: 'Merge',
                            destructive: true,
                            run: () => mergeMutation.mutateAsync({ id: suggestion.keepId, sourceId: suggestion.dropId }),
                          })
                        }}
                      >
                        <GitMerge className="size-3 mr-1" /> Merge Now
                      </Button>
                    )}
                  </div>
                )}

                {canEdit ? (
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    <Button size="xs" onClick={() => openActionModal(subject, 'register')}>
                      <UserRoundPlus className="size-3.5 mr-1" /> Register Profile
                    </Button>
                    <Button size="xs" variant="outline" onClick={() => openActionModal(subject, 'assign')}>
                      <UsersRound className="size-3.5 mr-1" /> Assign to Existing
                    </Button>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={async () => {
                        const name = await promptText({
                          title: 'Rename subject',
                          label: 'Subject name',
                          initialValue: subject.displayName,
                        })
                        if (name) renameMutation.mutate({ id: subject.id, name })
                      }}
                    >
                      <Pencil className="size-3 mr-1" /> Rename
                    </Button>

                    <select
                      aria-label={`Merge ${subject.displayName}`}
                      className="h-6 rounded-md border border-border bg-background px-2 text-xs text-muted-foreground hover:text-foreground"
                      defaultValue=""
                      onChange={(event) => {
                        const sourceId = event.target.value
                        if (sourceId) {
                          const sourceName = subjects.find((s) => s.id === sourceId)?.displayName ?? sourceId
                          setConfirmOp({
                            title: `Merge ${sourceName} into ${subject.displayName}?`,
                            description: `${subject.displayName} is kept. There is no undo on this screen.`,
                            label: 'Merge',
                            destructive: true,
                            run: () => mergeMutation.mutateAsync({ id: subject.id, sourceId }),
                          })
                          event.target.value = ''
                        }
                      }}
                    >
                      <option value="">Merge into group...</option>
                      {subjects
                        .filter((candidate) => candidate.id !== subject.id)
                        .map((candidate) => (
                          <option key={candidate.id} value={candidate.id}>
                            {candidate.displayName}
                          </option>
                        ))}
                    </select>
                  </div>
                ) : (
                  <div className="mt-2 text-[10px] text-muted-foreground italic">
                    Read-only surveillance capture (Registration requires Operator or Admin role)
                  </div>
                )}

                <div className="mt-2 flex flex-wrap gap-1.5">
                  {subject.eventIds.slice(0, 8).map((eventId) => (
                    <Button
                      key={eventId}
                      size="xs"
                      variant="ghost"
                      title={`Delete event ${eventId}`}
                      className="font-mono text-[10px] text-muted-foreground hover:text-destructive"
                      onClick={async () => {
                        const ok = await confirmAction({
                          title: 'Delete event?',
                          description: `Delete event ${eventId.slice(0, 8)}? This cannot be undone.`,
                          confirmLabel: 'Delete event',
                          destructive: true,
                        })
                        if (ok) deleteEventMutation.mutate({ subjectId: subject.id, eventId })
                      }}
                    >
                      {eventId.slice(0, 8)} <Trash2 className="size-2.5 ml-1" />
                    </Button>
                  ))}
                </div>
              </div>
              )
            })}

            {totalCount > PAGE_LIMIT && (
              <div className="flex items-center justify-between pt-2 border-t border-border/60 text-xs text-muted-foreground">
                <span>
                  Showing {offset + 1}–{Math.min(offset + subjects.length, totalCount)} of {totalCount}
                </span>
                <div className="flex items-center gap-1.5">
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={offset === 0}
                    onClick={() => setOffset((o) => Math.max(0, o - PAGE_LIMIT))}
                  >
                    Previous
                  </Button>
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={offset + subjects.length >= totalCount}
                    onClick={() => setOffset((o) => o + PAGE_LIMIT)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}

        {selectedSubject && (
          <Dialog open={!!selectedSubject} onOpenChange={(open) => !open && setSelectedSubject(null)}>
            <DialogContent className="sm:max-w-xl border-border/80 bg-card/95 backdrop-blur-xl shadow-2xl p-5">
              <DialogHeader className="gap-1 pb-2 border-b border-border/40">
                <div className="flex items-center gap-2">
                  <span className="flex size-8 items-center justify-center rounded-lg bg-rose-500/10 border border-rose-500/20 text-rose-500 shadow-sm">
                    <ScanFace className="size-4" />
                  </span>
                  <div>
                    <DialogTitle className="text-base font-semibold tracking-tight">
                      {modalMode === 'register' ? 'Register New Profile' : 'Assign to Existing Profile'}
                    </DialogTitle>
                    <DialogDescription className="text-xs text-muted-foreground">
                      Review captured biometric data and assign an identity or register as a new profile.
                    </DialogDescription>
                  </div>
                </div>
              </DialogHeader>

              {/* Mode Segmented Tab Selector */}
              <div className="grid grid-cols-2 rounded-lg border border-border/70 bg-muted/40 p-1 text-xs">
                <button
                  type="button"
                  onClick={() => setModalMode('register')}
                  className={cn(
                    'flex items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-all cursor-pointer',
                    modalMode === 'register'
                      ? 'bg-background text-foreground shadow-sm ring-1 ring-border/50'
                      : 'text-muted-foreground hover:text-foreground hover:bg-muted/30',
                  )}
                >
                  <UserRoundPlus className="size-3.5 text-rose-500" />
                  <span>Register New Profile</span>
                </button>
                <button
                  type="button"
                  onClick={() => setModalMode('assign')}
                  className={cn(
                    'flex items-center justify-center gap-1.5 rounded-md py-1.5 font-medium transition-all cursor-pointer',
                    modalMode === 'assign'
                      ? 'bg-background text-foreground shadow-sm ring-1 ring-border/50'
                      : 'text-muted-foreground hover:text-foreground hover:bg-muted/30',
                  )}
                >
                  <UsersRound className="size-3.5 text-primary" />
                  <span>Assign to Profile</span>
                </button>
              </div>

              {/* Biometric Subject Card */}
              <div className="flex flex-col sm:flex-row items-center sm:items-start gap-3.5 rounded-xl border border-border/70 bg-muted/20 p-3.5 shadow-inner">
                <div className="flex flex-col items-center gap-1.5 shrink-0">
                  <FaceTile
                    image={selectedSubject.thumbnail}
                    tone="rose"
                    size="lg"
                    flagged
                    className="size-20 rounded-lg shadow-md ring-2 ring-rose-500/30"
                  />
                  <Badge variant="outline" className="font-mono text-[10px] bg-rose-500/10 border-rose-500/30 text-rose-400">
                    {(selectedSubject.bestConfidence * 100).toFixed(1)}% confidence
                  </Badge>
                </div>

                <div className="min-w-0 flex-1 space-y-1.5 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <h4 className="font-semibold text-sm text-foreground truncate">
                      {selectedSubject.displayName}
                    </h4>
                    <Badge variant="secondary" className="font-mono text-[10px]">
                      {selectedSubject.captureCount} {selectedSubject.captureCount === 1 ? 'sighting' : 'sightings'}
                    </Badge>
                  </div>

                  <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-muted-foreground text-[11px]">
                    <div>
                      <span className="text-foreground/70 font-medium">Cameras:</span>{' '}
                      <span className="font-mono text-foreground">{selectedSubject.cameras.join(', ') || 'webcam'}</span>
                    </div>
                    <div>
                      <span className="text-foreground/70 font-medium">Recorded:</span>{' '}
                      <span className="font-mono">{formatTime(selectedSubject.firstSeen)} IST</span>
                    </div>
                  </div>
                </div>
              </div>

              {/* Mode-specific Forms */}
              {modalMode === 'register' ? (
                <form
                  onSubmit={(e) => {
                    e.preventDefault()
                    if (!regName.trim()) return
                    registerMutation.mutate({
                      id: selectedSubject.id,
                      name: regName.trim(),
                      role: regRole,
                      department: regDept.trim() || undefined,
                    })
                  }}
                  className="space-y-3 pt-1"
                >
                  <div className="space-y-1">
                    <Label htmlFor="reg-name" className="text-xs">Full Name *</Label>
                    <Input
                      id="reg-name"
                      required
                      autoFocus
                      placeholder="e.g. Alice Smith"
                      value={regName}
                      onChange={(e) => setRegName(e.target.value)}
                      className="h-8 text-xs"
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-2">
                    <div className="space-y-1">
                      <Label htmlFor="reg-role" className="text-xs">Role</Label>
                      <select
                        id="reg-role"
                        value={regRole}
                        onChange={(e) => setRegRole(e.target.value as ProfileRole)}
                        className="h-8 w-full rounded-md border border-border bg-background px-2 text-xs"
                      >
                        <option value="visitor">Visitor</option>
                        <option value="employee">Employee</option>
                        <option value="vip">VIP</option>
                        <option value="blacklist">Blacklist</option>
                        <option value="watchlist">Watchlist</option>
                      </select>
                    </div>

                    <div className="space-y-1">
                      <Label htmlFor="reg-dept" className="text-xs">Department (Optional)</Label>
                      <Input
                        id="reg-dept"
                        placeholder="e.g. Engineering"
                        value={regDept}
                        onChange={(e) => setRegDept(e.target.value)}
                        className="h-8 text-xs"
                      />
                    </div>
                  </div>

                  <DialogFooter className="mt-4 gap-2">
                    <Button type="button" variant="outline" size="sm" onClick={() => setSelectedSubject(null)}>
                      Cancel
                    </Button>
                    <Button type="submit" size="sm" disabled={!regName.trim() || registerMutation.isPending}>
                      {registerMutation.isPending ? 'Enrolling...' : 'Confirm & Register Profile'}
                    </Button>
                  </DialogFooter>
                </form>
              ) : (
                <div className="space-y-3 pt-1">
                  <div className="space-y-1.5">
                    <Label htmlFor="assign-profile" className="text-xs font-medium">Select Target Profile</Label>
                    <select
                      id="assign-profile"
                      value={assignProfileId}
                      onChange={(e) => setAssignProfileId(e.target.value)}
                      className="h-9 w-full rounded-md border border-border bg-background px-2.5 text-xs text-foreground focus:ring-1 focus:ring-primary focus:outline-none"
                    >
                      {profiles.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name} ({p.role}{p.department ? ` · ${p.department}` : ''}) — {p.embeddingCount} vectors
                        </option>
                      ))}
                    </select>
                  </div>

                  <DialogFooter className="mt-4 gap-2">
                    <Button type="button" variant="outline" size="sm" onClick={() => setSelectedSubject(null)}>
                      Cancel
                    </Button>
                    <Button
                      size="sm"
                      disabled={!assignProfileId || assignMutation.isPending}
                      onClick={() => {
                        if (assignProfileId) {
                          assignMutation.mutate({ id: selectedSubject.id, profileId: assignProfileId })
                        }
                      }}
                    >
                      {assignMutation.isPending ? 'Assigning...' : 'Assign to Profile'}
                    </Button>
                  </DialogFooter>
                </div>
              )}
            </DialogContent>
          </Dialog>
        )}
      </CardContent>
    </Card>
  )
}

export function ProfilesTab() {
  const { mode } = useDashboardMode()
  const { canEdit } = useCurrentUser()
  const queryClient = useQueryClient()
  const { data: profiles = [] } = useQuery({
    queryKey: ['profiles', mode],
    queryFn: () => fetchProfiles(mode),
  })
  const { data: dupes = [] } = useQuery({
    queryKey: ['duplicates'],
    queryFn: () => fetchDuplicates(),
  })
  const { data: suggestionsData } = useQuery({
    queryKey: ['unregistered-suggestions', mode ?? 'all', 'active'],
    queryFn: () => fetchSubjectSuggestions(mode, 30, null, true),
    staleTime: 2 * 60 * 1000,
    refetchOnWindowFocus: false,
  })
  const [showDedup, setShowDedup] = useState(false)
  const [onlyNeedsReindex, setOnlyNeedsReindex] = useState(false)
  const [reindexNotice, setReindexNotice] = useState<string | null>(null)
  const suggestionCount =
    (suggestionsData?.assign_suggestions.length ?? 0) +
    (suggestionsData?.merge_suggestions.length ?? 0)
  const totalActions = dupes.length + suggestionCount
  const hasActions = totalActions > 0
  const [role, setRole] = useState<'all' | ProfileRole>('all')
  const [query, setQuery] = useState('')
  const [view, setView] = useState<'registered' | 'unregistered'>('registered')
  const updateMutation = useMutation({
    mutationFn: ({ profileId, name, role, department }: { profileId: string; name: string; role: ProfileRole; department: string }) => updateProfile(profileId, { name, role, department }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['profiles'] }),
  })
  const deleteMutation = useMutation({
    mutationFn: deleteProfile,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['profiles'] }),
  })
  const clearVectorsMutation = useMutation({
    mutationFn: deleteProfileEmbeddings,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['profiles'] }),
  })
  const addPhotosMutation = useMutation({
    mutationFn: ({ profileId, files }: { profileId: string; files: File[] }) =>
      addProfileEmbeddings(profileId, files),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ['profiles'] })
      queryClient.invalidateQueries({ queryKey: ['unregistered-suggestions'] })
      setReindexNotice(`Indexed active-model photo(s) for ${updated.name}.`)
      setTimeout(() => setReindexNotice(null), 5000)
    },
    onError: (err: any) => notify.error(errorMessage('Failed to index photos', err)),
  })
  const reindexMutation = useMutation({
    mutationFn: reindexProfilesFromDetections,
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['profiles'] })
      queryClient.invalidateQueries({ queryKey: ['unregistered-suggestions'] })
      const msg =
        res.reindexed_count > 0
          ? `Auto-reindexed ${res.reindexed_count} profile(s) to ${res.active_model_version}.` +
            (res.still_missing_photos.length > 0
              ? ` Still need photos/assign: ${res.still_missing_photos.join(', ')}.`
              : '')
          : `No stored crops could be auto-reindexed. Upload a photo or assign an unknown capture for: ${res.still_missing_photos.join(', ')}.`
      setReindexNotice(msg)
      setTimeout(() => setReindexNotice(null), 9000)
    },
    onError: (err: any) => notify.error(errorMessage('Auto-reindex failed', err)),
  })

  const needsReindexProfiles = useMemo(
    () => profiles.filter((p) => p.needsReindexing),
    [profiles],
  )

  const filtered = useMemo(() => {
    return profiles.filter((p) => {
      if (role !== 'all' && p.role !== role) return false
      if (onlyNeedsReindex && !p.needsReindexing) return false
      if (query) {
        const q = query.toLowerCase()
        return (
          p.name.toLowerCase().includes(q) ||
          p.id.toLowerCase().includes(q) ||
          p.department.toLowerCase().includes(q)
        )
      }
      return true
    })
  }, [profiles, role, query, onlyNeedsReindex])

  const showDedupPanel = hasActions || showDedup

  return (
    <div className={cn("grid grid-cols-1 gap-4", showDedupPanel && "xl:grid-cols-[1fr_360px]")}>
      <div className="flex flex-col gap-4">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1 rounded-lg border border-border bg-muted/30 p-1 flex-1 max-w-md">
            <Button size="sm" variant={view === 'registered' ? 'secondary' : 'ghost'} className="flex-1" onClick={() => setView('registered')}>
              Registered Vectors ({profiles.length})
            </Button>
            <Button size="sm" variant={view === 'unregistered' ? 'secondary' : 'ghost'} className="flex-1" onClick={() => setView('unregistered')}>
              Unregistered Vectors
            </Button>
          </div>

          <Button
            size="sm"
            variant={showDedup ? "secondary" : "outline"}
            onClick={() => setShowDedup(!showDedup)}
            className="text-xs gap-1.5"
          >
            <Copy className="size-3.5" />
            <span>{hasActions ? `Review ${totalActions} Suggestions` : 'Deduplication Utility'}</span>
          </Button>
        </div>

        {view === 'unregistered' ? <WidgetBoundary name="Unregistered vectors" resetKeys={[mode]}><UnregisteredVectorsPanel profiles={profiles} /></WidgetBoundary> : <WidgetBoundary name="Enrolled directory" resetKeys={[mode]} render={() => <Card className="gap-0 py-0">
          <CardHeader className="border-b border-border py-3">
            <SectionHeading
              icon={UsersRound}
              title="Enrolled Directory"
              count={filtered.length}
              description="Registered identities and their vector index status"
              action={<EnrolmentModal />}
            />
            {needsReindexProfiles.length > 0 && (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                <div className="flex items-center gap-2 min-w-0">
                  <TriangleAlert className="size-4 text-amber-400 shrink-0" />
                  <span>
                    <strong>{needsReindexProfiles.length}</strong> profile(s) ({needsReindexProfiles.map((p) => p.name).slice(0, 5).join(', ')}
                    {needsReindexProfiles.length > 5 ? '…' : ''}) lack vectors for the active live model and won&apos;t match cameras until re-indexed.
                  </span>
                </div>
                <div className="flex items-center gap-1.5 shrink-0">
                  <Button
                    size="xs"
                    variant={onlyNeedsReindex ? 'secondary' : 'outline'}
                    onClick={() => setOnlyNeedsReindex((v) => !v)}
                  >
                    {onlyNeedsReindex ? 'Show All' : 'Filter Missing'}
                  </Button>
                  {canEdit && (
                    <Button
                      size="xs"
                      className="bg-amber-500 hover:bg-amber-400 text-black font-semibold gap-1"
                      disabled={reindexMutation.isPending}
                      onClick={() => reindexMutation.mutate()}
                    >
                      <RefreshCw className={cn('size-3', reindexMutation.isPending && 'animate-spin')} />
                      Auto-Reindex Crops
                    </Button>
                  )}
                </div>
              </div>
            )}
            {reindexNotice && (
              <div className="mt-2 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3 py-1.5 text-xs text-emerald-300">
                {reindexNotice}
              </div>
            )}
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search name / ID / department"
                className="h-8 w-60 text-xs"
              />
              <div className="flex flex-wrap gap-1.5">
                {ROLE_FILTERS.map((r) => (
                  <Button
                    key={r}
                    size="xs"
                    variant={role === r ? 'secondary' : 'ghost'}
                    className={cn('capitalize', role === r && 'ring-1 ring-inset ring-border')}
                    onClick={() => setRole(r)}
                  >
                    {r}
                  </Button>
                ))}
              </div>
            </div>
          </CardHeader>
          <CardContent className="p-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4 2xl:grid-cols-5">
              {filtered.map((p) => (
                <WidgetBoundary key={p.id} name={`Profile ${p.name}`}><ProfileCard
                  profile={p}
                  addingPhotos={addPhotosMutation.isPending}
                  onAddPhotos={(files) => addPhotosMutation.mutate({ profileId: p.id, files })}
                  onSave={(changes) => updateMutation.mutate({ profileId: p.id, ...changes })}
                  onClearVectors={async () => {
                    const ok = await confirmAction({
                      title: 'Remove all vectors?',
                      description: `Remove all ${p.embeddingCount} vectors for ${p.name}?`,
                      confirmLabel: 'Remove vectors',
                      destructive: true,
                    })
                    if (ok) clearVectorsMutation.mutate(p.id)
                  }}
                  onDelete={async () => {
                    const ok = await confirmAction({
                      title: 'Delete profile?',
                      description: `Delete ${p.name} and its vectors? Historical detections will remain.`,
                      confirmLabel: 'Delete profile',
                      destructive: true,
                    })
                    if (ok) deleteMutation.mutate(p.id)
                  }}
                /></WidgetBoundary>
              ))}
            </div>
          </CardContent>
        </Card>} />}
      </div>

      {showDedupPanel && <WidgetBoundary name="Deduplication" resetKeys={[mode]}><DedupPanel mode={mode} /></WidgetBoundary>}
    </div>
  )
}
