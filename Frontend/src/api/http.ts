import type { ApiErrorPayload } from '@/types/api'

const RAW_BASE = import.meta.env.VITE_API_BASE_URL || '/api/v1'
const API_BASE = RAW_BASE.endsWith('/') ? RAW_BASE.slice(0, -1) : RAW_BASE

export const AUTH_STORAGE_KEYS = {
  token: 'campusqa.accessToken',
  user: 'campusqa.user',
} as const

export interface RequestOptions {
  auth?: boolean
  body?: unknown
  headers?: Record<string, string>
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  notifyUnauthorized?: boolean
  signal?: AbortSignal
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId: string | null
  readonly details?: unknown
  readonly retryAfterSeconds: number | null

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null = null,
    details?: unknown,
    retryAfterSeconds: number | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.details = details
    this.retryAfterSeconds = retryAfterSeconds
  }
}

function readStorage(key: string): string | null {
  try {
    return globalThis.localStorage?.getItem(key) ?? null
  } catch {
    return null
  }
}

let activeToken: string | null | undefined
let sessionRequests = new AbortController()

export function getStoredToken(): string | null {
  return activeToken === undefined ? readStorage(AUTH_STORAGE_KEYS.token) : activeToken
}

export function setActiveToken(token: string | null): void {
  if (token !== getStoredToken()) {
    sessionRequests.abort()
    sessionRequests = new AbortController()
  }
  activeToken = token
}

export function authenticatedSignal(signal?: AbortSignal): AbortSignal {
  return signal ? AbortSignal.any([signal, sessionRequests.signal]) : sessionRequests.signal
}

export function clearStoredAuth(): void {
  setActiveToken(null)
  try {
    globalThis.localStorage?.removeItem(AUTH_STORAGE_KEYS.token)
    globalThis.localStorage?.removeItem(AUTH_STORAGE_KEYS.user)
  } catch {
    // 存储可能不可用（如隐私模式）；内存中的会话仍会被清理。
  }
}

/** 将 `/chat/sessions` 等契约路径解析到 VITE_API_BASE_URL。 */
export function apiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path
  return `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`
}

function looksLikeErrorPayload(value: unknown): value is ApiErrorPayload {
  return typeof value === 'object' && value !== null
}

export async function createApiError(response: Response, requestToken?: string): Promise<ApiError> {
  const requestId = response.headers.get('X-Request-Id')
  let payload: ApiErrorPayload = {}
  try {
    const text = await response.text()
    if (text) {
      const parsed: unknown = JSON.parse(text)
      if (looksLikeErrorPayload(parsed)) payload = parsed
    }
  } catch {
    // 非 JSON 响应仍会走下方的 HTTP 状态码兜底逻辑。
  }

  const code = typeof payload.code === 'string' ? payload.code : `HTTP_${response.status}`
  const message =
    typeof payload.message === 'string' && payload.message
      ? payload.message
      : `请求失败（HTTP ${response.status}）`
  const bodyRequestId = typeof payload.requestId === 'string' ? payload.requestId : null

  if (response.status === 401 && code === 'AUTH_EXPIRED' && requestToken && requestToken === getStoredToken()) {
    clearStoredAuth()
    globalThis.dispatchEvent(new CustomEvent('campusqa:unauthorized'))
  }

  const retryAfter = response.headers.get('Retry-After')
  const seconds = retryAfter && /^\d+$/.test(retryAfter) ? Number(retryAfter) : 0
  const retryAfterSeconds = Number.isSafeInteger(seconds) && seconds > 0 ? seconds : null
  return new ApiError(
    response.status,
    code,
    message,
    bodyRequestId ?? requestId,
    payload.details,
    retryAfterSeconds,
  )
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET'
  const headers = new Headers(options.headers)
  headers.set('Accept', 'application/json')

  let body: BodyInit | undefined
  if (options.body !== undefined) {
    if (
      options.body instanceof FormData ||
      options.body instanceof Blob ||
      options.body instanceof URLSearchParams
    ) {
      body = options.body
    } else {
      headers.set('Content-Type', 'application/json')
      body = JSON.stringify(options.body)
    }
  }

  const token = options.auth === false ? null : getStoredToken()
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  let response: Response
  try {
    response = await fetch(apiUrl(path), {
      method,
      headers,
      body,
      signal: token ? authenticatedSignal(options.signal) : options.signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务，请确认服务已启动或稍后重试。')
  }

  if (!response.ok) {
    throw await createApiError(response, options.notifyUnauthorized === false ? undefined : token ?? undefined)
  }
  if (response.status === 204) return undefined as T
  try {
    return (await response.json()) as T
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error
    throw new ApiError(
      response.status,
      'INVALID_RESPONSE_JSON',
      '服务响应格式异常，请稍后重试。',
      response.headers.get('X-Request-Id'),
    )
  }
}

export function apiGet<T>(path: string, options: Omit<RequestOptions, 'method' | 'body'> = {}) {
  return apiRequest<T>(path, { ...options, method: 'GET' })
}

export function apiPost<T>(path: string, body?: unknown, options: Omit<RequestOptions, 'method' | 'body'> = {}) {
  return apiRequest<T>(path, { ...options, method: 'POST', body })
}

export function apiPatch<T>(path: string, body?: unknown, options: Omit<RequestOptions, 'method' | 'body'> = {}) {
  return apiRequest<T>(path, { ...options, method: 'PATCH', body })
}

export function apiPut<T>(path: string, body?: unknown, options: Omit<RequestOptions, 'method' | 'body'> = {}) {
  return apiRequest<T>(path, { ...options, method: 'PUT', body })
}

export function apiDelete<T = void>(path: string, options: Omit<RequestOptions, 'method' | 'body'> = {}) {
  return apiRequest<T>(path, { ...options, method: 'DELETE' })
}
