import { beforeEach, describe, expect, it, vi } from 'vitest'

import { submitMessageCorrection } from '../corrections'
import { apiPost } from '../http'

vi.mock('../http', () => ({ apiPost: vi.fn() }))

describe('submitMessageCorrection', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('按 API-015 发送 kind + content、转义消息 ID 并携带 UUID 幂等键请求头', async () => {
    vi.mocked(apiPost).mockResolvedValueOnce({ id: '76', status: 'pending' })

    await submitMessageCorrection(
      'message/42',
      'correction',
      '适用条件应为在校生',
      '00000000-0000-4000-8000-000000000001',
    )

    expect(apiPost).toHaveBeenCalledExactlyOnceWith(
      '/messages/message%2F42/correction',
      { kind: 'correction', content: '适用条件应为在校生' },
      { headers: { 'Idempotency-Key': '00000000-0000-4000-8000-000000000001' } },
    )
  })

  it('supplement 类型原样提交且不混入 type 字段', async () => {
    vi.mocked(apiPost).mockResolvedValueOnce({ id: '77', status: 'pending' })

    await submitMessageCorrection('42', 'supplement', '补充当年通知文号', 'key-2')

    expect(apiPost).toHaveBeenCalledExactlyOnceWith(
      '/messages/42/correction',
      { kind: 'supplement', content: '补充当年通知文号' },
      { headers: { 'Idempotency-Key': 'key-2' } },
    )
  })
})
