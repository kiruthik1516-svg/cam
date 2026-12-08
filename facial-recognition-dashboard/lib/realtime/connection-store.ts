/**
 * Connection state for the realtime channels, kept outside React so the socket layer can
 * write to it and any component can read it (useSyncExternalStore).
 *
 * The backend sends NO heartbeat: channels are silent until something happens, so "no
 * message for N seconds" is normal on a quiet site and must never be read as "stale".
 * Freshness is therefore judged from a polled REST query (see RealtimeProvider), and the
 * sockets only answer "is the pipe open?".
 */
import { useEffect, useState, useSyncExternalStore } from 'react'
import type { SocketEvent } from '@/lib/api/websockets'

export type Channel = 'alerts' | 'cameras' | 'kpis'
export const CHANNELS: readonly Channel[] = ['alerts', 'cameras', 'kpis']

export interface ChannelState {
  status: 'connecting' | 'open' | 'closed'
  /** Consecutive failed connection attempts since the last successful open. */
  attempt: number
  /** Open: when it opened. Not open: when the outage began (kept across retries). ms since epoch. */
  since: number
  lastMessageAt: number | null
}

export interface ConnectionSnapshot {
  channels: Record<Channel, ChannelState>
  /** Last time the polled freshness probe succeeded. */
  lastDataAt: number | null
  /** The latest freshness probe failed. */
  dataError: boolean
}

/** Sockets open but the freshness probe has not succeeded for this long ⇒ STALE. */
export const STALE_AFTER_MS = 45_000
/** Reconnecting for this long ⇒ report OFFLINE rather than RECONNECTING. */
export const OFFLINE_AFTER_MS = 30_000

const initialChannel = (): ChannelState => ({
  status: 'connecting',
  attempt: 0,
  since: Date.now(),
  lastMessageAt: null,
})

const createInitial = (): ConnectionSnapshot => ({
  channels: { alerts: initialChannel(), cameras: initialChannel(), kpis: initialChannel() },
  lastDataAt: null,
  dataError: false,
})

let snapshot: ConnectionSnapshot = createInitial()
const listeners = new Set<() => void>()

function commit(next: ConnectionSnapshot) {
  snapshot = next
  listeners.forEach((l) => l())
}

export const connectionStore = {
  subscribe(listener: () => void) {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },
  getSnapshot: () => snapshot,
  reportSocket(channel: Channel, event: SocketEvent) {
    const prev = snapshot.channels[channel]
    const now = Date.now()
    let next: ChannelState
    switch (event.type) {
      // `since` = when the channel last became unhealthy, so retries must NOT restart the
      // outage clock; only a successful open does.
      case 'connecting':
        next = { ...prev, status: 'connecting', attempt: event.attempt, since: prev.status === 'open' ? now : prev.since }
        break
      case 'open':
        next = { ...prev, status: 'open', attempt: 0, since: now }
        break
      case 'closed':
        next = { ...prev, status: 'closed', attempt: event.attempt, since: prev.status === 'open' ? now : prev.since }
        break
      case 'message':
        // Messages are not a liveness signal (see header comment); only recorded for diagnostics.
        next = { ...prev, lastMessageAt: now }
        break
    }
    commit({ ...snapshot, channels: { ...snapshot.channels, [channel]: next } })
  },
  reportData(lastDataAt: number | null, dataError: boolean) {
    if (snapshot.lastDataAt === lastDataAt && snapshot.dataError === dataError) return
    commit({ ...snapshot, lastDataAt, dataError })
  },
  reset() {
    commit(createInitial())
  },
}

export type ConnectionState = 'connecting' | 'live' | 'reconnecting' | 'stale' | 'offline'

export interface ConnectionStatus {
  state: ConnectionState
  /** Highest consecutive-failure count across channels (reconnecting). */
  attempt: number
  /** Seconds since the last good data (stale), or since the outage began (reconnecting/offline). */
  seconds: number | null
  /** Channels that are not open. */
  down: Channel[]
}

/** Pure: derive what the header should say. Fails closed — nothing is "live" unless proven. */
export function deriveConnection(s: ConnectionSnapshot, now: number, browserOnline = true): ConnectionStatus {
  const down = CHANNELS.filter((c) => s.channels[c].status !== 'open')
  const attempt = Math.max(...CHANNELS.map((c) => s.channels[c].attempt))

  if (!browserOnline) {
    const since = Math.min(...CHANNELS.map((c) => s.channels[c].since))
    return { state: 'offline', attempt, seconds: Math.max(0, Math.floor((now - since) / 1000)), down: [...CHANNELS] }
  }

  if (down.length > 0) {
    // First connection attempt in flight and nothing has failed yet.
    if (down.every((c) => s.channels[c].status === 'connecting' && s.channels[c].attempt === 0)) {
      return { state: 'connecting', attempt: 0, seconds: null, down }
    }
    const outageStart = Math.min(...down.map((c) => s.channels[c].since))
    const outageMs = Math.max(0, now - outageStart)
    return {
      state: outageMs >= OFFLINE_AFTER_MS ? 'offline' : 'reconnecting',
      attempt,
      seconds: Math.floor(outageMs / 1000),
      down,
    }
  }

  // Every socket is open. Is the data behind them actually fresh?
  if (s.lastDataAt === null) {
    return { state: s.dataError ? 'stale' : 'connecting', attempt: 0, seconds: null, down: [] }
  }
  const age = now - s.lastDataAt
  if (s.dataError || age > STALE_AFTER_MS) {
    return { state: 'stale', attempt: 0, seconds: Math.floor(age / 1000), down: [] }
  }
  return { state: 'live', attempt: 0, seconds: null, down: [] }
}

/** Pure: every socket open and the freshness probe succeeding (no clock involved). */
export function isRealtimeHealthy(s: ConnectionSnapshot): boolean {
  return CHANNELS.every((c) => s.channels[c].status === 'open') && s.lastDataAt !== null && !s.dataError
}

/**
 * Boolean subscription: re-renders only when healthy <-> unhealthy flips, never on the
 * clock tick, so it is safe to call from large components that own polling queries.
 */
export function useRealtimeHealthy(): boolean {
  return useSyncExternalStore(
    connectionStore.subscribe,
    () => isRealtimeHealthy(connectionStore.getSnapshot()),
    () => false,
  )
}

/** React hook: current connection status, re-evaluated every second so ages tick. */
export function useConnectionStatus(): ConnectionStatus {
  const snap = useSyncExternalStore(connectionStore.subscribe, connectionStore.getSnapshot, connectionStore.getSnapshot)
  const [now, setNow] = useState(() => Date.now())
  const [online, setOnline] = useState(true)

  useEffect(() => {
    setOnline(navigator.onLine)
    const on = () => setOnline(true)
    const off = () => setOnline(false)
    window.addEventListener('online', on)
    window.addEventListener('offline', off)
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => {
      window.removeEventListener('online', on)
      window.removeEventListener('offline', off)
      window.clearInterval(id)
    }
  }, [])

  return deriveConnection(snap, now, online)
}
