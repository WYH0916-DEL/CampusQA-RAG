<script setup lang="ts">
import { computed } from 'vue'

import AppIcon from '@/components/AppIcon.vue'
import { normalizeApiError } from '@/utils/errors'

const props = withDefaults(
  defineProps<{
    error: unknown
    action?: string
  }>(),
  { action: '操作' },
)

const emit = defineEmits<{ retry: []; relogin: [] }>()
const info = computed(() => normalizeApiError(props.error, props.action))
</script>

<template>
  <section class="error-notice" :class="`error-notice--${info.kind}`" role="alert" aria-live="assertive">
    <span class="error-notice__icon"><AppIcon name="alert-circle" :size="20" /></span>
    <div class="error-notice__body">
      <h3>{{ info.title }}</h3>
      <p>{{ info.message }}</p>
      <ul v-if="info.fieldIssues.length" class="error-notice__issues">
        <li v-for="(issue, index) in info.fieldIssues" :key="`${issue.field}-${index}`">
          <code v-if="issue.field">{{ issue.field }}</code>
          <span>{{ issue.message }}</span>
        </li>
      </ul>
      <details v-if="info.requestId || info.code" class="error-notice__meta mono">
        <summary>技术详情</summary>
        <span v-if="info.requestId">requestId: {{ info.requestId }}</span>
        <span v-if="info.code">code: {{ info.code }}</span>
      </details>
    </div>
    <div v-if="info.retryable || info.requiresReauth" class="error-notice__actions">
      <button v-if="info.requiresReauth" type="button" class="btn btn-primary btn-sm" @click="emit('relogin')">
        重新登录
      </button>
      <button v-else type="button" class="btn btn-ghost btn-sm" @click="emit('retry')">
        <AppIcon name="refresh" :size="14" />
        重试
      </button>
    </div>
  </section>
</template>

<style scoped>
.error-notice {
  display: flex;
  align-items: flex-start;
  gap: 0.75rem;
  padding: 0.9rem 1rem;
  border: 1px solid #ebc8be;
  border-radius: var(--r-md);
  color: #6f4337;
  background: #fcf2ee;
}

.error-notice--todo {
  border-color: var(--line);
  color: var(--ink-soft);
  background: var(--surface);
}

.error-notice--forbidden,
.error-notice--auth {
  border-color: #e8d6b0;
  color: var(--warn);
  background: var(--warn-soft);
}

.error-notice__icon {
  flex: none;
  margin-top: 0.1rem;
  color: var(--danger);
}

.error-notice--todo .error-notice__icon {
  color: var(--muted);
}

.error-notice__body {
  flex: 1;
  min-width: 0;
}

.error-notice__body h3 {
  margin: 0;
  font-size: 0.92rem;
}

.error-notice__body p {
  margin: 0.25rem 0 0;
  font-size: 0.82rem;
  line-height: 1.65;
}

.error-notice__issues {
  margin: 0.45rem 0 0;
  padding-left: 1.15rem;
  font-size: 0.8rem;
  line-height: 1.6;
}

.error-notice__issues code {
  margin-right: 0.35rem;
  font-size: 0.75rem;
}

.error-notice__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 0.9rem;
  color: var(--muted) !important;
  font-size: 0.7rem !important;
}

.error-notice__actions {
  flex: none;
  margin-left: auto;
}
</style>
