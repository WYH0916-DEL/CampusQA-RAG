<script setup lang="ts">
import { computed } from 'vue'

import EmptyState from '@/components/chat/EmptyState.vue'
import type { RecommendedQuestion, TopicOption } from '@/types/domain'

const props = withDefaults(
  defineProps<{
    title: string
    items: RecommendedQuestion[]
    topics?: TopicOption[]
    loading?: boolean
    error?: unknown
    selectedId?: string | null
    emptyTitle?: string
    emptyDescription?: string
    skeletonRows?: number
  }>(),
  {
    topics: () => [],
    loading: false,
    selectedId: null,
    emptyTitle: '暂无推荐问题',
    emptyDescription: '换个主题或稍后重试。',
    skeletonRows: 3,
  },
)

const emit = defineEmits<{
  select: [item: RecommendedQuestion]
  retry: []
}>()

const SOURCE_LABELS: Record<RecommendedQuestion['source'], string> = {
  hot: '热门',
  topic: '主题推荐',
  preset: '预置',
}

const topicNames = computed(() => new Map(props.topics.map((topic) => [topic.id, topic.name])))

function topicLabel(topicId: string): string {
  return topicNames.value.get(topicId) ?? ''
}

const errorMessage = computed(() => {
  const error = props.error
  if (!error) return ''
  if (error instanceof Error) return error.message
  return '加载失败，请稍后重试。'
})

const errorRetryable = computed(() => {
  const error = props.error
  if (!error) return false
  const status = error instanceof Error ? (error as { status?: unknown }).status : undefined
  if (typeof status === 'number') return status === 0 || status >= 500
  // 非 ApiError 的普通异常（断网/运行时错误）默认允许用户重试。
  return true
})
</script>

<template>
  <section class="question-recommendations" :aria-label="title">
    <h3 class="question-recommendations__title">{{ title }}</h3>
    <div v-if="loading" class="question-recommendations__loading" role="status" aria-live="polite">
      <span class="sr-only">正在加载{{ title }}…</span>
      <div v-for="row in skeletonRows" :key="row" class="question-skeleton" aria-hidden="true" />
    </div>
    <div v-else-if="error" class="question-error" role="alert">
      <div>
        <strong>暂时无法加载{{ title }}</strong>
        <p>{{ errorMessage }}</p>
      </div>
      <button v-if="errorRetryable" type="button" class="btn btn-ghost btn-sm" @click="emit('retry')">
        重试
      </button>
    </div>
    <EmptyState
      v-else-if="items.length === 0"
      :title="emptyTitle"
      :description="emptyDescription"
      icon="chat"
    />
    <ul v-else class="question-list">
      <li v-for="item in items" :key="item.id">
        <button
          type="button"
          class="question-item"
          :class="{ 'is-selected': selectedId === item.id }"
          :aria-current="selectedId === item.id ? 'true' : undefined"
          @click="emit('select', item)"
        >
          <span class="question-item__text">{{ item.question }}</span>
          <span class="question-item__meta">
            <span class="question-source">{{ SOURCE_LABELS[item.source] }}</span>
            <span v-if="topicLabel(item.topicId)" class="question-topic">
              {{ topicLabel(item.topicId) }}
            </span>
          </span>
        </button>
      </li>
    </ul>
  </section>
</template>

<style scoped>
.question-recommendations {
  display: grid;
  gap: 0.65rem;
}

.question-recommendations__title {
  margin: 0;
  color: var(--ink-soft);
  font-size: 0.86rem;
}

.question-recommendations__loading {
  display: grid;
  gap: 0.5rem;
}

.question-skeleton {
  height: 2.4rem;
  border-radius: 10px;
  background: var(--forest-soft, #eef5ef);
  animation: question-pulse 1.2s ease-in-out infinite;
}

.question-list {
  display: grid;
  gap: 0.5rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.question-error {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.8rem 0.9rem;
  border: 1px solid #ebc8be;
  border-radius: 10px;
  color: #6f4337;
  background: #fcf2ee;
  font-size: 0.8rem;
  line-height: 1.6;
}

.question-error strong {
  display: block;
  font-size: 0.84rem;
}

.question-error p {
  margin: 0.15rem 0 0;
}

.question-item {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.7rem;
  width: 100%;
  padding: 0.65rem 0.75rem;
  border: 1px solid var(--line);
  border-radius: 10px;
  color: inherit;
  background: var(--surface);
  text-align: left;
  cursor: pointer;
}

.question-item:hover,
.question-item.is-selected {
  border-color: var(--forest);
  background: var(--forest-soft, #eef5ef);
}

.question-item:focus-visible {
  outline: 2px solid var(--forest);
  outline-offset: 2px;
}

.question-item__text {
  color: var(--ink);
  font-size: 0.84rem;
  line-height: 1.55;
}

.question-item__meta {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 0.3rem;
  max-width: 45%;
}

.question-source,
.question-topic {
  padding: 0.1rem 0.42rem;
  border-radius: 999px;
  font-size: 0.68rem;
  line-height: 1.5;
  white-space: nowrap;
}

.question-source {
  color: var(--forest);
  background: var(--forest-soft, #eef5ef);
}

.question-topic {
  color: var(--muted);
  background: var(--surface-muted, #f5f2ea);
}

@keyframes question-pulse {
  50% {
    opacity: 0.55;
  }
}

@media (prefers-reduced-motion: reduce) {
  .question-skeleton {
    animation: none;
  }
}

@media (max-width: 640px) {
  .question-item {
    flex-direction: column;
  }

  .question-item__meta {
    max-width: none;
    justify-content: flex-start;
  }
}
</style>
