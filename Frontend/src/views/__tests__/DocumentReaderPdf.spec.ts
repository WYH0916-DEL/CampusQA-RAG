import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, test, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

import { clearStoredAuth, setActiveToken } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import DocumentReaderView from '@/views/user/DocumentReaderView.vue'

vi.mock('@/components/PdfPreview.vue', async () => {
  const { defineComponent, h } = await import('vue')
  return {
    __esModule: true,
    __isTeleport: false,
    __isKeepAlive: false,
    __isSuspense: false,
    default: defineComponent({
      name: 'PdfPreview',
      props: { data: { type: Object, required: true }, page: Number, documentKey: String },
      emits: ['update:page', 'loaded'],
      setup(props) {
        return () =>
          h('div', { class: 'pdf-preview-stub', 'data-page': String(props.page) }, [
            h('span', { class: 'pdf-stub-bytes' }, String((props.data as Uint8Array).byteLength)),
          ])
      },
    }),
  }
})

const PDF_BYTES = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x37, 0x0a])

function detailPayload(id = '401', title = '本科生学籍管理办法') {
  return {
    id,
    title,
    summary: '规定学籍注册、休学与复学条件。',
    policy: {
      policyNo: '莞工教〔2026〕12号',
      issuedOn: '2026-09-01',
      validFrom: '2026-09-01',
      validTo: null,
      audiences: ['undergraduate'],
      grades: [2026],
      campuses: [],
      sourceUrl: 'https://example.edu/policy/401',
    },
    versionNo: 2,
    previewAvailable: true,
    chapters: [
      { title: '第一章 总则', page: 1 },
      { title: '第二章 办理流程', page: 4 },
    ],
    deptId: '11',
    deptName: '教务处',
    topicId: '9901',
    topicName: '学籍与考务',
    versionLabel: '第 2 版',
    issuedOn: '2026-09-01',
    validFrom: '2026-09-01',
    validTo: null,
    pages: 5,
    chunkCount: 48,
    updatedAt: '2026-12-20T10:00:00+08:00',
    source: 'https://example.edu/policy/401',
    fileType: 'pdf',
  }
}

async function mountReader(
  initialPath: string,
  options: { previewStatus?: number; detail?: Record<string, unknown> } = {},
) {
  setActiveToken('reader-jwt')
  const previewCalls: Array<{ url: string; headers: Headers }> = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url.includes('/kb/documents/') && url.includes('/preview')) {
      previewCalls.push({ url, headers: new Headers(init?.headers as HeadersInit) })
      if (options.previewStatus === 409) {
        return Response.json(
          { code: 'PREVIEW_UNAVAILABLE', message: '该文档暂无可用的 PDF 预览', requestId: 'r-1' },
          { status: 409 },
        )
      }
      return new Response(PDF_BYTES, {
        status: 200,
        headers: { 'Content-Type': 'application/pdf', 'Content-Length': String(PDF_BYTES.byteLength) },
      })
    }
    if (url.startsWith('/api/v1/favorites')) {
      return Response.json({ items: [], page: 1, pageSize: 100, total: 0 })
    }
    if (url.endsWith('/kb/chunks/7?citationId=9'))
      return Response.json({ content: '引用条款正文', snapshot: true, versionNo: 1 })
    if (url.endsWith('/api/v1/kb/documents/401'))
      return Response.json({ ...detailPayload(), ...options.detail })
    if (url.endsWith('/api/v1/kb/documents/402')) return Response.json(detailPayload('402', '研究生奖助办法'))
    return Response.json({}, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  const pinia = createPinia()
  const auth = useAuthStore(pinia)
  auth.user = { id: '101', username: 'reader_user', nickname: '读者', role: 'user' }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/kb/:documentId', component: DocumentReaderView },
      { path: '/chat', component: { template: '<div />' } },
    ],
  })
  await router.push(initialPath)
  await router.isReady()
  const wrapper = mount(DocumentReaderView, { global: { plugins: [pinia, router] } })
  await flushPromises()
  await flushPromises()
  return { wrapper, router, previewCalls, fetchMock }
}

afterEach(() => {
  clearStoredAuth()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

test('引用链接优先定位片段，保留历史快照警示与 PDF 页码', async () => {
  const scroll = vi.fn()
  const original = HTMLElement.prototype.scrollIntoView
  HTMLElement.prototype.scrollIntoView = scroll
  try {
    const { wrapper } = await mountReader('/kb/401?page=2&chunk=7&citationId=9&session=31')
    try {
      const banner = wrapper.get('.chunk-banner')
      expect(wrapper.get('.paper').element.firstElementChild).toBe(banner.element)
      expect(wrapper.get('.citation-tools a').attributes('href')).toBe('/chat/31')
      expect(wrapper.find('.reader-side').exists()).toBe(false)
      await wrapper.get('.citation-tools button').trigger('click')
      expect(wrapper.find('.reader-side').exists()).toBe(true)
      expect(banner.text()).toContain('引用条款正文')
      expect(banner.text()).toContain('不代表当前有效政策')
      expect(scroll.mock.contexts).toContain(banner.element)
      expect(wrapper.getComponent({ name: 'PdfPreview' }).props('page')).toBe(2)
    } finally {
      wrapper.unmount()
    }
  } finally {
    HTMLElement.prototype.scrollIntoView = original
  }
})

test('真实模式通过 API-029 鉴权获取 PDF，受控页码与目录跳转同步 PDF 预览器', async () => {
  const { wrapper, router, previewCalls, fetchMock } = await mountReader('/kb/401?page=2')
  try {
    expect(previewCalls).toHaveLength(1)
    expect(previewCalls[0]?.url).toBe('/api/v1/kb/documents/401/preview')
    expect(previewCalls[0]?.headers.get('Authorization')).toBe('Bearer reader-jwt')
    expect(previewCalls[0]?.headers.get('Accept')).toBe('application/pdf')
    const stub = wrapper.getComponent({ name: 'PdfPreview' })
    expect(stub.props('documentKey')).toBe('401')
    expect(stub.props('page')).toBe(2)
    expect(Array.from(stub.props('data') as Uint8Array)).toEqual(Array.from(PDF_BYTES))

    stub.vm.$emit('loaded', 5)
    await flushPromises()
    const chapter = wrapper.findAll('.toc-item').find((item) => item.text().includes('第二章 办理流程'))!
    await chapter.trigger('click')
    await flushPromises()
    expect(wrapper.getComponent({ name: 'PdfPreview' }).props('page')).toBe(4)
    expect(router.currentRoute.value.query.page).toBe('4')

    wrapper.getComponent({ name: 'PdfPreview' }).vm.$emit('update:page', 5)
    await flushPromises()
    expect(router.currentRoute.value.query.page).toBe('5')
    expect(wrapper.getComponent({ name: 'PdfPreview' }).props('page')).toBe(5)
    expect(fetchMock.mock.calls.some((call) => String(call[0]).includes('/kb/search'))).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('切换到另一文档重新请求对应 PDF，不把旧文档字节交给新阅读页', async () => {
  const { wrapper, router, previewCalls } = await mountReader('/kb/401')
  try {
    expect(wrapper.getComponent({ name: 'PdfPreview' }).props('documentKey')).toBe('401')
    await router.push('/kb/402')
    await flushPromises()
    await flushPromises()
    expect(previewCalls.map((call) => call.url)).toContain('/api/v1/kb/documents/402/preview')
    expect(wrapper.getComponent({ name: 'PdfPreview' }).props('documentKey')).toBe('402')
    expect(wrapper.text()).toContain('研究生奖助办法')
  } finally {
    wrapper.unmount()
  }
})

test('API-029 预览不可用时保留详情与目录，展示可读错误且不挂载 PDF 组件', async () => {
  const { wrapper } = await mountReader('/kb/401', { previewStatus: 409 })
  try {
    expect(wrapper.text()).toContain('本科生学籍管理办法')
    expect(wrapper.findAll('.toc-item')).toHaveLength(2)
    expect(wrapper.find('.pdf-preview-stub').exists()).toBe(false)
    expect(wrapper.text()).toContain('预览不可用')
    expect(wrapper.text()).toContain('PREVIEW_UNAVAILABLE')
    expect(wrapper.text()).not.toContain('undefined')
  } finally {
    wrapper.unmount()
  }
})

test('带转换 PDF 的 DOCX 详情不误判为不可预览', async () => {
  const { wrapper, previewCalls } = await mountReader('/kb/401', {
    detail: { fileType: 'docx', previewAvailable: true },
  })
  try {
    expect(previewCalls).toHaveLength(1)
    expect(wrapper.find('.pdf-preview-stub').exists()).toBe(true)
    expect(wrapper.find('.preview-fallback').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

test('无转换 PDF 的 DOCX 展示原文兜底说明', async () => {
  const { wrapper, previewCalls } = await mountReader('/kb/401', {
    previewStatus: 409,
    detail: { fileType: 'docx', previewAvailable: false },
  })
  try {
    expect(previewCalls).toHaveLength(1)
    expect(wrapper.find('.preview-fallback').exists()).toBe(true)
    expect(wrapper.text()).toContain('DOCX')
    expect(wrapper.find('.pdf-preview-stub').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})
