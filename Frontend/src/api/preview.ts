import { ApiError, apiUrl, authenticatedSignal, createApiError, getStoredToken } from '@/api/http'

export interface FetchPreviewPdfOptions {
  signal?: AbortSignal
  versionNo?: number
}

/**
 * API-029 文档 PDF 预览：携带登录态请求二进制流，校验 application/pdf，返回独立字节副本供 PDF.js 使用。
 * 遇到 401 时沿用统一 createApiError 会话失效处理；不把后端文件路径暴露给页面。
 */
export async function fetchPreviewPdf(
  documentId: string,
  options: FetchPreviewPdfOptions = {},
): Promise<Uint8Array> {
  const query =
    options.versionNo !== undefined && Number.isInteger(options.versionNo) && options.versionNo > 0
      ? `?versionNo=${options.versionNo}`
      : ''
  const token = getStoredToken()
  const headers = new Headers({ Accept: 'application/pdf' })
  if (token) headers.set('Authorization', `Bearer ${token}`)
  let response: Response
  try {
    response = await fetch(
      apiUrl(`/kb/documents/${encodeURIComponent(documentId)}/preview${query}`),
      {
        method: 'GET',
        headers,
        signal: token ? authenticatedSignal(options.signal) : options.signal,
      },
    )
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接后端服务，请确认服务已启动或稍后重试。')
  }
  if (!response.ok) {
    throw await createApiError(response, token ?? undefined)
  }
  const contentType = (response.headers.get('content-type') ?? '').toLowerCase()
  if (!contentType.startsWith('application/pdf')) {
    throw new ApiError(
      response.status,
      'INVALID_RESPONSE',
      '文档预览响应格式异常，请稍后重试。',
      response.headers.get('X-Request-Id'),
    )
  }
  let buffer: ArrayBuffer
  try {
    buffer = await response.arrayBuffer()
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'NETWORK_ERROR', '预览文件读取中断，请稍后重试。')
  }
  if (buffer.byteLength === 0) {
    throw new ApiError(
      response.status,
      'INVALID_RESPONSE',
      '文档预览内容为空，请稍后重试。',
      response.headers.get('X-Request-Id'),
    )
  }
  // 返回独立 Uint8Array 副本，避免 PDF.js 传输底层 buffer 后污染调用方缓存。
  return new Uint8Array(buffer.slice(0))
}
