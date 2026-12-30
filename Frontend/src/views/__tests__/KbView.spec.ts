import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter, type Router } from 'vue-router'

import { clearStoredAuth } from '@/api/http'
import { PREVIEW_DOCUMENTS } from '@/data/fixtures'
import { useAuthStore } from '@/stores/auth'
import KbView from '@/views/user/KbView.vue'

const DEPARTMENTS = [
  { id: '1', name: '教务处', sortOrder: 10 },
  { id: '2', name: '图书馆', sortOrder: 20 },
]

const TOPICS = [
  { id: '10', name: '学籍与考务', sortOrder: 1 },
  { id: '11', name: '图书借阅', sortOrder: 2 },
]

interface DocFixture {
  id: string
  title: string
  deptId: string
  deptName: string
  topicId: string
  topicName: string
  versionNo: number
}

function makeDocs(): DocFixture[] {
  const docs: DocFixture[] = []
  for (let index = 1; index <= 20; index += 1) {
    const isLibrary = index % 2 === 0
    const isBorrow = index % 3 === 0
    docs.push({
      id: String(100 + index),
      title: `测试制度文档 ${index} 号`,
      deptId: isLibrary ? '2' : '1',
      deptName: isLibrary ? '图书馆' : '教务处',
      topicId: isBorrow ? '11' : '10',
      topicName: isBorrow ? '图书借阅' : '学籍与考务',
      versionNo: (index % 3) + 1,
    })
  }
  return docs
}

const ALL_DOCS = makeDocs()

interface HarnessOptions {
  topicsStatus?: number
  departmentsStatus?: number
  topics?: Array<{ id: string; name: string; sortOrder: number }>
  onCreateFavorite?: (init?: RequestInit) => Promise<Response>
}

function requestUrl(input: RequestInfo | URL): URL {
  return new URL(String(input), 'http://localhost')
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function docCalls(fetchMock: ReturnType<typeof vi.fn>): URL[] {
  return fetchMock.mock.calls
    .map((call) => requestUrl(call[0] as RequestInfo | URL))
    .filter((url) => url.pathname === '/api/v1/kb/documents')
}

function lastDocCall(fetchMock: ReturnType<typeof vi.fn>): URL {
  const calls = docCalls(fetchMock)
  const last = calls.at(-1)
  if (!last) throw new Error('尚未发起 /kb/documents 请求')
  return last
}

async function setupFetch(options: HarnessOptions = {}) {
  let topicsStatus = options.topicsStatus ?? 200
  let departmentsStatus = options.departmentsStatus ?? 200
  let topics = options.topics ?? TOPICS

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/favorites' && (init?.method ?? 'GET').toUpperCase() === 'POST') {
      if (options.onCreateFavorite) return options.onCreateFavorite(init)
      return Response.json(
        { id: '9000', targetType: 'document', targetId: '0', title: '测试文档', available: true },
        { status: 201 },
      )
    }
    if (url.pathname === '/api/v1/favorites') {
      return Response.json({ items: [{ id: '818', targetId: '102', targetType: 'document', available: true }] })
    }
    if (url.pathname === '/api/v1/kb/departments') {
      if (departmentsStatus !== 200) {
        return Response.json({ code: 'UNAVAILABLE', message: '部门字典不可用' }, { status: departmentsStatus })
      }
      return Response.json(DEPARTMENTS)
    }
    if (url.pathname === '/api/v1/kb/topics') {
      if (topicsStatus !== 200) {
        return Response.json({ code: 'NOT_IMPLEMENTED', message: '接口尚未实现' }, { status: topicsStatus })
      }
      return Response.json(topics)
    }
    if (url.pathname === '/api/v1/kb/documents') {
      const deptId = url.searchParams.get('deptId')
      const topicId = url.searchParams.get('topicId')
      // 严格模拟后端 422：收到未约定参数即报错，防止前端偷传 q/status。
      const allowed = new Set(['deptId', 'topicId', 'page', 'pageSize'])
      for (const key of url.searchParams.keys()) {
        if (!allowed.has(key)) {
          return Response.json({ code: 'VALIDATION_ERROR', message: `未知参数 ${key}` }, { status: 422 })
        }
      }
      const filtered = ALL_DOCS.filter(
        (doc) => (!deptId || doc.deptId === deptId) && (!topicId || doc.topicId === topicId),
      )
      const page = Number(url.searchParams.get('page') ?? '1')
      const pageSize = Number(url.searchParams.get('pageSize') ?? '20')
      const start = (page - 1) * pageSize
      return Response.json({
        items: filtered.slice(start, start + pageSize),
        page,
        pageSize,
        total: filtered.length,
      })
    }
    throw new Error(`unexpected request: ${url.pathname}${url.search}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return {
    fetchMock,
    setTopicsStatus(status: number) {
      topicsStatus = status
    },
    setDepartmentsStatus(status: number) {
      departmentsStatus = status
    },
    setTopics(next: Array<{ id: string; name: string; sortOrder: number }>) {
      topics = next
    },
  }
}

function userPinia() {
  const pinia = createPinia()
  useAuthStore(pinia).setSession({
    accessToken: 'kb-category-test-token',
    expiresIn: 28800,
    tokenType: 'Bearer',
    user: { id: '5', username: 'student01', nickname: '测试学生', role: 'user' },
  })
  return pinia
}

function makeRouter(): Router {
  const empty = { template: '<div />' }
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/kb', name: 'kb', component: KbView },
      { path: '/kb/:documentId', name: 'kb-document', component: empty },
      { path: '/chat', name: 'chat', component: empty },
    ],
  })
}

async function mountKb(initialRoute = '/kb') {
  const router = makeRouter()
  await router.push(initialRoute)
  await router.isReady()
  const wrapper = mount(KbView, { global: { plugins: [userPinia(), router] } })
  await flushPromises()
  return { wrapper, router }
}

function findButton(wrapper: VueWrapper, label: string, exact = false) {
  const button = wrapper
    .findAll('button')
    .find((item) => (exact ? item.text() === label : item.text().includes(label)))
  if (!button) throw new Error(`未找到按钮：${label}`)
  return button
}

afterEach(() => {
  clearStoredAuth()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

test('挂载后加载真实部门与主题选项及文档卡片，ID 保持字符串精度且卡片不编造详情字段', async () => {
  await setupFetch()
  const { wrapper } = await mountKb()
  try {
    const deptSelect = wrapper.get('select[aria-label="责任部门"]')
    const topicSelect = wrapper.get('select[aria-label="咨询主题"]')
    expect(deptSelect.findAll('option').map((item) => item.text())).toEqual(['全部部门', '教务处', '图书馆'])
    expect(topicSelect.findAll('option').map((item) => item.attributes('value'))).toEqual(['', '10', '11'])

    const cards = wrapper.findAll('.kb-card')
    expect(cards).toHaveLength(8)
    expect(cards[0]?.text()).toContain('当前版本')
    expect(wrapper.text()).not.toContain('0 页')
    expect(wrapper.text()).not.toContain('0 段')
    expect(wrapper.text()).toContain('共 20 份')
  } finally {
    wrapper.unmount()
  }
})

test('AC-U04-01：初始化脚本新增主题后刷新页面重新拉取 API-026 并显示新主题', async () => {
  const harness = await setupFetch()
  const first = await mountKb()
  expect(
    first.wrapper
      .get('select[aria-label="咨询主题"]')
      .findAll('option')
      .map((item) => item.attributes('value')),
  ).toEqual(['', '10', '11'])
  first.wrapper.unmount()

  harness.setTopics([...TOPICS, { id: '12', name: '就业指导', sortOrder: 3 }])
  const refreshed = await mountKb()
  try {
    expect(
      refreshed.wrapper
        .get('select[aria-label="咨询主题"]')
        .findAll('option')
        .map((item) => item.text()),
    ).toEqual(['全部主题', '学籍与考务', '图书借阅', '就业指导'])
    expect(findButton(refreshed.wrapper, '就业指导', true).exists()).toBe(true)
  } finally {
    refreshed.wrapper.unmount()
  }
})

test('AC-U11-01：先部门后主题与先主题后部门产生相同的交集请求参数', async () => {
  // 顺序 1：先部门后主题
  const first = await setupFetch()
  const runA = await mountKb()
  await runA.wrapper.get('select[aria-label="责任部门"]').setValue('1')
  await flushPromises()
  await runA.wrapper.get('select[aria-label="咨询主题"]').setValue('10')
  await flushPromises()
  const urlA = lastDocCall(first.fetchMock)
  const textA = runA.wrapper.text()
  runA.wrapper.unmount()

  // 顺序 2：先点主题胶囊再选部门
  const second = await setupFetch()
  const runB = await mountKb()
  await findButton(runB.wrapper, '学籍与考务', true).trigger('click')
  await flushPromises()
  await runB.wrapper.get('select[aria-label="责任部门"]').setValue('1')
  await flushPromises()
  const urlB = lastDocCall(second.fetchMock)

  try {
    expect(urlA.searchParams.get('deptId')).toBe('1')
    expect(urlA.searchParams.get('topicId')).toBe('10')
    expect(urlB.searchParams.get('deptId')).toBe(urlA.searchParams.get('deptId'))
    expect(urlB.searchParams.get('topicId')).toBe(urlA.searchParams.get('topicId'))
    expect(urlB.searchParams.get('page')).toBe('1')
    // 交叉筛选只命中 deptId=1 且 topicId=10 的交集：1 号、7 号（其余 13 号等取模核对）
    const expectedTitles = ALL_DOCS.filter((doc) => doc.deptId === '1' && doc.topicId === '10').map(
      (doc) => doc.title,
    )
    expect(textA).toContain(expectedTitles[0] ?? '')
    expect(runB.wrapper.text()).toContain(expectedTitles[0] ?? '')
    expect(runB.wrapper.text()).toBe(textA)
  } finally {
    runB.wrapper.unmount()
  }
})

test('下拉框一改即查、标签与请求同步，并在第 2 页改筛选时重置回第 1 页', async () => {
  const { fetchMock } = await setupFetch()
  const { wrapper, router } = await mountKb('/kb?deptId=1&page=2')
  try {
    expect(lastDocCall(fetchMock).searchParams.get('page')).toBe('2')
    // 直接改 select，不点任何“应用”按钮
    await wrapper.get('select[aria-label="责任部门"]').setValue('2')
    await flushPromises()

    const last = lastDocCall(fetchMock)
    expect(last.searchParams.get('deptId')).toBe('2')
    expect(last.searchParams.get('page')).toBe('1')
    expect(router.currentRoute.value.query.deptId).toBe('2')
    expect(router.currentRoute.value.query.page).toBeUndefined()
    expect(wrapper.find('.kb-toolbar__filters').text()).toContain('图书馆')
    expect(wrapper.text()).toContain('测试制度文档 2 号')
  } finally {
    wrapper.unmount()
  }
})

test('主题胶囊支持点击选中、再点取消与全部主题恢复全库', async () => {
  const { fetchMock } = await setupFetch()
  const { wrapper } = await mountKb()
  try {
    const chip = () => findButton(wrapper, '图书借阅', true)
    await chip().trigger('click')
    await flushPromises()
    expect(lastDocCall(fetchMock).searchParams.get('topicId')).toBe('11')
    expect(chip().attributes('aria-pressed')).toBe('true')

    // 再次点击同一主题取消
    await chip().trigger('click')
    await flushPromises()
    expect(lastDocCall(fetchMock).searchParams.get('topicId')).toBeNull()
    expect(chip().attributes('aria-pressed')).toBe('false')

    // 选中部门后再点全部主题与清除筛选
    await wrapper.get('select[aria-label="责任部门"]').setValue('2')
    await flushPromises()
    await chip().trigger('click')
    await flushPromises()
    expect(lastDocCall(fetchMock).searchParams.get('topicId')).toBe('11')
    expect(lastDocCall(fetchMock).searchParams.get('deptId')).toBe('2')

    await findButton(wrapper, '全部主题', true).trigger('click')
    await flushPromises()
    expect(lastDocCall(fetchMock).searchParams.get('topicId')).toBeNull()

    await findButton(wrapper, '清除筛选').trigger('click')
    await flushPromises()
    const last = lastDocCall(fetchMock)
    expect(last.searchParams.get('deptId')).toBeNull()
    expect(last.searchParams.get('topicId')).toBeNull()
  } finally {
    wrapper.unmount()
  }
})

test('AC-U11-04：翻页保留筛选条件，且从详情页返回后筛选与页码不丢', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/kb/documents') {
      const page = Number(url.searchParams.get('page') ?? '1')
      const items = ALL_DOCS.slice(0, 8).map((doc, idx) => ({ ...doc, id: String(page * 100 + idx) }))
      return Response.json({ items, page, pageSize: 8, total: 20 })
    }
    throw new Error(`unexpected request: ${url.pathname}`)
  })
  vi.stubGlobal('fetch', fetchMock)

  const { wrapper, router } = await mountKb('/kb?deptId=1&topicId=10')
  try {
    await findButton(wrapper, '下一页').trigger('click')
    await flushPromises()
    const pageTwoCall = lastDocCall(fetchMock)
    expect(pageTwoCall.searchParams.get('page')).toBe('2')
    expect(pageTwoCall.searchParams.get('deptId')).toBe('1')
    expect(pageTwoCall.searchParams.get('topicId')).toBe('10')
    expect(wrapper.text()).toContain('第 2 / 3 页')

    await router.push('/kb/101')
    await flushPromises()
    router.back()
    await flushPromises()
    expect(router.currentRoute.value.query.deptId).toBe('1')
    expect(router.currentRoute.value.query.topicId).toBe('10')
    expect(router.currentRoute.value.query.page).toBe('2')
    expect(lastDocCall(fetchMock).searchParams.get('page')).toBe('2')
    expect(lastDocCall(fetchMock).searchParams.get('deptId')).toBe('1')
  } finally {
    wrapper.unmount()
  }
})

test('AC-U11-02：交叉筛选无结果显示空状态，点击重置恢复全库列表', async () => {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = requestUrl(input)
    if (url.pathname === '/api/v1/kb/departments') return Response.json(DEPARTMENTS)
    if (url.pathname === '/api/v1/kb/topics') return Response.json(TOPICS)
    if (url.pathname === '/api/v1/kb/documents') {
      if (url.searchParams.has('deptId') || url.searchParams.has('topicId')) {
        return Response.json({ items: [], page: 1, pageSize: 8, total: 0 })
      }
      return Response.json({ items: ALL_DOCS.slice(0, 8), page: 1, pageSize: 8, total: 20 })
    }
    throw new Error(`unexpected request: ${url.pathname}`)
  }))

  const { wrapper, router } = await mountKb('/kb?deptId=1&topicId=11')
  try {
    expect(wrapper.text()).toContain('没有找到匹配的文档')
    expect(wrapper.find('.kb-toolbar__filters').text()).toContain('教务处')
    expect(wrapper.find('.kb-toolbar__filters').text()).toContain('图书借阅')

    await findButton(wrapper, '重置筛选条件').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.deptId).toBeUndefined()
    expect(router.currentRoute.value.query.topicId).toBeUndefined()
    expect(wrapper.text()).toContain('共 20 份')
    expect(wrapper.findAll('.kb-card')).toHaveLength(8)
  } finally {
    wrapper.unmount()
  }
})

test('API-026 主题接口 501 时优雅降级不影响列表，重新加载后自动点亮主题导航', async () => {
  const harness = await setupFetch({ topicsStatus: 501 })
  const { wrapper } = await mountKb()
  try {
    expect(wrapper.text()).toContain('主题分类暂不可用')
    expect(wrapper.text()).not.toContain('API-026')
    expect(wrapper.get('select[aria-label="责任部门"]').findAll('option')).toHaveLength(3)
    expect(wrapper.findAll('.kb-card').length).toBeGreaterThan(0)
    expect(wrapper.text()).not.toContain('后端接口尚未实现 · TODO')

    // 模拟 PR #16 合入：接口恢复 200，点击重新加载无需刷新页面即可出现主题胶囊
    harness.setTopicsStatus(200)
    await findButton(wrapper, '重新加载').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('主题分类暂不可用')
    expect(findButton(wrapper, '图书借阅', true).exists()).toBe(true)
  } finally {
    wrapper.unmount()
  }
})

test('API-025 部门接口 503 不静默吞错，显示可重试提示且不伪造部门选项', async () => {
  const harness = await setupFetch({ departmentsStatus: 503 })
  const { wrapper } = await mountKb()
  try {
    expect(wrapper.get('[role="alert"]').text()).toContain('部门选项加载失败')
    expect(wrapper.get('select[aria-label="责任部门"]').findAll('option')).toHaveLength(1)
    expect(wrapper.findAll('.kb-card').length).toBeGreaterThan(0)

    harness.setDepartmentsStatus(200)
    await findButton(wrapper, '重试').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    expect(wrapper.get('select[aria-label="责任部门"]').findAll('option')).toHaveLength(3)
  } finally {
    wrapper.unmount()
  }
})

test('脏 URL query 参数被清洗，不向后端发送非法 deptId/topicId/page', async () => {
  const { fetchMock } = await setupFetch()
  const { wrapper } = await mountKb('/kb?deptId=abc&topicId=-5&page=0')
  try {
    const last = lastDocCall(fetchMock)
    expect(last.searchParams.get('deptId')).toBeNull()
    expect(last.searchParams.get('topicId')).toBeNull()
    expect(last.searchParams.get('page')).toBe('1')
    expect(wrapper.find('.todo-panel').exists()).toBe(false)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('方案 A：提问引导跳转 /chat?q=...，全程绝不请求 /kb/search（API-031）', async () => {
  const { fetchMock } = await setupFetch()
  const { wrapper, router } = await mountKb()
  try {
    await wrapper.get('#kb-ask-input').setValue('缓考怎么申请？')
    await wrapper.get('form').trigger('submit')
    await flushPromises()

    expect(router.currentRoute.value.path).toBe('/chat')
    expect(router.currentRoute.value.query.q).toBe('缓考怎么申请？')
    const calledPaths = fetchMock.mock.calls.map((call) => requestUrl(call[0] as RequestInfo | URL).pathname)
    expect(calledPaths).not.toContain('/api/v1/kb/search')
  } finally {
    wrapper.unmount()
  }
})

test('文档卡片挂载 FavoriteButton：deferred 挂起期防连点、不冒泡跳详情、成功后回显已收藏', async () => {
  const gate = deferred<Response>()
  const postBodies: unknown[] = []
  const postKeys: string[] = []
  const { fetchMock } = await setupFetch({
    onCreateFavorite: (init) => {
      postBodies.push(JSON.parse(String(init?.body)))
      const headers = new Headers(init?.headers as HeadersInit)
      postKeys.push(headers.get('Idempotency-Key') ?? '')
      return gate.promise
    },
  })
  const { wrapper, router } = await mountKb()
  try {
    const card = wrapper.findAll('.kb-card')[0]
    const favBtn = card.get('button.favorite-btn')
    expect(favBtn.attributes('aria-pressed')).toBe('false')
    expect(wrapper.findAll('button.favorite-btn')[1]?.attributes('aria-pressed')).toBe('true')

    await favBtn.trigger('click')
    await flushPromises()
    expect(favBtn.text()).toContain('处理中…')
    expect(favBtn.attributes('disabled')).toBeDefined()

    // 挂起期再次触发点击：不发出重复 POST
    await favBtn.trigger('click')
    expect(postBodies.length).toBe(1)
    expect(postBodies[0]).toEqual({ targetType: 'document', targetId: '101' })
    expect(postKeys[0]).not.toBe('')
    expect(router.currentRoute.value.path).toBe('/kb')

    gate.resolve(
      Response.json(
        { id: '778', targetType: 'document', targetId: '101', title: '测试制度文档 1 号', available: true },
        { status: 201 },
      ),
    )
    await flushPromises()

    expect(favBtn.attributes('aria-pressed')).toBe('true')
    expect(favBtn.text()).toContain('已收藏')
    expect(router.currentRoute.value.path).toBe('/kb')
    const requests = fetchMock.mock.calls.map(call => requestUrl(call[0] as RequestInfo | URL))
      .filter(url => url.pathname === '/api/v1/favorites')
    expect(requests).toHaveLength(2)
    expect(requests[0]?.searchParams.getAll('targetId')).toContain('101')
  } finally {
    wrapper.unmount()
  }
})


test('预览模式主题 slug 深链、胶囊点击与部门筛选正常生效且不发起真实 API 请求', async () => {
  vi.stubEnv('VITE_SCAFFOLD_PREVIEW', 'true')
  vi.resetModules()
  sessionStorage.setItem('campusqa.preview.role', 'user')
  const fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  try {
    const { default: PreviewKbView } = await import('@/views/user/KbView.vue')
    const pinia = createPinia()
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/kb', name: 'kb', component: PreviewKbView },
        { path: '/kb/:documentId', name: 'kb-document', component: { template: '<div />' } },
        { path: '/chat', name: 'chat', component: { template: '<div />' } },
      ],
    })
    await router.push('/kb?topicId=academic')
    await router.isReady()
    const wrapper = mount(PreviewKbView, { global: { plugins: [pinia, router] } })
    try {
      await flushPromises()
      const expectedAcademic = PREVIEW_DOCUMENTS.filter(
        (doc) => doc.publishStatus === 'published' && doc.topicId === 'academic',
      )
      expect(wrapper.findAll('.topic-chip.is-active').map((item) => item.text())).toEqual(['教务教学'])
      expect(wrapper.findAll('.kb-card').map((item) => item.text()).length).toBe(expectedAcademic.length)
      expect(wrapper.findAll('.kb-card').every((item) => expectedAcademic.some((doc) => item.text().includes(doc.title)))).toBe(true)
      expect(fetchMock).not.toHaveBeenCalled()

      // 点击胶囊切换为奖助评优（scholarship slug）
      await findButton(wrapper, '奖助评优').trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.query.topicId).toBe('scholarship')
      expect(wrapper.findAll('.topic-chip.is-active').map((item) => item.text())).toEqual(['奖助评优'])
      const expectedScholarship = PREVIEW_DOCUMENTS.filter(
        (doc) => doc.publishStatus === 'published' && doc.topicId === 'scholarship',
      )
      expect(wrapper.findAll('.kb-card').length).toBe(expectedScholarship.length)

      // 切回教务教学并叠加预览部门筛选，主题 slug 不被清掉
      await findButton(wrapper, '教务教学').trigger('click')
      await flushPromises()
      const deptName = expectedAcademic[0].department
      await wrapper.get('select[aria-label="责任部门"]').setValue(deptName)
      await flushPromises()
      const expectedDeptFiltered = expectedAcademic.filter((doc) => doc.department === deptName)
      expect(router.currentRoute.value.query.topicId).toBe('academic')
      expect(wrapper.findAll('.topic-chip.is-active').map((item) => item.text())).toEqual(['教务教学'])
      expect(wrapper.findAll('.kb-card').length).toBe(expectedDeptFiltered.length)
      expect(fetchMock).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  } finally {
    sessionStorage.removeItem('campusqa.preview.role')
    vi.unstubAllEnvs()
  }
})
