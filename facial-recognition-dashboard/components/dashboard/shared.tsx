import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { initials, roleLabel, statusLabel, toneGradient } from '@/lib/format'
import type { DetectionStatus, ProfileRole } from '@/lib/types'
import { Scan, TriangleAlert, RefreshCw } from 'lucide-react'

/**
 * Shown when a live feed (alerts, detections…) could not be loaded or refreshed.
 * Never let a failed fetch fall through to an "all clear" empty state.
 */
export function FeedErrorNotice({
  title,
  description,
  onRetry,
  retrying,
  className,
}: {
  title: string
  description?: string
  onRetry?: () => void
  retrying?: boolean
  className?: string
}) {
  return (
    <div
      role="alert"
      className={cn(
        'flex items-start gap-2.5 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-destructive',
        className,
      )}
    >
      <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="text-xs font-semibold">{title}</p>
        {description ? <p className="mt-0.5 text-xs text-foreground/80">{description}</p> : null}
      </div>
      {onRetry ? (
        <Button
          type="button"
          size="xs"
          variant="outline"
          className="shrink-0"
          onClick={onRetry}
          disabled={retrying}
        >
          <RefreshCw className={cn('size-3', retrying && 'animate-spin')} aria-hidden="true" />
          Retry
        </Button>
      ) : null}
    </div>
  )
}

/**
 * Synthetic "face crop" tile. Rather than rendering real biometric imagery,
 * we draw a stylised camera frame (gradient + scanlines + corner brackets)
 * with the subject initials — enough to read as a snapshot in the UI.
 */
export function FaceTile({
  tone,
  label,
  image,
  size = 'md',
  className,
  flagged,
}: {
  tone: string
  label?: string
  image?: string | null
  size?: 'sm' | 'md' | 'lg' | 'xl'
  className?: string
  flagged?: boolean
}) {
  const sizes = {
    sm: 'size-10 text-[10px]',
    md: 'size-14 text-xs',
    lg: 'size-20 text-sm',
    xl: 'h-32 w-full text-base',
  }

  const imageSrc = image
    ? image.startsWith('data:')
      ? image
      : `data:image/jpeg;base64,${image}`
    : null

  return (
    <div
      className={cn(
        'relative flex shrink-0 items-center justify-center overflow-hidden rounded-md bg-gradient-to-br ring-1 ring-inset ring-border',
        toneGradient[tone] ?? toneGradient.sky,
        sizes[size],
        flagged && 'ring-2 ring-destructive/70',
        className,
      )}
      aria-hidden={imageSrc ? undefined : true}
    >
      {imageSrc ? (
        <img
          src={imageSrc}
          alt={label || 'Face crop'}
          className="h-full w-full object-cover"
          loading="lazy"
        />
      ) : (
        <>
          <div className="scanlines absolute inset-0 opacity-50" />
          {label && label !== 'ID' && label !== 'FRM' ? (
            <span className="font-mono font-bold tracking-wider text-foreground/90 text-sm uppercase select-none">
              {initials(label)}
            </span>
          ) : (
            <Scan className="size-1/2 text-foreground/40" />
          )}
        </>
      )}
      <span className="pointer-events-none absolute left-1 top-1 size-1.5 border-l border-t border-foreground/50" />
      <span className="pointer-events-none absolute right-1 top-1 size-1.5 border-r border-t border-foreground/50" />
      <span className="pointer-events-none absolute bottom-1 left-1 size-1.5 border-b border-l border-foreground/50" />
      <span className="pointer-events-none absolute bottom-1 right-1 size-1.5 border-b border-r border-foreground/50" />
    </div>
  )
}

export function StatusBadge({ status }: { status: DetectionStatus }) {
  const styles: Record<DetectionStatus, string> = {
    recognized:
      'bg-success/15 text-success ring-1 ring-inset ring-success/25',
    flagged:
      'bg-destructive/15 text-destructive ring-1 ring-inset ring-destructive/25',
    unknown: 'bg-warning/15 text-warning ring-1 ring-inset ring-warning/25',
  }
  return (
    <Badge className={cn('rounded-md font-mono uppercase', styles[status])}>
      {statusLabel[status]}
    </Badge>
  )
}

export function RoleBadge({ role }: { role: ProfileRole }) {
  const styles: Record<ProfileRole, string> = {
    employee: 'bg-secondary text-secondary-foreground ring-1 ring-inset ring-border',
    vip: 'bg-info/15 text-info ring-1 ring-inset ring-info/25',
    visitor: 'bg-muted text-muted-foreground ring-1 ring-inset ring-border',
    watchlist: 'bg-warning/15 text-warning ring-1 ring-inset ring-warning/25',
    blacklist: 'bg-destructive/15 text-destructive ring-1 ring-inset ring-destructive/25',
  }
  return (
    <Badge className={cn('rounded-md', styles[role])}>{roleLabel[role]}</Badge>
  )
}

/** PPE item badge: true = present, false = missing, null/undefined = not evaluated (no PPE rule there). */
export function PpeBadge({ value, label, icon }: { value?: boolean | null; label: string; icon: string }) {
  if (value === true) {
    return (
      <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-emerald-500/10 text-emerald-400 border border-emerald-500/20" title={`${label} detected`}>
        {icon} {label}
      </span>
    )
  }
  if (value === false) {
    return (
      <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium bg-rose-500/10 text-rose-400 border border-rose-500/20" title={`Missing ${label.toLowerCase()}`}>
        ❌ No {label}
      </span>
    )
  }
  return (
    <span className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-medium text-muted-foreground border border-border/60" title={`${label}: not evaluated (no PPE rule for this camera/zone)`}>
      {label} —
    </span>
  )
}

export function ConfidenceMeter({ value, className }: { value: number; className?: string }) {
  const tone =
    value >= 85 ? 'bg-success' : value >= 60 ? 'bg-warning' : 'bg-destructive'
  return (
    <div className="flex items-center gap-2">
      <div
        role="meter"
        aria-label="Confidence"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(value)}
        className={cn('h-1.5 w-16 overflow-hidden rounded-full bg-muted', className)}
      >
        <div className={cn('h-full rounded-full', tone)} style={{ width: `${Math.min(100, Math.max(0, value))}%` }} />
      </div>
      <span className="font-mono text-xs tabular-nums text-muted-foreground">
        {value.toFixed(1)}%
      </span>
    </div>
  )
}

export function SectionHeading({
  title,
  count,
  description,
  icon: Icon,
  action,
}: {
  title: string
  count?: number
  description?: string
  icon?: React.ComponentType<{ className?: string }>
  action?: React.ReactNode
}) {
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="flex items-start gap-2.5">
        {Icon ? (
          <span className="mt-0.5 flex size-7 items-center justify-center rounded-md bg-muted text-muted-foreground">
            <Icon className="size-4" />
          </span>
        ) : null}
        <div>
          <h2 className="flex items-center gap-2 text-sm font-semibold tracking-tight">
            {title}
            {typeof count === 'number' ? (
              <span className="font-mono text-xs font-normal text-muted-foreground">
                {count}
              </span>
            ) : null}
          </h2>
          {description ? (
            <p className="mt-0.5 text-xs text-muted-foreground">{description}</p>
          ) : null}
        </div>
      </div>
      {action}
    </div>
  )
}

export { initials }
