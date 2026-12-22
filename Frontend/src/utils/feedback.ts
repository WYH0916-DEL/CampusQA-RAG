import { ElMessage, ElMessageBox } from 'element-plus'

import { ApiError } from '@/api/http'
import { API_ENDPOINTS } from '@/api/generated/endpoints'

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
  if (error instanceof ApiError) {
    if (error.status === 501 || error.code === 'NOT_IMPLEMENTED') {
      ElMessage({
        type: 'info',
        message: `「${action}」的后端接口尚未实现（TODO），请查看接口契约。`,
        grouping: true,
      })
      return
    }
    ElMessage({
      type: 'error',
      message: error.requestId ? `${error.message}（requestId: ${error.requestId}）` : error.message,
      grouping: true,
    })
    return
  }
  ElMessage({
    type: 'error',
    message: error instanceof Error ? error.message : `「${action}」失败，请稍后重试。`,
    grouping: true,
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
