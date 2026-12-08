import Link from 'next/link'
import { SearchX } from 'lucide-react'

/**
 * Rendered for unmatched URLs and for notFound() inside a route segment.
 * Lives inside the root layout, so the app theme and fonts apply.
 */
export default function NotFound() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-background p-6">
      <div
        data-testid="not-found"
        className="flex w-full max-w-md flex-col items-center gap-3 rounded-lg border border-border bg-card/60 p-8 text-center"
      >
        <SearchX className="size-9 text-muted-foreground" aria-hidden />
        <h1 className="text-lg font-semibold text-foreground">Page not found</h1>
        <p className="text-sm text-muted-foreground">
          This address doesn&apos;t match any page in the console. It may have been mistyped or
          moved.
        </p>
        <Link
          href="/"
          className="mt-1 inline-flex items-center rounded-md bg-primary px-3.5 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
        >
          Back to the dashboard
        </Link>
      </div>
    </main>
  )
}
