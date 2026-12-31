import { expect, test } from 'vitest'
import { renderMarkdown } from '@/utils/markdown'

test('只将有依据的正文角标渲染为安全按钮', () => {
  const root = document.createElement('div')
  root.innerHTML = renderMarkdown(
    '**正文[2]** [3] [2x] [0] [02] `[2]` [[2]](/doc)\n\n```\n[2]\n```\n\n' +
    '<button onclick="bad()">x</button> [链接](javascript:bad)',
    [{ rank: 2 }, { rank: 0 }],
  )
  expect(root.querySelectorAll('button')).toHaveLength(1)
  expect(root.querySelector('button')?.getAttribute('type')).toBe('button')
  expect(root.querySelector('button[data-cite-rank="2"]')?.textContent).toBe('[2]')
  expect(root.querySelector('code button, a button, [onclick], [href^="javascript:"]')).toBeNull()
})

test.each(['', '*'])('流式隐藏未闭合的加粗标记（结尾：%j）', (closing) => {
  const root = document.createElement('div')
  root.innerHTML = renderMarkdown(`**已完成**，**输入中${closing}`, undefined, true)

  expect(root.querySelector('p')?.textContent).toBe('已完成，输入中')
  expect(root.querySelector('strong')?.textContent).toBe('已完成')
})

test('流式与历史对已闭合的加粗和句末角标渲染一致', () => {
  const source = '请阅读**选课说明**。[2]'
  const citations = [{ rank: 2 }]
  const html = renderMarkdown(source, citations)
  expect(renderMarkdown(source, citations, true)).toBe(html)

  const root = document.createElement('div')
  root.innerHTML = html
  expect(root.querySelector('strong')?.textContent).toBe('选课说明')
  const citation = root.querySelector('button[data-cite-rank="2"]')
  expect(citation?.textContent).toBe('[2]')
  expect(root.querySelector('p')?.lastElementChild).toBe(citation)
})

test('历史保留未闭合标记，流式保留转义和代码中的星号', () => {
  const unfinished = '继续 **输入中'
  expect(renderMarkdown(unfinished)).toContain(unfinished)
  expect(renderMarkdown(unfinished, undefined, false)).toBe(renderMarkdown(unfinished))

  const literal = '\\*\\*转义 `**行内代码` 两侧有空格 ** 原样\n\n```\n**代码块\n```'
  expect(renderMarkdown(literal, undefined, true)).toBe(renderMarkdown(literal))
})
