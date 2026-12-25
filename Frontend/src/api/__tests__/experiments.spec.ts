import { describe, expect, it } from 'vitest'

import {
  ARM_OPTIONS,
  estimateCallsPreview,
  extractFieldErrors,
  formatNullableCost,
  formatStageMs,
  parseExperimentAccepted,
  parseExperimentDetail,
  parseExperimentList,
  parseRating,
  previewMaxCost,
  previewMaxLlmCalls,
  RUN_STATUS_LABELS,
  UNIT_CALLS,
} from '@/api/experiments'
import {
  buildListBody,
  buildSummaryBody,
  TEST_SNAP,
  TEST_NOW,
} from './experimentTestFixtures'

const SNAP = TEST_SNAP
const NOW = TEST_NOW

describe('experiments.ts 纯解析器与预估函数', () => {
  it('ARM_OPTIONS 仅 B～F 五项且使用基线官方标签', () => {
    expect(ARM_OPTIONS.map((o) => o.id)).toEqual(['B', 'C', 'D', 'E', 'F'])
    const labels = ARM_OPTIONS.map((o) => o.label).join(' ')
    expect(labels).toContain('仅全文检索')
    expect(labels).toContain('仅向量检索')
    expect(labels).toContain('混合检索不重排')
    expect(labels).toContain('混合检索加重排')
    expect(labels).toContain('完整主链方案')
    expect(ARM_OPTIONS.some((o) => o.id === 'A')).toBe(false)
    expect(RUN_STATUS_LABELS).toEqual({
      queued: '排队中',
      running: '运行中',
      succeeded: '全部成功',
      partial_failed: '部分失败',
      failed: '执行失败',
      cancelled: '已取消',
    })
  })

  it('UNIT_CALLS 与预估调用数/费用上限公式精确', () => {
    expect(UNIT_CALLS).toEqual({ B: 1, C: 2, D: 2, E: 3, F: 3 })
    expect(estimateCallsPreview(['D', 'E', 'F'])).toBe(8)
    expect(estimateCallsPreview(['D', 'E'])).toBe(5)
    expect(estimateCallsPreview([])).toBe(0)
    expect(previewMaxLlmCalls(2)).toBe(2)
    expect(
      previewMaxCost({
        groupsCount: 2,
        inputPricePerMillion: 2,
        outputPricePerMillion: 8,
        inputTokenBudgetPerCall: 6000,
        maxTokens: 2048,
      }),
    ).toBe(0.056768)
    expect(
      previewMaxCost({
        groupsCount: 2,
        inputPricePerMillion: null,
        outputPricePerMillion: 8,
        inputTokenBudgetPerCall: 6000,
        maxTokens: 2048,
      }),
    ).toBeNull()
  })

  it('parseExperimentList 严格解析列表元数据并在结构非法时抛错', () => {
    const parsed = parseExperimentList(buildListBody({ items: [buildSummaryBody()] }))
    expect(parsed.items[0]?.runId).toBe('1001')
    expect(parsed.currentSnapshot.snapshotId).toBe(SNAP)
    expect(parsed.runtimeDefaults.pricesConfigured).toBe(false)

    expect(() => parseExperimentList(null)).toThrow()
    expect(() => parseExperimentList({ items: 'not-array' })).toThrow()
    expect(() =>
      parseExperimentList(buildListBody({ items: [buildSummaryBody({ status: 'draft' })] })),
    ).toThrow()
    expect(() =>
      parseExperimentList(buildListBody({ items: [buildSummaryBody({ mode: 'sandbox' })] })),
    ).not.toThrow() // 多余字段被忽略但不会被当成 kind
    expect(() =>
      parseExperimentList(buildListBody({ items: [buildSummaryBody({ kind: undefined })] })),
    ).toThrow()
  })

  it('parseRating 与 parseExperimentAccepted 严格处理可空字段与枚举', () => {
    const rating = parseRating({
      id: '1',
      itemId: '10',
      reviewerId: '3',
      verdict: 'partial',
      reason: '部分要点命中',
      scores: { requiredPointsTotal: 5, requiredPointsHit: 3 },
      revision: 2,
      createdAt: NOW,
      updatedAt: NOW,
    })
    expect(rating.scores?.requiredPointsTotal).toBe(5)
    expect(rating.scores?.citationPairsTotal).toBeNull()
    expect(() => parseRating({ ...rating, verdict: 'bad' })).toThrow()

    const accepted = parseExperimentAccepted({
      runId: '555',
      status: 'queued',
      kind: 'sandbox',
      groups: ['D'],
      targetGroups: ['D'],
      estimatedCalls: 2,
      configVersionNo: 1,
      snapshotId: SNAP,
      parentRunId: '99',
      replayed: false,
      createdAt: NOW,
    })
    expect(accepted.runId).toBe('555')
    expect(accepted.parentRunId).toBe('99')
  })

  it('parseExperimentDetail 解析盲测匿名与 frozenSpec 白名单字段', () => {
    const detailRaw = {
      ...buildSummaryBody({ kind: 'offline', groupMasked: true, blind: true, groups: [] }),
      frozenSpec: {
        schemaVersion: 1,
        blind: true,
        asOf: '2026-12-25',
        snapshotId: SNAP,
        configVersionNo: 7,
        configSnapshot: { topK: 5 },
        configSource: 'db_active',
        clarifyRuleVersion: 'v1',
        promptVersion: 'p1',
        corpus: {
          snapshotId: SNAP,
          indexVersion: 'iv1',
          embeddingModelId: 'm',
          embeddingDimension: 1024,
          embeddingModels: ['m'],
          embeddingSpaceMatched: true,
          documentCount: 1,
          chunkCount: 2,
        },
        models: { provider: 'deepseek', modelId: 'm', modelConfigured: true, maxTokens: 2048, allowFailover: false },
        context: {
          identityMode: 'question_only',
          topicId: null,
          contextTurns: 5,
          fixedTurns: [],
          baseFrame: { audience: null, grade: null, campus: null, matter: null },
        },
        budget: {
          estimatedCalls: 3,
          maxLlmCalls: 2,
          maxBatchCalls: 3,
          inputTokenBudgetPerCall: 6000,
          maxTokensPerCall: 2048,
          inputPricePerMillionTokens: null,
          outputPricePerMillionTokens: null,
          currency: 'CNY',
          priceDate: null,
          pricesConfigured: false,
          maxEstimatedCost: null,
        },
        arms: [],
      },
      rerunInfo: null,
      corpusDrifted: null,
      items: [],
      notice: '实验结果仅用于算法对照与评测复盘，不作办事依据。',
      blindNotice: '盲测封存中',
    }
    const parsed = parseExperimentDetail(detailRaw)
    expect(parsed.groupMasked).toBe(true)
    expect(parsed.frozenSpec.corpus.snapshotId).toBe(SNAP)
    expect(parsed.blindNotice).toBe('盲测封存中')
    expect(() => parseExperimentDetail({ ...detailRaw, notice: 123 })).toThrow()
  })

  it('格式化与字段错误提取零假值兜底', () => {
    expect(formatStageMs('not_applicable', null)).toBe('不适用')
    expect(formatStageMs('skipped', 0)).toBe('已跳过')
    expect(formatStageMs('unknown', null)).toBe('未采集')
    expect(formatNullableCost(null)).toBe('—')
    expect(formatNullableCost(0)).toBe('¥0.000000（CNY）')
    expect(
      extractFieldErrors([{ loc: ['body', 'groups'], msg: '至少两组' }]),
    ).toEqual([{ field: 'groups', message: '至少两组' }])
    expect(extractFieldErrors({ field: 'snapshotId', message: '快照已变' })).toEqual([
      { field: 'snapshotId', message: '快照已变' },
    ])
  })
})
