<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

import AppIcon from '@/components/AppIcon.vue'
import type { Citation } from '@/types/domain'

const props = defineProps<{
  open: boolean
  citation: Citation | null
}>()

const emit = defineEmits<{ close: [] }>()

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

function formatScore(score: number | null | undefined): string {
  return typeof score === 'number' && Number.isFinite(score) ? score.toFixed(2) : ''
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
  if (event.shiftKey && (document.activeElement === first || document.activeElement === root)) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

watch(
  () => props.open,
  async (open) => {
    if (open) {
      previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
      await nextTick()
      closeButton.value?.focus()
    } else {
      restoreFocus()
    }
  },
)

onMounted(() => globalThis.addEventListener('keydown', onKeydown))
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
        <blockquote v-if="citation.excerpt" class="evidence-drawer__excerpt">
          {{ citation.excerpt }}
        </blockquote>
        <p v-else class="evidence-drawer__hint">原文快照未包含片段，请以文档预览为准。</p>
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
  white-space: pre-wrap;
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
