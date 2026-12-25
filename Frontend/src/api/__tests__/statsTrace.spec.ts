import { describe, expect, it } from 'vitest'

import {
  formatNullableMs,
  formatNullableNumber,
  formatRate,
  mapTraceSummary,
  normalizeOverviewData,
  normalizeSatisfactionData,
  normalizeTrendsData,
} from '@/api/statsTrace'

describe('statsTrace 纯映射与空值格式化', () => {
  it('比率严格按 0～1 契约格式化，null/undefined 显示横线不冒充 0%', () => {
    expect(formatRate(null)).toBe('—')
    expect(formatRate(undefined)).toBe('—')
    expect(formatRate(0.6)).toBe('60.0%')
    expect(formatRate(2 / 3)).toBe('66.7%')
    expect(formatRate(0)).toBe('0.0%')
    expect(formatNullableMs(null)).toBe('—')
    expect(formatNullableMs(80)).toBe('80 ms')
    expect(formatNullableMs(1500)).toBe('1.50 s')
    expect(formatNullableNumber(null)).toBe('—')
    expect(formatNullableNumber(0.12345, 3)).toBe('0.123')
  })

  it('总览、趋势与满意度规范化不将 null 强转为 0', () => {
    const overview = normalizeOverviewData({
      coverage: null,
      avgLatencyMs: null,
      questionCount: 4,
      successCount: 0,
      topicCounts: [{ topicId: 9, topicName: '奖助', count: 4 }],
    })
    expect(overview.coverage).toBeNull()
    expect(overview.avgLatencyMs).toBeNull()
    expect(overview.topicCounts[0]).toEqual({ topicId: '9', topicName: '奖助', count: 4 })

    const trends = normalizeTrendsData(
      { items: [{ start: '2026-12-20', questionCount: 0, successCount: 0, coverage: null }] },
      'week',
    )
    expect(trends.granularity).toBe('week')
    expect(trends.items[0].coverage).toBeNull()
    expect(trends.items[0].start).toBe('2026-12-20')

    const sat = normalizeSatisfactionData({ up: 0, down: 0, unrated: 5, satisfaction: null })
    expect(sat.satisfaction).toBeNull()
    expect(sat.validVotes).toBe(0)
  })

  it('trace 映射输出中文标签且不透传未知敏感键', () => {
    const view = mapTraceSummary({
      messageId: '501',
      path: 'faq_direct',
      completeness: 'partial',
      systemPrompt: 'MAPPER_SECRET_CANARY',
      stages: [
        {
          stage: 'rerank',
          status: 'skipped',
          ms: null,
          degraded: false,
          reason: 'faq_direct_answer',
        },
      ],
      candidates: [
        {
          chunkId: 101,
          vecRank: null,
          rrfRank: null,
          kept: false,
          cited: true,
          dropReason: 'policy_filter',
          citationRanks: [1],
        },
      ],
      rerank: { skippedByConfig: false },
    })
    expect(view.pathLabel).toBe('FAQ 直答')
    expect(view.stages[0].label).toBe('重排筛选')
    expect(view.stages[0].statusLabel).toBe('已跳过')
    expect(view.stages[0].note).toContain('FAQ 直答')
    expect(view.candidates[0].dropReasonLabel).toBe('政策适用条件过滤')
    expect(JSON.stringify(view)).not.toContain('MAPPER_SECRET_CANARY')
  })
})
