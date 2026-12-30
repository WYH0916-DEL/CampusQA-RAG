<script setup lang="ts">
import { ElDialog } from 'element-plus'
import { computed, nextTick, ref, watch } from 'vue'

import {
  codePointLength,
  sliceByCodePoints,
  utf16ToCodePointIndex,
} from '@/utils/textOffsets'

export interface SplitDialogChunk {
  id: string
  chunkIndex: number
  section: string
  content: string
  charStart: number
  charEnd: number
}

const props = defineProps<{
  modelValue: boolean
  chunk: SplitDialogChunk | null
  submitting: boolean
  error: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'submit', payload: { offset: number; reason?: string }): void
}>()

const contentEl = ref<HTMLTextAreaElement | null>(null)
const offset = ref(1)
const reason = ref('')

const codePoints = computed(() => codePointLength(props.chunk?.content ?? ''))
const maxOffset = computed(() => Math.max(1, codePoints.value - 1))
const leftText = computed(() =>
  sliceByCodePoints(props.chunk?.content ?? '', 0, offset.value),
)
const rightText = computed(() =>
  sliceByCodePoints(props.chunk?.content ?? '', offset.value),
)
const leftCodePoints = computed(() => codePointLength(leftText.value))
const rightCodePoints = computed(() => codePointLength(rightText.value))

watch(
  () => [props.modelValue, props.chunk?.id] as const,
  async ([open]) => {
    if (!open) return
    reason.value = ''
    const total = codePoints.value
    offset.value = total >= 2 ? Math.max(1, Math.floor(total / 2)) : 1
    await nextTick()
  },
)

function syncOffsetFromContent(): void {
  const el = contentEl.value
  const content = props.chunk?.content ?? ''
  if (!el || !content) return
  const cp = utf16ToCodePointIndex(content, el.selectionStart ?? 0)
  offset.value = Math.min(Math.max(cp, 1), maxOffset.value)
}

function syncOffsetFromSlider(event: Event): void {
  const value = Number((event.target as HTMLInputElement).value)
  if (Number.isFinite(value)) offset.value = value
}

const validationMessage = computed(() => {
  if (!props.chunk) return '未选择要拆分的知识块'
  const total = codePoints.value
  if (total < 2) return '正文过短，无法拆分'
  if (!Number.isInteger(offset.value) || offset.value <= 0 || offset.value >= total) {
    return '拆分位置必须严格位于正文内部'
  }
  if (!leftText.value.trim() || !rightText.value.trim()) {
    return '拆分不得产生空白知识块'
  }
  if (props.chunk.charStart + offset.value >= props.chunk.charEnd) {
    return '该位置超出块原文字符范围，请调整块或选择其它位置'
  }
  return ''
})

const canSubmit = computed(() => !props.submitting && !validationMessage.value)

function submit(): void {
  if (!canSubmit.value) return
  const trimmed = reason.value.trim()
  emit('submit', {
    offset: offset.value,
    ...(trimmed ? { reason: trimmed } : {}),
  })
}
</script>

<template>
  <ElDialog
    :model-value="modelValue"
    title="拆分候选知识块"
    width="min(760px, 94vw)"
    :close-on-click-modal="false"
    :append-to-body="false"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-if="modelValue" class="chunk-ops-dialog" data-testid="chunk-split-dialog">
      <p class="chunk-dialog__hint">
        点击正文位置或拖动滑块选择拆分边界（按 Unicode 码点计数，不会劈开 emoji）；下方实时预览左右两半，保存后如需向量重建，等待完成后才可发布。
      </p>
      <template v-if="chunk">
        <div class="chunk-ops-meta" data-testid="chunk-split-meta">
          <strong>#{{ chunk.chunkIndex }}</strong>
          <span>{{ chunk.section }}</span>
        </div>
        <label class="field">
          <span>块正文（只读，点击选择拆分位置）</span>
          <textarea
            ref="contentEl"
            data-testid="chunk-split-content"
            class="textarea chunk-ops-source"
            rows="8"
            readonly
            :value="chunk.content"
            @click="syncOffsetFromContent"
            @keyup="syncOffsetFromContent"
          ></textarea>
        </label>
        <label class="field">
          <span>拆分位置滑块</span>
          <input
            data-testid="chunk-split-slider"
            class="chunk-split-slider"
            type="range"
            min="1"
            :max="maxOffset"
            step="1"
            :value="offset"
            aria-label="拆分位置滑块"
            @input="syncOffsetFromSlider"
          />
        </label>
        <p class="chunk-ops-meta" data-testid="chunk-split-offset">
          拆分边界：第 {{ offset }} 个字（码点）· 左 {{ leftCodePoints }} 字 / 右
          {{ rightCodePoints }} 字
        </p>
        <div class="chunk-split-previews">
          <div class="chunk-ops-preview">
            <div class="chunk-ops-preview__head"><strong>左半块</strong></div>
            <pre class="chunk-ops-preview__text" data-testid="chunk-split-left">{{
              leftText
            }}</pre>
          </div>
          <div class="chunk-ops-preview">
            <div class="chunk-ops-preview__head"><strong>右半块</strong></div>
            <pre class="chunk-ops-preview__text" data-testid="chunk-split-right">{{
              rightText
            }}</pre>
          </div>
        </div>
        <label class="field">
          <span>拆分原因（可选，最多 500 字；空白时由服务端写默认文案）</span>
          <input
            v-model="reason"
            data-testid="chunk-split-reason"
            class="input"
            type="text"
            maxlength="500"
            placeholder="例如：按条款边界拆分为两个检索块"
          />
        </label>
      </template>
      <p v-if="error" class="chunk-ops-error" data-testid="chunk-split-error">{{ error }}</p>
      <p
        v-else-if="validationMessage"
        class="chunk-ops-warning"
        data-testid="chunk-split-validation"
      >
        {{ validationMessage }}
      </p>
    </div>
    <template #footer>
      <button
        type="button"
        class="btn btn-ghost btn-sm"
        :disabled="submitting"
        @click="emit('update:modelValue', false)"
      >
        取消
      </button>
      <button
        type="button"
        class="btn btn-primary btn-sm"
        data-testid="chunk-split-submit"
        :disabled="!canSubmit"
        @click="submit"
      >
        {{ submitting ? '拆分中…' : '确认拆分' }}
      </button>
    </template>
  </ElDialog>
</template>
