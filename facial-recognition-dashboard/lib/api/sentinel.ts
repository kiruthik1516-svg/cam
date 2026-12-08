import { authFetch, handleResponse } from './config'

/**
 * GET a /api/sentinel/* JSON endpoint for use as a React Query `queryFn`.
 * Throws on any non-2xx so the query enters its error state; callers must never turn a
 * failure into an empty/"all clear" result.
 */
export async function sentinelJson<T>(path: string): Promise<T> {
  const res = await authFetch(path)
  return handleResponse<T>(res)
}
