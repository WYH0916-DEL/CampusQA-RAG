<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'

import { listFavorites, type FavoriteViewRecord } from '@/api/favorites'
import { ApiError, apiGet } from '@/api/http'
import { fetchPreviewPdf } from '@/api/preview'
import ApiState from '@/components/ApiState.vue'
import AppIcon from '@/components/AppIcon.vue'
import FavoriteButton from '@/components/FavoriteButton.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusChip from '@/components/StatusChip.vue'
import { useApiData } from '@/composables/useApiData'
import { findDocument, findTopic, getPreviewPages } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import type { DocumentChapter, KbDocument, PreviewPage } from '@/types/domain'
import { campusTime } from '@/utils/campusTime'
import { DOC_KIND_LABELS, DOC_KIND_TONES, parseDocKind } from '@/utils/labels'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const PdfPreview = defineAsyncComponent(() => import('@/components/PdfPreview.vue'))

const documentId = computed(() => String(route.params.documentId ?? ''))
const chunkId = computed(() => (typeof route.query.chunk === 'string' ? route.query.chunk : ''))
const citationId = computed(() =>
  typeof route.query.citationId === 'string' && /^[1-9][0-9]{0,18}$/.test(route.query.citationId)
    ? route.query.citationId
    : '',
)
function positiveNumber(value: unknown): number | undefined {
  if (typeof value !== 'number' && (typeof value !== 'string' || !/^[1-9]\d*$/.test(value))) return
  const number = Number(value)
  return Number.isInteger(number) && number > 0 && number <= 2_147_483_647 ? number : undefined
}

const requestedVersion = computed(() => positiveNumber(route.query.versionNo))
const invalidVersion = computed(() => route.query.versionNo !== undefined && !requestedVersion.value)
const pdfPageCount = ref(0)
const fromAnswer = computed(() => Boolean(chunkId.value || route.query.citationId !== undefined))
const tocOpen = ref(false)
const answerPath = computed(() => {
  const session = route.query.session
  return typeof session === 'string' && /^[1-9]\d{0,18}$/.test(session) ? `/chat/${session}` : '/chat'
})

function unwrapRecord(payload: unknown): Record<string, unknown> {
  let current: unknown = payload
  for (let depth = 0; depth < 3; depth += 1) {
    if (!current || typeof current !== 'object' || Array.isArray(current)) return {}
    const record = current as Record<string, unknown>
    if (typeof record.id === 'string') return record
    if (record.data && typeof record.data === 'object') current = record.data
    else if (record.document && typeof record.document === 'object') current = record.document
    else if (record.item && typeof record.item === 'object') current = record.item
    else return record
  }
  return {}
}

type ReaderDocument = KbDocument & { topicName?: string; previewAvailable?: boolean; versionNo?: number }

function asOptionalString(value: unknown): string | undefined {
  return typeof value === 'string' && value.length > 0 ? value : undefined
}

/** 将 API-028 详情 DTO（deptName/policy/versionNo 等）映射为阅读页视图模型，缺失展示字段安全兜底。 */
function mapReaderDocument(payload: unknown): ReaderDocument {
  const record = unwrapRecord(payload)
  const policy =
    record.policy && typeof record.policy === 'object' ? (record.policy as Record<string, unknown>) : {}
  const chapters = Array.isArray(record.chapters)
    ? record.chapters
        .map((item) => {
          const chapter = item && typeof item === 'object' ? (item as Record<string, unknown>) : {}
          return { title: String(chapter.title ?? ''), page: Number(chapter.page ?? 1) || 1 }
        })
        .filter((chapter) => chapter.title.length > 0)
    : []
  const versionNo = Number(record.versionNo ?? 0) || 0
  const department = String(record.department ?? record.deptName ?? '')
  return {
    id: String(record.id ?? ''),
    title: String(record.title ?? ''),
    department,
    topicId: String(record.topicId ?? ''),
    topicName: asOptionalString(record.topicName),
    versionNo,
    versionLabel: String(record.versionLabel || (versionNo > 0 ? `第 ${versionNo} 版` : '')),
    issuedOn: String(record.issuedOn ?? policy.issuedOn ?? ''),
    validFrom: asOptionalString(record.validFrom ?? policy.validFrom),
    validTo: asOptionalString(record.validTo ?? policy.validTo),
    updatedAt: String(record.updatedAt ?? ''),
    pages: Number(record.pages ?? 0) || 0,
    chunkCount: Number(record.chunkCount ?? 0) || 0,
    summary: String(record.summary ?? ''),
    source: String(record.source || policy.sourceUrl || ''),
    owner: String(record.owner ?? department),
    parseStatus: 'ready',
    publishStatus: 'published',
    chapters,
    fileType: asOptionalString(record.fileType),
    previewAvailable: typeof record.previewAvailable === 'boolean' ? record.previewAvailable : undefined,
    docKind: parseDocKind(record.docKind),
    issuer: typeof record.issuer === 'string' && record.issuer ? record.issuer : null,
  }
}

const documentData = useApiData<ReaderDocument>(async () => {
  if (auth.isPreview) {
    const found = findDocument(documentId.value)
    if (!found || found.publishStatus !== 'published') throw new Error('文档不存在或尚未发布，请返回知识库重新选择。')
    return found
  }
  return mapReaderDocument(await apiGet(`/kb/documents/${documentId.value}`))
})
const currentDocument = computed(() => {
  const result = documentData.data.value
  return result?.id === documentId.value ? result : null
})
const sourceLink = computed(() => {
  const source = currentDocument.value?.source?.trim()
  if (!source) return null
  try {
    const url = new URL(source)
    return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url : null
  } catch {
    return null
  }
})

const previewPages = computed<PreviewPage[]>(() => {
  if (!auth.isPreview) return []
  const found = findDocument(documentId.value)
  return found?.publishStatus === 'published' ? getPreviewPages(found) : []
})

const chunkData = useApiData<Record<string, unknown> | null>(async () => {
  if (!chunkId.value) return null
  if (auth.isPreview) return null
  if (route.query.citationId !== undefined && !citationId.value) return null
  const suffix = citationId.value ? `?citationId=${encodeURIComponent(citationId.value)}` : ''
  const chunk = unwrapRecord(await apiGet(`/kb/chunks/${chunkId.value}${suffix}`))
  return String(chunk.documentId) === documentId.value ? chunk : null
}, { immediate: false })

/** 判断当前片段返回是否为降级引用快照（API-030 snapshot=true）。 */
const isChunkSnapshot = computed(() =>
  chunkData.data.value?.snapshot === true || chunkData.data.value?.contentSource === 'citation_snapshot',
)
const chunkVersion = computed(() => positiveNumber(chunkData.data.value?.versionNo))
const chunkPageStart = computed(() => positiveNumber(chunkData.data.value?.page))
const chunkPageLabel = computed(() => {
  const start = chunkPageStart.value
  if (!start) return ''
  const end = positiveNumber(chunkData.data.value?.pageEnd)
  return end && end > start ? `第 ${start}–${end} 页` : `第 ${start} 页`
})
const currentPage = computed(() => {
  if (!auth.isPreview && fromAnswer.value && !chunkPageStart.value) return 0
  if (route.query.page !== undefined) return positiveNumber(route.query.page) ?? 0
  if (auth.isPreview) return previewPages.value[0]?.page ?? 1
  return fromAnswer.value ? chunkPageStart.value ?? 0 : 1
})
const matchingChunkVersion = computed(() =>
  Boolean(chunkVersion.value && (!requestedVersion.value || requestedVersion.value === chunkVersion.value)),
)
const previewVersion = computed(() => {
  if (auth.isPreview || invalidVersion.value) return null
  if (!fromAnswer.value) return requestedVersion.value
  if (isChunkSnapshot.value || !matchingChunkVersion.value || !chunkPageStart.value) return null
  return chunkVersion.value ?? null
})
let previewRequest: AbortController | undefined
const pdfData = useApiData<Uint8Array | null>(async () => {
  previewRequest?.abort()
  const versionNo = previewVersion.value
  if (versionNo === null) return null
  previewRequest = new AbortController()
  return fetchPreviewPdf(documentId.value, { versionNo, signal: previewRequest.signal })
}, { immediate: false })
onBeforeUnmount(() => previewRequest?.abort())

const locationWarning = computed(() => {
  if (auth.isPreview || chunkData.state.loading) return ''
  const sourceVersion = chunkVersion.value ?? requestedVersion.value
  const error = pdfData.state.rawError
  const details = error instanceof ApiError ? error.details as { currentVersion?: unknown } : undefined
  const onlineVersion = positiveNumber(details?.currentVersion)
    ?? positiveNumber(chunkData.data.value?.currentVersionNo) ?? currentDocument.value?.versionNo
  if (isChunkSnapshot.value || pdfData.state.errorCode === 'VERSION_CHANGED'
    || (sourceVersion && onlineVersion && sourceVersion !== onlineVersion)) {
    const source = sourceVersion ? `引用为第 ${sourceVersion} 版，` : ''
    const online = onlineVersion ? `当前文档为第 ${onlineVersion} 版。` : ''
    return `${source}${online}无法定位原页，请核对保留的引用片段。`
  }
  if (invalidVersion.value) return '版本号无效，无法定位原页。'
  if (fromAnswer.value && !matchingChunkVersion.value) {
    return '无法核对原文版本，请返回原回答查看引用。'
  }
  if (!currentPage.value) return '没有可靠的页码，无法定位原页，请核对章节与原文片段。'
  if (pdfPageCount.value && currentPage.value > pdfPageCount.value) {
    return `无法定位第 ${currentPage.value} 页，PDF 共 ${pdfPageCount.value} 页。请从目录选择有效页码。`
  }
  return ''
})
const chunkContent = computed(() => {
  const value = chunkData.data.value
  if (!value) return ''
  const content = value.content ?? value.text
  return typeof content === 'string' ? content.trim() : ''
})

const docxUnavailable = computed(() => {
  if (auth.isPreview) return false
  const doc = currentDocument.value
  if (!doc) return false
  if (doc.previewAvailable === true) return false
  if (doc.previewAvailable === false) return true
  const fileType = (doc.fileType || '').toLowerCase()
  return fileType === 'docx' || fileType === 'pptx'
})

const showUnavailableSnapshot = computed(() =>
  documentData.state.status === 404 && Boolean(citationId.value && isChunkSnapshot.value && chunkContent.value),
)
const citationBanner = ref<HTMLElement | null>(null)
watch([citationBanner, chunkContent], ([banner, content]) => {
  if (banner && content && chunkId.value) {
    banner.scrollIntoView?.({ block: 'start' })
  }
}, { flush: 'post' })
/** 收藏回执与所属文档绑定，绝不把 A 或 B 的 favoriteId 挂到未匹配当前路由的旧详情上。 */
const docFavorite = ref<{ id: string; docId: string } | null>(null)
const favoriteLoadingSeq = ref(0)

/** 仅当详情已就绪且详情 ID 与当前路由 ID 一致时返回路由文档 ID，否则为空串（不渲染按钮）。 */
const matchedDocumentId = computed(() => {
  const doc = currentDocument.value
  const routeId = documentId.value
  if (!doc || !routeId || String(doc.id) !== routeId) return ''
  return routeId
})

const matchedDocFavoriteId = computed(() => {
  const fav = docFavorite.value
  if (!matchedDocumentId.value || !fav || fav.docId !== matchedDocumentId.value) return undefined
  return fav.id
})

async function loadDocFavorite(): Promise<void> {
  const targetDocId = documentId.value
  const loadSeq = ++favoriteLoadingSeq.value
  docFavorite.value = null
  if (auth.isPreview || !targetDocId) return
  try {
    const result = await listFavorites({ targetType: 'document', targetIds: [targetDocId], pageSize: 1 })
    if (documentId.value !== targetDocId || loadSeq !== favoriteLoadingSeq.value) return
    const found = result.items.find((item) => item.targetId === targetDocId)
    if (found) docFavorite.value = { id: found.id, docId: targetDocId }
  } catch {
    // 初始收藏态查询失败不阻塞正文阅读，按钮仍按未收藏态可用
  }
}

function onDocFavoriteSaved(item: FavoriteViewRecord): void {
  if (item.type === 'document' && item.targetId === matchedDocumentId.value) {
    favoriteLoadingSeq.value++
    docFavorite.value = { id: item.id, docId: item.targetId }
  }
}

function onDocFavoriteRemoved(favoriteId: string): void {
  if (docFavorite.value?.id === favoriteId) docFavorite.value = null
}
const topic = computed(() => findTopic(currentDocument.value?.topicId))
const chapterList = computed<DocumentChapter[]>(() => currentDocument.value?.chapters ?? [])
const validity = computed(() => {
  const value = currentDocument.value
  if (!value) return '—'
  if (value.validFrom && value.validTo) return `${value.validFrom} 至 ${value.validTo}`
  if (value.validFrom) return `${value.validFrom} 起长期有效`
  if (value.validTo) return `有效期至 ${value.validTo}`
  return '以原文及最新通知为准'
})

function onPdfLoaded(total: number): void {
  pdfPageCount.value = Math.max(0, total)
}

function onPdfPageChange(page: number): void {
  if (!Number.isInteger(page) || page < 1) return
  if (Number(route.query.page) !== page) {
    void router.replace({ query: { ...route.query, page: String(page) } })
  }
}

async function goToPage(page: number): Promise<void> {
  tocOpen.value = false
  const maxPage = auth.isPreview
    ? Math.max(1, previewPages.value.at(-1)?.page ?? 1)
    : pdfPageCount.value
  if (!positiveNumber(page) || (maxPage && page > maxPage)) {
    ElMessage.warning(`无法定位第 ${page} 页，请选择有效页码。`)
    return
  }
  if (!auth.isPreview && fromAnswer.value && previewVersion.value === null) {
    await router.push({ path: route.path, query: { page: String(page) } })
    return
  }
  await router.replace({ query: { ...route.query, page: String(page) } })
  await nextTick()
  document.getElementById(`reader-page-${page}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  if (!auth.isPreview) {
    document.querySelector('.pdf-preview')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
}

async function copyLink(): Promise<void> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(window.location.href)
    } else {
      const input = document.createElement('input')
      input.value = window.location.href
      document.body.appendChild(input)
      input.select()
      try {
        if (!document.execCommand('copy')) throw new Error('copy failed')
      } finally {
        input.remove()
      }
    }
    ElMessage.success('当前文档链接已复制')
  } catch {
    ElMessage.warning('复制失败，请手动复制地址栏链接')
  }
}

watch(
  () => route.params.documentId,
  () => {
    void loadDocFavorite()
    documentData.reload()
  },
)

onMounted(() => {
  void loadDocFavorite()
})

watch(
  [documentId, chunkId, () => route.query.citationId, () => route.query.versionNo, () => auth.user?.id, () => auth.isPreview],
  () => {
    chunkData.data.value = null
    void chunkData.reload()
  },
  { immediate: true },
)

watch(
  [documentId, previewVersion, () => auth.user?.id],
  () => {
    pdfPageCount.value = 0
    void pdfData.reload()
  },
  { immediate: true },
)
</script>

<template>
  <div class="reader-page">
    <PageHeader
      eyebrow="Knowledge base / Document reader"
      back-to="/kb"
      back-label="返回知识库"
      :title="currentDocument?.title || '文档阅读'"
      :description="currentDocument ? `${currentDocument.department} · ${currentDocument.versionLabel}` : '核对原文依据、版本与引用页码。'"
    >
      <template #actions>
        <FavoriteButton
          v-if="matchedDocumentId"
          :key="`document-${matchedDocumentId}`"
          target-type="document"
          :target-id="matchedDocumentId"
          :favorite-id="matchedDocFavoriteId"
          :initially-saved="Boolean(matchedDocFavoriteId)"
          @saved="onDocFavoriteSaved"
          @removed="onDocFavoriteRemoved"
        />
        <button type="button" class="btn btn-ghost btn-sm" @click="copyLink">
          <AppIcon name="link" :size="15" />
          复制链接
        </button>
      </template>
    </PageHeader>

    <article v-if="showUnavailableSnapshot" class="paper">
      <section ref="citationBanner" class="chunk-banner">
        <strong>历史引用快照{{ chunkVersion ? `（第 ${chunkVersion} 版）` : '' }}</strong>
        <p role="status">原文已不可查看，无法定位原页；以下摘录仅供核对，不代表当前有效政策。</p>
        <p>{{ chunkContent }}</p>
        <RouterLink :to="answerPath">返回问答</RouterLink>
      </section>
    </article>
    <ApiState v-else friendly :state="documentData.state" :api-ids="['API-028']" hint="暂时无法打开文档，请返回知识库查看其他文档。" @retry="documentData.reload">
      <div v-if="currentDocument" class="reader-layout" :class="{ 'from-answer': fromAnswer }">
        <nav v-if="fromAnswer" class="citation-tools" aria-label="引用导航">
          <button type="button" class="btn btn-soft btn-sm" :aria-expanded="tocOpen" @click="tocOpen = !tocOpen">目录</button>
          <button v-if="currentPage && !locationWarning" type="button" class="text-button" :disabled="!pdfPageCount && !auth.isPreview" @click="goToPage(currentPage)">
            第 {{ currentPage }} 页<span v-if="pdfPageCount || currentDocument.pages"> / 共 {{ pdfPageCount || currentDocument.pages }} 页</span>
          </button>
          <RouterLink :to="answerPath">{{ answerPath === '/chat' ? '返回问答' : '返回回答' }}</RouterLink>
        </nav>
        <aside v-if="!fromAnswer || tocOpen" class="reader-side">
          <section class="toc-card panel">
            <span class="eyebrow">Contents</span>
            <h2>{{ isChunkSnapshot ? '当前版本目录' : '文档目录' }}</h2>
            <nav v-if="chapterList.length" class="toc-list" aria-label="文档目录">
              <button
                v-for="(chapter, index) in chapterList"
                :key="`${chapter.page}-${chapter.title}`"
                type="button"
                class="toc-item"
                :class="{ 'is-current': !locationWarning && currentPage === chapter.page }"
                @click="goToPage(chapter.page)"
              >
                <span class="toc-item__index">{{ String(index + 1).padStart(2, '0') }}</span>
                <span class="toc-item__title">{{ chapter.title }}</span>
                <span class="toc-item__page">P.{{ chapter.page }}</span>
              </button>
            </nav>
            <p v-else class="toc-empty">该文档未提供章节目录，可从右侧/下方页码逐页阅读。</p>
            <div class="toc-pages" v-if="auth.isPreview && previewPages.length">
              <span class="toc-pages__label">预览页码</span>
              <div class="toc-pages__buttons">
                <button
                  v-for="page in previewPages"
                  :key="page.page"
                  type="button"
                  :class="{ 'is-current': currentPage === page.page }"
                  @click="goToPage(page.page)"
                >
                  {{ page.page }}
                </button>
              </div>
            </div>
          </section>

          <section class="source-card panel">
            <div class="source-card__icon"><AppIcon name="shield" :size="19" /></div>
            <h3>引用与版本说明</h3>
            <p>回答中的角标指向本页原文片段。若制度更新，历史回答仍保留当时的版本号，不自动改写既有结论。</p>
            <StatusChip label="已发布 · 只读" tone="ok" />
          </section>
        </aside>

        <main class="reader-main">
          <article class="paper">
            <div v-if="chunkId" ref="citationBanner" class="chunk-banner">
              <div class="chunk-banner__head">
                <span class="chunk-banner__icon"><AppIcon name="link" :size="14" /></span>
                <strong>回答引用片段</strong>
                <span class="chunk-banner__meta">{{ !chunkData.state.loading && chunkPageLabel || '请结合原文核对' }}</span>
              </div>
              <div class="chunk-banner__body">
                <p v-if="auth.isPreview">当前为示例预览，请按页码核对。</p>
                <div v-else-if="chunkData.state.loading" class="chunk-banner__note">正在读取引用片段…</div>
                <div v-else-if="chunkData.state.error" class="chunk-banner__note">暂时无法读取引用片段，请返回原回答核对。</div>
                <template v-else>
                  <p v-if="isChunkSnapshot" class="chunk-banner__note" role="status">
                    以下为该回答保留的历史引用快照{{
                      chunkVersion ? `（第 ${chunkVersion} 版）` : ''
                    }}，原文已清理、停用或已有新版本，仅供核对，不代表当前有效政策。
                  </p>
                  <p v-if="chunkContent">{{ chunkContent }}</p>
                  <p v-else class="chunk-banner__note">片段正文未返回，请返回原回答核对。</p>
                </template>
              </div>
            </div>
            <header class="paper__masthead">
              <div class="paper__brandline">
                <span>CampusQA 校园知识库</span>
            <span>PUBLIC DOCUMENT · {{ currentDocument.fileType || 'FILE' }}</span>
              </div>
              <div class="paper__labels">
                <StatusChip :label="topic?.name || currentDocument.topicName || '综合咨询'" tone="gold" :dot="false" />
            <StatusChip :label="currentDocument.issuedOn ? `发布 ${currentDocument.issuedOn}` : '发布日期待确认'" tone="neutral" :dot="false" />
            <StatusChip
              v-if="currentDocument.docKind && currentDocument.docKind !== 'policy'"
              :label="DOC_KIND_LABELS[currentDocument.docKind]"
              :tone="DOC_KIND_TONES[currentDocument.docKind]"
              :dot="false"
            />
              </div>
            <h1>{{ currentDocument.title }}</h1>
            <p v-if="currentDocument.summary?.trim()" class="paper__summary">{{ currentDocument.summary }}</p>
            <dl class="paper__meta">
              <div><dt>责任部门</dt><dd>{{ currentDocument.department }}</dd></div>
              <div><dt>版本</dt><dd>{{ currentDocument.versionLabel || '—' }}</dd></div>
              <div><dt>有效期</dt><dd>{{ validity }}</dd></div>
              <div v-if="currentDocument.issuer"><dt>发文机构</dt><dd>{{ currentDocument.issuer }}</dd></div>
              <div v-if="currentDocument.updatedAt"><dt>最近更新</dt><dd>{{ campusTime(currentDocument.updatedAt) }}</dd></div>
              <div v-if="currentDocument.source">
                <dt>来源</dt>
                <dd>
                  <a v-if="sourceLink" :href="sourceLink.href" target="_blank" rel="noopener noreferrer">查看原文（{{ sourceLink.hostname }}）</a>
                  <template v-else>{{ currentDocument.source }}</template>
                </dd>
              </div>
              <div v-if="pdfPageCount || currentDocument.pages > 0"><dt>页数</dt><dd>{{ pdfPageCount || currentDocument.pages }} 页</dd></div>
            </dl>
            </header>

            <p v-if="currentDocument.docKind === 'form'" class="form-kind-banner" role="note">
              空白表单模板，仅供填写参考，不作为政策依据
            </p>

            <template v-if="auth.isPreview">
              <div v-if="previewPages.length" class="paper__pages">
                <section
                  v-for="page in previewPages"
                  :id="`reader-page-${page.page}`"
                  :key="page.page"
                  class="paper-page"
                  :class="{ 'is-current': currentPage === page.page }"
                  @click="onPdfPageChange(page.page)"
                >
                  <div class="paper-page__top">
                    <span>{{ page.heading }}</span>
              <span>第 {{ page.page }} / {{ currentDocument.pages }} 页</span>
                  </div>
                  <h2>{{ page.heading }}</h2>
                  <template v-if="page.paragraphs.length">
                    <p v-for="(paragraph, paragraphIndex) in page.paragraphs" :key="paragraphIndex">{{ paragraph }}</p>
                  </template>
                  <p v-else class="paper-page__blank">本页暂无可预览的文字。</p>
                  <div class="paper-page__foot">
              <span>CampusQA · {{ currentDocument.title }}</span>
                    <span>{{ page.page }}</span>
                  </div>
                </section>
              </div>
              <div v-else class="panel empty-block reader-empty">
                <AppIcon name="file" :size="32" class="empty-block__icon" />
                <h3>预览示例暂无正文内容</h3>
                <p>当前为示例预览，可查看文档摘要和版本信息。</p>
              </div>
            </template>
            <div v-else-if="locationWarning" class="preview-fallback" role="status" data-test="locator-fallback">
              <p>{{ locationWarning }}</p>
            </div>
            <div v-else-if="docxUnavailable" class="preview-fallback">
              <span class="preview-fallback__icon"><AppIcon name="file" :size="18" /></span>
              <div>
                <h3>{{ chunkContent ? '已展示回答引用的原文片段' : '该文档暂不提供在线原样预览' }}</h3>
                <p>
                  当前文档为 {{ (currentDocument.fileType || 'docx').toUpperCase() }} 格式，系统已提取正文用于检索和回答引用。{{
                    chunkContent ? '上方为本次引用定位到的原文片段。' : '可在智能咨询中提问该文档内容，查看引用片段。'
                  }}
                </p>
              </div>
            </div>
            <ApiState
              v-else
              :state="pdfData.state"
              :api-ids="['API-029']"
              friendly
              hint="当前文档暂无可用的 PDF 预览，可稍后重试或返回知识库选择其他文档。"
              @retry="pdfData.reload"
            >
              <PdfPreview
                v-if="pdfData.data.value && !chunkData.state.loading"
                :data="pdfData.data.value"
                :page="currentPage"
                :document-key="documentId"
                @update:page="onPdfPageChange"
                @loaded="onPdfLoaded"
              />
            </ApiState>

            <footer class="paper__footer">
              <p>本文档为 CampusQA 知识库已发布内容的阅读视图。正式使用请以责任部门发布的最新版本为准。</p>
              <button type="button" class="btn btn-soft btn-sm" @click="router.push('/chat')">
                <AppIcon name="chat" :size="15" />
                去智能咨询
              </button>
            </footer>
          </article>
        </main>
      </div>
    </ApiState>
  </div>
</template>

<style scoped>
.reader-page {
  animation: rise-in 0.35s ease both;
}

.reader-layout {
  display: grid;
  grid-template-columns: 15rem minmax(0, 1fr);
  gap: 1.1rem;
  align-items: start;
}

.reader-layout.from-answer {
  grid-template-columns: minmax(0, 1fr);
}

.citation-tools {
  position: sticky;
  top: 0;
  z-index: 5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.6rem;
  background: var(--surface);
}

.from-answer .reader-side {
  position: fixed;
  inset: 5rem auto 1rem 1rem;
  width: min(20rem, 90vw);
  z-index: 6;
  overflow-y: auto;
  align-content: start;
}

.reader-side {
  position: sticky;
  top: 1rem;
  display: grid;
  gap: 0.8rem;
}

.toc-card {
  padding: 1rem 0.8rem 0.9rem;
}

.toc-card .eyebrow {
  display: block;
  padding: 0 0.3rem;
  font-size: 0.6rem;
}

.toc-card h2 {
  margin: 0.15rem 0.3rem 0.8rem;
  font-size: 1.02rem;
}

.toc-list {
  display: grid;
  gap: 0.12rem;
}

.toc-item {
  display: flex;
  align-items: baseline;
  gap: 0.45rem;
  width: 100%;
  padding: 0.55rem 0.35rem;
  border: 0;
  border-radius: 8px;
  color: var(--ink-soft);
  background: transparent;
  font-size: 0.73rem;
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
  transition: background 0.16s ease;
}

.toc-item:hover {
  background: #f4efe3;
}

.toc-item.is-current {
  color: var(--forest);
  background: var(--forest-soft);
  font-weight: 600;
}

.toc-item__index {
  flex: none;
  color: var(--gold-deep);
  font-family: var(--font-display);
  font-size: 0.66rem;
}

.toc-item__title {
  flex: 1;
  min-width: 0;
}

.toc-item__page {
  flex: none;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 0.61rem;
}

.toc-empty {
  padding: 0.4rem 0.3rem;
  color: var(--muted);
  font-size: 0.72rem;
  line-height: 1.7;
}

.toc-pages {
  margin-top: 0.8rem;
  padding: 0.75rem 0.3rem 0;
  border-top: 1px solid var(--line);
}

.toc-pages__label {
  display: block;
  margin-bottom: 0.4rem;
  color: var(--muted);
  font-size: 0.62rem;
}

.toc-pages__buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 0.24rem;
}

.toc-pages__buttons button {
  display: grid;
  place-items: center;
  width: 1.75rem;
  height: 1.75rem;
  border: 1px solid var(--line);
  border-radius: 7px;
  color: var(--ink-soft);
  background: var(--surface-soft);
  font-family: var(--font-mono);
  font-size: 0.66rem;
  cursor: pointer;
}

.toc-pages__buttons button.is-current {
  border-color: var(--forest);
  color: #fff;
  background: var(--forest);
}

.source-card {
  padding: 1rem;
  background: linear-gradient(155deg, #edf3ee, #f8f4e9);
}

.source-card__icon {
  display: grid;
  place-items: center;
  width: 2.1rem;
  height: 2.1rem;
  margin-bottom: 0.5rem;
  border-radius: 10px;
  color: var(--forest);
  background: rgb(255 253 248 / 80%);
}

.source-card h3 {
  margin-bottom: 0.32rem;
  font-size: 0.86rem;
}

.source-card p {
  margin-bottom: 0.65rem;
  color: var(--ink-soft);
  font-size: 0.69rem;
  line-height: 1.7;
}

.reader-main {
  min-width: 0;
}

.paper {
  overflow: hidden;
  border: 1px solid #ded4c1;
  border-radius: 8px;
  background: #fffdf8;
  box-shadow: 0 12px 34px rgb(54 42 23 / 8%);
}

.paper__masthead {
  padding: 1.7rem 2rem 1.45rem;
  border-bottom: 1px solid var(--line);
  background:
    linear-gradient(0deg, rgb(255 253 248 / 92%), rgb(255 253 248 / 92%)),
    repeating-linear-gradient(0deg, transparent 0 27px, rgb(178 152 110 / 10%) 27px 28px);
}

.paper__brandline {
  display: flex;
  justify-content: space-between;
  gap: 0.7rem;
  padding-bottom: 0.65rem;
  border-bottom: 2px solid var(--forest);
  color: var(--forest);
  font-family: var(--font-display);
  font-size: 0.68rem;
  font-weight: 700;
  letter-spacing: 0.09em;
}

.paper__brandline span:last-child {
  color: var(--muted);
  font-family: var(--font-mono);
  font-weight: 400;
  letter-spacing: 0.04em;
}

.paper__labels {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin-top: 1rem;
}

.paper__masthead h1 {
  margin: 0.65rem 0 0.5rem;
  font-size: clamp(1.45rem, 2.6vw, 2.15rem);
  line-height: 1.4;
}

.paper__summary {
  max-width: 47rem;
  color: var(--ink-soft);
  font-size: 0.81rem;
  line-height: 1.8;
}

.paper__meta {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 0.6rem 1rem;
  margin: 1.15rem 0 0;
  padding-top: 0.9rem;
  border-top: 1px dashed var(--line-strong);
}

.paper__meta dt {
  color: var(--muted);
  font-size: 0.63rem;
}

.paper__meta dd {
  overflow-wrap: anywhere;
  margin: 0.1rem 0 0;
  color: var(--ink-soft);
  font-size: 0.72rem;
  line-height: 1.6;
}

.paper__meta a {
  color: var(--accent);
  text-decoration: underline;
  text-underline-offset: 0.2em;
}

.chunk-banner {
  scroll-margin-top: 5rem;
  margin: 1.25rem 2rem 0;
  padding: 0.85rem 1rem 0.95rem;
  border: 1px solid #e2e8df;
  border-radius: 12px;
  color: var(--ink-soft);
  background: #f7faf6;
  font-size: 0.78rem;
}

.chunk-banner__head {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin-bottom: 0.35rem;
  color: var(--forest);
  font-size: 0.72rem;
}

.chunk-banner__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.35rem;
  height: 1.35rem;
  border-radius: 50%;
  background: #e7f1e9;
}

.chunk-banner__meta {
  margin-left: auto;
  color: var(--muted);
  font-family: var(--font-mono);
  font-size: 0.62rem;
}

.chunk-banner strong {
  color: var(--forest);
  font-size: 0.74rem;
}

.chunk-banner p {
  margin: 0.25rem 0 0;
  line-height: 1.85;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.chunk-banner code {
  padding: 0.05rem 0.3rem;
  border-radius: 4px;
  color: var(--forest);
  background: rgb(255 255 255 / 70%);
  font-family: var(--font-mono);
  font-size: 0.66rem;
}

.preview-fallback {
  display: flex;
  align-items: flex-start;
  gap: 0.65rem;
  margin: 1.15rem 2rem 0.5rem;
  padding: 1rem 1.05rem;
  border: 1px solid #e2e8df;
  border-radius: 12px;
  background: #fbfdf9;
}

.preview-fallback__icon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 2rem;
  height: 2rem;
  border-radius: 50%;
  color: var(--forest);
  background: #e7f1e9;
}

.preview-fallback h3 {
  margin: 0 0 0.25rem;
  font-size: 0.92rem;
}

.preview-fallback p {
  margin: 0;
  color: var(--muted);
  font-size: 0.76rem;
  line-height: 1.75;
}

.paper__pages {
  display: grid;
  gap: 1.25rem;
  padding: 1.7rem 2rem 0.3rem;
}

.paper-page {
  position: relative;
  padding: 1.25rem 1.45rem 0.75rem;
  border: 1px solid #e9e0cf;
  border-radius: 4px;
  background: #fffef9;
  box-shadow: 0 2px 5px rgb(54 42 23 / 3%);
  scroll-margin-top: 0.9rem;
  cursor: pointer;
  transition:
    border-color 0.18s ease,
    box-shadow 0.18s ease;
}

.paper-page.is-current {
  border-color: #bfa67c;
  box-shadow: 0 4px 14px rgb(155 120 64 / 10%);
}

.paper-page__top {
  display: flex;
  justify-content: space-between;
  gap: 0.8rem;
  padding-bottom: 0.55rem;
  border-bottom: 1px solid #eee7db;
  color: var(--muted);
  font-size: 0.63rem;
}

.paper-page__top span:last-child {
  font-family: var(--font-mono);
  white-space: nowrap;
}

.paper-page h2 {
  margin: 1.1rem 0 0.65rem;
  font-size: 1.1rem;
}

.paper-page p {
  margin: 0 0 0.75rem;
  color: #394a43;
  font-family: var(--font-display);
  font-size: 0.9rem;
  line-height: 2;
  text-align: justify;
}

.paper-page__blank {
  color: var(--muted) !important;
  font-family: var(--font-body) !important;
  font-size: 0.76rem !important;
  text-align: left !important;
}

.paper-page__foot {
  display: flex;
  justify-content: space-between;
  gap: 1rem;
  margin-top: 1.2rem;
  padding-top: 0.5rem;
  border-top: 1px solid #eee7db;
  color: #a39b8c;
  font-family: var(--font-mono);
  font-size: 0.58rem;
}

.paper__footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  margin-top: 1.2rem;
  padding: 1rem 2rem;
  border-top: 1px solid var(--line);
  background: #faf6ed;
}

.paper__footer p {
  color: var(--muted);
  font-size: 0.66rem;
  line-height: 1.65;
}

.paper__footer .btn {
  flex: none;
}

.reader-empty {
  margin: 1.5rem 2rem;
  border: 1px dashed var(--line-strong);
}

.reader-empty h3 {
  margin: 0.15rem 0;
}

.reader-empty p {
  max-width: 27rem;
  color: var(--muted);
  font-size: 0.76rem;
}

@media (max-width: 980px) {
  .reader-layout {
    grid-template-columns: 1fr;
  }

  .reader-side {
    position: static;
    grid-template-columns: 1fr 1fr;
  }
}

@media (max-width: 680px) {
  .reader-side {
    grid-template-columns: 1fr;
  }

  .paper__masthead,
  .paper__pages,
  .paper__footer {
    padding-right: 1.05rem;
    padding-left: 1.05rem;
  }

  .paper__brandline {
    flex-direction: column;
    gap: 0.15rem;
  }

  .paper__meta {
    grid-template-columns: 1fr 1fr;
  }

  .chunk-banner {
    margin-right: 1.05rem;
    margin-left: 1.05rem;
  }

  .preview-fallback {
    margin-right: 1.05rem;
    margin-left: 1.05rem;
  }

  .paper__footer {
    flex-direction: column;
    align-items: flex-start;
  }
}
.form-kind-banner {
  margin: 0.85rem 0;
  padding: 0.65rem 0.9rem;
  border: 1px solid #d5dae2;
  border-radius: 10px;
  color: #475569;
  background: #f8fafc;
  font-size: 0.82rem;
  line-height: 1.6;
}

</style>
