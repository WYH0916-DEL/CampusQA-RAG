import { describe, expect, it } from 'vitest'

import {
  EXPERIMENT_BATCH_STATUS_LABELS,
  EXPERIMENT_BATCH_STATUSES,
  EXPERIMENT_GROUP_CODES,
  EXPERIMENT_GROUP_LABELS,
  EXPERIMENT_ITEM_STATUS_LABELS,
  EXPERIMENT_ITEM_STATUSES,
  EXPERIMENT_KIND_LABELS,
  EXPERIMENT_KINDS,
  ONLINE_EXPERIMENT_GROUP_CODES,
  safeExperimentStatusLabel,
  type ExperimentBatchStatus,
} from '../contractEnums'

function sortedKeys(record: Record<string, string>): string[] {
  return Object.keys(record).sort()
}

describe('实验契约枚举与穷尽映射', () => {
  it('常量数组长度符合基线且元素唯一', () => {
    expect(EXPERIMENT_BATCH_STATUSES).toHaveLength(6)
    expect(EXPERIMENT_ITEM_STATUSES).toHaveLength(5)
    expect(EXPERIMENT_GROUP_CODES).toHaveLength(6)
    expect(ONLINE_EXPERIMENT_GROUP_CODES).toHaveLength(5)
    expect(EXPERIMENT_KINDS).toHaveLength(2)

    for (const values of [
      EXPERIMENT_BATCH_STATUSES,
      EXPERIMENT_ITEM_STATUSES,
      EXPERIMENT_GROUP_CODES,
      ONLINE_EXPERIMENT_GROUP_CODES,
      EXPERIMENT_KINDS,
    ]) {
      expect(new Set(values).size).toBe(values.length)
    }
  })

  it('所有 Record 映射键集合与对应枚举数组完全一致', () => {
    expect(sortedKeys(EXPERIMENT_BATCH_STATUS_LABELS)).toEqual([...EXPERIMENT_BATCH_STATUSES].sort())
    expect(sortedKeys(EXPERIMENT_ITEM_STATUS_LABELS)).toEqual([...EXPERIMENT_ITEM_STATUSES].sort())
    expect(sortedKeys(EXPERIMENT_GROUP_LABELS)).toEqual([...EXPERIMENT_GROUP_CODES].sort())
    expect(sortedKeys(EXPERIMENT_KIND_LABELS)).toEqual([...EXPERIMENT_KINDS].sort())
  })

  it('在线组别不含 A，且 A 组明确标注仅离线', () => {
    expect(ONLINE_EXPERIMENT_GROUP_CODES).not.toContain('A')
    for (const code of ['B', 'C', 'D', 'E', 'F']) {
      expect(ONLINE_EXPERIMENT_GROUP_CODES).toContain(code)
    }
    expect(EXPERIMENT_GROUP_LABELS.A).toContain('离线')
    expect(EXPERIMENT_GROUP_LABELS.A).toContain('仅离线')
  })

  it('B～F 标签含义与基线 5.8 六臂定义一致', () => {
    expect(EXPERIMENT_GROUP_LABELS.B).toContain('全文')
    expect(EXPERIMENT_GROUP_LABELS.C).toContain('向量')
    expect(EXPERIMENT_GROUP_LABELS.D).toContain('融合')
    expect(EXPERIMENT_GROUP_LABELS.D).toContain('不重排')
    expect(EXPERIMENT_GROUP_LABELS.E).toContain('重排')
    expect(EXPERIMENT_GROUP_LABELS.E).toContain('融合')
    expect(
      EXPERIMENT_GROUP_LABELS.F.includes('校验') || EXPERIMENT_GROUP_LABELS.F.includes('完整'),
    ).toBe(true)
  })

  it('safeExperimentStatusLabel 已知值非空、未知值安全回退且不返回 undefined', () => {
    for (const status of EXPERIMENT_BATCH_STATUSES) {
      const label: string = safeExperimentStatusLabel(status)
      expect(typeof label).toBe('string')
      expect(label.length).toBeGreaterThan(0)
      expect(label).toBe(EXPERIMENT_BATCH_STATUS_LABELS[status as ExperimentBatchStatus])
    }

    expect(safeExperimentStatusLabel('legacy_unknown_status')).toBe('legacy_unknown_status')
    expect(safeExperimentStatusLabel('')).toBe('未知状态')
    expect(safeExperimentStatusLabel('   ')).toBe('未知状态')
    expect(safeExperimentStatusLabel('draft')).not.toBeUndefined()
    expect(safeExperimentStatusLabel('partial_failed')).not.toBe('partial_failed')
  })
})
