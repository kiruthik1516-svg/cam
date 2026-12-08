'use client'

import { useEffect } from 'react'
import { reportError } from '@/lib/report-error'

/**
 * Last-resort boundary for errors in the root layout. It replaces the root layout,
 * so it must render its own <html>/<body> and cannot rely on global CSS or Tailwind.
 */
export default function GlobalError({
  error,
  retry,
  reset,
}: {
  error: Error & { digest?: string }
  retry?: () => void
  reset?: () => void
}) {
  useEffect(() => {
    reportError(error, { boundary: 'global', digest: error.digest })
  }, [error])

  const recover = retry ?? reset ?? (() => window.location.reload())

  return (
    <html lang="en">
      <body
        style={{
          margin: 0,
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          background: '#0b0f14',
          color: '#e5e7eb',
          fontFamily: 'system-ui, -apple-system, Segoe UI, sans-serif',
        }}
      >
        <div
          role="alert"
          style={{
            maxWidth: 480,
            padding: 32,
            textAlign: 'center',
            border: '1px solid rgba(239,68,68,0.5)',
            borderRadius: 8,
            background: 'rgba(239,68,68,0.06)',
          }}
        >
          <h1 style={{ fontSize: 18, margin: '0 0 8px' }}>The dashboard failed to start</h1>
          <p style={{ fontSize: 14, margin: '0 0 12px', color: '#9ca3af' }}>
            A critical error stopped the application from rendering. No monitoring data is
            being shown. Reload to try again.
          </p>
          {error.digest ? (
            <p style={{ fontSize: 11, fontFamily: 'monospace', color: '#9ca3af' }}>
              Reference: {error.digest}
            </p>
          ) : null}
          <button
            type="button"
            onClick={() => recover()}
            style={{
              marginTop: 8,
              padding: '8px 16px',
              borderRadius: 6,
              border: '1px solid #374151',
              background: '#111827',
              color: '#e5e7eb',
              fontSize: 14,
              cursor: 'pointer',
            }}
          >
            Try again
          </button>
        </div>
      </body>
    </html>
  )
}
