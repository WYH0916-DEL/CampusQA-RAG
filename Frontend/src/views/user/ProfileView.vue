<script setup lang="ts">
import { campusTime } from '@/utils/campusTime'
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { ApiError, apiGet, apiPatch, apiPost, apiUrl, authenticatedSignal } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_PROFILE } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { useProfileActivityStore } from '@/stores/profileActivity'
import type { PreviewProfile } from '@/types/domain'
import { notifyApiError } from '@/utils/feedback'
import { createUuid } from '@/utils/uuid'

interface NotificationItem {
  id: string
  kind: 'correction_result'
  correctionId: string | null
  summary: string
  createdAt: string
  readAt: string | null
}

type ProfileIdentity = 'undergraduate' | 'graduate' | 'staff' | 'unset'

interface ProfileViewModel extends PreviewProfile {
  identity: ProfileIdentity
  avatarUrl: string | null
}

interface CorrectionRecord {
  id: string
  messageId: string
  statusRaw: string
  statusLabel: string
  updatedAt: string
  reply: string | null
}

const IDENTITY_LABELS: Record<ProfileIdentity, string> = {
  undergraduate: '本科生',
  graduate: '研究生',
  staff: '教职工',
  unset: '其他',
}
const identityOptions: Array<{ value: ProfileIdentity; label: string }> = (
  ['undergraduate', 'graduate', 'staff', 'unset'] as const
).map((value) => ({ value, label: IDENTITY_LABELS[value] }))
function normalizeIdentity(raw: unknown): ProfileIdentity {
  return raw === 'undergraduate' || raw === 'graduate' || raw === 'staff' || raw === 'unset'
    ? raw
    : 'unset'
}

const auth = useAuthStore()
const profileActivity = useProfileActivityStore()
const fileInput = ref<HTMLInputElement | null>(null)
const saving = ref(false)
const uploading = ref(false)
const markBusyId = ref<string | null>(null)
const unreadOnly = ref(false)
const highlightedCorrectionId = ref<string | null>(null)
const locateHint = ref('')

const previewCorrections: CorrectionRecord[] = [
  {
    id: 'corr-preview-01',
    messageId: '88001',
    statusRaw: 'pending',
    statusLabel: '待审核',
    updatedAt: '2026-12-20 14:20',
    reply: null,
  },
]
const previewNotifications: NotificationItem[] = [
  {
    id: 'note-preview-01',
    kind: 'correction_result',
    correctionId: 'corr-preview-01',
    summary: '示例通知：你提交的补充依据已受理，处理结果会在这里通知你。',
    createdAt: '2026-12-20 14:22',
    readAt: null,
  },
]

const profileData = useApiData<ProfileViewModel>(async () => {
  if (auth.isPreview) return { ...PREVIEW_PROFILE, identity: 'undergraduate', avatarUrl: null }
  const payload = await apiGet<unknown>('/profile')
  const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
  const identity = normalizeIdentity(record.identity)
  return {
    nickname: typeof record.nickname === 'string' ? record.nickname : (auth.user?.nickname ?? ''),
    username: typeof record.username === 'string' ? record.username : (auth.user?.username ?? ''),
    identity,
    identityLabel: IDENTITY_LABELS[identity],
    studentNo: '—',
    department: '—',
    email: '—',
    notifications: record.notifyEnabled !== false,
    avatarUrl: typeof record.avatarUrl === 'string' && record.avatarUrl ? record.avatarUrl : null,
  }
})

const { state, data, reload } = profileData

const correctionsData = useApiData<CorrectionRecord[]>(async () => {
  if (auth.isPreview) return previewCorrections
  await profileActivity.ensureCorrections(true)
  return profileActivity.corrections
})

const noticePage = ref(1)
const noticeSize = 20
const noticeTotal = ref(0)
let noticeRequest = 0
const notificationsData = useApiData<NotificationItem[]>(async () => {
  const request = ++noticeRequest
  const owner = auth.user?.id
  if (auth.isPreview) {
    return previewNotifications
      .filter((item) => !unreadOnly.value || item.readAt === null)
      .map((item) => ({ ...item }))
  }
  const query = unreadOnly.value ? 'unreadOnly=true&' : ''
  const payload = await apiGet<{ total?: number }>(`/notifications?${query}page=${noticePage.value}&pageSize=${noticeSize}`)
  if (request !== noticeRequest || owner !== auth.user?.id) return []
  const items = extractItems<Record<string, unknown>>(payload)
  noticeTotal.value = payload.total ?? items.length
  if (unreadOnly.value) profileActivity.setUnreadTotal(noticeTotal.value)
  return items.map((item) => ({
    id: String(item.id ?? ''),
    kind: 'correction_result' as const,
    correctionId:
      item.correctionId !== null && item.correctionId !== undefined
        ? String(item.correctionId)
        : null,
    summary: typeof item.summary === 'string' ? item.summary : '',
    createdAt: String(item.createdAt ?? ''),
    readAt: typeof item.readAt === 'string' && item.readAt ? item.readAt : null,
  }))
})

const unreadCount = computed(() => {
  if (!auth.isPreview && noticeTotal.value > noticeSize) return profileActivity.unreadTotal
  return (notificationsData.data.value ?? []).filter((item) => item.readAt === null).length
})

const form = reactive<{
  nickname: string
  identity: ProfileIdentity
  notifications: boolean
}>({
  nickname: '',
  identity: 'unset',
  notifications: true,
})

watch(
  data,
  (value, previous) => {
    if (!value) return
    if (previous && uploading.value && !saving.value) return
    form.nickname = value.nickname
    form.identity = value.identity
    form.notifications = value.notifications
  },
  { immediate: true },
)

const isDirty = computed(() => {
  const current = data.value
  return current
    ? form.nickname.trim() !== current.nickname ||
        form.identity !== current.identity ||
        form.notifications !== current.notifications
    : false
})

const nicknameCodePointLength = computed(() => Array.from(form.nickname.trim()).length)

const avatarInitial = computed(() => (data.value?.nickname || '同').trim().slice(0, 1) || '同')
const avatarImageSrc = ref<string | null>(null)
let avatarLoadSeq = 0
let avatarAttempt: { signature: string; key: string } | undefined
let avatarInProgressCount = 0
const AVATAR_IN_PROGRESS_LIMIT = 3

/** 只允许同源 /api/ 相对路径，拒绝外部 http(s):// 或协议相对地址，防止 Bearer Token 外带。 */
function resolveAvatarFetchUrl(path: string): string | null {
  const trimmed = path.trim()
  if (!trimmed.startsWith('/api/') || trimmed.startsWith('//') || trimmed.includes('\\')) return null
  const base = new URL(apiUrl('/'), window.location.origin)
  return `${base.origin}${trimmed}`
}

function arrayBufferToDataUrl(buffer: ArrayBuffer, mime: string): string {
  const bytes = new Uint8Array(buffer)
  const parts: string[] = []
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    parts.push(String.fromCharCode(...bytes.subarray(offset, offset + 0x8000)))
  }
  return `data:${mime};base64,${btoa(parts.join(''))}`
}

/** 受控头像须带 Bearer 读取（05 册）；每次加载先清空旧图，失败或切号回退昵称首字。 */
async function loadAvatarImage(url: string | null): Promise<void> {
  const seq = ++avatarLoadSeq
  avatarImageSrc.value = null
  if (!url || auth.isPreview) return
  const token = auth.token
  const fetchUrl = resolveAvatarFetchUrl(url)
  if (!token || !fetchUrl) return
  try {
    const response = await fetch(fetchUrl, {
      headers: { Authorization: `Bearer ${token}`, Accept: 'image/*' },
      signal: authenticatedSignal(),
    })
    if (!response.ok || seq !== avatarLoadSeq) return
    const mime = response.headers.get('content-type') || 'image/png'
    const dataUrl = arrayBufferToDataUrl(await response.arrayBuffer(), mime)
    if (seq === avatarLoadSeq) avatarImageSrc.value = dataUrl
  } catch {
    // 切号取消或网络异常时保持昵称首字兜底，不打断页面。
  }
}

function onAvatarImgError(): void {
  avatarImageSrc.value = null
}

watch(
  () => data.value?.avatarUrl ?? null,
  (url) => {
    void loadAvatarImage(url)
  },
)

watch(
  () => auth.token,
  (next, prev) => {
    // token 变化（切号/登出）立即丢弃旧头像显示并按新 token 重拉资料，绝不串号。
    avatarLoadSeq++
    avatarImageSrc.value = null
    if (next && next !== prev && !auth.isPreview) void reload()
  },
)

onBeforeUnmount(() => {
  avatarLoadSeq++
})

function uploadMayHaveStarted(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    (error.status === 0 || error.status >= 500 || error.code === 'IN_PROGRESS')
  )
}

function resetForm(): void {
  if (!data.value) return
  form.nickname = data.value.nickname
  form.identity = data.value.identity
  form.notifications = data.value.notifications
}

async function saveProfile(): Promise<void> {
  if (!data.value || saving.value) return
  const nickname = form.nickname.trim()
  const nicknameLength = Array.from(nickname).length
  if (nicknameLength < 2 || nicknameLength > 20) {
    ElMessage.warning('昵称长度需为 2～20 字')
    return
  }
  const identity = form.identity
  if (auth.isPreview) {
    data.value = {
      ...data.value,
      nickname,
      identity,
      identityLabel: IDENTITY_LABELS[identity],
      notifications: form.notifications,
    }
    ElMessage.success('个人资料已在本地预览中更新')
    return
  }
  const changes: Partial<{ nickname: string; identity: ProfileIdentity; notifyEnabled: boolean }> =
    {}
  if (nickname !== data.value.nickname) changes.nickname = nickname
  if (identity !== data.value.identity) changes.identity = identity
  if (form.notifications !== data.value.notifications) changes.notifyEnabled = form.notifications
  if (Object.keys(changes).length === 0) return
  saving.value = true
  try {
    await apiPatch('/profile', changes)
    await reload()
    ElMessage.success('个人资料已保存')
  } catch (error) {
    notifyApiError(error, '保存个人资料')
  } finally {
    saving.value = false
  }
}

function chooseAvatar(): void {
  fileInput.value?.click()
}

async function onAvatarChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
    ElMessage.warning('头像仅支持 JPG、PNG 或 WebP')
    return
  }
  if (file.size > 2 * 1024 * 1024) {
    ElMessage.warning('头像文件不能超过 2 MB')
    return
  }
  if (auth.isPreview) {
    ElMessage.info('以上传校验通过。预览模式不会真正上传文件。')
    return
  }
  if (uploading.value) return
  uploading.value = true
  const signature = JSON.stringify([file.name, file.size, file.lastModified, file.type])
  if (avatarAttempt?.signature !== signature) {
    avatarAttempt = { signature, key: createUuid() }
    avatarInProgressCount = 0
  }
  const idempotencyKey = avatarAttempt.key
  try {
    const formData = new FormData()
    formData.append('file', file)
    const uploaded = await apiPost<unknown>('/profile/avatar', formData, {
      headers: { 'Idempotency-Key': idempotencyKey },
    })
    avatarAttempt = undefined
    avatarInProgressCount = 0
    ElMessage.success('头像已更新')
    await reload()
    const uploadedUrl =
      uploaded &&
      typeof uploaded === 'object' &&
      typeof (uploaded as { avatarUrl?: unknown }).avatarUrl === 'string'
        ? (uploaded as { avatarUrl: string }).avatarUrl
        : null
    // 即使同扩展名导致 avatarUrl 字符串不变，也强制拉取最新图片。
    await loadAvatarImage(data.value?.avatarUrl || uploadedUrl)
  } catch (error) {
    // 网络/5xx/处理中重试复用同一幂等键；明确 4xx（413/415 等）后重置。
    if (!uploadMayHaveStarted(error)) avatarAttempt = undefined
    if (!(error instanceof ApiError && error.code === 'IN_PROGRESS')) {
      avatarInProgressCount = 0
      notifyApiError(error, '上传头像')
      return
    }
    avatarInProgressCount += 1
    if (avatarInProgressCount < AVATAR_IN_PROGRESS_LIMIT) {
      notifyApiError(error, '上传头像')
      return
    }
    // 连续 IN_PROGRESS 达阈值：停止自动复用同一键，改拉 GET /profile 核对服务端是否已更新头像。
    avatarAttempt = undefined
    avatarInProgressCount = 0
    const previousAvatarUrl = data.value?.avatarUrl ?? null
    try {
      await reload()
    } catch {
      // reload 失败不掩盖处理中提示，下面按当前已知头像状态给出引导。
    }
    const currentAvatarUrl = data.value?.avatarUrl ?? null
    if (currentAvatarUrl && currentAvatarUrl !== previousAvatarUrl) {
      ElMessage.success('头像已由服务端处理完成，已同步最新头像')
      await loadAvatarImage(currentAvatarUrl)
    } else {
      ElMessage.warning('头像仍在处理中，已暂停自动重试；请稍后刷新页面核对头像，或稍后重新选择文件上传')
    }
  } finally {
    uploading.value = false
  }
}

function showNotices(page: number): void {
  noticePage.value = page
  void notificationsData.reload()
}

function setUnreadFilter(value: boolean): void {
  if (unreadOnly.value === value) return
  unreadOnly.value = value
  showNotices(1)
}

function focusNotification(item: NotificationItem): void {
  highlightedCorrectionId.value = item.correctionId
  if (!item.correctionId) {
    locateHint.value = '关联纠错已到期清理或暂不可定位，通知摘要已保留在上方。'
    return
  }
  const target = (correctionsData.data.value ?? []).find((row) => row.id === item.correctionId)
  if (!target) {
    locateHint.value = '对应纠错不在当前已加载列表中，请在下方“我的纠错记录”核对处理状态。'
    return
  }
  locateHint.value = '已高亮对应的纠错记录。'
  const el = document.getElementById(`correction-${item.correctionId}`)
  el?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
}

async function markRead(item: NotificationItem): Promise<void> {
  if (item.readAt !== null || markBusyId.value !== null) return
  if (auth.isPreview) {
    item.readAt = '2026-12-20T14:30:00+08:00'
    notificationsData.data.value = [...(notificationsData.data.value ?? [])]
    ElMessage.success('已在本地预览中标记为已读')
    return
  }
  markBusyId.value = item.id
  try {
    const updated = await apiPatch<Record<string, unknown>>(`/notifications/${item.id}`, {
      read: true,
    })
    item.readAt =
      typeof updated?.readAt === 'string' && updated.readAt ? updated.readAt : item.createdAt
    notificationsData.data.value = [...(notificationsData.data.value ?? [])]
    if (unreadOnly.value) {
      if (noticePage.value > 1 && notificationsData.data.value.length === 1) noticePage.value--
      await notificationsData.reload()
    } else {
      void profileActivity.refreshUnread().catch(() => undefined)
    }
  } catch (error) {
    notifyApiError(error, '标记通知已读')
  } finally {
    markBusyId.value = null
  }
}

function correctionTone(status: string): 'ok' | 'warn' | 'neutral' {
  if (status.includes('采纳') || status.includes('完成') || status.includes('已处理')) return 'ok'
  if (status.includes('驳回')) return 'neutral'
  return 'warn'
}
</script>

<template>
  <div class="profile-page">
    <PageHeader
      eyebrow="Your CampusQA account"
      title="个人中心"
      description="管理你的称呼与咨询偏好，查看纠错处理进度和站内通知。"
    />

    <div class="profile-grid">
      <aside class="profile-side">
        <section class="identity-card panel">
          <div class="identity-card__top">
            <span class="avatar">
              <img
                v-if="avatarImageSrc"
                :src="avatarImageSrc"
                class="avatar__img"
                alt="个人头像"
                @error="onAvatarImgError"
              />
              <template v-else>{{ avatarInitial }}</template>
            </span>
            <div>
              <h2>{{ data?.nickname || auth.user?.nickname || '同学' }}</h2>
              <p>@{{ data?.username || auth.user?.username || '—' }}</p>
            </div>
          </div>
          <dl class="identity-facts">
            <div>
              <dt>咨询身份</dt>
              <dd>{{ data?.identityLabel || '—' }}</dd>
            </div>
            <div>
              <dt>院系 / 部门</dt>
              <dd>{{ data?.department || '—' }}</dd>
            </div>
            <div>
              <dt>学号</dt>
              <dd>{{ data?.studentNo || '—' }}</dd>
            </div>
          </dl>
          <button
            type="button"
            class="btn btn-soft btn-sm btn-block"
            :disabled="uploading"
            @click="chooseAvatar"
          >
            <AppIcon name="upload" :size="15" />
            {{ uploading ? '上传中…' : '更换头像' }}
          </button>
          <input
            ref="fileInput"
            class="sr-only"
            type="file"
            accept="image/jpeg,image/png,image/webp"
            @change="onAvatarChange"
          />
          <p class="avatar-hint">
            JPG / PNG / WebP，不超过 2 MB。{{ auth.isPreview ? '预览模式不会上传文件。' : '' }}
          </p>
        </section>

        <section class="privacy-note">
          <AppIcon name="shield" :size="17" />
          <div>
            <strong>你的资料边界</strong>
            <p>
              昵称、身份与通知偏好仅用于个人化和咨询范围判断；普通用户不能自行修改账号、角色或权限。
            </p>
          </div>
        </section>
      </aside>

      <div class="profile-main">
        <ApiState
          :state="state"
          :api-ids="['API-019']"
          hint="个人资料暂时无法加载，请重试。"
          @retry="reload"
        >
          <section class="panel panel-pad">
            <div class="section-head">
              <div>
                <span class="eyebrow">Basic information</span>
                <h2>基本资料与偏好</h2>
              </div>
              <StatusChip
                :label="isDirty ? '有未保存修改' : '已同步'"
                :tone="isDirty ? 'warn' : 'neutral'"
              />
            </div>
            <form class="form-grid profile-form" @submit.prevent="saveProfile">
              <label class="field">
                <span>昵称</span>
                <input
                  v-model="form.nickname"
                  class="input"
                  type="text"
                  placeholder="2～20 字称呼"
                />
                <small
                  >按字符计 2～20 字（支持 emoji，不计首尾空格），当前
                  {{ nicknameCodePointLength }} 字。</small
                >
              </label>
              <label class="field">
                <span>咨询身份</span>
                <select v-model="form.identity" class="select" aria-label="咨询身份">
                  <option
                    v-for="identity in identityOptions"
                    :key="identity.value"
                    :value="identity.value"
                  >
                    {{ identity.label }}
                  </option>
                </select>
                <small>身份只影响可咨询范围，不代表账号权限。</small>
              </label>
              <label class="field field--full">
                <span>账号</span>
                <input class="input" type="text" :value="data?.username || ''" disabled />
                <small>账号与角色由管理员维护，不能在个人中心修改。</small>
              </label>
              <div class="field field--full switch-field">
                <div>
                  <span>站内通知</span>
                  <small>接收纠错审核结果和系统通知；不会用于营销推送。</small>
                </div>
                <button
                  type="button"
                  class="switch"
                  :class="{ 'is-on': form.notifications }"
                  role="switch"
                  :aria-checked="form.notifications"
                  aria-label="站内通知"
                  @click="form.notifications = !form.notifications"
                >
                  <span></span>
                </button>
              </div>
            </form>
            <div class="form-actions">
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="!isDirty"
                @click="resetForm"
              >
                放弃修改
              </button>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="!isDirty || saving"
                @click="saveProfile"
              >
                <AppIcon name="check" :size="15" />
                {{ saving ? '保存中…' : '保存修改' }}
              </button>
            </div>
          </section>
        </ApiState>

        <div class="records-grid">
          <section class="panel record-panel">
            <div class="section-head section-head--compact">
              <div>
                <span class="eyebrow">Notifications</span>
                <h2>站内通知</h2>
              </div>
              <StatusChip
                v-if="unreadCount > 0"
                :label="`${unreadCount} 条未读`"
                tone="gold"
              />
            </div>
            <div class="filter-tabs" role="group" aria-label="通知筛选">
              <button
                type="button"
                class="filter-tab"
                :class="{ 'is-active': !unreadOnly }"
                :aria-pressed="!unreadOnly"
                @click="setUnreadFilter(false)"
              >
                全部
              </button>
              <button
                type="button"
                class="filter-tab"
                :class="{ 'is-active': unreadOnly }"
                :aria-pressed="unreadOnly"
                @click="setUnreadFilter(true)"
              >
                仅看未读
              </button>
            </div>
            <ApiState
              :state="notificationsData.state"
              :api-ids="['API-023']"
              hint="通知暂时无法加载，请重试。"
              @retry="notificationsData.reload"
            >
              <ul v-if="notificationsData.data.value?.length" class="record-list">
                <li
                  v-for="item in notificationsData.data.value"
                  :key="item.id"
                  class="notification-item"
                  :class="{ 'is-unread': item.readAt === null }"
                >
                  <span class="notification-dot"></span>
                  <div class="notification-copy">
                    <button
                      type="button"
                      class="notification-open"
                      :data-test="`open-notification-${item.id}`"
                      @click="focusNotification(item)"
                    >
                      <strong>{{ item.summary }}</strong>
                      <p v-if="item.correctionId" class="notification-locate-note">
                        纠错处理结果 · 点击定位下方对应记录
                      </p>
                      <time>{{ campusTime(item.createdAt) }}</time>
                    </button>
                  </div>
                  <button
                    v-if="item.readAt === null"
                    type="button"
                    class="text-button mark-read-btn"
                    :disabled="markBusyId !== null"
                    @click="markRead(item)"
                  >
                    {{ markBusyId === item.id ? '标记中…' : '标为已读' }}
                  </button>
                </li>
              </ul>
              <div v-else class="mini-empty">
                <AppIcon name="bell" :size="22" class="icon-fallback" />
                <p>{{ unreadOnly ? '没有未读通知。' : '暂时没有通知。' }}</p>
              </div>
              <nav v-if="noticeTotal > noticeSize" class="filter-tabs" aria-label="通知分页">
                <button type="button" class="filter-tab" :disabled="noticePage === 1" @click="showNotices(noticePage - 1)">上一页</button>
                {{ noticePage }} / {{ Math.ceil(noticeTotal / noticeSize) }}
                <button type="button" class="filter-tab" :disabled="noticePage * noticeSize >= noticeTotal" @click="showNotices(noticePage + 1)">下一页</button>
              </nav>
            </ApiState>
          </section>

          <section class="panel record-panel">
            <div class="section-head section-head--compact">
              <div>
                <span class="eyebrow">Your feedback</span>
                <h2>我的纠错记录</h2>
              </div>
            </div>
            <ApiState
              :state="correctionsData.state"
              :api-ids="['API-022']"
              hint="纠错记录暂时无法加载，请重试。"
              @retry="correctionsData.reload"
            >
              <p v-if="locateHint" class="locate-hint" role="status">{{ locateHint }}</p>
              <ul v-if="correctionsData.data.value?.length" class="record-list">
                <li
                  v-for="item in correctionsData.data.value"
                  :id="`correction-${item.id}`"
                  :key="item.id"
                  class="correction-item"
                  :class="{ 'is-highlighted': highlightedCorrectionId === item.id }"
                >
                  <div class="correction-head">
                    <StatusChip
                      :label="item.statusLabel"
                      :tone="correctionTone(item.statusLabel)"
                    />
                    <time>{{ campusTime(item.updatedAt) }}</time>
                  </div>
                  <p v-if="!item.reply && item.statusLabel === '待审核'" class="correction-pending-note">
                    正在等待工作人员核对，处理回复会更新在这里。
                  </p>
                  <div v-if="item.reply" class="correction-reply">
                    <strong>处理回复</strong>
                    <span>{{ item.reply }}</span>
                  </div>
                </li>
              </ul>
              <div v-else class="mini-empty">
                <AppIcon name="flag" :size="22" />
                <p>你还没有提交过纠错或补充依据。</p>
              </div>
            </ApiState>
          </section>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.profile-page {
  animation: rise-in 0.35s ease both;
}

.profile-grid {
  display: grid;
  grid-template-columns: 17rem minmax(0, 1fr);
  gap: 1rem;
  align-items: start;
}

.profile-side {
  display: grid;
  gap: 0.8rem;
}

.identity-card {
  padding: 1.2rem;
  text-align: center;
}

.identity-card__top {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.55rem;
}

.avatar {
  display: grid;
  place-items: center;
  width: 4.4rem;
  height: 4.4rem;
  overflow: hidden;
  border: 3px solid white;
  border-radius: 50%;
  color: #fffdf5;
  background: var(--accent);
  font-family: var(--font-display);
  font-size: 1.55rem;
  font-weight: 700;
  box-shadow: 0 5px 15px rgb(23 79 162 / 18%);
}

.avatar__img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.identity-card h2 {
  margin: 0;
  font-size: 1.08rem;
}

.identity-card__top p {
  margin: 0.15rem 0 0;
  color: var(--muted);
  font-size: 0.74rem;
}

.identity-facts {
  display: grid;
  gap: 0.5rem;
  margin: 1.1rem 0;
  padding: 0.8rem 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
  text-align: left;
}

.identity-facts div {
  display: flex;
  justify-content: space-between;
  gap: 0.8rem;
  font-size: 0.76rem;
}

.identity-facts dt {
  color: var(--muted);
}

.identity-facts dd {
  margin: 0;
  color: var(--ink-soft);
  text-align: right;
}

.avatar-hint {
  margin: 0.55rem 0 0;
  color: var(--muted);
  font-size: 0.65rem;
  line-height: 1.55;
}

.privacy-note {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.85rem;
  border: 1px solid var(--line);
  border-radius: 12px;
  color: var(--forest);
  background: var(--surface-soft);
  font-size: 0.71rem;
  line-height: 1.65;
}

.privacy-note > :deep(svg) {
  flex: none;
  margin-top: 0.1rem;
}

.privacy-note strong {
  display: block;
  font-size: 0.76rem;
}

.privacy-note p {
  margin: 0.18rem 0 0;
  color: var(--ink-soft);
}

.profile-main {
  display: grid;
  gap: 0.9rem;
}

.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 1rem;
}

.section-head--compact {
  margin-bottom: 0.75rem;
}

.section-head .eyebrow {
  margin-bottom: 0.18rem;
  font-size: 0.61rem;
}

.section-head h2 {
  margin: 0;
  font-size: 1.06rem;
}

.profile-form {
  margin-bottom: 1rem;
}

.field small {
  color: var(--muted);
  font-size: 0.66rem;
  line-height: 1.5;
}

.field--full {
  grid-column: 1 / -1;
}

.switch-field {
  display: flex;
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.7rem 0.85rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: var(--surface-soft);
}

.switch-field > div {
  display: flex;
  flex-direction: column;
  gap: 0.15rem;
}

.switch-field span {
  font-size: 0.8rem;
  font-weight: 600;
}

.switch {
  position: relative;
  flex: none;
  width: 2.55rem;
  height: 1.45rem;
  padding: 0.15rem;
  border-radius: 99px;
  background: #c8c4b8;
  transition: background 0.16s ease;
}

.switch span {
  display: block;
  width: 1.15rem;
  height: 1.15rem;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 4px rgb(0 0 0 / 20%);
  transition: transform 0.16s ease;
}

.switch.is-on {
  background: var(--forest);
}

.switch.is-on span {
  transform: translateX(1.08rem);
}

.form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 0.45rem;
  padding-top: 0.8rem;
  border-top: 1px solid var(--line);
}

.records-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.9rem;
  align-items: start;
}

.record-panel {
  padding: 1rem;
}

.record-list {
  display: grid;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}

.notification-item {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.7rem 0;
  border-top: 1px solid #eee7db;
}

.notification-item:first-child {
  border-top: 0;
  padding-top: 0;
}

.notification-dot {
  flex: none;
  width: 0.42rem;
  height: 0.42rem;
  margin-top: 0.35rem;
  border-radius: 50%;
  background: #d5cfc2;
}

.notification-item.is-unread .notification-dot {
  background: var(--gold);
  box-shadow: 0 0 0 3px rgb(176 138 74 / 14%);
}

.notification-copy {
  flex: 1;
  min-width: 0;
}

.notification-open {
  width: 100%;
  padding: 0;
  border: 0;
  background: none;
  text-align: left;
  cursor: pointer;
}

.filter-tabs {
  display: inline-flex;
  gap: 0.25rem;
  margin-bottom: 0.5rem;
  padding: 0.15rem;
  border-radius: 999px;
  background: #f4efe6;
}

.filter-tab {
  padding: 0.2rem 0.65rem;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--muted);
  font-size: 0.72rem;
  cursor: pointer;
}

.filter-tab.is-active {
  background: #fff;
  color: var(--ink);
  font-weight: 600;
}

.notification-open strong {
  display: block;
  color: var(--ink);
  font-size: 0.77rem;
  font-weight: 600;
}

.notification-locate-note {
  font-size: 0.68rem;
}

.locate-hint {
  margin: 0.2rem 0 0.4rem;
  color: var(--ink-soft);
  font-size: 0.74rem;
}

.correction-item.is-highlighted {
  padding: 0.7rem;
  border: 1px solid var(--gold);
  border-radius: 0.65rem;
  background: rgb(176 138 74 / 8%);
}

.notification-copy p {
  margin: 0.2rem 0;
  color: var(--ink-soft);
  font-size: 0.72rem;
  line-height: 1.65;
}

.notification-copy time {
  color: var(--muted);
  font-size: 0.64rem;
}

.correction-item {
  padding: 0.7rem 0;
  border-top: 1px solid #eee7db;
}

.correction-item:first-child {
  padding-top: 0;
  border-top: 0;
}

.correction-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.35rem;
}

.correction-head time {
  margin-left: auto;
  color: var(--muted);
  font-size: 0.64rem;
}

.correction-item > p {
  margin: 0.45rem 0 0;
  color: var(--ink-soft);
  font-size: 0.75rem;
  line-height: 1.65;
}

.correction-reply {
  margin-top: 0.5rem;
  padding: 0.5rem 0.6rem;
  border-radius: 8px;
  background: #f4f7ef;
  color: var(--ink-soft);
  font-size: 0.7rem;
  line-height: 1.6;
}

.correction-reply strong {
  display: block;
  margin-bottom: 0.12rem;
  color: var(--forest);
  font-size: 0.68rem;
}

.mini-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0.4rem;
  padding: 1.3rem 0.5rem;
  color: var(--muted);
  font-size: 0.74rem;
  text-align: center;
}

.mini-empty p {
  margin: 0;
}

@media (max-width: 1000px) {
  .profile-grid {
    grid-template-columns: 1fr;
  }

  .profile-side {
    grid-template-columns: 1fr 1fr;
  }
}

@media (max-width: 760px) {
  .profile-side,
  .records-grid {
    grid-template-columns: 1fr;
  }
}
</style>
