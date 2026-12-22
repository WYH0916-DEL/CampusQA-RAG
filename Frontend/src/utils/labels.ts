import type { Outcome, ParseStatus, PublishStatus } from '@/types/domain'

type Tone = 'neutral' | 'ok' | 'warn' | 'danger' | 'info' | 'gold'

export const OUTCOME_LABELS: Record<Outcome, string> = {
  answered: '有据回答',
  partial: '部分回答',
  clarify: '需澄清',
  refused: '边界拒答',
  unsupported: '证据不足',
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
