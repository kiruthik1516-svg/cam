/**
 * Central error reporting for UI failures (error boundaries, route errors).
 *
 * - Always logs to the console so the failure is visible in devtools / log shippers.
 * - Forwards to Sentry only when a DSN is configured at build time
 *   (NEXT_PUBLIC_SENTRY_DSN). The SDK is imported lazily so it is never
 *   loaded (or bundled into the first paint) when reporting is off, and a
 *   reporting failure can never itself break the UI.
 *
 * Only the error and the component stack are sent: no props, no query data,
 * no user details.
 */

export interface ErrorContext {
  /** Human name of the failing widget/tab/route, e.g. "Alert feed". */
  boundary?: string
  /** React component stack from componentDidCatch. */
  componentStack?: string | null
  /** Next.js digest for server-originated errors. */
  digest?: string
}

const SENTRY_ENABLED = Boolean(process.env.NEXT_PUBLIC_SENTRY_DSN)

export function reportError(error: unknown, context: ErrorContext = {}): void {
  // eslint-disable-next-line no-console
  console.error(`[${context.boundary ?? 'ui'}] render error:`, error, context.componentStack ?? '')

  if (!SENTRY_ENABLED || typeof window === 'undefined') return

  import('@sentry/nextjs')
    .then((Sentry) => {
      Sentry.withScope((scope) => {
        if (context.boundary) scope.setTag('boundary', context.boundary)
        if (context.digest) scope.setTag('digest', context.digest)
        if (context.componentStack) {
          scope.setContext('react', { componentStack: context.componentStack })
        }
        Sentry.captureException(error)
      })
    })
    .catch(() => {
      /* reporting must never throw */
    })
}
