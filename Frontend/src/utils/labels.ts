import type { DocKind, Outcome, ParseStatus, PublishStatus } from '@/types/domain'

type Tone = 'neutral' | 'ok' | 'warn' | 'danger' | 'info' | 'gold'

export const DOC_KIND_OPTIONS: Array<{ value: DocKind; label: string }> = [
  { value: 'policy', label: '本校制度' },
  { value: 'guide', label: '办事指南' },
  { value: 'reference', label: '上级/外部参考' },
  { value: 'form', label: '空白表单模板' },
]

export const DOC_KIND_LABELS: Record<DocKind, string> = {
  policy: '本校制度',
  guide: '办事指南',
  reference: '上级/外部参考',
  form: '空白表单模板',
}

export const DOC_KIND_TONES: Record<DocKind, Tone> = {
  policy: 'ok',
  guide: 'info',
  reference: 'warn',
  form: 'neutral',
}

export function parseDocKind(value: unknown): DocKind {
  return value === 'policy' || value === 'guide' || value === 'reference' || value === 'form'
    ? value
    : 'policy'
}

export const OUTCOME_LABELS: Record<Outcome, string> = {
  answered: '有据回答',
  partial: '部分回答',
  clarify: '需澄清',
  refused: '依据不足',
  unsupported: '超出服务范围',
}

export const OUTCOME_TONES: Record<Outcome, Tone> = {
  answered: 'ok',
  partial: 'warn',
  clarify: 'info',
  refused: 'neutral',
  unsupported: 'danger',
}

export const PARSE_LABELS: Record<ParseStatus, string> = {
  pending: '等待解析',
  processing: '解析中',
  ready: '解析就绪',
  failed: '解析失败',
}

export const PARSE_TONES: Record<ParseStatus, Tone> = {
  pending: 'neutral',
  processing: 'info',
  ready: 'ok',
  failed: 'danger',
}

export const PUBLISH_LABELS: Record<PublishStatus, string> = {
  draft: '草稿',
  published: '已发布',
  disabled: '已停用',
  deleted: '已删除',
}

export const PUBLISH_TONES: Record<PublishStatus, Tone> = {
  draft: 'neutral',
  published: 'ok',
  disabled: 'warn',
  deleted: 'danger',
}
