# G1-A 模型脱敏连通记录与调用约定

> 任务编号：G1-A（负责人：王祎豪，复核：曾谞炫）  
> 记录日期：2026-12-22  
> 代码位置：`Backend/user-client/app/integrations/`  
> 性质说明：本文件为**脱敏连通样例与调用约定记录**，探测文本为不含真实学生问题与个人隐私的固定短文本；表内耗时为单次实测值，**不代表 P95 性能达标或业务政策问答正确率**。

## 1. 实测结果

运行命令（在 `Backend/user-client/` 下，密钥从本机 `.env` 读取，不入库）：

```bash
uv run python -m app.integrations.self_check --route all --json
```

| 角色 / 路由名 | 凭据环境变量引用（apiKeyRef） | 请求模型名 | 上游返回实际模型标识 | 非流式耗时 | 流式总耗时 | 流式首 token 耗时 | 非流式回复 | 流式回复 | 自检结果 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 主模型 `deepseek-primary` | `DEEPSEEK_API_KEY` | `deepseek-chat` | `deepseek-flash` | 550 ms | 383 ms | 232 ms | 正常 | 正常 | 通过 |
| 备用模型 `agnes-backup` | `AGNES_API_KEY` | `agnes-3.0-flash` | `agnes-3·0-flash` | 560 ms | 604 ms | 603 ms | 正常 | 正常 | 通过 |

Token 用量（由上游响应原样记录；缺失时为未知而非 0）：

- `deepseek-primary`：非流式与流式均为 `promptTokens=15, completionTokens=1, totalTokens=16`。
- `agnes-backup`：非流式与流式均为 `promptTokens=4182, completionTokens=2, totalTokens=4184`。**注意**：Agnes 侧存在约 4.1k tokens 的固定模板输入开销（含缓存命中），G5 核算费用与上下文预算时必须计入该底数。

补充实测验证（同一适配器代码）：

1. **多 token 增量流**：对长句探测连续收到 42 个增量文本块并正常收到结束标记，能正确记录首 token 耗时（从发起请求含建连与响应头等待起算）、总耗时、实际模型标识与 token 用量。上游返回的实际模型标识与请求名不完全相同（如 `deepseek-chat` 返回 `deepseek-flash`、agnes 返回带圆点的 `agnes-3·0-flash`），业务 trace 必须记录响应中的实际标识。
2. **真实主备切换**：故意将主路由密钥设为无效值触发 401 失败，路由层在产生任何正文前自动切换至备用路由 `agnes-backup`，由备用模型完整返回结果（实测约 612 ms），不与主模型文本拼接。

## 2. 环境变量契约

| 环境变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `DEEPSEEK_API_KEY` | 主模型启用时必填 | 空 | 主模型密钥，使用 `SecretStr` 存储，日志与 `repr` 自动脱敏 |
| `DEEPSEEK_BASE_URL` | 否 | `https://api.deepseek.com` | 支持根域名、`.../v1` 或完整 `.../chat/completions` 地址，适配器自动规范路径 |
| `DEEPSEEK_MODEL` | 主模型启用时必填 | 空（模板示例 `deepseek-chat`） | 主模型请求名 |
| `AGNES_API_KEY` | 备用模型启用时必填 | 空 | 备用模型密钥；未配置时备用路由自动不启用，不影响主模型运行 |
| `AGNES_BASE_URL` | 否 | `https://api.agnes-ai.cn/v1` | 备用模型地址 |
| `AGNES_MODEL` | 否 | `agnes-3.0-flash` | 备用模型请求名 |
| `LLM_CONNECT_TIMEOUT_SECONDS` | 否 | `5` | 建连与连接池超时（秒），范围 `(0, 60]` |
| `LLM_READ_TIMEOUT_SECONDS` | 否 | `60` | 非流式/流式读超时（秒），范围 `(0, 300]` |
| `LLM_MAX_RETRIES` | 否 | `1` | 可重试失败的额外重试次数，范围 `0～3` |
| `LLM_RETRY_BACKOFF_SECONDS` | 否 | `0.5` | 退避基数（秒），指数递增 |
| `LLM_MAX_TOKENS` | 否 | `2048` | 默认单次最大输出 token 数（业务调用可被 A07 快照覆盖温度等参数） |
| `LLM_SELF_CHECK_TIMEOUT_SECONDS` | 否 | `20` | 自检单次读超时（秒） |

## 3. 超时、重试与主备切换约定（由单元测试固定）

1. **仅对确定未受理或网关瞬态失败重试**：连接失败、连接超时、连接池超时、HTTP `408`、`429`（尊重 `Retry-After`，上限 5 秒）、`5xx` 在 `max_retries` 次数内指数退避重试；**读超时（结果未知）、`400/401/403/422` 等请求或鉴权错误绝不重试**。自检探测固定 `max_retries=0`，不掩盖首次连通失败。
2. **流式开流后不自动重发**：SSE 响应头（HTTP 200 且 `Content-Type` 为 `text/event-stream`）返回后进入流解析，此阶段网络中断、超时、非法 JSON/UTF-8、上游流内错误对象或提前 EOF（无终态）统一抛出 `LlmStreamInterruptedError`，携带 `content_emitted` 标记区分是否已向调用方产出增量正文。
3. **主备切换只发生在正文输出前**：`LlmRouter` 一旦已向调用方 yield 任意非空正文增量（`body_emitted=True`），后续任何错误**禁止**切换备用路由或拼接另一模型的文字，直接结束并报错；上游流关闭时主动断开连接并原样传播取消信号（`CancelledError` 不包装为模型错误）。
4. **错误码与对外口径**：模型侧所有上游错误（包括上游返回 401/403）在集成层统一标记错误码 `LLM_UNAVAILABLE`，避免把供应商密钥错误误报成用户登录令牌失效（`AUTH_EXPIRED`）；上游错误正文、异常堆栈、请求头与密钥不进入对外错误消息或普通日志。`messages` 仅接收字符串内容数组，参数非法（如 `temperature` 超出 `0～2`）在发起请求前直接拒绝。
5. **用量记录**：非流式取自响应 `usage`；流式若上游分块内包含 `usage` 则取流式值，未提供记 `None`（未知），绝不以 `0` 顶替；非流式用量与流式用量分开记录不互相顶替。

## 4. 验证命令与结果

- `uv run ruff check app tests`：通过；本次新增与修改的 Python 文件均经 `ruff format` 格式化（自动生成的 `app/api/registry.py` 保持原样未动）。
- `uv run pytest`：**50 passed**（原脚手架 18 项契约与 RAG 配置测试原样通过，未伪造 `/api/v1/health` 成功状态；新增 32 项覆盖地址规范化、非流式/流式、SSE 跨块汉字与 CRLF、超时重试边界、取消透传、正文后不拼接切换、自检密钥脱敏与用量不顶替）。
- 说明：G1-A 范围内契约接口 `/api/v1/health`（API-001）仍保持脚手架 TODO 语义，数据库、认证与依赖就绪联合探活由后续基础设施任务统一接入后再替换。
