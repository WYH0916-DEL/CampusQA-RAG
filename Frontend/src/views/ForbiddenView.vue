<script setup lang="ts">
import { useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError, notifyWarning } from '@/utils/feedback'

const router = useRouter()
const auth = useAuthStore()

async function switchAccount(): Promise<void> {
  try {
    const revokedOnServer = await auth.logout()
    await router.replace({ name: 'login' })
    if (!revokedOnServer) notifyWarning('已清除本机登录状态，但服务端会话撤销结果未确认。')
  } catch (error) {
    notifyApiError(error, '切换账号')
  }
}
</script>

<template>
  <main class="standalone-page">
    <div class="standalone-card">
      <BrandMark />
      <p class="code">403 · ACCESS DENIED</p>
      <h1>这里需要管理员权限</h1>
      <p class="desc">
        当前账号为普通用户，不能进入运营管理空间。本次请求在页面渲染前已被路由守卫拦截；你的登录状态没有受到影响。
      </p>
      <div class="notice">
        <AppIcon name="shield" :size="18" />
        <span>管理端路由统一要求 <code>role = admin</code>。如需运营权限，请联系系统管理员分配角色。</span>
      </div>
      <div class="cluster actions">
        <button type="button" class="btn btn-primary" @click="router.replace('/chat')">
          <AppIcon name="chat" :size="17" />
          返回我的咨询空间
        </button>
        <button type="button" class="btn btn-ghost" :disabled="auth.signingOut" @click="switchAccount">
          <AppIcon name="logout" :size="17" />
          切换账号
        </button>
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
  width: min(100%, 36rem);
  padding: clamp(1.8rem, 5vw, 3.5rem);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface);
  box-shadow: var(--shadow-md);
}

.code {
  margin-top: 2rem;
  color: var(--danger);
  font-family: var(--font-mono);
  font-size: 0.74rem;
  letter-spacing: 0.08em;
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

.notice {
  display: flex;
  align-items: flex-start;
  gap: 0.55rem;
  margin-top: 1.2rem;
  padding: 0.8rem 0.9rem;
  border: 1px solid #e4d1ac;
  border-radius: 12px;
  color: #6f531f;
  background: #f9efd9;
  font-size: 0.8rem;
  line-height: 1.65;
}

.notice :deep(svg) {
  flex: none;
  margin-top: 0.08rem;
}

.notice code {
  padding: 0.06rem 0.3rem;
  border-radius: 4px;
  background: rgb(152 111 35 / 10%);
  font-family: var(--font-mono);
  font-size: 0.75rem;
}

.actions {
  margin-top: 1.6rem;
}
</style>
