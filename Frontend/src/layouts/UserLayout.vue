<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, RouterView, useRoute, useRouter } from 'vue-router'

import AppIcon from '@/components/AppIcon.vue'
import BrandMark from '@/components/BrandMark.vue'
import { PREVIEW_BANNER } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import { useProfileActivityStore } from '@/stores/profileActivity'
import { useRecentSessionsStore } from '@/stores/recentSessions'
import { notifyApiError, notifyWarning } from '@/utils/feedback'

const auth = useAuthStore()
const recents = useRecentSessionsStore()
const profileActivity = useProfileActivityStore()
const route = useRoute()
const router = useRouter()
const drawerOpen = ref(false)
const moreOpen = ref(true)

const primaryNav = [
  { to: '/chat', label: '智能咨询', icon: 'chat' },
  { to: '/kb', label: '知识库', icon: 'book' },
]

const secondaryNav = [
  { to: '/history', label: '历史会话', icon: 'clock' },
  { to: '/favorites', label: '我的收藏', icon: 'bookmark' },
  { to: '/profile', label: '个人资料', icon: 'user' },
]

const activeSessionId = computed(() => {
  const value = route.params.sessionId
  return typeof value === 'string' && value ? value : null
})

const menuTrigger = ref<HTMLButtonElement | null>(null)
const closeButton = ref<HTMLButtonElement | null>(null)

async function openDrawer(): Promise<void> {
  drawerOpen.value = true
  await nextTick()
  closeButton.value?.focus()
}

function closeDrawer(): void {
  if (!drawerOpen.value) return
  drawerOpen.value = false
  void nextTick(() => menuTrigger.value?.focus())
}

function startNewChat(): void {
  closeDrawer()
  // 已在空白会话页时无需跳转，只需清掉未发送的草稿。
  if (route.name === 'chat' && !route.params.sessionId) {
    auth.setChatDraft('', '')
    return
  }
  void router.push({ name: 'chat' })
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
    if (
      secondaryNav.some((item) => route.path === item.to || route.path.startsWith(`${item.to}/`))
    ) {
      moreOpen.value = true
    }
  },
  { immediate: true },
)
watch(
  [() => auth.user?.id, () => auth.token, () => auth.isPreview],
  () => {
    void recents.refreshRecentSessions()
    void profileActivity.ensureUnread().catch(() => undefined)
  },
  { immediate: true },
)

onMounted(() => {
  globalThis.addEventListener('keydown', handleKeydown)
})
onBeforeUnmount(() => globalThis.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="user-shell">
    <a class="skip-link" href="#user-main">跳到主要内容</a>

    <div v-if="drawerOpen" class="drawer-scrim" aria-hidden="true" @click="closeDrawer" />
    <aside
      v-show="drawerOpen"
      id="account-drawer"
      class="user-sidebar"
      role="dialog"
      aria-modal="true"
      :class="{ 'user-sidebar--open': drawerOpen }"
      aria-label="用户端导航"
    >
      <div class="user-sidebar__head">
        <RouterLink to="/chat" aria-label="CampusQA 首页" @click="closeDrawer">
          <BrandMark />
        </RouterLink>
        <button
          type="button"
          ref="closeButton"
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
        </RouterLink>
      </nav>

      <nav class="recent-nav" aria-label="最近会话">
        <p class="recent-nav__label">最近会话</p>
        <div v-if="recents.recentSessionGroups.length" class="recent-nav__list">
          <section
            v-for="group in recents.recentSessionGroups"
            :key="group.label"
            class="recent-group"
          >
            <p class="recent-group__label">{{ group.label }}</p>
            <RouterLink
              v-for="item in group.items"
              :key="item.id"
              :to="{ name: 'chat', params: { sessionId: item.id } }"
              class="recent-item"
              :class="{ 'is-active': item.id === activeSessionId }"
              :title="item.title"
              @click="closeDrawer"
            >
              <AppIcon name="chat" :size="14" />
              <span class="recent-item__title">{{ item.title }}</span>
              <AppIcon v-if="item.isPinned" name="pin" :size="12" class="recent-item__pin" />
            </RouterLink>
          </section>
        </div>
        <p v-else class="recent-nav__empty">提出第一个问题，会话会出现在这里</p>
        <RouterLink to="/history" class="recent-nav__all" @click="closeDrawer">
          全部历史
          <AppIcon name="arrow-right" :size="12" />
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
          <span
            v-if="item.to === '/profile' && profileActivity.unreadTotal > 0"
            class="nav-badge"
            :aria-label="`${profileActivity.unreadTotal} 条未读通知`"
          >
            {{ profileActivity.unreadTotal > 99 ? '99+' : profileActivity.unreadTotal }}
          </span>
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

    <div class="user-frame" :inert="drawerOpen">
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
              aria-controls="account-drawer"
              :aria-expanded="drawerOpen"
              ref="menuTrigger"
              @click="openDrawer"
            >
              <AppIcon name="menu" />
            </button>
            <RouterLink to="/chat" aria-label="CampusQA 首页"><BrandMark /></RouterLink>
          </div>
          <nav class="sky-nav" aria-label="常用功能">
            <RouterLink
              v-for="item in [...primaryNav, ...secondaryNav.slice(0, 2)]"
              :key="item.to"
              :to="item.to"
              :class="{ active: route.path === item.to || route.path.startsWith(item.to + '/') }"
            >
              <AppIcon :name="item.icon" :size="17" />{{ item.label }}
            </RouterLink>
          </nav>
          <div class="topbar-right">
            <button
              v-if="activeSessionId"
              class="btn btn-soft btn-sm"
              type="button"
              @click="startNewChat"
            >
              <AppIcon name="plus" :size="16" /> 新咨询
            </button>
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

      <main id="user-main" class="user-content" :class="{ 'is-chat': route.name === 'chat' }">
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
  display: grid;
}

.new-chat {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 0.42rem;
  min-height: 2.8rem;
  border-radius: 14px;
  color: #fff;
  background: var(--forest);
  width: 100%;
  font-size: 0.92rem;
  font-weight: 600;
  transition:
    transform 180ms var(--ease-out),
    background 180ms;
}

.new-chat:hover {
  background: var(--forest-deep);
  transform: translateY(-2px);
}

.side-nav {
  display: grid;
  gap: 0.18rem;
  margin-top: 1rem;
}

.recent-nav {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 4rem;
  margin-top: 0.9rem;
}

.recent-nav__label {
  margin: 0 0 0.35rem;
  padding: 0 0.68rem;
  color: var(--muted);
  font-size: 0.7rem;
  font-weight: 600;
}

.recent-nav__list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.recent-group__label {
  margin: 0.5rem 0 0.2rem;
  padding: 0 0.68rem;
  color: var(--muted);
  font-size: 0.66rem;
}

.recent-group:first-child .recent-group__label {
  margin-top: 0;
}

.recent-item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-height: 2.15rem;
  padding: 0 0.68rem;
  border-radius: 8px;
  color: var(--ink-soft);
  font-size: 0.8rem;
  transition:
    background-color 0.15s ease,
    color 0.15s ease;
}

.recent-item:hover {
  color: var(--ink);
  background: var(--surface-soft);
}

.recent-item.is-active {
  color: var(--forest-deep);
  background: var(--forest-soft);
  font-weight: 600;
}

.recent-item__title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.recent-item__pin {
  flex: none;
  color: var(--gold-deep);
}

.recent-nav__empty {
  margin: 0;
  padding: 0.4rem 0.68rem;
  color: var(--muted);
  font-size: 0.74rem;
  line-height: 1.6;
}

.recent-nav__all {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  margin-top: 0.35rem;
  padding: 0.4rem 0.68rem;
  border-radius: 8px;
  color: var(--muted);
  font-size: 0.74rem;
  font-weight: 600;
}

.recent-nav__all:hover {
  color: var(--forest-deep);
  background: var(--surface-soft);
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

.nav-badge {
  min-width: 1.35rem;
  margin-left: auto;
  padding: 0.05rem 0.38rem;
  border-radius: 999px;
  color: #fff;
  background: var(--danger, #c2413b);
  font-size: 0.68rem;
  font-weight: 700;
  line-height: 1.35;
  text-align: center;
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
  margin: 0;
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
  border-bottom: 1px solid transparent;
  background: rgb(255 255 255 / 94%);
  border-bottom-color: var(--line);
}

.topbar-left,
.topbar-right {
  display: flex;
  align-items: center;
  gap: 0.55rem;
  min-width: 0;
}

@media (prefers-reduced-motion: no-preference) {
  .topbar-left :deep(.brand__mark) {
    transition: transform 360ms var(--ease-out);
  }
  .topbar-left a:is(:hover, :focus-visible) :deep(.brand__mark) {
    transform: translate(3px, -4px) rotate(-10deg);
  }
}

.menu-toggle {
  display: grid;
  color: var(--ink);
}
.topbar-user,
.topbar-admin {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  color: var(--ink);
}
.sky-nav {
  display: flex;
  align-items: center;
  gap: clamp(0.4rem, 2vw, 2rem);
}
.sky-nav a {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  color: var(--ink-soft);
  padding: 0.4rem 0.65rem;
  font-weight: 550;
}
.sky-nav a:hover,
.sky-nav .active {
  color: var(--accent);
}
.sky-nav .active {
  background: var(--accent-soft);
  border-radius: 100px;
}
.user-frame:has(.is-welcome) {
  min-height: 100dvh;
  isolation: isolate;
  overflow-x: clip;
  background:
    radial-gradient(ellipse at 50% 40%, #fff 8%, transparent 69%),
    linear-gradient(165deg, #eaf1ff, #f8faff 54%, #edf3ff);
}
@media (min-width: 70rem) {
  .user-frame:has(.is-welcome)::before,
  .user-frame:has(.is-welcome)::after {
    content: '';
    position: absolute;
    z-index: -1;
    top: 21svh;
    left: 0;
    width: min(29vw, 36rem);
    aspect-ratio: 880 / 580;
    background: url('@/assets/cirrus.webp') left center / 200% auto no-repeat;
    pointer-events: none;
  }
  .user-frame:has(.is-welcome)::after {
    inset: 12svh 0 auto auto;
    background-position: right center;
  }
}
.user-frame:has(.is-welcome) .user-topbar {
  background: transparent;
  border: none;
}
.user-frame:has(.is-welcome) .sky-nav a {
  color: var(--ink);
}
.user-frame:has(.is-welcome) .sky-nav a:hover,
.user-frame:has(.is-welcome) .sky-nav .active {
  background: #ffffffb8;
  border-radius: 100px;
}
.user-frame:has(.is-welcome) .avatar {
  color: white;
  background: var(--ink);
}
.user-frame:has(.is-welcome) .sticky-top {
  position: relative;
}
.user-frame:has(.preview-ribbon) {
  --notice-height: 1.7rem;
}
.user-frame:has(.is-welcome) .user-content {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-content: center;
}
.user-frame:has(.is-welcome) .preview-ribbon {
  background: transparent;
  border: none;
  color: #204575;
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
  padding: clamp(1rem, 2.4vw, 2.5rem);
}

.user-content.is-chat {
  padding-block: 0;
}

.drawer-scrim {
  position: fixed;
  inset: 0;
  z-index: 35;
  background: rgb(14 34 76 / 23%);
  backdrop-filter: blur(5px);
}
.user-sidebar {
  width: min(86vw, 20rem);
  box-shadow: 10px 0 45px #0c30811c;
}
@media (prefers-reduced-motion: no-preference) {
  .user-sidebar {
    animation: pull-open 240ms var(--ease-out);
  }
  @keyframes pull-open {
    from {
      transform: translateX(-100%);
    }
  }
}
@media (max-width: 1060px) {
  .sky-nav a {
    font-size: 0.82rem;
    padding-inline: 0.4rem;
  }
  .topbar-user__name,
  .hide-narrow {
    display: none;
  }
  .user-topbar {
    padding: 0 0.8rem;
    gap: 0.3rem;
  }
}
@media (max-width: 840px) {
  .sky-nav,
  .topbar-admin {
    display: none;
  }
}
@media (max-width: 500px) {
  .topbar-left,
  .topbar-right {
    gap: 0.1rem;
  }
  .topbar-left :deep(.brand__text strong) {
    font-size: 1rem;
  }
  .user-topbar {
    padding: 0 0.5rem;
  }
  .topbar-left :deep(.brand) {
    gap: 0.18rem;
  }
  .topbar-right .btn {
    padding-inline: 0.38rem;
  }
}
@media (max-width: 380px) {
  .topbar-left :deep(.brand__text) {
    display: none;
  }
  .topbar-right .btn :deep(svg) {
    display: none;
  }
}
</style>
