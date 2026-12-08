import { Loader2 } from 'lucide-react'

/**
 * Suspense fallback while a route segment loads. Deliberately plain: it says it is
 * loading and shows no counts, statuses or "all clear" placeholders that could be
 * mistaken for real monitoring data.
 */
export default function Loading() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-background">
      <div
        role="status"
        aria-live="polite"
        data-testid="route-loading"
        className="flex items-center gap-2.5 text-sm text-muted-foreground"
      >
        <Loader2 className="size-4 motion-safe:animate-spin" aria-hidden />
        <span>Loading…</span>
      </div>
    </main>
  )
}
