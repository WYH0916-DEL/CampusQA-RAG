import { ElMessage, ElMessageBox } from 'element-plus'

import { API_ENDPOINTS } from '@/api/generated/endpoints'
import { formatApiErrorForToast, normalizeApiError } from '@/utils/errors'

export function notifyTodo(apiId: string, action: string): void {
  const endpoint = API_ENDPOINTS.find((item) => item.id === apiId)
  const detail = endpoint ? ` ${endpoint.method} ${endpoint.path}` : ''
  ElMessage({
    type: 'info',
    message: `「${action}」尚待实现（TODO · ${apiId}${detail}）。`,
    grouping: true,
    duration: 3200,
  })
}

export function notifyApiError(error: unknown, action = '操作'): void {
  const info = normalizeApiError(error, action)
  ElMessage({
    type: info.kind === 'todo' ? 'info' : 'error',
    message: formatApiErrorForToast(error, action),
    grouping: true,
  })
}

export function notifyWarning(message: string): void {
  ElMessage({
    type: 'warning',
    message,
    grouping: true,
    duration: 4500,
  })
}

/** 仅在用户确认时返回 true；取消或关闭时返回 false。 */
export async function confirmAction(
  message: string,
  title = '请确认',
  confirmText = '确认',
): Promise<boolean> {
  try {
    await ElMessageBox.confirm(message, title, {
      confirmButtonText: confirmText,
      cancelButtonText: '取消',
      type: 'warning',
      autofocus: false,
    })
    return true
  } catch {
    return false
  }
}
