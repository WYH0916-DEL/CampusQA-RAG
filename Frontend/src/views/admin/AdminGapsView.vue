<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_GAPS, type AdminGap } from '@/data/adminFixtures'
import { TOPICS, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

const auth = useAuthStore()
const keyword = ref('')
const appliedKeyword = ref('')
const status = ref('')
const createOpen = ref(false)
const saving = ref(false)
const updatingId = ref('')
const form = reactive({ title: '', topicId: 'academic', description: '' })

const STATUS_LABELS: Record<string, string> = {
  new: '新发现',
  investigating: '研判中',
  resolved: '已解决',
  closed: '已关闭',
}

const STATUS_TONES: Record<string, 'warn' | 'info' | 'ok' | 'neutral'> = {
  new: 'warn',
  investigating: 'info',
  resolved: 'ok',
  closed: 'neutral',
}

function normalize(item: Record<string, unknown>, index: number): AdminGap {
  return {
    id: String(item.id ?? `gap-${index + 1}`),
    title: String(item.title ?? item.question ?? '未命名知识缺口'),
    topicId: String(item.topicId ?? 'other'),
    frequency: Number(item.frequency ?? item.count ?? 1),
    status: (['new', 'investigating', 'resolved', 'closed'].includes(String(item.status)) ? item.status : 'new') as AdminGap['status'],
    owner: String(item.owner ?? '待指派'),
    createdAt: String(item.createdAt ?? ''),
    lastSeenAt: String(item.lastSeenAt ?? item.updatedAt ?? ''),
    description: String(item.description ?? ''),
    relatedMessageId: item.relatedMessageId == null ? undefined : String(item.relatedMessageId),
  }
}

const result = useApiData<AdminGap[]>(async () => {
  if (auth.isPreview) {
    const query = appliedKeyword.value.toLowerCase()
    return PREVIEW_GAPS.filter(
      (item) =>
        (!status.value || item.status === status.value) &&
        (!query || item.title.toLowerCase().includes(query) || item.description.toLowerCase().includes(query) || item.id.includes(query)),
    ).map((item) => ({ ...item }))
  }
  const params = new URLSearchParams({ page: '1', pageSize: '100' })
  if (status.value) params.set('status', status.value)
  if (appliedKeyword.value) params.set('keyword', appliedKeyword.value)
  const payload = await apiGet<unknown>(`/admin/gaps?${params.toString()}`)
  return extractItems<Record<string, unknown>>(payload).map(normalize)
})

const gaps = computed(() => result.data.value ?? [])
const openCount = computed(() => gaps.value.filter((item) => item.status === 'new' || item.status === 'investigating').length)

function search(): void {
  appliedKeyword.value = keyword.value.trim()
  void result.reload()
}

function reset(): void {
  keyword.value = ''
  appliedKeyword.value = ''
  status.value = ''
  void result.reload()
}

function openCreate(): void {
  form.title = ''
  form.topicId = 'academic'
  form.description = ''
  createOpen.value = true
}

async function createGap(): Promise<void> {
  if (saving.value) return
  if (!form.title.trim()) {
    ElMessage.warning('请填写缺口标题')
    return
  }
  if (!form.description.trim()) {
    ElMessage.warning('请说明缺少依据的问题或冲突点')
    return
  }
  const payload = { title: form.title.trim(), topicId: form.topicId, description: form.description.trim() }
  if (auth.isPreview) {
    const created: AdminGap = {
      id: `gap-preview-${Date.now()}`,
      ...payload,
      frequency: 1,
      status: 'new',
      owner: '待指派',
      createdAt: '2026-12-22 11:20',
      lastSeenAt: '2026-12-22 11:20',
    }
    result.data.value = [created, ...(result.data.value ?? [])]
    createOpen.value = false
    ElMessage.success('本地预览：已登记知识缺口')
    return
  }
  saving.value = true
  try {
    await apiPost('/admin/gaps', payload)
    createOpen.value = false
    await result.reload()
    ElMessage.success('知识缺口已登记')
  } catch (error) {
    notifyApiError(error, '登记知识缺口')
  } finally {
    saving.value = false
  }
}

async function changeStatus(item: AdminGap, event: Event): Promise<void> {
  const next = (event.target as HTMLSelectElement).value as AdminGap['status']
  if (next === item.status) return
  if (updatingId.value) return
  if (auth.isPreview) {
    result.data.value = (result.data.value ?? []).map((gap) => (gap.id === item.id ? { ...gap, status: next } : gap))
    ElMessage.success('本地预览：已更新缺口状态')
    return
  }
  updatingId.value = item.id
  try {
    await apiPatch(`/admin/gaps/${encodeURIComponent(item.id)}`, { status: next })
    await result.reload()
    ElMessage.success('缺口状态已更新')
  } catch (error) {
    notifyApiError(error, '更新缺口状态')
    await result.reload()
  } finally {
    updatingId.value = ''
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Knowledge gaps"
      title="知识缺口"
      description="汇总证据不足、口径冲突或反复被问到的问题，再交由责任部门补充文档或标准问；知识缺口本身不是回答依据。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="result.reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-primary btn-sm" @click="openCreate">
          <AppIcon name="plus" :size="15" />
          登记缺口
        </button>
      </template>
    </PageHeader>

    <div class="ap-toolbar">
      <form class="ap-search" @submit.prevent="search">
        <AppIcon name="search" :size="16" />
        <input v-model="keyword" type="search" placeholder="搜索缺口标题、说明或编号" aria-label="搜索知识缺口" />
      </form>
      <select v-model="status" class="select" aria-label="缺口状态" @change="search">
        <option value="">全部状态</option>
        <option v-for="(label, value) in STATUS_LABELS" :key="value" :value="value">{{ label }}</option>
      </select>
      <button type="button" class="btn btn-ghost btn-sm" @click="reset">
        <AppIcon name="x" :size="14" />
        重置
      </button>
      <span class="ap-count">{{ openCount }} 条待跟进 / {{ gaps.length }} 条</span>
    </div>

    <section class="ap-panel">
      <ApiState :state="result.state" :api-ids="['API-058', 'API-059', 'API-061']" hint="知识缺口接口尚未接入。" :rows="4" @retry="result.reload">
        <div v-if="gaps.length" class="gap-grid">
          <article v-for="item in gaps" :key="item.id" class="gap-card" :class="{ 'is-closed': item.status === 'resolved' }">
            <header>
              <StatusChip :label="STATUS_LABELS[item.status] || item.status" :tone="STATUS_TONES[item.status] || 'neutral'" />
              <span class="chip">{{ topicName(item.topicId) }}</span>
              <span class="ap-mono">{{ item.id }}</span>
            </header>
            <h3>{{ item.title }}</h3>
            <p>{{ item.description || '尚未补充说明' }}</p>
            <dl>
              <div><dt>出现次数</dt><dd>{{ item.frequency }}</dd></div>
              <div><dt>责任部门 / 负责人</dt><dd>{{ item.owner }}</dd></div>
              <div><dt>最近出现</dt><dd>{{ item.lastSeenAt || '—' }}</dd></div>
            </dl>
            <footer>
              <span class="ap-muted">关联消息 <span class="ap-mono">{{ item.relatedMessageId || '—' }}</span></span>
              <label class="gap-status">
                <span class="sr-only">更新缺口状态</span>
                <select class="select" :value="item.status" :disabled="updatingId === item.id" @change="changeStatus(item, $event)">
                  <option v-for="(label, value) in STATUS_LABELS" :key="value" :value="value">{{ label }}</option>
                </select>
              </label>
            </footer>
          </article>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="compass" :size="32" class="empty-block__icon" />
          <h3>没有符合条件的知识缺口</h3>
          <p>可登记新的缺口，或调整状态筛选查看已解决记录。</p>
        </div>
      </ApiState>
      <p class="ap-note">
        <AppIcon name="info" :size="15" />
        缺口状态变化不会触发模型自动学习。补充依据需通过文档发布或 FAQ 审核流程完成，并在上线后复查。
      </p>
    </section>

    <div v-if="createOpen" class="ap-layer" @click.self="createOpen = false">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="登记知识缺口">
        <header>
          <h2>登记知识缺口</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭登记窗口" @click="createOpen = false">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <label class="field">
          <span>缺口标题 <em class="ap-required">*</em></span>
          <input v-model="form.title" class="input" type="text" maxlength="120" placeholder="概括反复出现但缺少依据的问题" />
        </label>
        <label class="field">
          <span>咨询主题</span>
          <select v-model="form.topicId" class="select">
            <option v-for="topic in TOPICS" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
        </label>
        <label class="field">
          <span>问题说明 <em class="ap-required">*</em></span>
          <textarea v-model="form.description" class="textarea" rows="4" placeholder="描述缺少的依据、冲突口径或需要补充的文档；不要填写个人敏感信息。"></textarea>
        </label>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="createOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="createGap">{{ saving ? '提交中…' : '确认登记' }}</button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.gap-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
}

.gap-card {
  display: flex;
  flex-direction: column;
  padding: 0.9rem;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fffef9;
}

.gap-card.is-closed {
  opacity: 0.78;
}

.gap-card header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-bottom: 0.65rem;
  color: var(--muted);
}

.gap-card h3 {
  margin-bottom: 0.35rem;
  font-size: 0.86rem;
  line-height: 1.55;
}

.gap-card > p {
  flex: 1;
  color: var(--ink-soft);
  font-size: 0.72rem;
  line-height: 1.75;
}

.gap-card dl {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.5rem;
  margin: 0.75rem 0;
  padding: 0.6rem 0;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.gap-card dt {
  color: var(--muted);
  font-size: 0.6rem;
}

.gap-card dd {
  margin: 0.16rem 0 0;
  color: var(--ink-soft);
  font-size: 0.66rem;
  overflow-wrap: anywhere;
}

.gap-card footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.gap-status .select {
  width: auto;
  min-height: 2rem;
  padding: 0.32rem 1.6rem 0.32rem 0.55rem;
  font-size: 0.66rem;
}

@media (max-width: 900px) {
  .gap-grid {
    grid-template-columns: 1fr;
  }
}
</style>
