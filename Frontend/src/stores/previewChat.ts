import { ref } from 'vue'

import { cloneSessions } from '@/data/fixtures'
import type { ChatSession } from '@/types/domain'

/**
 * 仅保存在内存中的预览会话。它刻意不替代后端：刷新后即消失，
 * 且只能在开发预览开关打开时访问。
 */
export const previewSessions = ref<ChatSession[]>(cloneSessions())

export function resetPreviewSessions(): void {
  previewSessions.value = cloneSessions()
}
