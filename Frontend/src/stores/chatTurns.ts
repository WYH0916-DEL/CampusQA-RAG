import { defineStore } from 'pinia'
import { reactive, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'

import {
  applyTurnPairToLocal,
  cancelAndReconcileTurn,
  DEFAULT_POLL_INTERVAL_MS,
  DISCONNECT_POLL_MAX_ATTEMPTS,
  DUPLICATE_POLL_INTERVAL_MS,
  DUPLICATE_POLL_MAX_ATTEMPTS,
  isDuplicateRequestError,
  isSettledPair,
  parseTurnPair,
  pollTurnMessages,
  settleLocalStages,
} from '@/api/chatRecovery'
import { apiGet, apiPost, ApiError } from '@/api/http'
import { isAbortError, streamSse } from '@/api/sse'
import { useAuthStore } from '@/stores/auth'
import { useRecentSessionsStore } from '@/stores/recentSessions'
import type { ChatMessage, ChatSession, Citation, Outcome, StageKey } from '@/types/domain'
import { campusTime } from '@/utils/campusTime'
import { notifyApiError } from '@/utils/feedback'
import { createUuid } from '@/utils/uuid'

export const CHAT_STAGES: StageKey[] = ['rewrite', 'retrieve', 'rerank', 'generate', 'verify']
const SETTLED_CACHE_LIMIT = 24

interface ChatTurn {
  clientRequestId: string
  sessionId: string | null
  createdSession: ChatSession | null
  user: ChatMessage | null
  assistant: ChatMessage
  replaces?: { assistantId: string; userId: string; clientRequestId?: string }
  busy: boolean
  cancelling: boolean
  recoveryPending: boolean
  stream: AbortController
  recovery: AbortController
}

interface StartTurn {
  sessionId: string | null
  question: string
  draft: string
  clarifiesMessageId?: string
  retry?: { assistantId: string; user: ChatMessage }
}

async function createSession(requestKey: string, signal: AbortSignal): Promise<ChatSession> {
  const reply = await apiPost<{ id?: string; sessionId?: string; session?: { id?: string }; title?: string; topicId?: string }>(
    '/chat/sessions', {}, { headers: { 'Idempotency-Key': requestKey }, signal },
  )
  const id = reply?.id ?? reply?.sessionId ?? reply?.session?.id
  if (typeof id !== 'string' || !id) {
    throw new ApiError(502, 'INVALID_RESPONSE', '无法打开新会话，请重试。')
  }
  const now = campusTime(new Date().toISOString())
  return {
    id, title: typeof reply.title === 'string' && reply.title ? reply.title : '新会话',
    topicId: typeof reply.topicId === 'string' ? reply.topicId : null,
    isPinned: false, createdAt: now, updatedAt: now, preview: '', messages: [],
  }
}

function fetchTurn(sessionId: string) {
  const path = `/chat/sessions/${encodeURIComponent(sessionId)}/messages`
  return (requestId: string, signal?: AbortSignal) =>
    apiGet<unknown>(`${path}?clientRequestId=${encodeURIComponent(requestId)}`, { signal })
}

function mergeMessages(history: ChatMessage[], turns: ChatTurn[]): ChatMessage[] {
  let messages = [...history]
  for (const turn of turns) {
    const replaced = turn.replaces
    if (replaced) {
      messages = messages.filter((message) =>
        message.id !== (message.role === 'user' ? replaced.userId : replaced.assistantId) &&
        (!replaced.clientRequestId || message.clientRequestId !== replaced.clientRequestId),
      )
    }
    const userIndex = turn.user === null ? -1 : messages.findIndex(
      (message) => message.role === 'user' &&
        (message.id === turn.user?.id || message.clientRequestId === turn.clientRequestId),
    )
    const assistantIndex = messages.findIndex(
      (message) => message.role === 'assistant' &&
        (message.id === turn.assistant.id || message.clientRequestId === turn.clientRequestId),
    )
    if (assistantIndex !== -1) {
      if (messages[assistantIndex]?.status === 'streaming') messages[assistantIndex] = turn.assistant
      if (turn.user && userIndex === -1) messages.splice(assistantIndex, 0, turn.user)
    } else if (userIndex !== -1) {
      messages.splice(userIndex + 1, 0, turn.assistant)
    } else {
      if (turn.user) messages.push(turn.user)
      messages.push(turn.assistant)
    }
  }
  return messages
}

export const useChatTurnsStore = defineStore('chatTurns', () => {
  const auth = useAuthStore()
  const recents = useRecentSessionsStore()
  const turns = reactive(new Map<string, ChatTurn>())
  const provisional = shallowRef<ChatTurn | null>(null)
  const titles = reactive(new Map<string, string>())
  let sessionRequestKey: string | null = null

  watch([() => auth.user?.id, () => auth.token, () => auth.isPreview], () => {
    for (const turn of turns.values()) {
      turn.stream.abort()
      turn.recovery.abort()
    }
    turns.clear()
    titles.clear()
    provisional.value = null
    sessionRequestKey = null
  }, { flush: 'sync' })

  function current(turn: ChatTurn): boolean {
    return turns.get(turn.clientRequestId) === turn
  }

  function activeFor(sessionId: string | null): ChatTurn | null {
    if (!sessionId) return provisional.value
    return [...turns.values()].reverse().find(
      (turn) => turn.sessionId === sessionId && (turn.busy || turn.recoveryPending),
    ) ?? null
  }

  function acknowledgeSession(sessionId: string | null): void {
    if (sessionId && provisional.value?.sessionId === sessionId) provisional.value = null
  }

  function sessionView(sessionId: string | null, history: ChatSession | null): ChatSession | null {
    const matching = sessionId
      ? [...turns.values()].filter((turn) => turn.sessionId === sessionId)
      : provisional.value?.sessionId ? [provisional.value] : []
    const latest = matching.at(-1)
    const base = history ?? matching.find((turn) => turn.createdSession)?.createdSession ??
      (sessionId && latest ? {
        id: sessionId, title: '', topicId: null, isPinned: false,
        createdAt: '', updatedAt: '', preview: '', messages: [],
      } : null)
    if (!base) return null
    if (!latest) return base
    return {
      ...base,
      title: titles.get(base.id) ?? base.title,
      messages: mergeMessages(base.messages, matching),
    }
  }

  function remember(turn: ChatTurn): void {
    turns.set(turn.clientRequestId, turn)
    const settled = [...turns.values()].filter(
      (item) => item !== provisional.value && !item.busy && !item.recoveryPending,
    )
    for (const item of settled.slice(0, Math.max(0, settled.length - SETTLED_CACHE_LIMIT))) {
      turns.delete(item.clientRequestId)
      if (item.sessionId && ![...turns.values()].some((other) => other.sessionId === item.sessionId)) {
        titles.delete(item.sessionId)
      }
    }
  }

  async function recover(turn: ChatTurn, duplicate = false): Promise<void> {
    if (!turn.sessionId || !current(turn)) return
    const signal = turn.recovery.signal
    const poll = await pollTurnMessages(turn.clientRequestId, {
      fetchMessages: fetchTurn(turn.sessionId),
      signal,
      intervalMs: duplicate ? DUPLICATE_POLL_INTERVAL_MS : DEFAULT_POLL_INTERVAL_MS,
      maxAttempts: duplicate ? DUPLICATE_POLL_MAX_ATTEMPTS : DISCONNECT_POLL_MAX_ATTEMPTS,
    })
    if (!current(turn) || signal.aborted || turn.cancelling) return
    if (poll.pair.title) titles.set(turn.sessionId, poll.pair.title)
    if (poll.pair.assistant) applyTurnPairToLocal(turn, poll.pair)
    if (!poll.pair.assistant && !poll.lastError && turn.assistant.id === `assistant-${turn.clientRequestId}`) {
      Object.assign(turn.assistant, {
        status: 'error', errorCode: 'NOT_ACCEPTED', outcome: null, citations: [],
        content: '未能确认问题是否发送成功，请稍后重试。',
      })
      settleLocalStages(turn.assistant)
    }
    turn.recoveryPending = turn.assistant.status === 'streaming' && !poll.settled
  }

  async function run(turn: ChatTurn, options: StartTurn): Promise<void> {
    let terminal = false
    try {
      if (!turn.sessionId) {
        sessionRequestKey ??= createUuid()
        const created = await createSession(sessionRequestKey, turn.stream.signal)
        if (!current(turn) || turn.stream.signal.aborted) return
        sessionRequestKey = null
        turn.createdSession = created
        turn.sessionId = created.id
        void recents.refreshRecentSessions()
      }
      const sessionId = turn.sessionId
      await streamSse({
        path: `/chat/sessions/${encodeURIComponent(sessionId)}/messages`,
        body: {
          content: options.question,
          clientRequestId: turn.clientRequestId,
          ...(options.clarifiesMessageId ? { clarifiesMessageId: options.clarifiesMessageId } : {}),
        },
        signal: turn.stream.signal,
        onOpen: () => {
          const draftKey = options.sessionId ?? ''
          if (current(turn) && !options.retry && !options.clarifiesMessageId &&
            auth.getChatDraft(draftKey) === options.draft) auth.setChatDraft(draftKey, '')
        },
        onEvent: (event) => {
          if (terminal || !current(turn) || turn.stream.signal.aborted) return
          let payload: Record<string, unknown>
          try {
            const value: unknown = JSON.parse(event.data)
            if (!value || typeof value !== 'object') return
            payload = value as Record<string, unknown>
          } catch {
            return
          }
          const message = turn.assistant
          if (event.event === 'stage' && CHAT_STAGES.includes(payload.stage as StageKey)) {
            message.stages?.forEach((stage) => {
              if (stage.key === payload.stage) stage.state = 'active'
              else if (stage.state === 'active') stage.state = 'done'
            })
          } else if (event.event === 'token' && typeof payload.delta === 'string') {
            message.content += payload.delta
          } else if (event.event === 'citation' && typeof payload.citationId === 'string') {
            message.citations ??= []
            if (!message.citations.some((item) => item.citationId === payload.citationId)) {
              message.citations.push(payload as unknown as Citation)
            }
          } else if (event.event === 'done') {
            terminal = true
            message.status = 'done'
            message.conversational = payload.conversational === true
            if (Array.isArray(payload.choices)) {
              message.choices = payload.choices.filter((item): item is string => typeof item === 'string' && !!item.trim())
            }
            if (typeof payload.sessionTitle === 'string' && payload.sessionTitle) {
              titles.set(sessionId, payload.sessionTitle)
            }
            message.outcome = (payload.outcome as Outcome | undefined) ?? 'answered'
            message.truncated = payload.truncated === true
            message.finishReason = typeof payload.finishReason === 'string' ? payload.finishReason : null
            if (typeof payload.messageId === 'string') message.id = payload.messageId
            settleLocalStages(message)
            if (!turn.cancelling) {
              finish(turn)
              turn.stream.abort()
            }
          } else if (event.event === 'error') {
            terminal = true
            message.status = 'error'
            message.errorCode = typeof payload.code === 'string' ? payload.code : 'STREAM_ERROR'
            message.requestId = typeof payload.requestId === 'string' ? payload.requestId : null
            message.content = typeof payload.message === 'string'
              ? `生成未完成：${payload.message}` : '生成未完成，请稍后重试。'
            settleLocalStages(message)
            if (!turn.cancelling) {
              finish(turn)
              turn.stream.abort()
            }
          }
        },
      })
    } catch (error) {
      if (!current(turn) || turn.cancelling || turn.stream.signal.aborted) return
      if (terminal) {
        finish(turn)
        return
      }
      if (!turn.sessionId) {
        if (error instanceof ApiError && error.status === 404) sessionRequestKey = null
        turns.delete(turn.clientRequestId)
        if (provisional.value === turn) provisional.value = null
        if (!isAbortError(error)) notifyApiError(error, '创建会话')
        return
      }
      const duplicate = isDuplicateRequestError(error)
      if (!duplicate && error instanceof ApiError && error.status > 0 && error.code !== 'STREAM_UNAVAILABLE') {
        Object.assign(turn.assistant, {
          status: 'error', errorCode: error.code, requestId: error.requestId,
          content: '本次提问未能完成。你的问题已保留，请根据下方提示重试或稍后再试。',
        })
        settleLocalStages(turn.assistant)
        notifyApiError(error, '发送提问')
        terminal = true
      }
      if (!terminal) {
        await reconcile(turn, duplicate)
        return
      }
    }
    if (!current(turn) || turn.cancelling || turn.stream.signal.aborted) return
    if (terminal) finish(turn)
    else await reconcile(turn)
  }

  function finish(turn: ChatTurn): void {
    if (!current(turn) || !turn.busy) return
    turn.busy = false
    void recents.refreshRecentSessions()
  }

  async function reconcile(turn: ChatTurn, duplicate = false): Promise<void> {
    const signal = turn.recovery.signal
    turn.recoveryPending = turn.assistant.status === 'streaming'
    try {
      await recover(turn, duplicate)
    } catch (error) {
      if (current(turn) && !signal.aborted && !turn.cancelling && !isAbortError(error)) {
        turn.recoveryPending = true
        notifyApiError(error, '恢复提问状态')
      }
    } finally {
      if (!signal.aborted && !turn.cancelling) finish(turn)
    }
  }

  function start(options: StartTurn): boolean {
    if (!auth.user || !auth.token || auth.isPreview || activeFor(options.sessionId)) return false
    const requestId = createUuid()
    const now = campusTime(new Date().toISOString())
    const turn = reactive<ChatTurn>({
      clientRequestId: requestId, sessionId: options.sessionId, createdSession: null,
      user: {
        id: `user-${requestId}`, clientRequestId: requestId, role: 'user',
        content: options.question, createdAt: now, status: 'done',
      },
      assistant: {
        id: `assistant-${requestId}`, clientRequestId: requestId, role: 'assistant',
        content: '', createdAt: now, status: 'streaming',
        stages: CHAT_STAGES.map((key) => ({ key, state: 'pending' })),
      },
      replaces: options.retry && {
        assistantId: options.retry.assistantId,
        userId: options.retry.user.id,
        clientRequestId: options.retry.user.clientRequestId,
      },
      busy: true, cancelling: false, recoveryPending: false,
      stream: new AbortController(), recovery: new AbortController(),
    })
    remember(turn)
    if (!options.sessionId) provisional.value = turn
    void run(turn, options)
    return true
  }

  function trackHistory(sessionId: string, messages: ChatMessage[]): void {
    for (const message of messages) {
      const requestId = message.clientRequestId
      if (message.role !== 'assistant' || !requestId) continue
      const existing = turns.get(requestId)
      if (existing) {
        if (existing.sessionId === sessionId && existing.recoveryPending &&
          !existing.cancelling && message.status !== 'streaming') {
          const pair = parseTurnPair(messages.filter((item) => item.clientRequestId === requestId))
          if (isSettledPair(pair)) {
            existing.recovery.abort()
            applyTurnPairToLocal(existing, pair)
            existing.recoveryPending = false
            finish(existing)
          }
        }
        continue
      }
      if (message.status !== 'streaming') continue
      const turn = reactive<ChatTurn>({
        clientRequestId: requestId, sessionId, createdSession: null,
        user: messages.find((item) => item.role === 'user' && item.clientRequestId === requestId) ?? null,
        assistant: { ...message }, busy: true, cancelling: false, recoveryPending: false,
        stream: new AbortController(), recovery: new AbortController(),
      })
      remember(turn)
      void reconcile(turn)
    }
  }

  async function refresh(message: ChatMessage): Promise<void> {
    const turn = [...turns.values()].find((item) => item.assistant === message)
    if (!turn?.recoveryPending || turn.busy) return
    turn.busy = true
    turn.recovery = new AbortController()
    await reconcile(turn)
  }

  async function stop(sessionId: string | null): Promise<void> {
    const turn = activeFor(sessionId)
    if (!turn?.busy || turn.cancelling || turn.assistant.status !== 'streaming') return
    if (!turn.sessionId) {
      turns.delete(turn.clientRequestId)
      if (provisional.value === turn) provisional.value = null
      sessionRequestKey = null
      turn.stream.abort()
      return
    }
    turn.cancelling = true
    turn.recovery.abort()
    turn.recovery = new AbortController()
    try {
      const result = await cancelAndReconcileTurn({
        sessionId: turn.sessionId,
        clientRequestId: turn.clientRequestId,
        fetchMessages: fetchTurn(turn.sessionId),
        signal: turn.recovery.signal,
        afterCancelRequest: () => turn.stream.abort(),
      })
      if (!current(turn)) return
      if (result.poll.pair.title) titles.set(turn.sessionId, result.poll.pair.title)
      if (result.poll.settled && result.poll.pair.assistant) {
        applyTurnPairToLocal(turn, result.poll.pair)
      } else if (result.cancelResult?.status === 'cancelled') {
        Object.assign(turn.assistant, {
          id: result.cancelResult.messageId, status: 'cancelled',
          outcome: null, errorCode: null, citations: [],
        })
        settleLocalStages(turn.assistant)
      } else if (turn.assistant.status === 'streaming' && result.poll.pair.assistant) {
        applyTurnPairToLocal(turn, result.poll.pair)
      }
      turn.recoveryPending = turn.assistant.status === 'streaming'
      if (turn.recoveryPending) {
        ElMessage.warning('已发出停止请求，本轮仍在后台确认状态，不会自动重新生成。')
        if (result.cancelError) notifyApiError(result.cancelError, '停止生成')
      }
    } catch (error) {
      if (current(turn) && !isAbortError(error)) {
        turn.recoveryPending = turn.assistant.status === 'streaming'
        notifyApiError(error, '停止生成')
      }
    } finally {
      turn.cancelling = false
      if (current(turn)) finish(turn)
    }
  }

  return { provisional, activeFor, acknowledgeSession, sessionView, start, trackHistory, refresh, stop }
})
