'use client'

import { useSyncExternalStore } from 'react'

/**
 * One shared 1 s clock for every "updated Ns ago" label, so N widgets cost one timer.
 * The timer only runs while at least one component is subscribed.
 */
let now = 0
let timer: ReturnType<typeof setInterval> | null = null
const listeners = new Set<() => void>()

function tick() {
  now = Date.now()
  for (const l of listeners) l()
}

function subscribe(l: () => void) {
  listeners.add(l)
  if (!timer) {
    now = Date.now()
    timer = setInterval(tick, 1000)
  }
  return () => {
    listeners.delete(l)
    if (listeners.size === 0 && timer) {
      clearInterval(timer)
      timer = null
    }
  }
}

/** Current time in ms, refreshed every second. 0 during server render. */
export function useNow(): number {
  return useSyncExternalStore(
    subscribe,
    () => now || (now = Date.now()),
    () => 0,
  )
}
