import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'

const markdown = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
})

markdown.renderer.rules.text = (tokens, index, _options, env) => {
  const text = markdown.utils.escapeHtml(tokens[index]!.content)
  const ranks = env?.ranks
  if (!(ranks instanceof Set) || !ranks.size || !text.includes('[')) return text
  const linkDepth = tokens.slice(0, index).reduce(
    (depth, token) => depth + (token.tag === 'a' ? token.nesting : 0), 0,
  )
  if (linkDepth > 0) return text
  return text.replace(/\[([1-9]\d*)\]/g, (label, rank: string) =>
    ranks.has(rank)
      ? `<button type="button" class="citation-ref" data-cite-rank="${rank}" aria-label="查看依据 ${rank}">${label}</button>`
      : label,
  )
}

export function renderMarkdown(source: string, citations?: { rank: number }[]): string {
  const ranks = new Set(citations?.map((item) => String(item.rank)))
  return DOMPurify.sanitize(markdown.render(source, { ranks }))
}
