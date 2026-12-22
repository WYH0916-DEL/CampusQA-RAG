<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

/** HTTP/SSE 客户端清理本地存储后会派发 401 AUTH_EXPIRED 事件。 */
function handleUnauthorized(): void {
  if (!auth.token) return
  auth.clearSession()
  const current = route.fullPath
  if (route.name === 'login') return
  void router.replace({ name: 'login', query: { next: current, expired: '1' } })
}

onMounted(() => globalThis.addEventListener('campusqa:unauthorized', handleUnauthorized))
onBeforeUnmount(() => globalThis.removeEventListener('campusqa:unauthorized', handleUnauthorized))
</script>

<template>
  <RouterView />
</template>
