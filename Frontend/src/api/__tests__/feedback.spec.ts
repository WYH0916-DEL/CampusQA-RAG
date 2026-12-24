import { beforeEach, describe, expect, it, vi } from 'vitest'

import { submitMessageFeedback } from '../feedback'
import { apiPost } from '../http'

vi.mock('../http', () => ({ apiPost: vi.fn() }))

describe('submitMessageFeedback', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('按 API-014 发送 type 字段和独立幂等键', async () => {
    await submitMessageFeedback('message/42', 'up', '00000000-0000-4000-8000-000000000001')

    expect(apiPost).toHaveBeenCalledExactlyOnceWith(
      '/messages/message%2F42/feedback',
      { type: 'up' },
      { headers: { 'Idempotency-Key': '00000000-0000-4000-8000-000000000001' } },
    )
  })

  it('撤票显式发送 null，而不是省略 type 或沿用 value 字段', async () => {
    await submitMessageFeedback('42', null, '00000000-0000-4000-8000-000000000002')

    expect(apiPost).toHaveBeenCalledExactlyOnceWith(
      '/messages/42/feedback',
      { type: null },
      { headers: { 'Idempotency-Key': '00000000-0000-4000-8000-000000000002' } },
    )
  })
})
