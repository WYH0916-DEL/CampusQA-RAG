<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError } from '@/api/http'
import {
  fetchDepartments,
  fetchKbDocuments,
  fetchKbSearch,
  fetchTopics,
  firstQueryValue,
  sanitizeKbIdQuery,
  sanitizePageQuery,
  type KbSearchPageResult,
} from '@/api/knowledge'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import FavoriteButton from '@/components/FavoriteButton.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { DEPARTMENTS, PREVIEW_DOCUMENTS, TOPICS, topicName } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { DocKind, KbDocument, KbDocumentItem, KbOption, KbSearchItem } from '@/types/domain'
import { highlightSegments } from '@/utils/highlight'
import { DOC_KIND_LABELS, DOC_KIND_TONES, parseDocKind } from '@/utils/labels'

interface KbCard {
  cardKey: string
  id: string
  title: string
  deptName: string
  topicName: string
  versionLabel: string
  summary?: string
  chapterTitle?: string
  docKind: DocKind
}

interface DocumentPage {
  items: KbCard[]
  total: number
}

type TopicOptionsState = 'loading' | 'ready' | 'todo' | 'error'

const pageSize = 8
const searchPageSize = 10
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

const questionText = ref('')
const searchText = ref(firstQueryValue(route.query.q).trim())
const searchHint = ref('')
const departmentOptions = ref<KbOption[]>([])
const topicOptions = ref<KbOption[]>([])
const departmentOptionsLoading = ref(false)
const departmentOptionsError = ref('')
const topicOptionsState = ref<TopicOptionsState>('loading')
const topicOptionsError = ref('')

// URL query 是筛选与页码的唯一数据源：改下拉框立即生效并回第 1 页，返回/刷新不丢条件。
const departmentId = computed<string>({
  get: () =>
    auth.isPreview ? firstQueryValue(route.query.deptId) : sanitizeKbIdQuery(route.query.deptId),
  set: (value) => updateFilters(value, topicId.value),
})
const topicId = computed<string>({
  get: () =>
    auth.isPreview ? firstQueryValue(route.query.topicId) : sanitizeKbIdQuery(route.query.topicId),
  set: (value) => updateFilters(departmentId.value, value),
})
const currentPage = computed(() => sanitizePageQuery(route.query.page))
const isKbRoute = computed(() => route.name === 'kb' || route.path === '/kb')
const searchQuery = computed(() => {
  if (!isKbRoute.value) return ''
  const raw = firstQueryValue(route.query.q).trim()
  return raw.length >= 2 && raw.length <= 100 ? raw : ''
})
const searchActive = computed(() => searchQuery.value !== '')

function buildQuery(
  deptId: string,
  selectedTopicId: string,
  page: number,
  keyword = searchQuery.value,
): Record<string, string> {
  const query: Record<string, string> = {}
  if (deptId) query.deptId = deptId
  if (selectedTopicId) query.topicId = selectedTopicId
  if (keyword) query.q = keyword
  if (page > 1) query.page = String(page)
  return query
}

function updateFilters(deptId: string, selectedTopicId: string): void {
  void router.push({ name: 'kb', query: buildQuery(deptId, selectedTopicId, 1) })
}

function toggleTopic(id: string): void {
  topicId.value = topicId.value === id ? '' : id
}

function goPage(next: number): void {
  if (next < 1 || next > totalPages.value || next === currentPage.value) return
  void router.push({
    name: 'kb',
    query: buildQuery(departmentId.value, topicId.value, next),
  })
}

function resetFilters(): void {
  void router.push({
    name: 'kb',
    query: searchQuery.value ? { q: searchQuery.value } : {},
  })
}

function submitSearch(): void {
  const keyword = searchText.value.trim()
  if (keyword.length < 2) {
    searchHint.value = '请输入至少 2 个字符后再检索。'
    return
  }
  if (keyword.length > 100) {
    searchHint.value = '关键词不能超过 100 个字符。'
    return
  }
  searchHint.value = ''
  void router.push({
    name: 'kb',
    query: buildQuery(departmentId.value, topicId.value, 1, keyword),
  })
}

function clearSearch(): void {
  searchHint.value = ''
  searchText.value = ''
  void router.push({
    name: 'kb',
    query: buildQuery(departmentId.value, topicId.value, 1, ''),
  })
}

function askFromSearch(): void {
  void router.push({ name: 'chat', query: searchQuery.value ? { q: searchQuery.value } : {} })
}

function askQuestion(): void {
  const question = questionText.value.trim()
  void router.push({ name: 'chat', query: question ? { q: question } : {} })
}

function listCard(item: KbDocumentItem): KbCard {
  return {
    cardKey: `doc:${item.id}`,
    id: item.id,
    title: item.title,
    deptName: item.deptName,
    topicName: item.topicName,
    versionLabel: `第 ${item.versionNo} 版`,
    docKind: parseDocKind(item.docKind),
  }
}

function previewCard(document: KbDocument): KbCard {
  return {
    cardKey: `preview:${document.id}`,
    id: document.id,
    title: document.title,
    deptName: document.department,
    topicName: topicName(document.topicId),
    versionLabel: document.versionLabel,
    summary: document.summary,
    chapterTitle: document.chapters?.[0]?.title ?? '',
    docKind: parseDocKind(document.docKind),
  }
}

async function loadDepartments(): Promise<void> {
  departmentOptionsError.value = ''
  if (auth.isPreview) {
    departmentOptions.value = DEPARTMENTS.map((name) => ({ id: name, name }))
    return
  }
  departmentOptionsLoading.value = true
  try {
    departmentOptions.value = await fetchDepartments()
  } catch (error) {
    departmentOptions.value = []
    departmentOptionsError.value =
      error instanceof ApiError
        ? `部门选项加载失败：${error.message}`
        : '部门选项加载失败，请稍后重试。'
  } finally {
    departmentOptionsLoading.value = false
  }
}

async function loadTopics(): Promise<void> {
  topicOptionsError.value = ''
  if (auth.isPreview) {
    topicOptions.value = TOPICS.map((topic) => ({ id: topic.id, name: topic.name }))
    topicOptionsState.value = 'ready'
    return
  }
  topicOptionsState.value = 'loading'
  try {
    topicOptions.value = await fetchTopics()
    topicOptionsState.value = 'ready'
  } catch (error) {
    topicOptions.value = []
    if (error instanceof ApiError && (error.status === 501 || error.code === 'NOT_IMPLEMENTED')) {
      topicOptionsState.value = 'todo'
    } else {
      topicOptionsState.value = 'error'
      topicOptionsError.value =
        error instanceof ApiError
          ? `主题选项加载失败：${error.message}`
          : '主题选项加载失败，请检查网络后重试。'
    }
  }
}

const {
  state: listState,
  data: listData,
  reload: reloadList,
} = useApiData<DocumentPage>(async () => {
  if (searchActive.value) return { items: [], total: 0 }
  if (auth.isPreview) {
    const rows = PREVIEW_DOCUMENTS.filter(
      (document) =>
        document.publishStatus === 'published' &&
        (!departmentId.value || document.department === departmentId.value) &&
        (!topicId.value || document.topicId === topicId.value),
    ).map(previewCard)
    const start = (currentPage.value - 1) * pageSize
    return { items: rows.slice(start, start + pageSize), total: rows.length }
  }

  const result = await fetchKbDocuments({
    deptId: departmentId.value,
    topicId: topicId.value,
    page: currentPage.value,
    pageSize,
  })
  return { items: result.items.map(listCard), total: result.total }
})

const {
  state: searchState,
  data: searchData,
  reload: reloadSearch,
} = useApiData<KbSearchPageResult>(async () => {
  if (!searchActive.value) {
    return { items: [], page: currentPage.value, pageSize: searchPageSize, total: 0 }
  }
  if (auth.isPreview) {
    return { items: [], page: currentPage.value, pageSize: searchPageSize, total: 0 }
  }
  return fetchKbSearch({
    q: searchQuery.value,
    deptId: departmentId.value,
    topicId: topicId.value,
    page: currentPage.value,
    pageSize: searchPageSize,
  })
})

const documents = computed(() => listData.value?.items ?? [])
const searchResults = computed(() => searchData.value?.items ?? [])
const total = computed(() =>
  searchActive.value ? (searchData.value?.total ?? 0) : (listData.value?.total ?? 0),
)
const totalPages = computed(() =>
  Math.max(1, Math.ceil(total.value / (searchActive.value ? searchPageSize : pageSize))),
)
const hasFilters = computed(() => Boolean(departmentId.value || topicId.value))

function resultLink(item: KbSearchItem): string {
  const query = new URLSearchParams({ chunk: item.chunkId })
  if (item.pageStart !== null) query.set('page', String(item.pageStart))
  return `/kb/${item.documentId}?${query.toString()}`
}

const departmentLabel = computed(
  () =>
    departmentOptions.value.find((item) => item.id === departmentId.value)?.name ??
    (departmentId.value ? `部门 #${departmentId.value}` : ''),
)
const topicLabel = computed(
  () =>
    topicOptions.value.find((item) => item.id === topicId.value)?.name ??
    (topicId.value ? `主题 #${topicId.value}` : ''),
)

const topicOptionsNotice = computed(() => {
  if (topicOptionsState.value === 'todo') {
    return '主题选项接口（API-026）尚未挂载，主题分类暂不可用，可先按部门筛选浏览。'
  }
  if (topicOptionsState.value === 'error') {
    return topicOptionsError.value || '主题选项加载失败，请稍后重试。'
  }
  if (topicOptionsState.value === 'ready' && topicOptions.value.length === 0) {
    return '当前暂无可用的主题分类选项。'
  }
  return ''
})

// 翻页/切筛选时由路由 query 驱动重新加载；useApiData 内置序号防竞态。
watch([departmentId, topicId, currentPage, searchQuery], () => {
  if (!isKbRoute.value) return
  if (searchActive.value) void reloadSearch()
  else void reloadList()
})

watch(
  () => firstQueryValue(route.query.q),
  (value) => {
    searchText.value = value.trim()
    searchHint.value = ''
  },
)

// 数据量变化导致当前页越界时自动回落到最后有效页，避免误报空状态。
watch(listData, (result) => {
  if (searchActive.value) return
  if (!result || listState.loading || listState.error || listState.notImplemented) return
  const maxPage = Math.max(1, Math.ceil(result.total / pageSize))
  if (currentPage.value > maxPage) {
    void router.replace({
      name: 'kb',
      query: buildQuery(departmentId.value, topicId.value, maxPage),
    })
  }
})

watch(searchData, (result) => {
  if (!searchActive.value || !result || searchState.loading || searchState.error) return
  const maxPage = Math.max(1, Math.ceil(result.total / searchPageSize))
  if (currentPage.value > maxPage) {
    void router.replace({
      name: 'kb',
      query: buildQuery(departmentId.value, topicId.value, maxPage),
    })
  }
})

void loadDepartments()
void loadTopics()
</script>

<template>
  <div class="kb-page">
    <PageHeader title="知识库" description="浏览已发布、可引用的校园制度与服务指南。" />

    <section class="kb-search-panel panel">
      <div class="kb-search">
        <details class="kb-ask-drawer">
          <summary><AppIcon name="spark" :size="15" /> 想直接问答案？去智能咨询</summary>
          <form class="kb-ask" role="search" @submit.prevent="askQuestion">
            <div class="kb-search__field">
              <input
                id="kb-ask-input"
                v-model="questionText"
                type="search"
                aria-label="向智能咨询提问"
                placeholder="输入问题，例如：缓考怎么申请？"
              />
              <button type="submit" class="btn btn-soft btn-sm">去智能咨询</button>
            </div>
          </form>
        </details>
        <form class="kb-fulltext" role="search" @submit.prevent="submitSearch">
          <div class="kb-search__field">
            <AppIcon name="search" :size="19" />
            <input
              id="kb-search-input"
              v-model="searchText"
              type="search"
              maxlength="100"
              aria-label="全文检索已发布文档"
              placeholder="搜索已发布文档，例如：转专业"
            />
            <button type="submit" class="btn btn-primary btn-sm">检索</button>
          </div>
          <p v-if="searchHint" class="kb-search__error" role="alert">{{ searchHint }}</p>
        </form>
        <p v-if="departmentOptionsLoading" class="kb-search__hint">正在加载部门选项…</p>
        <p v-if="departmentOptionsError" class="kb-search__error" role="alert">
          {{ departmentOptionsError }}
          <button type="button" class="kb-inline-retry" @click="loadDepartments">重试</button>
        </p>
      </div>
    </section>

    <section class="kb-topic-nav" aria-label="主题分类导航">
      <div class="kb-search__filters">
        <select v-model="departmentId" class="select" aria-label="责任部门">
          <option value="">全部部门</option>
          <option v-for="item in departmentOptions" :key="item.id" :value="item.id">
            {{ item.name }}
          </option>
        </select>
        <select v-model="topicId" class="select" aria-label="咨询主题">
          <option value="">全部主题</option>
          <option v-for="topic in topicOptions" :key="topic.id" :value="topic.id">
            {{ topic.name }}
          </option>
        </select>
        <button
          type="button"
          class="btn btn-ghost btn-sm kb-search__apply"
          :disabled="!hasFilters"
          @click="resetFilters"
        >
          清除
        </button>
      </div>
      <div v-if="topicOptionsState === 'loading'" class="kb-topic-nav__loading">
        正在加载主题选项…
      </div>
      <div v-else-if="topicOptions.length" class="kb-topic-nav__chips">
        <button
          type="button"
          class="topic-chip"
          :class="{ 'is-active': !topicId }"
          :aria-pressed="!topicId"
          @click="topicId = ''"
        >
          全部主题
        </button>
        <button
          v-for="topic in topicOptions"
          :key="topic.id"
          type="button"
          class="topic-chip"
          :class="{ 'is-active': topicId === topic.id }"
          :aria-pressed="topicId === topic.id"
          @click="toggleTopic(topic.id)"
        >
          {{ topic.name }}
        </button>
      </div>
      <div
        v-if="topicOptionsNotice"
        class="kb-topic-nav__notice"
        :role="topicOptionsState === 'error' ? 'alert' : 'status'"
      >
        <span>{{ topicOptionsNotice }}</span>
        <button type="button" class="btn btn-soft btn-sm" @click="loadTopics">重新加载</button>
      </div>
    </section>

    <div class="kb-toolbar">
      <div>
        <strong>{{
          searchActive ? '全文检索结果' : hasFilters ? '分类筛选结果' : '已发布文档'
        }}</strong>
        <span
          v-if="
            searchActive
              ? !searchState.loading && !searchState.error
              : !listState.loading && !listState.error && !listState.notImplemented
          "
          class="kb-toolbar__count"
          >共 {{ total }} {{ searchActive ? '条' : '份' }}</span
        >
        <span v-if="searchActive" class="kb-toolbar__filters">关键词“{{ searchQuery }}”</span>
        <span v-if="hasFilters" class="kb-toolbar__filters">
          <template v-if="departmentId">{{ departmentLabel }}</template>
          <template v-if="departmentId && topicId"> · </template>
          <template v-if="topicId">{{ topicLabel }}</template>
        </span>
      </div>
      <div class="kb-toolbar__actions">
        <button v-if="searchActive" type="button" class="btn btn-ghost btn-sm" @click="clearSearch">
          <AppIcon name="x" :size="14" />
          清除关键词
        </button>
        <button v-if="hasFilters" type="button" class="btn btn-ghost btn-sm" @click="resetFilters">
          <AppIcon name="x" :size="14" />
          清除筛选
        </button>
      </div>
    </div>

    <ApiState
      v-if="!searchActive"
      :state="listState"
      :api-ids="['API-027']"
      :hint="'部门/主题浏览接口（API-027）尚未接入，真实文档列表暂不可用。'"
      @retry="reloadList"
    >
      <div v-if="documents.length" class="kb-grid">
        <article
          v-for="document in documents"
          :key="document.cardKey"
          class="kb-card"
        >
          <div class="kb-card__body">
            <div class="kb-card__meta">
              <StatusChip
                v-if="document.topicName"
                :label="document.topicName"
                tone="neutral"
                :dot="false"
              />
              <StatusChip
                v-if="document.docKind !== 'policy'"
                :label="DOC_KIND_LABELS[document.docKind]"
                :tone="DOC_KIND_TONES[document.docKind]"
                :dot="false"
              />
              <span v-if="document.deptName">{{ document.deptName }}</span>
            </div>
            <p v-if="document.docKind === 'form'" class="kb-kind-note">仅供下载参考，非政策依据</p>
            <p v-if="document.chapterTitle" class="kb-card__chapter">{{ document.chapterTitle }}</p>
            <h3>
              <RouterLink :to="`/kb/${document.id}`" class="kb-title-link">
                {{ document.title }}
              </RouterLink>
            </h3>
            <p v-if="document.summary" class="kb-card__summary">{{ document.summary }}</p>
            <dl v-if="document.versionLabel" class="kb-card__facts">
              <div>
                <dt>当前版本</dt>
                <dd>{{ document.versionLabel }}</dd>
              </div>
            </dl>
            <div class="kb-card__foot">
              <FavoriteButton target-type="document" :target-id="document.id" />
              <span class="kb-card__link">
                阅读文档
                <AppIcon name="arrow-up-right" :size="15" />
              </span>
            </div>
          </div>
        </article>
      </div>
      <div v-else class="panel empty-block kb-empty">
        <AppIcon name="book" :size="32" class="empty-block__icon" />
        <h3>{{ hasFilters ? '没有找到匹配的文档' : '知识库里暂无已发布文档' }}</h3>
        <p>
          {{
            hasFilters
              ? '换个部门或主题，或者清除筛选条件后再试。'
              : '当管理员完成文档解析、审核与发布后，它会出现在这里。'
          }}
        </p>
        <button v-if="hasFilters" type="button" class="btn btn-soft btn-sm" @click="resetFilters">
          重置筛选条件
        </button>
      </div>

      <nav v-if="totalPages > 1" class="kb-pagination" aria-label="知识库分页">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="currentPage === 1"
          @click="goPage(currentPage - 1)"
        >
          <AppIcon name="chevron-left" :size="15" /> 上一页
        </button>
        <span>第 {{ currentPage }} / {{ totalPages }} 页</span>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="currentPage === totalPages"
          @click="goPage(currentPage + 1)"
        >
          下一页 <AppIcon name="chevron-right" :size="15" />
        </button>
      </nav>
    </ApiState>

    <ApiState
      v-else
      :state="searchState"
      :api-ids="['API-031']"
      hint="知识库全文检索接口（API-031）暂不可用，可稍后重试或清空关键词继续浏览。"
      @retry="reloadSearch"
    >
      <div v-if="searchResults.length" class="kb-search-results">
        <article
          v-for="item in searchResults"
          :key="`${item.documentId}:${item.chunkId}`"
          class="panel kb-result"
        >
          <div class="kb-result__meta">
            <StatusChip :label="item.section" tone="neutral" :dot="false" />
            <StatusChip
              v-if="item.docKind && item.docKind !== 'policy'"
              :label="DOC_KIND_LABELS[item.docKind]"
              :tone="DOC_KIND_TONES[item.docKind]"
              :dot="false"
            />
            <span v-if="item.docKind === 'form'" class="kb-kind-note">仅供下载参考，非政策依据</span>
            <span v-if="item.pageStart !== null" class="kb-result__page">
              第 {{ item.pageStart
              }}<template v-if="item.pageEnd !== null && item.pageEnd !== item.pageStart"
                >–{{ item.pageEnd }}</template
              >
              页
            </span>
          </div>
          <h3>{{ item.title }}</h3>
          <p class="kb-result__snippet">
            <template
              v-for="(segment, index) in highlightSegments(item.snippet, item.highlights)"
              :key="index"
            >
              <mark v-if="segment.highlighted" class="kb-result__mark">{{ segment.text }}</mark>
              <template v-else>{{ segment.text }}</template>
            </template>
          </p>
          <RouterLink :to="resultLink(item)" class="kb-card__link">
            定位原文
            <AppIcon name="arrow-up-right" :size="15" />
          </RouterLink>
        </article>
      </div>
      <div v-else class="panel empty-block kb-empty">
        <AppIcon name="search" :size="32" class="empty-block__icon" />
        <h3>未找到与“{{ searchQuery }}”匹配的内容</h3>
        <p>可以换个关键词或放宽部门、主题筛选，也可以直接去智能咨询提问。</p>
        <div class="kb-search-empty__actions">
          <button type="button" class="btn btn-soft btn-sm" @click="clearSearch">清空关键词</button>
          <button type="button" class="btn btn-primary btn-sm" @click="askFromSearch">
            去智能咨询
          </button>
        </div>
      </div>
      <nav v-if="totalPages > 1" class="kb-pagination" aria-label="全文检索分页">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="currentPage === 1"
          @click="goPage(currentPage - 1)"
        >
          <AppIcon name="chevron-left" :size="15" /> 上一页
        </button>
        <span>第 {{ currentPage }} / {{ totalPages }} 页</span>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="currentPage === totalPages"
          @click="goPage(currentPage + 1)"
        >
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

.kb-ask__label {
  display: block;
  margin: 0 0 0.4rem 0.2rem;
  color: #e8dfcb;
  font-size: 0.66rem;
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
  font-size: 0.8rem;
}

.kb-search__field input::placeholder {
  color: #899083;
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

.kb-search__apply:hover:not(:disabled) {
  border-color: rgb(239 225 197 / 50%);
  color: #fff;
  background: rgb(255 255 255 / 10%);
}

.kb-search__apply:disabled {
  opacity: 0.5;
}

.kb-search__hint {
  margin: 0.45rem 0 0 0.2rem;
  color: #e8dfcb;
  font-size: 0.66rem;
}

.kb-search__error {
  margin: 0.45rem 0 0 0.2rem;
  color: #ffd9c2;
  font-size: 0.7rem;
  line-height: 1.5;
}

.kb-inline-retry {
  margin-left: 0.45rem;
  padding: 0.1rem 0.45rem;
  border: 1px solid rgb(255 217 194 / 45%);
  border-radius: 6px;
  color: #fff1e6;
  background: rgb(255 255 255 / 8%);
  cursor: pointer;
  font-size: 0.66rem;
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

.kb-topic-nav {
  margin-top: 1.25rem;
  padding: 1rem 1.2rem;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
  box-shadow: var(--shadow-sm);
}

.kb-topic-nav__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.8rem;
  margin-bottom: 0.75rem;
}

.kb-topic-nav__head strong {
  font-family: var(--font-display);
  font-size: 0.95rem;
}

.kb-topic-nav__head span {
  color: var(--muted);
  font-size: 0.68rem;
}

.kb-topic-nav__loading {
  color: var(--muted);
  font-size: 0.76rem;
}

.kb-topic-nav__chips {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}

.topic-chip {
  padding: 0.42rem 0.85rem;
  border: 1px solid #e3dccb;
  border-radius: 99px;
  color: var(--ink-soft);
  background: #fffdf8;
  cursor: pointer;
  font-size: 0.75rem;
  transition:
    border-color 0.16s ease,
    color 0.16s ease,
    background 0.16s ease;
}

.topic-chip:hover {
  border-color: var(--forest);
  color: var(--forest);
}

.topic-chip.is-active {
  border-color: var(--forest);
  color: #fffdf8;
  background: var(--forest);
  font-weight: 600;
}

.kb-topic-nav__notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  padding: 0.65rem 0.85rem;
  border: 1px dashed #dcc99f;
  border-radius: 10px;
  color: var(--gold-deep);
  background: #fffaf0;
  font-size: 0.74rem;
  line-height: 1.6;
}

.kb-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.8rem;
  margin: 1.5rem 0 0.85rem;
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
  position: relative;
  display: flex;
  min-height: 15rem;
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

.kb-title-link::after {
  position: absolute;
  inset: 0;
  content: '';
}

.kb-card__foot > :first-child {
  position: relative;
  z-index: 1;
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
  font-size: 0.78rem;
}

.kb-card__chapter {
  margin-top: 0.85rem;
  color: var(--gold-deep);
  font-family: var(--font-display);
  font-size: 0.68rem;
  letter-spacing: 0.06em;
}

.kb-card h3 {
  margin: 0.45rem 0 0.48rem;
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
  font-family: var(--font-mono);
  margin: auto 0 0;
  padding: 0.75rem 0 0.65rem;
}

.kb-card__facts div {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  min-width: 0;
}

.kb-card__facts dt {
  color: var(--muted);
  flex: none;
  font: 0.75rem var(--font-body);
}

.kb-card__facts dd {
  margin: 0;
  overflow-wrap: anywhere;
  color: var(--ink-soft);
  font-size: 0.75rem;
}

.kb-card__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
  margin-top: auto;
  padding-top: 0.6rem;
  border-top: 1px solid #eee7da;
  color: var(--muted);
  font-size: 0.78rem;
}

.kb-card__link {
  display: inline-flex;
  align-items: center;
  gap: 0.28rem;
  color: var(--forest);
  font-size: 0.825rem;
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

.kb-fulltext {
  display: grid;
  gap: 0.45rem;
  margin-top: 0.8rem;
}

.kb-fulltext .kb-ask__label {
  margin-bottom: 0.45rem;
}

.kb-toolbar__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  justify-content: flex-end;
}

.kb-search-results {
  display: grid;
  gap: 0.85rem;
}

.kb-result {
  display: grid;
  gap: 0.55rem;
  padding: 1.15rem 1.25rem;
}

.kb-result__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.55rem;
  color: var(--muted, #68736d);
  font-size: 0.76rem;
}

.kb-result h3 {
  margin: 0;
  color: var(--ink, #1b3a2f);
  font-size: 1.05rem;
}

.kb-result__snippet {
  margin: 0;
  color: #3d4a43;
  font-size: 0.86rem;
  line-height: 1.75;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.kb-result__mark {
  padding: 0 0.15em;
  border-radius: 4px;
  background: #fbe6a2;
  color: inherit;
}

.kb-search-empty__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0.55rem;
  justify-content: center;
  margin-top: 0.75rem;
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

  .kb-topic-nav__head {
    flex-direction: column;
    gap: 0.2rem;
  }

}
.kb-kind-note {
  margin: 0.2rem 0 0;
  color: var(--muted);
  font-size: 0.72rem;
}

</style>
