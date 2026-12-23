<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'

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

onMounted(() => globalThis.addEventListener('campusqa:unauthorized', handleUnauthorized))
onBeforeUnmount(() => globalThis.removeEventListener('campusqa:unauthorized', handleUnauthorized))
</script>

<template>
  <RouterView v-if="route.meta.public || auth.isAuthenticated" :key="auth.user?.id ?? 'public'" />
</template>
