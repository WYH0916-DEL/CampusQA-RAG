import { apiGet, apiPost } from './http'
import type { ChatMessage, Citation, Outcome } from '@/types/domain'

export type TurnTerminalStatus = 'done' | 'error' | 'cancelled'
export type TurnStatus = TurnTerminalStatus | 'streaming'

export interface ApiHistoryMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  status: TurnStatus
  outcome?: Outcome | null
  errorCode?: string | null
  interrupted?: boolean
  conversational?: boolean
  choices?: string[]
  truncated?: boolean
  citations?: Citation[]
  createdAt: string
}

export interface CancelTurnResult {
  messageId: string
  status: TurnTerminalStatus
}

export interface TurnPair {
  title?: string
  user: ApiHistoryMessage | null
  assistant: ApiHistoryMessage | null
}

export type SleepFn = (ms: number, signal?: AbortSignal) => Promise<void>
export type FetchMessagesFn = (clientRequestId: string, signal?: AbortSignal) => Promise<unknown>
export type SendCancelFn = (sessionId: string, clientRequestId: string, signal?: AbortSignal) => Promise<CancelTurnResult>

export interface TurnPollResult {
  pair: TurnPair
  settled: boolean
  attempts: number
  lastError?: unknown
}

export interface CancelReconcileResult {
  cancelResult: CancelTurnResult | null
  cancelError: unknown
  poll: TurnPollResult
}

export const DEFAULT_POLL_INTERVAL_MS = 500
export const DISCONNECT_POLL_MAX_ATTEMPTS = 10
export const DUPLICATE_POLL_INTERVAL_MS = 700
export const DUPLICATE_POLL_MAX_ATTEMPTS = 20

export const CANCEL_POLL_INTERVAL_MS = 400
export const CANCEL_POLL_MAX_ATTEMPTS = 8

export function defaultSleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const timer = setTimeout(() => {
      cleanup()
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      cleanup()
      reject(new DOMException('Aborted', 'AbortError'))
    }
    function cleanup(): void {
      signal?.removeEventListener('abort', onAbort)
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

function isAbortErrorValue(value: unknown): boolean {
  return value instanceof DOMException && value.name === 'AbortError'
}

function isTurnStatus(value: unknown): value is TurnStatus {
  return value === 'streaming' || value === 'done' || value === 'error' || value === 'cancelled'
}

function isHistoryMessage(value: unknown): value is ApiHistoryMessage {
  if (!value || typeof value !== 'object') return false
  const record = value as Record<string, unknown>
  return (
    typeof record.id === 'string' &&
    (record.role === 'user' || record.role === 'assistant') &&
    typeof record.content === 'string' &&
    isTurnStatus(record.status)
  )
}

export function parseTurnPair(payload: unknown): TurnPair {
  const rawItems = Array.isArray(payload)
    ? payload
    : payload && typeof payload === 'object' && Array.isArray((payload as Record<string, unknown>).items)
      ? ((payload as Record<string, unknown>).items as unknown[])
      : []
  const items = rawItems.filter(isHistoryMessage)
  return {
    ...(payload && typeof payload === 'object' && 'title' in payload && typeof payload.title === 'string'
      ? { title: payload.title } : {}),
    user: items.find((item) => item.role === 'user') ?? null,
    assistant: items.find((item) => item.role === 'assistant') ?? null,
  }
}

export function isSettledPair(pair: TurnPair): boolean {
  return pair.assistant !== null && pair.assistant.status !== 'streaming'
}

export async function pollTurnMessages(
  clientRequestId: string,
  options: {
    fetchMessages: FetchMessagesFn
    sleep?: SleepFn
    intervalMs?: number
    maxAttempts?: number
    signal?: AbortSignal
  },
): Promise<TurnPollResult> {
  const sleep = options.sleep ?? defaultSleep
  const intervalMs = options.intervalMs ?? DEFAULT_POLL_INTERVAL_MS
  const maxAttempts = Math.max(1, Math.floor(options.maxAttempts ?? DISCONNECT_POLL_MAX_ATTEMPTS))
  let lastPair: TurnPair = { user: null, assistant: null }
  let lastError: unknown

  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    if (options.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    try {
      const payload = await options.fetchMessages(clientRequestId, options.signal)
      const pair = parseTurnPair(payload)
      lastPair = pair
      if (isSettledPair(pair)) {
        return { pair, settled: true, attempts: attempt }
      }
    } catch (error) {
      if (isAbortErrorValue(error) || options.signal?.aborted) {
        throw new DOMException('Aborted', 'AbortError')
      }
      lastError = error
    }

    if (attempt < maxAttempts) {
      await sleep(intervalMs, options.signal)
    }
  }
  return { pair: lastPair, settled: false, attempts: maxAttempts, lastError }
}

export function settleLocalStages(message: ChatMessage): void {
  if (!message.stages || message.status === 'streaming') return
  message.stages = message.stages.map((stage) => {
    if (message.status === 'done') {
      if (stage.state === 'active') return { ...stage, state: 'done' }
      if (stage.state === 'pending') return { ...stage, state: 'skipped' }
      return stage
    }
    return stage.state === 'done' ? stage : { ...stage, state: 'skipped' }
  })
}

/** 用服务端权威快照原地覆盖本地气泡字段，保证与刷新历史一致（AC-U02-04）。 */
export function applyTurnPairToLocal(
  target: { user: ChatMessage | null; assistant: ChatMessage },
  pair: TurnPair,
): void {
  const server = pair.assistant
  if (server) {
    const local = target.assistant
    local.id = server.id
    local.status = server.status
    local.interrupted = server.status === 'cancelled' && server.interrupted === true
    local.truncated = server.status === 'done' && server.truncated === true
    local.conversational = server.status === 'done' && server.conversational === true
    local.choices = server.status === 'done' ? server.choices : undefined
    local.content = server.content
    local.outcome = server.status === 'done' ? (server.outcome ?? null) : null
    local.errorCode = server.status === 'error' ? (server.errorCode ?? null) : null
    local.citations =
      server.status === 'done' && Array.isArray(server.citations)
        ? [...server.citations]
        : []
    local.requestId = server.status === 'error' ? (local.requestId ?? null) : null
    settleLocalStages(local)
  }
  if (pair.user && target.user) {
    target.user.id = pair.user.id
    target.user.content = pair.user.content
  }
}

export async function cancelAndReconcileTurn(options: {
  sessionId: string
  clientRequestId: string
  fetchMessages?: FetchMessagesFn
  sendCancel?: SendCancelFn
  sleep?: SleepFn
  signal?: AbortSignal
  maxAttempts?: number
  afterCancelRequest?: () => void
}): Promise<CancelReconcileResult> {
  const sendCancel: SendCancelFn =
    options.sendCancel ??
    ((sessionId, clientRequestId, signal) =>
      apiPost<CancelTurnResult>(
        `/chat/sessions/${encodeURIComponent(sessionId)}/cancel`,
        { clientRequestId },
        { signal },
      ))

  let cancelResult: CancelTurnResult | null = null
  let cancelError: unknown = null
  try {
    cancelResult = await sendCancel(options.sessionId, options.clientRequestId, options.signal)
  } catch (error) {
    if (isAbortErrorValue(error) || options.signal?.aborted) {
      throw new DOMException('Aborted', 'AbortError')
    }
    cancelError = error
  }
  if (options.signal?.aborted) throw new DOMException('Aborted', 'AbortError')
  options.afterCancelRequest?.()

  const fetchMessages: FetchMessagesFn =
    options.fetchMessages ??
    ((clientRequestId, signal) =>
      apiGet<unknown>(
        `/chat/sessions/${encodeURIComponent(options.sessionId)}/messages?clientRequestId=${encodeURIComponent(clientRequestId)}`,
        { signal },
      ))
  const poll = await pollTurnMessages(options.clientRequestId, {
    fetchMessages,
    sleep: options.sleep,
    signal: options.signal,
    intervalMs: CANCEL_POLL_INTERVAL_MS,
    maxAttempts: options.maxAttempts ?? CANCEL_POLL_MAX_ATTEMPTS,
  })
  return { cancelResult, cancelError, poll }
}

export function isDuplicateRequestError(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false
  const record = error as Record<string, unknown>
  return record.status === 409 && record.code === 'DUPLICATE_REQUEST'
}
