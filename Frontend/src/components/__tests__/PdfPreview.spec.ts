import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import PdfPreview from '@/components/PdfPreview.vue'

const pdfMocks = vi.hoisted(() => ({ getDocument: vi.fn() }))

vi.mock('pdfjs-dist/legacy/build/pdf.mjs', () => ({
  GlobalWorkerOptions: { workerSrc: '' },
  getDocument: pdfMocks.getDocument,
}))

interface RenderCall {
  page: number
  scale: number
}

function fakeLoadingTask(numPages: number, renderCalls: RenderCall[], renderFailures = 0) {
  let failuresLeft = renderFailures
  const destroy = vi.fn(async () => undefined)
  const getPage = vi.fn(async (page: number) => ({
    getViewport: ({ scale }: { scale: number }) => ({ width: 400 * scale, height: 600 * scale }),
    render: vi.fn(() => {
      renderCalls.push({ page, scale: 1 })
      if (failuresLeft > 0) {
        failuresLeft -= 1
        return { promise: Promise.reject(new Error('render failed')), cancel: vi.fn() }
      }
      return { promise: Promise.resolve(), cancel: vi.fn() }
    }),
  }))
  return {
    task: {
      promise: Promise.resolve({ numPages, getPage, destroy }),
      destroy,
    },
    destroy,
    getPage,
  }
}

beforeEach(() => {
  pdfMocks.getDocument.mockReset()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('PdfPreview PDF.js 原分页预览组件', () => {
  test('加载 PDF、报告总页数并渲染当前页，翻页/输入页码/缩放同步画布', async () => {
    const renders: RenderCall[] = []
    const loading = fakeLoadingTask(3, renders)
    pdfMocks.getDocument.mockReturnValue(loading.task)
    const wrapper = mount(PdfPreview, {
      props: { data: new Uint8Array([1, 2, 3]), page: 1, documentKey: '401' },
    })
    try {
      await flushPromises()
      expect(pdfMocks.getDocument).toHaveBeenCalledTimes(1)
      expect(loading.getPage).toHaveBeenCalledWith(1)
      expect(wrapper.emitted('loaded')).toEqual([[3]])
      expect(wrapper.text()).toContain('/ 3 页')
      expect(wrapper.text()).toContain('第 1 / 3 页')
      const canvas = wrapper.get('canvas').element as HTMLCanvasElement
      expect(canvas.width).toBe(400)
      expect(canvas.height).toBe(600)
      expect(canvas.style.width).toBe('400px')
      expect(wrapper.get('button[aria-label="上一页"]').attributes('disabled')).toBeDefined()

      await wrapper.get('button[aria-label="下一页"]').trigger('click')
      await flushPromises()
      expect(loading.getPage).toHaveBeenLastCalledWith(2)
      expect(wrapper.emitted('update:page')).toEqual([[2]])
      expect(wrapper.text()).toContain('第 2 / 3 页')

      const input = wrapper.get('input[aria-label="跳转到页码"]')
      await input.setValue('99')
      await input.trigger('change')
      await flushPromises()
      expect(loading.getPage).toHaveBeenLastCalledWith(3)
      expect(wrapper.emitted('update:page')?.at(-1)).toEqual([3])
      expect((input.element as HTMLInputElement).value).toBe('3')
      expect(wrapper.get('button[aria-label="下一页"]').attributes('disabled')).toBeDefined()

      await wrapper.get('button[aria-label="放大预览"]').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('125%')
      expect((wrapper.get('canvas').element as HTMLCanvasElement).style.width).toBe('500px')

      await wrapper.get('button[aria-label="缩小预览"]').trigger('click')
      await wrapper.get('button[aria-label="缩小预览"]').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('75%')
      expect((wrapper.get('canvas').element as HTMLCanvasElement).style.width).toBe('300px')
    } finally {
      wrapper.unmount()
    }
    expect(loading.destroy).toHaveBeenCalled()
  })

  test('定位页超出实际页数时不请求末页，切回有效页才渲染', async () => {
    const loading = fakeLoadingTask(5, [])
    pdfMocks.getDocument.mockReturnValue(loading.task)
    const wrapper = mount(PdfPreview, {
      props: { data: new Uint8Array([9]), page: 9, documentKey: '401' },
    })
    try {
      await flushPromises()
      expect(wrapper.emitted('loaded')).toEqual([[5]])
      expect(loading.getPage).not.toHaveBeenCalled()
      expect(wrapper.text()).toContain('无法定位第 9 页')
      await wrapper.setProps({ page: 3 })
      await flushPromises()
      expect(loading.getPage).toHaveBeenCalledWith(3)
      await wrapper.setProps({ page: 0 })
      await flushPromises()
      expect(loading.getPage).toHaveBeenCalledTimes(1)
      expect(wrapper.emitted('update:page')).toBeUndefined()
    } finally {
      wrapper.unmount()
    }
  })

  test('外部页码变化时受控跳页且不重复回传，卸载释放文档资源', async () => {
    const renders: RenderCall[] = []
    const loading = fakeLoadingTask(4, renders)
    pdfMocks.getDocument.mockReturnValue(loading.task)
    const wrapper = mount(PdfPreview, {
      props: { data: new Uint8Array([9]), page: 1, documentKey: '401' },
    })
    await flushPromises()
    await wrapper.setProps({ page: 4 })
    await flushPromises()
    expect(loading.getPage).toHaveBeenLastCalledWith(4)
    expect(wrapper.emitted('update:page')).toBeUndefined()
    expect(wrapper.text()).toContain('第 4 / 4 页')
    wrapper.unmount()
    expect(loading.destroy).toHaveBeenCalled()
  })

  test.each([
    ['InvalidPDFException', 'Invalid PDF structure', '核对文件'],
    ['PasswordException', 'Password required', '需要密码'],
    ['UnknownErrorException', 'a.toHex is not a function', '刷新页面'],
    ['Error', 'Setting up fake worker failed', '联系网站管理员'],
    ['TypeError', 'Failed to fetch dynamically imported module: /assets/pdf.worker.min.mjs', '联系网站管理员'],
  ])('识别 %s (%s) 并隐藏无效重试按钮', async (name, message, hint) => {
    pdfMocks.getDocument.mockImplementation(() => {
      throw Object.assign(new Error(message), { name })
    })
    const wrapper = mount(PdfPreview, { props: { data: new Uint8Array([1]) } })
    try {
      await flushPromises()
      const alert = wrapper.get('[role="alert"]')
      expect(alert.text()).toContain(hint)
      expect(alert.find('button').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  test('PDF 解析失败时展示可重试错误，不渲染伪页面；重试成功后恢复', async () => {
    const failedDestroy = vi.fn(async () => undefined)
    pdfMocks.getDocument.mockReturnValueOnce({
      promise: Promise.reject(new Error('damaged pdf')),
      destroy: failedDestroy,
    })
    const renders: RenderCall[] = []
    const ok = fakeLoadingTask(2, renders)
    pdfMocks.getDocument.mockReturnValueOnce(ok.task)
    const wrapper = mount(PdfPreview, {
      props: { data: new Uint8Array([1, 2]), page: 1, documentKey: 'broken' },
    })
    try {
      await flushPromises()
      const alert = wrapper.get('[role="alert"]')
      expect(alert.text()).toContain('文档 PDF 预览加载失败，请重试')
      expect(wrapper.find('[role="toolbar"]').exists()).toBe(false)

      await alert.get('button').trigger('click')
      await flushPromises()
      expect(pdfMocks.getDocument).toHaveBeenCalledTimes(2)
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
      expect(wrapper.emitted('loaded')).toEqual([[2]])
      expect(wrapper.text()).toContain('第 1 / 2 页')
    } finally {
      wrapper.unmount()
    }
    expect(ok.destroy).toHaveBeenCalled()
  })

  test('页面渲染失败后保留工具栏上下文并提供重试；空字节输入不调用 PDF.js', async () => {
    const renders: RenderCall[] = []
    const loading = fakeLoadingTask(2, renders, 1)
    pdfMocks.getDocument.mockReturnValue(loading.task)
    const wrapper = mount(PdfPreview, {
      props: { data: new Uint8Array([5]), page: 1, documentKey: 'render-fail' },
    })
    try {
      await flushPromises()
      const alert = wrapper.get('[role="alert"]')
      expect(alert.text()).toContain('PDF 页面渲染失败，请重试')
      await alert.get('button').trigger('click')
      await flushPromises()
      expect(wrapper.find('[role="alert"]').exists()).toBe(false)
      expect(renders).toHaveLength(2)
      expect(renders[0]).toEqual({ page: 1, scale: 1 })
    } finally {
      wrapper.unmount()
    }

    pdfMocks.getDocument.mockClear()
    const empty = mount(PdfPreview, {
      props: { data: new Uint8Array(), page: 1, documentKey: 'empty' },
    })
    try {
      await flushPromises()
      expect(pdfMocks.getDocument).not.toHaveBeenCalled()
      expect(empty.get('[role="alert"]').text()).toContain('文档预览内容为空')
    } finally {
      empty.unmount()
    }
  })
})
