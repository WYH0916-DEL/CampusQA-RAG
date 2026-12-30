<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { submitMessageCorrection, type CorrectionKind } from '@/api/corrections'
import { submitMessageFeedback } from '@/api/feedback'
import { createIdempotencyKey } from '@/api/favorites'
import { apiGet, apiPost, ApiError } from '@/api/http'
import {
  applyTurnPairToLocal,
  cancelAndReconcileTurn,
  DEFAULT_POLL_INTERVAL_MS,
  DISCONNECT_POLL_MAX_ATTEMPTS,
  DUPLICATE_POLL_INTERVAL_MS,
  DUPLICATE_POLL_MAX_ATTEMPTS,
  isDuplicateRequestError,
  pollTurnMessages,
  settleLocalStages,
  type TurnPair,
} from '@/api/chatRecovery'
import { isAbortError, streamSse } from '@/api/sse'
import { createUuid } from '@/utils/uuid'
import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import ErrorNotice from '@/components/ErrorNotice.vue'
import LoadingState from '@/components/LoadingState.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { HOT_QUESTIONS, PREVIEW_SESSIONS, TOPICS } from '@/data/fixtures'
import { campusTime } from '@/utils/campusTime'
import { useAuthStore } from '@/stores/auth'
import { useProfileActivityStore } from '@/stores/profileActivity'
import { previewSessions } from '@/stores/previewChat'
import { useRecentSessionsStore } from '@/stores/recentSessions'
import type {
  ChatMessage,
  ChatSession,
  Citation,
  HotQuestion,
  Outcome,
  StageKey,
  StageStep,
  Topic,
} from '@/types/domain'
import { displayDocTitle } from '@/utils/docTitle'
import { formatApiErrorForToast } from '@/utils/errors'
import { notifyApiError } from '@/utils/feedback'
import { OUTCOME_LABELS, OUTCOME_TONES } from '@/utils/labels'
import { renderMarkdown } from '@/utils/markdown'

const STAGE_LABELS: Record<StageKey, string> = {
  rewrite: '理解问题',
  retrieve: '检索证据',
  rerank: '筛选排序',
  generate: '组织回答',
  verify: '校验引用',
}
const ALL_STAGES: StageKey[] = ['rewrite', 'retrieve', 'rerank', 'generate', 'verify']

const auth = useAuthStore()
const recents = useRecentSessionsStore()
const profileActivity = useProfileActivityStore()
const route = useRoute()
const router = useRouter()

const session = ref<ChatSession | null>(null)
const inputEl = ref<HTMLTextAreaElement | null>(null)
const messagesEl = ref<HTMLElement | null>(null)
const generating = ref(false)
const topics = ref<Topic[]>([])
const hotQuestions = ref<HotQuestion[]>([])
const recommendedQuestions = ref<HotQuestion[]>([])
const selectedTopicId = ref<string | null>(null)
let recommendedSeq = 0
const selectedTopic = computed(
  () => topics.value.find((item) => item.id === selectedTopicId.value) ?? null,
)
const hotVisible = computed(() => hotQuestions.value.slice(0, 3))
const recommendedVisible = computed(() => {
  const seen = new Set(hotVisible.value.map((item) => item.question.trim()))
  return recommendedQuestions.value.filter((item) => !seen.has(item.question.trim())).slice(0, 3)
})
const topicsOpen = ref(false)
const focusedMessageId = ref<string | null>(null)
const actionsMenuFor = ref<string | null>(null)
const selectedCitation = ref<Citation | null>(null)
const asideOpen = ref(false)
const correctionTarget = ref<ChatMessage | null>(null)
const correctionType = ref<CorrectionKind>('correction')
const correctionText = ref('')
const correctionBusy = ref(false)
const correctionError = ref('')
const correctionKey = ref('')
const currentRequestId = ref<string | null>(null)
const composerExpanded = ref(false)
const pendingQuickQuestion = ref<string | null>(null)
const pendingQuickDraft = ref('')
const undoDraftSnapshot = ref<string | null>(null)
let pendingQuickSelection = { start: 0, end: 0 }
let draftUndoTimer: ReturnType<typeof setTimeout> | null = null

let streamController: AbortController | null = null
let streamSequence = 0
const cancelling = ref(false)
const recoveryPendingIds = ref<string[]>([])
let recoveryController: AbortController | null = null
let activeTurnContext: ActiveTurnContext | null = null
const recoveryMeta = new WeakMap<
  ChatMessage,
  { sessionId: string; clientRequestId: string; userMessage: ChatMessage | null }
>()
let sessionRequestKey: string | null = null
let correctionGeneration = 0
let correctionAttemptSignature: string | null = null

function correctionReceipt(messageId: string): string | null {
  return profileActivity.receiptFor(messageId)
}

const routeSessionId = computed(() => {
  const value = route.params.sessionId
  return typeof value === 'string' && value ? value : null
})
const draft = computed({
  get: () => auth.getChatDraft(routeSessionId.value ?? ''),
  set: (value: string) => auth.setChatDraft(routeSessionId.value ?? '', value),
})

type LoadedSession = ChatSession & { firstPage?: number }
const loadingEarlier = ref(false)
const firstPage = ref(1)
const historySize = 20

async function historyPage(id: string, page: number) {
  const path = `/chat/sessions/${encodeURIComponent(id)}/messages?page=${page}&pageSize=${historySize}`
  const payload = await apiGet<{ messages?: ChatMessage[]; total?: number; title?: string; topicId?: string; isPinned?: boolean }>(path)
  const items = Array.isArray(payload?.messages) ? payload.messages : extractItems<ChatMessage>(payload)
  const total = typeof payload?.total === 'number' ? payload.total : items.length
  return { items, total, title: payload?.title, topicId: payload?.topicId, isPinned: payload?.isPinned }
}

async function showEarlier() {
  const current = session.value
  if (!current || loadingEarlier.value || firstPage.value <= 1) return
  loadingEarlier.value = true
  try {
    const { items } = await historyPage(current.id, firstPage.value - 1)
    if (session.value !== current) return
    const scroller = messagesEl.value
    const height = scroller?.scrollHeight ?? 0
    const top = scroller?.scrollTop ?? 0
    current.messages.unshift(...items)
    firstPage.value--
    await nextTick()
    if (scroller) scroller.scrollTop = top + scroller.scrollHeight - height
  } catch (error) {
    if (session.value === current) notifyApiError(error, '加载更早的消息')
  } finally {
    loadingEarlier.value = false
  }
}

async function loadSession(): Promise<LoadedSession | null> {
  const requestedId = routeSessionId.value
  if (!requestedId) return null
  if (auth.isPreview) {
    const found = previewSessions.value.find((item) => item.id === requestedId)
    if (!found)
      throw new ApiError(404, 'SESSION_NOT_FOUND', '未找到该预览会话，可能已在本地被删除。')
    return found
  }
  // 服务端按时间升序分页。先取总数，长会话直接定位到最新页。
  const first = await historyPage(requestedId, 1)
  const lastPage = Math.max(1, Math.ceil(first.total / historySize))
  const latest = lastPage === 1 ? first : await historyPage(requestedId, lastPage)
  return {
    id: requestedId,
    title: latest.title || first.title || '',
    isPinned: Boolean(first.isPinned),
    topicId: first.topicId,
    firstPage: lastPage,
    createdAt: '',
    updatedAt: '',
    preview: '',
    messages: latest.items,
  }
}

const { state, data, reload } = useApiData<LoadedSession | null>(loadSession)
const sessionTitle = computed(() =>
  session.value?.title || recents.recentSessions.find(item => item.id === session.value?.id)?.title || '历史会话',
)
const sessionTopic = computed(() => topics.value.find(item => item.id === session.value?.topicId)?.name)

function handleRelogin(): void {
  globalThis.dispatchEvent(new CustomEvent('campusqa:unauthorized'))
}

watch(data, (value) => {
  if (!routeSessionId.value || value?.id !== routeSessionId.value) return
  session.value = value
  firstPage.value = value.firstPage ?? 1
  scrollToBottom('auto')
})

watch(
  [() => auth.user?.id, () => auth.isPreview],
  () => {
    void profileActivity.ensureCorrections().catch(() => undefined)
  },
  { immediate: true },
)

watch(routeSessionId, (id) => {
  // 会话创建后 URL 才同步过来：内存中已是该会话且可能正在流式生成，不能中断或重载。
  if (id && session.value?.id === id) return
  streamSequence += 1
  streamController?.abort()
  streamController = null
  resetRecoveryScope()
  generating.value = false
  currentRequestId.value = null
  sessionRequestKey = null
  focusedMessageId.value = null
  selectedCitation.value = null
  asideOpen.value = false
  resetCorrectionState()
  resetDraftInteraction()
  session.value = null
  firstPage.value = 1
  if (!id) return
  if (auth.isPreview) {
    const found = previewSessions.value.find((item) => item.id === id) ?? null
    session.value = found
  }
  void reload()
})

const activeAssistant = computed<ChatMessage | null>(() => {
  const messages = session.value?.messages ?? []
  const focused = messages.find(
    (message) => message.id === focusedMessageId.value && message.role === 'assistant',
  )
  if (focused) return focused
  return [...messages].reverse().find((message) => message.role === 'assistant') ?? null
})

const activeCitations = computed(() => activeAssistant.value?.citations ?? [])
const activeStageLabel = computed(() => {
  const stages = activeAssistant.value?.stages ?? []
  const active = stages.find((stage) => stage.state === 'active')
  return active ? (STAGE_LABELS[active.key] ?? '') : ''
})
/** 头部过程入口的一句话摘要：生成中显示当前阶段，完成后收敛为引用条数。 */
const insightLabel = computed(() => {
  if (generating.value && activeStageLabel.value) return `正在${activeStageLabel.value}…`
  const count = activeCitations.value.length
  return count > 0 ? `过程与证据 · ${count} 条引用` : '过程与证据'
})
const activeStages = computed<StageStep[]>(
  () =>
    activeAssistant.value?.stages?.map((stage) => ({ ...stage })) ??
    ALL_STAGES.map((key) => ({ key, state: 'pending' as const })),
)
const welcomeVisible = computed(() => !session.value || session.value.messages.length === 0)
const latestRecentSession = computed(() => {
  const items = auth.isPreview ? recents.recentSessions : recents.realRecents
  return (
    [...items].sort((left, right) => right.updatedAt.localeCompare(left.updatedAt)).at(0) ?? null
  )
})
const continueLastSession = computed(() =>
  welcomeVisible.value && latestRecentSession.value ? latestRecentSession.value : null,
)
const starterQuestions = computed<HotQuestion[]>(() => {
  const source = recommendedVisible.value.length ? recommendedVisible.value : hotVisible.value
  return source.slice(0, 3)
})
const draftLength = computed(() => draft.value.length)
const nearingDraftLimit = computed(() => draftLength.value > 420 && draftLength.value <= 500)
const canSend = computed(
  () => draft.value.trim().length > 0 && !generating.value && draftLength.value <= 500,
)
watch([draft, composerExpanded], () => void nextTick(resizeComposer))
const correctionCodePointLength = computed(() => Array.from(correctionText.value.trim()).length)
const canSubmitCorrection = computed(
  () =>
    correctionCodePointLength.value >= 1 &&
    correctionCodePointLength.value <= 500 &&
    !correctionBusy.value,
)

function formatNow(): string {
  return campusTime(new Date().toISOString())
}

interface ActiveTurnContext {
  sessionId: string
  clientRequestId: string
  assistant: ChatMessage
  userMessage: ChatMessage | null
  localSequence: number
  userCancelled: boolean
}

function resetRecoveryScope(): void {
  recoveryController?.abort()
  recoveryController = null
  cancelling.value = false
  recoveryPendingIds.value = []
  activeTurnContext = null
}

function beginRecoveryScope(): AbortSignal {
  recoveryController?.abort()
  recoveryController = new AbortController()
  return recoveryController.signal
}

function makeTurnFetcher(sessionId: string) {
  return (clientRequestId: string, signal?: AbortSignal) =>
    apiGet<unknown>(
      `/chat/sessions/${encodeURIComponent(sessionId)}/messages?clientRequestId=${encodeURIComponent(clientRequestId)}`,
      { signal },
    )
}

function isCurrentTurnScope(ctx: { localSequence: number; sessionId: string }): boolean {
  return ctx.localSequence === streamSequence && session.value?.id === ctx.sessionId
}

function markRecoveryPending(message: ChatMessage, pending: boolean): void {
  if (pending && !recoveryPendingIds.value.includes(message.id)) {
    recoveryPendingIds.value = [...recoveryPendingIds.value, message.id]
  } else if (!pending && recoveryPendingIds.value.includes(message.id)) {
    recoveryPendingIds.value = recoveryPendingIds.value.filter((id) => id !== message.id)
  }
}

function applyRecoveredToContext(ctx: ActiveTurnContext, pair: TurnPair): void {
  let targetAssistant = ctx.assistant
  const targetUser = ctx.userMessage
  const current = session.value
  if (current?.id === ctx.sessionId && pair.title) current.title = pair.title
  if (current && current.id === ctx.sessionId && !current.messages.includes(targetAssistant)) {
    const found =
      current.messages.find((m) => m.role === 'assistant' && m.id === targetAssistant.id) ??
      [...current.messages].reverse().find((m) => m.role === 'assistant')
    if (found) targetAssistant = found
  }
  applyTurnPairToLocal({ user: targetUser, assistant: targetAssistant }, pair)
  recoveryMeta.set(targetAssistant, {
    sessionId: ctx.sessionId,
    clientRequestId: ctx.clientRequestId,
    userMessage: targetUser,
  })
  ctx.assistant = targetAssistant
  if (ctx.assistant.id) {
    markRecoveryPending(targetAssistant, recoveryPendingIds.value.includes(ctx.assistant.id))
  }
}

async function recoverInterruptedTurn(
  ctx: ActiveTurnContext,
  signal: AbortSignal,
  intervalMs: number = DEFAULT_POLL_INTERVAL_MS,
  maxAttempts: number = DISCONNECT_POLL_MAX_ATTEMPTS,
): Promise<void> {
  const poll = await pollTurnMessages(ctx.clientRequestId, {
    fetchMessages: makeTurnFetcher(ctx.sessionId),
    signal,
    intervalMs,
    maxAttempts,
  })
  if (!isCurrentTurnScope(ctx)) return
  if (poll.pair.assistant) {
    applyRecoveredToContext(ctx, poll.pair)
    markRecoveryPending(ctx.assistant, !poll.settled)
    if (!poll.settled) {
      ElMessage.info('连接已中断，本轮正在后台确认状态，不会自动重新生成。')
    }
    return
  }
  // 历史确认查无此轮：仅本地提示允许手动重试（重试由 sendQuestion 生成新 clientRequestId）。
  ctx.assistant.status = 'error'
  ctx.assistant.errorCode = 'NOT_ACCEPTED'
  ctx.assistant.outcome = null
  ctx.assistant.citations = []
  ctx.assistant.content =
    '未能确认问题是否发送成功，请稍后重试。'
  settleLocalStages(ctx.assistant)
  markRecoveryPending(ctx.assistant, false)
}

async function refreshTurnStatus(message: ChatMessage): Promise<void> {
  const meta = recoveryMeta.get(message)
  if (!meta) return
  try {
    const signal = beginRecoveryScope()
    const poll = await pollTurnMessages(meta.clientRequestId, {
      fetchMessages: makeTurnFetcher(meta.sessionId),
      signal,
    })
    if (signal.aborted || session.value?.id !== meta.sessionId) return
    if (poll.pair.title) session.value.title = poll.pair.title
    applyTurnPairToLocal({ user: meta.userMessage, assistant: message }, poll.pair)
    if (poll.settled) {
      markRecoveryPending(message, false)
    } else {
      ElMessage.info('本轮仍在后台收尾，请稍后再试。')
    }
  } catch (error) {
    if (!isAbortError(error)) notifyApiError(error, '刷新本轮状态')
  }
}

function newRequestId(): string {
  return createUuid()
}

function followStream(): void {
  const el = messagesEl.value
  if (el && el.scrollHeight - el.clientHeight - el.scrollTop <= 64) scrollToBottom('auto')
}

function scrollToBottom(behavior: ScrollBehavior = 'smooth'): void {
  void nextTick(() => {
    if (messagesEl.value)
      messagesEl.value.scrollTo?.({ top: messagesEl.value.scrollHeight, behavior })
  })
}

const evidencePanel = ref<HTMLElement | null>(null)
const highlightedRank = ref<number | null>(null)
let evidenceTrigger: HTMLElement | null = null

function followReference(event: MouseEvent, message: ChatMessage): void {
  if (!(event.target instanceof HTMLElement)) return
  const rank = event.target.dataset.citeRank
  if (!rank || !/^[1-9]\d*$/.test(rank)) return
  const citation = message.citations?.find((item) => String(item.rank) === rank)
  if (citation) void openAsideFor(message.id, event.target, citation.rank)
}

async function openAsideFor(messageId: string, trigger?: EventTarget | null, rank?: number): Promise<void> {
  evidenceTrigger = trigger instanceof HTMLElement ? trigger : null
  highlightedRank.value = rank ?? null
  focusedMessageId.value = messageId
  asideOpen.value = true
  await nextTick()
  const target = evidencePanel.value?.querySelector<HTMLElement>(
    rank == null ? '.aside-drawer-head button' : '.aside-citation.is-highlighted',
  )
  target?.focus({ preventScroll: true })
  target?.scrollIntoView?.({ block: 'nearest' })
}

function closeAside(): void {
  asideOpen.value = false
  if (evidenceTrigger?.isConnected) evidenceTrigger.focus({ preventScroll: true })
  evidenceTrigger = null
  highlightedRank.value = null
}

function toggleActionsMenu(messageId: string): void {
  actionsMenuFor.value = actionsMenuFor.value === messageId ? null : messageId
}

function closeActionsMenu(): void {
  actionsMenuFor.value = null
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape' && topicsOpen.value) {
    topicsOpen.value = false
    inputEl.value?.focus()
    return
  }
  if (event.key === 'Escape' && asideOpen.value) closeAside()
  else if (event.key === 'Escape' && actionsMenuFor.value) closeActionsMenu()
}

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException('Aborted', 'AbortError'))
      return
    }
    const timer = window.setTimeout(() => resolve(), ms)
    signal.addEventListener(
      'abort',
      () => {
        window.clearTimeout(timer)
        reject(new DOMException('Aborted', 'AbortError'))
      },
      { once: true },
    )
  })
}

function scriptedAnswer(question: string): {
  content: string
  outcome: Outcome
  citations: Citation[]
  stages: StageStep[]
} {
  const rules: Array<{ keywords: string[]; sessionId: string }> = [
    { keywords: ['奖学金', '励志'], sessionId: 'preview-scholarship' },
    { keywords: ['缓考', '考试'], sessionId: 'preview-exam' },
    { keywords: ['研讨间', '图书馆'], sessionId: 'preview-library' },
    { keywords: ['校外', '来访'], sessionId: 'preview-refused' },
  ]
  const rule = rules.find((item) => item.keywords.some((keyword) => question.includes(keyword)))
  const source = rule ? PREVIEW_SESSIONS.find((item) => item.id === rule.sessionId) : undefined
  const answer = source?.messages.find((message) => message.role === 'assistant')
  if (answer?.content && answer.outcome && answer.citations) {
    return {
      content: answer.content,
      outcome: answer.outcome,
      citations: answer.citations.map((citation) => ({ ...citation })),
      stages: (answer.stages ?? []).map((stage) => ({ ...stage, state: 'pending' as const })),
    }
  }
  return {
    content: `当前为**示例预览**，无法回答“${question.slice(0, 80)}”。请登录后再提问，以便查阅回答和原文依据。`,
    outcome: 'unsupported',
    citations: [],
    stages: [
      { key: 'rewrite', state: 'pending' },
      { key: 'retrieve', state: 'pending', note: '预览模式未连接真实检索' },
      { key: 'rerank', state: 'pending' },
      { key: 'generate', state: 'pending' },
      { key: 'verify', state: 'pending', note: '未引用真实文档' },
    ],
  }
}

function detectTopicId(text: string): string | undefined {
  const pairs: Array<[string[], string]> = [
    [['奖学金', '助学金', '评优'], 'scholarship'],
    [['缓考', '考试', '选课', '成绩'], 'academic'],
    [['转专业', '学籍', '休学'], 'student'],
    [['校园卡', '宿舍', '图书馆', '网络'], 'campus'],
    [['毕业', '离校', '就业'], 'career'],
    [['学费', '住宿费', '缴费', '票据'], 'finance'],
  ]
  return pairs.find(([keywords]) => keywords.some((keyword) => text.includes(keyword)))?.[1]
}

function buildMessage(
  id: string,
  role: ChatMessage['role'],
  content: string,
  createdAt: string,
  extra: Partial<ChatMessage> = {},
): ChatMessage {
  return { id, role, content, createdAt, status: 'done', ...extra }
}

async function createPreviewSession(question: string): Promise<ChatSession> {
  const now = formatNow()
  const created: ChatSession = {
    id: `preview-local-${Date.now()}`,
    title: question.slice(0, 24),
    isPinned: false,
    topicId: detectTopicId(question),
    createdAt: now,
    updatedAt: now,
    preview: question,
    messages: [],
  }
  return created
}

async function runPreviewTurn(
  target: ChatSession,
  assistant: ChatMessage,
  answer: ReturnType<typeof scriptedAnswer>,
  signal: AbortSignal,
): Promise<void> {
  assistant.stages = answer.stages.length
    ? answer.stages
    : ALL_STAGES.map((key) => ({ key, state: 'pending' as const }))
  const stages = assistant.stages
  const stageFlow = (async () => {
    for (let index = 0; index < stages.length; index += 1) {
      const stage = stages[index]
      if (!stage) continue
      if (answer.citations.length === 0 && stage.key === 'rerank') {
        stage.state = 'skipped'
        continue
      }
      stage.state = 'active'
      await pause(230, signal)
      stage.state = 'done'
    }
  })()
  const typingFlow = (async () => {
    let written = 0
    while (written < answer.content.length) {
      await pause(14, signal)
      written = Math.min(answer.content.length, written + 4)
      assistant.content = answer.content.slice(0, written)
      followStream()
    }
    await pause(180, signal)
  })()
  await Promise.all([stageFlow, typingFlow])
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError')
  assistant.status = 'done'
  assistant.outcome = answer.outcome
  assistant.citations = answer.citations
  for (const stage of stages) {
    if (stage.state === 'pending') stage.state = 'skipped'
  }
  focusedMessageId.value = assistant.id
  target.preview =
    [...target.messages]
      .reverse()
      .find((message) => message.role === 'assistant')
      ?.content.slice(0, 120) ?? target.preview
  target.updatedAt = formatNow()
}

async function createRealSession(question: string, signal: AbortSignal): Promise<ChatSession> {
  sessionRequestKey ??= newRequestId()
  const payload = await apiPost<unknown>(
    '/chat/sessions',
    {},
    {
      headers: { 'Idempotency-Key': sessionRequestKey },
      signal,
    },
  )
  signal.throwIfAborted()
  const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
  const nested =
    record.session && typeof record.session === 'object'
      ? (record.session as Record<string, unknown>)
      : {}
  const id = record.id ?? record.sessionId ?? nested.id
  if (typeof id !== 'string' || !id) {
    throw new ApiError(
      502,
      'INVALID_RESPONSE',
      '无法打开新会话，请重试。',
    )
  }
  const now = formatNow()
  const created: ChatSession = {
    id,
    title: typeof record.title === 'string' ? record.title : '新会话',
    isPinned: false,
    topicId: typeof record.topicId === 'string' ? record.topicId : null,
    createdAt: now,
    updatedAt: now,
    preview: question,
    messages: [],
  }
  return created
}

async function sendQuestion(rawQuestion: string, existingUserMessage = false, clarifiesMessageId?: string): Promise<void> {
  const question = rawQuestion.trim()
  if (!question || generating.value) return
  if (question.length > 500) {
    ElMessage.warning('问题不能超过 500 个字符')
    return
  }
  const draftKey = routeSessionId.value ?? ''
  const draftOwner = auth.user?.id
  const draftToken = auth.token
  const clearSentDraft = () => {
    if (
      !existingUserMessage && !clarifiesMessageId &&
      auth.user?.id === draftOwner &&
      auth.getChatDraft(draftKey) === rawQuestion
    ) {
      auth.setChatDraft(draftKey, '')
      resetDraftInteraction()
    }
  }
  const controller = new AbortController()
  streamController = controller
  const localSequence = ++streamSequence
  generating.value = true
  let target = session.value
  try {
    if (!target) {
      target = auth.isPreview
        ? await createPreviewSession(question)
        : await createRealSession(question, controller.signal)
      // URL 即状态：首条消息创建会话后立即同步路由，刷新/后退/新对话才有确定语义。
      if (
        localSequence !== streamSequence ||
        controller.signal.aborted ||
        auth.user?.id !== draftOwner ||
        auth.token !== draftToken
      ) return
      sessionRequestKey = null
      if (auth.isPreview) previewSessions.value.unshift(target)
      // 后续增量写入响应式对象，路由回调才能识别正在生成的同一会话。
      session.value = target
      target = session.value
      void router.replace({ name: 'chat', params: { sessionId: target.id } })
    }
    if (!existingUserMessage) {
      target.messages.push(buildMessage(`user-${Date.now()}`, 'user', question, formatNow()))
    }
    const now = formatNow()
    const assistantId = `assistant-${Date.now()}`
    // 使用响应式消息对象，流式文本、阶段与引用变化才能实时驱动界面。
    const assistant = reactive<ChatMessage>(
      buildMessage(assistantId, 'assistant', '', now, {
        status: 'streaming',
        stages: ALL_STAGES.map((key) => ({ key, state: 'pending' })),
      }),
    )
    target.messages.push(assistant)
    target.preview = question
    target.updatedAt = now
    focusedMessageId.value = assistantId
    scrollToBottom('auto')

    if (auth.isPreview) {
      clearSentDraft()
      const answer = scriptedAnswer(question)
      try {
        await runPreviewTurn(target, assistant, answer, controller.signal)
      } catch (error) {
        if (isAbortError(error) || controller.signal.aborted) {
          assistant.status = 'cancelled'
        } else {
          throw error
        }
      } finally {
        if (localSequence === streamSequence) {
          generating.value = false
          streamController = null
        }
      }
      followStream()
      return
    }

    const requestId = newRequestId()
    currentRequestId.value = requestId
    const localUserMessage =
      target.messages
        .slice(0, target.messages.indexOf(assistant))
        .reverse()
        .find((item) => item.role === 'user') ?? null
    const ctx: ActiveTurnContext = {
      sessionId: target.id,
      clientRequestId: requestId,
      assistant,
      userMessage: localUserMessage,
      localSequence,
      userCancelled: false,
    }
    activeTurnContext = ctx
    recoveryMeta.set(assistant, {
      sessionId: target.id,
      clientRequestId: requestId,
      userMessage: localUserMessage,
    })
    markRecoveryPending(assistant, false)
    let terminal = false
    try {
      await streamSse({
        path: `/chat/sessions/${target.id}/messages`,
        // 选中显式主题（合法十进制 ID）时传入 topicId 走主题硬过滤；未选交由服务端推断。
        body: {
          content: question,
          clientRequestId: requestId,
          ...(clarifiesMessageId ? { clarifiesMessageId } : {}),
          ...(!clarifiesMessageId && selectedTopicId.value && /^[1-9]\d*$/.test(selectedTopicId.value)
            ? { topicId: selectedTopicId.value }
            : {}),
        },
        signal: controller.signal,
        onOpen: clearSentDraft,
        onEvent: (event) => {
          if (localSequence !== streamSequence || controller.signal.aborted) return
          let payload: Record<string, unknown> = {}
          try {
            const parsed: unknown = JSON.parse(event.data)
            if (parsed && typeof parsed === 'object') payload = parsed as Record<string, unknown>
          } catch {
            // 此处忽略格式错误的事件帧；缺失终止状态的情况在下方处理。
          }
          if (event.event === 'stage' && typeof payload.stage === 'string') {
            const activeKey = payload.stage as StageKey
            assistant.stages?.forEach((stage) => {
              if (stage.state === 'active' && stage.key !== activeKey) stage.state = 'done'
              if (stage.key === activeKey) stage.state = 'active'
            })
          } else if (event.event === 'citation') {
            const citation = payload as unknown as Citation
            if (!assistant.citations) assistant.citations = []
            if (
              citation &&
              typeof citation.citationId === 'string' &&
              !assistant.citations.some((item) => item.citationId === citation.citationId)
            ) {
              assistant.citations.push(citation)
            }
          } else if (event.event === 'token' && typeof payload.delta === 'string') {
            assistant.content += payload.delta
            followStream()
          } else if (event.event === 'done') {
            terminal = true
            assistant.status = 'done'
            assistant.conversational = payload.conversational === true
            if (Array.isArray(payload.choices)) {
              assistant.choices = payload.choices.filter((item): item is string => typeof item === 'string' && !!item.trim())
            }
            if (session.value && typeof payload.sessionTitle === 'string' && payload.sessionTitle) {
              session.value.title = payload.sessionTitle
            }
            assistant.outcome = (payload.outcome as Outcome | undefined) ?? 'answered'
            // #140 Top 1：后端仅在 finish_reason=length 时下发截断增量字段，必须真正写进响应式消息状态。
            assistant.truncated = payload.truncated === true
            assistant.finishReason =
              typeof payload.finishReason === 'string' ? payload.finishReason : null
            if (typeof payload.messageId === 'string') assistant.id = payload.messageId
            assistant.stages?.forEach((stage) => {
              if (stage.state === 'active') stage.state = 'done'
              if (stage.state === 'pending') stage.state = 'skipped'
            })
            if (focusedMessageId.value === assistantId) {
              focusedMessageId.value = assistant.id
              if (assistant.conversational) asideOpen.value = false
            }
            followStream()
          } else if (event.event === 'error') {
            terminal = true
            assistant.status = 'error'
            assistant.errorCode = typeof payload.code === 'string' ? payload.code : 'STREAM_ERROR'
            assistant.requestId = typeof payload.requestId === 'string' ? payload.requestId : null
            assistant.content =
              typeof payload.message === 'string'
                ? `生成未完成：${payload.message}`
                : '生成未完成，请稍后重试。'
          }
        },
      })
      if (!terminal && !ctx.userCancelled && !controller.signal.aborted) {
        // 提前 EOF 无终态：按 clientRequestId 轮询服务端终态，绝不自动重发模型 POST。
        await recoverInterruptedTurn(ctx, beginRecoveryScope())
      } else if (terminal) {
        markRecoveryPending(assistant, false)
      }
    } catch (error) {
      // 传输层也可能抛出 AbortError。只有主动停止才走取消流程，其他断流按请求号查询。
      if (terminal || ctx.userCancelled || controller.signal.aborted || !isCurrentTurnScope(ctx)) return
      if (isDuplicateRequestError(error)) {
        try {
          await recoverInterruptedTurn(
            ctx,
            beginRecoveryScope(),
            DUPLICATE_POLL_INTERVAL_MS,
            DUPLICATE_POLL_MAX_ATTEMPTS,
          )
        } catch (recoveryError) {
          if (isCurrentTurnScope(ctx)) markRecoveryPending(assistant, true)
          if (!isAbortError(recoveryError)) notifyApiError(recoveryError, '恢复提问状态')
        }
      } else if (error instanceof ApiError && error.status > 0) {
        // 开流前明确 HTTP 错误（参数/归属/忙碌/模型预检失败），服务端未登记新轮。
        assistant.status = 'error'
        assistant.errorCode = error.code
        assistant.requestId = error.requestId
        assistant.content = '本次提问未能完成。你的问题已保留，请根据下方提示重试或稍后再试。'
        settleLocalStages(assistant)
        markRecoveryPending(assistant, false)
        notifyApiError(error, '发送提问')
      } else {
        // 原生传输/读取流异常：先查历史轮询收敛，防止服务端已完成却误报失败。
        try {
          await recoverInterruptedTurn(ctx, beginRecoveryScope())
        } catch (recoveryError) {
          if (isCurrentTurnScope(ctx)) markRecoveryPending(assistant, true)
          if (!isAbortError(recoveryError)) notifyApiError(recoveryError, '恢复提问状态')
        }
      }
    } finally {
      if (localSequence === streamSequence) {
        void recents.refreshRecentSessions()
        generating.value = false
        streamController = null
        currentRequestId.value = null
      }
    }
    if (localSequence === streamSequence) followStream()
  } catch (error) {
    if (localSequence === streamSequence) {
      generating.value = false
      streamController = null
    }
    if (!isAbortError(error)) notifyApiError(error, '创建会话')
  }
}

function clearDraftUndo(): void {
  if (draftUndoTimer) {
    clearTimeout(draftUndoTimer)
    draftUndoTimer = null
  }
  undoDraftSnapshot.value = null
}

function resetDraftInteraction(): void {
  pendingQuickQuestion.value = null
  pendingQuickDraft.value = ''
  clearDraftUndo()
}

function resizeComposer(): void {
  const element = inputEl.value
  if (!element) return
  element.style.height = 'auto'
  const computed = globalThis.getComputedStyle(element)
  const parsedLineHeight = Number.parseFloat(computed.lineHeight)
  const parsedFontSize = Number.parseFloat(computed.fontSize)
  const lineHeight =
    Number.isFinite(parsedLineHeight) && parsedLineHeight > 0
      ? parsedLineHeight
      : Number.isFinite(parsedFontSize) && parsedFontSize > 0
        ? parsedFontSize * 1.65
        : 23
  const minLines = composerExpanded.value ? 10 : 2
  const maxLines = composerExpanded.value ? 10 : 6
  const minHeight = lineHeight * minLines
  const maxHeight = Math.max(minHeight, lineHeight * maxLines)
  const targetHeight = Math.min(Math.max(element.scrollHeight, minHeight), maxHeight)
  element.style.height = `${targetHeight}px`
}

function onComposerInput(): void {
  if (pendingQuickQuestion.value && draft.value !== pendingQuickDraft.value) {
    pendingQuickQuestion.value = null
    pendingQuickDraft.value = ''
  }
  if (undoDraftSnapshot.value !== null) clearDraftUndo()
  void nextTick(resizeComposer)
}

function toggleComposerExpanded(): void {
  composerExpanded.value = !composerExpanded.value
  void nextTick(resizeComposer)
}

function quickAsk(question: string): void {
  if (generating.value) return
  const currentDraft = draft.value
  if (!currentDraft.trim()) {
    resetDraftInteraction()
    draft.value = question
    void nextTick(() => {
      resizeComposer()
      inputEl.value?.focus()
    })
    return
  }
  const start = inputEl.value?.selectionStart ?? currentDraft.length
  const end = inputEl.value?.selectionEnd ?? start
  pendingQuickSelection = {
    start: Math.max(0, Math.min(start, currentDraft.length)),
    end: Math.max(0, Math.min(end, currentDraft.length)),
  }
  clearDraftUndo()
  pendingQuickDraft.value = currentDraft
  pendingQuickQuestion.value = question
  void nextTick(() => inputEl.value?.focus())
}

function fillDraft(text: string): void {
  quickAsk(text)
}

function cancelPendingQuickQuestion(): void {
  pendingQuickQuestion.value = null
  pendingQuickDraft.value = ''
  void nextTick(() => inputEl.value?.focus())
}

function applyPendingQuickQuestion(mode: 'insert' | 'replace'): void {
  const question = pendingQuickQuestion.value
  const snapshot = pendingQuickDraft.value
  if (!question || snapshot !== draft.value) {
    cancelPendingQuickQuestion()
    return
  }
  if (mode === 'insert') {
    const { start, end } = pendingQuickSelection
    draft.value = `${snapshot.slice(0, start)}${question}${snapshot.slice(end)}`
  } else {
    if (snapshot) {
      undoDraftSnapshot.value = snapshot
      if (draftUndoTimer) clearTimeout(draftUndoTimer)
      draftUndoTimer = setTimeout(clearDraftUndo, 30_000)
    }
    draft.value = question
  }
  pendingQuickQuestion.value = null
  pendingQuickDraft.value = ''
  void nextTick(() => {
    resizeComposer()
    inputEl.value?.focus()
    if (mode === 'insert') {
      const caret = pendingQuickSelection.start + question.length
      inputEl.value?.setSelectionRange(caret, caret)
    } else {
      inputEl.value?.setSelectionRange(draft.value.length, draft.value.length)
    }
  })
}

function undoDraftReplacement(): void {
  if (undoDraftSnapshot.value === null) return
  draft.value = undoDraftSnapshot.value
  clearDraftUndo()
  void nextTick(() => {
    resizeComposer()
    inputEl.value?.focus()
    inputEl.value?.setSelectionRange(draft.value.length, draft.value.length)
  })
}

function onComposerKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    if (canSend.value) void sendQuestion(draft.value)
  }
}

async function cancelGeneration(): Promise<void> {
  if (auth.isPreview) {
    streamController?.abort()
    ElMessage.info('已停止本地预览生成')
    return
  }
  if (cancelling.value) return
  const ctx = activeTurnContext
  const sessionId = session.value?.id
  const crid = currentRequestId.value
  if (!ctx || !sessionId || !crid) {
    streamController?.abort()
    return
  }
  cancelling.value = true
  ctx.userCancelled = true
  // 先中断本地流读取停止展示后续帧；随后由服务端权威快照收敛。
  streamController?.abort()
  try {
    const signal = beginRecoveryScope()
    const result = await cancelAndReconcileTurn({
      sessionId,
      clientRequestId: ctx.clientRequestId,
      fetchMessages: makeTurnFetcher(sessionId),
      signal,
    })
    if (!isCurrentTurnScope(ctx)) return
    if (result.poll.pair.assistant) {
      applyRecoveredToContext(ctx, result.poll.pair)
    } else {
      ctx.assistant.status = 'cancelled'
      ctx.assistant.outcome = null
      ctx.assistant.errorCode = null
      ctx.assistant.citations = []
      settleLocalStages(ctx.assistant)
    }
    markRecoveryPending(ctx.assistant, !result.poll.settled)
    if (!result.poll.settled) {
      ElMessage.warning('已发出停止请求，本轮仍在后台确认状态，不会自动重新生成。')
    }
    if (result.cancelError !== null && !result.poll.settled) {
      notifyApiError(result.cancelError, '停止生成')
    }
  } catch (error) {
    if (!isAbortError(error)) notifyApiError(error, '停止生成')
  } finally {
    cancelling.value = false
  }
}

async function retryAnswer(message: ChatMessage): Promise<void> {
  if (generating.value || !session.value) return
  // #140 Top 1：截断回答（status=done && truncated）也允许整轮重问，不能只放行 error/cancelled。
  const truncatedDone = message.status === 'done' && message.truncated === true
  if (message.status !== 'cancelled' && message.status !== 'error' && !truncatedDone) return
  const index = session.value.messages.findIndex((item) => item.id === message.id)
  if (index < 0) return
  const question = session.value.messages
    .slice(0, index)
    .reverse()
    .find((item) => item.role === 'user')?.content
  if (!question) return
  const isLatest = index === session.value.messages.length - 1
  if (isLatest) session.value.messages.splice(index, 1)
  await sendQuestion(question, isLatest)
}

async function copyMessage(message: ChatMessage): Promise<void> {
  try {
    if (!navigator.clipboard) throw new Error('clipboard unavailable')
    await navigator.clipboard.writeText(message.content)
    ElMessage.success('回答已复制')
  } catch {
    ElMessage.warning('当前浏览器不允许复制，请手动选择文本')
  }
}

async function toggleFeedback(message: ChatMessage, value: 'up' | 'down'): Promise<void> {
  if (message.status !== 'done' || message.role !== 'assistant') return
  const next = message.feedback === value ? null : value
  if (auth.isPreview) {
    message.feedback = next
    ElMessage.success(next ? '已记录本地预览反馈' : '已撤回反馈')
    return
  }
  try {
    await submitMessageFeedback(message.id, next, newRequestId())
    message.feedback = next
    ElMessage.success(next ? '感谢反馈' : '已撤回反馈')
  } catch (error) {
    notifyApiError(error, '提交评价')
  }
}

function resetCorrectionState(): void {
  correctionGeneration += 1
  correctionTarget.value = null
  correctionType.value = 'correction'
  correctionText.value = ''
  correctionError.value = ''
  correctionBusy.value = false
  correctionKey.value = ''
  correctionAttemptSignature = null
}

function openCorrection(message: ChatMessage): void {
  if (message.role !== 'assistant' || message.status !== 'done') return
  resetCorrectionState()
  correctionTarget.value = message
  correctionKey.value = createIdempotencyKey()
}

function closeCorrection(): void {
  if (correctionBusy.value) return
  resetCorrectionState()
}

async function submitCorrection(): Promise<void> {
  if (correctionBusy.value) return
  const message = correctionTarget.value
  if (!message) return
  const content = correctionText.value.trim()
  const length = Array.from(content).length
  if (length < 1 || length > 500) {
    correctionError.value = '说明长度需为 1～500 字（不计首尾空格，支持 emoji）'
    return
  }
  if (auth.isPreview) {
    ElMessage.success('已记录为本地预览反馈（不会写入服务端）')
    closeCorrection()
    return
  }

  const generation = correctionGeneration
  const kind = correctionType.value
  const signature = JSON.stringify([kind, content])
  // 失败重试且内容未变时沿用同一键（安全重放）；用户改了内容/类型则换新键，避免同键异体 409。
  if (!correctionKey.value || correctionAttemptSignature !== signature) {
    correctionKey.value = createIdempotencyKey()
  }
  correctionAttemptSignature = signature
  const key = correctionKey.value

  correctionBusy.value = true
  correctionError.value = ''
  try {
    await submitMessageCorrection(message.id, kind, content, key)
    profileActivity.markPending(message.id)
    ElMessage.success('已提交审核，可在个人中心「我的纠错」查看进度')
    if (generation === correctionGeneration) {
      correctionBusy.value = false
      closeCorrection()
    }
  } catch (error) {
    if (generation === correctionGeneration) {
      correctionError.value = formatApiErrorForToast(error, '提交纠错')
    }
  } finally {
    if (generation === correctionGeneration) {
      correctionBusy.value = false
    }
  }
}

function openCitation(citation: Citation): void {
  selectedCitation.value = citation
}

function closeCitation(): void {
  selectedCitation.value = null
}

function citationPageLabel(citation: Citation): string {
  if (citation.page && citation.pageEnd && citation.pageEnd !== citation.page)
    return `第 ${citation.page}–${citation.pageEnd} 页`
  if (citation.page) return `第 ${citation.page} 页`
  return citation.section || '查看原文'
}

function stageStateLabel(stage: StageStep): string {
  if (stage.state === 'active') return '进行中'
  if (stage.state === 'done') return '已完成'
  if (stage.state === 'skipped') return '已跳过'
  return '等待'
}

function messageTime(value: string): string {
  const formatted = campusTime(value)
  return formatted.slice(11, 16) || formatted
}

const TOPIC_EXAMPLES: Record<string, string> = {
  教务: '2024年三二分段专升本转段招生专业目录在哪里查看？',
  学工: '东莞理工学院学生社区入住申请表在哪里下载？',
  后勤: '东莞理工学院国有资产验收管理办法适用于哪些验收范围？',
  图书: '图书馆有哪些可借阅的图书资源？',
  就业: '毕业生就业协议书如何办理？',
  其他: '请介绍校园服务相关办事流程。',
}

function normalizeTopic(raw: Record<string, unknown>, index: number): Topic {
  const name = typeof raw.name === 'string' ? raw.name.trim() : ''
  const rawExamples = Array.isArray(raw.examples)
    ? raw.examples.filter((value): value is string => typeof value === 'string' && value.trim().length > 0)
    : []
  const examples = rawExamples.length
    ? rawExamples
    : [TOPIC_EXAMPLES[name] ?? `请介绍${name || '校园服务'}相关的办事流程。`]
  return {
    id: String(raw.id ?? `topic-${index + 1}`),
    name,
    description: typeof raw.description === 'string' ? raw.description : '',
    icon: typeof raw.icon === 'string' ? raw.icon : 'folder',
    examples,
  }
}

async function loadDiscovery(): Promise<void> {
  if (auth.isPreview) {
    topics.value = TOPICS
    hotQuestions.value = HOT_QUESTIONS.filter((item) => item.kind === 'hot')
    recommendedQuestions.value = HOT_QUESTIONS.filter((item) => item.kind === 'recommended')
    return
  }
  const [topicResult, hotResult, recommendedResult] = await Promise.allSettled([
    apiGet<unknown>('/kb/topics'),
    apiGet<unknown>('/questions/hot'),
    apiGet<unknown>('/questions/recommended'),
  ])
  if (topicResult.status === 'fulfilled')
    topics.value = extractItems<Record<string, unknown>>(topicResult.value).map(normalizeTopic)
  if (hotResult.status === 'fulfilled')
    hotQuestions.value = extractItems<HotQuestion>(hotResult.value)
  if (recommendedResult.status === 'fulfilled')
    recommendedQuestions.value = extractItems<HotQuestion>(recommendedResult.value)
}

function chooseTopic(topic: Topic): void {
  topicsOpen.value = false
  void toggleTopic(topic)
  inputEl.value?.focus()
}

async function toggleTopic(topic: Topic): Promise<void> {
  const nextId = selectedTopicId.value === topic.id ? null : topic.id
  selectedTopicId.value = nextId
  const seq = ++recommendedSeq
  if (!nextId) {
    if (auth.isPreview) {
      recommendedQuestions.value = HOT_QUESTIONS.filter((item) => item.kind === 'recommended')
    } else {
      try {
        const res = await apiGet<unknown>('/questions/recommended')
        if (seq === recommendedSeq) recommendedQuestions.value = extractItems<HotQuestion>(res)
      } catch {
        // 恢复默认推荐失败时保留现有推荐列表，不打断输入。
      }
    }
    return
  }

  if (auth.isPreview) {
    recommendedQuestions.value = HOT_QUESTIONS.filter((item) => item.kind === 'recommended')
    return
  }
  try {
    const res = await apiGet<unknown>(
      `/questions/recommended?topicId=${encodeURIComponent(nextId)}`,
    )
    if (seq === recommendedSeq && selectedTopicId.value === nextId) {
      recommendedQuestions.value = extractItems<HotQuestion>(res)
    }
  } catch {
    // 拉取该主题推荐失败时保留现有推荐，不打断咨询；发问仍会带上选中的 topicId。
  }
}

watch(welcomeVisible, (visible) => {
  if (!visible) {
    topicsOpen.value = false
    selectedTopicId.value = null
    recommendedSeq += 1
  }
})

onMounted(() => {
  void loadDiscovery()
  void recents.refreshRecentSessions()
  globalThis.addEventListener('keydown', handleKeydown)
  if (routeSessionId.value && auth.isPreview) {
    session.value = previewSessions.value.find((item) => item.id === routeSessionId.value) ?? null
  }
  const initial = typeof route.query.q === 'string' ? route.query.q : ''
  if (initial && !draft.value) {
    draft.value = initial
    void nextTick(() => {
      resizeComposer()
      inputEl.value?.focus()
    })
  }
})

onBeforeUnmount(() => {
  if (draftUndoTimer) clearTimeout(draftUndoTimer)
  streamSequence += 1
  streamController?.abort()
  resetRecoveryScope()
  globalThis.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <div class="chat-page">
    <div v-if="routeSessionId && state.loading" class="chat-state panel">
      <LoadingState label="正在载入会话…" :rows="4" />
    </div>
    <div v-else-if="routeSessionId && state.notImplemented" role="status">
      暂时无法读取这次咨询，请稍后重试。
      <button type="button" class="btn btn-soft btn-sm" @click="reload()">重试</button>
    </div>
    <ErrorNotice
      v-else-if="routeSessionId && state.error"
      :error="state.rawError ?? state.error"
      action="加载会话"
      @retry="reload"
      @relogin="handleRelogin"
    />
    <div v-else-if="routeSessionId && !session" class="empty-block panel">
      <span class="empty-block__icon"><AppIcon name="chat" :size="24" /></span>
      <h3>找不到这段会话</h3>
      <p>它可能已被删除，或你打开的链接不属于当前账号。</p>
      <RouterLink to="/history" class="btn btn-soft btn-sm">返回历史会话</RouterLink>
    </div>

    <div v-else class="chat-workspace">
      <section class="chat-card panel" :class="{ 'is-welcome': welcomeVisible }" aria-label="问答区域">
        <div v-if="!welcomeVisible && session" class="conversation-head">
          <div>
            <h1 :title="sessionTitle">{{ sessionTitle }}</h1>
          </div>
          <div class="conversation-head__meta">
            <StatusChip v-if="sessionTopic" :label="sessionTopic" tone="neutral" />
            <button
              v-if="activeAssistant && !activeAssistant.conversational"
              type="button"
              class="btn btn-ghost btn-sm chat-insight-toggle"
              @click="asideOpen = true"
            >
              <AppIcon name="layers" :size="15" />
              {{ insightLabel }}
            </button>
            <RouterLink to="/history" class="btn btn-ghost btn-sm">
              <AppIcon name="clock" :size="15" />
              全部历史
            </RouterLink>
          </div>
        </div>

        <div v-if="welcomeVisible" class="welcome">
          <div class="campus-scene" aria-hidden="true">
            <div class="flight">
              <span class="trail"></span>
              <img src="@/assets/plane.webp" alt="" width="900" height="600" />
            </div>
          </div>
          <h1>
            <span
              v-for="(letter, index) in '今天想问点什么？'"
              :key="index"
              :style="{ '--index': index }"
            >{{ letter }}</span>
          </h1>
        </div>
        <div v-else ref="messagesEl" class="conversation-scroll">
          <div class="message-list" aria-live="polite">
            <button v-if="firstPage > 1" type="button" class="btn btn-ghost btn-sm"
              :disabled="loadingEarlier || generating" @click="showEarlier">
              {{ loadingEarlier ? '正在加载…' : '查看更早的消息' }}
            </button>
            <article
              v-for="message in session?.messages"
              :key="message.id"
              class="message-row"
              :class="[
                `message-row--${message.role}`,
                { 'is-focused': focusedMessageId === message.id },
              ]"
            >
              <template v-if="message.role === 'user'">
                <div class="user-bubble">
                  <span class="sr-only">你的问题：</span>
                  {{ message.content }}
                  <time class="user-time">{{ messageTime(message.createdAt) }}</time>
                </div>
              </template>
              <template v-else>
                <span v-if="message.conversational" class="assistant-mark" aria-hidden="true">
                  <BrandMark :compact="true" />
                </span>
                <button
                  v-else
                  type="button"
                  class="assistant-mark"
                  aria-label="定位到这一轮回答"
                  title="查看本轮依据"
                  @click="openAsideFor(message.id, $event.currentTarget)"
                >
                  <BrandMark :compact="true" />
                </button>
                <div class="assistant-body">
                  <div class="assistant-meta">
                    <strong>CampusQA 助手</strong>
                    <StatusChip
                      v-if="message.status === 'streaming'"
                      label="正在生成"
                      tone="info"
                      dot
                    />
                    <StatusChip
                      v-else-if="message.status === 'cancelled'"
                      :label="message.interrupted ? '连接中断' : '已停止生成'"
                      tone="warn"
                    />
                    <StatusChip
                      v-else-if="message.status === 'error'"
                      label="本次未完成"
                      tone="danger"
                    />
                    <StatusChip
                      v-else-if="message.outcome && message.outcome !== 'clarify'"
                      :label="OUTCOME_LABELS[message.outcome] ?? message.outcome"
                      :tone="OUTCOME_TONES[message.outcome] ?? 'neutral'"
                    />
                    <time v-if="message.createdAt">{{ messageTime(message.createdAt) }}</time>
                  </div>

                  <div v-if="message.status === 'streaming' && !message.content" class="thinking">
                    <span></span><span></span><span></span>
                    <em>正在准备回答…</em>
                  </div>
                  <template v-else-if="message.status === 'error' || message.status === 'cancelled'">
                    <p class="answer-error-note" role="alert">
                      <AppIcon name="alert-circle" :size="15" />
                      {{ message.interrupted ? '连接中断，回答未完成。请在网络恢复后重试。' : '本次回答没有完成，未完成内容不作为正式答案。' }}
                      <button
                        type="button"
                        class="text-button"
                        :disabled="generating"
                        @click="retryAnswer(message)"
                      >
                        重新回答
                      </button>
                    </p>
                    <details v-if="message.content">
                      <summary>查看未完成的内容</summary>
                      <div class="answer-content" v-html="renderMarkdown(message.content)"></div>
                    </details>
                  </template>
                  <div
                    v-else-if="message.role === 'assistant' && message.content"
                    class="answer-content"
                    @click="followReference($event, message)"
                    v-html="renderMarkdown(message.content, message.status === 'done' ? message.citations : undefined)"
                  ></div>
                  <RouterLink v-if="message.status === 'done' && message.outcome === 'refused'"
                    class="btn btn-ghost btn-sm" to="/kb">查阅知识库</RouterLink>
                  <div v-if="message.outcome === 'clarify' && message.choices?.length && session?.messages.at(-1)?.id === message.id"
                    class="clarify-options" role="group" aria-label="补充信息">
                    <button v-for="choice in message.choices" :key="choice" type="button"
                      class="btn btn-ghost btn-sm" :disabled="generating"
                      @click="sendQuestion(choice, false, message.id)">{{ choice }}</button>
                  </div>
                  <p
                    v-if="message.status === 'done' && message.truncated"
                    class="answer-truncated-note"
                    role="status"
                    data-test="answer-truncated-note"
                  >
                    <AppIcon name="alert-circle" :size="15" />
                    回答被截断，内容可能不完整，未完成部分不作为正式结论。
                    <button
                      type="button"
                      class="text-button"
                      :disabled="generating"
                      @click="retryAnswer(message)"
                    >
                      重新回答
                    </button>
                  </p>
                  <p
                    v-if="message.status === 'streaming' && message.stages?.length"
                    class="live-stage-note"
                  >
                    当前：{{
                      STAGE_LABELS[
                        message.stages.find((stage) => stage.state === 'active')?.key ?? 'rewrite'
                      ] || '正在理解问题'
                    }}
                  </p>
                  <p
                    v-if="message.status === 'streaming' && recoveryPendingIds.includes(message.id)"
                    class="live-stage-note"
                  >
                    本轮仍在后台确认最终状态，不会自动重新生成。
                    <button
                      type="button"
                      class="text-button"
                      @click="void refreshTurnStatus(message)"
                    >
                      立即刷新状态
                    </button>
                  </p>

                  <button
                    v-if="message.status === 'done' && message.citations?.length"
                    type="button"
                    class="text-button"
                    @click="openAsideFor(message.id, $event.currentTarget)"
                  >查看 {{ message.citations.length }} 条依据</button>
                  <div
                    v-if="message.status === 'done' && message.citations?.length"
                    class="inline-citations"
                  >
                    <button
                      v-for="citation in message.citations"
                      :key="citation.citationId"
                      type="button"
                      class="citation-card"
                      :title="`查看引用 ${citation.rank} 的证据`"
                      @click="openCitation(citation)"
                    >
                      <span class="citation-card__rank">{{ citation.rank }}</span>
                      <span class="citation-card__body">
                        <strong>{{ displayDocTitle(citation.docTitle) }}</strong>
                        <span v-if="citation.excerpt" class="source-excerpt">{{ citation.excerpt }}</span>
                        <small
                          >{{ citation.section || citationPageLabel(citation)
                          }}{{
                            citation.section && citation.page
                              ? ' · ' + citationPageLabel(citation)
                              : ''
                          }}</small
                        >
                      </span>
                      <AppIcon name="chevron-right" :size="15" />
                    </button>
                  </div>

                  <div v-if="message.status === 'done' && !message.conversational" class="message-actions">
                    <span
                      v-if="correctionReceipt(message.id)"
                      class="message-receipt"
                      role="status"
                      :data-test="`correction-receipt-${message.id}`"
                    >
                      <AppIcon name="flag" :size="14" />
                      {{ correctionReceipt(message.id) }}
                    </span>
                    <button
                      type="button"
                      class="message-action"
                      title="复制回答"
                      @click="copyMessage(message)"
                    >
                      <AppIcon name="copy" :size="15" /> 复制
                    </button>
                    <button
                      type="button"
                      class="message-action"
                      :class="{ 'is-active-up': message.feedback === 'up' }"
                      :aria-pressed="message.feedback === 'up'"
                      title="这个回答有帮助"
                      @click="toggleFeedback(message, 'up')"
                    >
                      <AppIcon name="thumb-up" :size="15" /> 有帮助
                    </button>
                    <button
                      type="button"
                      class="message-action"
                      :class="{ 'is-active-down': message.feedback === 'down' }"
                      :aria-pressed="message.feedback === 'down'"
                      title="这个回答需要改进"
                      @click="toggleFeedback(message, 'down')"
                    >
                      <AppIcon name="thumb-down" :size="15" /> 需改进
                    </button>
                    <div class="message-action-menu">
                      <button
                        type="button"
                        class="message-action"
                        :aria-expanded="actionsMenuFor === message.id"
                        aria-haspopup="menu"
                        title="更多操作"
                        @click.stop="toggleActionsMenu(message.id)"
                      >
                        <AppIcon name="more" :size="15" /> 更多
                      </button>
                      <div
                        v-if="actionsMenuFor === message.id"
                        class="action-menu-scrim"
                        aria-hidden="true"
                        @click="closeActionsMenu"
                      />
                      <div
                        v-if="actionsMenuFor === message.id"
                        class="action-menu"
                        role="menu"
                        :aria-label="`回答 ${message.id} 的更多操作`"
                      >
                        <button
                          type="button"
                          role="menuitem"
                          class="action-menu__item"
                          @click="openCorrection(message); closeActionsMenu()"
                        >
                          <AppIcon name="flag" :size="14" /> 纠错 / 补充
                        </button>
                        <button
                          type="button"
                          role="menuitem"
                          class="action-menu__item"
                          @click="openAsideFor(message.id); closeActionsMenu()"
                        >
                          <AppIcon name="layers" :size="14" /> 查看依据与过程
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              </template>
            </article>
          </div>
        </div>

        <div class="composer-wrap">
          <form class="composer" @submit.prevent="canSend && sendQuestion(draft)">
            <textarea
              ref="inputEl"
              aria-describedby="composer-privacy"
              v-model="draft"
              class="composer__input"
              :rows="composerExpanded ? 10 : 2"
              maxlength="500"
              :disabled="generating"
              :placeholder="
                welcomeVisible ? '比如，申请缓考要准备什么材料？' : '接着问，或者换个话题…'
              "
              aria-label="输入校园问题"
              @keydown="onComposerKeydown"
              @input="onComposerInput"
            ></textarea>
            <div
              v-if="pendingQuickQuestion !== null"
              class="composer__quick-choice"
              role="status"
              aria-live="polite"
            >
              <span>已有草稿，选择插入方式：</span>
              <button type="button" class="composer__choice" @click="applyPendingQuickQuestion('insert')">
                插入光标处
              </button>
              <button type="button" class="composer__choice" @click="applyPendingQuickQuestion('replace')">
                替换全文
              </button>
              <button type="button" class="composer__choice composer__choice--muted" @click="cancelPendingQuickQuestion">
                取消
              </button>
            </div>
            <div v-else-if="undoDraftSnapshot !== null" class="composer__quick-choice" role="status">
              <span>已替换草稿</span>
              <button type="button" class="composer__choice" @click="undoDraftReplacement">撤销</button>
            </div>
            <div class="composer__actions">
              <button
                v-if="welcomeVisible && topics.length"
                class="scope-toggle"
                type="button"
                :aria-expanded="topicsOpen"
                aria-controls="ask-topics"
                @click="topicsOpen = !topicsOpen"
              >
                <AppIcon name="layers" :size="16" />{{ selectedTopic?.name || '全部主题' }}
                <AppIcon :name="topicsOpen ? 'chevron-up' : 'chevron-down'" :size="14" />
              </button>
              <span class="composer__shortcut"
                >Enter 发送 · Shift + Enter 换行</span
              >
              <button
                type="button"
                class="composer__expand"
                :aria-expanded="composerExpanded"
                @click="toggleComposerExpanded"
              >
                <AppIcon :name="composerExpanded ? 'chevron-down' : 'chevron-up'" :size="14" />
                {{ composerExpanded ? '收起编辑' : '展开编辑' }}
              </button>
              <span
                class="composer__count"
                :class="{
                  'is-near-limit': nearingDraftLimit,
                  'is-over': draftLength > 500,
                }"
                >{{ draftLength }} / 500</span
              >
              <button
                v-if="generating"
                type="button"
                class="btn btn-soft btn-sm composer__send"
                :disabled="cancelling"
                @click="cancelGeneration"
              >
                <AppIcon name="stop" :size="15" />
                停止生成
              </button>
              <button
                v-else
                type="submit"
                class="btn btn-primary btn-sm composer__send"
                aria-label="发送"
                :disabled="!canSend"
              >
                <AppIcon name="arrow-up" :size="18" />
                <span>发送</span>
              </button>
            </div>
          </form>
          <p id="composer-privacy" class="composer__hint">请勿输入身份证号、密码等隐私信息。</p>
        </div>
        <div v-if="welcomeVisible" class="examples">
          <RouterLink
            v-if="continueLastSession"
            :to="{ name: 'chat', params: { sessionId: continueLastSession.id } }"
            class="continue-card"
            data-testid="continue-last-consultation"
            :data-session-id="continueLastSession.id"
            :title="continueLastSession.title"
          >
            <AppIcon name="clock" :size="18" />
            <span class="continue-card__copy">
              <strong>继续上次咨询</strong>
              <span>{{ continueLastSession.title }}</span>
            </span>
            <AppIcon name="arrow-up-right" :size="18" />
          </RouterLink>

          <div v-if="starterQuestions.length" class="suggest-panel">
            <h2 class="suggest-title">
              <AppIcon :name="recommendedVisible.length ? 'spark' : 'activity'" :size="18" />
              {{ recommendedVisible.length ? '为你推荐' : '精选问题' }}
            </h2>
            <button
              v-for="item in starterQuestions"
              :key="item.id"
              type="button"
              class="suggest-row"
              @click="quickAsk(item.question)"
            >
              <span>{{ item.question }}</span>
              <AppIcon name="arrow-up-right" :size="15" />
            </button>
          </div>

          <div
            v-show="topicsOpen"
            id="ask-topics"
            class="topic-grid"
            role="group"
            aria-label="选择主题"
          >
            <button
              v-for="topic in topics"
              :key="topic.id"
              type="button"
              class="topic-card"
              :class="{ 'is-active': selectedTopicId === topic.id }"
              :aria-pressed="selectedTopicId === topic.id"
              @click="chooseTopic(topic)"
            >
              <AppIcon :name="topic.icon || 'folder'" :size="16" />
              <span class="topic-card__name">{{ topic.name }}</span>
            </button>
          </div>
          <p v-if="selectedTopic" class="topic-filter-bar" data-testid="active-topic-filter">
            <span>
              已选主题：{{ selectedTopic.name }}（推荐已按主题筛选，提问限定该主题）
              <button
                type="button"
                class="topic-filter-clear"
                @click="fillDraft(selectedTopic.examples[0] ?? selectedTopic.name)"
              >
                填入示例问题
              </button>
            </span>
            <button type="button" class="topic-filter-clear" @click="toggleTopic(selectedTopic)">
              清除主题
            </button>
          </p>
          <p class="welcome__note">
            <AppIcon name="shield" :size="15" />
            {{
              auth.isPreview
                ? '当前为开发预览：推荐与回答都是示意数据，不代表学校真实政策。'
                : '回答仅供咨询参考，以学校正式发布的最新文件为准。'
            }}
          </p>
        </div>
      </section>

      <div
        v-if="asideOpen"
        class="chat-aside-scrim"
        aria-hidden="true"
        @click="closeAside"
      />
      <aside ref="evidencePanel" class="chat-aside" :class="{ 'is-open': asideOpen }" aria-label="回答依据">
        <div class="aside-drawer-head">
          <strong>过程与证据</strong>
          <button
            type="button"
            class="btn-icon"
            aria-label="关闭过程与证据"
            @click="closeAside"
          >
            <AppIcon name="x" :size="17" />
          </button>
        </div>
        <details class="aside-card panel">
          <summary>本轮处理过程</summary>
          <ol v-if="activeAssistant" class="stage-list">
            <li
              v-for="stage in activeStages"
              :key="stage.key"
              class="stage-item"
              :class="`is-${stage.state}`"
            >
              <span class="stage-dot"
                ><AppIcon
                  :name="
                    stage.state === 'done' ? 'check' : stage.state === 'skipped' ? 'minus' : 'dot'
                  "
                  :size="12"
              /></span>
              <div class="stage-copy">
                <strong>{{ STAGE_LABELS[stage.key] }}</strong>
                <small>{{ stage.note || stageStateLabel(stage) }}</small>
              </div>
            </li>
          </ol>
          <div v-else class="aside-placeholder">
            <span><AppIcon name="layers" :size="22" /></span>
            <p>发送问题后，可在这里查看回答进度。</p>
          </div>
        </details>

        <section class="aside-card panel">
          <div class="aside-card__head">
            <h2>
              参考来源
              <small v-if="activeCitations.length">· {{ activeCitations.length }} 条</small>
            </h2>
          </div>
          <div v-if="activeCitations.length" class="aside-citations">
            <button
              v-for="citation in activeCitations"
              :key="citation.citationId"
              type="button"
              class="aside-citation"
              :class="{ 'is-highlighted': highlightedRank === citation.rank }"
              @click="openCitation(citation)"
            >
              <span class="aside-citation__rank">{{ citation.rank }}</span>
              <span>
                <strong>{{ displayDocTitle(citation.docTitle) }}</strong>
                <small
                  >{{ citation.section || '原文片段' }} · {{ citationPageLabel(citation) }}</small
                >
                <small v-if="citation.docKind === 'reference' || citation.issuer" class="aside-citation-source">
                  <template v-if="citation.docKind === 'reference'">上级/外部参考</template>
                  <template v-if="citation.docKind === 'reference' && citation.issuer"> · </template>
                  <template v-if="citation.issuer">落款：{{ citation.issuer }}</template>
                </small>
              </span>
            </button>
          </div>
          <div v-else class="aside-placeholder aside-placeholder--compact">
            <span><AppIcon name="book" :size="21" /></span>
            <p>
              回答中出现的角标 [1]、[2]
              可在这里和回答下方找到对应证据。没有可靠证据时，系统会明确说明。
            </p>
          </div>
        </section>

        <section class="aside-tip">
          <AppIcon name="info" :size="16" />
          <div>
            <strong>怎样问得更好？</strong>
            <p>说清具体事项、时间或场景，例如“大二上学期因病缓考的申请材料有哪些”。</p>
          </div>
        </section>
      </aside>
    </div>

    <div v-if="selectedCitation" class="overlay" @click.self="closeCitation">
      <aside class="evidence-drawer panel" role="dialog" aria-modal="true" aria-label="引用原文">
        <div class="evidence-drawer__head">
          <span class="eyebrow">Citation {{ selectedCitation.rank }}</span>
          <button type="button" class="btn-icon" aria-label="关闭引用原文" @click="closeCitation">
            <AppIcon name="x" :size="18" />
          </button>
        </div>
        <h2>{{ displayDocTitle(selectedCitation.docTitle) }}</h2>
        <div class="evidence-drawer__meta">
          <StatusChip :label="citationPageLabel(selectedCitation)" tone="gold" />
          <StatusChip :label="`版本 v${selectedCitation.versionNo}`" tone="neutral" />
          <StatusChip v-if="selectedCitation.docKind === 'reference'" label="上级/外部参考" tone="warn" :dot="false" />
          <span v-if="selectedCitation.section">{{ selectedCitation.section }}</span>
        </div>
        <blockquote class="evidence-quote">
          {{
            selectedCitation.excerpt ||
            '此处没有摘录，请打开文档阅读并核对原文。'
          }}
        </blockquote>
        <dl class="evidence-facts">
          <div v-if="selectedCitation.section">
            <dt>章节</dt>
            <dd>{{ selectedCitation.section }}</dd>
          </div>
          <div>
            <dt>页码</dt>
            <dd>{{ citationPageLabel(selectedCitation) }}</dd>
          </div>
          <div>
            <dt>文档版本</dt>
            <dd>第 {{ selectedCitation.versionNo }} 版</dd>
          </div>
          <div v-if="selectedCitation.issuer">
            <dt>落款机构</dt>
            <dd>{{ selectedCitation.issuer }}</dd>
          </div>
        </dl>
        <div class="evidence-drawer__actions">
          <RouterLink
            class="btn btn-primary btn-sm"
            :to="{
              path: `/kb/${selectedCitation.documentId}`,
              query: {
                versionNo: selectedCitation.versionNo,
                ...(selectedCitation.page ? { page: selectedCitation.page } : {}),
                chunk: selectedCitation.chunkId ?? undefined,
                citationId: selectedCitation.citationId,
                session: routeSessionId || undefined,
              },
            }"
            @click="closeCitation"
          >
            <AppIcon name="external" :size="15" />
            打开文档阅读
          </RouterLink>
          <button type="button" class="btn btn-ghost btn-sm" @click="closeCitation">
            返回问答
          </button>
        </div>
        <p class="evidence-drawer__note">
          引用保留回答当时的文档版本与页码定位；正式原文以服务端返回的授权内容为准。
        </p>
      </aside>
    </div>

    <div v-if="correctionTarget" class="overlay" @click.self="closeCorrection">
      <form
        class="correction-dialog panel"
        role="dialog"
        aria-modal="true"
        aria-label="提交纠错"
        @submit.prevent="submitCorrection"
      >
        <div class="evidence-drawer__head">
          <span class="eyebrow">Feedback</span>
          <button type="button" class="btn-icon" aria-label="关闭纠错窗口" @click="closeCorrection">
            <AppIcon name="x" :size="18" />
          </button>
        </div>
        <h2>帮助我们把答案改得更准确</h2>
        <p class="correction-dialog__lead">
          请说明错误之处，或补充可核验的出处。提交后会进入管理员审核，不会直接改写知识库。
        </p>
        <div class="choice-row">
          <label class="choice-pill" :class="{ 'is-selected': correctionType === 'correction' }">
            <input
              v-model="correctionType"
              type="radio"
              value="correction"
              :disabled="correctionBusy"
            />
            <AppIcon name="flag" :size="15" /> 内容有误
          </label>
          <label class="choice-pill" :class="{ 'is-selected': correctionType === 'supplement' }">
            <input
              v-model="correctionType"
              type="radio"
              value="supplement"
              :disabled="correctionBusy"
            />
            <AppIcon name="plus" :size="15" /> 补充依据
          </label>
        </div>
        <label class="field">
          <span>具体说明</span>
          <textarea
            v-model="correctionText"
            class="textarea"
            rows="5"
            :disabled="correctionBusy"
            placeholder="例如：某条款的适用条件应为……；可核对某部门当年通知。"
          ></textarea>
        </label>
        <small class="correction-dialog__hint"
          >去首尾空白后 1～500 字（按字符计，支持 emoji），当前
          {{ correctionCodePointLength }} 字。</small
        >
        <p v-if="correctionError" class="correction-dialog__error" role="alert">
          {{ correctionError }}
        </p>
        <div class="correction-dialog__actions">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            :disabled="correctionBusy"
            @click="closeCorrection"
          >
            取消
          </button>
          <button type="submit" class="btn btn-primary btn-sm" :disabled="!canSubmitCorrection">
            <AppIcon name="send" :size="14" />
            {{ correctionBusy ? '提交中…' : '提交审核' }}
          </button>
        </div>
      </form>
    </div>
  </div>
</template>

<style scoped>
.chat-page {
  animation: none;
}

.chat-state {
  min-height: 30rem;
  padding: 2rem;
}

.chat-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 18.5rem;
  gap: 1.1rem;
  align-items: start;
  max-width: 86rem;
  margin: 0 auto;
}

.chat-card {
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}

.conversation-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 1rem 1.35rem;
  border-bottom: 1px solid var(--line);
}

.conversation-head > div:first-child {
  min-width: 0;
}

.conversation-head h1 {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  margin: 0;
  overflow-wrap: anywhere;
  font-size: 1.2rem;
  line-height: 1.4;
}

.conversation-head__meta {
  display: flex;
  align-items: center;
  flex: none;
  gap: 0.55rem;
}

.conversation-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 1.35rem;
  overscroll-behavior: contain;
}

.chat-card.is-welcome {
  width: min(100%, 45rem);
  margin: auto;
  padding: 0.5rem 0 max(1rem, env(safe-area-inset-bottom));
  border: 0;
  background: transparent;
  overflow: visible;
  box-shadow: none;
}
.welcome {
  text-align: center;
}
.campus-scene {
  position: relative;
  width: min(92%, 32rem, clamp(12rem, 85svh - 20rem, 56svh));
  aspect-ratio: 2;
  margin: 0 auto;
  /* 钟楼尖顶在原图宽度的 51.7% 处，按尖顶对齐标题中线。 */
  background: url('@/assets/campus.webp') 41% bottom / 83% auto no-repeat;
}
.flight {
  position: absolute;
  top: 0;
  right: -6%;
  width: 32%;
}
.flight img {
  position: relative;
  pointer-events: none;
  display: block;
  width: 100%;
  height: auto;
  filter: drop-shadow(0 14px 12px #1342ac22);
  transition: transform 480ms var(--ease-out);
}
.trail {
  position: absolute;
  right: 64%;
  bottom: 13%;
  width: 96%;
  height: 55%;
  border: 2px dashed #3976de99;
  border-top-color: transparent;
  border-left-color: transparent;
  border-radius: 50%;
  pointer-events: none;
  transform: rotate(-12deg);
  mask-image: linear-gradient(90deg, transparent, #000);
}
.trail::after {
  content: '';
  position: absolute;
  top: 42%;
  left: 46%;
  width: 19%;
  height: 69%;
  transform: rotate(40deg);
  border: 2px dashed #3976de;
  border-radius: 50%;
  border-bottom-color: transparent;
}
.welcome h1 {
  width: fit-content;
  font: 700 clamp(2.1rem, min(4.1vw, 6.8svh), 3.65rem) / 1.25 var(--font-display);
  letter-spacing: -0.055em;
  padding-left: 0.46em;
  margin: 0.23em auto clamp(1rem, 2.7svh, 2rem);
  color: #213963;
}
.welcome h1 span {
  display: inline-block;
}
.topic-grid {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 0.35rem;
  padding: 0.6rem;
  border-radius: 1.15rem;
  background: rgb(255 255 255 / 93%);
  box-shadow: var(--shadow-md);
}
.topic-card,
.scope-toggle,
.another,
.sample {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  min-height: 2.35rem;
  color: var(--ink-soft);
  font-size: 0.875rem;
  font-weight: 550;
}
.topic-card,
.scope-toggle {
  padding: 0.45rem 0.8rem;
  border-radius: 2rem;
}
.scope-toggle {
  background: var(--surface-soft);
}
.topic-card:hover,
.scope-toggle:hover,
.scope-toggle[aria-expanded='true'],
.topic-card.is-active {
  background: var(--accent-soft);
  color: var(--accent);
}
.scope-toggle {
  max-width: 70%;
  overflow-wrap: anywhere;
}
.scope-toggle :deep(svg) {
  flex: none;
}
.topic-filter-bar,
.inspiration {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 0.5rem 1.2rem;
  margin-top: 0.55rem;
  color: var(--ink-soft);
}
.topic-filter-clear {
  color: var(--accent);
  font-size: 0.85rem;
  font-weight: 600;
}
.sample {
  font-size: 0.95rem;
  font-weight: 500;
  text-align: left;
}
.another {
  flex: none;
  font-size: 0.82rem;
  color: var(--forest-deep);
}

.continue-card {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  width: 100%;
  padding: 0.9rem 1rem;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-md);
  background: var(--surface);
  color: var(--ink);
  text-align: left;
  box-shadow: var(--shadow-sm);
}

.continue-card:hover {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.continue-card > :first-child,
.continue-card > :last-child {
  flex: none;
  color: var(--accent);
}

.continue-card__copy {
  display: grid;
  gap: 0.15rem;
  min-width: 0;
  flex: 1;
}

.continue-card__copy strong {
  font-size: 0.82rem;
}

.continue-card__copy span {
  overflow: hidden;
  color: var(--ink-soft);
  font-size: 0.78rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.suggest-panel {
  margin-top: 1rem;
  text-align: left;
}

.suggest-title {
  display: flex;
  align-items: center;
  gap: 0.35rem;
  margin: 0 0 0.45rem;
  color: var(--ink-soft);
  font-family: var(--font-body);
  font-size: 0.94rem;
  font-weight: 700;
}
.sample:hover,
.another:hover {
  color: var(--accent);
}
.sample :deep(svg) {
  flex: none;
  color: var(--accent);
}
.another :deep(svg) {
  transition: transform 0.5s var(--ease-out);
}
.another:hover :deep(svg) {
  transform: rotate(125deg);
}
.question-list {
  margin: 0.2rem auto 0;
  max-width: 100%;
  color: #314f80;
  font-size: 0.875rem;
  text-align: center;
}
.question-list summary {
  width: fit-content;
  margin: auto;
  padding: 0.35rem 0.7rem;
  font-weight: 550;
  cursor: pointer;
}
.question-list summary:hover {
  color: var(--accent);
}
.suggest-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 16rem), 1fr));
  gap: 1rem;
  padding: 1rem;
  margin-top: 0.5rem;
  border-radius: 1rem;
  background: var(--surface);
  text-align: left;
}
.suggest-title,
.suggest-row {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.85rem;
}
.suggest-row {
  justify-content: space-between;
  width: 100%;
  padding-block: 0.55rem;
  text-align: left;
}
.suggest-row:hover {
  color: var(--accent);
}
.welcome__note {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.32rem;
  margin: 0.4rem auto 0;
  font-size: 0.8rem;
  color: #455f83;
  text-wrap: balance;
}
.welcome__note :deep(svg) {
  flex: none;
}

.message-list {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1.4rem;
  width: min(100%, 49rem);
  margin: 0 auto;
}

.message-row {
  display: flex;
  align-items: flex-start;
  gap: 0.65rem;
}

.message-row--user {
  justify-content: flex-end;
  align-items: flex-start;
}

.user-bubble {
  min-width: 0;
  width: fit-content;
  max-width: min(85%, 34rem);
  padding: 0.7rem 0.95rem;
  border-radius: 1rem;
  border-bottom-right-radius: 0.35rem;
  background: var(--accent-soft);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: var(--ink);
  font-family: var(--font-body);
  font-size: 0.95rem;
  font-weight: 400;
  line-height: 1.65;
}
.user-time {
  display: block;
  margin-top: 0.25rem;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 0.7rem;
  line-height: 1.2;
  text-align: right;
}

.clarify-options {
  display: flex;
  gap: .5rem;
  flex-wrap: wrap;
  margin-top: .75rem;
}

.assistant-mark {
  flex: none;
  width: 2.35rem;
  height: 2.35rem;
  padding: 0;
  border: 0;
  border-radius: 11px;
  background: transparent;
}

.assistant-body {
  flex: 1;
  min-width: 0;
}

.assistant-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.42rem;
  margin-bottom: 0.45rem;
  color: var(--muted);
  font-size: 0.72rem;
}

.assistant-meta strong {
  color: var(--ink);
  font-family: var(--font-display);
  font-size: 0.91rem;
}

.assistant-meta time {
  margin-left: 0.2rem;
  font-size: 0.68rem;
}

.answer-content {
  overflow-wrap: anywhere;
  color: var(--ink-soft);
  font-size: 0.9rem;
  line-height: 1.85;
}

.answer-content :deep(p) {
  margin: 0.35rem 0;
}

.answer-content :deep(ul),
.answer-content :deep(ol) {
  margin: 0.45rem 0;
  padding-left: 1.3rem;
}

.answer-content :deep(strong) {
  color: var(--ink);
}

.answer-content :deep(button.citation-ref) {
  cursor: pointer;
  border: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 1.65rem;
  min-height: 1.65rem;
  margin-inline: 0.14rem;
  padding: 0 0.28rem;
  border-radius: 7px;
  color: var(--forest-deep);
  background: var(--accent-soft);
  font: 600 0.8rem var(--font-mono);
  vertical-align: 0.15em;
}

.answer-content :deep(button.citation-ref:hover) {
  color: white;
  background: var(--accent);
}

.answer-content :deep(a) {
  color: var(--forest);
  text-decoration: underline;
}

.answer-content :deep(code) {
  padding: 0.08rem 0.32rem;
  border-radius: 5px;
  color: var(--ink);
  background: var(--surface-muted, #f5f2ea);
  font-family: var(--font-mono);
  font-size: 0.82em;
}

.answer-content :deep(pre) {
  margin: 0.55rem 0;
  padding: 0.75rem 0.9rem;
  overflow-x: auto;
  border-radius: 9px;
  color: #e8efe6;
  background: #232a24;
}

.answer-content :deep(pre code) {
  padding: 0;
  color: inherit;
  background: transparent;
  font-size: 0.8rem;
  line-height: 1.7;
}

.answer-error-note,
.live-stage-note {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin: 0.6rem 0 0;
  color: var(--muted);
  font-size: 0.74rem;
}

.answer-error-note,
.answer-truncated-note {
  flex-wrap: wrap;
  margin-block: 0.75rem;
  padding: 0.6rem 0.8rem;
  background: var(--warn-soft);
  border-radius: var(--r-sm);
  color: #975b22;
}

.thinking {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  min-height: 1.8rem;
  color: var(--muted);
  font-size: 0.8rem;
}

.thinking span {
  width: 0.34rem;
  height: 0.34rem;
  border-radius: 50%;
  background: var(--gold);
  animation: blink 1.2s infinite ease-in-out;
}

.thinking span:nth-child(2) {
  animation-delay: 0.15s;
}

.thinking span:nth-child(3) {
  animation-delay: 0.3s;
}

.thinking em {
  margin-left: 0.3rem;
  font-style: normal;
}

@keyframes blink {
  0%,
  80%,
  100% {
    opacity: 0.25;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-2px);
  }
}

.inline-citations {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(15rem, 1fr));
  gap: 0.5rem;
  margin-top: 0.85rem;
}

.citation-card {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  padding: 0.55rem 0.6rem;
  border: 1px solid var(--line);
  border-radius: 1rem;
  background: var(--surface-soft);
  text-align: left;
}

.citation-card:hover {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.citation-card__rank,
.aside-citation__rank {
  flex: none;
  display: grid;
  place-items: center;
  width: 1.45rem;
  height: 1.45rem;
  border-radius: 7px;
  color: var(--forest);
  background: #e1ecdd;
  font-size: 0.72rem;
  font-weight: 700;
}

.citation-card__body {
  flex: 1;
  min-width: 0;
}

.citation-card__body strong {
  display: block;
  overflow: hidden;
  color: var(--ink);
  font-size: 0.88rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.citation-card__body small {
  display: block;
  margin-top: 0.12rem;
  overflow: hidden;
  color: var(--muted);
  font-size: 0.76rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-excerpt {
  display: -webkit-box;
  margin-top: 0.55rem;
  overflow: hidden;
  overflow-wrap: anywhere;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  color: var(--ink-soft);
  font-size: 0.88rem;
  line-height: 1.7;
}

.citation-card > :deep(svg) {
  flex: none;
  color: var(--muted);
}

.message-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.15rem 0.2rem;
  margin-top: 0.65rem;
  padding-top: 0.5rem;
  border-top: 1px solid #eee6d8;
}

.message-receipt {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  margin-right: auto;
  padding: 0.25rem 0.45rem;
  border: 1px solid #d9e5d7;
  border-radius: 999px;
  color: var(--forest-deep, #315b45);
  background: var(--forest-soft, #e8f0e6);
  font-size: 0.7rem;
  font-weight: 600;
  line-height: 1.3;
}

.message-action {
  display: inline-flex;
  align-items: center;
  gap: 0.28rem;
  padding: 0.28rem 0.45rem;
  border-radius: 7px;
  color: var(--muted);
  font-size: 0.7rem;
}

.message-action:hover {
  color: var(--forest);
  background: var(--forest-soft, #e8f0e6);
}

.message-action-menu {
  position: relative;
  display: inline-flex;
}

.action-menu-scrim {
  position: fixed;
  z-index: 25;
  inset: 0;
}

.action-menu {
  position: absolute;
  z-index: 26;
  bottom: calc(100% + 0.3rem);
  left: 0;
  display: grid;
  min-width: 9rem;
  padding: 0.28rem;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: var(--surface);
  box-shadow: var(--shadow-md);
}

.action-menu__item {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.42rem 0.55rem;
  border-radius: 6px;
  color: var(--ink-soft);
  font-size: 0.76rem;
  text-align: left;
}

.action-menu__item:hover {
  color: var(--forest-deep);
  background: var(--forest-soft, #e8f0e6);
}

.message-action.is-active-up {
  color: var(--forest);
  background: #e1ecdd;
}

.message-action.is-active-down {
  color: #975b22;
  background: #fbefdf;
}

.composer-wrap {
  position: relative;
  width: min(100%, 52rem);
  margin-inline: auto;
  padding: 0.7rem 1.1rem max(0.75rem, env(safe-area-inset-bottom));
  background: transparent;
}

.composer {
  position: relative;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--line-strong);
  border-radius: 20px;
  background: var(--surface);
  box-shadow: var(--shadow-sm);
  transition:
    border-color 0.16s ease,
    box-shadow 0.16s ease;
}

.is-welcome .composer-wrap {
  padding: 0;
  border: none;
  background: transparent;
}

.is-welcome .composer {
  padding: 0.35rem;
  border: 2px solid #e3ebfb;
  border-radius: 1.9rem;
  box-shadow:
    0 18px 46px -16px #416cb428,
    0 3px 10px #1b407908;
  transition:
    transform 300ms var(--ease-out),
    box-shadow 300ms,
    border-color 200ms;
}
.composer:focus-within {
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}
.is-welcome .composer:focus-within {
  border-color: #78abff;
  box-shadow: 0 18px 42px #1749ab26;
}
.is-welcome .composer__input {
  font-size: 1.1rem;
  min-height: 4.1rem;
}
.is-welcome .composer__shortcut {
  display: none;
}
.is-welcome .composer__actions {
  padding: 0.15rem 0.55rem 0.55rem 0.8rem;
}
.is-welcome .composer__send {
  margin-left: auto;
  border-radius: 3rem;
}
.is-welcome .composer__send[type='submit']:disabled {
  background: #4666a5;
  opacity: 1;
}
.is-welcome .composer__count + .composer__send {
  margin-left: 0;
}
.is-welcome .composer__hint {
  color: #425e82;
}

.composer__shortcut {
  color: var(--muted);
  font-size: 0.75rem;
}

.composer__input {
  width: 100%;
  min-height: 4.6rem;
  max-height: max(4.6rem, min(28dvh, 12rem));
  overflow-y: auto;
  padding: 1rem 1.25rem 0.5rem;
  border: 0;
  outline: 0;
  color: var(--ink);
  background: transparent;
  font: inherit;
  font-size: 1rem;
  line-height: 1.65;
  resize: none;
}

.composer__input::placeholder {
  color: var(--muted);
}

.composer__quick-choice {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
  padding: 0.55rem 1.25rem 0;
  border-top: 1px dashed var(--line);
  color: var(--ink-soft);
  font-size: 0.74rem;
}

.composer__choice {
  padding: 0.25rem 0.55rem;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  background: var(--surface);
  color: var(--accent);
  cursor: pointer;
  font-size: 0.74rem;
}

.composer__choice:hover {
  background: var(--accent-soft);
}

.composer__choice--muted {
  color: var(--muted);
}

.composer__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 0.65rem;
  padding: 0.25rem 0.875rem 0.875rem 1.25rem;
}

.composer__count {
  margin-left: auto;
  font-family: var(--font-mono);
  color: var(--muted);
  font-size: 0.75rem;
}

.composer__count.is-over {
  color: var(--danger, #b04a3a);
}

.composer__count.is-near-limit {
  color: var(--warn, #975b22);
}

.composer__expand {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  padding: 0.25rem 0.4rem;
  border: 0;
  background: transparent;
  color: var(--muted);
  cursor: pointer;
  font-size: 0.72rem;
}

.composer__expand:hover {
  color: var(--accent);
}

.composer__send {
  min-width: 5.5rem;
  min-height: 2.65rem;
  border-radius: 16px;
}

.composer__hint {
  margin: 0.45rem 0 0;
  color: var(--muted);
  font-size: 0.75rem;
  text-align: center;
}

.chat-aside {
  display: grid;
  gap: 0.8rem;
  position: sticky;
  top: 1rem;
}

.aside-card {
  padding: 0.95rem;
}

.aside-card__head .eyebrow {
  margin-bottom: 0.18rem;
  font-size: 0.6rem;
}

.aside-card__head h2 {
  margin: 0 0 0.65rem;
  font-size: 0.92rem;
}

.aside-card__head h2 small {
  color: var(--muted);
  font-family: var(--font-body);
  font-size: 0.68rem;
  font-weight: 400;
}

.stage-list {
  display: grid;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.stage-item {
  position: relative;
  display: flex;
  gap: 0.55rem;
  padding-bottom: 0.72rem;
  color: var(--muted);
}

.stage-item:last-child {
  padding-bottom: 0;
}

.stage-item:not(:last-child)::after {
  position: absolute;
  top: 1.2rem;
  bottom: 0.15rem;
  left: 0.57rem;
  width: 1px;
  background: #ded9cb;
  content: '';
}

.stage-dot {
  position: relative;
  z-index: 1;
  display: grid;
  place-items: center;
  flex: none;
  width: 1.16rem;
  height: 1.16rem;
  margin-top: 0.08rem;
  border: 1px solid #d7d1c2;
  border-radius: 50%;
  background: var(--surface);
}

.stage-item.is-done .stage-dot {
  border-color: #b8cbb0;
  color: var(--forest);
  background: #e7f0e3;
}

.stage-item.is-active .stage-dot {
  border-color: var(--gold);
  color: var(--gold-deep);
  background: #fbefd9;
  animation: pulse-ring 1.4s infinite;
}

.stage-item.is-skipped {
  opacity: 0.56;
}

.stage-copy strong {
  display: block;
  color: inherit;
  font-size: 0.78rem;
  font-weight: 600;
}

.stage-item.is-done .stage-copy strong,
.stage-item.is-active .stage-copy strong {
  color: var(--ink);
}

.stage-copy small {
  display: block;
  margin-top: 0.08rem;
  color: var(--muted);
  font-size: 0.66rem;
  line-height: 1.5;
}

@keyframes pulse-ring {
  0%,
  100% {
    box-shadow: 0 0 0 0 rgb(176 138 74 / 22%);
  }
  50% {
    box-shadow: 0 0 0 4px rgb(176 138 74 / 0%);
  }
}

.aside-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.55rem;
  padding: 1.3rem 0.55rem 1rem;
  color: var(--muted);
  text-align: center;
}

.aside-placeholder > span {
  display: grid;
  place-items: center;
  width: 2.7rem;
  height: 2.7rem;
  border-radius: 12px;
  color: var(--gold-deep);
  background: var(--gold-soft, #f6eedc);
}

.aside-placeholder p {
  max-width: 14rem;
  margin: 0;
  font-size: 0.72rem;
  line-height: 1.7;
}

.aside-placeholder--compact {
  padding-top: 0.3rem;
}

.aside-footnote {
  margin: 0.7rem 0 0;
  color: var(--muted);
  font-size: 0.64rem;
  line-height: 1.6;
}

.aside-citations {
  display: grid;
  gap: 0.45rem;
}

.aside-citation {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.52rem;
  border: 1px solid #e1e6dc;
  border-radius: 9px;
  background: #f9fbf6;
  text-align: left;
}

.aside-citation.is-highlighted {
  outline: 2px solid var(--forest);
  outline-offset: 2px;
}

.aside-citation:hover {
  border-color: #adc0a7;
}

.aside-citation strong {
  display: block;
  color: var(--ink);
  font-size: 0.72rem;
  font-weight: 600;
  line-height: 1.5;
}

.aside-citation small {
  display: block;
  margin-top: 0.16rem;
  color: var(--muted);
  font-size: 0.65rem;
}

.aside-tip {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.85rem 0.9rem;
  border: 1px dashed #dfc9a4;
  border-radius: 12px;
  color: #80643b;
  background: #fcf5e8;
  font-size: 0.72rem;
  line-height: 1.65;
}

.aside-tip > :deep(svg) {
  flex: none;
  margin-top: 0.12rem;
}

.aside-tip strong {
  display: block;
  font-size: 0.76rem;
}

.aside-tip p {
  margin: 0.14rem 0 0;
}

.overlay {
  position: fixed;
  z-index: 100;
  inset: 0;
  display: flex;
  justify-content: flex-end;
  background: rgb(24 35 29 / 40%);
  animation: fade-in 0.18s ease both;
}

.evidence-drawer {
  width: min(100%, 31rem);
  height: 100%;
  overflow-y: auto;
  padding: 1.4rem;
  border-radius: 0;
  animation: slide-in 0.22s ease both;
}

.evidence-drawer__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.evidence-drawer__head .eyebrow {
  margin: 0;
}

.evidence-drawer h2 {
  margin: 0.9rem 0 0.7rem;
  font-size: 1.25rem;
  line-height: 1.45;
}

.evidence-drawer__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
  color: var(--muted);
  font-size: 0.76rem;
}

.evidence-quote {
  margin: 2rem 0 0;
  padding: 1rem 1.05rem;
  border-left: 3px solid var(--gold);
  border-radius: 0 10px 10px 0;
  color: var(--ink-soft);
  background: #f8f4ea;
  font-family: var(--font-display);
  font-size: 0.92rem;
  line-height: 1.9;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.evidence-facts {
  display: grid;
  gap: 0.4rem;
  margin: 1rem 0;
}

.evidence-facts div {
  display: flex;
  justify-content: space-between;
  gap: 1rem;
  padding-bottom: 0.4rem;
  border-bottom: 1px dashed #e4dccf;
  font-size: 0.72rem;
}

.evidence-facts dt {
  color: var(--muted);
}

.evidence-facts dd {
  margin: 0;
  color: var(--ink-soft);
  font-family: var(--font-mono);
}

.evidence-drawer__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 1rem;
}

.evidence-drawer__note {
  margin-top: 1rem;
  color: var(--muted);
  font-size: 0.69rem;
  line-height: 1.65;
}

.correction-dialog {
  width: min(calc(100% - 2rem), 31rem);
  margin: auto;
  padding: 1.35rem;
  animation: rise-in 0.22s ease both;
}

.correction-dialog h2 {
  margin: 0.7rem 0 0.45rem;
  font-size: 1.25rem;
}

.correction-dialog__lead {
  margin: 0 0 0.9rem;
  color: var(--muted);
  font-size: 0.78rem;
  line-height: 1.7;
}

.choice-row {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
  margin-bottom: 0.9rem;
}

.choice-pill {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.45rem 0.7rem;
  border: 1px solid var(--line);
  border-radius: 9px;
  color: var(--ink-soft);
  font-size: 0.78rem;
  cursor: pointer;
}

.choice-pill input {
  position: absolute;
  opacity: 0;
  pointer-events: none;
}

.choice-pill.is-selected {
  border-color: #9bb698;
  color: var(--forest);
  background: #eef5eb;
}

.correction-dialog__hint {
  display: block;
  margin-top: 0.35rem;
  color: var(--muted);
  font-size: 0.74rem;
}

.correction-dialog__error {
  margin: 0.6rem 0 0;
  padding: 0.5rem 0.65rem;
  border-radius: 8px;
  color: #b42318;
  background: #fef3f2;
  font-size: 0.78rem;
  line-height: 1.5;
}

.correction-dialog__actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.5rem;
  margin-top: 0.8rem;
}

@keyframes fade-in {
  from {
    opacity: 0;
  }
}

@keyframes slide-in {
  from {
    transform: translateX(2rem);
    opacity: 0.5;
  }
}

@media (prefers-reduced-motion: no-preference) {
  .welcome h1:hover span {
    animation: ripple 540ms ease-in-out calc(var(--index) * 46ms);
  }
  .flight:hover img {
    animation: swoop 850ms ease-in-out;
  }
  .flight:hover .trail {
    animation: wake 850ms ease-out;
  }
  @keyframes ripple {
    32% {
      transform: translateY(-0.2em) rotate(-4deg);
      color: #3565cb;
    }
    62% {
      transform: translateY(0.045em) rotate(2deg);
    }
  }
  @keyframes swoop {
    18% {
      translate: -5% 3%;
      rotate: 6deg;
    }
    52% {
      translate: 17% -13%;
      rotate: -12deg;
    }
    84% {
      translate: -2% 1%;
      rotate: 2deg;
    }
  }
  @keyframes wake {
    52% {
      translate: 8% -6%;
      scale: 1.15 1;
      opacity: 0.45;
    }
  }
  .flight {
    animation: arrival 900ms var(--ease-out) both;
  }
  .flight img {
    animation: drift 6s ease-in-out 1;
  }
  .is-welcome:has(textarea:focus) .flight img {
    transform: translate(16px, -8px) rotate(-9deg);
  }
  .is-welcome:has(textarea:focus) .composer {
    transform: translateY(-3px);
  }
  .is-welcome:has(.composer__send:not(:disabled):hover) .flight img {
    transform: translate(42px, -16px) rotate(-14deg);
  }
  .is-welcome:has(textarea:disabled) .flight {
    animation: depart 0.44s ease-in forwards;
  }
  .assistant-mark:has(+ .assistant-body .thinking) {
    animation: drift 2s ease-in-out infinite;
  }
  .message-row--user:nth-last-child(2) .user-bubble {
    animation: unfold 0.24s var(--ease-out);
  }
  .is-welcome .composer__send:enabled:hover :deep(svg) {
    transform: translateY(-2px);
  }
  .sample {
    animation: unfold 0.32s var(--ease-out);
  }
  .conversation-scroll {
    animation: unfold 0.44s var(--ease-out);
  }
  @keyframes unfold {
    from {
      opacity: 0;
      transform: translateY(10px);
    }
  }
  @keyframes arrival {
    from {
      opacity: 0;
      transform: translate(-15vw, 5vh) rotate(12deg);
    }
  }
  @keyframes drift {
    50% {
      translate: 0 -8px;
      rotate: 3deg;
    }
  }
  @keyframes depart {
    to {
      opacity: 0;
      transform: translate(22vw, -14vh) rotate(-12deg);
    }
  }
}

@media (max-width: 1100px) {
  .chat-workspace {
    grid-template-columns: minmax(0, 1fr);
  }

  .chat-aside {
    position: static;
    grid-template-columns: 1fr;
  }

  .aside-tip {
    grid-column: 1 / -1;
  }
}

@media (max-width: 760px) {
  .conversation-head {
    flex-wrap: nowrap;
    gap: 0.5rem;
    padding: 0.8rem 0.9rem;
  }

  .conversation-head__meta {
    flex-shrink: 0;
  }

  .conversation-head__meta > :not(.chat-insight-toggle),
  .composer__shortcut {
    display: none;
  }
  .welcome h1 {
    font-size: clamp(1.7rem, 7.9vw, 2.7rem);
  }
  .is-welcome .composer {
    border-radius: 1.45rem;
    padding: 0.1rem;
  }
  .is-welcome .composer__input {
    padding-inline: 0.85rem;
    font-size: 1rem;
  }
  .scope-toggle,
  .topic-card {
    min-height: 2.6rem;
    font-size: 0.8rem;
  }
  .inspiration {
    gap: 0 0.6rem;
    margin-inline: auto;
    width: fit-content;
    max-width: 100%;
    padding: 0 0.4rem;
  }
  .sample {
    font-size: 0.84rem;
  }
  .welcome__note {
    font-size: 0.78rem;
    margin-top: 0.25rem;
  }
  .is-welcome .composer__send[type='submit'] {
    min-width: 2.75rem;
    width: 2.75rem;
    height: 2.75rem;
    padding: 0;
    border-radius: 50%;
  }
  .scope-toggle {
    max-width: 48%;
    min-width: 0;
    padding: 0.3rem 0.55rem;
  }
  .is-welcome .composer__actions {
    gap: 0.3rem;
    padding-inline: 0.45rem;
  }
  .is-welcome .composer__count {
    white-space: nowrap;
    font-size: 0.68rem;
  }
  .is-welcome .composer__send[type='submit'] span {
    position: absolute;
    clip-path: inset(50%);
  }

  .chat-aside {
    grid-template-columns: 1fr;
  }

  .message-row--assistant {
    display: block;
  }
  .assistant-mark {
    float: left;
    width: 1.85rem;
    height: 1.85rem;
    margin-right: 0.55rem;
  }
  .assistant-mark :deep(.brand__mark) {
    width: 1.85rem;
    height: 1.85rem;
  }
  .assistant-meta {
    min-height: 1.85rem;
  }
  .answer-content {
    clear: both;
  }

  :global(#app .chat-workspace .chat-aside:not(.is-open)) {
    transform: translateY(100%);
  }

  :global(#app .chat-workspace .chat-aside) {
    top: auto;
    width: 100%;
    max-height: 75vh;
    border-radius: 1rem 1rem 0 0;
  }

  .composer-wrap {
    padding: 0.6rem 0.6rem max(0.6rem, env(safe-area-inset-bottom));
  }
}

@media (max-height: 920px) {
  .welcome h1 {
    margin-bottom: 1.1rem;
  }
  .is-welcome .composer__input {
    min-height: 3.25rem;
    padding-block: 0.65rem 0.4rem;
  }
}

@media (max-height: 760px) {
  .inspiration {
    margin-top: 0.2rem;
  }
  .topic-grid {
    padding: 0.3rem;
  }
  .topic-card {
    padding-inline: 0.45rem;
  }
}

@media (max-height: 660px), (max-width: 760px) and (max-height: 740px) {
  .campus-scene {
    width: min(82%, 29svh);
  }
  .welcome h1 {
    font-size: min(7.9vw, 5.5svh);
    margin-bottom: 0.7rem;
  }
  .is-welcome .composer__input {
    min-height: 3rem;
    padding-block: 0.5rem;
  }
  .topic-grid {
    gap: 0.15rem;
  }
  .topic-card {
    min-height: 2.25rem;
    padding-inline: 0.25rem;
  }
}

@media (max-height: 620px) {
  .chat-card:not(.is-welcome) .composer__input {
    min-height: 2.875rem;
    max-height: 20dvh;
    padding-block: 0.5rem;
  }

  .chat-card:not(.is-welcome) .composer__hint {
    display: none;
  }
}
.aside-citation-source {
  display: block;
  margin-top: 0.2rem;
  color: var(--muted);
  font-size: 0.7rem;
}

</style>
