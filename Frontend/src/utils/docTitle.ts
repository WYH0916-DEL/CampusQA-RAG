const DEMO_SUFFIX_RE = /(?:[（(]\s*(联调演示资料|联调资料|预览示例|演示资料|演示数据|测试数据|示例数据)\s*[)）]\s*)+$/

/**
 * 展示给用户的文档标题：剥离后端演示/联调数据常见的说明性后缀。
 */
export function displayDocTitle(title: string | null | undefined): string {
  if (!title) return '未命名文档'
  const cleaned = title.replace(DEMO_SUFFIX_RE, '').trim()
  return cleaned || '未命名文档'
}
