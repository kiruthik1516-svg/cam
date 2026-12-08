'use client'

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { acknowledgeAlert } from '@/lib/api'
import { notify } from '@/lib/notify'
import type { Alert } from '@/lib/types'

type Snapshots = [readonly unknown[], Alert[] | undefined][]

function markAcknowledged(ids: Set<string>) {
  return (old: Alert[] | undefined) =>
    Array.isArray(old) ? old.map((a) => (ids.has(a.id) ? { ...a, acknowledged: true } : a)) : old
}

/**
 * Acknowledge an alert with an optimistic update across EVERY cached alert list
 * (keys are ['alerts', mode, batchId], so a prefix match is required), and a
 * real rollback if the server rejects it. The UI only ever shows "acknowledged"
 * while the cache says so, so a failed POST can't leave a false "handled" state.
 */
export function useAcknowledgeAlert() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (id: string) => acknowledgeAlert(id, true),
    onMutate: async (id: string) => {
      await queryClient.cancelQueries({ queryKey: ['alerts'] })
      const snapshots = queryClient.getQueriesData<Alert[]>({ queryKey: ['alerts'] })
      queryClient.setQueriesData<Alert[]>({ queryKey: ['alerts'] }, markAcknowledged(new Set([id])))
      return { snapshots }
    },
    onError: (_err, _id, context) => {
      context?.snapshots.forEach(([key, data]) => queryClient.setQueryData(key, data))
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['alerts'] })
    },
  })
}

/**
 * Acknowledge several alerts at once (a repeat group). There is no bulk endpoint, so this
 * issues one request per id. Optimistic, but only the ids that actually failed are rolled
 * back, and the operator is told exactly how many did not go through.
 */
export function useAcknowledgeAlerts() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: async (ids: string[]) => {
      const settled = await Promise.allSettled(ids.map((id) => acknowledgeAlert(id, true)))
      const failed = ids.filter((_, i) => settled[i].status === 'rejected')
      return { total: ids.length, failed }
    },
    onMutate: async (ids: string[]) => {
      await queryClient.cancelQueries({ queryKey: ['alerts'] })
      const snapshots: Snapshots = queryClient.getQueriesData<Alert[]>({ queryKey: ['alerts'] })
      queryClient.setQueriesData<Alert[]>({ queryKey: ['alerts'] }, markAcknowledged(new Set(ids)))
      return { snapshots }
    },
    onSuccess: ({ total, failed }, _ids, context) => {
      if (failed.length === 0) return
      // Put back only what the server did not accept.
      const failedSet = new Set(failed)
      context?.snapshots.forEach(([key, data]) => {
        queryClient.setQueryData<Alert[]>(key, (current) =>
          Array.isArray(current)
            ? current.map((a) =>
                failedSet.has(a.id) ? (data?.find((o) => o.id === a.id) ?? { ...a, acknowledged: false }) : a,
              )
            : current,
        )
      })
      notify.error(`${failed.length} of ${total} alerts could not be acknowledged and are still open.`)
    },
    onError: (_err, _ids, context) => {
      context?.snapshots.forEach(([key, data]) => queryClient.setQueryData(key, data))
      notify.error('Acknowledge failed. The alerts are still open.')
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['alerts'] })
    },
  })
}
