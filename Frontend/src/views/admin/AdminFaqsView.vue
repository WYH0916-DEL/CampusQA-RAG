<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'

import { extractItems } from '@/api/adapters'
import { apiDelete, apiGet, apiPatch, apiPost } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { PREVIEW_FAQS, PREVIEW_STANDARD_QUESTIONS, type FaqDraft, type StandardQuestion } from '@/data/adminFixtures'
import { TOPICS, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

const auth = useAuthStore()
const activeTab = ref<'standard' | 'faq'>('standard')
const standardQuestion = reactive({ question: '', topicId: 'academic', note: '' })
const standardOpen = ref(false)
const standardSaving = ref(false)
const faqOpen = ref(false)
const faqEditingId = ref('')
const faqSaving = ref(false)
const faqForm = reactive({ question: '', answer: '', topicId: 'academic' })
const busyId = ref('')

const FAQ_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  pending_review: '待审核',
  published: '已发布',
  disabled: '已停用',
}

const FAQ_STATUS_TONES: Record<string, 'neutral' | 'warn' | 'ok'> = {
  draft: 'neutral',
  pending_review: 'warn',
  published: 'ok',
  disabled: 'neutral',
}

function normalizeStandard(item: Record<string, unknown>, index: number): StandardQuestion {
  return {
    id: String(item.id ?? `sq-${index + 1}`),
    question: String(item.question ?? ''),
    topicId: String(item.topicId ?? 'other'),
    enabled: Boolean(item.enabled),
    updatedAt: String(item.updatedAt ?? ''),
    owner: String(item.owner ?? '待指派'),
    note: String(item.note ?? ''),
  }
}

function normalizeFaq(item: Record<string, unknown>, index: number): FaqDraft {
  return {
    id: String(item.id ?? `faq-${index + 1}`),
    question: String(item.question ?? ''),
    answer: String(item.answer ?? ''),
    topicId: String(item.topicId ?? 'other'),
    status: (['draft', 'pending_review', 'published', 'disabled'].includes(String(item.status)) ? item.status : 'draft') as FaqDraft['status'],
    citations: Number(item.citations ?? item.citationCount ?? 0),
    updatedAt: String(item.updatedAt ?? ''),
    owner: String(item.owner ?? '待指派'),
  }
}

const standardResult = useApiData<StandardQuestion[]>(async () => {
  if (auth.isPreview) return PREVIEW_STANDARD_QUESTIONS.map((item) => ({ ...item }))
  const payload = await apiGet<unknown>('/admin/standard-questions?page=1&pageSize=100')
  return extractItems<Record<string, unknown>>(payload).map(normalizeStandard)
})

const faqResult = useApiData<FaqDraft[]>(async () => {
  if (auth.isPreview) return PREVIEW_FAQS.map((item) => ({ ...item }))
  const payload = await apiGet<unknown>('/admin/faqs?page=1&pageSize=100')
  return extractItems<Record<string, unknown>>(payload).map(normalizeFaq)
})

const standardQuestions = computed(() => standardResult.data.value ?? [])
const faqs = computed(() => faqResult.data.value ?? [])

function openStandardCreate(): void {
  standardQuestion.question = ''
  standardQuestion.topicId = 'academic'
  standardQuestion.note = ''
  standardOpen.value = true
}

async function createStandard(): Promise<void> {
  if (standardSaving.value) return
  if (!standardQuestion.question.trim()) {
    ElMessage.warning('请填写标准问题')
    return
  }
  const payload = { question: standardQuestion.question.trim(), topicId: standardQuestion.topicId, note: standardQuestion.note.trim() }
  if (auth.isPreview) {
    const created: StandardQuestion = {
      id: `sq-preview-${Date.now()}`,
      ...payload,
      enabled: false,
      updatedAt: '2026-12-22',
      owner: auth.user?.nickname || '预览管理员',
    }
    standardResult.data.value = [...(standardResult.data.value ?? []), created]
    standardOpen.value = false
    ElMessage.success('本地预览：已新增标准问题（默认未启用）')
    return
  }
  standardSaving.value = true
  try {
    await apiPost('/admin/standard-questions', payload)
    standardOpen.value = false
    await standardResult.reload()
    ElMessage.success('标准问题已创建')
  } catch (error) {
    notifyApiError(error, '新增标准问题')
  } finally {
    standardSaving.value = false
  }
}

async function toggleStandard(item: StandardQuestion): Promise<void> {
  if (busyId.value) return
  const next = !item.enabled
  if (auth.isPreview) {
    standardResult.data.value = (standardResult.data.value ?? []).map((row) => (row.id === item.id ? { ...row, enabled: next } : row))
    ElMessage.success(next ? '本地预览：已启用标准问' : '本地预览：已停用标准问')
    return
  }
  busyId.value = item.id
  try {
    await apiPatch(`/admin/standard-questions/${encodeURIComponent(item.id)}`, { enabled: next })
    await standardResult.reload()
    ElMessage.success(next ? '标准问已启用' : '标准问已停用')
  } catch (error) {
    notifyApiError(error, '更新标准问题')
  } finally {
    busyId.value = ''
  }
}

function openFaqCreate(): void {
  faqEditingId.value = ''
  faqForm.question = ''
  faqForm.answer = ''
  faqForm.topicId = 'academic'
  faqOpen.value = true
}

function openFaqEdit(item: FaqDraft): void {
  faqEditingId.value = item.id
  faqForm.question = item.question
  faqForm.answer = item.answer
  faqForm.topicId = item.topicId
  faqOpen.value = true
}

async function saveFaq(): Promise<void> {
  if (faqSaving.value) return
  if (!faqForm.question.trim() || !faqForm.answer.trim()) {
    ElMessage.warning('请填写问题与答案')
    return
  }
  const payload = { question: faqForm.question.trim(), answer: faqForm.answer.trim(), topicId: faqForm.topicId }
  if (auth.isPreview) {
    if (faqEditingId.value) {
      faqResult.data.value = (faqResult.data.value ?? []).map((item) =>
        item.id === faqEditingId.value ? { ...item, ...payload, updatedAt: '2026-12-22' } : item,
      )
      ElMessage.success('本地预览：已更新 FAQ 草稿')
    } else {
      const created: FaqDraft = {
        id: `faq-preview-${Date.now()}`,
        ...payload,
        status: 'draft',
        citations: 0,
        updatedAt: '2026-12-22',
        owner: auth.user?.nickname || '预览管理员',
      }
      faqResult.data.value = [created, ...(faqResult.data.value ?? [])]
      ElMessage.success('本地预览：已新增 FAQ 草稿')
    }
    faqOpen.value = false
    return
  }
  faqSaving.value = true
  try {
    if (faqEditingId.value) {
      await apiPatch(`/admin/faqs/${encodeURIComponent(faqEditingId.value)}`, payload)
    } else {
      await apiPost('/admin/faqs', payload)
    }
    faqOpen.value = false
    await faqResult.reload()
    ElMessage.success(faqEditingId.value ? 'FAQ 已更新' : 'FAQ 草稿已创建')
  } catch (error) {
    notifyApiError(error, '保存 FAQ')
  } finally {
    faqSaving.value = false
  }
}

function nextFaqAction(item: FaqDraft): { label: string; status: FaqDraft['status'] } | null {
  if (item.status === 'draft') return { label: '提交审核', status: 'pending_review' }
  if (item.status === 'pending_review') return { label: '退回草稿', status: 'draft' }
  if (item.status === 'published') return { label: '停用', status: 'disabled' }
  if (item.status === 'disabled') return { label: '恢复草稿', status: 'draft' }
  return null
}

async function transitionFaq(item: FaqDraft): Promise<void> {
  if (busyId.value) return
  const next = nextFaqAction(item)
  if (!next) return
  await apiTransition(item, next.status)
  busyId.value = ''
}

async function apiTransition(item: FaqDraft, next: FaqDraft['status']): Promise<void> {
  if (auth.isPreview) {
    faqResult.data.value = (faqResult.data.value ?? []).map((row) => (row.id === item.id ? { ...row, status: next } : row))
    ElMessage.success(`本地预览：状态已切换为“${FAQ_STATUS_LABELS[next]}”`)
    return
  }
  busyId.value = item.id
  try {
    await apiPatch(`/admin/faqs/${encodeURIComponent(item.id)}`, { status: next })
    await faqResult.reload()
    ElMessage.success(`状态已更新为“${FAQ_STATUS_LABELS[next]}”`)
  } catch (error) {
    notifyApiError(error, '更新 FAQ 状态')
  }
}

async function removeFaq(item: FaqDraft): Promise<void> {
  if (busyId.value) return
  if (auth.isPreview) {
    faqResult.data.value = (faqResult.data.value ?? []).filter((row) => row.id !== item.id)
    ElMessage.success('本地预览：已删除 FAQ')
    return
  }
  try {
    await ElMessageBox.confirm('仅草稿或未发布记录允许删除；历史引用是否保留以后端校验为准。', '删除 FAQ', { type: 'warning' })
  } catch {
    return
  }
  busyId.value = item.id
  try {
    await apiDelete(`/admin/faqs/${encodeURIComponent(item.id)}`)
    await faqResult.reload()
    ElMessage.success('FAQ 已删除')
  } catch (error) {
    notifyApiError(error, '删除 FAQ')
  } finally {
    busyId.value = ''
  }
}
</script>

<template>
  <div>
    <PageHeader
      eyebrow="Canonical Q&A"
      title="标准问与 FAQ"
      description="标准问用于问题规范化与相似问匹配；FAQ 提供人工审核过的快捷回答，命中时仍须给出可追溯引用。"
    >
      <template #actions>
        <button type="button" class="btn btn-ghost btn-sm" @click="activeTab === 'standard' ? standardResult.reload() : faqResult.reload()">
          <AppIcon name="refresh" :size="15" />
          刷新
        </button>
        <button type="button" class="btn btn-primary btn-sm" @click="activeTab === 'standard' ? openStandardCreate() : openFaqCreate()">
          <AppIcon name="plus" :size="15" />
          {{ activeTab === 'standard' ? '新增标准问' : '新增 FAQ 草稿' }}
        </button>
      </template>
    </PageHeader>

    <div class="ap-tabs">
      <button type="button" :class="{ 'is-active': activeTab === 'standard' }" @click="activeTab = 'standard'">
        <AppIcon name="book" :size="15" />
        标准问题
        <span class="tab-num">{{ standardQuestions.length }}</span>
      </button>
      <button type="button" :class="{ 'is-active': activeTab === 'faq' }" @click="activeTab = 'faq'">
        <AppIcon name="chat" :size="15" />
        FAQ 候选
        <span class="tab-num">{{ faqs.length }}</span>
      </button>
    </div>

    <section v-if="activeTab === 'standard'" class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>标准问题</h2>
          <p>标准问是经人工确认的代表问法。启用状态只影响后续匹配，不会改写历史提问，也不会绕过主 RAG 的引用要求。</p>
        </div>
      </div>
      <ApiState :state="standardResult.state" :api-ids="['API-062', 'API-063', 'API-064']" hint="标准问题接口尚未接入。" :rows="4" @retry="standardResult.reload">
        <div v-if="standardQuestions.length" class="table-scroll">
          <table class="data-table faq-table">
            <thead>
              <tr><th>标准问题</th><th>主题</th><th>负责人</th><th>说明</th><th>更新时间</th><th>状态</th><th><span class="sr-only">操作</span></th></tr>
            </thead>
            <tbody>
              <tr v-for="item in standardQuestions" :key="item.id">
                <td><strong>{{ item.question }}</strong><small class="cell-sub ap-mono">{{ item.id }}</small></td>
                <td><span class="chip">{{ topicName(item.topicId) }}</span></td>
                <td>{{ item.owner }}</td>
                <td class="note-cell">{{ item.note || '—' }}</td>
                <td class="ap-muted">{{ item.updatedAt || '—' }}</td>
                <td><StatusChip :label="item.enabled ? '已启用' : '未启用'" :tone="item.enabled ? 'ok' : 'neutral'" /></td>
                <td>
                  <button type="button" class="btn btn-ghost btn-sm" :disabled="busyId === item.id" @click="toggleStandard(item)">
                    <AppIcon :name="item.enabled ? 'eye-off' : 'check'" :size="14" />
                    {{ item.enabled ? '停用' : '启用' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="book" :size="32" class="empty-block__icon" />
          <h3>暂无标准问题</h3>
          <p>从高频问题与知识缺口开始整理第一批代表问法。</p>
        </div>
      </ApiState>
    </section>

    <section v-else class="ap-panel">
      <div class="ap-head">
        <div>
          <h2>FAQ 候选</h2>
          <p>只有经过审核并关联有效依据的 FAQ 才能发布。草稿、待审核、已停用记录均不参与用户问答命中。</p>
        </div>
      </div>
      <ApiState :state="faqResult.state" :api-ids="['API-065', 'API-066', 'API-067', 'API-068', 'API-069']" hint="FAQ 接口尚未接入。" :rows="3" @retry="faqResult.reload">
        <div v-if="faqs.length" class="faq-list">
          <article v-for="item in faqs" :key="item.id" class="faq-card">
            <header>
              <div class="faq-card__chips">
                <StatusChip :label="FAQ_STATUS_LABELS[item.status] || item.status" :tone="FAQ_STATUS_TONES[item.status] || 'neutral'" />
                <span class="chip">{{ topicName(item.topicId) }}</span>
                <span class="ap-mono">{{ item.id }}</span>
              </div>
              <span class="ap-muted">{{ item.updatedAt }} · {{ item.owner }}</span>
            </header>
            <h3>{{ item.question }}</h3>
            <p>{{ item.answer }}</p>
            <footer>
              <span class="ap-muted">引用 {{ item.citations }} 条</span>
              <div class="faq-actions">
                <button type="button" class="btn btn-ghost btn-sm" @click="openFaqEdit(item)">
                  <AppIcon name="edit" :size="14" />
                  编辑
                </button>
                <button v-if="nextFaqAction(item)" type="button" class="btn btn-ghost btn-sm" :disabled="busyId === item.id" @click="transitionFaq(item)">
                  {{ nextFaqAction(item)?.label }}
                </button>
                <button type="button" class="btn btn-ghost btn-sm faq-delete" :disabled="busyId === item.id" @click="removeFaq(item)">
                  <AppIcon name="trash" :size="14" />
                  删除
                </button>
              </div>
            </footer>
          </article>
        </div>
        <div v-else class="empty-block">
          <AppIcon name="chat" :size="32" class="empty-block__icon" />
          <h3>暂无 FAQ 记录</h3>
          <p>新增一条草稿，提交审核并通过后再面向用户展示。</p>
        </div>
      </ApiState>
    </section>

    <div v-if="standardOpen" class="ap-layer" @click.self="standardOpen = false">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="新增标准问题">
        <header>
          <h2>新增标准问题</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭新增窗口" @click="standardOpen = false">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <label class="field">
          <span>标准问题 <em class="ap-required">*</em></span>
          <input v-model="standardQuestion.question" class="input" type="text" maxlength="300" placeholder="使用完整、独立、可检索的问法" />
        </label>
        <label class="field">
          <span>咨询主题</span>
          <select v-model="standardQuestion.topicId" class="select">
            <option v-for="topic in TOPICS" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
        </label>
        <label class="field">
          <span>备注</span>
          <textarea v-model="standardQuestion.note" class="textarea" rows="3" placeholder="记录来源、适用范围或审核依据。"></textarea>
        </label>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="standardOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="standardSaving" @click="createStandard">{{ standardSaving ? '提交中…' : '新增' }}</button>
        </footer>
      </section>
    </div>

    <div v-if="faqOpen" class="ap-layer" @click.self="faqOpen = false">
      <section class="ap-modal" role="dialog" aria-modal="true" aria-label="编辑 FAQ">
        <header>
          <h2>{{ faqEditingId ? '编辑 FAQ' : '新增 FAQ 草稿' }}</h2>
          <button type="button" class="ap-icon-button" aria-label="关闭 FAQ 窗口" @click="faqOpen = false">
            <AppIcon name="x" :size="17" />
          </button>
        </header>
        <label class="field">
          <span>问题 <em class="ap-required">*</em></span>
          <input v-model="faqForm.question" class="input" type="text" maxlength="300" />
        </label>
        <label class="field">
          <span>主题</span>
          <select v-model="faqForm.topicId" class="select">
            <option v-for="topic in TOPICS" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
          </select>
        </label>
        <label class="field">
          <span>答案草稿 <em class="ap-required">*</em></span>
          <textarea v-model="faqForm.answer" class="textarea" rows="5" placeholder="答案须与已发布依据一致；不要写入联系方式之外的敏感信息。"></textarea>
        </label>
        <footer>
          <button type="button" class="btn btn-ghost btn-sm" @click="faqOpen = false">取消</button>
          <button type="button" class="btn btn-primary btn-sm" :disabled="faqSaving" @click="saveFaq">{{ faqSaving ? '保存中…' : '保存' }}</button>
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.tab-num {
  display: inline-grid;
  min-width: 1.2rem;
  height: 1.2rem;
  padding: 0 0.25rem;
  place-items: center;
  border-radius: 99px;
  color: var(--muted);
  background: #ebe4d5;
  font-family: var(--font-mono);
  font-size: 0.6rem;
}

.faq-table {
  min-width: 52rem;
}

.faq-table strong {
  display: block;
  font-size: 0.74rem;
  line-height: 1.55;
}

.cell-sub {
  display: block;
  margin-top: 0.12rem;
  color: var(--muted);
}

.note-cell {
  max-width: 16rem;
  color: var(--muted);
  font-size: 0.68rem;
  line-height: 1.6;
}

.faq-list {
  display: grid;
  gap: 0.65rem;
}

.faq-card {
  padding: 0.85rem;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fffef9;
}

.faq-card header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.55rem;
}

.faq-card__chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.4rem;
  color: var(--muted);
}

.faq-card h3 {
  font-size: 0.85rem;
  line-height: 1.55;
}

.faq-card > p {
  margin-top: 0.35rem;
  color: var(--ink-soft);
  font-size: 0.73rem;
  line-height: 1.75;
}

.faq-card footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-top: 0.65rem;
  padding-top: 0.55rem;
  border-top: 1px solid var(--line);
}

.faq-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.2rem;
}

.faq-delete {
  color: var(--danger);
}
</style>
