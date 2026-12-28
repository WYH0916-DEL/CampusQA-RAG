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
  <TodoPanel v-else-if="state.notImplemented" :api-ids="apiIds" :hint="hint" @retry="emit('retry')" />
  <slot v-else />
</template>
