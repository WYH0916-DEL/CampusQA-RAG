<script setup lang="ts">
import { campusTime } from '@/utils/campusTime'
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { apiGet, apiPatch, ApiError } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_CORRECTIONS, type AdminCorrection } from '@/data/adminFixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

const auth = useAuthStore()
const keyword = ref('')
const appliedKeyword = ref('')
const status = ref('')
const responding = ref<CorrectionRow | null>(null)
const decision = ref<'accepted' | 'rejected'>('accepted')
const reply = ref('')
const saving = ref(false)

const STATUS_LABELS: Record<string, string> = {
  pending: '待处理',
  accepted: '已采纳',
  rejected: '未采纳',
}

const STATUS_TONES: Record<string, 'warn' | 'ok' | 'neutral'> = {
  pending: 'warn',
  accepted: 'ok',
  rejected: 'neutral',
}

const KIND_LABELS: Record<string, AdminCorrection['type']> = {
  correction: '纠错',
  supplement: '补充依据',
}

type CorrectionRow = AdminCorrection & { revision: number }

function normalize(item: Record<string, unknown>, index: number): CorrectionRow {
  const userId = item.userId == null ? '' : String(item.userId)
  const parsedRevision = Number(item.revision ?? 1)
  return {
    id: String(item.id ?? `corr-${index + 1}`),
    userLabel: item.userLabel != null && String(item.userLabel) !== ''
      ? String(item.userLabel)
      : userId
        ? `用户 #${userId}`
        : '匿名用户',
    messageId: String(item.messageId ?? ''),
    type: KIND_LABELS[String(item.kind ?? '')] ?? '其他',
    content: String(item.content ?? ''),
    status: (['pending', 'accepted', 'rejected'].includes(String(item.status)) ? item.status : 'pending') as AdminCorrection['status'],
    createdAt: String(item.createdAt ?? ''),
    reply: item.reply == null ? undefined : String(item.reply),
    revision: Number.isSafeInteger(parsedRevision) && parsedRevision >= 1 ? parsedRevision : 1,
  }
}

const page = ref(1)
const result = useApiData<{items: CorrectionRow[]; total: number}>(async () => {
  if (auth.isPreview) {
    const items = PREVIEW_CORRECTIONS
      .filter((item) => !status.value || item.status === status.value)
      .map((item) => ({ ...item, revision: 1 }))
    return { items, total: items.length }
  }
  const params = new URLSearchParams({ page: String(page.value), pageSize: '100' })
  if (status.value) params.set('status', status.value)
  const payload = await apiGet<{total: number}>(`/admin/corrections?${params.toString()}`)
  const items = extractItems<Record<string, unknown>>(payload).map(normalize)
  return { items, total: payload.total ?? items.length }
})

const corrections = computed(() => result.data.value?.items ?? [])
const pages = computed(() => Math.ceil((result.data.value?.total ?? 0) / 100))
const filteredCorrections = computed(() => {
  const query = appliedKeyword.value.toLowerCase()
  if (!query) return corrections.value
  return corrections.value.filter(
    (item) =>
      item.content.toLowerCase().includes(query) ||
      item.userLabel.toLowerCase().includes(query) ||
      item.id.toLowerCase().includes(query) ||
      item.messageId.toLowerCase().includes(query),
  )
})
const pendingCount = computed(() => filteredCorrections.value.filter((item) => item.status === 'pending').length)

function applySearch(): void {
  appliedKeyword.value = keyword.value.trim()
}

function handleStatusChange(): void {
  page.value = 1
  void result.reload()
}

function reset(): void {
  page.value = 1
  keyword.value = ''
  appliedKeyword.value = ''
  status.value = ''
  void result.reload()
}

function openRespond(item: CorrectionRow): void {
  responding.value = item
  decision.value = 'accepted'
  reply.value = ''
}

async function submitReply(): Promise<void> {
  const target = responding.value
  if (!target || saving.value) return
  if (!reply.value.trim()) {
    ElMessage.warning('请填写给用户的处理说明')
    return
  }
  if (auth.isPreview) {
    target.status = decision.value
    target.reply = reply.value.trim()
    responding.value = null
    ElMessage.success('本地预览：已保存处理结果')
    return
  }
  saving.value = true
  try {
    await apiPatch(
      `/admin/corrections/${encodeURIComponent(target.id)}`,
      {
        status: decision.value,
        reply: reply.value.trim(),
      },
      {
        headers: { 'If-Match': String(target.revision) },
      },
    )
    responding.value = null
    await result.reload()
    ElMessage.success('处理结果已保存')
  } catch (error) {
    if (
      error instanceof ApiError &&
      (error.status === 409 || error.code === 'REVISION_CONFLICT' || error.code === 'ALREADY_HANDLED')
    ) {
      responding.value = null
      await result.reload()
      ElMessage.warning('该反馈已被其他管理员处理或状态已变化，列表已刷新，请核对后重新操作')
    } else {
      notifyApiError(error, '处理用户反馈')
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="User feedback"
      title="纠错处理"
      description="核对用户对回答的纠错、补充依据与过期反馈。采纳反馈不等于自动修改回答，需回到文档或 FAQ 的候选流程处理。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="result.reload">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
      </template>
    </PageHeader>

    <div class="ap-toolbar">
      <form class="ap-search" @submit.prevent="applySearch">
        <AppIcon name="search" :size="16" />
        <input v-model="keyword" type="search" placeholder="搜索本页反馈内容、用户或消息编号" aria-label="搜索纠错反馈" @input="applySearch" />
      </form>
      <select v-model="status" class="select" aria-label="处理状态" @change="handleStatusChange">
        <option value="">全部状态</option>
        <option value="pending">待处理</option>
        <option value="accepted">已采纳</option>
        <option value="rejected">未采纳</option>
      </select>
      <button type="button" class="btn btn-ghost btn-sm" @click="reset">
        <AppIcon name="x" :size="14" />
        重置
      </button>
    </div>

    <section class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>用户反馈</h2>
          <p>每条反馈关联一条回答记录。处理说明会展示给提交者，请勿写入其他用户的隐私或未公开原文。</p>
        </div>
        <span class="ap-count">本页 {{ pendingCount }} 条待处理 / {{ filteredCorrections.length }} 条</span>
      </div>
      <ApiState :state="result.state" :api-ids="['API-055', 'API-056']" hint="纠错反馈加载失败，请重试。" :rows="4" @retry="result.reload">
        <div v-if="filteredCorrections.length" class="correction-list">
          <article v-for="item in filteredCorrections" :key="item.id" class="correction-card">
            <div class="correction-card__meta">
              <StatusChip :label="STATUS_LABELS[item.status] || item.status" :tone="STATUS_TONES[item.status] || 'neutral'" />
              <span class="chip chip--gold">{{ item.type }}</span>
              <span class="ap-mono">{{ item.id }}</span>
              <span class="ap-muted">{{ campusTime(item.createdAt) }}</span>
            </div>
            <p class="correction-card__content">{{ item.content }}</p>
            <div class="correction-card__foot">
              <span class="ap-muted">{{ item.userLabel }} · 关联消息 <span class="ap-mono">{{ item.messageId || '—' }}</span></span>
              <button v-if="item.status === 'pending'" type="button" class="btn btn-primary btn-sm" @click="openRespond(item)">
                <AppIcon name="edit" :size="14" />
                处理反馈
              </button>
            </div>
            <p v-if="item.reply" class="correction-card__reply"><strong>处理说明：</strong>{{ item.reply }}</p>
          </article>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="flag" :size="32" class="empty-block__icon" />
          <h3>没有符合条件的反馈</h3>
          <p>用户提交纠错或补充依据后会出现在这里。</p>
        </div>
        <div v-if="pages > 1 || page > 1" class="table-foot">
          <button class="btn btn-ghost btn-sm" :disabled="page <= 1" @click="page--; result.reload()">上一页</button>
          <span>第 {{ page }} 页</span>
          <button class="btn btn-ghost btn-sm" :disabled="page >= pages" @click="page++; result.reload()">下一页</button>
        </div>
      </ApiState>
    </section>

    <div v-if="responding" class="ap-layer" @click.self="responding = null">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="处理纠错反馈">
        <header>
          <h2>处理反馈</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭处理窗口" @click="responding = null">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <div class="correction-summary">
          <p>{{ responding.content }}</p>
          <small>{{ responding.userLabel }} · {{ responding.type }}</small>
        </div>
        <div class="field">
          <span>处理结论</span>
          <div class="decision-row">
            <label :class="{ 'is-selected': decision === 'accepted' }">
              <input v-model="decision" type="radio" value="accepted" />
              采纳并进入后续核实
            </label>
            <label :class="{ 'is-selected': decision === 'rejected' }">
              <input v-model="decision" type="radio" value="rejected" />
              暂不采纳
            </label>
          </div>
        </div>
        <label class="field">
          <span>处理说明 <em class="ap-required">*</em></span>
          <textarea v-model="reply" class="textarea" rows="4" placeholder="说明采纳后的跟进方式，或未采纳的依据。"></textarea>
        </label>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="responding = null">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="saving" @click="submitReply">
            {{ saving ? '提交中…' : '提交处理结果' }}
          </button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.correction-list {
  display: grid;
  gap: 0.65rem;
}

.correction-card {
  padding: 0.85rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffef9;
}

.correction-card__meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-bottom: 0.55rem;
  color: var(--muted);
}

.correction-card__content {
  color: var(--ink-soft);
  font-size: 0.75rem;
  line-height: 1.75;
}

.correction-card__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.65rem;
  padding-top: 0.55rem;
  border-top: 1px solid var(--line);
}

.correction-card__reply {
  margin-top: 0.55rem;
  padding: 0.5rem 0.6rem;
  border-radius: 8px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-size: 0.7rem;
  line-height: 1.65;
}

.correction-summary {
  margin-bottom: 0.8rem;
  padding: 0.65rem 0.7rem;
  border-radius: 9px;
  background: var(--surface-soft);
}

.correction-summary p {
  color: var(--ink-soft);
  font-size: 0.73rem;
  line-height: 1.65;
}

.correction-summary small {
  display: block;
  margin-top: 0.3rem;
  color: var(--muted);
  font-size: 0.62rem;
}

.decision-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.5rem;
}

.decision-row label {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.55rem 0.65rem;
  border: 1px solid var(--line);
  border-radius: 9px;
  color: var(--ink-soft);
  font-size: 0.71rem;
  cursor: pointer;
}

.decision-row label.is-selected {
  border-color: var(--forest);
  background: var(--forest-soft);
}

.decision-row input {
  accent-color: var(--forest);
}

@media (max-width: 560px) {
  .decision-row {
    grid-template-columns: 1fr;
  }
}
</style>
