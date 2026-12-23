<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

import { extractItems } from '@/api/adapters'
import { apiGet } from '@/api/http'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { DEPARTMENTS, PREVIEW_DOCUMENTS, TOPICS, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { KbDocument, KbDocumentItem, KbOption, KbSearchItem } from '@/types/domain'

interface KbCard {
  cardKey: string
  id: string
  title: string
  deptName: string
  topicName: string
  versionLabel: string
  summary: string
  issuedOn: string
  updatedAt: string
  pages: number
  chunkCount: number
  chapterTitle: string
}

interface DocumentPage {
  items: KbCard[]
  total: number
}

const auth = useAuthStore()
const router = useRouter()
const keyword = ref('')
const appliedKeyword = ref('')
const keywordError = ref('')
const departmentId = ref('')
const topicId = ref('')
const departmentOptions = ref<KbOption[]>([])
const topicOptions = ref<KbOption[]>([])
const page = ref(1)
const pageSize = 8

function previewCard(document: KbDocument): KbCard {
  return {
    cardKey: `preview:${document.id}`,
    id: document.id,
    title: document.title,
    deptName: document.department,
    topicName: topicName(document.topicId),
    versionLabel: document.versionLabel,
    summary: document.summary,
    issuedOn: document.issuedOn,
    updatedAt: document.updatedAt,
    pages: document.pages,
    chunkCount: document.chunkCount,
    chapterTitle: document.chapters?.[0]?.title ?? '',
  }
}

function listCard(item: KbDocumentItem): KbCard {
  return {
    cardKey: `doc:${item.id}`,
    id: item.id,
    title: item.title,
    deptName: item.deptName,
    topicName: item.topicName,
    versionLabel: `第 ${item.versionNo} 版`,
    summary: '',
    issuedOn: '',
    updatedAt: '',
    pages: 0,
    chunkCount: 0,
    chapterTitle: '',
  }
}

function searchCard(item: KbSearchItem): KbCard {
  return {
    cardKey: `search:${item.documentId}:${item.chunkId}`,
    id: item.documentId,
    title: item.title,
    deptName: '',
    topicName: '',
    versionLabel: '',
    summary: item.snippet,
    issuedOn: '',
    updatedAt: '',
    pages: 0,
    chunkCount: 0,
    chapterTitle: item.section,
  }
}

function toOptions(payload: unknown): KbOption[] {
  return extractItems<Record<string, unknown>>(payload).flatMap((item) => {
    const id = item.id
    const name = item.name
    if (typeof id !== 'string' || typeof name !== 'string') return []
    const sortOrder = typeof item.sortOrder === 'number' ? item.sortOrder : undefined
    return [{ id, name, sortOrder }]
  })
}

async function loadOptions(): Promise<void> {
  if (auth.isPreview) {
    departmentOptions.value = DEPARTMENTS.map((name) => ({ id: name, name }))
    topicOptions.value = TOPICS.map((topic) => ({ id: topic.id, name: topic.name }))
    return
  }
  const [departmentPayload, topicPayload] = await Promise.all([
    apiGet<unknown>('/kb/departments').catch(() => []),
    apiGet<unknown>('/kb/topics').catch(() => []),
  ])
  departmentOptions.value = toOptions(departmentPayload)
  topicOptions.value = toOptions(topicPayload)
}

const departmentName = computed(
  () => departmentOptions.value.find((item) => item.id === departmentId.value)?.name ?? '',
)
const topicLabel = computed(
  () => topicOptions.value.find((item) => item.id === topicId.value)?.name ?? '',
)

const { state, data, reload } = useApiData<DocumentPage>(async () => {
  if (auth.isPreview) {
    const query = appliedKeyword.value.toLowerCase()
    const rows = PREVIEW_DOCUMENTS.filter(
      (document) =>
        document.publishStatus === 'published' &&
        (!departmentId.value || document.department === departmentId.value) &&
        (!topicId.value || document.topicId === topicId.value) &&
        (!query ||
          [document.title, document.summary, document.department, document.source, topicName(document.topicId)]
            .join(' ')
            .toLowerCase()
            .includes(query)),
    ).map(previewCard)
    const start = (page.value - 1) * pageSize
    return { items: rows.slice(start, start + pageSize), total: rows.length }
  }

  const params = new URLSearchParams()
  if (departmentId.value) params.set('deptId', departmentId.value)
  if (topicId.value) params.set('topicId', topicId.value)
  params.set('page', String(page.value))
  params.set('pageSize', String(pageSize))

  const endpoint = appliedKeyword.value ? '/kb/search' : '/kb/documents'
  if (appliedKeyword.value) params.set('q', appliedKeyword.value)
  const payload = await apiGet<unknown>(`${endpoint}?${params.toString()}`)
  const items = appliedKeyword.value
    ? extractItems<KbSearchItem>(payload).map(searchCard)
    : extractItems<KbDocumentItem>(payload).map(listCard)
  const record = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : {}
  const total = typeof record.total === 'number' ? record.total : items.length
  return { items, total }
})

const documents = computed(() => data.value?.items ?? [])
const total = computed(() => data.value?.total ?? 0)
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const hasFilters = computed(() => Boolean(appliedKeyword.value || departmentId.value || topicId.value))

function search(): void {
  const next = keyword.value.trim()
  const keywordLength = Array.from(next).length
  if (keywordLength === 1) {
    keywordError.value = '关键词至少需要 2 个字'
    return
  }
  keywordError.value = ''
  appliedKeyword.value = next
  page.value = 1
  reload()
}

function goPage(next: number): void {
  if (next < 1 || next > totalPages.value || next === page.value) return
  page.value = next
  reload()
}

function reset(): void {
  keyword.value = ''
  appliedKeyword.value = ''
  keywordError.value = ''
  departmentId.value = ''
  topicId.value = ''
  page.value = 1
  reload()
}

void loadOptions()
</script>

<template>
  <div class="kb-page">
    <PageHeader
      eyebrow="CampusQ public knowledge base"
      title="知识库"
      description="在这里浏览已发布、可引用的校园制度与服务指南。每条回答的证据，都可以回到这里核对。"
    />

    <section class="kb-hero">
      <div class="kb-hero__copy">
        <span class="kb-hero__tag"><AppIcon name="shield" :size="15" /> 只读 · 已发布文档</span>
        <h2>先找到依据，<br />再提出你的问题。</h2>
        <p>按标题、主题或责任部门检索公开文档。文档的生效日期、版本与章节页码会在阅读页完整列出。</p>
      </div>
      <form class="kb-search" role="search" @submit.prevent="search">
        <label for="kb-keyword" class="sr-only">搜索知识库</label>
        <div class="kb-search__field">
          <AppIcon name="search" :size="19" />
          <input
            id="kb-keyword"
            v-model="keyword"
            type="search"
            placeholder="试试：缓考、奖学金、校园卡…"
            :aria-invalid="keywordError ? 'true' : undefined"
            :aria-describedby="keywordError ? 'kb-keyword-error' : undefined"
            @input="keywordError = ''"
          />
          <button type="submit" class="btn btn-primary btn-sm">检索</button>
        </div>
        <p v-if="keywordError" id="kb-keyword-error" class="kb-search__error" role="alert">
          {{ keywordError }}
        </p>
        <div class="kb-search__filters">
          <label>
            <span>责任部门</span>
            <select v-model="departmentId" class="select">
              <option value="">全部部门</option>
              <option v-for="item in departmentOptions" :key="item.id" :value="item.id">{{ item.name }}</option>
            </select>
          </label>
          <label>
            <span>咨询主题</span>
            <select v-model="topicId" class="select">
              <option value="">全部主题</option>
              <option v-for="topic in topicOptions" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
            </select>
          </label>
          <button type="button" class="btn btn-ghost btn-sm kb-search__apply" @click="search">应用筛选</button>
        </div>
      </form>
      <div class="kb-hero__seal" aria-hidden="true">
        <AppIcon name="book" :size="46" />
        <span>OPEN<br />KNOWLEDGE</span>
      </div>
    </section>

    <div class="kb-toolbar">
      <div>
        <strong>{{ hasFilters ? '检索结果' : '已发布文档' }}</strong>
        <span v-if="!state.loading && !state.error && !state.notImplemented" class="kb-toolbar__count">共 {{ total }} 份</span>
        <span v-if="hasFilters" class="kb-toolbar__filters">
          <template v-if="appliedKeyword">关键词「{{ appliedKeyword }}」</template>
          <template v-if="departmentId"> · {{ departmentName }}</template>
          <template v-if="topicId"> · {{ topicLabel }}</template>
        </span>
      </div>
      <button v-if="hasFilters" type="button" class="btn btn-ghost btn-sm" @click="reset">
        <AppIcon name="x" :size="14" />
        清除筛选
      </button>
    </div>

    <ApiState :state="state" :api-ids="['API-027', 'API-031']" :hint="'知识库文档接口尚未接入，真实文档列表暂不可用。'" @retry="reload">
      <div v-if="documents.length" class="kb-grid">
        <article v-for="(document, index) in documents" :key="document.cardKey" class="kb-card" @click="router.push(`/kb/${document.id}`)">
          <div class="kb-card__stripe" :class="`kb-card__stripe--${index % 4}`"></div>
          <div class="kb-card__body">
            <div class="kb-card__meta">
              <StatusChip v-if="document.topicName" :label="document.topicName" tone="neutral" :dot="false" />
              <span v-if="document.deptName">{{ document.deptName }}</span>
            </div>
            <p v-if="document.chapterTitle" class="kb-card__chapter">{{ document.chapterTitle }}</p>
            <h3>{{ document.title }}</h3>
            <p v-if="document.summary" class="kb-card__summary">{{ document.summary }}</p>
            <dl class="kb-card__facts">
              <div v-if="document.versionLabel"><dt>版本</dt><dd>{{ document.versionLabel }}</dd></div>
              <div v-if="document.issuedOn"><dt>发布日期</dt><dd>{{ document.issuedOn }}</dd></div>
              <div v-if="document.pages"><dt>页数 / 片段</dt><dd>{{ document.pages }} 页 · {{ document.chunkCount }} 段</dd></div>
            </dl>
            <div class="kb-card__foot">
              <span v-if="document.updatedAt">更新于 {{ document.updatedAt }}</span>
              <span v-else />
              <RouterLink :to="`/kb/${document.id}`" class="kb-card__link" @click.stop>
                阅读文档
                <AppIcon name="arrow-up-right" :size="15" />
              </RouterLink>
            </div>
          </div>
        </article>
      </div>
      <div v-else class="panel empty-block kb-empty">
        <AppIcon name="book" :size="32" class="empty-block__icon" />
        <h3>{{ hasFilters ? '没有找到匹配的文档' : '知识库里暂无已发布文档' }}</h3>
        <p>{{ hasFilters ? '换一个关键词，或放宽部门、主题筛选后再试。' : '当管理员完成文档解析、审核与发布后，它会出现在这里。' }}</p>
        <button v-if="hasFilters" type="button" class="btn btn-soft btn-sm" @click="reset">重置筛选条件</button>
      </div>

      <nav v-if="totalPages > 1" class="kb-pagination" aria-label="知识库分页">
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page === 1" @click="goPage(page - 1)">
          <AppIcon name="chevron-left" :size="15" /> 上一页
        </button>
        <span>第 {{ page }} / {{ totalPages }} 页</span>
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page === totalPages" @click="goPage(page + 1)">
          下一页 <AppIcon name="chevron-right" :size="15" />
        </button>
      </nav>
    </ApiState>

    <section class="kb-guidance">
      <div class="kb-guidance__item">
        <span>01</span>
        <div>
          <strong>浏览范围</strong>
          <p>用户端只展示已发布且当前有效的文档；草稿、停用与处理中的文件仅管理员可见。</p>
        </div>
      </div>
      <div class="kb-guidance__item">
        <span>02</span>
        <div>
          <strong>如何阅读引用</strong>
          <p>问答中的角标对应原文片段。阅读页展示版本、页码与章节，便于回到制度原文核对。</p>
        </div>
      </div>
      <div class="kb-guidance__item">
        <span>03</span>
        <div>
          <strong>发现内容有误</strong>
          <p>请在相关回答下提交纠错或补充依据，由工作人员审核；知识库正文不能由用户自行修改。</p>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.kb-page {
  animation: rise-in 0.35s ease both;
}

.kb-hero {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
  gap: 2rem;
  padding: 2.1rem 2.2rem;
  overflow: hidden;
  border-radius: 22px;
  color: #f5f1e2;
  background:
    radial-gradient(circle at 88% 14%, rgb(203 169 105 / 29%), transparent 13rem),
    linear-gradient(122deg, #123f31 0%, #1b5542 55%, #2a6550 100%);
  box-shadow: 0 20px 42px rgb(23 63 48 / 17%);
}

.kb-hero::after {
  position: absolute;
  right: -5rem;
  bottom: -7rem;
  width: 20rem;
  height: 20rem;
  border: 1px solid rgb(242 224 180 / 22%);
  border-radius: 50%;
  box-shadow:
    0 0 0 2.5rem rgb(242 224 180 / 6%),
    0 0 0 5rem rgb(242 224 180 / 4%);
  content: '';
  pointer-events: none;
}

.kb-hero__copy {
  position: relative;
  z-index: 1;
}

.kb-hero__tag {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.27rem 0.65rem;
  border: 1px solid rgb(240 226 193 / 25%);
  border-radius: 99px;
  color: #e9dcc1;
  font-size: 0.69rem;
  letter-spacing: 0.04em;
}

.kb-hero h2 {
  margin: 1rem 0 0.65rem;
  color: #fff8e7;
  font-size: clamp(1.6rem, 2.3vw, 2.25rem);
  line-height: 1.3;
}

.kb-hero p {
  max-width: 28rem;
  color: rgb(241 240 225 / 74%);
  font-size: 0.8rem;
  line-height: 1.8;
}

.kb-search {
  position: relative;
  z-index: 2;
  align-self: center;
  padding: 1rem;
  border: 1px solid rgb(246 236 208 / 24%);
  border-radius: 16px;
  background: rgb(10 36 27 / 39%);
  backdrop-filter: blur(6px);
}

.kb-search__field {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  padding: 0.32rem 0.32rem 0.32rem 0.8rem;
  border-radius: 12px;
  color: var(--forest);
  background: #fffdf8;
}

.kb-search__field input {
  flex: 1;
  min-width: 0;
  height: 2.25rem;
  border: 0;
  outline: 0;
  color: var(--ink);
  background: transparent;
  font-size: 0.82rem;
}

.kb-search__field input::placeholder {
  color: #899083;
}

.kb-search__error {
  margin: 0.4rem 0 0 0.2rem;
  color: #ffd9c2;
  font-size: 0.68rem;
  line-height: 1.5;
}

.kb-search__filters {
  display: grid;
  grid-template-columns: 1fr 1fr auto;
  align-items: end;
  gap: 0.55rem;
  margin-top: 0.8rem;
}

.kb-search__filters label {
  display: grid;
  gap: 0.23rem;
  color: #e8dfcb;
  font-size: 0.64rem;
}

.kb-search__filters .select {
  height: 2.25rem;
  border-color: rgb(239 225 197 / 22%);
  color: #fbf7ea;
  background-color: rgb(255 255 255 / 8%);
}

.kb-search__filters .select option {
  color: var(--ink);
}

.kb-search__apply {
  height: 2.25rem;
  border-color: rgb(239 225 197 / 25%);
  color: #f7eedc;
}

.kb-search__apply:hover {
  border-color: rgb(239 225 197 / 50%);
  color: #fff;
  background: rgb(255 255 255 / 10%);
}

.kb-hero__seal {
  position: absolute;
  top: 1.25rem;
  right: 1.5rem;
  display: flex;
  align-items: center;
  gap: 0.6rem;
  color: rgb(236 218 176 / 30%);
  pointer-events: none;
}

.kb-hero__seal span {
  font-family: var(--font-display);
  font-size: 0.68rem;
  letter-spacing: 0.19em;
  line-height: 1.7;
}

.kb-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.8rem;
  margin: 1.6rem 0 0.85rem;
}

.kb-toolbar strong {
  font-family: var(--font-display);
  font-size: 1.16rem;
}

.kb-toolbar__count,
.kb-toolbar__filters {
  margin-left: 0.55rem;
  color: var(--muted);
  font-size: 0.72rem;
}

.kb-toolbar__filters {
  color: var(--gold-deep);
}

.kb-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1rem;
}

.kb-card {
  display: flex;
  min-height: 17.6rem;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  box-shadow: var(--shadow-sm);
  cursor: pointer;
  transition:
    transform 0.18s ease,
    box-shadow 0.18s ease,
    border-color 0.18s ease;
}

.kb-card:hover {
  border-color: #d2bf9a;
  box-shadow: var(--shadow-md);
  transform: translateY(-3px);
}

.kb-card__stripe {
  flex: none;
  width: 0.36rem;
  background: var(--forest);
}

.kb-card__stripe--1 {
  background: #b18a4a;
}

.kb-card__stripe--2 {
  background: #4c7080;
}

.kb-card__stripe--3 {
  background: #7b684a;
}

.kb-card__body {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-width: 0;
  padding: 1.05rem 1.1rem 0.95rem;
}

.kb-card__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  color: var(--muted);
  font-size: 0.68rem;
}

.kb-card__chapter {
  margin-top: 0.85rem;
  color: var(--gold-deep);
  font-family: var(--font-display);
  font-size: 0.68rem;
  letter-spacing: 0.06em;
}

.kb-card h3 {
  margin: 0.28rem 0 0.48rem;
  font-size: 1.08rem;
  line-height: 1.5;
}

.kb-card__summary {
  color: var(--ink-soft);
  font-size: 0.76rem;
  line-height: 1.75;
}

.kb-card__facts {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 0.3rem;
  margin: auto 0 0;
  padding: 0.75rem 0 0.65rem;
}

.kb-card__facts div {
  min-width: 0;
}

.kb-card__facts dt {
  color: var(--muted);
  font-size: 0.61rem;
}

.kb-card__facts dd {
  margin: 0.1rem 0 0;
  overflow: hidden;
  color: var(--ink-soft);
  font-size: 0.68rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kb-card__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  padding-top: 0.6rem;
  border-top: 1px solid #eee7da;
  color: var(--muted);
  font-size: 0.65rem;
}

.kb-card__link {
  display: inline-flex;
  align-items: center;
  gap: 0.28rem;
  color: var(--forest);
  font-size: 0.72rem;
  font-weight: 600;
}

.kb-empty {
  padding: 2.4rem 1rem;
}

.kb-empty h3 {
  margin: 0.2rem 0;
}

.kb-empty p {
  max-width: 30rem;
  color: var(--muted);
  font-size: 0.78rem;
}

.kb-empty .btn {
  margin-top: 0.5rem;
}

.kb-pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.8rem;
  margin-top: 1rem;
  color: var(--muted);
  font-size: 0.73rem;
}

.kb-guidance {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 1rem;
  margin-top: 1.6rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--line);
}

.kb-guidance__item {
  display: flex;
  gap: 0.65rem;
}

.kb-guidance__item > span {
  color: var(--gold-deep);
  font-family: var(--font-display);
  font-size: 0.8rem;
}

.kb-guidance__item strong {
  display: block;
  font-size: 0.78rem;
}

.kb-guidance__item p {
  margin-top: 0.25rem;
  color: var(--muted);
  font-size: 0.7rem;
  line-height: 1.7;
}

@media (max-width: 1050px) {
  .kb-hero {
    grid-template-columns: 1fr;
    gap: 1.25rem;
  }

  .kb-search {
    max-width: 41rem;
  }
}

@media (max-width: 760px) {
  .kb-hero {
    padding: 1.3rem;
  }

  .kb-hero__seal {
    display: none;
  }

  .kb-grid,
  .kb-guidance {
    grid-template-columns: 1fr;
  }

  .kb-search__filters {
    grid-template-columns: 1fr 1fr;
  }

  .kb-search__apply {
    grid-column: 1 / -1;
  }

  .kb-card__facts {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
