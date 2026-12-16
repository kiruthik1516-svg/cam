/**
 * Places the AI's boxes on the video moment they were measured on, and moves them smoothly between two results.
 *
 * The picture on screen runs a few seconds behind the camera, so by the time a moment is shown the results measured
 * on it, and usually the next ones too, have already arrived.
 */
import type { OverlayData, OverlayFace } from './mse-live'

// Results further apart than this are not blended: the boxes stay put until the newer one is due.
const BLEND_LIMIT_SECONDS = 2.5
const MAX_ENTRIES = 120

type Box = [number, number, number, number]
type Entry = { time: number; data: OverlayData }

const mix = (a: Box, b: Box, p: number): Box => a.map((v, i) => Math.round(v + (b[i] - v) * p)) as Box

/** The face in the newer result that is evidently the same one: the closest, and not far away. */
function sameFace(face: OverlayFace, others: OverlayFace[]): OverlayFace | undefined {
  const centre = (b: Box) => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]
  const [x, y] = centre(face.bbox)
  let best: OverlayFace | undefined
  let distance = 6 * (face.bbox[2] - face.bbox[0]) // a face is about 15 cm wide: room for a walking step
  for (const other of others) {
    const [ox, oy] = centre(other.bbox)
    const d = Math.hypot(ox - x, oy - y)
    if (d <= distance) {
      best = other
      distance = d
    }
  }
  return best
}

export function blendOverlays(a: OverlayData, b: OverlayData, p: number): OverlayData {
  return {
    ...a,
    tracks: a.tracks.map((track) => {
      const next = b.tracks.find((other) => other.id === track.id)
      return next ? { ...track, bbox: mix(track.bbox, next.bbox, p) } : track
    }),
    faces: a.faces.map((face) => {
      const next = sameFace(face, b.faces)
      return next ? { ...face, bbox: mix(face.bbox, next.bbox, p) } : face
    }),
  }
}

export function createOverlayTimeline() {
  let entries: Entry[] = []
  let shown = ''
  return {
    /** `time` is the moment of the video, on the scale of video.currentTime, that the boxes were measured on. */
    add(data: OverlayData, time: number) {
      const last = entries[entries.length - 1]
      entries.push({ time: last ? Math.max(time, last.time + 0.001) : time, data })
      if (entries.length > MAX_ENTRIES) entries.shift()
    },
    /** The boxes for the picture at `now`, or null when they are the same as last time. */
    at(now: number): OverlayData | null {
      while (entries.length > 1 && entries[1].time <= now) entries.shift()
      const [a, b] = entries
      if (!a || a.time > now) return null
      const data = b && b.time - a.time <= BLEND_LIMIT_SECONDS ? blendOverlays(a.data, b.data, (now - a.time) / (b.time - a.time)) : a.data
      const key = JSON.stringify([data.w, data.h, data.tracks, data.faces, data.objects, data.zones])
      if (key === shown) return null
      shown = key
      return data
    },
  }
}
