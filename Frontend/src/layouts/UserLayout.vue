<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { PREVIEW_BANNER } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { notifyApiError } from '@/utils/feedback'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const drawerOpen = ref(false)
const moreOpen = ref(false)

const primaryNav = [
  { to: '/chat', label: '智能咨询', icon: 'chat' },
  { to: '/kb', label: '知识库', icon: 'book' },
]

const secondaryNav = [
  { to: '/history', label: '历史会话', icon: 'clock' },
  { to: '/favorites', label: '我的收藏', icon: 'bookmark' },
  { to: '/profile', label: '个人资料', icon: 'user' },
]

function closeDrawer(): void {
  drawerOpen.value = false
}

function startNewChat(): void {
  closeDrawer()
  if (route.name === 'chat' && !route.params.sessionId) {
    void router.replace({ name: 'chat', query: { new: String(Date.now()) } })
  } else {
    void router.push({ name: 'chat' })
  }
}

async function logout(): Promise<void> {
  try {
    if (await auth.logout()) await router.replace({ name: 'login' })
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
    if (
      secondaryNav.some((item) => route.path === item.to || route.path.startsWith(`${item.to}/`))
    ) {
      moreOpen.value = true
    }
  },
  { immediate: true },
)
onMounted(() => globalThis.addEventListener('keydown', handleKeydown))
onBeforeUnmount(() => globalThis.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="user-shell">
    <a class="skip-link" href="#user-main">跳到主要内容</a>

    <div v-if="drawerOpen" class="drawer-scrim" aria-hidden="true" @click="closeDrawer" />
    <aside
      class="user-sidebar"
      :class="{ 'user-sidebar--open': drawerOpen }"
      aria-label="用户端导航"
    >
      <div class="user-sidebar__head">
        <RouterLink to="/chat" aria-label="CampusQA 首页" @click="closeDrawer">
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

      <button type="button" class="new-chat" @click="startNewChat">
        <AppIcon name="plus" :size="17" />
        发起新咨询
      </button>

      <nav class="side-nav" aria-label="咨询空间">
        <RouterLink
          v-for="item in primaryNav"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{
            'is-active':
              route.path === item.to || (item.to === '/kb' && route.path.startsWith('/kb/')),
          }"
        >
          <AppIcon :name="item.icon" :size="18" />
          <span>{{ item.label }}</span>
          <span v-if="item.to === '/chat' && auth.isPreview" class="nav-dot" aria-hidden="true" />
        </RouterLink>
      </nav>

      <button
        type="button"
        class="nav-more-toggle"
        :aria-expanded="moreOpen"
        aria-controls="user-more-nav"
        @click="moreOpen = !moreOpen"
      >
        <span><AppIcon name="layers" :size="16" /> 我的内容</span>
        <AppIcon :name="moreOpen ? 'chevron-up' : 'chevron-down'" :size="14" />
      </button>
      <nav
        v-show="moreOpen"
        id="user-more-nav"
        class="side-nav side-nav--secondary"
        aria-label="我的内容"
      >
        <RouterLink
          v-for="item in secondaryNav"
          :key="item.to"
          :to="item.to"
          class="nav-item nav-item--secondary"
          :class="{ 'is-active': route.path === item.to }"
        >
          <AppIcon :name="item.icon" :size="17" />
          <span>{{ item.label }}</span>
        </RouterLink>
      </nav>

      <div class="user-sidebar__foot">
        <RouterLink v-if="auth.isAdmin" to="/admin/docs" class="admin-entry">
          <AppIcon name="shield" :size="16" />
          运营管理空间
          <AppIcon name="arrow-right" :size="13" />
        </RouterLink>
        <div class="profile-card">
          <RouterLink to="/profile" class="profile-card__main" @click="closeDrawer">
            <span class="avatar avatar--sm">{{ auth.user?.nickname?.slice(0, 1) || '访' }}</span>
            <span class="profile-card__text">
              <strong>{{ auth.user?.nickname || '访客' }}</strong>
              <small>{{ auth.isAdmin ? '管理员' : '学生用户' }}</small>
            </span>
          </RouterLink>
          <button
            type="button"
            class="btn-icon profile-card__logout"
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

    <div class="user-frame">
      <div class="sticky-top">
        <div v-if="auth.isPreview" class="preview-ribbon">
          <AppIcon name="info" :size="13" />
          {{ PREVIEW_BANNER }}
        </div>
        <header class="user-topbar">
          <div class="topbar-left">
            <button
              type="button"
              class="btn-icon menu-toggle"
              aria-label="打开导航"
              @click="drawerOpen = true"
            >
              <AppIcon name="menu" />
            </button>
            <span class="topbar-context">{{ route.meta.title || '智能咨询' }}</span>
          </div>
          <div class="topbar-right">
            <span v-if="auth.isPreview" class="chip chip--gold">开发预览</span>
            <RouterLink
              v-if="auth.isAdmin"
              to="/admin/docs"
              class="btn btn-ghost btn-sm topbar-admin"
            >
              <AppIcon name="shield" :size="15" />
              <span class="hide-narrow">管理后台</span>
            </RouterLink>
            <RouterLink to="/profile" class="topbar-user" aria-label="打开个人资料">
              <span class="avatar avatar--sm">{{ auth.user?.nickname?.slice(0, 1) || '访' }}</span>
              <span class="topbar-user__name">{{ auth.user?.nickname || '访客' }}</span>
            </RouterLink>
          </div>
        </header>
      </div>

      <main id="user-main" class="user-content">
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

.user-shell {
  min-height: 100vh;
}

.user-sidebar {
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

.user-sidebar__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.1rem 0.45rem 1rem;
}

.sidebar-close {
  display: none;
}

.new-chat {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.42rem;
  width: 100%;
  min-height: 2.55rem;
  border-radius: 10px;
  color: #fff;
  background: var(--forest);
  font-size: 0.84rem;
  font-weight: 600;
  transition: background-color 0.15s ease;
}

.new-chat:hover {
  background: var(--forest-deep);
}

.side-nav {
  display: grid;
  gap: 0.18rem;
  margin-top: 1rem;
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

.nav-dot {
  width: 0.36rem;
  height: 0.36rem;
  margin-left: auto;
  border-radius: 50%;
  background: var(--forest);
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

.user-sidebar__foot {
  margin-top: auto;
  padding-top: 1rem;
}

.admin-entry {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  margin-bottom: 0.5rem;
  padding: 0.5rem 0.62rem;
  border-radius: 9px;
  color: var(--forest-deep);
  background: var(--surface-soft);
  font-size: 0.76rem;
  font-weight: 600;
}

.admin-entry:hover {
  background: var(--forest-soft);
}

.admin-entry :deep(svg:last-child) {
  margin-left: auto;
}

.profile-card {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.55rem 0.35rem 0;
  border-top: 1px solid var(--line);
}

.profile-card__main {
  display: flex;
  align-items: center;
  flex: 1;
  gap: 0.55rem;
  min-width: 0;
  color: var(--ink);
}

.profile-card__text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.3;
}

.profile-card__text strong {
  overflow: hidden;
  font-size: 0.8rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.profile-card__text small {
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

.user-frame {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  margin-left: 236px;
}

.sticky-top {
  position: sticky;
  top: 0;
  z-index: 30;
}

.user-topbar {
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

.topbar-context {
  color: var(--ink);
  font-size: 0.9rem;
  font-weight: 600;
}

.topbar-user {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  color: var(--ink);
  font-size: 0.8rem;
  font-weight: 600;
}

.topbar-user__name {
  max-width: 6rem;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.user-content {
  flex: 1;
  width: 100%;
  max-width: 1360px;
  margin: 0 auto;
  padding: clamp(1rem, 2vw, 1.6rem);
}

.drawer-scrim {
  display: none;
}

@media (max-width: 1024px) {
  .user-sidebar {
    width: min(84vw, 264px);
    transform: translateX(-102%);
    transition: transform 0.22s ease;
  }

  .user-sidebar--open {
    transform: translateX(0);
  }

  .sidebar-close,
  .menu-toggle {
    display: grid;
  }

  .user-frame {
    margin-left: 0;
  }

  .drawer-scrim {
    position: fixed;
    inset: 0;
    z-index: 35;
    display: block;
    background: rgb(15 23 42 / 36%);
  }

  .user-topbar {
    padding: 0 1rem;
  }
}

@media (max-width: 560px) {
  .topbar-user__name,
  .hide-narrow {
    display: none;
  }
}
</style>
