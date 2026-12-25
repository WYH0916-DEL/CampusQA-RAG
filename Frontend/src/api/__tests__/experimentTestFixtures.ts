/** FR-A13 前端测试共享 DTO 构造器（仅被 *.spec.ts 引用，自身不匹配 vitest include）。 */

export const TEST_SNAP = `csnap_${'b'.repeat(64)}`
export const TEST_NOW = '2026-12-25T08:00:00Z'

export function buildSummaryBody(overrides: Record<string, unknown> = {}) {
  return {
    runId: '1001',
    question: '学生奖学金申请条件对照',
    kind: 'sandbox',
    status: 'queued',
    groups: ['B', 'C'],
    groupCount: 2,
    blind: false,
    groupMasked: false,
    unlockedAt: null,
    parentRunId: null,
    estimatedCalls: 3,
    revision: 1,
    itemCount: 2,
    succeededItemCount: 0,
    failedItemCount: 0,
    cancelledItemCount: 0,
    progress: 0,
    createdBy: '3',
    createdByName: '王管理员',
    createdAt: TEST_NOW,
    startedAt: null,
    finishedAt: null,
    updatedAt: TEST_NOW,
    note: '在线隔离沙盒批次，结果不作办事依据。',
    ...overrides,
  }
}

export function buildListBody(overrides: Record<string, unknown> = {}) {
  return {
    items: [],
    page: 1,
    pageSize: 100,
    total: 0,
    currentSnapshot: {
      snapshotId: TEST_SNAP,
      asOf: '2026-12-25',
      documentCount: 3,
      chunkCount: 42,
      ready: true,
    },
    runtimeDefaults: {
      modelId: 'deepseek-chat',
      modelConfigured: true,
      maxTokens: 2048,
      inputTokenBudgetPerCall: 6000,
      configVersionNo: 7,
      configSnapshot: { topK: 5 },
      inputPricePerMillionTokens: null,
      outputPricePerMillionTokens: null,
      priceDate: null,
      currency: 'CNY',
      pricesConfigured: false,
    },
    ...overrides,
  }
}

export function buildRatingBody(overrides: Record<string, unknown> = {}) {
  return {
    id: '9001',
    itemId: '501',
    reviewerId: '3',
    verdict: 'correct',
    reason: '要点核对一致',
    scores: null,
    revision: 1,
    createdAt: TEST_NOW,
    updatedAt: TEST_NOW,
    ...overrides,
  }
}

export function buildItemBody(overrides: Record<string, unknown> = {}) {
  return {
    itemId: '501',
    runId: '1001',
    groupCode: 'D',
    armAlias: 'D 组 · 混合检索不重排',
    groupLabel: 'D 组 · 混合检索不重排',
    status: 'succeeded',
    outcome: 'answered',
    visibleAnswer: '这是方案列的真实返回回答内容[1]。',
    citationsSnapshot: {
      chainMode: 'baseline_unverified',
      outcomeBasis: 'model_completion_unverified',
      sentenceVerification: 'not_applied',
      citationSemantics: 'model_labels_unverified',
      evidenceApplicable: true,
      rankKind: 'fusion_rrf',
      candidates: [],
      citations: [],
    },
    stageMetrics: {
      stages: [
        { stage: 'scope', status: 'completed', ms: 1, reason: null },
        { stage: 'rewrite', status: 'completed', ms: 2, reason: null },
        { stage: 'retrieve', status: 'completed', ms: 45, reason: null },
        { stage: 'rerank', status: 'not_applicable', ms: null, reason: 'arm_no_rerank' },
        { stage: 'generate', status: 'completed', ms: 200, reason: null },
        { stage: 'verify', status: 'not_applicable', ms: null, reason: 'sentence_verify_only_in_f_arm' },
      ],
      retrieval: {
        vectorExecuted: true,
        fulltextExecuted: true,
        vectorCount: 5,
        fulltextCount: 5,
        rrfTopCount: 5,
        policyExcludedCount: 0,
        embeddingModelId: 'm',
        embeddingSpaceMatched: true,
      },
      rerank: { executed: false, threshold: null, beforeCount: null, keptCount: null, modelId: null },
      verify: { executed: false, passedCount: null, blockedCount: null, blockedReasons: {} },
      latencyMs: 500,
      firstTokenMs: null,
      firstSentenceMs: null,
      firstRawTokenMs: 50,
      usage: { promptTokens: 100, completionTokens: 20, totalTokens: 120 },
      cost: { currency: 'CNY', amount: null, inputUnitPrice: null, outputUnitPrice: null, priceDate: null },
      modelRequested: 'deepseek-chat',
      modelActual: 'deepseek-chat',
      modelRouteName: null,
      modelAttempts: [],
      frameEffective: { topicId: null, audience: null, grade: null, campus: null, matter: null, asOf: '2026-12-25' },
      clarifyRuleVersion: 'v1',
      corpusDrifted: false,
      corpusDriftSnapshotId: null,
      errorMessage: null,
    },
    errorCode: null,
    finalVerdict: null,
    myRating: null,
    ratings: [],
    ratingCount: 0,
    needsArbitration: false,
    revision: 2,
    startedAt: TEST_NOW,
    finishedAt: TEST_NOW,
    createdAt: TEST_NOW,
    updatedAt: TEST_NOW,
    ...overrides,
  }
}

export function buildFrozenSpecBody(overrides: Record<string, unknown> = {}) {
  return {
    schemaVersion: 1,
    blind: false,
    asOf: '2026-12-25',
    snapshotId: TEST_SNAP,
    configVersionNo: 7,
    configSnapshot: { topK: 5 },
    configSource: 'db_active',
    clarifyRuleVersion: 'v1',
    promptVersion: 'p1',
    corpus: {
      snapshotId: TEST_SNAP,
      indexVersion: 'iv1',
      embeddingModelId: 'BAAI/bge-m3',
      embeddingDimension: 1024,
      embeddingModels: ['BAAI/bge-m3'],
      embeddingSpaceMatched: true,
      documentCount: 3,
      chunkCount: 42,
    },
    models: {
      provider: 'deepseek',
      modelId: 'deepseek-chat',
      modelConfigured: true,
      maxTokens: 2048,
      allowFailover: false,
    },
    context: {
      identityMode: 'question_only',
      topicId: null,
      contextTurns: 5,
      fixedTurns: [],
      baseFrame: { audience: null, grade: null, campus: null, matter: null },
    },
    budget: {
      estimatedCalls: 5,
      maxLlmCalls: 3,
      maxBatchCalls: 5,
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
    ...overrides,
  }
}

export function buildDetailBody(overrides: Record<string, unknown> = {}) {
  return {
    ...buildSummaryBody({ status: 'succeeded', itemCount: 1, succeededItemCount: 1, progress: 100, finishedAt: TEST_NOW }),
    frozenSpec: buildFrozenSpecBody(),
    rerunInfo: null,
    corpusDrifted: null,
    items: [buildItemBody()],
    notice: '实验结果仅用于算法对照与评测复盘，不作办事依据。',
    blindNotice: null,
    ...overrides,
  }
}

export function buildAcceptedBody(overrides: Record<string, unknown> = {}) {
  return {
    runId: '555',
    status: 'queued',
    kind: 'sandbox',
    groups: ['D', 'E', 'F'],
    targetGroups: ['D', 'E', 'F'],
    estimatedCalls: 8,
    configVersionNo: 7,
    snapshotId: TEST_SNAP,
    parentRunId: null,
    replayed: false,
    createdAt: TEST_NOW,
    ...overrides,
  }
}
