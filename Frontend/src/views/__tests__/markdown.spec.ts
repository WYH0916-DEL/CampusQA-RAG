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
