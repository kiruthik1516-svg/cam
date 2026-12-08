import * as Sentry from '@sentry/nextjs';

Sentry.init({
  dsn: process.env.NEXT_PUBLIC_SENTRY_DSN,
  // 100% tracing is a dev setting; override with NEXT_PUBLIC_SENTRY_TRACES_SAMPLE_RATE if needed.
  tracesSampleRate: Number(process.env.NEXT_PUBLIC_SENTRY_TRACES_SAMPLE_RATE ?? 0.1),
  debug: false,
});
