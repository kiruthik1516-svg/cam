'use client'

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { acknowledgeAlert } from '@/lib/api'
import type { Alert } from '@/lib/types'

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
      queryClient.setQueriesData<Alert[]>({ queryKey: ['alerts'] }, (old) =>
        Array.isArray(old) ? old.map((a) => (a.id === id ? { ...a, acknowledged: true } : a)) : old,
      )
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
