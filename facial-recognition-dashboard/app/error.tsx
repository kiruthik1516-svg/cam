'use client'

import { useEffect } from 'react'
import { AlertTriangle, RefreshCcw } from 'lucide-react'
import { reportError } from '@/lib/report-error'

/**
 * Route-segment error boundary (Next.js `error.js`). Catches errors thrown while
 * rendering the page below the root layout that no inner WidgetBoundary caught.
 * Errors in the root layout itself are handled by `global-error.tsx`.
 */
export default function RouteError({
  error,
  retry,
  reset,
}: {
  error: Error & { digest?: string }
  /** Re-fetches and re-renders the segment (Next 16.3). */
  retry?: () => void
  /** Clears the error state without re-fetching. */
  reset?: () => void
}) {
  useEffect(() => {
    reportError(error, { boundary: 'route', digest: error.digest })
  }, [error])

  const recover = retry ?? reset ?? (() => window.location.reload())

  return (
    <div className="flex min-h-screen items-center justify-center bg-background p-6">
      <div
        role="alert"
        data-testid="route-error"
        className="flex w-full max-w-lg flex-col items-center gap-3 rounded-lg border border-destructive/40 bg-destructive/5 p-8 text-center"
      >
        <AlertTriangle className="size-9 text-destructive" aria-hidden />
        <h1 className="text-lg font-semibold text-foreground">This page failed to load</h1>
        <p className="text-sm text-muted-foreground">
          An unexpected error stopped the page from rendering. Nothing is shown as safe or
          clear until it loads again.
        </p>
        {error.digest ? (
          <p className="font-mono text-[11px] text-muted-foreground">Reference: {error.digest}</p>
        ) : null}
        <div className="mt-1 flex gap-2">
          <button
            type="button"
            onClick={() => recover()}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3.5 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            <RefreshCcw className="size-4" aria-hidden />
            Try again
          </button>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="rounded-md border border-border bg-background px-3.5 py-2 text-sm font-medium hover:bg-muted"
          >
            Reload page
          </button>
        </div>
      </div>
    </div>
  )
}
