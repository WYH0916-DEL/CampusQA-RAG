import { expect, test } from 'vitest'

import { highlightSegments } from '@/utils/highlight'

test('highlightSegments 按码点切片并合并重叠区间，保持原始文本完整', () => {
  const snippet = '😀本科生和转专业申请说明'
  const segments = highlightSegments(snippet, [
    [1, 4],
    [5, 8],
    [99, 120],
  ])
  expect(segments.map((item) => item.text).join('')).toBe(snippet)
  expect(segments.filter((item) => item.highlighted).map((item) => item.text)).toEqual([
    '本科生',
    '转专业',
  ])
})

test('highlightSegments 无区间/非法区间返回纯文本，特殊标签只作为文字', () => {
  const snippet = '<script>alert(1)</script>转专业'
  expect(highlightSegments(snippet, [])).toEqual([{ text: snippet, highlighted: false }])
  const segments = highlightSegments(snippet, [[25, 28], [30, 10], [1.5, 3]])
  expect(segments.map((item) => item.text).join('')).toBe(snippet)
  expect(segments.filter((item) => item.highlighted).map((item) => item.text)).toEqual(['转专业'])
  expect(highlightSegments('', [[0, 1]])).toEqual([])
})
