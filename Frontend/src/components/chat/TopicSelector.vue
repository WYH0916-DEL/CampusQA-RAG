<script setup lang="ts">
import type { TopicOption } from '@/types/domain'

const props = withDefaults(
  defineProps<{
    topics: TopicOption[]
    modelValue: string | null
    label?: string
    allLabel?: string
    disabled?: boolean
  }>(),
  { label: '咨询主题', allLabel: '全部主题', disabled: false },
)

const emit = defineEmits<{ 'update:modelValue': [value: string | null] }>()

function choose(value: string | null): void {
  if (props.disabled) return
  emit('update:modelValue', value)
}
</script>

<template>
  <div class="topic-selector" role="group" :aria-label="label">
    <button
      type="button"
      class="topic-chip"
      :class="{ 'is-active': modelValue === null }"
      :aria-pressed="modelValue === null"
      :disabled="disabled"
      @click="choose(null)"
    >
      {{ allLabel }}
    </button>
    <button
      v-for="topic in topics"
      :key="topic.id"
      type="button"
      class="topic-chip"
      :class="{ 'is-active': modelValue === topic.id }"
      :aria-pressed="modelValue === topic.id"
      :disabled="disabled"
      @click="choose(topic.id)"
    >
      {{ topic.name }}
    </button>
  </div>
</template>

<style scoped>
.topic-selector {
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem;
}

.topic-chip {
  min-height: 2rem;
  padding: 0.25rem 0.7rem;
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--ink-soft);
  background: var(--surface);
  font-size: 0.78rem;
  line-height: 1.4;
  cursor: pointer;
  transition:
    background 0.15s ease,
    border-color 0.15s ease,
    color 0.15s ease;
}

.topic-chip:hover:not(:disabled) {
  border-color: var(--forest);
  color: var(--forest);
}

.topic-chip.is-active {
  border-color: var(--forest);
  color: #fff;
  background: var(--forest);
}

.topic-chip:focus-visible {
  outline: 2px solid var(--forest);
  outline-offset: 2px;
}

.topic-chip:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
</style>
