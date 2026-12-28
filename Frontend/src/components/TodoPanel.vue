<script setup lang="ts">
import { computed } from 'vue'

import AppIcon from '@/components/AppIcon.vue'
import { API_ENDPOINTS } from '@/api/generated/endpoints'

const props = withDefaults(
  defineProps<{
    apiIds: string[]
    hint?: string
    compact?: boolean
  }>(),
  { hint: '', compact: false },
)

defineEmits<{ retry: [] }>()
const showDiagnostics = import.meta.env.DEV
const endpoints = computed(() =>
  props.apiIds.map((id) => API_ENDPOINTS.find((endpoint) => endpoint.id === id) ?? null),
)
</script>

<template>
  <section class="todo-panel" :class="{ 'todo-panel--compact': compact }" role="status">
    <div class="todo-panel__top">
      <span class="todo-panel__icon"><AppIcon name="layers" :size="22" /></span>
      <div>
        <h3>{{ hint || '这项服务暂时不可用，请稍后再试。' }}</h3>
        <button type="button" class="btn btn-soft btn-sm" @click="$emit('retry')">重新加载</button>
      </div>
    </div>

    <details v-if="showDiagnostics" class="diagnostics">
      <summary>开发信息</summary>
      <ul class="todo-panel__list">
        <li v-for="(endpoint, index) in endpoints" :key="apiIds[index]" class="todo-card">
          <template v-if="endpoint">
            <span class="todo-card__id mono">{{ endpoint.id }}</span>
            <span class="todo-card__method mono" :class="`method-${endpoint.method.toLowerCase()}`">{{ endpoint.method }}</span>
            <code class="todo-card__path mono">{{ endpoint.path }}</code>
            <p class="todo-card__purpose">{{ endpoint.purpose }}</p>
            <p class="todo-card__meta">优先级 {{ endpoint.priority }} · 阶段 {{ endpoint.stage }} · 负责人 {{ endpoint.owner }}</p>
          </template>
          <template v-else>
            <span class="todo-card__id mono">{{ apiIds[index] }}</span>
            <p class="todo-card__purpose">该接口在契约清单中未登记，请查阅 docs/Api/api-todo.csv。</p>
          </template>
        </li>
      </ul>
      <p class="todo-panel__foot">
        统一契约见 <span class="mono">docs/Api/api-todo.csv</span>；接入真实接口前，本页面不会展示虚构的业务数据。
      </p>
    </details>
  </section>
</template>

<style scoped>
.todo-panel {
  padding: 1.35rem;
  border: 1px solid #dfceb0;
  border-radius: var(--r-md);
  background:
    linear-gradient(135deg, rgb(246 237 218 / 78%), rgb(255 253 248 / 94%)),
    var(--surface);
}

.todo-panel__top {
  display: flex;
  align-items: center;
  gap: 0.8rem;
}

.todo-panel__icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 2.8rem;
  height: 2.8rem;
  border: 1px solid #e4d1ac;
  border-radius: 12px;
  color: var(--gold-deep);
  background: #fff8e8;
}

.todo-panel h3 {
  font-size: 0.95rem;
  font-weight: 500;
  line-height: 1.65;
}

.diagnostics {
  margin-top: 0.75rem;
  font-size: 0.85rem;
  color: var(--ink-soft);
}

.diagnostics summary {
  cursor: pointer;
}

.todo-panel__list {
  display: grid;
  gap: 0.65rem;
  margin-top: 1.05rem;
}

.todo-card {
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr);
  align-items: center;
  gap: 0.4rem 0.55rem;
  padding: 0.8rem 0.9rem;
  border: 1px solid #e6dac3;
  border-radius: 12px;
  background: rgb(255 253 248 / 78%);
}

.todo-card__id {
  color: var(--gold-deep);
  font-size: 0.72rem;
  font-weight: 700;
}

.todo-card__method {
  padding: 0.1rem 0.42rem;
  border-radius: 5px;
  color: var(--forest);
  background: var(--forest-soft);
  font-size: 0.65rem;
  font-weight: 700;
}

.todo-card__path {
  overflow: hidden;
  color: var(--ink);
  font-size: 0.8rem;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.todo-card__purpose {
  grid-column: 1 / -1;
  color: var(--ink-soft);
  font-size: 0.82rem;
  line-height: 1.55;
}

.todo-card__meta {
  grid-column: 1 / -1;
  color: var(--muted);
  font-size: 0.72rem;
}

.todo-panel__foot {
  margin-top: 0.85rem;
  color: var(--muted);
  font-size: 0.73rem;
  line-height: 1.6;
}

.todo-panel--compact {
  padding: 1rem;
}

.todo-panel--compact .todo-panel__top h3 {
  font-size: 1rem;
}

.todo-panel--compact .todo-panel__foot {
  display: none;
}

@media (max-width: 560px) {
  .todo-card {
    grid-template-columns: auto minmax(0, 1fr);
  }

  .todo-card__path {
    grid-column: 1 / -1;
    white-space: normal;
    word-break: break-all;
  }
}
</style>
