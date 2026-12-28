<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'

import { AUTH_STORAGE_KEYS } from '@/api/http'
import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()

/** 保留当前账号的未发送草稿，再跳转登录。 */
function handleUnauthorized(): void {
  if (!auth.token) return
  auth.expireSession()
  const current = route.name === 'chat' ? route.path : route.fullPath
  if (route.name === 'login') return
  void router.replace({ name: 'login', query: { next: current, expired: '1' } })
}

let storageSyncSeq = 0

async function handleStorage(event: StorageEvent): Promise<void> {
  if (event.key !== null && event.key !== AUTH_STORAGE_KEYS.token) return
  const seq = ++storageSyncSeq
  const wasAuthenticated = auth.isAuthenticated
  const previousUserId = auth.user?.id
  const previousRole = auth.user?.role
  await auth.syncStorageSession(event.key)
  if (seq !== storageSyncSeq || route.name === 'login') return

  if (!auth.isAuthenticated) {
    if (wasAuthenticated || route.meta.requiresAuth) {
      const current = route.name === 'chat' ? route.path : route.fullPath
      void router.replace({ name: 'login', query: { next: current } })
    }
    return
  }

  const identityChanged = previousUserId !== auth.user?.id || previousRole !== auth.user?.role
  if (route.meta.role === 'admin' && (!auth.isAdmin || identityChanged)) {
    void router.replace(auth.homePath)
  }
}

onMounted(() => {
  globalThis.addEventListener('campusqa:unauthorized', handleUnauthorized)
  globalThis.addEventListener('storage', handleStorage)
})
onBeforeUnmount(() => {
  storageSyncSeq += 1
  globalThis.removeEventListener('campusqa:unauthorized', handleUnauthorized)
  globalThis.removeEventListener('storage', handleStorage)
})
</script>

<template>
  <RouterView v-if="route.meta.public || auth.isAuthenticated" :key="auth.user?.id ?? 'public'" />
</template>
