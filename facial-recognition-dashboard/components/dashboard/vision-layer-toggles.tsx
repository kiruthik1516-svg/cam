'use client'

import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge } from '@/components/ui/badge'
import { AlertTriangle, CheckCircle2, CircleSlash, Film, Radio } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useCurrentUser } from '@/lib/auth-context'
import { fetchVisionLayers, updateVisionLayer, type VisionDetectorLayer } from '@/lib/api/vision-layers'

export function Toggle({
  on, disabled, onChange, label,
}: { on: boolean; disabled?: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={() => onChange(!on)}
      className={cn(
        'relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors',
        on ? 'bg-emerald-500/80 border-emerald-500' : 'bg-muted border-border',
        disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer',
      )}
    >
      <span className={cn('inline-block size-3.5 rounded-full bg-white shadow transition-transform', on ? 'translate-x-4' : 'translate-x-0.5')} />
    </button>
  )
}

type Switch = 'enabled' | 'enabled_live' | 'enabled_archive'

/** What the layer will actually do right now, in one short phrase. */
function effectiveStatus(layer: VisionDetectorLayer) {
  if (!layer.enabled) return { tone: 'off', text: 'Off' }
  if (!layer.pipeline_connected) return { tone: 'warn', text: 'Not connected to the pipelines yet' }
  if (!layer.model_available && layer.id !== 'ppe_safety') return { tone: 'warn', text: 'Model not installed' }
  const live = layer.enabled_live !== false
  const archive = layer.enabled_archive !== false
  if (live && archive) return { tone: 'on', text: 'Running on live and archive' }
  if (live) return { tone: 'on', text: 'Running on live only' }
  if (archive) return { tone: 'on', text: 'Running on archive only' }
  return { tone: 'off', text: 'On, but both live and archive are off' }
}

/**
 * Per-layer switches: master on/off plus separate Live and Archive switches.
 * Used in the "AI Layers & Rules" tab and in Settings -> AI Layers. Only administrators can change them.
 */
export function VisionLayerToggles({ compact = false }: { compact?: boolean }) {
  const qc = useQueryClient()
  const { isAdmin } = useCurrentUser()
  const [error, setError] = useState<string | null>(null)
  const layersQ = useQuery({ queryKey: ['vision-layers'], queryFn: () => fetchVisionLayers() })

  const mut = useMutation({
    mutationFn: ({ id, field, value }: { id: string; field: Switch; value: boolean }) =>
      updateVisionLayer(id, { [field]: value }),
    // Optimistic update so the switch moves immediately
    onMutate: async ({ id, field, value }) => {
      setError(null)
      await qc.cancelQueries({ queryKey: ['vision-layers'] })
      const prev = qc.getQueryData<VisionDetectorLayer[]>(['vision-layers'])
      qc.setQueryData<VisionDetectorLayer[]>(['vision-layers'], (old) =>
        (old ?? []).map((l) => (l.id === id ? { ...l, [field]: value } : l)))
      return { prev }
    },
    onError: (e: Error, _v, ctx) => {
      if (ctx?.prev) qc.setQueryData(['vision-layers'], ctx.prev)
      setError(e.message)
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['vision-layers'] })
      qc.invalidateQueries({ queryKey: ['ppe-status'] })
    },
  })

  const layers = layersQ.data ?? []
  const set = (layer: VisionDetectorLayer, field: Switch, value: boolean) =>
    mut.mutate({ id: layer.id, field, value })

  return (
    <div className="space-y-2">
      {!isAdmin && (
        <p className="text-[11px] text-muted-foreground">Read-only: only administrators can switch layers on or off.</p>
      )}
      {error && (
        <div className="flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
          <AlertTriangle className="h-3.5 w-3.5" /> {error}
        </div>
      )}
      <div className="overflow-x-auto rounded-lg border border-border/60">
        <table className="w-full text-xs">
          <thead className="bg-muted/40 text-muted-foreground">
            <tr className="text-left">
              <th className="px-3 py-2 font-medium">Layer</th>
              <th className="px-3 py-2 font-medium text-center">On</th>
              <th className="px-3 py-2 font-medium text-center"><span className="inline-flex items-center gap-1"><Radio className="h-3 w-3" /> Live</span></th>
              <th className="px-3 py-2 font-medium text-center"><span className="inline-flex items-center gap-1"><Film className="h-3 w-3" /> Archive</span></th>
              {!compact && <th className="px-3 py-2 font-medium">Status</th>}
            </tr>
          </thead>
          <tbody>
            {layers.map((layer) => {
              const status = effectiveStatus(layer)
              const disabled = !isAdmin || mut.isPending
              return (
                <tr key={layer.id} className="border-t border-border/60">
                  <td className="px-3 py-2">
                    <div className="font-medium text-foreground">{layer.name}</div>
                    {compact && <div className="text-[10px] text-muted-foreground">{status.text}</div>}
                  </td>
                  <td className="px-3 py-2 text-center">
                    <Toggle on={layer.enabled} disabled={disabled} label={`${layer.name}: on/off`}
                      onChange={(v) => set(layer, 'enabled', v)} />
                  </td>
                  <td className="px-3 py-2 text-center">
                    <Toggle on={layer.enabled_live !== false} disabled={disabled || !layer.enabled}
                      label={`${layer.name}: live cameras`} onChange={(v) => set(layer, 'enabled_live', v)} />
                  </td>
                  <td className="px-3 py-2 text-center">
                    <Toggle on={layer.enabled_archive !== false} disabled={disabled || !layer.enabled}
                      label={`${layer.name}: archive footage`} onChange={(v) => set(layer, 'enabled_archive', v)} />
                  </td>
                  {!compact && (
                    <td className="px-3 py-2">
                      <Badge variant="outline" className={cn('text-[10px] gap-1',
                        status.tone === 'on' && 'border-emerald-500/40 text-emerald-400',
                        status.tone === 'warn' && 'border-amber-500/40 text-amber-400')}>
                        {status.tone === 'on' ? <CheckCircle2 className="h-3 w-3" /> : status.tone === 'warn' ? <AlertTriangle className="h-3 w-3" /> : <CircleSlash className="h-3 w-3" />}
                        {status.text}
                      </Badge>
                    </td>
                  )}
                </tr>
              )
            })}
            {layersQ.isLoading && (
              <tr><td colSpan={5} className="px-3 py-4 text-center text-muted-foreground">Loading layers…</td></tr>
            )}
          </tbody>
        </table>
      </div>
      <p className="text-[10px] text-muted-foreground">
        Live = camera streams. Archive = imported CCTV footage. A layer only runs where it is switched on and, for PPE,
        where a rule covers the camera or zone. Changes apply immediately to new detections.
      </p>
    </div>
  )
}
