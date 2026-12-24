import { describe, expect, it, vi } from 'vitest'
import { SseParser } from '../sse'

describe('SseParser', () => {
  it('discards an unterminated done frame at EOF', () => {
    const onEvent = vi.fn()
    const parser = new SseParser(onEvent)

    parser.feed('event: token\ndata: {"delta":"已收到"}\n\n')
    parser.feed('event: done\ndata: {"messageId":"42"}\n')
    parser.end()

    expect(onEvent).toHaveBeenCalledExactlyOnceWith({
      event: 'token',
      data: '{"delta":"已收到"}',
    })
  })

  it('dispatches a complete event when its final CR is followed by EOF', () => {
    const onEvent = vi.fn()
    const parser = new SseParser(onEvent)

    parser.feed('event: done\r\ndata: {"messageId":"42"}\r')
    parser.feed('\n\r')
    parser.end()

    expect(onEvent).toHaveBeenCalledExactlyOnceWith({
      event: 'done',
      data: '{"messageId":"42"}',
    })
  })
})
