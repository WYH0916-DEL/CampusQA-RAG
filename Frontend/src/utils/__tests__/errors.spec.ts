import { expect, test } from 'vitest'

import { ApiError } from '@/api/http'
import { formatApiErrorForToast, normalizeApiError } from '@/utils/errors'

test('422 校验错误提取字段详情并保留用户输入', () => {
  const error = new ApiError(422, 'VALIDATION_ERROR', '请求参数校验失败', 'req-422', [
    { loc: ['body', 'nickname'], msg: '昵称长度需为 2～20 字', type: 'value_error' },
    { loc: ['query', 'page'], msg: '页码必须大于等于 1', type: 'greater_than_equal' },
  ])
  const info = normalizeApiError(error, '保存资料')
  expect(info.kind).toBe('validation')
  expect(info.preserveInput).toBe(true)
  expect(info.retryable).toBe(false)
  expect(info.fieldIssues).toEqual([
    { field: 'nickname', message: '昵称长度需为 2～20 字' },
    { field: 'page', message: '页码必须大于等于 1' },
  ])
  expect(formatApiErrorForToast(error, '保存资料')).toContain('nickname: 昵称长度需为 2～20 字')
  expect(formatApiErrorForToast(error, '保存资料')).toContain('requestId: req-422')
})

test.each([
  ['REVISION_CONFLICT', '数据版本冲突', '刷新'],
  ['VERSION_CHANGED', '内容版本已变化', '重新加载'],
  ['IN_PROGRESS', '请求正在处理中', '不要重复提交'],
  ['IDEMPOTENCY_CONFLICT', '请求内容不一致', '不同内容'],
  ['DUPLICATE_REQUEST', '请求已受理', '不要重复提交'],
  ['SESSION_BUSY', '当前会话正在生成', '等待完成或先取消'],
  ['NOT_READY', '内容尚未就绪', '稍后重试'],
  ['NOT_DRAFT', '当前状态不允许编辑', '草稿'],
  ['SOURCE_STALE', '来源已变化', '复核'],
  ['PREVIEW_UNAVAILABLE', '预览不可用', '原文快照'],
  ['MESSAGE_NOT_READY', '消息尚未完成', '暂不能'],
  ['MARK_EXISTS', '标记已存在', '刷新'],
  ['ALREADY_HANDLED', '记录已处理', '最新状态'],
  ['INVALID_TRANSITION', '状态流转不允许', '合法流程'],
  ['PROCESSING', '任务处理中', '等待完成'],
  ['ROUTE_CONFLICT', '模型路由冲突', '调整'],
])('409 %s 映射为冲突并保留输入且不自动重试', (code, title, hint) => {
  const info = normalizeApiError(new ApiError(409, code, 'backend detail'))
  expect(info.kind).toBe('conflict')
  expect(info.title).toBe(title)
  expect(info.message).toContain(hint)
  expect(info.preserveInput).toBe(true)
  expect(info.retryable).toBe(false)
})

test('401 AUTH_EXPIRED / INVALID_CREDENTIALS 与 403/404 分支', () => {
  const expired = normalizeApiError(new ApiError(401, 'AUTH_EXPIRED', '登录状态无效或已过期'))
  expect(expired.kind).toBe('auth')
  expect(expired.requiresReauth).toBe(true)
  expect(expired.preserveInput).toBe(true)
  expect(expired.message).toContain('草稿会为你保留')

  const credentials = normalizeApiError(new ApiError(401, 'INVALID_CREDENTIALS', '账号或密码有误'))
  expect(credentials.requiresReauth).toBe(false)
  expect(credentials.message).toContain('账号或密码有误')

  const forbidden = normalizeApiError(new ApiError(403, 'FORBIDDEN', '无权限'))
  expect(forbidden.kind).toBe('forbidden')
  expect(forbidden.title).toBe('没有操作权限')

  const notFound = normalizeApiError(new ApiError(404, 'NOT_FOUND', 'not found'))
  expect(notFound.kind).toBe('not_found')
  expect(notFound.message).toContain('不存在')
})

test('429 按 Retry-After 提示等待秒数', () => {
  const rateLimited = normalizeApiError(
    new ApiError(429, 'RATE_LIMITED', 'too many requests', 'req-429', undefined, 30),
  )
  expect(rateLimited.kind).toBe('rate_limit')
  expect(rateLimited.retryAfterSeconds).toBe(30)
  expect(rateLimited.message).toContain('30 秒后重试')
  expect(rateLimited.retryable).toBe(false)

  const locked = normalizeApiError(
    new ApiError(429, 'ACCOUNT_LOCKED', 'locked', 'req-lock', { retryAfterSeconds: 120 }),
  )
  expect(locked.title).toBe('账号暂时锁定')
  expect(locked.retryAfterSeconds).toBe(120)
  expect(locked.message).toContain('120 秒后重试')
})

test('上传限制、503 与网络错误分支', () => {
  const tooLarge = normalizeApiError(new ApiError(413, 'TOO_LARGE', 'too large'))
  expect(tooLarge.title).toBe('文件过大')
  expect(tooLarge.preserveInput).toBe(true)

  const unsupported = normalizeApiError(new ApiError(415, 'UNSUPPORTED_TYPE', 'unsupported'))
  expect(unsupported.title).toBe('文件类型不支持')

  const unavailable = normalizeApiError(new ApiError(503, 'UNAVAILABLE', 'unavailable', 'req-503'))
  expect(unavailable.kind).toBe('server')
  expect(unavailable.retryable).toBe(true)
  expect(unavailable.requestId).toBe('req-503')

  const network = normalizeApiError(new ApiError(0, 'NETWORK_ERROR', 'Failed to fetch'))
  expect(network.kind).toBe('network')
  expect(network.retryable).toBe(true)
  expect(network.message).toContain('无法连接后端服务')
})

test('501/TODO 保持脚手架提示，普通异常回退到操作名', () => {
  const todo = new ApiError(501, 'NOT_IMPLEMENTED', 'API-019 已登记契约但尚未实现（TODO）。')
  const info = normalizeApiError(todo, '读取个人资料')
  expect(info.kind).toBe('todo')
  expect(info.message).toBe('「读取个人资料」的后端接口尚未实现（TODO），请查看接口契约。')
  expect(info.retryable).toBe(false)
  expect(formatApiErrorForToast(todo, '读取个人资料')).not.toContain('requestId')

  const unknown = normalizeApiError(new Error('boom'), '加载数据')
  expect(unknown.kind).toBe('unknown')
  expect(unknown.message).toBe('「加载数据」失败，请稍后重试。')
  expect(unknown.rawMessage).toBe('boom')
  expect(unknown.retryable).toBe(false)
  expect(normalizeApiError(null, '加载数据').message).toBe('「加载数据」失败，请稍后重试。')
})

test('未知错误码按 HTTP 状态归类并保留后端文案', () => {
  const fallback = normalizeApiError(new ApiError(418, 'TEAPOT', '自定义错误'))
  expect(fallback.kind).toBe('unknown')
  expect(fallback.message).toBe('自定义错误')
  expect(fallback.preserveInput).toBe(true)

  const conflict = normalizeApiError(new ApiError(409, 'NEW_CONFLICT', '新冲突'))
  expect(conflict.kind).toBe('conflict')
  expect(conflict.preserveInput).toBe(true)
})
