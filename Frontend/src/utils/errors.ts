import { ApiError } from '@/api/http'

export type ApiErrorKind =
  | 'todo'
  | 'auth'
  | 'forbidden'
  | 'not_found'
  | 'conflict'
  | 'validation'
  | 'rate_limit'
  | 'server'
  | 'network'
  | 'unknown'

export interface ErrorFieldIssue {
  field: string
  message: string
}

export interface NormalizedApiError {
  kind: ApiErrorKind
  status: number
  code: string
  title: string
  message: string
  rawMessage: string | null
  requestId: string | null
  retryAfterSeconds: number | null
  retryable: boolean
  preserveInput: boolean
  requiresReauth: boolean
  fieldIssues: ErrorFieldIssue[]
}

interface ErrorTemplate {
  kind: ApiErrorKind
  title: string
  message: string
  retryable?: boolean
  preserveInput?: boolean
  requiresReauth?: boolean
}

const CONFLICT_TEMPLATES: Record<string, ErrorTemplate> = {
  REVISION_CONFLICT: {
    kind: 'conflict',
    title: '数据版本冲突',
    message: '数据已被更新，请刷新后重试；当前输入已保留。',
    preserveInput: true,
  },
  VERSION_CHANGED: {
    kind: 'conflict',
    title: '内容版本已变化',
    message: '请重新加载最新版本后再操作；当前输入已保留。',
    preserveInput: true,
  },
  IN_PROGRESS: {
    kind: 'conflict',
    title: '请求正在处理中',
    message: '相同请求仍在处理中，请稍后查看结果，不要重复提交。',
    preserveInput: true,
  },
  IDEMPOTENCY_CONFLICT: {
    kind: 'conflict',
    title: '请求内容不一致',
    message: '相同幂等键提交了不同内容，请刷新后重新提交。',
    preserveInput: true,
  },
  DUPLICATE_REQUEST: {
    kind: 'conflict',
    title: '请求已受理',
    message: '该请求已受理，请查看已有结果，不要重复提交。',
    preserveInput: true,
  },
  SESSION_BUSY: {
    kind: 'conflict',
    title: '当前会话正在生成',
    message: '当前会话正在生成回答，请等待完成或先取消，不要重复发送。',
    preserveInput: true,
  },
  NOT_READY: {
    kind: 'conflict',
    title: '内容尚未就绪',
    message: '当前资源尚未准备完成，请稍后重试。',
    preserveInput: true,
  },
  NOT_DRAFT: {
    kind: 'conflict',
    title: '当前状态不允许编辑',
    message: '只有草稿状态允许该操作，请刷新查看最新状态。',
    preserveInput: true,
  },
  SOURCE_STALE: {
    kind: 'conflict',
    title: '来源已变化',
    message: '来源版本已失效或发生变化，请刷新后复核。',
    preserveInput: true,
  },
  PREVIEW_UNAVAILABLE: {
    kind: 'conflict',
    title: '预览不可用',
    message: '预览暂不可用，请查看保留的原文快照或稍后重试。',
    preserveInput: true,
  },
  MESSAGE_NOT_READY: {
    kind: 'conflict',
    title: '消息尚未完成',
    message: '该消息尚未成功完成，暂不能执行此操作。',
    preserveInput: true,
  },
  MARK_EXISTS: {
    kind: 'conflict',
    title: '标记已存在',
    message: '该标记已存在，请刷新查看。',
    preserveInput: true,
  },
  ALREADY_HANDLED: {
    kind: 'conflict',
    title: '记录已处理',
    message: '该记录已被处理，请刷新查看最新状态。',
    preserveInput: true,
  },
  INVALID_TRANSITION: {
    kind: 'conflict',
    title: '状态流转不允许',
    message: '当前状态不允许该操作，请刷新后按合法流程处理。',
    preserveInput: true,
  },
  PROCESSING: {
    kind: 'conflict',
    title: '任务处理中',
    message: '上一任务仍在处理中，请等待完成后再操作。',
    preserveInput: true,
  },
  ROUTE_CONFLICT: {
    kind: 'conflict',
    title: '模型路由冲突',
    message: '路由名称或启用优先级存在冲突，请调整后重试。',
    preserveInput: true,
  },
}

const CODE_TEMPLATES: Record<string, ErrorTemplate> = {
  AUTH_EXPIRED: {
    kind: 'auth',
    title: '登录状态已失效',
    message: '登录状态已失效，请重新登录；未发送的草稿会为你保留。',
    preserveInput: true,
    requiresReauth: true,
  },
  INVALID_CREDENTIALS: {
    kind: 'auth',
    title: '登录失败',
    message: '账号或密码有误，请重新输入。',
  },
  FORBIDDEN: {
    kind: 'forbidden',
    title: '没有操作权限',
    message: '当前账号无权执行该操作。',
  },
  NOT_FOUND: {
    kind: 'not_found',
    title: '内容不存在',
    message: '资源不存在，或你无权访问。',
  },
  TRACE_NOT_FOUND: {
    kind: 'not_found',
    title: '记录不存在',
    message: '该追踪记录不存在或已超过保留期。',
  },
  BAD_REQUEST: {
    kind: 'validation',
    title: '请求格式有误',
    message: '请求格式不正确，请刷新后重试；当前输入已保留。',
    preserveInput: true,
  },
  TOO_LARGE: {
    kind: 'validation',
    title: '文件过大',
    message: '文件或请求体超过大小限制，请压缩或更换文件。',
    preserveInput: true,
  },
  UNSUPPORTED_TYPE: {
    kind: 'validation',
    title: '文件类型不支持',
    message: '请上传契约允许的文件类型。',
    preserveInput: true,
  },
  VALIDATION_ERROR: {
    kind: 'validation',
    title: '请求内容有误',
    message: '请检查填写内容后重试。',
    preserveInput: true,
  },
  INVALID_BOUNDARY: {
    kind: 'validation',
    title: '边界位置无效',
    message: '拆分或合并边界不合法，请调整后重试。',
    preserveInput: true,
  },
  NOT_ADJACENT: {
    kind: 'validation',
    title: '知识块不相邻',
    message: '只能合并相邻知识块，请重新选择。',
    preserveInput: true,
  },
  INVALID_ROUTE: {
    kind: 'validation',
    title: '模型路由配置无效',
    message: '路由地址、凭据引用或优先级不合法，请检查后重试。',
    preserveInput: true,
  },
  ENCRYPTED_FILE: {
    kind: 'validation',
    title: '文件已加密',
    message: '无法解析加密文件，请解除加密后重新上传。',
    preserveInput: true,
  },
  OCR_REQUIRED: {
    kind: 'validation',
    title: '需要可复制文本',
    message: '该文件无法提取有效文本，请上传文本版文件。',
    preserveInput: true,
  },
  NO_TEXT: {
    kind: 'validation',
    title: '未提取到文本',
    message: '文件中没有可用的正文内容，请检查后重新上传。',
    preserveInput: true,
  },
  DUPLICATE_FILE: {
    kind: 'validation',
    title: '文件重复',
    message: '该文件已存在，请选择已有文档或上传不同内容。',
    preserveInput: true,
  },
  EMBEDDING_FAILED: {
    kind: 'server',
    title: '向量化失败',
    message: '内容向量化未完成，请稍后重试。',
    retryable: true,
    preserveInput: true,
  },
  RATE_LIMITED: {
    kind: 'rate_limit',
    title: '操作过于频繁',
    message: '请求过于频繁，请稍后重试。',
    preserveInput: true,
  },
  ACCOUNT_LOCKED: {
    kind: 'rate_limit',
    title: '账号暂时锁定',
    message: '账号暂时锁定，请稍后重试。',
    preserveInput: true,
  },
  INTERNAL: {
    kind: 'server',
    title: '服务暂时不可用',
    message: '服务处理出现异常，请稍后重试。',
    retryable: true,
    preserveInput: true,
  },
  UNAVAILABLE: {
    kind: 'server',
    title: '服务暂时不可用',
    message: '服务暂时不可用，请稍后重试。',
    retryable: true,
    preserveInput: true,
  },
  LLM_UNAVAILABLE: {
    kind: 'server',
    title: '模型服务暂不可用',
    message: '模型服务暂时不可用，请稍后重试。',
    retryable: true,
    preserveInput: true,
  },
  INVALID_RESPONSE_JSON: {
    kind: 'server',
    title: '服务响应异常',
    message: '服务响应格式异常，请稍后重试。',
    retryable: true,
    preserveInput: true,
  },
}

const TODO_CODES = new Set(['NOT_IMPLEMENTED', 'TODO'])
const CONFLICT_PREFIX_KINDS = new Set(Object.keys(CONFLICT_TEMPLATES))

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

function fieldFromLocation(loc: unknown): string {
  if (Array.isArray(loc)) {
    const parts = loc
      .map((item) => String(item))
      .filter((item) => item && item !== 'body' && item !== 'query' && item !== 'path')
    return parts.join('.')
  }
  return text(loc)
}

function extractFieldIssues(details: unknown): ErrorFieldIssue[] {
  const candidates = Array.isArray(details) ? details : details === undefined ? [] : [details]
  const issues: ErrorFieldIssue[] = []
  for (const candidate of candidates) {
    const record = asRecord(candidate)
    if (!record) continue
    const message = text(record.message) || text(record.msg)
    const field = fieldFromLocation(record.loc) || text(record.field)
    if (message) issues.push({ field, message })
  }
  return issues
}

function numberFrom(value: unknown): number | null {
  if (typeof value === 'number' && Number.isSafeInteger(value) && value > 0) return value
  return null
}

function defaultTemplateForStatus(status: number): ErrorTemplate {
  if (status === 401) return CODE_TEMPLATES.AUTH_EXPIRED!
  if (status === 403) return CODE_TEMPLATES.FORBIDDEN!
  if (status === 404) return CODE_TEMPLATES.NOT_FOUND!
  if (status === 409) {
    return {
      kind: 'conflict',
      title: '操作冲突',
      message: '当前数据状态与请求冲突，请刷新后重试；当前输入已保留。',
      preserveInput: true,
    }
  }
  if (status === 422) return CODE_TEMPLATES.VALIDATION_ERROR!
  if (status === 429) return CODE_TEMPLATES.RATE_LIMITED!
  if (status >= 500) return CODE_TEMPLATES.UNAVAILABLE!
  return {
    kind: 'unknown',
    title: '操作失败',
    message: '操作未能完成。',
    preserveInput: true,
  }
}

function withRateLimitMessage(
  template: ErrorTemplate,
  retryAfterSeconds: number | null,
): string {
  if (!retryAfterSeconds) return template.message
  if (template.kind === 'rate_limit') {
    return `${template.message}请在 ${retryAfterSeconds} 秒后重试。`
  }
  return template.message
}

export function normalizeApiError(error: unknown, action = '操作'): NormalizedApiError {
  if (!(error instanceof ApiError)) {
    const rawMessage =
      error instanceof Error && error.message.trim() ? error.message.trim() : null
    return {
      kind: 'unknown',
      status: 0,
      code: '',
      title: '操作失败',
      message: `「${action}」失败。`,
      rawMessage,
      requestId: null,
      retryAfterSeconds: null,
      retryable: false,
      preserveInput: true,
      requiresReauth: false,
      fieldIssues: [],
    }
  }

  const status = error.status
  const code = error.code || `HTTP_${status}`
  const detailsRecord = asRecord(error.details)
  const retryAfterSeconds =
    numberFrom(error.retryAfterSeconds) ?? numberFrom(detailsRecord?.retryAfterSeconds)
  const fieldIssues = extractFieldIssues(error.details)

  if (status === 501 || TODO_CODES.has(code)) {
    return {
      kind: 'todo',
      status,
      code,
      title: '功能尚未开放',
      message: `「${action}」的后端接口尚未实现（TODO），请查看接口契约。`,
      rawMessage: error.message,
      requestId: error.requestId,
      retryAfterSeconds: null,
      retryable: false,
      preserveInput: false,
      requiresReauth: false,
      fieldIssues,
    }
  }

  if (status === 0 || code === 'NETWORK_ERROR') {
    return {
      kind: 'network',
      status,
      code,
      title: '网络连接失败',
      message: '无法连接后端服务，请检查网络或稍后重试。',
      rawMessage: error.message,
      requestId: error.requestId,
      retryAfterSeconds: null,
      retryable: true,
      preserveInput: true,
      requiresReauth: false,
      fieldIssues,
    }
  }

  const knownTemplate =
    CODE_TEMPLATES[code] ?? (CONFLICT_PREFIX_KINDS.has(code) ? CONFLICT_TEMPLATES[code] : undefined)
  const template = knownTemplate ?? defaultTemplateForStatus(status)
  const rawMessage = error.message.trim() || null
  const baseMessage = rawMessage && !knownTemplate ? rawMessage : template.message

  return {
    kind: template.kind,
    status,
    code,
    title: template.title,
    message:
      template.kind === 'rate_limit'
        ? withRateLimitMessage(template, retryAfterSeconds)
        : baseMessage,
    rawMessage,
    requestId: error.requestId,
    retryAfterSeconds,
    retryable: Boolean(template.retryable),
    preserveInput: template.preserveInput ?? false,
    requiresReauth: Boolean(template.requiresReauth),
    fieldIssues,
  }
}

export function formatApiErrorForToast(error: unknown, action = '操作'): string {
  const info = normalizeApiError(error, action)
  if (info.kind === 'todo') return info.message
  const firstIssue = info.fieldIssues[0]
  const issueSuffix = firstIssue
    ? `（${firstIssue.field ? `${firstIssue.field}: ` : ''}${firstIssue.message}）`
    : ''
  const requestSuffix = info.requestId ? `（requestId: ${info.requestId}）` : ''
  return `${info.message}${issueSuffix}${requestSuffix}`
}
