import axios from 'axios'
import type { ApiErrorBody, Paginated } from '../types'

export interface AppApiError extends Error {
  code: string
  status?: number
  fields?: Record<string, unknown>
}

export const api = axios.create({
  baseURL: '/api/v2',
  withCredentials: true,
  xsrfCookieName: 'csrftoken',
  xsrfHeaderName: 'X-CSRFToken',
  headers: { Accept: 'application/json' },
})

/** Ask Django to set the CSRF cookie before the first unsafe request. */
export async function ensureCsrf(): Promise<void> {
  await api.get('/auth/csrf/')
}

export function toApiError(error: unknown): AppApiError {
  if (axios.isAxiosError(error)) {
    const body = error.response?.data as ApiErrorBody | undefined
    const result = new Error(
      body?.error?.detail || error.message || 'Request failed.',
    ) as AppApiError
    result.code = body?.error?.code || 'request_failed'
    result.status = error.response?.status
    result.fields = body?.error?.fields
    return result
  }
  if (error instanceof Error) {
    const result = error as AppApiError
    result.code = result.code || 'unknown_error'
    return result
  }
  const result = new Error('Unexpected error.') as AppApiError
  result.code = 'unknown_error'
  return result
}

export function errorMessage(error: unknown): string {
  return toApiError(error).message
}

/** First validation message for a field, if the API returned one. */
export function fieldError(
  error: unknown,
  field: string,
): string | undefined {
  const apiError = toApiError(error)
  const value = apiError.fields?.[field]
  if (Array.isArray(value)) {
    return value.length > 0 ? String(value[0]) : undefined
  }
  if (typeof value === 'string') {
    return value
  }
  return undefined
}

function apiPath(url: string): string {
  if (/^https?:\/\//i.test(url)) {
    const parsed = new URL(url)
    return parsed.pathname.replace(/^\/api\/v2/, '') + parsed.search
  }
  return url.replace(/^\/api\/v2/, '')
}

/** Follow DRF pagination and return every result. */
export async function fetchAllPages<T>(
  url: string,
  params?: Record<string, string | undefined>,
): Promise<T[]> {
  const items: T[] = []
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== '') {
      query.set(key, value)
    }
  }
  const queryString = query.toString()
  let next: string | null = queryString
    ? `${url}${url.includes('?') ? '&' : '?'}${queryString}`
    : url
  while (next) {
    const response: { data: Paginated<T> } = await api.get<Paginated<T>>(
      apiPath(next),
    )
    items.push(...response.data.results)
    next = response.data.next
  }
  return items
}
