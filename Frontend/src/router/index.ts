import { createRouter, createWebHistory } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  scrollBehavior(to, from, saved) {
    if (saved) return saved
    if (to.name === 'kb-document' && to.path === from.path) return false
    if (to.name === 'kb' && from.name === 'kb') {
      // Filtering also resets page to one. Only explicit paging should move the viewport.
      const sameFilters = ['topicId', 'deptId', 'q'].every(key => to.query[key] === from.query[key])
      return sameFilters && to.query.page !== from.query.page
        ? { el: '.catalog-results', top: 80 }
        : false
    }
    return { top: 0 }
  },
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/LoginView.vue'),
      meta: { public: true, title: '登录' },
    },
    {
      path: '/',
      component: () => import('@/layouts/UserLayout.vue'),
      meta: { requiresAuth: true },
      children: [
        { path: '', redirect: '/chat' },
        {
          path: 'chat/:sessionId?',
          name: 'chat',
          component: () => import('@/views/user/ChatView.vue'),
          meta: { title: '智能咨询' },
        },
        {
          path: 'history',
          name: 'history',
          component: () => import('@/views/user/HistoryView.vue'),
          meta: { title: '历史会话' },
        },
        {
          path: 'favorites',
          name: 'favorites',
          component: () => import('@/views/user/FavoritesView.vue'),
          meta: { title: '我的收藏' },
        },
        {
          path: 'profile',
          name: 'profile',
          component: () => import('@/views/user/ProfileView.vue'),
          meta: { title: '个人资料' },
        },
        {
          path: 'kb',
          name: 'kb',
          component: () => import('@/views/user/KbView.vue'),
          meta: { title: '知识库' },
        },
        {
          path: 'kb/:documentId',
          name: 'kb-document',
          component: () => import('@/views/user/DocumentReaderView.vue'),
          meta: { title: '文档阅读' },
        },
      ],
    },
    {
      path: '/admin',
      component: () => import('@/layouts/AdminLayout.vue'),
      redirect: '/admin/docs',
      meta: { requiresAuth: true, role: 'admin' },
      children: [
        {
          path: 'docs',
          name: 'admin-docs',
          component: () => import('@/views/admin/AdminDocsView.vue'),
          meta: { title: '文档工作台', navKey: 'docs' },
        },
        {
          path: 'docs/:id',
          name: 'admin-doc-detail',
          component: () => import('@/views/admin/AdminDocDetailView.vue'),
          meta: { title: '文档详情', navKey: 'docs' },
        },
        {
          path: 'review',
          name: 'admin-review',
          component: () => import('@/views/admin/AdminReviewView.vue'),
          meta: { title: '问答审计', navKey: 'review' },
        },
        {
          path: 'review/corrections',
          name: 'admin-corrections',
          component: () => import('@/views/admin/AdminCorrectionsView.vue'),
          meta: { title: '纠错处理', navKey: 'corrections' },
        },
        {
          path: 'review/gaps',
          name: 'admin-gaps',
          component: () => import('@/views/admin/AdminGapsView.vue'),
          meta: { title: '知识缺口', navKey: 'gaps' },
        },
        {
          path: 'faqs',
          name: 'admin-faqs',
          component: () => import('@/views/admin/AdminFaqsView.vue'),
          meta: { title: '标准问与 FAQ', navKey: 'faqs' },
        },
        {
          path: 'settings',
          name: 'admin-settings',
          component: () => import('@/views/admin/AdminSettingsView.vue'),
          meta: { title: '参数配置', navKey: 'settings' },
        },
        {
          path: 'model-routes',
          name: 'admin-model-routes',
          component: () => import('@/views/admin/AdminModelRoutesView.vue'),
          meta: { title: '模型路由', navKey: 'routes' },
        },
        {
          path: 'stats',
          name: 'admin-stats',
          component: () => import('@/views/admin/AdminStatsView.vue'),
          meta: { title: '统计看板', navKey: 'stats' },
        },
        {
          path: 'experiments',
          name: 'admin-experiments',
          component: () => import('@/views/admin/AdminExperimentsView.vue'),
          meta: { title: '对比实验台', navKey: 'experiments' },
        },
      ],
    },
    {
      path: '/forbidden',
      name: 'forbidden',
      component: () => import('@/views/ForbiddenView.vue'),
      meta: { requiresAuth: true, title: '无权限' },
    },
    {
      path: '/:pathMatch(.*)*',
      name: 'not-found',
      component: () => import('@/views/NotFoundView.vue'),
      meta: { public: true, title: '页面不存在' },
    },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  await auth.restoreSession()
  if (to.meta.public) {
    if (to.name === 'login' && auth.isAuthenticated) return auth.homePath
    return true
  }

  if (!auth.isAuthenticated) {
    return {
      name: 'login',
      query: { next: to.fullPath, ...(auth.expiredUserId ? { expired: '1' } : {}) },
    }
  }

  // 在渲染任何管理端页面前先校验管理端权限。
  if (to.meta.role === 'admin' && !auth.isAdmin) {
    return { name: 'forbidden', query: { from: to.fullPath } }
  }
  return true
})

router.afterEach((to) => {
  const auth = useAuthStore()
  if (to.name === 'chat' && auth.isAuthenticated) auth.consultationPath = to.path
  const base = 'CampusQA · 校园智能咨询'
  document.title = to.meta.title ? `${String(to.meta.title)} — ${base}` : base
})

export default router
