<script setup lang="ts">
import { ElDialog } from 'element-plus'
import { computed, nextTick, ref, watch } from 'vue'

import {
  codePointLength,
  sliceByCodePoints,
  utf16ToCodePointIndex,
} from '@/utils/textOffsets'

const props = defineProps<{
  modelValue: boolean
  sourceText: string
  sourceLoading: boolean
  sourceError: string
  submitting: boolean
  error: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'retry-source'): void
  (
    event: 'submit',
    payload: { charStart: number; charEnd: number; sectionTitle?: string },
  ): void
}>()

const sourceEl = ref<HTMLTextAreaElement | null>(null)
const selectionStartUnit = ref(0)
const selectionEndUnit = ref(0)
const sectionTitle = ref('')

function resetSelection(): void {
  selectionStartUnit.value = 0
  selectionEndUnit.value = 0
  sectionTitle.value = ''
}

watch(
  () => props.modelValue,
  async (open) => {
    if (!open) return
    resetSelection()
    await nextTick()
    sourceEl.value?.focus()
  },
)

function syncSelection(): void {
  const el = sourceEl.value
  if (!el) return
  selectionStartUnit.value = el.selectionStart ?? 0
  selectionEndUnit.value = el.selectionEnd ?? 0
}

const charStart = computed(() =>
  utf16ToCodePointIndex(props.sourceText, selectionStartUnit.value),
)
const charEnd = computed(() =>
  utf16ToCodePointIndex(props.sourceText, selectionEndUnit.value),
)
const selectedText = computed(() =>
  sliceByCodePoints(props.sourceText, charStart.value, charEnd.value),
)
const totalCodePoints = computed(() => codePointLength(props.sourceText))

const validationMessage = computed(() => {
  if (props.sourceLoading) return '候选稿原文加载中…'
  if (props.sourceError) return props.sourceError
  if (!props.sourceText) return '当前候选稿没有可用原文，无法新增分块'
  if (charEnd.value <= charStart.value) return '请在原文中拖选一段连续文字'
  if (!selectedText.value.trim()) return '所选内容不能全部为空白'
  if (sectionTitle.value.length > 255) return '章节标题不能超过 255 个字符'
  return ''
})

const canSubmit = computed(() => !props.submitting && !validationMessage.value)

function submit(): void {
  if (!canSubmit.value) return
  const title = sectionTitle.value.trim()
  emit('submit', {
    charStart: charStart.value,
    charEnd: charEnd.value,
    ...(title ? { sectionTitle: title } : {}),
  })
}
</script>

<template>
  <ElDialog
    :model-value="modelValue"
    title="从原文新增候选块"
    width="min(760px, 94vw)"
    :close-on-click-modal="false"
    :append-to-body="false"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-if="modelValue" class="chunk-ops-dialog" data-testid="chunk-add-dialog">
      <p class="chunk-dialog__hint">
        仅向当前候选稿新增知识块，不影响线上版本。请在候选稿原文中拖选一段连续文字；后端按码点范围切块并记录审计（<code>chunk.create</code>），该接口不接受额外原因字段。
      </p>
      <div v-if="sourceLoading" class="chunk-ops-status" data-testid="chunk-add-source-loading">
        候选稿原文加载中…
      </div>
      <div v-else-if="sourceError" class="chunk-ops-error" data-testid="chunk-add-source-error">
        <span>{{ sourceError }}</span>
        <button type="button" class="btn btn-soft btn-sm" @click="emit('retry-source')">重试</button>
      </div>
      <template v-else>
        <label class="field">
          <span>候选稿原文（只读，拖选要新增的区间）</span>
          <textarea
            ref="sourceEl"
            data-testid="chunk-add-source"
            class="textarea chunk-ops-source"
            rows="10"
            readonly
            :value="sourceText"
            @select="syncSelection"
            @mouseup="syncSelection"
            @keyup="syncSelection"
          ></textarea>
        </label>
        <div class="chunk-ops-preview" data-testid="chunk-add-preview">
          <div class="chunk-ops-preview__head">
            <strong>选中内容预览</strong>
            <span data-testid="chunk-add-range">
              {{
                charEnd > charStart
                  ? `原文第 ${charStart}～${charEnd} 个字（码点），共 ${charEnd - charStart} 字`
                  : `原文共 ${totalCodePoints} 字（码点）`
              }}
            </span>
          </div>
          <pre class="chunk-ops-preview__text">{{
            selectedText || '请在上方原文中拖选连续文字，选中后在此预览。'
          }}</pre>
        </div>
        <label class="field">
          <span>章节标题（可选，最多 255 字）</span>
          <input
            v-model="sectionTitle"
            data-testid="chunk-add-section-title"
            class="input"
            type="text"
            maxlength="255"
            placeholder="例如：第三章 转专业申请条件"
          />
        </label>
      </template>
      <p v-if="error" class="chunk-ops-error" data-testid="chunk-add-error">{{ error }}</p>
      <p
        v-else-if="validationMessage && !sourceLoading && !sourceError"
        class="chunk-ops-warning"
        data-testid="chunk-add-validation"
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
        data-testid="chunk-add-submit"
        :disabled="!canSubmit"
        @click="submit"
      >
        {{ submitting ? '新增中…' : '确认新增候选块' }}
      </button>
    </template>
  </ElDialog>
</template>
