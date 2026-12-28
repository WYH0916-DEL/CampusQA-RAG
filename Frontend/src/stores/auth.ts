import { computed, reactive, ref } from 'vue'
import { defineStore } from 'pinia'

import {
  AUTH_STORAGE_KEYS,
  ApiError,
  apiGet,
  apiPost,
  clearStoredAuth,
  getStoredToken,
  setActiveToken,
} from '@/api/http'
import { resetPreviewSessions } from '@/stores/previewChat'
import type { AuthUser, LoginResponse, UserRole } from '@/types/api'

const PREVIEW_KEY = 'campusqa.preview.role'
const previewAllowed = import.meta.env.DEV && import.meta.env.VITE_SCAFFOLD_PREVIEW === 'true'

function isAuthUser(value: unknown): value is AuthUser {
  if (typeof value !== 'object' || value === null) return false
  const user = value as Partial<AuthUser>
  return (
    typeof user.id === 'string' &&
    /^[1-9]\d{0,18}$/.test(user.id) &&
    (user.id.length < 19 || user.id <= '9223372036854775807') &&
    typeof user.username === 'string' &&
    typeof user.nickname === 'string' &&
    (user.role === 'user' || user.role === 'admin')
  )
}

function readStoredUser(): AuthUser | null {
  try {
    const raw = globalThis.localStorage?.getItem(AUTH_STORAGE_KEYS.user)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    return isAuthUser(parsed) ? parsed : null
  } catch {
    return null
  }
}

function readStoredToken(): string | null {
  try {
    return globalThis.localStorage?.getItem(AUTH_STORAGE_KEYS.token) ?? null
  } catch {
    return null
  }
}

function previewUser(role: UserRole): AuthUser {
  return {
    id: `preview-${role}`,
    username: `preview-${role}`,
    nickname: role === 'admin' ? '预览管理员' : '预览同学',
    role,
  }
}

function readPreviewRole(): UserRole | null {
  if (!previewAllowed) return null
  try {
    const value = globalThis.sessionStorage?.getItem(PREVIEW_KEY)
    return value === 'admin' || value === 'user' ? value : null
  } catch {
    return null
  }
}

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(getStoredToken())
  const storedUser = readStoredUser()
  const restoredPreview = readPreviewRole()
  const user = ref<AuthUser | null>(
    restoredPreview ? previewUser(restoredPreview) : token.value ? storedUser : null,
  )
  const preview = ref(Boolean(restoredPreview))
  const signingOut = ref(false)
  const expiredUserId = ref<string | null>(null)
  const consultationPath = ref('/chat')
  const drafts = reactive(new Map<string, string>())
  let draftOwner = user.value?.id ?? null
  let verifiedToken: string | null = null
  let recovery: Promise<void> | null = null
  let recoveryToken: string | null = null

  if (restoredPreview) {
    clearStoredAuth()
    token.value = null
  }

  const isAuthenticated = computed(() => Boolean(user.value && (token.value || preview.value)))
  const isAdmin = computed(() => user.value?.role === 'admin')
  const isPreview = computed(() => preview.value)
  const previewEnabled = computed(() => previewAllowed)
  const homePath = computed(() => (isAdmin.value ? '/admin/docs' : '/chat'))

  function setSession(data: LoginResponse): void {
    if (!isAuthUser(data?.user) || typeof data.accessToken !== 'string' || !data.accessToken) {
      throw new Error('登录响应格式不符合契约，无法建立会话。')
    }
    if (draftOwner !== data.user.id) drafts.clear()
    if ((user.value?.id ?? expiredUserId.value) !== data.user.id) consultationPath.value = '/chat'
    if (preview.value) resetPreviewSessions()
    draftOwner = data.user.id
    expiredUserId.value = null
    setActiveToken(data.accessToken)
    token.value = data.accessToken
    user.value = data.user
    preview.value = false
    verifiedToken = data.accessToken
    try {
      globalThis.localStorage?.setItem(AUTH_STORAGE_KEYS.token, data.accessToken)
      globalThis.localStorage?.setItem(AUTH_STORAGE_KEYS.user, JSON.stringify(data.user))
      globalThis.sessionStorage?.removeItem(PREVIEW_KEY)
    } catch {
      // 持久化不可用时，保留内存中的会话。
    }
  }

  async function login(username: string, password: string, attemptId?: string): Promise<AuthUser> {
    const data = await apiPost<LoginResponse>(
      '/auth/login',
      { username, password },
      { auth: false, headers: attemptId ? { 'X-Login-Attempt-Id': attemptId } : undefined },
    )
    setSession(data)
    return data.user
  }

  function clearSession(preserveDrafts = false): void {
    if (preview.value) resetPreviewSessions()
    if (!preserveDrafts) {
      drafts.clear()
      draftOwner = null
      expiredUserId.value = null
      consultationPath.value = '/chat'
    }
    token.value = null
    verifiedToken = null
    user.value = null
    preview.value = false
    clearStoredAuth()
    try {
      globalThis.sessionStorage?.removeItem(PREVIEW_KEY)
    } catch {
      // 忽略存储异常。
    }
  }

  function expireSession(): void {
    expiredUserId.value = user.value?.id ?? null
    clearSession(true)
  }

  function restoreSession(): Promise<void> {
    const current = token.value
    if (!current || current === verifiedToken || preview.value) return Promise.resolve()
    if (recovery && recoveryToken === current) return recovery

    const request = apiGet<AuthUser>('/auth/me', { notifyUnauthorized: false })
      .then((account) => {
        if (token.value !== current) return
        if (!isAuthUser(account)) throw new Error('账号信息格式不符合契约。')
        setSession({ accessToken: current, expiresIn: 28800, tokenType: 'Bearer', user: account })
      })
      .catch((error: unknown) => {
        if (token.value !== current) return
        if (error instanceof ApiError && error.status === 401 && error.code === 'AUTH_EXPIRED') {
          expireSession()
        } else {
          user.value = null
        }
      })
      .finally(() => {
        if (recovery === request) {
          recovery = null
          recoveryToken = null
        }
      })
    recovery = request
    recoveryToken = current
    return request
  }

  async function logout(): Promise<boolean> {
    if (signingOut.value) return false
    const current = token.value
    signingOut.value = true
    let serverRevoked = true
    try {
      if (current && !preview.value) {
        try {
          await apiPost('/auth/logout', undefined, { notifyUnauthorized: false })
        } catch (error) {
          if (!(error instanceof ApiError && error.status === 401 && error.code === 'AUTH_EXPIRED')) {
            serverRevoked = false
          }
        }
      }
      return serverRevoked
    } finally {
      if (token.value === current) clearSession()
      signingOut.value = false
    }
  }

  function getChatDraft(sessionId: string): string {
    return user.value?.id === draftOwner ? drafts.get(sessionId) ?? '' : ''
  }

  function setChatDraft(sessionId: string, value: string): void {
    if (!user.value || user.value.id !== draftOwner) return
    if (value) drafts.set(sessionId, value)
    else drafts.delete(sessionId)
  }

  function enterPreview(role: UserRole = 'user'): void {
    if (!previewAllowed) throw new Error('生产构建禁止使用预览会话。')
    clearSession()
    user.value = previewUser(role)
    draftOwner = user.value.id
    preview.value = true
    try {
      globalThis.sessionStorage?.setItem(PREVIEW_KEY, role)
    } catch {
      // 忽略存储异常。
    }
  }

  function syncStorageSession(storageKey: string | null): Promise<void> {
    if (preview.value) return Promise.resolve()
    if (storageKey !== null && storageKey !== AUTH_STORAGE_KEYS.token) return Promise.resolve()

    const storedToken = readStoredToken()
    if (!storedToken) {
      if (token.value) clearSession()
      return Promise.resolve()
    }
    if (storedToken === token.value) {
      return user.value ? Promise.resolve() : restoreSession()
    }

    const nextUser = readStoredUser()
    if (nextUser && draftOwner !== nextUser.id) drafts.clear()
    if (nextUser) draftOwner = nextUser.id
    expiredUserId.value = null
    setActiveToken(storedToken)
    token.value = storedToken
    user.value = nextUser
    verifiedToken = nextUser ? storedToken : null
    return nextUser ? Promise.resolve() : restoreSession()
  }

  return {
    token,
    user,
    preview,
    signingOut,
    expiredUserId,
    consultationPath,
    isAuthenticated,
    isAdmin,
    isPreview,
    previewEnabled,
    homePath,
    setSession,
    login,
    clearSession,
    expireSession,
    restoreSession,
    logout,
    getChatDraft,
    setChatDraft,
    enterPreview,
    syncStorageSession,
  }
})
