<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { PREVIEW_BANNER } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError, notifyWarning } from '@/utils/feedback'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const drawerOpen = ref(false)
const moreOpen = ref(false)

const primaryNav = [
  { to: '/admin/docs', label: '文档工作台', icon: 'file', key: 'docs' },
  { to: '/admin/review', label: '问答审计', icon: 'activity', key: 'review' },
  { to: '/admin/faqs', label: '标准问与 FAQ', icon: 'chat', key: 'faqs' },
]

const secondaryNav = [
  { to: '/admin/review/corrections', label: '纠错处理', icon: 'flag', key: 'corrections' },
  { to: '/admin/review/gaps', label: '知识缺口', icon: 'search', key: 'gaps' },
  { to: '/admin/stats', label: '统计看板', icon: 'chart', key: 'stats' },
  { to: '/admin/experiments', label: '对比实验台', icon: 'flask', key: 'experiments' },
  { to: '/admin/model-routes', label: '模型路由', icon: 'route', key: 'routes' },
  { to: '/admin/settings', label: '参数配置', icon: 'sliders', key: 'settings' },
]

const secondaryKeys = new Set(secondaryNav.map((item) => item.key))

function closeDrawer(): void {
  drawerOpen.value = false
}

async function logout(): Promise<void> {
  try {
    const revokedOnServer = await auth.logout()
    await router.replace({ name: 'login' })
    if (!revokedOnServer) notifyWarning('已清除本机登录状态，但服务端会话撤销结果未确认。')
  } catch (error) {
    notifyApiError(error, '退出登录')
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') closeDrawer()
}

watch(
  () => route.fullPath,
  () => {
    closeDrawer()
    if (secondaryKeys.has(String(route.meta.navKey ?? ''))) moreOpen.value = true
  },
  { immediate: true },
)
onMounted(() => globalThis.addEventListener('keydown', handleKeydown))
onBeforeUnmount(() => globalThis.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="admin-shell">
    <a class="skip-link" href="#admin-main">跳到主要内容</a>

    <div v-if="drawerOpen" class="drawer-scrim" aria-hidden="true" @click="closeDrawer" />
    <aside
      class="admin-sidebar"
      :class="{ 'admin-sidebar--open': drawerOpen }"
      aria-label="管理端导航"
    >
      <div class="admin-sidebar__head">
        <RouterLink to="/admin/docs" aria-label="运营管理首页" @click="closeDrawer">
          <BrandMark />
        </RouterLink>
        <button
          type="button"
          class="btn-icon sidebar-close"
          aria-label="关闭导航"
          @click="closeDrawer"
        >
          <AppIcon name="x" />
        </button>
      </div>

      <span class="space-label">运营管理</span>

      <nav class="side-nav" aria-label="运营管理">
        <RouterLink
          v-for="item in primaryNav"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ 'is-active': route.meta.navKey === item.key }"
        >
          <AppIcon :name="item.icon" :size="18" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </nav>

      <button
        type="button"
        class="nav-more-toggle"
        :aria-expanded="moreOpen"
        aria-controls="admin-more-nav"
        @click="moreOpen = !moreOpen"
      >
        <span><AppIcon name="layers" :size="16" /> 更多工具</span>
        <AppIcon :name="moreOpen ? 'chevron-up' : 'chevron-down'" :size="14" />
      </button>
      <nav
        v-show="moreOpen"
        id="admin-more-nav"
        class="side-nav side-nav--secondary"
        aria-label="更多管理工具"
      >
        <RouterLink
          v-for="item in secondaryNav"
          :key="item.to"
          :to="item.to"
          class="nav-item nav-item--secondary"
          :class="{ 'is-active': route.meta.navKey === item.key }"
        >
          <AppIcon :name="item.icon" :size="17" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </nav>

      <div class="admin-sidebar__foot">
        <RouterLink :to="auth.consultationPath" class="space-switch">
          <AppIcon name="chat" :size="16" />
          返回用户空间
          <AppIcon name="arrow-right" :size="13" />
        </RouterLink>
        <div class="admin-profile">
          <RouterLink to="/profile" class="admin-profile__main">
            <span class="avatar avatar--sm">{{ auth.user?.nickname?.slice(0, 1) || '管' }}</span>
            <span class="admin-profile__text">
              <strong>{{ auth.user?.nickname || '管理员' }}</strong>
              <small>运营管理员</small>
            </span>
          </RouterLink>
          <button
            type="button"
            class="btn-icon"
            aria-label="退出当前账号"
            title="退出当前账号"
            :disabled="auth.signingOut"
            @click="logout"
          >
            <AppIcon name="logout" :size="17" />
          </button>
        </div>
      </div>
    </aside>

    <div class="admin-frame">
      <div class="sticky-top">
        <div v-if="auth.isPreview" class="preview-ribbon">
          <AppIcon name="info" :size="13" />
          {{ PREVIEW_BANNER }}
        </div>
        <header class="admin-topbar">
          <div class="topbar-left">
            <button
              type="button"
              class="btn-icon menu-toggle"
              aria-label="打开导航"
              @click="drawerOpen = true"
            >
              <AppIcon name="menu" />
            </button>
            <span class="topbar-title">{{ route.meta.title || '文档工作台' }}</span>
          </div>
          <div class="topbar-right">
            <RouterLink :to="auth.consultationPath" class="btn btn-ghost btn-sm">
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
  z-index: 100;
  top: -60px;
  left: 1rem;
  padding: 0.55rem 0.85rem;
  border-radius: 8px;
  color: #fff;
  background: var(--forest);
}

.skip-link:focus {
  top: 0.8rem;
}

.admin-shell {
  min-height: 100vh;
  background: var(--paper);
}

.admin-sidebar {
  position: fixed;
  inset: 0 auto 0 0;
  z-index: 40;
  display: flex;
  flex-direction: column;
  width: 236px;
  padding: 1.15rem 0.85rem 0.9rem;
  overflow-y: auto;
  border-right: 1px solid var(--line);
  background: var(--surface);
}

.admin-sidebar__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.1rem 0.45rem 0.9rem;
}

.sidebar-close {
  display: none;
}

.space-label {
  margin: 0 0.68rem 0.5rem;
  color: var(--muted);
  font-size: 0.68rem;
  font-weight: 600;
  letter-spacing: 0.08em;
}

.side-nav {
  display: grid;
  gap: 0.18rem;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 0.62rem;
  min-height: 2.45rem;
  padding: 0 0.68rem;
  border-radius: 9px;
  color: var(--ink-soft);
  font-size: 0.84rem;
  font-weight: 500;
  transition:
    background-color 0.15s ease,
    color 0.15s ease;
}

.nav-item:hover {
  color: var(--ink);
  background: var(--surface-soft);
}

.nav-item.is-active {
  color: var(--forest-deep);
  background: var(--forest-soft);
  font-weight: 600;
}

.nav-more-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  margin-top: 0.9rem;
  padding: 0.55rem 0.68rem;
  border-radius: 9px;
  color: var(--muted);
  font-size: 0.76rem;
  font-weight: 600;
}

.nav-more-toggle:hover {
  color: var(--ink);
  background: var(--surface-soft);
}

.nav-more-toggle > span {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
}

.side-nav--secondary {
  margin-top: 0.25rem;
  padding-left: 0.4rem;
}

.nav-item--secondary {
  min-height: 2.2rem;
  font-size: 0.8rem;
}

.admin-sidebar__foot {
  margin-top: auto;
  padding-top: 1rem;
}

.space-switch {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  padding: 0.5rem 0.62rem;
  border-radius: 9px;
  color: var(--ink-soft);
  font-size: 0.76rem;
  font-weight: 600;
}

.space-switch:hover {
  color: var(--forest-deep);
  background: var(--surface-soft);
}

.space-switch :deep(svg:last-child) {
  margin-left: auto;
}

.admin-profile {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  margin-top: 0.4rem;
  padding: 0.55rem 0.35rem 0;
  border-top: 1px solid var(--line);
}

.admin-profile__main {
  display: flex;
  align-items: center;
  flex: 1;
  gap: 0.55rem;
  min-width: 0;
  color: var(--ink);
}

.admin-profile__text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.3;
}

.admin-profile__text strong {
  overflow: hidden;
  font-size: 0.8rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.admin-profile__text small {
  margin-top: 0.12rem;
  color: var(--muted);
  font-size: 0.66rem;
}

.avatar {
  display: inline-grid;
  place-items: center;
  flex: none;
  width: 2.3rem;
  height: 2.3rem;
  border-radius: 50%;
  color: var(--forest-deep);
  background: var(--forest-soft);
  font-family: var(--font-display);
  font-size: 0.82rem;
  font-weight: 700;
}

.avatar--sm {
  width: 2rem;
  height: 2rem;
}

.admin-frame {
  min-height: 100vh;
  margin-left: 236px;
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
  min-height: 3.55rem;
  padding: 0 1.6rem;
  border-bottom: 1px solid var(--line);
  background: rgb(255 255 255 / 90%);
  backdrop-filter: blur(12px);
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

.topbar-title {
  color: var(--ink);
  font-size: 0.9rem;
  font-weight: 600;
}

.admin-content {
  width: 100%;
  max-width: 1400px;
  margin: 0 auto;
  padding: clamp(1rem, 2vw, 1.6rem);
}

.drawer-scrim {
  display: none;
}

@media (max-width: 1024px) {
  .admin-sidebar {
    width: min(84vw, 264px);
    transform: translateX(-102%);
    transition: transform 0.22s ease;
  }

  .admin-sidebar--open {
    transform: translateX(0);
  }

  .sidebar-close,
  .menu-toggle {
    display: grid;
  }

  .admin-frame {
    margin-left: 0;
  }

  .drawer-scrim {
    position: fixed;
    inset: 0;
    z-index: 35;
    display: block;
    background: rgb(15 23 42 / 36%);
  }

  .admin-topbar {
    padding: 0 1rem;
  }
}

@media (max-width: 560px) {
  .hide-narrow {
    display: none;
  }
}
</style>
