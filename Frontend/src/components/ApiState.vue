<script setup lang="ts">
import type { ApiViewState } from '@/composables/useApiData'

import ErrorState from '@/components/ErrorState.vue'
import LoadingState from '@/components/LoadingState.vue'
import TodoPanel from '@/components/TodoPanel.vue'

withDefaults(
  defineProps<{
    state: ApiViewState
    apiIds: string[]
    hint?: string
    rows?: number
  }>(),
  { hint: undefined, rows: 5 },
)

const emit = defineEmits<{ retry: [] }>()
</script>

<template>
  <LoadingState v-if="state.loading" :rows="rows" />
  <ErrorState
    v-else-if="state.error"
    :message="state.error"
    :request-id="state.requestId"
    :code="state.errorCode"
    @retry="emit('retry')"
  />
  <TodoPanel v-else-if="state.notImplemented" :api-ids="apiIds" :hint="hint" />
  <slot v-else />
</template>
