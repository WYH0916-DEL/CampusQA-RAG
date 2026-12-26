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
  const headers = new Headers({
    Accept: 'application/pdf',
    'X-CampusQA-Preview-Encoding': 'base64',
  })
  if (token) headers.set('Authorization', `Bearer ${token}`)
  let response: Response
  try {
    response = await fetch(
      apiUrl(`/kb/documents/${encodeURIComponent(documentId)}/preview${query}`),
      {
        method: 'GET',
        headers,
        cache: 'no-store',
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
  if (contentType.includes('application/json')) {
    let payload: unknown
    try {
      payload = await response.json()
    } catch {
      throw new ApiError(
        response.status,
        'INVALID_RESPONSE',
        '文档预览响应格式异常，请稍后重试。',
        response.headers.get('X-Request-Id'),
      )
    }
    const encoded =
      payload && typeof payload === 'object'
        ? (payload as Record<string, unknown>).base64
        : undefined
    if (typeof encoded !== 'string' || encoded.length === 0) {
      throw new ApiError(
        response.status,
        'INVALID_RESPONSE',
        '文档预览响应格式异常，请稍后重试。',
        response.headers.get('X-Request-Id'),
      )
    }
    let decoded: string
    try {
      decoded = atob(encoded)
    } catch {
      throw new ApiError(
        response.status,
        'INVALID_RESPONSE',
        '文档预览响应格式异常，请稍后重试。',
        response.headers.get('X-Request-Id'),
      )
    }
    const bytes = new Uint8Array(decoded.length)
    for (let index = 0; index < decoded.length; index += 1) {
      bytes[index] = decoded.charCodeAt(index)
    }
    const looksPdf =
      bytes.length >= 5 &&
      bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 && bytes[3] === 0x46 && bytes[4] === 0x2d
    if (!looksPdf) {
      throw new ApiError(
        response.status,
        'INVALID_RESPONSE',
        '文档预览响应格式异常，请稍后重试。',
        response.headers.get('X-Request-Id'),
      )
    }
    return bytes
  }
  let buffer: ArrayBuffer
  try {
    buffer = await response.arrayBuffer()
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError(0, 'NETWORK_ERROR', '预览文件读取中断，请稍后重试。')
  }
  const bytes = new Uint8Array(buffer)
  const looksPdf =
    bytes.length >= 5 &&
    bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 && bytes[3] === 0x46 && bytes[4] === 0x2d
  if (!contentType.startsWith('application/pdf') && !looksPdf) {
    throw new ApiError(
      response.status,
      'INVALID_RESPONSE',
      '文档预览响应格式异常，请稍后重试。',
      response.headers.get('X-Request-Id'),
    )
  }
  if (bytes.length === 0) {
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
