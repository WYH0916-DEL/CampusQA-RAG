<script setup lang="ts">
import { ref } from 'vue'
import { apiGet } from '@/api/http'
import { useApiData } from '@/composables/useApiData'
import { campusTime } from '@/utils/campusTime'

const props = defineProps<{ ids: string[]; label: string }>()
const index = ref(0)
const { state, data, reload } = useApiData(() => apiGet<{
  question: string; answer: string; createdAt: string; sessionDeleted: boolean
  citations: { id: string; docTitle: string; excerpt: string }[]
}>(`/admin/qa-records/${encodeURIComponent(props.ids[index.value]!)}`), { immediate: false })
function toggle(event: Event) {
  if ((event.target as HTMLDetailsElement).open && !data.value && !state.loading) void reload()
}
</script>

<template>
  <details class="evidence" @toggle="toggle">
    <summary>{{ label }}（{{ ids.length }}）</summary>
    <select v-if="ids.length > 1" v-model="index" class="select" aria-label="选择关联问答" @change="reload">
      <option v-for="(id, i) in ids" :key="id" :value="i">第 {{ i + 1 }} 条问答</option>
    </select>
    <p v-if="state.loading" role="status">正在加载问答…</p>
    <p v-else-if="state.error" role="alert">无法查看问答 <button type="button" class="btn btn-ghost btn-sm" @click="reload">重试</button></p>
    <p v-else-if="data?.sessionDeleted">原会话已删除。</p>
    <template v-else-if="data">
      <time>{{ campusTime(data.createdAt) }}</time>
      <p><strong>{{ data.question }}</strong></p>
      <p>{{ data.answer }}</p>
      <blockquote v-for="citation in data.citations" :key="citation.id">{{ citation.docTitle }} · {{ citation.excerpt }}</blockquote>
    </template>
  </details>
</template>

<style scoped>
.evidence { margin-bottom: 1rem; overflow-wrap: anywhere; }
summary { cursor: pointer; font-weight: 600; }
p, blockquote { white-space: pre-wrap; margin: .5rem 0; }
blockquote { border-inline-start: 3px solid var(--line); padding-inline-start: .75rem; }
</style>
