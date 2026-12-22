<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { apiPost } from '@/api/http'
import { PREVIEW_BANNER } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const drawerOpen = ref(false)

const navGroups = [
  {
    label: '内容与知识',
    items: [
      { to: '/admin/docs', label: '文档工作台', icon: 'file', key: 'docs' },
      { to: '/admin/faqs', label: '标准问与 FAQ', icon: 'chat', key: 'faqs' },
    ],
  },
  {
    label: '质量治理',
    items: [
      { to: '/admin/review', label: '问答审计', icon: 'activity', key: 'review' },
      { to: '/admin/review/corrections', label: '纠错处理', icon: 'flag', key: 'corrections' },
      { to: '/admin/review/gaps', label: '知识缺口', icon: 'search', key: 'gaps' },
      { to: '/admin/experiments', label: '对比实验台', icon: 'flask', key: 'experiments' },
    ],
  },
  {
    label: '运行与观察',
    items: [
      { to: '/admin/settings', label: '参数配置', icon: 'sliders', key: 'settings' },
      { to: '/admin/model-routes', label: '模型路由', icon: 'route', key: 'routes' },
      { to: '/admin/stats', label: '统计看板', icon: 'chart', key: 'stats' },
    ],
  },
]

function closeDrawer(): void {
  drawerOpen.value = false
}

async function logout(): Promise<void> {
  if (!auth.isPreview) {
    try {
      await apiPost('/auth/logout')
    } catch (error) {
      notifyApiError(error, '退出登录')
    }
  }
  auth.clearSession()
  await router.replace({ name: 'login' })
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') closeDrawer()
}

watch(() => route.fullPath, closeDrawer)
onMounted(() => {
  globalThis.addEventListener('keydown', handleKeydown)
})
onBeforeUnmount(() => globalThis.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="admin-shell">
    <a class="skip-link" href="#admin-main">跳到主要内容</a>

    <div v-if="drawerOpen" class="drawer-scrim" aria-hidden="true" @click="closeDrawer" />
    <aside class="admin-sidebar" :class="{ 'admin-sidebar--open': drawerOpen }" aria-label="管理端导航">
      <div class="admin-sidebar__head">
        <RouterLink to="/admin/docs" @click="closeDrawer">
          <BrandMark inverted />
        </RouterLink>
        <button type="button" class="btn-icon sidebar-close" aria-label="关闭导航" @click="closeDrawer">
          <AppIcon name="x" />
        </button>
      </div>

      <div class="space-label">
        <AppIcon name="shield" :size="15" />
        运营管理空间
      </div>

      <nav class="side-nav" aria-label="运营管理">
        <div v-for="group in navGroups" :key="group.label" class="nav-group">
          <p class="nav-group-label">{{ group.label }}</p>
          <RouterLink
            v-for="item in group.items"
            :key="item.to"
            :to="item.to"
            class="nav-item"
            :class="{ 'is-active': route.meta.navKey === item.key }"
          >
            <AppIcon :name="item.icon" :size="18" />
            <span>{{ item.label }}</span>
          </RouterLink>
        </div>
      </nav>

      <div class="admin-sidebar__foot">
        <RouterLink to="/chat" class="space-switch">
          <AppIcon name="chat" :size="17" />
          进入用户咨询空间
          <AppIcon name="arrow-right" :size="14" />
        </RouterLink>
        <div class="admin-profile">
          <span class="avatar avatar--sm">{{ auth.user?.nickname?.slice(0, 1) || '管' }}</span>
          <span class="admin-profile__text">
            <strong>{{ auth.user?.nickname || '管理员' }}</strong>
            <small>运营管理员</small>
          </span>
          <button type="button" class="btn-icon" aria-label="退出当前账号" title="退出当前账号" @click="logout">
            <AppIcon name="logout" :size="18" />
          </button>
        </div>
      </div>
    </aside>

    <div class="admin-frame">
      <div class="sticky-top">
        <div v-if="auth.isPreview" class="preview-ribbon">
          <AppIcon name="info" :size="14" />
          {{ PREVIEW_BANNER }}
        </div>
        <header class="admin-topbar">
          <div class="topbar-left">
            <button type="button" class="btn-icon menu-toggle" aria-label="打开导航" @click="drawerOpen = true">
              <AppIcon name="menu" />
            </button>
            <span class="admin-space-tag">运营管理</span>
            <span class="context-slash">/</span>
            <span class="topbar-title">{{ route.meta.title || '文档工作台' }}</span>
          </div>
          <div class="topbar-right">
            <span v-if="auth.isPreview" class="chip chip--gold">
              <AppIcon name="flask" :size="13" />
              开发预览
            </span>
            <RouterLink to="/chat" class="btn btn-ghost btn-sm">
              <AppIcon name="chat" :size="15" />
              <span class="hide-narrow">用户端</span>
            </RouterLink>
            <RouterLink to="/profile" class="avatar avatar--sm" aria-label="打开个人资料">
              {{ auth.user?.nickname?.slice(0, 1) || '管' }}
            </RouterLink>
          </div>
        </header>
      </div>

      <main id="admin-main" class="admin-content">
        <RouterView />
      </main>
    </div>
  </div>
</template>

<style scoped>
.skip-link {
  position: fixed;
  top: -60px;
  left: 1rem;
  z-index: 100;
  padding: 0.6rem 0.9rem;
  border-radius: 10px;
  color: #fff;
  background: var(--forest);
}

.skip-link:focus {
  top: 0.8rem;
}

.admin-shell {
  min-height: 100vh;
  background:
    linear-gradient(90deg, rgb(23 79 62 / 2.8%) 1px, transparent 1px),
    linear-gradient(180deg, #f2ede3, #f5f0e6);
  background-size: 38px 38px, auto;
}

.admin-sidebar {
  position: fixed;
  inset: 0 auto 0 0;
  z-index: 40;
  display: flex;
  flex-direction: column;
  width: 248px;
  padding: 1.3rem 0.9rem 1rem;
  overflow-y: auto;
  color: #e7eee7;
  background:
    radial-gradient(circle at 0% 0%, rgb(215 175 103 / 17%), transparent 18rem),
    linear-gradient(180deg, #153a32, #0c2822);
  box-shadow: 8px 0 32px rgb(15 50 40 / 12%);
}

.admin-sidebar__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.1rem 0.5rem 1rem;
}

.sidebar-close {
  display: none;
  color: #e1ece4;
}

.space-label {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin: 0.1rem 0.55rem 0.9rem;
  padding: 0.42rem 0.6rem;
  border: 1px solid rgb(222 190 131 / 28%);
  border-radius: 8px;
  color: #e4c891;
  background: rgb(221 187 123 / 8%);
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.nav-group + .nav-group {
  margin-top: 1.05rem;
}

.nav-group-label {
  margin: 0 0.55rem 0.38rem;
  color: #88a79a;
  font-size: 0.66rem;
  font-weight: 700;
  letter-spacing: 0.14em;
}

.side-nav {
  display: grid;
  gap: 0.2rem;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 0.65rem;
  min-height: 2.55rem;
  padding: 0 0.72rem;
  border-radius: 9px;
  color: #c8d9cf;
  font-size: 0.85rem;
  font-weight: 550;
  transition:
    color 0.16s ease,
    background-color 0.16s ease;
}

.nav-item:hover {
  color: #fffdf8;
  background: rgb(255 253 248 / 7%);
}

.nav-item.is-active {
  color: #fffdf8;
  background: linear-gradient(90deg, rgb(222 190 137 / 22%), rgb(255 253 248 / 6%));
  box-shadow: inset 2px 0 0 #dbae6c;
}

.nav-item.is-active :deep(svg) {
  color: #e5c286;
}

.admin-sidebar__foot {
  margin-top: auto;
  padding-top: 1.1rem;
}

.space-switch {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.55rem 0.62rem;
  border-radius: 9px;
  color: #e4c891;
  font-size: 0.76rem;
  font-weight: 650;
}

.space-switch:hover {
  color: #fff3dc;
  background: rgb(255 253 248 / 6%);
}

.space-switch :deep(svg:last-child) {
  margin-left: auto;
}

.admin-profile {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  margin-top: 0.55rem;
  padding: 0.65rem 0.48rem 0;
  border-top: 1px solid rgb(220 236 225 / 12%);
}

.admin-profile__text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  flex: 1;
  line-height: 1.3;
}

.admin-profile__text strong {
  color: #f4f7f1;
  font-size: 0.8rem;
}

.admin-profile__text small {
  margin-top: 0.15rem;
  color: #9bb8a8;
  font-size: 0.67rem;
}

.admin-profile .btn-icon {
  color: #aac2b2;
}

.admin-profile .btn-icon:hover {
  color: #fff;
  background: rgb(255 253 248 / 10%);
}

.avatar {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 2.45rem;
  height: 2.45rem;
  border-radius: 50%;
  color: #fffdf8;
  background: linear-gradient(145deg, #2e705c, #163f33);
  font-family: var(--font-display);
  font-weight: 700;
}

.avatar--sm {
  width: 2.1rem;
  height: 2.1rem;
  font-size: 0.85rem;
}

.admin-sidebar .avatar--sm {
  border: 1px solid rgb(255 253 248 / 26%);
  background: rgb(255 253 248 / 11%);
}

.admin-frame {
  min-height: 100vh;
  margin-left: 248px;
}

.sticky-top {
  position: sticky;
  top: 0;
  z-index: 30;
}

.admin-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  min-height: 4rem;
  padding: 0 2rem;
  border-bottom: 1px solid var(--line);
  background: rgb(251 248 241 / 88%);
  backdrop-filter: blur(16px);
}

.topbar-left,
.topbar-right {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  min-width: 0;
}

.menu-toggle {
  display: none;
}

.admin-space-tag {
  padding: 0.18rem 0.52rem;
  border: 1px solid #d8c6a5;
  border-radius: 6px;
  color: var(--gold-deep);
  background: #f6ead3;
  font-size: 0.7rem;
  font-weight: 700;
  letter-spacing: 0.05em;
}

.context-slash {
  color: var(--line-strong);
}

.topbar-title {
  color: var(--ink-soft);
  font-size: 0.82rem;
  font-weight: 600;
}

.admin-content {
  width: 100%;
  max-width: 1540px;
  margin: 0 auto;
  padding: clamp(1.15rem, 2.2vw, 2rem);
}

.drawer-scrim {
  display: none;
}

@media (max-width: 1024px) {
  .admin-sidebar {
    width: min(86vw, 280px);
    transform: translateX(-102%);
    transition: transform 0.24s ease;
  }

  .admin-sidebar--open {
    transform: translateX(0);
  }

  .sidebar-close {
    display: grid;
  }

  .admin-frame {
    margin-left: 0;
  }

  .menu-toggle {
    display: grid;
    flex: none;
  }

  .drawer-scrim {
    position: fixed;
    inset: 0;
    z-index: 35;
    display: block;
    background: rgb(14 35 29 / 48%);
    backdrop-filter: blur(2px);
  }

  .admin-topbar {
    padding: 0 1.1rem;
  }
}

@media (max-width: 560px) {
  .hide-narrow {
    display: none;
  }

  .admin-space-tag {
    display: none;
  }

  .context-slash {
    display: none;
  }
}
</style>
