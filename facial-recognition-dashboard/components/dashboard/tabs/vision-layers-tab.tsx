'use client'

import { useMemo, useState } from 'react'
import { useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { AlertTriangle, BrainCircuit, CheckCircle2, Pencil, Plus, RotateCw, ShieldCheck, Trash2, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useCurrentUser } from '@/lib/auth-context'
import { Toggle, VisionLayerToggles } from '@/components/dashboard/vision-layer-toggles'
import { fetchCameras } from '@/lib/api/cameras'
import { confirmAction } from '@/lib/dialogs'
import {
  deleteVisionRule,
  fetchCameraRoiZones,
  fetchPpeStatus,
  fetchVisionLayers,
  fetchVisionRules,
  fetchVisionRuntimeStatus,
  updateVisionLayer,
  upsertVisionRule,
  type VisionDetectorLayer,
  type VisionPolicyRule,
} from '@/lib/api/vision-layers'
import { WidgetBoundary } from '@/components/ui/widget-boundary'

const RULE_TYPES: VisionPolicyRule['rule_type'][] = ['REQUIRED_OBJECTS', 'PROHIBITED_OBJECTS', 'HAZARD_PRESENCE']
const SEVERITIES: VisionPolicyRule['severity'][] = ['critical', 'high', 'medium', 'low']

const selectClass =
  'h-9 w-full rounded-md border border-border bg-background px-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/40'

function ChipPicker({
  options, value, onChange, disabled,
}: { options: { id: string; label: string }[]; value: string[]; onChange: (v: string[]) => void; disabled?: boolean }) {
  const toggle = (id: string) => {
    if (id === 'all') return onChange(value.includes('all') ? [] : ['all'])
    const without = value.filter((v) => v !== 'all')
    onChange(without.includes(id) ? without.filter((v) => v !== id) : [...without, id])
  }
  return (
    <div className="flex flex-wrap gap-1.5">
      {[{ id: 'all', label: 'All' }, ...options].map((o) => {
        const active = value.includes(o.id)
        return (
          <button
            key={o.id}
            type="button"
            disabled={disabled}
            onClick={() => toggle(o.id)}
            className={cn(
              'rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors',
              active ? 'border-primary/60 bg-primary/15 text-primary' : 'border-border text-muted-foreground hover:text-foreground',
              disabled && 'opacity-60 cursor-not-allowed',
            )}
          >
            {o.label}
          </button>
        )
      })}
    </div>
  )
}

const emptyRule = (): VisionPolicyRule => ({
  id: '',
  name: '',
  description: '',
  camera_ids: ['all'],
  zone_ids: ['all'],
  rule_type: 'REQUIRED_OBJECTS',
  target_detector: 'ppe_safety',
  required_labels: ['helmet', 'vest'],
  prohibited_labels: [],
  hazard_labels: [],
  severity: 'high',
  cooldown_sec: 60,
  enabled: true,
})

function slugify(s: string) {
  return 'rule_' + s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 40)
}

function labelsOf(rule: VisionPolicyRule) {
  if (rule.rule_type === 'REQUIRED_OBJECTS') return rule.required_labels
  if (rule.rule_type === 'PROHIBITED_OBJECTS') return rule.prohibited_labels
  return rule.hazard_labels
}

export function VisionLayersTab() {
  const qc = useQueryClient()
  const { isAdmin } = useCurrentUser()
  const [editing, setEditing] = useState<VisionPolicyRule | null>(null)
  const [isNew, setIsNew] = useState(false)
  const [labelsText, setLabelsText] = useState('')
  const [error, setError] = useState<string | null>(null)

  const layersQ = useQuery({ queryKey: ['vision-layers'], queryFn: () => fetchVisionLayers() })
  const rulesQ = useQuery({ queryKey: ['vision-rules'], queryFn: () => fetchVisionRules() })
  const ppeQ = useQuery({ queryKey: ['ppe-status'], queryFn: () => fetchPpeStatus() })
  const runtimeQ = useQuery({ queryKey: ['vision-runtime'], queryFn: () => fetchVisionRuntimeStatus() })
  const camerasQ = useQuery({ queryKey: ['cameras'], queryFn: () => fetchCameras() })
  const cameras = camerasQ.data ?? []
  const zoneQueries = useQueries({
    queries: cameras.map((c) => ({
      queryKey: ['roi-zones', c.id],
      queryFn: () => fetchCameraRoiZones(c.id),
      staleTime: 60_000,
    })),
  })

  const zoneOptions = useMemo(() => {
    const seen = new Map<string, string>()
    for (const c of cameras) if (c.zone) seen.set(c.zone, `${c.zone} (camera zone)`)
    zoneQueries.forEach((q) => (q.data ?? []).forEach((z) => seen.set(z.zone_id, `${z.zone_id} · ${z.name} (${z.camera_id})`)))
    return [...seen.entries()].map(([id, label]) => ({ id, label }))
  }, [cameras, zoneQueries])

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['vision-layers'] })
    qc.invalidateQueries({ queryKey: ['vision-rules'] })
  }

  const layerMut = useMutation({
    mutationFn: ({ id, updates }: { id: string; updates: Partial<VisionDetectorLayer> }) => updateVisionLayer(id, updates),
    onSuccess: invalidate,
    onError: (e: Error) => setError(e.message),
  })
  const ruleMut = useMutation({
    mutationFn: (rule: VisionPolicyRule) => upsertVisionRule(rule),
    onSuccess: () => { invalidate(); setEditing(null) },
    onError: (e: Error) => setError(e.message),
  })
  const deleteMut = useMutation({
    mutationFn: (id: string) => deleteVisionRule(id),
    onSuccess: invalidate,
    onError: (e: Error) => setError(e.message),
  })

  const layers = layersQ.data ?? []
  const rules = rulesQ.data ?? []
  const ppe = ppeQ.data

  const startEdit = (rule: VisionPolicyRule | null) => {
    setError(null)
    const r = rule ? { ...rule } : emptyRule()
    setIsNew(!rule)
    setEditing(r)
    setLabelsText(labelsOf(r).join(', '))
  }

  const saveRule = () => {
    if (!editing) return
    const labels = labelsText.split(',').map((s) => s.trim()).filter(Boolean)
    if (!editing.name.trim()) return setError('Give the rule a name.')
    if (labels.length === 0) return setError('Add at least one label.')
    const rule: VisionPolicyRule = {
      ...editing,
      id: editing.id || slugify(editing.name),
      required_labels: editing.rule_type === 'REQUIRED_OBJECTS' ? labels : [],
      prohibited_labels: editing.rule_type === 'PROHIBITED_OBJECTS' ? labels : [],
      hazard_labels: editing.rule_type === 'HAZARD_PRESENCE' ? labels : [],
      camera_ids: editing.camera_ids.length ? editing.camera_ids : ['all'],
      zone_ids: editing.zone_ids.length ? editing.zone_ids : ['all'],
    }
    ruleMut.mutate(rule)
  }

  const targetLayer = layers.find((l) => l.id === editing?.target_detector)

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-xl font-bold tracking-tight flex items-center gap-2">
            <BrainCircuit className="h-5 w-5 text-primary" /> AI Layers &amp; Safety Rules
          </h2>
          <p className="text-sm text-muted-foreground">
            Which detection layers run, and where they apply. PPE is only checked where a rule covers the camera or ROI zone.
          </p>
        </div>
        <Button variant="outline" size="sm" className="gap-2" onClick={() => { invalidate(); qc.invalidateQueries({ queryKey: ['ppe-status'] }) }}>
          <RotateCw className={cn('h-4 w-4', (layersQ.isFetching || rulesQ.isFetching) && 'animate-spin')} /> Refresh
        </Button>
      </div>

      {!isAdmin && (
        <div className="rounded-lg border border-border bg-muted/30 p-3 text-xs text-muted-foreground">
          Read-only: only administrators can change layers and rules.
        </div>
      )}
      {error && (
        <div className="flex items-center justify-between gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
          <span className="flex items-center gap-2"><AlertTriangle className="h-4 w-4" /> {error}</span>
          <button type="button" onClick={() => setError(null)} aria-label="Dismiss"><X className="h-4 w-4" /></button>
        </div>
      )}

      {/* PPE & Runtime status */}
      <WidgetBoundary name="Runtime status" render={() => (
      <>
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="border-border/40 bg-card/60">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold flex items-center gap-2"><ShieldCheck className="h-4 w-4 text-emerald-500" /> PPE detector</CardTitle>
              <CardDescription className="text-xs">What the server is running right now.</CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
              <div>
                <div className="text-muted-foreground">Model</div>
                {ppe?.model_loaded ? (
                  <div className="font-mono text-emerald-400">{ppe.model_file}</div>
                ) : (
                  <div className="text-amber-400">Not installed: colour fallback only (no helmet detection)</div>
                )}
              </div>
              <div>
                <div className="text-muted-foreground">Recognised items</div>
                <div>{ppe?.model_items?.length ? ppe.model_items.join(', ') : '—'}</div>
              </div>
              <div>
                <div className="text-muted-foreground">Colour fallbacks</div>
                <div>vest: {ppe?.vest_color_heuristic ? 'on' : 'off'} · helmet: {ppe?.helmet_color_heuristic ? 'on' : 'off'}</div>
              </div>
            </CardContent>
          </Card>

          <Card className="border-border/40 bg-card/60">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold flex items-center gap-2"><BrainCircuit className="h-4 w-4 text-primary" /> Execution Runtime</CardTitle>
              <CardDescription className="text-xs">Active inference hardware &amp; model availability.</CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
              <div>
                <div className="text-muted-foreground">Active Backend</div>
                <div className="font-mono text-emerald-400">{runtimeQ.data?.active_execution_backend || 'Loading...'}</div>
              </div>
              <div>
                <div className="text-muted-foreground">Detected Devices</div>
                <div className="font-mono">{runtimeQ.data ? [runtimeQ.data.cuda_available ? 'CUDA' : null, ...runtimeQ.data.openvino_devices].filter(Boolean).join(', ') || 'CPU' : '—'}</div>
              </div>
              <div>
                <div className="text-muted-foreground">Layer Weights</div>
                <div>{runtimeQ.data ? `${runtimeQ.data.models_installed.length} installed · ${runtimeQ.data.models_missing.length} missing` : '—'}</div>
              </div>
            </CardContent>
          </Card>
        </div>
      </>
      )} />

      {/* Where each layer runs: master / live / archive switches */}
      <WidgetBoundary name="Layer run switches">
        <section className="space-y-3">
          <h3 className="text-sm font-semibold">Where layers run</h3>
          <VisionLayerToggles />
        </section>
      </WidgetBoundary>

      {/* Layers */}
      <WidgetBoundary name="Detection layers" render={() => (
      <>
        <section className="space-y-3">
          <h3 className="text-sm font-semibold">Detection layers</h3>
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            {layers.map((layer) => (
              <Card key={layer.id} className={cn('border-border/40 bg-card/60', !layer.enabled && 'opacity-70')}>
                <CardHeader className="pb-2">
                  <div className="min-w-0">
                    <CardTitle className="text-sm font-semibold">{layer.name}</CardTitle>
                    <CardDescription className="text-xs">{layer.description}</CardDescription>
                  </div>
                </CardHeader>
                <CardContent className="space-y-2 text-xs">
                  <div className="flex flex-wrap gap-1.5">
                    <Badge variant="outline" className="text-[10px]">{layer.category}</Badge>
                    <Badge variant="outline" className="text-[10px]">{layer.target}</Badge>
                    {layer.model_available ? (
                      <Badge variant="outline" className="text-[10px] border-emerald-500/40 text-emerald-400">
                        <CheckCircle2 className="mr-1 h-3 w-3" /> model {layer.model_file}
                      </Badge>
                    ) : (
                      <Badge variant="outline" className="text-[10px] border-amber-500/40 text-amber-400">
                        model missing ({layer.model_path})
                      </Badge>
                    )}
                  </div>
                  <div className="text-muted-foreground">Labels: {layer.labels.join(', ')}</div>
                  <div className="flex items-center gap-2">
                    <Label className="text-xs text-muted-foreground" htmlFor={`conf-${layer.id}`}>Confidence</Label>
                    <Input
                      id={`conf-${layer.id}`}
                      type="number"
                      min={0.1}
                      max={1}
                      step={0.05}
                      defaultValue={layer.confidence_threshold}
                      disabled={!isAdmin}
                      className="h-7 w-20 text-xs"
                      onBlur={(e) => {
                        const v = Number(e.target.value)
                        if (v >= 0.1 && v <= 1 && v !== layer.confidence_threshold) {
                          layerMut.mutate({ id: layer.id, updates: { confidence_threshold: v } })
                        }
                      }}
                    />
                    <span className="text-muted-foreground">every {layer.frame_stride} frame(s)</span>
                  </div>
                </CardContent>
              </Card>
            ))}
            {layersQ.isLoading && <div className="text-sm text-muted-foreground">Loading layers…</div>}
          </div>
        </section>
      </>
      )} />

      {/* Rules */}
      <WidgetBoundary name="Rules table" render={() => (
      <>
        <section className="space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-semibold">Rules</h3>
            {isAdmin && (
              <Button size="sm" className="gap-1.5" onClick={() => startEdit(null)}>
                <Plus className="h-4 w-4" /> New rule
              </Button>
            )}
          </div>
          <div className="overflow-x-auto rounded-lg border border-border/60">
            <table className="w-full text-xs">
              <thead className="bg-muted/40 text-muted-foreground">
                <tr className="text-left">
                  <th className="px-3 py-2 font-medium">On</th>
                  <th className="px-3 py-2 font-medium">Rule</th>
                  <th className="px-3 py-2 font-medium">Type</th>
                  <th className="px-3 py-2 font-medium">Cameras</th>
                  <th className="px-3 py-2 font-medium">Zones</th>
                  <th className="px-3 py-2 font-medium">Labels</th>
                  <th className="px-3 py-2 font-medium">Severity</th>
                  <th className="px-3 py-2 font-medium text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {rules.map((rule) => (
                  <tr key={rule.id} className="border-t border-border/60 align-top">
                    <td className="px-3 py-2">
                      <Toggle
                        on={rule.enabled}
                        disabled={!isAdmin || ruleMut.isPending}
                        label={`Enable ${rule.name}`}
                        onChange={(v) => ruleMut.mutate({ ...rule, enabled: v })}
                      />
                    </td>
                    <td className="px-3 py-2">
                      <div className="font-medium text-foreground">{rule.name}</div>
                      <div className="text-muted-foreground">{rule.description}</div>
                    </td>
                    <td className="px-3 py-2 font-mono">{rule.rule_type}</td>
                    <td className="px-3 py-2">{rule.camera_ids.join(', ')}</td>
                    <td className="px-3 py-2">{rule.zone_ids.join(', ')}</td>
                    <td className="px-3 py-2">{labelsOf(rule).join(', ')}</td>
                    <td className="px-3 py-2">
                      <Badge variant="outline" className={cn('text-[10px]', rule.severity === 'critical' && 'border-rose-500/50 text-rose-400')}>
                        {rule.severity}
                      </Badge>
                    </td>
                    <td className="px-3 py-2 text-right whitespace-nowrap">
                      {isAdmin && (
                        <>
                          <Button size="xs" variant="ghost" onClick={() => startEdit(rule)} aria-label={`Edit ${rule.name}`}>
                            <Pencil className="h-3.5 w-3.5" />
                          </Button>
                          <Button
                            size="xs"
                            variant="ghost"
                            aria-label={`Delete ${rule.name}`}
                            onClick={async () => {
                              const ok = await confirmAction({
                                title: 'Delete rule?',
                                description: `Delete rule "${rule.name}"?`,
                                confirmLabel: 'Delete rule',
                                destructive: true,
                              })
                              if (ok) deleteMut.mutate(rule.id)
                            }}
                          >
                            <Trash2 className="h-3.5 w-3.5 text-destructive" />
                          </Button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
                {!rules.length && !rulesQ.isLoading && (
                  <tr><td colSpan={8} className="px-3 py-6 text-center text-muted-foreground">No rules yet.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </>
      )} />

      {/* Rule editor */}
      {editing && (
        <Card className="border-primary/40 bg-card">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="text-sm font-semibold">{isNew ? 'New rule' : `Edit rule: ${editing.name}`}</CardTitle>
              <button type="button" onClick={() => setEditing(null)} aria-label="Close editor"><X className="h-4 w-4" /></button>
            </div>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4 text-xs md:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="rule-name">Name</Label>
              <Input id="rule-name" value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="rule-desc">Description</Label>
              <Input id="rule-desc" value={editing.description} onChange={(e) => setEditing({ ...editing, description: e.target.value })} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="rule-type">Type</Label>
              <select id="rule-type" className={selectClass} value={editing.rule_type}
                onChange={(e) => setEditing({ ...editing, rule_type: e.target.value as VisionPolicyRule['rule_type'] })}>
                {RULE_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="rule-layer">Detection layer</Label>
              <select id="rule-layer" className={selectClass} value={editing.target_detector ?? ''}
                onChange={(e) => setEditing({ ...editing, target_detector: e.target.value || null })}>
                {layers.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
              </select>
            </div>
            <div className="space-y-1.5 md:col-span-2">
              <Label>Cameras</Label>
              <ChipPicker options={cameras.map((c) => ({ id: c.id, label: c.name || c.id }))} value={editing.camera_ids}
                onChange={(v) => setEditing({ ...editing, camera_ids: v })} />
            </div>
            <div className="space-y-1.5 md:col-span-2">
              <Label>Zones</Label>
              <ChipPicker options={zoneOptions} value={editing.zone_ids} onChange={(v) => setEditing({ ...editing, zone_ids: v })} />
              <p className="text-muted-foreground">
                A person is in an ROI zone when they stand in it or overlap it. A zone rule never applies where the zone is unknown.
              </p>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="rule-labels">
                {editing.rule_type === 'REQUIRED_OBJECTS' ? 'Required' : editing.rule_type === 'PROHIBITED_OBJECTS' ? 'Prohibited' : 'Hazard'} labels (comma-separated)
              </Label>
              <Input id="rule-labels" value={labelsText} onChange={(e) => setLabelsText(e.target.value)} />
              {targetLayer && <p className="text-muted-foreground">Layer labels: {targetLayer.labels.join(', ')}</p>}
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label htmlFor="rule-sev">Severity</Label>
                <select id="rule-sev" className={selectClass} value={editing.severity}
                  onChange={(e) => setEditing({ ...editing, severity: e.target.value as VisionPolicyRule['severity'] })}>
                  {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="rule-cool">Alert cooldown (s)</Label>
                <Input id="rule-cool" type="number" min={0} value={editing.cooldown_sec}
                  onChange={(e) => setEditing({ ...editing, cooldown_sec: Number(e.target.value) })} />
              </div>
            </div>
            <div className="flex items-center justify-end gap-2 md:col-span-2">
              <Button variant="outline" size="sm" onClick={() => setEditing(null)}>Cancel</Button>
              <Button size="sm" onClick={saveRule} disabled={ruleMut.isPending}>{ruleMut.isPending ? 'Saving…' : 'Save rule'}</Button>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}
