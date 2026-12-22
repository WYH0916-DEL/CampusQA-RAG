<script setup lang="ts">
import { useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const auth = useAuthStore()
</script>

<template>
  <main class="standalone-page">
    <div class="standalone-card">
      <BrandMark />
      <p class="code">404</p>
      <h1>这一页不在检索范围内</h1>
      <p class="desc">你访问的地址不存在，或已被移动到新的位置。可以回到咨询空间或知识库继续。</p>
      <div class="cluster actions">
        <button type="button" class="btn btn-primary" @click="router.push(auth.isAuthenticated ? auth.homePath : '/login')">
          <AppIcon name="arrow-left" :size="17" />
          {{ auth.isAuthenticated ? '返回首页' : '返回登录' }}
        </button>
        <RouterLink v-if="auth.isAuthenticated" to="/kb" class="btn btn-ghost">
          <AppIcon name="book" :size="17" />
          浏览知识库
        </RouterLink>
      </div>
    </div>
  </main>
</template>

<style scoped>
.standalone-page {
  display: grid;
  place-items: center;
  min-height: 100vh;
  padding: 1.5rem;
}

.standalone-card {
  width: min(100%, 34rem);
  padding: clamp(1.8rem, 5vw, 3.5rem);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-md);
}

.code {
  margin-top: 2rem;
  color: var(--gold-deep);
  font-family: var(--font-mono);
  font-size: 0.78rem;
  letter-spacing: 0.1em;
}

.standalone-card h1 {
  margin-top: 0.35rem;
  font-size: clamp(1.7rem, 4vw, 2.2rem);
}

.desc {
  margin-top: 0.75rem;
  color: var(--ink-soft);
  font-size: 0.9rem;
  line-height: 1.8;
}

.actions {
  margin-top: 1.6rem;
}
</style>
