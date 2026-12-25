/**
 * 实验评测契约枚举与穷尽文案映射。
 *
 * 口径来源：企业级软件开发基线 B.2 / B.3（批次与明细状态、kind）、5.8 节 B608～B613（A～F 六臂定义）。
 * 所有 Record 映射在编译期强制键不许多也不能少，运行时辅助函数对未知值安全回退。
 */

export type ExperimentBatchStatus =
  | 'queued'
  | 'running'
  | 'succeeded'
  | 'partial_failed'
  | 'failed'
  | 'cancelled'

export type ExperimentItemStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'

export type ExperimentGroupCode = 'A' | 'B' | 'C' | 'D' | 'E' | 'F'

/** 在线 A13 接口只接受 B～F（夹带 A 组返回 422），见基线 5.8 与 B.2。 */
export type OnlineExperimentGroupCode = Exclude<ExperimentGroupCode, 'A'>

export type ExperimentKind = 'sandbox' | 'offline'

export const EXPERIMENT_BATCH_STATUSES = [
  'queued',
  'running',
  'succeeded',
  'partial_failed',
  'failed',
  'cancelled',
] as const satisfies readonly ExperimentBatchStatus[]

export const EXPERIMENT_ITEM_STATUSES = [
  'queued',
  'running',
  'succeeded',
  'failed',
  'cancelled',
] as const satisfies readonly ExperimentItemStatus[]

export const EXPERIMENT_GROUP_CODES = ['A', 'B', 'C', 'D', 'E', 'F'] as const satisfies readonly ExperimentGroupCode[]

export const ONLINE_EXPERIMENT_GROUP_CODES = ['B', 'C', 'D', 'E', 'F'] as const satisfies readonly OnlineExperimentGroupCode[]

export const EXPERIMENT_KINDS = ['sandbox', 'offline'] as const satisfies readonly ExperimentKind[]

/** 批次状态文案（基线 B.3 `experiment_runs.status` 六值）。 */
export const EXPERIMENT_BATCH_STATUS_LABELS: Record<ExperimentBatchStatus, string> = {
  queued: '排队中',
  running: '运行中',
  succeeded: '已成功',
  partial_failed: '部分失败',
  failed: '失败',
  cancelled: '已取消',
}

/** 明细状态文案（基线 B.2 `experiment_items.status` 五值）。 */
export const EXPERIMENT_ITEM_STATUS_LABELS: Record<ExperimentItemStatus, string> = {
  queued: '排队中',
  running: '运行中',
  succeeded: '已成功',
  failed: '失败',
  cancelled: '已取消',
}

/**
 * 组别官方臂标签（基线 5.8 B608～B613）：
 * A=纯模型直答（仅离线）、B=全文检索基线、C=向量检索基线、D=双路融合不重排、
 * E=双路融合加重排、F=完整安全链路（融合重排+句级校验）。
 */
export const EXPERIMENT_GROUP_LABELS: Record<ExperimentGroupCode, string> = {
  A: '纯模型直答（仅离线）',
  B: '全文检索基线',
  C: '向量检索基线',
  D: '双路融合不重排',
  E: '双路融合加重排',
  F: '完整安全链路（融合重排+句级校验）',
}

export const EXPERIMENT_KIND_LABELS: Record<ExperimentKind, string> = {
  sandbox: '沙盒隔离',
  offline: '离线对照',
}

export function isExperimentBatchStatus(raw: string): raw is ExperimentBatchStatus {
  return Object.prototype.hasOwnProperty.call(EXPERIMENT_BATCH_STATUS_LABELS, raw)
}

export function isExperimentKind(raw: string): raw is ExperimentKind {
  return Object.prototype.hasOwnProperty.call(EXPERIMENT_KIND_LABELS, raw)
}

/** 已知批次状态返回穷尽映射文案；未知旧字符串返回原文，空串返回“未知状态”，绝不返回 undefined。 */
export function safeExperimentStatusLabel(raw: string): string {
  if (isExperimentBatchStatus(raw)) {
    return EXPERIMENT_BATCH_STATUS_LABELS[raw]
  }
  return raw.trim() ? raw : '未知状态'
}
