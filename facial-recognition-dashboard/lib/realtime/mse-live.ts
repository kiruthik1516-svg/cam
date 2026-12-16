/**
 * Live camera video through the backend's /ws/live/{cameraId}: the camera's own compressed stream as fMP4
 * fragments (from the go2rtc relay), played with Media Source Extensions, plus {"type":"overlay"} messages with
 * the AI's current boxes. Far lighter than MJPEG (about 1 Mbit/s per camera instead of ~20) and plays at the
 * camera's full frame rate.
 */
import { IS_SAME_ORIGIN, getStoredToken, getWsBase } from '@/lib/api/config'

import { createOverlayTimeline } from './overlay-timeline'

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
  /** Seconds between the camera picture these boxes were measured on and the moment they were sent. */
  age?: number
}

// Codec strings offered to the relay; it answers with the one the camera actually uses.
const CODECS = [
  'avc1.640029', 'avc1.64002A', 'avc1.640033', 'avc1.4D401F', 'avc1.42E01E',
  'hvc1.1.6.L153.B0', 'hvc1.1.6.L120.90', 'hev1.1.6.L153.B0',
  'mp4a.40.2', 'mp4a.40.5', 'flac', 'opus',
]

const CONNECT_LIMIT_MS = 60000
const FIRST_VIDEO_LIMIT_MS = 12000
// The picture runs a little behind the camera on purpose: a network hiccup shorter than this cushion does not show.
// It starts small so the picture is nearly live, grows each time the picture actually has to wait, and shrinks again
// after a calm minute. Nothing is skipped: the player only plays a bit faster to get back.
const CUSHION_MIN_SECONDS = 1.8   // the longest gap in arriving video measured on this link was 1.3 s
const CUSHION_MAX_SECONDS = 6
const CUSHION_CALM_MS = 60000
const MAX_LAG_SECONDS = 30
// Reconnect a tile that receives video but shows none for this long (the player is stuck), or one that receives
// nothing at all for much longer. A short network pause must not reconnect every tile: the new connections would
// queue behind each other and turn a few seconds of stall into twenty.
const STUCK_LIMIT_SECONDS = 5
const SILENT_LIMIT_MS = 20000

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

function liveUrl(cameraId: string, variant: string, why?: string): string {
  const params = new URLSearchParams({ v: variant })
  // Why this is a reconnect. The server ignores it; it shows up in its access log, the only record of what
  // happened in a viewer's browser.
  if (why) params.set('why', why)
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
  /** Called just before the player lets go of the video, while its last picture can still be copied. */
  onStopping?: () => void
}

/** Start live playback into `video`. Returns a stop function. */
export function startLivePlayer(
  video: HTMLVideoElement,
  cameraId: string,
  handlers: LivePlayerHandlers,
  quality: LiveQuality = 'grid',
  why?: string,
): () => void {
  const MS = mediaSourceCtor()
  let stopped = false
  let everPlayed = false
  let ws: WebSocket | null = null
  let sb: SourceBuffer | null = null
  const queue: Uint8Array[] = []
  let startTimer: ReturnType<typeof setTimeout> | null = null
  let stallTimer: ReturnType<typeof setInterval> | null = null
  let lastFrames = -1
  let stuckFor = 0
  let lastDataAt = 0
  const timeline = createOverlayTimeline()
  let cushion = CUSHION_MIN_SECONDS
  let cushionChangedAt = performance.now()
  // The picture ran out of video long enough to be seen: keep more in hand from now on.
  let waitTimer: ReturnType<typeof setTimeout> | null = null
  const onWaiting = () => {
    if (!everPlayed || video.seeking || document.hidden || waitTimer) return
    // With video in hand the wait is this computer being slow to draw it: more delay would not help.
    if (lag() > 0.5) return
    waitTimer = setTimeout(() => {
      waitTimer = null
      cushion = Math.min(CUSHION_MAX_SECONDS, cushion + 1)
      cushionChangedAt = performance.now()
    }, 250)
  }
  const waitOver = () => {
    if (waitTimer) clearTimeout(waitTimer)
    waitTimer = null
  }

  const lag = () => (sb && sb.buffered.length ? sb.buffered.end(sb.buffered.length - 1) - video.currentTime : 0)
  // The newest video received is the camera as it is now, and these boxes were measured `age` seconds before that:
  // they belong on that moment of the picture, which is still to come on screen.
  const showOverlay = (data: OverlayData) => {
    if (!sb || !sb.buffered.length) handlers.onOverlay?.(data)
    else timeline.add(data, sb.buffered.end(sb.buffered.length - 1) - (data.age ?? 1))
  }
  const overlayTimer = setInterval(() => {
    const due = timeline.at(video.currentTime)
    if (due) handlers.onOverlay?.(due)
  }, 100)
  // A hidden tab stops playing and falls behind; on return there is nothing to preserve, so go to the present.
  const onVisible = () => {
    if (document.hidden || !sb || !sb.buffered.length || lag() <= cushion + 3) return
    video.currentTime = Math.max(sb.buffered.start(sb.buffered.length - 1), video.currentTime + lag() - cushion)
  }

  const stop = () => {
    if (stopped) return
    stopped = true
    if (startTimer) clearTimeout(startTimer)
    if (stallTimer) clearInterval(stallTimer)
    clearInterval(overlayTimer)
    document.removeEventListener('visibilitychange', onVisible)
    video.removeEventListener('playing', onPlayingEvt)
    video.removeEventListener('waiting', onWaiting)
    waitOver()
    if (ws) {
      ws.onclose = null
      ws.onmessage = null
      try { ws.close() } catch { /* already closed */ }
    }
    handlers.onStopping?.()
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
    waitOver()
    if (!everPlayed) {
      everPlayed = true
      if (startTimer) clearTimeout(startTimer)
    }
    handlers.onPlaying?.()
  }

  if (!MS) {
    clearInterval(overlayTimer)
    queueMicrotask(() => handlers.onFail?.('no-mse', false))
    return () => {}
  }

  const ms = new MS()
  video.muted = true
  video.playsInline = true
  video.autoplay = false   // pump() starts it, once the cushion is there
  // Required by ManagedMediaSource (iPhone/iPad Safari).
  ;(video as HTMLVideoElement & { disableRemotePlayback: boolean }).disableRemotePlayback = true
  video.addEventListener('playing', onPlayingEvt)
  video.addEventListener('waiting', onWaiting)
  document.addEventListener('visibilitychange', onVisible)
  video.src = URL.createObjectURL(ms)
  // Browsers open WebSockets to one host one at a time, so in a full grid the last tiles wait many seconds for
  // their turn. That wait says nothing about the stream: allow it a long limit, and start the short limit for
  // first video only once this socket is open.
  const armStartTimer = (ms: number) => {
    if (startTimer) clearTimeout(startTimer)
    startTimer = setTimeout(() => fail('start-timeout'), ms)
  }
  armStartTimer(CONNECT_LIMIT_MS)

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
    // Keep only a few seconds behind the picture. Trimming relative to the newest video could delete what is being
    // played: a removal runs on to the next keyframe.
    if (video.currentTime - b.start(0) > 10) {
      try { sb.remove(b.start(0), video.currentTime - 4) } catch { /* retried on next update */ }
      return
    }
    // Never jump while the last jump is still decoding: restarting it on every new fragment freezes the picture for as
    // long as video arrives.
    if (!video.seeking) {
      // A second range appears when the camera's feed was reopened: play each one out, then move to the next.
      let i = 0
      while (i < b.length - 1 && video.currentTime >= b.end(i) - 0.2) i++
      const gap = end - video.currentTime
      if (gap > MAX_LAG_SECONDS) {
        video.currentTime = Math.max(b.start(b.length - 1), end - cushion)
      } else if (video.currentTime < b.start(i)) {
        video.currentTime = b.start(i)
      } else {
        // Slightly slow until the cushion has built up, faster after a hiccup so the delay does not stay.
        video.playbackRate =
          gap > cushion + 5 ? 1.25 : gap > cushion + 1 ? 1.1 : gap < cushion - 0.7 ? 0.92 : 1
      }
    }
    // A new stream starts empty: fill the cushion first, or the first seconds stutter.
    if (video.paused && (everPlayed || end - video.currentTime >= cushion)) {
      void video.play().catch(() => { /* autoplay of muted video normally allowed */ })
    }
  }

  ms.addEventListener('sourceopen', () => {
    if (stopped) return
    const variant = quality === 'full' ? (hevcSupported(MS) ? 'src' : 'hd') : 'web'
    ws = new WebSocket(liveUrl(cameraId, variant, why))
    ws.binaryType = 'arraybuffer'
    ws.onopen = () => {
      armStartTimer(FIRST_VIDEO_LIMIT_MS)
      const isSupported = (c: string) => MS.isTypeSupported(`video/mp4; codecs="${c}"`)
      ws?.send(JSON.stringify({ type: 'mse', value: CODECS.filter(isSupported).join() }))
    }
    ws.onmessage = (ev) => {
      if (typeof ev.data === 'string') {
        let msg: { type?: string; value?: string } & Partial<OverlayData>
        try { msg = JSON.parse(ev.data) } catch { return }
        if (msg.type === 'overlay') {
          showOverlay(msg as OverlayData)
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
      lastDataAt = performance.now()
      queue.push(new Uint8Array(ev.data as ArrayBuffer))
      pump()
    }
    ws.onclose = (ev) => fail(`closed-${ev.code}`)
    ws.onerror = () => { /* onclose follows */ }
  }, { once: true })

  // Watches for a dead or stuck stream while visible (reconnect upstream). Frames are counted because the clock also
  // moves when the player jumps forward.
  stallTimer = setInterval(() => {
    if (!everPlayed || document.hidden) return
    if (cushion > CUSHION_MIN_SECONDS && performance.now() - cushionChangedAt > CUSHION_CALM_MS) {
      cushion = Math.max(CUSHION_MIN_SECONDS, cushion - 0.5)
      cushionChangedAt = performance.now()
    }
    const frames = video.getVideoPlaybackQuality?.().totalVideoFrames ?? video.currentTime
    const silentMs = performance.now() - lastDataAt
    stuckFor = frames === lastFrames && silentMs < 1500 ? stuckFor + 1 : 0
    lastFrames = frames
    if (stuckFor >= STUCK_LIMIT_SECONDS || silentMs > SILENT_LIMIT_MS) fail('stalled')
  }, 1000)

  return stop
}
