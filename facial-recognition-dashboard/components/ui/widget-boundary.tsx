'use client'

import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle, RefreshCcw } from 'lucide-react'
import { reportError } from '@/lib/report-error'
import { cn } from '@/lib/utils'

/**
 * The one error boundary for the dashboard.
 *
 * - `widget` (default): compact inline fallback that keeps the surrounding layout
 *   intact, so one broken panel/chart/tile never blanks the page.
 * - `tab`: larger fallback for a whole tab body.
 *
 * Errors outside any WidgetBoundary fall through to `app/error.tsx` (page) and
 * `app/global-error.tsx` (root layout).
 *
 * The fallback is deliberately loud (role="alert", icon + text): a panel that
 * failed to render must never look like "no data / all clear".
 *
 * `resetKeys` clears the error automatically when any value changes (e.g. the
 * Live/Archive mode or the selected batch), so the user is not stuck on a stale
 * failure after changing context.
 */

export type WidgetBoundaryVariant = 'widget' | 'tab'

/**
 * An error boundary only catches errors thrown by components rendered *inside* it.
 * JSX written inline in a parent component is evaluated by the parent, so an error
 * in it (a bad .map, a throwing formatter) would bypass the boundary and fail the
 * whole parent. Passing that JSX as `render` evaluates it in this child component,
 * i.e. inside the boundary. `render` must not call hooks.
 */
function Deferred({ render }: { render: () => ReactNode }) {
  return <>{render()}</>
}

interface Props {
  children?: ReactNode
  /** Inline JSX, evaluated inside the boundary (see Deferred). Use instead of children. */
  render?: () => ReactNode
  /** Shown in the fallback and attached to the error report. */
  name?: string
  variant?: WidgetBoundaryVariant
  /** When any entry changes (Object.is), a caught error is cleared. */
  resetKeys?: readonly unknown[]
  /** Custom fallback; receives the error and a reset callback. */
  fallback?: ReactNode | ((error: Error, reset: () => void) => ReactNode)
  onReset?: () => void
}

interface State {
  error: Error | null
}

function keysChanged(a: readonly unknown[] = [], b: readonly unknown[] = []): boolean {
  return a.length !== b.length || a.some((v, i) => !Object.is(v, b[i]))
}

/** Next.js implements redirect()/notFound() by throwing; never swallow those. */
function isFrameworkSignal(error: Error): boolean {
  const digest = (error as Error & { digest?: unknown }).digest
  return (
    typeof digest === 'string' &&
    (digest.startsWith('NEXT_REDIRECT') ||
      digest.startsWith('NEXT_NOT_FOUND') ||
      digest.startsWith('NEXT_HTTP_ERROR_FALLBACK'))
  )
}

export class WidgetBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    if (isFrameworkSignal(error)) return
    reportError(error, { boundary: this.props.name, componentStack: info.componentStack })
  }

  componentDidUpdate(prev: Props): void {
    if (this.state.error && keysChanged(prev.resetKeys, this.props.resetKeys)) {
      this.reset()
    }
  }

  reset = (): void => {
    this.props.onReset?.()
    this.setState({ error: null })
  }

  render() {
    const { error } = this.state
    if (!error) {
      return this.props.render ? <Deferred render={this.props.render} /> : this.props.children
    }
    if (isFrameworkSignal(error)) throw error

    const { fallback, name, variant = 'widget' } = this.props
    if (typeof fallback === 'function') return fallback(error, this.reset)
    if (fallback !== undefined) return fallback

    const title = name ? `${name} failed to load` : 'This section failed to load'

    return (
      <div
        role="alert"
        data-testid="widget-boundary-fallback"
        data-boundary={name ?? ''}
        className={cn(
          'flex w-full flex-col items-center justify-center gap-2 rounded-lg border border-destructive/40 bg-destructive/5 text-center',
          variant === 'widget' && 'min-h-24 p-4',
          variant === 'tab' && 'min-h-64 p-6',
        )}
      >
        <AlertTriangle className={cn('text-destructive', variant === 'tab' ? 'size-8' : 'size-5')} aria-hidden />
        <p className="text-sm font-semibold text-foreground">{title}</p>
        <p className="max-w-prose text-xs text-muted-foreground">
          The rest of the dashboard is unaffected. Nothing is shown here until it loads again.
        </p>
        <p className="max-w-prose break-words font-mono text-[11px] text-destructive/90">
          {error.message || 'Unexpected render error'}
        </p>
        <button
          type="button"
          onClick={this.reset}
          className="mt-1 inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-3 py-1.5 text-xs font-medium hover:bg-muted"
        >
          <RefreshCcw className="size-3.5" aria-hidden />
          Retry
        </button>
      </div>
    )
  }
}
