<script setup lang="ts">
import { ElDialog } from 'element-plus'
import { ref, watch } from 'vue'

export interface MergeDialogChunk {
  id: string
  chunkIndex: number
  section: string
  charCount: number
}

const props = defineProps<{
  modelValue: boolean
  chunks: MergeDialogChunk[]
  submitting: boolean
  error: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
  (event: 'submit', payload: { chunkIds: string[]; reason?: string }): void
}>()

const reason = ref('')

watch(
  () => props.modelValue,
  (open) => {
    if (open) reason.value = ''
  },
)

function submit(): void {
  if (props.submitting) return
  const trimmed = reason.value.trim()
  emit('submit', {
    chunkIds: props.chunks.map((chunk) => chunk.id),
    ...(trimmed ? { reason: trimmed } : {}),
  })
}
</script>

<template>
  <ElDialog
    :model-value="modelValue"
    title="合并所选相邻知识块"
    width="min(680px, 94vw)"
    :close-on-click-modal="false"
    :append-to-body="false"
    destroy-on-close
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div v-if="modelValue" class="chunk-ops-dialog" data-testid="chunk-merge-dialog">
      <p class="chunk-dialog__hint">
        仅合并当前候选稿中连续相邻的知识块：保留首块位置，其余块移除并重排；服务端按最多 80 字重叠去重合并正文，保存后如需向量重建，等待完成后才可发布。
      </p>
      <ol class="chunk-merge-list" data-testid="chunk-merge-list">
        <li v-for="chunk in chunks" :key="chunk.id">
          <strong>#{{ chunk.chunkIndex }}</strong>
          <span>{{ chunk.section }}</span>
          <small>{{ chunk.charCount }} 字</small>
        </li>
      </ol>
      <label class="field">
        <span>合并原因（可选，最多 500 字；空白时由服务端写默认文案）</span>
        <input
          v-model="reason"
          data-testid="chunk-merge-reason"
          class="input"
          type="text"
          maxlength="500"
          placeholder="例如：合并被分页截断的同一条款"
        />
      </label>
      <p v-if="error" class="chunk-ops-error" data-testid="chunk-merge-error">{{ error }}</p>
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
        data-testid="chunk-merge-submit"
        :disabled="submitting || chunks.length < 2"
        @click="submit"
      >
        {{ submitting ? '合并中…' : '确认合并所选块' }}
      </button>
    </template>
  </ElDialog>
</template>
