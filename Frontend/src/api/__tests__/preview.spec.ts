import { afterEach, expect, test, vi } from 'vitest'

import { ApiError, setActiveToken } from '@/api/http'
import { fetchPreviewPdf } from '@/api/preview'

const PDF_BYTES = new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31, 0x2e, 0x37])

afterEach(() => {
  setActiveToken(null)
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

test('携带鉴权请求 PDF、编码文档 ID 与 versionNo，并返回字节内容', async () => {
  setActiveToken('preview-jwt')
  const fetchMock = vi.fn(async () =>
    new Response(PDF_BYTES, {
      status: 200,
      headers: { 'Content-Type': 'application/pdf', 'Content-Length': '8' },
    }),
  )
  vi.stubGlobal('fetch', fetchMock)

  const data = await fetchPreviewPdf('doc/401', { versionNo: 2 })

  expect(data).toEqual(PDF_BYTES)
  expect(fetchMock).toHaveBeenCalledTimes(1)
  const [url, init] = fetchMock.mock.calls[0]!
  expect(url).toBe('/api/v1/kb/documents/doc%2F401/preview?versionNo=2')
  expect(init).toMatchObject({ method: 'GET' })
  const headers = new Headers(init?.headers as HeadersInit)
  expect(headers.get('Accept')).toBe('application/pdf')
  expect(headers.get('Authorization')).toBe('Bearer preview-jwt')
})

test('未登录时不伪造 Authorization，缺省/非法 versionNo 不拼接查询串', async () => {
  setActiveToken(null)
  const fetchMock = vi.fn(async () =>
    new Response(PDF_BYTES, { status: 200, headers: { 'Content-Type': 'application/pdf' } }),
  )
  vi.stubGlobal('fetch', fetchMock)

  await fetchPreviewPdf('401')
  await fetchPreviewPdf('401', { versionNo: 0 })

  for (const call of fetchMock.mock.calls) {
    expect(call[0]).toBe('/api/v1/kb/documents/401/preview')
    const headers = new Headers(call[1]?.headers as HeadersInit)
    expect(headers.get('Authorization')).toBeNull()
  }
})

test('后端业务错误保留 HTTP 状态与稳定错误码', async () => {
  setActiveToken('preview-jwt')
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json(
        { code: 'PREVIEW_UNAVAILABLE', message: '该文档暂无可用的 PDF 预览', requestId: 'r-9' },
        { status: 409 },
      ),
    ),
  )
  await expect(fetchPreviewPdf('401')).rejects.toMatchObject({
    status: 409,
    code: 'PREVIEW_UNAVAILABLE',
    requestId: 'r-9',
  })
})

test('成功响应不是 application/pdf、为空或断网时给出明确错误', async () => {
  setActiveToken('preview-jwt')
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({ pages: [] }, { status: 200 })),
  )
  await expect(fetchPreviewPdf('401')).rejects.toMatchObject({
    status: 200,
    code: 'INVALID_RESPONSE',
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(new Uint8Array(), {
          status: 200,
          headers: { 'Content-Type': 'application/pdf', 'X-Request-Id': 'r-empty' },
        }),
    ),
  )
  await expect(fetchPreviewPdf('401')).rejects.toMatchObject({
    code: 'INVALID_RESPONSE',
    requestId: 'r-empty',
  })

  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw new TypeError('connection reset')
    }),
  )
  await expect(fetchPreviewPdf('401')).rejects.toMatchObject({
    status: 0,
    code: 'NETWORK_ERROR',
  })
})

test('兼容 base64 JSON 预览传输并解码为 PDF 字节', async () => {
  setActiveToken('preview-jwt')
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        contentType: 'application/pdf',
        size: PDF_BYTES.byteLength,
        base64: btoa(String.fromCharCode(...PDF_BYTES)),
      }),
    ),
  )

  await expect(fetchPreviewPdf('401')).resolves.toEqual(PDF_BYTES)
})

test('调用方取消时原样传播 AbortError', async () => {
  setActiveToken('preview-jwt')
  const abort = new DOMException('Aborted', 'AbortError')
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      throw abort
    }),
  )
  const error = await fetchPreviewPdf('401').catch((cause: unknown) => cause)
  expect(error).toBe(abort)
  expect(error).toBeInstanceOf(DOMException)
  expect((error as DOMException).name).toBe('AbortError')
  expect(ApiError).toBeTruthy()
})
