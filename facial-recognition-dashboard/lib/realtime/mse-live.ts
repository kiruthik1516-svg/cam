/**
 * Live camera video through the backend's /ws/live/{cameraId}: the camera's own compressed stream as fMP4
 * fragments (from the go2rtc relay), played with Media Source Extensions, plus {"type":"overlay"} messages with
 * the AI's current boxes. Far lighter than MJPEG (about 1 Mbit/s per camera instead of ~20) and plays at the
 * camera's full frame rate.
 */
import { IS_SAME_ORIGIN, getStoredToken, getWsBase } from '@/lib/api/config'

export interface OverlayTrack {
  bbox: [number, number, number, number]
  id: number | null
  identity: string | null
  recognized: boolean
  score: number
  static: boolean
}
export interface OverlayFace {
  bbox: [number, number, number, number]
  name: string
  score: number
  recognized: boolean
}
export interface OverlayObject {
  bbox: [number, number, number, number]
  label: string
  conf: number
}
export interface OverlayZone {
  name: string
  polygon: [number, number][]
  triggered: boolean
}
export interface OverlayData {
  type: 'overlay'
  w: number
  h: number
  tracks: OverlayTrack[]
  faces: OverlayFace[]
  objects: OverlayObject[]
  zones: OverlayZone[]
}

// Codec strings offered to the relay; it answers with the one the camera actually uses.
const CODECS = [
  'avc1.640029', 'avc1.64002A', 'avc1.640033', 'avc1.4D401F', 'avc1.42E01E',
  'hvc1.1.6.L153.B0', 'hvc1.1.6.L120.90', 'hev1.1.6.L153.B0',
  'mp4a.40.2', 'mp4a.40.5', 'flac', 'opus',
]

type MediaSourceCtor = typeof MediaSource

function mediaSourceCtor(): MediaSourceCtor | null {
  if (typeof window === 'undefined') return null
  const w = window as unknown as { ManagedMediaSource?: MediaSourceCtor; MediaSource?: MediaSourceCtor }
  return w.ManagedMediaSource ?? w.MediaSource ?? null
}

export function liveVideoSupported(): boolean {
  return mediaSourceCtor() !== null && typeof WebSocket !== 'undefined'
}

/**
 * 'grid': small tiles, always the relay's scaled H.264 copy (plays everywhere, light to decode twelve at once).
 * 'full': one camera large; the camera's own stream when this browser decodes H.265, else a full-size H.264 copy.
 */
export type LiveQuality = 'grid' | 'full'

function hevcSupported(MS: MediaSourceCtor): boolean {
  return ['hvc1.1.6.L120.90', 'hev1.1.6.L120.90', 'hvc1.1.6.L93.B0'].some((c) =>
    MS.isTypeSupported(`video/mp4; codecs="${c}"`),
  )
}

function liveUrl(cameraId: string, variant: string): string {
  const params = new URLSearchParams({ v: variant })
  // Same origin: the HttpOnly session cookie authenticates the socket, so no token ends up in URLs or logs.
  const token = IS_SAME_ORIGIN ? null : getStoredToken()
  if (token) params.set('token', token)
  return `${getWsBase()}/ws/live/${encodeURIComponent(cameraId)}?${params}`
}

export interface LivePlayerHandlers {
  onOverlay?: (data: OverlayData) => void
  /** Video is playing. */
  onPlaying?: () => void
  /** Live video stopped or cannot start; `everPlayed` tells a mid-stream drop from an unsupported browser. */
  onFail?: (reason: string, everPlayed: boolean) => void
}

/** Start live playback into `video`. Returns a stop function. */
export function startLivePlayer(
  video: HTMLVideoElement,
  cameraId: string,
  handlers: LivePlayerHandlers,
  quality: LiveQuality = 'grid',
): () => void {
  const MS = mediaSourceCtor()
  let stopped = false
  let everPlayed = false
  let ws: WebSocket | null = null
  let sb: SourceBuffer | null = null
  const queue: Uint8Array[] = []
  let startTimer: ReturnType<typeof setTimeout> | null = null
  let stallTimer: ReturnType<typeof setInterval> | null = null
  let lastTime = -1
  let stalledFor = 0

  const stop = () => {
    if (stopped) return
    stopped = true
    if (startTimer) clearTimeout(startTimer)
    if (stallTimer) clearInterval(stallTimer)
    video.removeEventListener('playing', onPlayingEvt)
    if (ws) {
      ws.onclose = null
      ws.onmessage = null
      try { ws.close() } catch { /* already closed */ }
    }
    try { video.pause() } catch { /* ignore */ }
    video.removeAttribute('src')
    try { video.load() } catch { /* ignore */ }
  }
  const fail = (reason: string) => {
    if (stopped) return
    stop()
    handlers.onFail?.(reason, everPlayed)
  }
  function onPlayingEvt() {
    if (!everPlayed) {
      everPlayed = true
      if (startTimer) clearTimeout(startTimer)
    }
    handlers.onPlaying?.()
  }

  if (!MS) {
    queueMicrotask(() => handlers.onFail?.('no-mse', false))
    return () => {}
  }

  const ms = new MS()
  video.muted = true
  video.playsInline = true
  // Required by ManagedMediaSource (iPhone/iPad Safari).
  ;(video as HTMLVideoElement & { disableRemotePlayback: boolean }).disableRemotePlayback = true
  video.addEventListener('playing', onPlayingEvt)
  video.src = URL.createObjectURL(ms)
  startTimer = setTimeout(() => fail('start-timeout'), 12000)

  const pump = () => {
    if (!sb || sb.updating || stopped) return
    if (queue.length) {
      let size = 0
      for (const q of queue) size += q.byteLength
      const data = new Uint8Array(size)
      let off = 0
      for (const q of queue) { data.set(q, off); off += q.byteLength }
      queue.length = 0
      try {
        sb.appendBuffer(data)
      } catch {
        fail('append')
      }
      return
    }
    const b = sb.buffered
    if (!b.length) return
    const end = b.end(b.length - 1)
    const lastStart = b.start(b.length - 1)
    // Keep only the last few seconds buffered.
    if (end - b.start(0) > 8) {
      try { sb.remove(b.start(0), end - 4) } catch { /* retried on next update */ }
      return
    }
    // Stay at the live edge: jump if far behind, play slightly faster if a little behind.
    const gap = end - video.currentTime
    if (video.currentTime < lastStart || gap > 1.2) {
      video.currentTime = Math.max(lastStart, end - 0.15)
    } else {
      video.playbackRate = gap > 0.5 ? 1.1 : 1
    }
    if (video.paused) void video.play().catch(() => { /* autoplay of muted video normally allowed */ })
  }

  ms.addEventListener('sourceopen', () => {
    if (stopped) return
    const variant = quality === 'full' ? (hevcSupported(MS) ? 'src' : 'hd') : 'web'
    ws = new WebSocket(liveUrl(cameraId, variant))
    ws.binaryType = 'arraybuffer'
    ws.onopen = () => {
      const isSupported = (c: string) => MS.isTypeSupported(`video/mp4; codecs="${c}"`)
      ws?.send(JSON.stringify({ type: 'mse', value: CODECS.filter(isSupported).join() }))
    }
    ws.onmessage = (ev) => {
      if (typeof ev.data === 'string') {
        let msg: { type?: string; value?: string } & Partial<OverlayData>
        try { msg = JSON.parse(ev.data) } catch { return }
        if (msg.type === 'overlay') {
          handlers.onOverlay?.(msg as OverlayData)
        } else if (msg.type === 'mse' && msg.value && !sb) {
          try {
            sb = ms.addSourceBuffer(msg.value)
            sb.mode = 'segments'
            sb.addEventListener('updateend', pump)
          } catch {
            fail('codec')
          }
        } else if (msg.type === 'error') {
          fail(`relay: ${msg.value ?? 'error'}`)
        }
        return
      }
      if (!sb) return
      queue.push(new Uint8Array(ev.data as ArrayBuffer))
      pump()
    }
    ws.onclose = (ev) => fail(`closed-${ev.code}`)
    ws.onerror = () => { /* onclose follows */ }
  }, { once: true })

  // A video that stops advancing for 5 s while visible counts as a dropped stream (reconnect upstream).
  stallTimer = setInterval(() => {
    if (!everPlayed || document.hidden) return
    if (video.currentTime === lastTime) {
      stalledFor += 1
      if (stalledFor >= 5) fail('stalled')
    } else {
      stalledFor = 0
      lastTime = video.currentTime
    }
  }, 1000)

  return stop
}
