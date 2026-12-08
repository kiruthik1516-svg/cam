'use client'

import type { ReactNode } from 'react'
import { useSyncExternalStore } from 'react'

/**
 * Promise-based replacements for window.confirm() / window.prompt().
 *
 *   if (!(await confirmAction({ title: 'Delete rule?', destructive: true }))) return
 *   const name = await promptText({ title: 'Rename subject', initialValue: old })
 *
 * Requests queue, so two calls never stack dialogs. Dismissing (Esc, backdrop, Cancel)
 * resolves false / null: the safe "do nothing" answer. <DialogHost /> renders them.
 */
export interface ConfirmOptions {
  title: string
  description?: ReactNode
  confirmLabel?: string
  cancelLabel?: string
  destructive?: boolean
}

export interface PromptOptions {
  title: string
  description?: ReactNode
  label?: string
  initialValue?: string
  confirmLabel?: string
  cancelLabel?: string
}

export type DialogRequest =
  | { kind: 'confirm'; id: number; options: ConfirmOptions; resolve: (ok: boolean) => void }
  | { kind: 'prompt'; id: number; options: PromptOptions; resolve: (value: string | null) => void }

let queue: DialogRequest[] = []
let nextId = 1
const listeners = new Set<() => void>()

function emit() {
  for (const l of listeners) l()
}

function subscribe(l: () => void) {
  listeners.add(l)
  return () => {
    listeners.delete(l)
  }
}

export function confirmAction(options: ConfirmOptions): Promise<boolean> {
  return new Promise((resolve) => {
    queue = [...queue, { kind: 'confirm', id: nextId++, options, resolve }]
    emit()
  })
}

export function promptText(options: PromptOptions): Promise<string | null> {
  return new Promise((resolve) => {
    queue = [...queue, { kind: 'prompt', id: nextId++, options, resolve }]
    emit()
  })
}

/** Called by <DialogHost /> once the request has been answered. */
export function settleDialog(id: number) {
  const next = queue.filter((r) => r.id !== id)
  if (next.length !== queue.length) {
    queue = next
    emit()
  }
}

/** The request currently shown (head of the queue), or null. */
export function useActiveDialog(): DialogRequest | null {
  return useSyncExternalStore(
    subscribe,
    () => queue[0] ?? null,
    () => null,
  )
}
