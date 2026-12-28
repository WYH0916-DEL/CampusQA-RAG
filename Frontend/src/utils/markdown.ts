import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'

const markdown = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
})

/** 将模型输出渲染为经过净化的 HTML；回答中的原始 HTML 一律不作为可信内容。 */
export function renderMarkdown(source: string, ranks: readonly number[] = []): string {
  const html = markdown.render(source)
  if (!ranks.length) return DOMPurify.sanitize(html)

  // Only plain text with a matching source becomes interactive. Leave Markdown links and code intact.
  const body = DOMPurify.sanitize(html, { RETURN_DOM: true })
  const nodes = document.createTreeWalker(body, NodeFilter.SHOW_TEXT)
  const references = new Set(ranks)
  const textNodes: Text[] = []
  while (nodes.nextNode()) {
    const node = nodes.currentNode as Text
    if (!node.parentElement?.closest('a, pre, code') && node.data.includes('[')) textNodes.push(node)
  }
  for (const node of textNodes) {
    let start = 0
    const fragment = document.createDocumentFragment()
    for (const match of node.data.matchAll(/\[(\d+)\]/g)) {
      const rank = Number(match[1])
      if (!references.has(rank)) continue
      const button = document.createElement('button')
      button.type = 'button'
      button.className = 'citation-ref'
      button.dataset.rank = String(rank)
      button.setAttribute('aria-label', `查看引用 ${rank} 的原文`)
      button.textContent = match[0]
      fragment.append(node.data.slice(start, match.index), button)
      start = match.index + match[0].length
    }
    if (start) {
      fragment.append(node.data.slice(start))
      node.replaceWith(fragment)
    }
  }
  return body.innerHTML
}
