<script setup lang="ts">
import { campusTime } from '@/utils/campusTime'
import { computed, ref, toRefs, watch } from 'vue'
import { useListContext } from '@/stores/listContext'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'

import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { ApiError, apiDelete, apiGet, apiPatch } from '@/api/http'
import { useApiData } from '@/composables/useApiData'
import { topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { useRecentSessionsStore } from '@/stores/recentSessions'
import { previewSessions } from '@/stores/previewChat'
import type { ChatSession } from '@/types/domain'
import { confirmAction, notifyApiError } from '@/utils/feedback'

interface SessionSummary {
  id: string
  title: string
  isPinned: boolean
  revision: number
  createdAt: string
  updatedAt: string
}

interface SessionPage {
  items: SessionSummary[]
  total: number
  page: number
  pageSize: number
}

type HistorySession = SessionSummary | ChatSession

const auth = useAuthStore()
const recents = useRecentSessionsStore()
const router = useRouter()

const { keyword, appliedKeyword, scope, page } = toRefs(useListContext().history)
const keywordError = ref('')
const pageSize = 20

const { state, data, reload } = useApiData<SessionPage | null>(async () => {
  if (auth.isPreview) return null
  const params = new URLSearchParams({ page: String(page.value), pageSize: String(pageSize) })
  if (appliedKeyword.value) params.set('keyword', appliedKeyword.value)
  return apiGet<SessionPage>(`/chat/sessions?${params}`)
})

const filteredPreview = computed(() => {
  const query = keyword.value.trim().toLowerCase()
  return previewSessions.value
    .filter((session) => {
      const matchesKeyword =
        !query ||
        session.title.toLowerCase().includes(query) ||
        session.preview.toLowerCase().includes(query)
      if (!matchesKeyword) return false
      if (scope.value === 'pinned') return session.isPinned
      if (scope.value === 'unfinished') return isUnfinished(session)
      return true
    })
    .sort((a, b) => Number(b.isPinned) - Number(a.isPinned) || b.updatedAt.localeCompare(a.updatedAt))
})

const sessions = computed<HistorySession[]>(() =>
  auth.isPreview ? filteredPreview.value : data.value?.items ?? [],
)
const pinnedCount = computed(() =>
  previewSessions.value.filter((session) => session.isPinned).length,
)
const total = computed(() => (auth.isPreview ? filteredPreview.value.length : data.value?.total ?? 0))
const totalPages = computed(() =>
  Math.max(1, Math.ceil(total.value / (data.value?.pageSize ?? pageSize))),
)
const hasFilters = computed(() =>
  auth.isPreview ? Boolean(keyword.value.trim()) || scope.value !== 'all' : Boolean(appliedKeyword.value),
)

watch(() => auth.user?.id, () => {
  keywordError.value = ''
  void reload()
})

watch(data, (result) => {
  if (result && page.value > totalPages.value) goPage(totalPages.value)
})

function isUnfinished(session: ChatSession): boolean {
  return Boolean(session.interrupted) || session.messages.some((message) => message.status !== 'done')
}

function search(): void {
  const next = keyword.value.trim()
  if (Array.from(next).length > 80) {
    keywordError.value = '关键词不能超过 80 个字符'
    return
  }
  keywordError.value = ''
  appliedKeyword.value = next
  page.value = 1
  void reload()
}

function goPage(next: number): void {
  if (next < 1 || next > totalPages.value || next === page.value) return
  page.value = next
  void reload()
}

function clearFilters(): void {
  keyword.value = ''
  scope.value = 'all'
  if (!auth.isPreview) search()
}

async function mutateSession(
  session: SessionSummary,
  action: string,
  patch?: { title: string } | { isPinned: boolean },
): Promise<void> {
  const path = `/chat/sessions/${session.id}`
  const options = { headers: { 'If-Match': `"${session.revision}"` } }
  try {
    if (patch) await apiPatch(path, patch, options)
    else await apiDelete(path, options)
    await Promise.all([reload(), recents.refreshRecentSessions()])
  } catch (error) {
    notifyApiError(error, action)
    if (error instanceof ApiError && error.code === 'REVISION_CONFLICT') {
      await Promise.all([reload(), recents.refreshRecentSessions()])
    }
  }
}

async function togglePin(session: HistorySession): Promise<void> {
  const next = !session.isPinned
  if ('revision' in session) {
    await mutateSession(session, next ? '置顶会话' : '取消置顶', { isPinned: next })
  } else {
    session.isPinned = next
    ElMessage.success(next ? '已在本地预览中置顶' : '已取消本地预览置顶')
  }
}

async function renameSession(session: HistorySession): Promise<void> {
  let title: string
  try {
    const result = await ElMessageBox.prompt('请输入新的会话标题（1–80 个字符）。', '重命名会话', {
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValue: session.title,
      inputPlaceholder: '会话标题',
      inputValidator: (value: string) => {
        const trimmed = value.trim()
        if (!trimmed) return '标题不能为空'
        if (Array.from(trimmed).length > 80) return '标题不能超过 80 个字符'
        return true
      },
    })
    title = result.value.trim()
  } catch {
    return
  }
  if (!title || title === session.title) return
  if ('revision' in session) {
    await mutateSession(session, '重命名会话', { title })
  } else {
    session.title = title
    ElMessage.success('标题已在本地预览中更新')
  }
}

async function deleteSession(session: HistorySession): Promise<void> {
  const accepted = await confirmAction(
    `确定删除「${session.title}」吗？删除后会话不再出现在历史列表中；生成中的会话需先停止生成。`,
    '删除会话',
    '删除',
  )
  if (!accepted) return
  if ('revision' in session) {
    await mutateSession(session, '删除会话')
  } else {
    previewSessions.value = previewSessions.value.filter((item) => item.id !== session.id)
    ElMessage.success('会话已在本地预览中删除')
  }
}

function openSession(session: HistorySession): void {
  void router.push({ name: 'chat', params: { sessionId: session.id } })
}
</script>

<template>
  <div class="history-page">
    <PageHeader title="历史会话">
      <template #actions>
        <RouterLink to="/chat" class="btn btn-primary">
          <AppIcon name="plus" :size="17" />
          发起新咨询
        </RouterLink>
      </template>
    </PageHeader>

    <form class="history-toolbar panel" role="search" @submit.prevent="!auth.isPreview && search()">
      <div class="search-box">
        <AppIcon name="search" :size="18" class="search-box__icon" />
        <input
          v-model="keyword"
          class="input"
          type="search"
          placeholder="搜索会话标题或问答正文"
          aria-label="搜索历史会话"
          :aria-invalid="keywordError ? 'true' : undefined"
          :aria-describedby="keywordError ? 'history-keyword-error' : undefined"
          @input="keywordError = ''; if (!keyword && appliedKeyword) search()"
        />
      </div>
      <button v-if="!auth.isPreview" type="submit" class="btn btn-primary btn-sm">搜索</button>
      <button
        v-if="!auth.isPreview && hasFilters"
        type="button"
        class="btn btn-soft btn-sm"
        @click="clearFilters"
      >
        清除筛选
      </button>
      <div v-if="auth.isPreview" class="segmented" role="tablist" aria-label="会话范围">
        <button
          v-for="option in [
            { id: 'all', label: '全部' },
            { id: 'pinned', label: `已置顶 ${pinnedCount}` },
            { id: 'unfinished', label: '未完成' },
          ]"
          :key="option.id"
          type="button"
          role="tab"
          class="segmented__item"
          :class="{ 'is-active': scope === option.id }"
          :aria-selected="scope === option.id"
          @click="scope = option.id as 'all' | 'pinned' | 'unfinished'"
        >
          {{ option.label }}
        </button>
      </div>
      <span v-if="!state.loading && (auth.isPreview || data)" class="result-count"
        >{{ total }} 段会话</span
      >
      <p v-if="keywordError" id="history-keyword-error" class="keyword-error" role="alert">
        {{ keywordError }}
      </p>
    </form>

    <ApiState :state="state" :api-ids="['API-005']" @retry="reload">
      <div v-if="sessions.length" class="session-list">
        <article v-for="session in sessions" :key="session.id" class="session-row panel">
          <button
            type="button"
            class="pin-button"
            :class="{ 'is-pinned': session.isPinned }"
            :aria-label="session.isPinned ? '取消置顶' : '置顶会话'"
            :title="session.isPinned ? '取消置顶' : '置顶会话'"
            @click="togglePin(session)"
          >
            <AppIcon name="pin" :size="18" />
          </button>

          <button type="button" class="session-main" @click="openSession(session)">
            <span class="session-main__top">
              <span class="session-title">{{ session.title }}</span>
              <StatusChip v-if="session.isPinned" label="已置顶" tone="gold" />
              <StatusChip
                v-if="'messages' in session && isUnfinished(session)"
                label="含未完成回答"
                tone="warn"
              />
            </span>
            <span v-if="'preview' in session" class="session-preview">{{ session.preview }}</span>
            <span class="session-meta">
              <template v-if="'messages' in session">
                <span class="meta-item"
                  ><AppIcon name="chat" :size="14" /> {{ session.messages.length }} 条消息</span
                >
                <span class="meta-item"
                  ><AppIcon name="folder" :size="14" /> {{ topicName(session.topicId) }}</span
                >
              </template>
              <span class="meta-item"
                ><AppIcon name="clock" :size="14" /> {{ campusTime(session.updatedAt) }}</span
              >
            </span>
          </button>

          <div class="session-actions">
            <button type="button" class="btn btn-ghost btn-sm" @click="openSession(session)">
              继续咨询
              <AppIcon name="arrow-right" :size="14" />
            </button>
            <button
              type="button"
              class="btn-icon"
              aria-label="重命名会话"
              title="重命名"
              @click="renameSession(session)"
            >
              <AppIcon name="edit" :size="17" />
            </button>
            <button
              type="button"
              class="btn-icon icon-button-danger"
              aria-label="删除会话"
              title="删除会话"
              @click="deleteSession(session)"
            >
              <AppIcon name="trash" :size="17" />
            </button>
          </div>
        </article>
      </div>

      <div v-else-if="hasFilters" class="empty-block">
        <span class="empty-block__icon"><AppIcon name="search" :size="23" /></span>
        <h3>没有符合条件的会话</h3>
        <p>试试更换关键词，或查看全部会话。</p>
        <button
          v-if="auth.isPreview"
          type="button"
          class="btn btn-soft btn-sm"
          @click="clearFilters"
        >
          清除筛选
        </button>
      </div>

      <div v-else class="empty-block">
        <span class="empty-block__icon"><AppIcon name="chat" :size="23" /></span>
        <h3>还没有会话记录</h3>
        <p>提出第一个校园问题。每一个得到回答的咨询，都会被保存在这里。</p>
        <RouterLink to="/chat" class="btn btn-primary btn-sm">
          <AppIcon name="plus" :size="15" />
          发起新咨询
        </RouterLink>
      </div>

      <nav
        v-if="!auth.isPreview && totalPages > 1"
        class="history-pagination"
        aria-label="会话分页"
      >
        <button
          type="button"
          class="btn btn-soft btn-sm"
          :disabled="page === 1"
          @click="goPage(page - 1)"
        >
          <AppIcon name="chevron-left" :size="15" /> 上一页
        </button>
        <span>第 {{ page }} / {{ totalPages }} 页</span>
        <button
          type="button"
          class="btn btn-soft btn-sm"
          :disabled="page === totalPages"
          @click="goPage(page + 1)"
        >
          下一页 <AppIcon name="chevron-right" :size="15" />
        </button>
      </nav>

      <p class="history-note">
        <AppIcon name="info" :size="15" />
        删除会话只移除你的会话记录，不会删除公共知识库文档。
      </p>
    </ApiState>
  </div>
</template>

<style scoped>
.history-page {
  animation: rise-in 0.35s ease both;
}

.history-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.8rem;
  padding: 0.8rem;
  margin-bottom: 1rem;
}

.search-box {
  position: relative;
  flex: 1 1 16rem;
  max-width: 28rem;
}

.search-box__icon {
  position: absolute;
  top: 50%;
  left: 0.78rem;
  z-index: 1;
  color: var(--muted);
  transform: translateY(-50%);
  pointer-events: none;
}

.search-box .input {
  padding-left: 2.35rem;
  background: var(--surface-soft);
}

.segmented {
  display: inline-flex;
  gap: 0.12rem;
  padding: 0.22rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface-soft);
}

.segmented__item {
  padding: 0.4rem 0.75rem;
  border-radius: 7px;
  color: var(--muted);
  font-size: 0.78rem;
  font-weight: 600;
  white-space: nowrap;
}

.segmented__item.is-active {
  color: var(--forest-dark, var(--forest-deep));
  background: var(--surface);
  box-shadow: 0 1px 5px rgb(38 49 39 / 9%);
}

.result-count {
  margin-left: auto;
  color: var(--muted);
  font-size: 0.75rem;
  white-space: nowrap;
}

.keyword-error {
  flex-basis: 100%;
  margin: 0;
  color: var(--danger);
  font-size: 0.8rem;
}

.history-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.8rem;
  margin-top: 1rem;
  color: var(--muted);
  font-size: 0.8rem;
}

.session-list {
  display: grid;
  gap: 0.7rem;
}

.session-row {
  display: flex;
  align-items: flex-start;
  gap: 0.45rem;
  padding: 1rem 1rem 0.9rem 0.6rem;
  transition:
    border-color 0.16s ease,
    box-shadow 0.16s ease,
    transform 0.16s ease;
}

.session-row:hover {
  border-color: var(--line-strong);
  box-shadow: var(--shadow-md);
  transform: translateY(-1px);
}

.pin-button {
  flex: none;
  display: grid;
  place-items: center;
  width: 2.25rem;
  height: 2.25rem;
  margin-top: 0.05rem;
  border-radius: 9px;
  color: var(--muted);
}

.pin-button:hover {
  color: var(--gold-deep);
  background: var(--gold-soft);
}

.pin-button.is-pinned {
  color: var(--gold-deep);
  background: var(--gold-soft);
}

.session-main {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  padding: 0;
  text-align: left;
}

.session-main__top {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.session-title {
  margin-right: 0.25rem;
  color: var(--ink);
  font-family: var(--font-display);
  font-size: 1.05rem;
  font-weight: 700;
}

.session-main:hover .session-title {
  color: var(--forest);
}

.session-preview {
  max-width: 45rem;
  margin-top: 0.28rem;
  overflow: hidden;
  color: var(--ink-soft);
  font-size: 0.83rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.session-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 1rem;
  margin-top: 0.55rem;
  color: var(--muted);
  font-size: 0.72rem;
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 0.28rem;
}

.session-actions {
  display: flex;
  align-items: center;
  gap: 0.12rem;
  flex: none;
}

.history-note {
  display: flex;
  align-items: flex-start;
  gap: 0.4rem;
  margin-top: 1rem;
  color: var(--muted);
  font-size: 0.73rem;
  line-height: 1.6;
}

.history-note :deep(svg) {
  flex: none;
  margin-top: 0.1rem;
}

@media (max-width: 760px) {
  .session-row {
    flex-wrap: wrap;
    padding: 0.9rem;
  }

  .pin-button {
    margin-top: 0;
  }

  .session-main {
    flex-basis: calc(100% - 3rem);
  }

  .session-actions {
    width: 100%;
    justify-content: flex-end;
    padding-top: 0.55rem;
    border-top: 1px solid var(--line);
  }

  .session-preview {
    white-space: normal;
  }

  .result-count {
    width: 100%;
    margin-left: 0;
  }
}
</style>
