<script setup lang="ts">
import { ref } from 'vue'
import { apiGet } from '@/api/http'
import { useApiData } from '@/composables/useApiData'
import { campusTime } from '@/utils/campusTime'

interface Answer {
  messageId: string
  question: string
  answer: string
  createdAt: string
  topicId: string | null
}
const props = defineProps<{ verifyGap?: string }>()
const selected = defineModel<string>({ required: true })
const emit = defineEmits<{ select: [topicId: string | null] }>()
const keyword = ref('')
const page = ref(1)
const size = 10
const { data, state, reload } = useApiData(() => {
  const params = new URLSearchParams({ page: String(page.value), pageSize: String(size), keyword: keyword.value.trim() })
  if (props.verifyGap) params.set('verifyGap', props.verifyGap)
  else params.set('gapSource', 'true')
  return apiGet<{ items: Answer[]; total: number }>(`/admin/qa-records?${params}`)
})
function search(next: number) {
  page.value = next
  selected.value = ''
  void reload()
}
</script>

<template>
  <div class="field">
    <span>{{ verifyGap ? '复测回答' : '来源回答' }}</span>
    <div class="controls">
      <input v-model="keyword" type="search" class="input" aria-label="搜索问答" placeholder="输入问题或回答关键词" @keydown.enter.prevent="search(1)" />
      <button type="button" class="btn btn-ghost btn-sm" @click="search(1)">查询</button>
    </div>
    <span v-if="state.loading" role="status">正在查找回答…</span>
    <span v-else-if="state.error" role="alert">回答加载失败，请重新查询。</span>
    <template v-else-if="data?.items.length">
      <select v-model="selected" class="select" :aria-label="verifyGap ? '复测回答' : '来源回答'" @change="emit('select', data?.items.find(row => row.messageId === selected)?.topicId ?? null)">
        <option disabled value="">请选择问题</option>
        <option v-for="row in data.items" :key="row.messageId" :value="row.messageId">{{ campusTime(row.createdAt) }} · {{ row.question }}</option>
      </select>
      <p v-if="selected" class="answer">{{ data.items.find(row => row.messageId === selected)?.answer }}</p>
      <div v-if="data.total > size" class="controls">
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page === 1" @click="search(page - 1)">上一页</button>
        {{ page }} / {{ Math.ceil(data.total / size) }}
        <button type="button" class="btn btn-ghost btn-sm" :disabled="page * size >= data.total" @click="search(page + 1)">下一页</button>
      </div>
    </template>
    <span v-else>{{ keyword.trim() ? '没有匹配的回答，请更换关键词。' : verifyGap ? '请在智能咨询中选择相同主题，重问原问题。获得带引用的完整回答后，点击查询。' : '暂无拒答、部分回答或收到负面反馈的记录。' }}</span>
  </div>
</template>

<style scoped>
.field, .input, .select { min-width: 0; max-width: 100%; }
.controls { display: flex; align-items: center; gap: 8px; }
.answer { max-height: 9rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
