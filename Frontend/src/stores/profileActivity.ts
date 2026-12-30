import { computed, reactive, ref, watch } from 'vue'
import { defineStore } from 'pinia'

import { collectPages } from '@/api/collectPages'
import { ApiError, apiGet } from '@/api/http'
import type { ApiViewState } from '@/composables/useApiData'
import { useAuthStore } from '@/stores/auth'
import { normalizeApiError } from '@/utils/errors'

export interface ProfileCorrectionRecord {
  id: string
  messageId: string
  statusRaw: string
  statusLabel: string
  updatedAt: string
  reply: string | null
}

const CORRECTION_STATUS_LABELS: Record<string, string> = {
  pending: '待审核',
  review: '待审核',
  accepted: '已采纳',
  rejected: '已驳回',
}

const PENDING_RECEIPT_LABEL = '已提交 · 待审核'
const HANDLED_RECEIPT_LABEL = '已回复'

function initialState(): ApiViewState {
  return {
    loading: false,
    error: null,
    errorCode: null,
    notImplemented: false,
    requestId: null,
    status: null,
    rawError: undefined,
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function readTotal(payload: unknown): number {
  if (!isRecord(payload) || typeof payload.total !== 'number') return 0
  return Number.isInteger(payload.total) && payload.total >= 0 ? payload.total : 0
}

function readCorrection(item: unknown): ProfileCorrectionRecord | null {
  if (!isRecord(item)) return null
  const id = String(item.id ?? '')
  const messageId = String(item.messageId ?? '')
  if (!id || !messageId) return null
  const statusRaw = typeof item.status === 'string' ? item.status : 'pending'
  return {
    id,
    messageId,
    statusRaw,
    statusLabel: CORRECTION_STATUS_LABELS[statusRaw] ?? statusRaw,
    updatedAt: typeof item.updatedAt === 'string' ? item.updatedAt : '',
    reply: typeof item.reply === 'string' && item.reply.trim() ? item.reply : null,
  }
}

function errorState(error: unknown): Pick<
  ApiViewState,
  'error' | 'errorCode' | 'notImplemented' | 'requestId' | 'status' | 'rawError'
> {
  const info = normalizeApiError(error)
  return {
    error: info.kind === 'todo' ? null : info.message,
    errorCode: error instanceof ApiError ? error.code : info.code,
    notImplemented: info.kind === 'todo',
    requestId: error instanceof ApiError ? error.requestId : null,
    status: error instanceof ApiError ? error.status : null,
    rawError: error,
  }
}

export const useProfileActivityStore = defineStore('profileActivity', () => {
  const auth = useAuthStore()
  const unreadTotal = ref(0)
  const corrections = ref<ProfileCorrectionRecord[]>([])
  const correctionsState = reactive<ApiViewState>(initialState())
  const unreadState = reactive<ApiViewState>(initialState())
  const pendingOverrides = ref<Record<string, true>>({})
  let generation = 0
  let unreadRequest = 0
  let correctionRequest = 0
  let unreadLoadedOwner: string | null = null
  let correctionsLoadedOwner: string | null = null
  let unreadPromise: Promise<void> | null = null
  let correctionsPromise: Promise<void> | null = null

  function resetState(): void {
    generation += 1
    unreadRequest += 1
    correctionRequest += 1
    unreadTotal.value = 0
    corrections.value = []
    pendingOverrides.value = {}
    unreadLoadedOwner = null
    correctionsLoadedOwner = null
    unreadPromise = null
    correctionsPromise = null
    Object.assign(unreadState, initialState())
    Object.assign(correctionsState, initialState())
  }

  watch(
    [() => auth.user?.id, () => auth.isPreview],
    () => resetState(),
    { flush: 'sync' },
  )

  const receiptsByMessageId = computed<Record<string, string>>(() => {
    const receipts: Record<string, string> = {}
    for (const record of corrections.value) {
      if (receipts[record.messageId]) continue
      if (record.statusRaw === 'pending' || record.statusRaw === 'review') {
        receipts[record.messageId] = PENDING_RECEIPT_LABEL
      } else if (record.statusRaw === 'accepted' || record.statusRaw === 'rejected') {
        receipts[record.messageId] = HANDLED_RECEIPT_LABEL
      }
    }
    return receipts
  })

  function receiptFor(messageId: string): string | null {
    return (
      (pendingOverrides.value[messageId] ? PENDING_RECEIPT_LABEL : null) ??
      receiptsByMessageId.value[messageId] ??
      null
    )
  }

  function owner(): string | null {
    return auth.isPreview ? null : (auth.user?.id ?? null)
  }

  async function ensureUnread(force = false): Promise<void> {
    const requestOwner = owner()
    if (!requestOwner || (!force && unreadLoadedOwner === requestOwner)) return
    if (!force && unreadPromise) return unreadPromise

    const request = ++unreadRequest
    const requestGeneration = generation
    unreadState.loading = true
    unreadState.error = null
    unreadState.errorCode = null
    unreadState.notImplemented = false
    unreadState.requestId = null
    unreadState.status = null
    unreadState.rawError = undefined
    const promise = apiGet<unknown>('/notifications?unreadOnly=true&page=1&pageSize=1')
      .then((payload) => {
        if (request !== unreadRequest || requestGeneration !== generation) return
        unreadTotal.value = readTotal(payload)
        unreadLoadedOwner = requestOwner
      })
      .catch((error: unknown) => {
        if (request !== unreadRequest || requestGeneration !== generation) throw error
        Object.assign(unreadState, errorState(error))
        throw error
      })
      .finally(() => {
        if (request === unreadRequest) {
          unreadState.loading = false
          unreadPromise = null
        }
      })
    unreadPromise = promise
    return promise
  }

  async function ensureCorrections(force = false): Promise<void> {
    const requestOwner = owner()
    if (!requestOwner || (!force && correctionsLoadedOwner === requestOwner)) return
    if (!force && correctionsPromise) return correctionsPromise

    const request = ++correctionRequest
    const requestGeneration = generation
    correctionsState.loading = true
    correctionsState.error = null
    correctionsState.errorCode = null
    correctionsState.notImplemented = false
    correctionsState.requestId = null
    correctionsState.status = null
    correctionsState.rawError = undefined
    const promise = collectPages('/profile/corrections', 100, () => request === correctionRequest && requestGeneration === generation)
      .then((payload) => {
        if (request !== correctionRequest || requestGeneration !== generation) return
        const records = payload
          .map(readCorrection)
          .filter((record): record is ProfileCorrectionRecord => record !== null)
        corrections.value = records
        correctionsLoadedOwner = requestOwner
        const receivedIds = new Set(records.map((record) => record.messageId))
        pendingOverrides.value = Object.fromEntries(
          Object.entries(pendingOverrides.value).filter(([messageId]) => !receivedIds.has(messageId)),
        )
      })
      .catch((error: unknown) => {
        if (request !== correctionRequest || requestGeneration !== generation) throw error
        Object.assign(correctionsState, errorState(error))
        throw error
      })
      .finally(() => {
        if (request === correctionRequest) {
          correctionsState.loading = false
          correctionsPromise = null
        }
      })
    correctionsPromise = promise
    return promise
  }

  function markPending(messageId: string): void {
    if (!owner()) return
    pendingOverrides.value = { ...pendingOverrides.value, [messageId]: true }
  }

  function setUnreadTotal(total: number): void {
    if (!owner() || !Number.isInteger(total) || total < 0) return
    unreadRequest++
    unreadPromise = null
    Object.assign(unreadState, initialState())
    unreadTotal.value = total
    unreadLoadedOwner = owner()
  }

  function refreshUnread(): Promise<void> {
    return ensureUnread(true)
  }

  return {
    unreadTotal,
    unreadState,
    corrections,
    correctionsState,
    receiptFor,
    ensureUnread,
    ensureCorrections,
    markPending,
    setUnreadTotal,
    refreshUnread,
  }
})
