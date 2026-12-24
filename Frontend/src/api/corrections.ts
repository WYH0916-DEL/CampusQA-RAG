import { apiPost } from './http'

export type CorrectionKind = 'correction' | 'supplement'

export interface CorrectionCreated {
  id: string
  status: 'pending'
}

/**
 * 提交纠错或补充依据（API-015）。
 * 契约字段为 kind（correction / supplement）+ content（去首尾空白后 1～500 Unicode 码点），
 * 非豁免 POST 必须携带 UUID 格式的 Idempotency-Key 请求头；回执固定为 { id, status: 'pending' }。
 */
export async function submitMessageCorrection(
  messageId: string,
  kind: CorrectionKind,
  content: string,
  idempotencyKey: string,
): Promise<CorrectionCreated> {
  return apiPost<CorrectionCreated>(
    `/messages/${encodeURIComponent(messageId)}/correction`,
    { kind, content },
    { headers: { 'Idempotency-Key': idempotencyKey } },
  )
}
