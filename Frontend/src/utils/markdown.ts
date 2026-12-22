import DOMPurify from 'dompurify'
import MarkdownIt from 'markdown-it'

const markdown = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
})

/** 将模型输出渲染为经过净化的 HTML；回答中的原始 HTML 一律不作为可信内容。 */
export function renderMarkdown(source: string): string {
  // 先把引用角标替换为私有占位符，渲染后再还原，避免 Markdown 转义或误改代码块。
  const withMarks = source.replace(/\[(\d+)\]/g, (_, index: string) => `\uE000${index}\uE001`)
  const html = markdown.render(withMarks).replace(/\uE000(\d+)\uE001/g, '<sup class="citation-ref">[$1]</sup>')
  return DOMPurify.sanitize(html)
}
