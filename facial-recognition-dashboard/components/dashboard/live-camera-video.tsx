'use client'

import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { liveVideoSupported, startLivePlayer, type LiveQuality, type OverlayData } from '@/lib/realtime/mse-live'

/**
 * Live camera video (camera's own stream through the relay) with the AI's boxes drawn on top.
 * Renders `fallback` (the MJPEG <img>) when live video is not available in this browser or on this server.
 * Connects only while on screen, so long grids and phones do not download hidden cameras.
 */
export function LiveCameraVideo({
  cameraId,
  fit = 'cover',
  quality = 'grid',
  className,
  style,
  fallback,
}: {
  cameraId: string
  fit?: 'cover' | 'contain'
  /** 'grid' for small tiles (scaled H.264), 'full' for the single-camera view (full size). */
  quality?: LiveQuality
  className?: string
  style?: CSSProperties
  fallback: ReactNode
}) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const videoRef = useRef<HTMLVideoElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const overlayRef = useRef<OverlayData | null>(null)
  const [useFallback, setUseFallback] = useState(() => !liveVideoSupported())
  const [visible, setVisible] = useState(true)
  const [attempt, setAttempt] = useState(0)

  // Reset when the camera changes.
  useEffect(() => {
    setUseFallback(!liveVideoSupported())
    setAttempt(0)
    overlayRef.current = null
  }, [cameraId])

  // Only stream while the tile is on screen.
  useEffect(() => {
    const el = wrapRef.current
    if (!el || typeof IntersectionObserver === 'undefined') return
    const io = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { rootMargin: '200px' })
    io.observe(el)
    return () => io.disconnect()
  }, [])

  // Start / stop the player.
  useEffect(() => {
    const video = videoRef.current
    if (useFallback || !visible || !video) return
    let retryTimer: ReturnType<typeof setTimeout> | null = null
    const stop = startLivePlayer(video, cameraId, {
      onOverlay: (data) => {
        overlayRef.current = data
        draw()
      },
      onFail: (reason, everPlayed) => {
        // A stream that played and then dropped reconnects; one that never started uses MJPEG.
        if (everPlayed || reason === 'stalled') {
          retryTimer = setTimeout(() => setAttempt((a) => a + 1), 1500)
        } else {
          setUseFallback(true)
        }
      },
    }, quality)
    return () => {
      if (retryTimer) clearTimeout(retryTimer)
      stop()
    }
  }, [cameraId, quality, useFallback, visible, attempt])

  // Redraw overlays when the element or the video size changes.
  useEffect(() => {
    const el = wrapRef.current
    const video = videoRef.current
    if (!el || !video) return
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => draw()) : null
    ro?.observe(el)
    video.addEventListener('loadedmetadata', draw)
    return () => {
      ro?.disconnect()
      video.removeEventListener('loadedmetadata', draw)
    }
  }, [fit, useFallback])

  function draw() {
    const canvas = canvasRef.current
    const wrap = wrapRef.current
    const video = videoRef.current
    if (!canvas || !wrap || !video) return
    const dpr = window.devicePixelRatio || 1
    const cw = wrap.clientWidth
    const ch = wrap.clientHeight
    if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
      canvas.width = Math.round(cw * dpr)
      canvas.height = Math.round(ch * dpr)
    }
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    ctx.setTransform(1, 0, 0, 1, 0, 0)
    ctx.clearRect(0, 0, canvas.width, canvas.height)
    const data = overlayRef.current
    const fw = data?.w || video.videoWidth
    const fh = data?.h || video.videoHeight
    if (!data || !fw || !fh || !cw || !ch) return

    // Where the frame lands inside the element (object-fit cover / contain).
    const scale = fit === 'cover' ? Math.max(cw / fw, ch / fh) : Math.min(cw / fw, ch / fh)
    const ox = (cw - fw * scale) / 2
    const oy = (ch - fh * scale) / 2
    ctx.setTransform(dpr * scale, 0, 0, dpr * scale, dpr * ox, dpr * oy)
    const px = 1 / scale // one screen pixel, in frame units
    const font = Math.max(10, Math.min(15, 13 * Math.max(scale, 0.75))) * px

    const label = (text: string, x: number, y: number, color: string) => {
      ctx.font = `600 ${font}px ui-monospace, monospace`
      const tw = ctx.measureText(text).width
      const pad = 3 * px
      const top = Math.max(0, y - font - 2 * pad)
      ctx.fillStyle = 'rgba(20,20,25,0.85)'
      ctx.fillRect(x, top, tw + 2 * pad, font + 2 * pad)
      ctx.fillStyle = color
      ctx.fillText(text, x + pad, top + font + pad * 0.5)
    }
    const rect = (b: number[], color: string, width = 2) => {
      ctx.strokeStyle = color
      ctx.lineWidth = width * px
      ctx.strokeRect(b[0], b[1], b[2] - b[0], b[3] - b[1])
    }

    for (const z of data.zones) {
      const color = z.triggered ? 'rgb(255,0,0)' : 'rgb(120,200,0)'
      ctx.strokeStyle = color
      ctx.lineWidth = (z.triggered ? 2 : 1) * px
      ctx.beginPath()
      z.polygon.forEach(([u, v], i) => (i ? ctx.lineTo(u * fw, v * fh) : ctx.moveTo(u * fw, v * fh)))
      if (z.polygon.length >= 3) ctx.closePath()
      ctx.stroke()
      label(z.triggered ? `${z.name} [TRIGGERED]` : `ROI: ${z.name}`, z.polygon[0][0] * fw, z.polygon[0][1] * fh, color)
    }
    for (const t of data.tracks) {
      let color = t.static ? 'rgb(160,160,160)' : 'rgb(50,195,235)'
      let text = `Person #${t.id}${t.static ? ' (static)' : ''}`
      if (t.recognized && t.identity) {
        color = 'rgb(115,230,0)'
        text = `${t.identity} (#${t.id} | ${Math.round(t.score * 100)}%)`
      } else if (t.identity === 'Unknown') {
        color = 'rgb(255,215,0)'
        text = `Unknown (#${t.id})`
      }
      rect(t.bbox, color)
      label(text, t.bbox[0], t.bbox[1], color)
    }
    for (const o of data.objects) {
      rect(o.bbox, 'rgb(255,140,0)')
      label(`${o.label} [${Math.round(o.conf * 100)}%]`, o.bbox[0], o.bbox[1], 'rgb(255,165,0)')
    }
    for (const f of data.faces) {
      const color = f.recognized ? 'rgb(115,230,0)' : 'rgb(255,215,0)'
      rect(f.bbox, color)
      const pct = f.score <= 1 ? Math.round(f.score * 100) : Math.round(f.score)
      label(`${f.name} [${pct}%]`, f.bbox[0], f.bbox[1], color)
    }
  }

  if (useFallback) return <>{fallback}</>

  return (
    <div ref={wrapRef} className={cn('relative overflow-hidden', className)} style={style}>
      <video
        ref={videoRef}
        muted
        autoPlay
        playsInline
        data-camera-id={cameraId}
        className={cn('absolute inset-0 h-full w-full', fit === 'contain' ? 'object-contain' : 'object-cover')}
      />
      <canvas ref={canvasRef} className="pointer-events-none absolute inset-0 h-full w-full" />
    </div>
  )
}
