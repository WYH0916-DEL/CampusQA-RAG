<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import AppIcon from '@/components/AppIcon.vue'
import type { Citation, EvidencePolicyInfo, EvidencePreviewJump } from '@/types/domain'

/**
 * 引用证据抽屉（03 L88-96）。
 * 边界：引用快照本身不含政策/版本有效期字段，`policy`、`stale`、`isHistorical`、`queriedAsOf`
 * 由页面接入方按文档详情/历史时点口径传入；`preview` 事件固定带 `documentId/versionNo/page`，
 * 页面跳预览时必须使用该 versionNo（旧版快照禁止当作当前版展示）。
 */
const props = withDefaults(
  defineProps<{
    open: boolean
    citation: Citation | null
    policy?: EvidencePolicyInfo | null
    stale?: boolean
    isHistorical?: boolean
    queriedAsOf?: string | null
  }>(),
  { policy: null, stale: false, isHistorical: false, queriedAsOf: null },
)

const emit = defineEmits<{
  close: []
  preview: [target: EvidencePreviewJump]
}>()

const panel = ref<HTMLElement | null>(null)
const closeButton = ref<HTMLButtonElement | null>(null)
let previousFocus: HTMLElement | null = null

const pageRange = computed(() => {
  const citation = props.citation
  if (!citation || citation.page === null || citation.page === undefined) return ''
  if (
    citation.pageEnd === null ||
    citation.pageEnd === undefined ||
    citation.pageEnd === citation.page
  ) {
    return `第 ${citation.page} 页`
  }
  return `第 ${citation.page}–${citation.pageEnd} 页`
})

/**
 * 清理 PDF 页眉残留的孤立页码，不改变引用的原始定位字段。
 * 仅移除片段开头单独成行的 `00`，其余正文和换行保持原样供核对。
 */
const displayExcerpt = computed(() => {
  const excerpt = props.citation?.excerpt
  if (!excerpt) return ''
  return excerpt.replace(/^\s*00\s*(?:\r?\n|$)/, '').trim()
})

function formatScore(score: number | null | undefined): string {
  return typeof score === 'number' && Number.isFinite(score) ? score.toFixed(2) : ''
}

const policyRows = computed(() => {
  const policy = props.policy
  if (!policy) return []
  const rows: { label: string; value: string }[] = []
  const department = policy.department?.trim()
  if (department) rows.push({ label: '部门', value: department })
  const audiences = policy.audiences?.map((item) => item.trim()).filter(Boolean)
  if (audiences?.length) rows.push({ label: '适用对象', value: audiences.join('、') })
  else if (policy.audiences?.length === 0) rows.push({ label: '适用对象', value: '全部' })
  const validFrom = policy.validFrom?.trim()
  const validTo = policy.validTo?.trim()
  if (validFrom || validTo) {
    rows.push({ label: '有效期', value: `${validFrom || '不限'} 至 ${validTo || '不限'}` })
  } else if (policy.validFrom !== undefined && policy.validTo !== undefined) {
    rows.push({ label: '有效期', value: '不限' })
  }
  return rows
})

const historyNotices = computed(() => {
  const notices: string[] = []
  if (props.stale) {
    notices.push('该证据为回答当时的旧版或已失效快照，可能已不再适用；仅供核对，禁止当作当前有效版本使用。')
  }
  if (props.isHistorical) {
    const asOf = props.queriedAsOf?.trim()
    notices.push(
      asOf
        ? `按 ${asOf} 的历史时点查询，仅展示当时适用的政策版本。`
        : '明确历史时点查询：仅展示当时适用的政策版本。',
    )
  }
  return notices
})

const canPreview = computed(() => {
  const citation = props.citation
  return Boolean(
    citation &&
      citation.documentId &&
      typeof citation.page === 'number' &&
      citation.page > 0,
  )
})

function requestPreview(): void {
  const citation = props.citation
  if (!citation || !canPreview.value) return
  emit('preview', {
    citationId: citation.citationId,
    documentId: citation.documentId,
    versionNo: citation.versionNo,
    page: citation.page ?? null,
    pageEnd: citation.pageEnd ?? null,
    chunkId: citation.chunkId ?? null,
  })
}

function restoreFocus(): void {
  const target = previousFocus
  previousFocus = null
  if (target && document.contains(target)) target.focus()
}

function requestClose(): void {
  emit('close')
}

function onKeydown(event: KeyboardEvent): void {
  if (!props.open) return
  if (event.key === 'Escape') {
    event.preventDefault()
    requestClose()
    return
  }
  if (event.key !== 'Tab') return
  const root = panel.value
  if (!root) return
  const focusable = Array.from(
    root.querySelectorAll<HTMLElement>(
      'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => !element.hasAttribute('disabled'))
  const first = focusable[0]
  const last = focusable[focusable.length - 1]
  if (!first || !last) {
    event.preventDefault()
    root.focus()
    return
  }
  const activeElement = document.activeElement
  const boundary = event.shiftKey ? first : last
  if (!root.contains(activeElement) || activeElement === root || activeElement === boundary) {
    event.preventDefault()
    const target = event.shiftKey ? last : first
    target.focus()
  }
}

onMounted(() => {
  globalThis.addEventListener('keydown', onKeydown)
  watch(
    () => props.open,
    (open) => {
      if (open) {
        const activeElement = document.activeElement
        previousFocus = activeElement instanceof HTMLElement ? activeElement : null
        closeButton.value?.focus()
      } else {
        restoreFocus()
      }
    },
    { immediate: true, flush: 'post' },
  )
})
onBeforeUnmount(() => {
  globalThis.removeEventListener('keydown', onKeydown)
  restoreFocus()
})
</script>

<template>
  <template v-if="open">
    <div class="evidence-drawer__scrim" aria-hidden="true" @click="requestClose" />
    <aside
      ref="panel"
      class="evidence-drawer"
      role="dialog"
      aria-modal="true"
      aria-labelledby="evidence-drawer-title"
      tabindex="-1"
    >
      <header class="evidence-drawer__head">
        <div>
          <span class="eyebrow">Evidence</span>
          <h2 id="evidence-drawer-title">证据原文</h2>
        </div>
        <button
          ref="closeButton"
          type="button"
          class="btn-icon"
          aria-label="关闭证据抽屉"
          @click="requestClose"
        >
          <AppIcon name="x" :size="18" />
        </button>
      </header>

      <div v-if="citation" class="evidence-drawer__body">
        <div v-if="historyNotices.length" class="evidence-drawer__history" role="note">
          <p v-for="(notice, index) in historyNotices" :key="index">{{ notice }}</p>
        </div>
        <p class="evidence-drawer__doc">{{ citation.docTitle }}</p>
        <dl class="evidence-drawer__facts">
          <div v-if="citation.section">
            <dt>章节</dt>
            <dd>{{ citation.section }}</dd>
          </div>
          <div v-if="pageRange">
            <dt>页码</dt>
            <dd>{{ pageRange }}</dd>
          </div>
          <div>
            <dt>版本</dt>
            <dd>第 {{ citation.versionNo }} 版</dd>
          </div>
          <div v-if="formatScore(citation.score)">
            <dt>相关度</dt>
            <dd>{{ formatScore(citation.score) }}</dd>
          </div>
        </dl>
        <section v-if="policyRows.length" class="evidence-drawer__policy" aria-label="政策适用信息">
          <h3>政策适用</h3>
          <dl>
            <div v-for="row in policyRows" :key="row.label">
              <dt>{{ row.label }}</dt>
              <dd>{{ row.value }}</dd>
            </div>
          </dl>
        </section>
        <blockquote v-if="displayExcerpt" class="evidence-drawer__excerpt">
          {{ displayExcerpt }}
        </blockquote>
        <p v-else class="evidence-drawer__hint">原文快照未包含片段，请以文档预览为准。</p>
        <div v-if="canPreview" class="evidence-drawer__actions">
          <button type="button" class="btn btn-ghost btn-sm" @click="requestPreview">
            <AppIcon name="link" :size="14" />
            {{ stale || isHistorical ? '查看历史版本预览' : '查看原文预览' }}
          </button>
        </div>
        <p class="evidence-drawer__meta mono">
          citationId: {{ citation.citationId }} · 引用角标 [{{ citation.rank }}]
        </p>
      </div>
      <p v-else class="evidence-drawer__empty">当前没有可查看的引用证据。</p>
    </aside>
  </template>
</template>

<style scoped>
.evidence-drawer__scrim {
  position: fixed;
  z-index: 40;
  inset: 0;
  background: rgb(16 32 26 / 32%);
}

.evidence-drawer {
  position: fixed;
  z-index: 41;
  top: 0;
  right: 0;
  bottom: 0;
  display: flex;
  flex-direction: column;
  width: min(100%, 28rem);
  padding: 1.25rem;
  overflow-y: auto;
  background: var(--surface);
  box-shadow: -12px 0 32px rgb(16 32 26 / 14%);
}

.evidence-drawer__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
  padding-bottom: 0.85rem;
  border-bottom: 1px solid var(--line);
}

.evidence-drawer__head h2 {
  margin: 0.15rem 0 0;
  font-size: 1.15rem;
}

.evidence-drawer__body {
  display: grid;
  gap: 0.9rem;
  padding-top: 1rem;
}

.evidence-drawer__doc {
  margin: 0;
  color: var(--ink);
  font-family: var(--font-display);
  font-size: 1.02rem;
  font-weight: 600;
  line-height: 1.6;
}

.evidence-drawer__history {
  padding: 0.55rem 0.7rem;
  border: 1px solid #e8d6b0;
  border-radius: 8px;
  color: var(--warn, #8a5a17);
  background: var(--warn-soft, #fdf6e7);
  font-size: 0.78rem;
  line-height: 1.65;
}

.evidence-drawer__history p {
  margin: 0;
}

.evidence-drawer__history p + p {
  margin-top: 0.25rem;
}

.evidence-drawer__policy {
  display: grid;
  gap: 0.4rem;
}

.evidence-drawer__policy h3 {
  margin: 0;
  color: var(--ink-soft);
  font-size: 0.8rem;
}

.evidence-drawer__policy dl {
  display: grid;
  gap: 0.3rem;
  margin: 0;
}

.evidence-drawer__policy dl div {
  display: flex;
  gap: 0.5rem;
  font-size: 0.78rem;
}

.evidence-drawer__policy dt {
  flex: none;
  color: var(--muted);
}

.evidence-drawer__policy dd {
  margin: 0;
  color: var(--ink-soft);
}

.evidence-drawer__actions {
  display: flex;
  justify-content: flex-start;
}

.evidence-drawer__facts {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
  gap: 0.55rem;
  margin: 0;
}

.evidence-drawer__facts div {
  padding: 0.5rem 0.65rem;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-muted, #faf7f0);
}

.evidence-drawer__facts dt {
  color: var(--muted);
  font-size: 0.68rem;
}

.evidence-drawer__facts dd {
  margin: 0.15rem 0 0;
  color: var(--ink-soft);
  font-size: 0.8rem;
}

.evidence-drawer__excerpt {
  margin: 0;
  padding: 0.85rem 0.9rem;
  border-left: 3px solid var(--forest);
  border-radius: 0 8px 8px 0;
  color: var(--ink-soft);
  background: var(--forest-soft, #eef5ef);
  font-size: 0.84rem;
  line-height: 1.8;
  white-space: normal;
  overflow-wrap: anywhere;
}

.evidence-drawer__hint,
.evidence-drawer__empty {
  margin: 0;
  color: var(--muted);
  font-size: 0.8rem;
  line-height: 1.7;
}

.evidence-drawer__meta {
  margin: 0;
  color: var(--muted);
  font-size: 0.7rem;
}

@media (prefers-reduced-motion: no-preference) {
  .evidence-drawer {
    animation: evidence-slide-in 0.18s ease-out;
  }
}

@keyframes evidence-slide-in {
  from {
    transform: translateX(1.5rem);
    opacity: 0;
  }
  to {
    transform: none;
    opacity: 1;
  }
}
</style>
