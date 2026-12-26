import { describe, expect, it } from 'vitest'

import { mapTraceSummary } from '@/api/statsTrace'

describe('statsTrace 向量空间与重排原始 logit 扩展字段', () => {
  it('解析新增可选字段且兼容旧响应缺省', () => {
    const mapped = mapTraceSummary({
      messageId: '9001',
      status: 'done',
      path: 'rag',
      retrieval: {
        vectorCount: 3,
        fulltextCount: 4,
        vectorDegraded: true,
        fulltextDegraded: false,
        vectorExpanded: true,
      },
      rerank: {
        rerankEnabled: true,
        skippedByConfig: false,
        rerankModelId: 'BAAI/bge-reranker-v2-m3',
      },
      candidates: [
        {
          chunkId: 11,
          documentId: 2,
          docTitle: '奖学金办法',
          rrfScore: 0.03,
          rerankScore: 0.95,
          rerankLogit: 2.94,
          rerankPassed: true,
          kept: true,
          cited: true,
        },
        {
          chunkId: 12,
          rerankLogit: -11.0,
          rerankPassed: false,
          rerankScore: null,
          kept: false,
        },
      ],
    })
    expect(mapped.retrievalDegraded).toBe(true)
    expect(mapped.vectorExpanded).toBe(true)
    expect(mapped.rerankModelId).toBe('BAAI/bge-reranker-v2-m3')
    expect(mapped.candidates[0].rerankLogit).toBeCloseTo(2.94)
    expect(mapped.candidates[0].rerankPassed).toBe(true)
    expect(mapped.candidates[1].rerankLogit).toBe(-11.0)
    expect(mapped.candidates[1].rerankPassed).toBe(false)

    const legacy = mapTraceSummary({
      messageId: '9002',
      status: 'done',
      retrieval: { vectorDegraded: false, fulltextDegraded: false },
      candidates: [{ chunkId: 1, kept: true }],
    })
    expect(legacy.retrievalDegraded).toBe(false)
    expect(legacy.vectorExpanded).toBe(false)
    expect(legacy.rerankModelId).toBeNull()
    expect(legacy.candidates[0].rerankLogit).toBeNull()
    expect(legacy.candidates[0].rerankPassed).toBeNull()
  })
})
