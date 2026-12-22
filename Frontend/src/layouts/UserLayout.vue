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

const primaryNav = [
  { to: '/chat', label: '智能咨询', icon: 'chat' },
  { to: '/history', label: '历史会话', icon: 'clock' },
  { to: '/favorites', label: '我的收藏', icon: 'bookmark' },
  { to: '/kb', label: '知识库', icon: 'book' },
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
onMounted(() => globalThis.addEventListener('keydown', handleKeydown))
onBeforeUnmount(() => globalThis.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="user-shell">
    <a class="skip-link" href="#user-main">跳到主要内容</a>

    <div v-if="drawerOpen" class="drawer-scrim" aria-hidden="true" @click="closeDrawer" />
    <aside class="user-sidebar" :class="{ 'user-sidebar--open': drawerOpen }" aria-label="用户端导航">
      <div class="user-sidebar__head">
        <RouterLink to="/chat" aria-label="CampusQA 首页" @click="closeDrawer">
          <BrandMark inverted />
        </RouterLink>
        <button type="button" class="btn-icon sidebar-close" aria-label="关闭导航" @click="closeDrawer">
          <AppIcon name="x" />
        </button>
      </div>

      <button type="button" class="new-chat" @click="startNewChat">
        <AppIcon name="plus" :size="18" />
        发起新咨询
        <span class="new-chat__key">N</span>
      </button>

      <p class="nav-group-label">我的咨询空间</p>
      <nav class="side-nav" aria-label="咨询空间">
        <RouterLink
          v-for="item in primaryNav"
          :key="item.to"
          :to="item.to"
          class="nav-item"
          :class="{ 'is-active': route.path === item.to || (item.to === '/kb' && route.path.startsWith('/kb/')) }"
        >
          <AppIcon :name="item.icon" :size="19" />
          <span>{{ item.label }}</span>
          <span v-if="item.to === '/chat' && auth.isPreview" class="nav-dot" aria-hidden="true" />
        </RouterLink>
      </nav>

      <div class="user-sidebar__note">
        <AppIcon name="shield" :size="18" />
        <p>回答仅依据已发布且当前有效的文档，并附可追溯引用。</p>
      </div>

      <div class="user-sidebar__foot">
        <RouterLink v-if="auth.isAdmin" to="/admin/docs" class="admin-entry">
          <AppIcon name="shield" :size="17" />
          进入运营管理空间
          <AppIcon name="arrow-right" :size="14" />
        </RouterLink>
        <div class="profile-card">
          <RouterLink to="/profile" class="profile-card__main" @click="closeDrawer">
            <span class="avatar avatar--sm">{{ auth.user?.nickname?.slice(0, 1) || '访' }}</span>
            <span class="profile-card__text">
              <strong>{{ auth.user?.nickname || '访客' }}</strong>
              <small>{{ auth.isAdmin ? '管理员' : '学生用户' }}</small>
            </span>
          </RouterLink>
          <button type="button" class="btn-icon profile-card__logout" aria-label="退出当前账号" title="退出当前账号" @click="logout">
            <AppIcon name="logout" :size="18" />
          </button>
        </div>
      </div>
    </aside>

    <div class="user-frame">
      <div class="sticky-top">
        <div v-if="auth.isPreview" class="preview-ribbon">
          <AppIcon name="info" :size="14" />
          {{ PREVIEW_BANNER }}
        </div>
        <header class="user-topbar">
          <div class="topbar-left">
            <button type="button" class="btn-icon menu-toggle" aria-label="打开导航" @click="drawerOpen = true">
              <AppIcon name="menu" />
            </button>
            <span class="topbar-context">咨询空间 <span class="context-slash">/</span> {{ route.meta.title || '智能咨询' }}</span>
          </div>
          <div class="topbar-right">
            <span v-if="auth.isPreview" class="chip chip--gold">
              <AppIcon name="flask" :size="13" />
              开发预览
            </span>
            <span v-else class="online-note"><span class="online-dot" />服务已连接</span>
            <RouterLink v-if="auth.isAdmin" to="/admin/docs" class="btn btn-ghost btn-sm topbar-admin">
              <AppIcon name="shield" :size="15" />
              管理空间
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

.user-shell {
  min-height: 100vh;
}

.user-sidebar {
  position: fixed;
  inset: 0 auto 0 0;
  z-index: 40;
  display: flex;
  flex-direction: column;
  width: 252px;
  padding: 1.3rem 1rem 1rem;
  overflow-y: auto;
  color: #e9f0e9;
  background:
    radial-gradient(circle at 18% 0%, rgb(218 180 109 / 20%), transparent 17rem),
    linear-gradient(170deg, #184f40 0%, #103b30 58%, #0d3027 100%);
  box-shadow: 8px 0 32px rgb(15 50 40 / 12%);
}

.user-sidebar::after {
  position: absolute;
  inset: auto 0 0;
  height: 230px;
  background:
    repeating-linear-gradient(135deg, transparent 0 22px, rgb(255 253 248 / 2.8%) 22px 23px);
  pointer-events: none;
  content: '';
}

.user-sidebar > * {
  position: relative;
  z-index: 1;
}

.user-sidebar__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.1rem 0.45rem 1.1rem;
}

.sidebar-close {
  display: none;
  color: #e1ece4;
}

.new-chat {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  width: 100%;
  min-height: 2.8rem;
  padding: 0 0.85rem;
  border: 1px solid rgb(242 220 173 / 50%);
  border-radius: 12px;
  color: #173d31;
  background: linear-gradient(135deg, #f0dab0, #dfbf85);
  font-size: 0.88rem;
  font-weight: 700;
  text-align: left;
  box-shadow: 0 8px 20px rgb(7 27 21 / 20%);
  transition:
    transform 0.16s ease,
    filter 0.16s ease;
}

.new-chat:hover {
  filter: brightness(1.04);
  transform: translateY(-1px);
}

.new-chat__key {
  margin-left: auto;
  padding: 0.04rem 0.36rem;
  border: 1px solid rgb(23 61 49 / 24%);
  border-radius: 5px;
  font-family: var(--font-mono);
  font-size: 0.64rem;
  opacity: 0.72;
}

.nav-group-label {
  margin: 1.4rem 0.55rem 0.5rem;
  color: #a8c0b2;
  font-size: 0.66rem;
  font-weight: 700;
  letter-spacing: 0.14em;
}

.side-nav {
  display: grid;
  gap: 0.22rem;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 0.68rem;
  min-height: 2.65rem;
  padding: 0 0.75rem;
  border-radius: 10px;
  color: #d4e0d7;
  font-size: 0.88rem;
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
  background: linear-gradient(90deg, rgb(223 189 126 / 22%), rgb(255 253 248 / 7%));
  box-shadow: inset 2px 0 0 #ddb770;
}

.nav-item.is-active :deep(svg) {
  color: #e7c98f;
}

.nav-dot {
  width: 0.38rem;
  height: 0.38rem;
  margin-left: auto;
  border-radius: 50%;
  background: #e7c98f;
}

.user-sidebar__note {
  display: flex;
  align-items: flex-start;
  gap: 0.55rem;
  margin: 1.35rem 0.25rem 0;
  padding: 0.8rem 0.75rem;
  border: 1px solid rgb(215 231 218 / 12%);
  border-radius: 12px;
  color: #b8cbbf;
  background: rgb(6 27 21 / 20%);
}

.user-sidebar__note p {
  font-size: 0.72rem;
  line-height: 1.65;
}

.user-sidebar__foot {
  margin-top: auto;
  padding-top: 1.2rem;
}

.admin-entry {
  display: flex;
  align-items: center;
  gap: 0.48rem;
  margin-bottom: 0.7rem;
  padding: 0.55rem 0.65rem;
  border-radius: 9px;
  color: #ead5af;
  font-size: 0.76rem;
  font-weight: 650;
}

.admin-entry:hover {
  color: #fff5df;
  background: rgb(255 253 248 / 6%);
}

.admin-entry :deep(svg:last-child) {
  margin-left: auto;
}

.profile-card {
  display: flex;
  align-items: center;
  gap: 0.3rem;
  padding: 0.62rem 0.5rem;
  border-top: 1px solid rgb(218 232 220 / 12%);
}

.profile-card__main {
  display: flex;
  align-items: center;
  gap: 0.62rem;
  min-width: 0;
  flex: 1;
  color: #f5f7f1;
}

.profile-card__main:hover {
  color: #fff;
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
  text-overflow: ellipsis;
  white-space: nowrap;
}

.profile-card__text small {
  margin-top: 0.16rem;
  color: #a7bcae;
  font-size: 0.67rem;
}

.profile-card__logout {
  color: #a9bfb0;
}

.profile-card__logout:hover {
  color: #fff;
  background: rgb(255 253 248 / 10%) !important;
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

.user-sidebar .avatar--sm {
  border: 1px solid rgb(255 253 248 / 26%);
  background: rgb(255 253 248 / 11%);
}

.user-frame {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  margin-left: 252px;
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
  min-height: 4.15rem;
  padding: 0 2rem;
  border-bottom: 1px solid var(--line);
  background: rgb(255 253 248 / 86%);
  backdrop-filter: blur(16px);
}

.topbar-left,
.topbar-right {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  min-width: 0;
}

.menu-toggle {
  display: none;
}

.topbar-context {
  color: var(--muted);
  font-size: 0.8rem;
  font-weight: 550;
}

.context-slash {
  margin: 0 0.3rem;
  color: var(--line-strong);
}

.online-note {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  color: var(--muted);
  font-size: 0.75rem;
}

.online-dot {
  width: 0.42rem;
  height: 0.42rem;
  border-radius: 50%;
  background: var(--ok);
  box-shadow: 0 0 0 3px rgb(42 106 81 / 12%);
}

.topbar-user {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin-left: 0.3rem;
  color: var(--ink);
  font-size: 0.8rem;
  font-weight: 650;
}

.topbar-user:hover {
  color: var(--forest);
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
  max-width: 1500px;
  margin: 0 auto;
  padding: clamp(1.15rem, 2.2vw, 2rem);
}

.drawer-scrim {
  display: none;
}

@media (max-width: 1024px) {
  .user-sidebar {
    width: min(86vw, 280px);
    transform: translateX(-102%);
    transition: transform 0.24s ease;
  }

  .user-sidebar--open {
    transform: translateX(0);
  }

  .sidebar-close {
    display: grid;
  }

  .user-frame {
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

  .user-topbar {
    padding: 0 1.1rem;
  }
}

@media (max-width: 640px) {
  .topbar-context {
    display: none;
  }

  .topbar-user__name,
  .online-note,
  .topbar-admin {
    display: none;
  }

  .topbar-right {
    margin-left: auto;
  }
}
</style>
