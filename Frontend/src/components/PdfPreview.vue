<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist'

import AppIcon from '@/components/AppIcon.vue'
import { openPdf } from '@/utils/pdfReader'

const props = withDefaults(
  defineProps<{
    data: Uint8Array
    page?: number
    documentKey?: string
  }>(),
  { page: 1, documentKey: '' },
)

const emit = defineEmits<{
  'update:page': [page: number]
  loaded: [totalPages: number]
}>()

const MIN_ZOOM = 0.5
const MAX_ZOOM = 3
const ZOOM_STEP = 0.25

const canvasRef = ref<HTMLCanvasElement | null>(null)
const totalPages = ref(0)
const currentPage = ref(1)
const zoom = ref(1)
const loading = ref(true)
const rendering = ref(false)
const error = ref('')
const retryMode = ref<'load' | 'render' | 'none'>('load')

let pdfDocument: PDFDocumentProxy | null = null
let loadingTask: ReturnType<typeof openPdf> | null = null
let renderTask: RenderTask | null = null
let loadSequence = 0
let renderSequence = 0

const zoomPercent = computed(() => `${Math.round(zoom.value * 100)}%`)
const pageUnavailable = computed(() => totalPages.value > 0 && !hasPage(currentPage.value))
const canGoPrev = computed(
  () => !loading.value && !error.value && !pageUnavailable.value && currentPage.value > 1,
)
const canGoNext = computed(
  () => !loading.value && !error.value && !pageUnavailable.value && currentPage.value < totalPages.value,
)
const canZoomOut = computed(() => zoom.value > MIN_ZOOM)
const canZoomIn = computed(() => zoom.value < MAX_ZOOM)

function hasPage(page: number): boolean {
  return Number.isInteger(page) && page >= 1 && page <= totalPages.value
}

function clampPage(value: number): number {
  if (!Number.isFinite(value) || totalPages.value < 1) return 1
  return Math.min(Math.max(Math.trunc(value), 1), totalPages.value)
}

function isPdfCancellation(value: unknown): boolean {
  if (!value || typeof value !== 'object') return false
  const name = (value as { name?: unknown }).name
  return (
    name === 'RenderingCancelledException' ||
    name === 'AbortException' ||
    (value instanceof DOMException && value.name === 'AbortError')
  )
}

async function releaseResources(): Promise<void> {
  renderSequence += 1
  if (renderTask) {
    try {
      renderTask.cancel()
    } catch {
      // 已结束的渲染任务无需再次取消。
    }
    renderTask = null
  }
  const task = loadingTask
  loadingTask = null
  pdfDocument = null
  if (task) {
    try {
      await task.destroy()
    } catch {
      // PDF.js 在加载中被销毁时可能以 AbortException 结束，已无需处理。
    }
  }
}

async function renderCurrentPage(loadId: number): Promise<void> {
  const doc = pdfDocument
  if (!doc || loadId !== loadSequence) return
  const renderId = ++renderSequence
  if (renderTask) {
    try {
      renderTask.cancel()
    } catch {
      // 忽略已完成任务。
    }
    renderTask = null
  }
  const pageNumber = currentPage.value
  if (!hasPage(pageNumber)) {
    rendering.value = false
    return
  }
  rendering.value = true
  try {
    await nextTick()
    if (loadId !== loadSequence || renderId !== renderSequence) return
    const canvas = canvasRef.value
    if (!canvas) throw new Error('PDF preview canvas is unavailable')
    const page = await doc.getPage(pageNumber)
    if (loadId !== loadSequence || renderId !== renderSequence) return
    const viewport = page.getViewport({ scale: zoom.value })
    const outputScale = Math.min(globalThis.devicePixelRatio || 1, 2)
    const cssWidth = Math.max(1, Math.floor(viewport.width))
    const cssHeight = Math.max(1, Math.floor(viewport.height))
    canvas.width = Math.max(1, Math.floor(viewport.width * outputScale))
    canvas.height = Math.max(1, Math.floor(viewport.height * outputScale))
    canvas.style.width = `${cssWidth}px`
    canvas.style.height = `${cssHeight}px`
    const task = page.render({
      canvas,
      viewport,
      transform: outputScale !== 1 ? [outputScale, 0, 0, outputScale, 0, 0] : undefined,
    })
    renderTask = task
    await task.promise
    if (renderId === renderSequence) renderTask = null
  } catch (cause) {
    if (loadId !== loadSequence || renderId !== renderSequence) return
    if (isPdfCancellation(cause)) return
    error.value = 'PDF 页面渲染失败，请重试。'
    retryMode.value = 'render'
  } finally {
    if (loadId === loadSequence && renderId === renderSequence) rendering.value = false
  }
}

async function loadDocument(): Promise<void> {
  const loadId = ++loadSequence
  await releaseResources()
  if (loadId !== loadSequence) return
  error.value = ''
  totalPages.value = 0
  loading.value = true
  rendering.value = false
  retryMode.value = 'load'
  if (!props.data || props.data.byteLength === 0) {
    loading.value = false
    error.value = '文档预览内容为空，请刷新页面重新获取。'
    retryMode.value = 'none'
    return
  }
  try {
    const task = openPdf(props.data)
    loadingTask = task
    const doc = await task.promise
    if (loadId !== loadSequence) {
      await task.destroy().catch(() => undefined)
      return
    }
    pdfDocument = doc
    totalPages.value = doc.numPages
    currentPage.value = props.page
    emit('loaded', doc.numPages)
    await renderCurrentPage(loadId)
  } catch (cause) {
    if (loadId !== loadSequence || isPdfCancellation(cause)) return
    const name = cause instanceof Error ? cause.name : ''
    retryMode.value = 'none'
    if (name === 'InvalidPDFException') {
      error.value = '无法识别这份 PDF，请联系文档发布部门核对文件。'
    } else if (name === 'PasswordException') {
      error.value = '这份 PDF 需要密码，请联系文档发布部门获取可阅读的版本。'
    } else if (cause instanceof Error && /worker|failed to fetch dynamically imported module/i.test(cause.message)) {
      error.value = 'PDF 阅读器加载失败，请刷新页面重试。若仍无法预览，请联系网站管理员。'
    } else if (cause instanceof Error && /is not a function|is not defined/i.test(cause.message)) {
      error.value = 'PDF 阅读器启动失败，请刷新页面。若问题持续，请尝试使用最新版浏览器。'
    } else {
      error.value = '文档 PDF 预览加载失败，请重试。'
      retryMode.value = 'load'
    }
  } finally {
    if (loadId === loadSequence) loading.value = false
  }
}

function setPage(next: number): void {
  if (loading.value || error.value || totalPages.value < 1) return
  const page = clampPage(next)
  if (page !== currentPage.value) {
    currentPage.value = page
    emit('update:page', page)
    void renderCurrentPage(loadSequence)
  }
}

function goRelative(delta: number): void {
  setPage(currentPage.value + delta)
}

function onPageInput(event: Event): void {
  const input = event.target as HTMLInputElement
  const value = Number(input.value)
  if (Number.isInteger(value)) setPage(value)
  input.value = String(currentPage.value)
}

function setZoom(next: number): void {
  const clamped = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(next * 100) / 100))
  if (clamped === zoom.value) return
  zoom.value = clamped
  if (pdfDocument) void renderCurrentPage(loadSequence)
}

function zoomIn(): void {
  setZoom(zoom.value + ZOOM_STEP)
}

function zoomOut(): void {
  setZoom(zoom.value - ZOOM_STEP)
}

function retry(): void {
  if (retryMode.value === 'load' || !pdfDocument) {
    void loadDocument()
    return
  }
  error.value = ''
  void renderCurrentPage(loadSequence)
}

watch(
  () => [props.data, props.documentKey],
  () => {
    void loadDocument()
  },
)

watch(
  () => props.page,
  (page) => {
    if (!pdfDocument || page === currentPage.value) return
    currentPage.value = page
    if (retryMode.value === 'render') error.value = ''
    void renderCurrentPage(loadSequence)
  },
)

onMounted(() => {
  void loadDocument()
})

onBeforeUnmount(() => {
  loadSequence += 1
  void releaseResources()
})
</script>

<template>
  <section class="pdf-preview" aria-label="PDF 原文预览">
    <div v-if="totalPages" class="pdf-preview__toolbar" role="toolbar" aria-label="PDF 预览工具栏">
      <div class="pdf-preview__group">
        <button
          type="button"
          class="pdf-preview__button"
          aria-label="上一页"
          :disabled="!canGoPrev"
          @click="goRelative(-1)"
        >
          <AppIcon name="chevron-left" :size="16" />
          上一页
        </button>
        <label class="pdf-preview__page-field">
          <span class="sr-only">当前页码</span>
          <input
            type="number"
            min="1"
            :max="Math.max(totalPages, 1)"
            :value="currentPage"
            :disabled="loading || !!error || totalPages < 1"
            aria-label="跳转到页码"
            @change="onPageInput"
          />
        </label>
        <span class="pdf-preview__total">/ {{ totalPages || '—' }} 页</span>
        <button
          type="button"
          class="pdf-preview__button"
          aria-label="下一页"
          :disabled="!canGoNext"
          @click="goRelative(1)"
        >
          下一页
          <AppIcon name="chevron-right" :size="16" />
        </button>
      </div>
      <div class="pdf-preview__group">
        <button
          type="button"
          class="pdf-preview__button"
          aria-label="缩小预览"
          :disabled="!canZoomOut || loading || !!error"
          @click="zoomOut"
        >
          <AppIcon name="zoom-out" :size="16" />
        </button>
        <span class="pdf-preview__zoom" aria-live="polite">{{ zoomPercent }}</span>
        <button
          type="button"
          class="pdf-preview__button"
          aria-label="放大预览"
          :disabled="!canZoomIn || loading || !!error"
          @click="zoomIn"
        >
          <AppIcon name="zoom-in" :size="16" />
        </button>
      </div>
    </div>

    <div v-if="loading" class="pdf-preview__state" role="status">正在加载 PDF 预览…</div>
    <div v-else-if="error" class="pdf-preview__error" role="alert">
      <AppIcon name="alert-circle" :size="22" />
      <p>{{ error }}</p>
      <button v-if="retryMode !== 'none'" type="button" class="btn btn-soft btn-sm" @click="retry">
        <AppIcon name="refresh" :size="15" />
        重试
      </button>
    </div>
    <p v-else-if="pageUnavailable" class="pdf-preview__state" role="status">
      {{ currentPage > totalPages ? `无法定位第 ${currentPage} 页，PDF 共 ${totalPages} 页。` : '页码无效，无法定位原页。' }}
    </p>
    <div v-show="!loading && !error && !pageUnavailable" class="pdf-preview__viewport" :aria-busy="rendering">
      <div v-if="rendering && !loading" class="pdf-preview__rendering" role="status">正在渲染第 {{ currentPage }} 页…</div>
      <canvas ref="canvasRef" class="pdf-preview__canvas" aria-label="PDF 页面预览"></canvas>
    </div>
    <p v-if="!loading && !error && totalPages && !pageUnavailable" class="pdf-preview__caption">
      第 {{ currentPage }} / {{ totalPages }} 页 · 缩放 {{ zoomPercent }}
    </p>
  </section>
</template>

<style scoped>
.pdf-preview {
  display: grid;
  gap: 0.75rem;
  min-width: 0;
}

.pdf-preview__toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.65rem;
  padding: 0.65rem 0.75rem;
  border: 1px solid #e7dfcf;
  border-radius: 12px;
  background: #fffaf0;
}

.pdf-preview__group {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}

.pdf-preview__button {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  min-height: 2rem;
  padding: 0.25rem 0.55rem;
  border: 1px solid #ded4bf;
  border-radius: 8px;
  color: var(--ink-soft);
  background: #fffdf8;
  cursor: pointer;
  font-size: 0.72rem;
}

.pdf-preview__button:hover:not(:disabled) {
  border-color: var(--forest);
  color: var(--forest);
}

.pdf-preview__button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.pdf-preview__page-field input {
  width: 3.3rem;
  height: 2rem;
  border: 1px solid #ded4bf;
  border-radius: 8px;
  color: var(--ink);
  background: #fff;
  text-align: center;
  font-size: 0.76rem;
}

.pdf-preview__total,
.pdf-preview__zoom {
  color: var(--ink-soft);
  font-size: 0.74rem;
  font-variant-numeric: tabular-nums;
}

.pdf-preview__zoom {
  min-width: 2.8rem;
  text-align: center;
}

.pdf-preview__state,
.pdf-preview__error {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 0.6rem;
  min-height: 12rem;
  padding: 1.2rem;
  border: 1px dashed #dcc99f;
  border-radius: 12px;
  color: var(--ink-soft);
  background: #fffaf0;
  text-align: center;
  font-size: 0.8rem;
}

.pdf-preview__error {
  color: #9a2c20;
  background: #fff5f2;
}

.pdf-preview__viewport {
  position: relative;
  overflow: auto;
  max-height: 76vh;
  padding: 0.75rem;
  border: 1px solid #e7dfcf;
  border-radius: 12px;
  background: #ece8df;
  text-align: center;
}

.pdf-preview__canvas {
  display: inline-block;
  max-width: none;
  border-radius: 3px;
  background: #fff;
  box-shadow: 0 6px 20px rgb(37 35 29 / 16%);
}

.pdf-preview__rendering {
  position: absolute;
  top: 0.65rem;
  right: 0.65rem;
  padding: 0.25rem 0.55rem;
  border-radius: 99px;
  color: #f9f5ea;
  background: rgb(19 58 45 / 82%);
  font-size: 0.7rem;
}

.pdf-preview__caption {
  margin: 0;
  color: var(--muted);
  font-size: 0.72rem;
  text-align: center;
}

@media (max-width: 680px) {
  .pdf-preview__toolbar {
    align-items: flex-start;
    flex-direction: column;
  }
}
</style>
