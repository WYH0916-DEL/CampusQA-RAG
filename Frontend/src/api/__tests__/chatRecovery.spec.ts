import { describe, expect, it, vi } from 'vitest'
import {
  applyTurnPairToLocal,
  cancelAndReconcileTurn,
  defaultSleep,
  isDuplicateRequestError,
  isSettledPair,
  parseTurnPair,
  pollTurnMessages,
  type FetchMessagesFn,
  type TurnTerminalStatus,
} from '../chatRecovery'
import type { ChatMessage } from '@/types/domain'

function histItem(overrides: Record<string, unknown> = {}) {
  return {
    id: '900',
    role: 'assistant',
    content: '服务端已验证正文。[1]',
    status: 'cancelled',
    outcome: null,
    errorCode: null,
    citations: [],
    createdAt: '2026-12-24T10:00:00+08:00',
    ...overrides,
  }
}

const noSleep = async () => {}

describe('chatRecovery 纯函数协议', () => {
  it('parseTurnPair 兼容 Page 与数组并对畸形输入返回空', () => {
    const u = histItem({ id: '1', role: 'user', status: 'done', content: '问' })
    const a = histItem({ id: '2', role: 'assistant', status: 'done', content: '答' })
    expect(parseTurnPair({ items: [u, a], total: 2 }).user?.id).toBe('1')
    expect(parseTurnPair([u, a]).assistant?.id).toBe('2')
    expect(parseTurnPair({ items: [{ bad: true }] }).assistant).toBeNull()
    expect(parseTurnPair(null).user).toBeNull()
    expect(isSettledPair({ user: null, assistant: null })).toBe(false)
    expect(isSettledPair({ user: null, assistant: parseTurnPair([a]).assistant })).toBe(true)
  })

  it('已终态首次拉取立即返回且零 sleep', async () => {
    const fetcher = vi.fn(async () => ({ items: [histItem({ status: 'done' })] }))
    const sleep = vi.fn(noSleep)
    const result = await pollTurnMessages('k', { fetchMessages: fetcher, sleep, maxAttempts: 5 })
    expect(result.settled).toBe(true)
    expect(result.attempts).toBe(1)
    expect(fetcher).toHaveBeenCalledTimes(1)
    expect(sleep).not.toHaveBeenCalled()
  })

  it('streaming 多次后收敛到 cancelled，按次数精确 sleep', async () => {
    const statuses = ['streaming', 'streaming', 'cancelled']
    let idx = 0
    const fetcher: FetchMessagesFn = async () => {
      const s = statuses[Math.min(idx++, statuses.length - 1)]
      return { items: [histItem({ status: s })] }
    }
    const sleeps: number[] = []
    const sleep = async (ms: number) => {
      sleeps.push(ms)
    }
    const result = await pollTurnMessages('k', {
      fetchMessages: fetcher,
      sleep,
      intervalMs: 123,
      maxAttempts: 10,
    })
    expect(result.settled).toBe(true)
    expect(result.attempts).toBe(3)
    expect(sleeps).toEqual([123, 123])
    expect(result.pair.assistant?.status).toBe('cancelled')
  })

  it('一直 streaming 到超预算返回 settled=false 与最后快照', async () => {
    const fetcher = vi.fn(async () => ({ items: [histItem({ status: 'streaming', content: '进行中的片段' })] }))
    const result = await pollTurnMessages('k', { fetchMessages: fetcher, sleep: noSleep, maxAttempts: 4 })
    expect(result.settled).toBe(false)
    expect(result.attempts).toBe(4)
    expect(fetcher).toHaveBeenCalledTimes(4)
    expect(result.pair.assistant?.content).toBe('进行中的片段')
  })

  it('轮询中瞬态网络异常容错重试，不中断恢复；全部失败也不抛出而是 settled=false', async () => {
    let calls = 0
    const flaky: FetchMessagesFn = async () => {
      calls += 1
      if (calls === 1) throw new TypeError('network down')
      return { items: [histItem({ status: 'done', outcome: 'answered' })] }
    }
    const ok = await pollTurnMessages('k', { fetchMessages: flaky, sleep: noSleep, maxAttempts: 3 })
    expect(ok.settled).toBe(true)
    expect(ok.attempts).toBe(2)

    const alwaysFail = vi.fn(async () => {
      throw new Error('still offline')
    })
    const failed = await pollTurnMessages('k', { fetchMessages: alwaysFail, sleep: noSleep, maxAttempts: 3 })
    expect(failed.settled).toBe(false)
    expect(failed.lastError).toBeInstanceOf(Error)
    expect(alwaysFail).toHaveBeenCalledTimes(3)
  })

  it('历史查询自身抛 AbortError 且协调器仍有效时按瞬态异常重试', async () => {
    const controller = new AbortController()
    const fetchMessages = vi.fn()
      .mockRejectedValueOnce(new DOMException('history transport interrupted', 'AbortError'))
      .mockResolvedValueOnce({ items: [histItem({ status: 'done', outcome: 'answered' })] })
    const result = await pollTurnMessages('k', {
      fetchMessages, signal: controller.signal, sleep: noSleep, maxAttempts: 2,
    })
    expect(controller.signal.aborted).toBe(false)
    expect(fetchMessages).toHaveBeenCalledTimes(2)
    expect(result.settled).toBe(true)
    expect(result.pair.assistant?.status).toBe('done')
  })

  it('Abort 信号立即中止轮询与 sleep，不再发起后续请求', async () => {
    const controller = new AbortController()
    let calls = 0
    const fetcher: FetchMessagesFn = async () => {
      calls += 1
      return { items: [histItem({ status: 'streaming' })] }
    }
    const sleep = async (_ms: number, signal?: AbortSignal) => {
      controller.abort()
      if (signal?.aborted) throw new DOMException('Aborted', 'AbortError')
    }
    await expect(
      pollTurnMessages('k', { fetchMessages: fetcher, sleep, signal: controller.signal, maxAttempts: 10 }),
    ).rejects.toMatchObject({ name: 'AbortError' })
    expect(calls).toBe(1)

    const c2 = new AbortController()
    c2.abort()
    await expect(defaultSleep(5000, c2.signal)).rejects.toMatchObject({ name: 'AbortError' })
  })

  it('applyTurnPairToLocal 按服务端快照覆盖残留 citations/errorCode/outcome 与本地临时 ID', () => {
    const localUser: ChatMessage = { id: 'user-local', role: 'user', content: '问', createdAt: '', status: 'done' }
    const localAsst: ChatMessage = {
      id: 'assistant-local',
      role: 'assistant',
      content: '已显示但未落库的最后一句',
      createdAt: '',
      status: 'streaming',
      outcome: 'answered',
      errorCode: 'STREAM_INTERRUPTED',
      citations: [{ rank: 1, citationId: 'c1', documentId: 'd', chunkId: 'c', versionNo: 1, docTitle: '旧', excerpt: 'x' }],
      stages: [
        { key: 'rewrite', state: 'done' },
        { key: 'generate', state: 'active' },
        { key: 'verify', state: 'pending' },
      ],
    }
    applyTurnPairToLocal(
      { user: localUser, assistant: localAsst },
      parseTurnPair({
        items: [
          histItem({ id: '11', role: 'user', status: 'done', content: '问' }),
          histItem({ id: '12', role: 'assistant', status: 'cancelled', content: '已落库的验证片段' }),
        ],
      }),
    )
    expect(localAsst.id).toBe('12')
    expect(localAsst.status).toBe('cancelled')
    expect(localAsst.content).toBe('已落库的验证片段')
    expect(localAsst.citations).toEqual([])
    expect(localAsst.outcome).toBeNull()
    expect(localAsst.errorCode).toBeNull()
    expect(localAsst.stages?.some((s) => s.state === 'active')).toBe(false)
    expect(localUser.id).toBe('11')
  })

  it('applyTurnPairToLocal 对服务端 done 快照保留完整 outcome 与引用', () => {
    const localAsst: ChatMessage = { id: 'tmp', role: 'assistant', content: '', createdAt: '', status: 'streaming' }
    applyTurnPairToLocal(
      { user: null, assistant: localAsst },
      parseTurnPair({
        items: [
          histItem({
            id: '88',
            status: 'done',
            content: '完整答案[1]',
            outcome: 'answered',
            citations: [{ rank: 1, citationId: '5', documentId: '2', chunkId: '9', versionNo: 3, docTitle: '办法' }],
          }),
        ],
      }),
    )
    expect(localAsst.status).toBe('done')
    expect(localAsst.outcome).toBe('answered')
    expect(localAsst.citations?.[0]?.citationId).toBe('5')
  })

  it('cancelAndReconcileTurn 成功取消后立即查一次权威历史；cancel 失败时仍靠历史收敛', async () => {
    const sendOk = vi.fn(async () => ({ messageId: '700', status: 'cancelled' as TurnTerminalStatus }))
    const fetchOk = vi.fn(async () => ({
      items: [histItem({ id: '700', status: 'cancelled', content: '取消后正文' })],
    }))
    const ok = await cancelAndReconcileTurn({
      sessionId: '1',
      clientRequestId: 'k',
      sendCancel: sendOk,
      fetchMessages: fetchOk,
      sleep: noSleep,
    })
    expect(ok.cancelError).toBeNull()
    expect(sendOk).toHaveBeenCalledTimes(1)
    expect(fetchOk).toHaveBeenCalledTimes(1)
    expect(ok.poll.settled).toBe(true)

    // 取消请求网络失败但历史显示服务端后来 done：绝不盲写 cancelled
    const sendFail = vi.fn(async () => {
      throw new Error('cancel http unreachable')
    })
    const fetchDone = vi.fn(async () => ({
      items: [histItem({ id: '701', status: 'done', content: '已完成答案', outcome: 'answered' })],
    }))
    const fallback = await cancelAndReconcileTurn({
      sessionId: '1',
      clientRequestId: 'k',
      sendCancel: sendFail,
      fetchMessages: fetchDone,
      sleep: noSleep,
    })
    expect(fallback.cancelError).toBeInstanceOf(Error)
    expect(fallback.poll.settled).toBe(true)
    expect(fallback.poll.pair.assistant?.status).toBe('done')
  })

  it('取消请求自身抛 AbortError 但协调器仍有效时继续查询权威终态', async () => {
    const controller = new AbortController()
    const sendCancel = vi.fn(async () => {
      throw new DOMException('cancel transport interrupted', 'AbortError')
    })
    const afterCancelRequest = vi.fn()
    const fetchMessages = vi.fn(async () => ({
      items: [histItem({ id: '701', status: 'done', content: '已完成答案', outcome: 'answered' })],
    }))
    const result = await cancelAndReconcileTurn({
      sessionId: '1', clientRequestId: 'k', sendCancel, fetchMessages,
      signal: controller.signal, afterCancelRequest, sleep: noSleep,
    })
    expect(controller.signal.aborted).toBe(false)
    expect(result.cancelError).toMatchObject({ name: 'AbortError' })
    expect(afterCancelRequest).toHaveBeenCalledOnce()
    expect(afterCancelRequest.mock.invocationCallOrder[0]).toBeGreaterThan(sendCancel.mock.invocationCallOrder[0]!)
    expect(fetchMessages.mock.invocationCallOrder[0]).toBeGreaterThan(afterCancelRequest.mock.invocationCallOrder[0]!)
    expect(result.poll.settled).toBe(true)
    expect(result.poll.pair.assistant?.status).toBe('done')
  })

  it('协调器信号被中止时停止恢复且不发起历史查询', async () => {
    const controller = new AbortController()
    const afterCancelRequest = vi.fn()
    const fetchMessages = vi.fn()
    const sendCancel = vi.fn(async () => {
      controller.abort()
      throw new DOMException('cancelled by owner', 'AbortError')
    })
    await expect(cancelAndReconcileTurn({
      sessionId: '1', clientRequestId: 'k', sendCancel, fetchMessages,
      signal: controller.signal, afterCancelRequest, sleep: noSleep,
    })).rejects.toMatchObject({ name: 'AbortError' })
    expect(afterCancelRequest).not.toHaveBeenCalled()
    expect(fetchMessages).not.toHaveBeenCalled()
  })

  it('isDuplicateRequestError 精确匹配 409 DUPLICATE_REQUEST', () => {
    expect(isDuplicateRequestError({ status: 409, code: 'DUPLICATE_REQUEST' })).toBe(true)
    expect(isDuplicateRequestError({ status: 409, code: 'SESSION_BUSY' })).toBe(false)
    expect(isDuplicateRequestError(new Error('x'))).toBe(false)
    expect(isDuplicateRequestError(null)).toBe(false)
  })
})
