import type { ApiErrorShape, TokenResponse } from '../types/auth'
import { tokenStorage } from '../auth/tokenStorage'

const RAW_BASE_URL = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'
export const API_BASE_URL = RAW_BASE_URL.replace(/\/+$/, '')

export class ApiError extends Error implements ApiErrorShape {
  status: number
  code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

interface RequestOptions extends Omit<RequestInit, 'body'> {
  body?: unknown
  skipAuth?: boolean
  _isRetry?: boolean
}

let refreshPromise: Promise<TokenResponse | null> | null = null
let onAuthFailure: (() => void) | null = null

export function setAuthFailureHandler(handler: (() => void) | null): void {
  onAuthFailure = handler
}

async function parseErrorResponse(response: Response): Promise<ApiError> {
  const status = response.status
  try {
    const data = await response.json()
    if (data && typeof data === 'object' && 'error' in data && data.error && typeof data.error === 'object') {
      const err = data.error as { code?: string; message?: string }
      return new ApiError(status, err.code ?? 'API_ERROR', err.message ?? 'Request failed')
    }
    if (data && typeof data === 'object' && 'detail' in data) {
      const detail = (data as { detail: unknown }).detail
      if (Array.isArray(detail) && detail.length > 0) {
        const first = detail[0] as { msg?: string }
        return new ApiError(status, 'VALIDATION_ERROR', first?.msg ?? 'Validation error')
      }
      if (typeof detail === 'string') {
        return new ApiError(status, 'API_ERROR', detail)
      }
    }
  } catch {
    // Non-JSON response body
  }
  return new ApiError(status, 'HTTP_ERROR', `Request failed with status ${status}`)
}

async function attemptTokenRefresh(): Promise<TokenResponse | null> {
  const refreshToken = tokenStorage.getRefreshToken()
  if (!refreshToken) return null

  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const res = await fetch(`${API_BASE_URL}/auth/refresh`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: refreshToken }),
        })
        if (!res.ok) {
          tokenStorage.clear()
          return null
        }
        const tokens = (await res.json()) as TokenResponse
        tokenStorage.saveTokens(tokens)
        return tokens
      } catch {
        return null
      } finally {
        refreshPromise = null
      }
    })()
  }

  return refreshPromise
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, skipAuth = false, _isRetry = false, headers: customHeaders, ...rest } = options
  const headers = new Headers(customHeaders)

  if (body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  if (!skipAuth) {
    let accessToken = tokenStorage.getAccessToken()
    if (accessToken && tokenStorage.isAccessTokenExpired()) {
      const refreshed = await attemptTokenRefresh()
      accessToken = refreshed?.access_token ?? null
    }
    if (accessToken) {
      headers.set('Authorization', `Bearer ${accessToken}`)
    }
  }

  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  const response = await fetch(`${API_BASE_URL}${normalizedPath}`, {
    ...rest,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })

  if (response.status === 401 && !skipAuth && !_isRetry) {
    const refreshed = await attemptTokenRefresh()
    if (refreshed) {
      return request<T>(path, { ...options, _isRetry: true })
    }
    tokenStorage.clear()
    onAuthFailure?.()
  }

  if (!response.ok) {
    throw await parseErrorResponse(response)
  }

  if (response.status === 204) {
    return undefined as T
  }

  return (await response.json()) as T
}

export const apiClient = {
  get: <T>(path: string, options?: RequestOptions) =>
    request<T>(path, { ...options, method: 'GET' }),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: 'POST', body }),
  patch: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: 'PATCH', body }),
  delete: <T>(path: string, options?: RequestOptions) =>
    request<T>(path, { ...options, method: 'DELETE' }),
}
