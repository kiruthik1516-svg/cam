'use client'

import { useSyncExternalStore } from 'react'

/**
 * Non-blocking notifications that replace window.alert().
 * - Errors persist until dismissed (an operator must not miss a failed action).
 * - Info / success auto-dismiss.
 * Callable from anywhere (event handlers, mutation callbacks) without a hook.
 */
export type NotifyKind = 'error' | 'success' | 'info'

export interface Notice {
  id: number
  kind: NotifyKind
  message: string
}

const AUTO_DISMISS_MS: Record<NotifyKind, number | null> = {
  error: null,
  success: 6_000,
  info: 8_000,
}
const MAX_VISIBLE = 4

let notices: Notice[] = []
let nextId = 1
const listeners = new Set<() => void>()
const timers = new Map<number, ReturnType<typeof setTimeout>>()

function emit() {
  for (const l of listeners) l()
}

export function dismissNotice(id: number) {
  const t = timers.get(id)
  if (t) {
    clearTimeout(t)
    timers.delete(id)
  }
  const next = notices.filter((n) => n.id !== id)
  if (next.length !== notices.length) {
    notices = next
    emit()
  }
}

function push(kind: NotifyKind, message: string) {
  // Collapse an identical message that is already showing (e.g. repeated failures).
  if (notices.some((n) => n.kind === kind && n.message === message)) return
  const id = nextId++
  notices = [...notices, { id, kind, message }].slice(-MAX_VISIBLE)
  const ms = AUTO_DISMISS_MS[kind]
  if (ms) timers.set(id, setTimeout(() => dismissNotice(id), ms))
  emit()
}

export const notify = {
  error: (message: string) => push('error', message),
  success: (message: string) => push('success', message),
  info: (message: string) => push('info', message),
}

/** Prefix + the reason from an unknown thrown value, e.g. "Failed to merge: <reason>". */
export function errorMessage(prefix: string, err: unknown): string {
  const reason =
    err instanceof Error
      ? err.message
      : typeof err === 'string'
        ? err
        : (err as { message?: string } | null)?.message
  return `${prefix}: ${reason || 'Unknown error'}`
}

function subscribe(l: () => void) {
  listeners.add(l)
  return () => {
    listeners.delete(l)
  }
}

export function useNotices(): Notice[] {
  return useSyncExternalStore(
    subscribe,
    () => notices,
    () => notices,
  )
}
