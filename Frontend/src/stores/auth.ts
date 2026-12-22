import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import {
  AUTH_STORAGE_KEYS,
  apiPost,
  clearStoredAuth,
  getStoredToken,
} from '@/api/http'
import type { AuthUser, LoginResponse, UserRole } from '@/types/api'

const PREVIEW_KEY = 'campusqa.preview.role'
const previewAllowed = import.meta.env.DEV && import.meta.env.VITE_SCAFFOLD_PREVIEW === 'true'

function isAuthUser(value: unknown): value is AuthUser {
  if (typeof value !== 'object' || value === null) return false
  const user = value as Partial<AuthUser>
  return (
    typeof user.id === 'string' &&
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

  const isAuthenticated = computed(() => Boolean(user.value && (token.value || preview.value)))
  const isAdmin = computed(() => user.value?.role === 'admin')
  const isPreview = computed(() => preview.value)
  const previewEnabled = computed(() => previewAllowed)
  const homePath = computed(() => (isAdmin.value ? '/admin/docs' : '/chat'))

  function setSession(data: LoginResponse): void {
    if (!isAuthUser(data.user) || !data.accessToken) {
      throw new Error('登录响应格式不符合契约，无法建立会话。')
    }
    token.value = data.accessToken
    user.value = data.user
    preview.value = false
    try {
      globalThis.localStorage?.setItem(AUTH_STORAGE_KEYS.token, data.accessToken)
      globalThis.localStorage?.setItem(AUTH_STORAGE_KEYS.user, JSON.stringify(data.user))
      globalThis.sessionStorage?.removeItem(PREVIEW_KEY)
    } catch {
      // 持久化不可用时，保留内存中的会话。
    }
  }

  async function login(username: string, password: string): Promise<AuthUser> {
    const data = await apiPost<LoginResponse>(
      '/auth/login',
      { username, password },
      { auth: false },
    )
    setSession(data)
    return data.user
  }

  function clearSession(): void {
    token.value = null
    user.value = null
    preview.value = false
    clearStoredAuth()
    try {
      globalThis.sessionStorage?.removeItem(PREVIEW_KEY)
    } catch {
      // 忽略存储异常。
    }
  }

  function enterPreview(role: UserRole = 'user'): void {
    if (!previewAllowed) throw new Error('生产构建禁止使用预览会话。')
    token.value = null
    user.value = previewUser(role)
    preview.value = true
    clearStoredAuth()
    try {
      globalThis.sessionStorage?.setItem(PREVIEW_KEY, role)
    } catch {
      // 忽略存储异常。
    }
  }

  return {
    token,
    user,
    preview,
    isAuthenticated,
    isAdmin,
    isPreview,
    previewEnabled,
    homePath,
    setSession,
    login,
    clearSession,
    enterPreview,
  }
})
