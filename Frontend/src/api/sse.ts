import { apiUrl, authenticatedSignal, createApiError, getStoredToken, ApiError } from './http'

export interface SseMessage {
  data: string
  event: string
  id?: string
}

/**
 * 增量式 SSE 解析器：处理跨多次读取拆分的事件、CRLF/CR/LF、注释、
 * 多行 `data:` 字段，以及由 TextDecoder(stream) 在调用方完成的 UTF-8 解码。
 */
export class SseParser {
  private buffer = ''
  private pendingCR = false
  private eventName = ''
  private dataLines: string[] = []
  private lastEventId = ''
  private readonly onEvent: (message: SseMessage) => void

  constructor(onEvent: (message: SseMessage) => void) {
    this.onEvent = onEvent
  }

  feed(chunk: string): void {
    let normalized = ''
    for (const character of chunk) {
      if (this.pendingCR) {
        this.pendingCR = false
        normalized += '\n'
        if (character === '\n') continue
      }
      if (character === '\r') {
        this.pendingCR = true
      } else {
        normalized += character
      }
    }
    this.buffer += normalized
    this.drainBlocks()
  }

  end(): void {
    if (this.pendingCR) {
      this.pendingCR = false
      this.buffer += '\n'
    }
    this.drainBlocks()
    if (this.buffer.trim()) this.processBlock(this.buffer)
    this.buffer = ''
    this.dispatch()
  }

  private drainBlocks(): void {
    let boundary = this.buffer.indexOf('\n\n')
    while (boundary !== -1) {
      this.processBlock(this.buffer.slice(0, boundary))
      this.buffer = this.buffer.slice(boundary + 2)
      boundary = this.buffer.indexOf('\n\n')
    }
  }

  private processBlock(block: string): void {
    for (const line of block.split('\n')) {
      if (!line || line.startsWith(':')) continue
      const colon = line.indexOf(':')
      const field = colon === -1 ? line : line.slice(0, colon)
      let value = colon === -1 ? '' : line.slice(colon + 1)
      if (value.startsWith(' ')) value = value.slice(1)
      if (field === 'event') this.eventName = value
      else if (field === 'data') this.dataLines.push(value)
      else if (field === 'id' && !value.includes('\u0000')) this.lastEventId = value
    }
    this.dispatch()
  }

  private dispatch(): void {
    if (this.dataLines.length === 0) {
      this.eventName = ''
      return
    }
    const message: SseMessage = {
      event: this.eventName || 'message',
      data: this.dataLines.join('\n'),
    }
    if (this.lastEventId) message.id = this.lastEventId
    this.eventName = ''
    this.dataLines = []
    this.onEvent(message)
  }
}

export interface StreamSseOptions {
  body?: unknown
  headers?: Record<string, string>
  onEvent: (message: SseMessage) => void
  onOpen?: () => void
  path: string
  signal?: AbortSignal
}

/** 携带 Authorization 头发起 POST SSE 请求；EventSource 无法发送 POST 请求或 Bearer 头。 */
export async function streamSse(options: StreamSseOptions): Promise<void> {
  const token = getStoredToken()
  if (!token) throw new ApiError(401, 'AUTH_EXPIRED', '请先登录')

  const headers = new Headers(options.headers)
  headers.set('Accept', 'text/event-stream')
  headers.set('Authorization', `Bearer ${token}`)
  if (options.body !== undefined) headers.set('Content-Type', 'application/json')

  const response = await fetch(apiUrl(options.path), {
    method: 'POST',
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: authenticatedSignal(options.signal),
  })
  if (!response.ok) throw await createApiError(response, token)
  if (!response.body) throw new ApiError(502, 'STREAM_UNAVAILABLE', '服务端未返回可读流')
  options.onOpen?.()

  const parser = new SseParser(options.onEvent)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      parser.feed(decoder.decode(value, { stream: true }))
    }
    parser.feed(decoder.decode())
    parser.end()
  } finally {
    reader.releaseLock()
  }
}

export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError'
}
