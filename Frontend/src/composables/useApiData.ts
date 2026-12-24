import { onMounted, reactive, ref, type Ref } from 'vue'

import { ApiError } from '@/api/http'
import { normalizeApiError } from '@/utils/errors'

export interface ApiViewState {
  loading: boolean
  error: string | null
  errorCode: string | null
  notImplemented: boolean
  requestId: string | null
  status: number | null
  rawError?: unknown
}

export interface UseApiDataOptions {
  immediate?: boolean
}

/**
 * 统一加载器，明确区分三种结果：真实数据、可读的错误信息或 501 TODO 状态。
 * 预览数据由调用方通过相同的 loader 签名提供。
 */
export function useApiData<T>(loader: () => Promise<T>, options: UseApiDataOptions = {}) {
  const state = reactive<ApiViewState>({
    loading: false,
    error: null,
    errorCode: null,
    notImplemented: false,
    requestId: null,
    status: null,
    rawError: null,
  })
  const data = ref<T | null>(null) as Ref<T | null>
  let sequence = 0

  async function reload(): Promise<void> {
    const current = ++sequence
    state.loading = true
    state.error = null
    state.errorCode = null
    state.notImplemented = false
    state.requestId = null
    state.status = null
    state.rawError = null
    try {
      const result = await loader()
      if (current !== sequence) return
      data.value = result
    } catch (error) {
      if (current !== sequence) return
      state.rawError = error
      const info = normalizeApiError(error)
      if (error instanceof ApiError) {
        state.status = error.status
        state.errorCode = error.code
        state.requestId = error.requestId
        state.notImplemented = info.kind === 'todo'
        state.error = state.notImplemented ? null : info.message
      } else {
        state.error = info.message
      }
      data.value = null
    } finally {
      if (current === sequence) state.loading = false
    }
  }

  if (options.immediate !== false) {
    onMounted(() => {
      void reload()
    })
  }

  return { state, data, reload }
}
