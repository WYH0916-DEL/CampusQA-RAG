import { beforeEach, expect, test, vi } from 'vitest'
import { collectPages } from '../collectPages'
import { apiGet } from '../http'

vi.mock('../http', () => ({ apiGet: vi.fn() }))
const get = vi.mocked(apiGet)
beforeEach(() => { get.mockReset() })

test('跨页读取保留文档版本筛选及引用顺序', async () => {
  get.mockResolvedValueOnce({ items: [{ id: 'a' }, { id: 'b' }], total: 3 })
  get.mockResolvedValueOnce({ items: [{ id: 'c' }], total: 3 })
  const rows = await collectPages('/chunks?versionNo=4', 2)
  expect(rows.map(row => row.id)).toEqual(['a', 'b', 'c'])
  expect(get).toHaveBeenLastCalledWith('/chunks?versionNo=4&page=2&pageSize=2')
})

test('切换文档后丢弃迟到的片段并停止翻页', async () => {
  let active = true
  get.mockImplementationOnce(async () => {
    active = false
    return { items: [{ id: 'old' }], total: 2 }
  })
  expect(await collectPages('/chunks', 1, () => active)).toEqual([])
  expect(get).toHaveBeenCalledTimes(1)
})
