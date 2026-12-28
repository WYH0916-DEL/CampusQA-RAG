<script setup lang="ts">
import type { ApiViewState } from '@/composables/useApiData'

import ErrorNotice from '@/components/ErrorNotice.vue'
import LoadingState from '@/components/LoadingState.vue'
import TodoPanel from '@/components/TodoPanel.vue'

withDefaults(
  defineProps<{
    state: ApiViewState
    apiIds: string[]
    hint?: string
    friendly?: boolean
    rows?: number
    action?: string
  }>(),
  { hint: undefined, rows: 5, action: '加载数据' },
)

const emit = defineEmits<{ retry: []; relogin: [] }>()

function handleRelogin(): void {
  emit('relogin')
  globalThis.dispatchEvent(new CustomEvent('campusqa:unauthorized'))
}
</script>

<template>
  <LoadingState v-if="state.loading" :rows="rows" />
  <ErrorNotice
    v-else-if="state.error"
    :error="state.rawError ?? state.error"
    :action="action"
    @retry="emit('retry')"
    @relogin="handleRelogin"
  />
  <div v-else-if="state.notImplemented && friendly" role="status">
    <p>{{ hint || '暂时无法加载，请稍后重试。' }}</p>
    <button class="btn btn-soft btn-sm" type="button" @click="emit('retry')">重试</button>
    <details><summary>技术详情</summary>{{ apiIds.join('、') }}</details>
  </div>
  <TodoPanel v-else-if="state.notImplemented" :api-ids="apiIds" :hint="hint" />
  <slot v-else />
</template>
