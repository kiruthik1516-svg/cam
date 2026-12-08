'use client'

import { AlertTriangle, CheckCircle2, Info, X } from 'lucide-react'
import { dismissNotice, useNotices, type NotifyKind } from '@/lib/notify'

const STYLE: Record<NotifyKind, { box: string; icon: typeof Info; label: string }> = {
  error: { box: 'border-red-500/60 bg-red-950/90 text-red-50', icon: AlertTriangle, label: 'Error' },
  success: { box: 'border-emerald-500/60 bg-emerald-950/90 text-emerald-50', icon: CheckCircle2, label: 'Done' },
  info: { box: 'border-sky-500/60 bg-slate-900/95 text-slate-50', icon: Info, label: 'Notice' },
}

/** Renders notify.* messages. Mounted once in Providers. Errors are announced assertively. */
export function Toaster() {
  const notices = useNotices()
  if (notices.length === 0) return null

  return (
    <div
      className="pointer-events-none fixed bottom-4 right-4 z-[200] flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2"
      aria-label="Notifications"
    >
      {notices.map((n) => {
        const s = STYLE[n.kind]
        const Icon = s.icon
        return (
          <div
            key={n.id}
            role={n.kind === 'error' ? 'alert' : 'status'}
            className={`pointer-events-auto flex items-start gap-2 rounded-md border px-3 py-2 text-sm shadow-lg ${s.box}`}
          >
            <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <p className="min-w-0 flex-1 break-words">
              <span className="sr-only">{s.label}: </span>
              {n.message}
            </p>
            <button
              type="button"
              onClick={() => dismissNotice(n.id)}
              aria-label="Dismiss notification"
              className="shrink-0 rounded p-0.5 opacity-80 hover:opacity-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-1"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        )
      })}
    </div>
  )
}
