import { apiPost } from './http'

export type MessageFeedback = 'up' | 'down' | null

/** 提交或撤回消息评价；每次点击由调用方生成新的幂等键。 */
export async function submitMessageFeedback(
  messageId: string,
  type: MessageFeedback,
  idempotencyKey: string,
): Promise<void> {
  await apiPost(
    `/messages/${encodeURIComponent(messageId)}/feedback`,
    { type },
    { headers: { 'Idempotency-Key': idempotencyKey } },
  )
}
