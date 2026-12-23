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

| 角色 / 路由名（priority） | 凭据环境变量引用（apiKeyRef） | 请求模型名 | 上游返回实际模型标识 | 非流式耗时 | 流式总耗时 | 原始首块耗时 `firstRawTokenMs` | 非流式回复 | 流式回复 | 自检结果 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 主模型 `deepseek-primary`（1） | `DEEPSEEK_API_KEY` | `deepseek-chat` | `deepseek-flash` | 284 ms | 314 ms | 见自检 JSON | 正常 | 正常 | 通过 |
| 备用模型 `agnes-backup`（10） | `AGNES_API_KEY` | `agnes-3.0-flash` | `agnes-3·0-flash` | 774 ms | 507 ms | 见自检 JSON | 正常 | 正常 | 通过 |

Token 用量（由上游响应原样记录；缺失时为未知而非 0）：

- `deepseek-primary`：非流式与流式均为 `promptTokens=15, completionTokens=1, totalTokens=16`。
- `agnes-backup`：非流式与流式均为 `promptTokens=4182, completionTokens=2, totalTokens=4184`。**注意**：Agnes 侧存在约 4.1k tokens 的固定模板输入开销（含缓存命中），G5 核算费用与上下文预算时必须计入该底数。

补充实测验证（同一适配器代码）：

1. **多 token 增量流**：对长句探测连续收到 42 个增量文本块并正常收到结束标记，能正确记录首 token 耗时（从发起请求含建连与响应头等待起算）、总耗时、实际模型标识与 token 用量。上游返回的实际模型标识与请求名不完全相同（如 `deepseek-chat` 返回 `deepseek-flash`、agnes 返回带圆点的 `agnes-3·0-flash`），业务 trace 必须记录响应中的实际标识。
2. **真实主备切换与分项尝试记录（对应 AC-A08-06、TC52）**：故意将主路由密钥设为无效值触发 401 失败，路由层在产生任何正文前自动切换至备用路由 `agnes-backup` 并完整返回，不与主模型文本拼接。本次实测 `attempts` 共 **2** 条分项记录：第 1 次 `deepseek-primary` `ok=False / category=auth / status=401 / usage=None`（上游未回用量记未知，不填 0），第 2 次 `agnes-backup` `ok=True / category=ok / status=200`（携带备用自身的 `usage`）。适配器内部每次真实发出的 HTTP 请求（含内部重试）也各记一条 `LlmAttemptRecord`；非流式结果附在 `LlmCompletion.attempts`，流式终态汇总在 `FINISHED` 事件、失败时附在异常 `attempts` 上，供后续 A08 审计与 A12 trace 分别落账。

> **字段口径防混淆（对齐 04、05）**：适配器内部流终态事件名为 `FINISHED`（只代表上游流结束、**未持久化**），上层必须在校验通过并写库后才发送契约 SSE `done` 事件（`04:160`）；`first_raw_token_ms`（CLI 报告为 `first_raw_token_ms`）是上游原始首块耗时（含建连与响应头等待），**不等于** `chat_messages.first_token_ms`——数据库 `first_token_ms` 按 `05:274` 是首个通过校验正文的耗时，须由 U02 层在校验通过时计时落库。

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

1. **仅对确定未受理失败重试（AC-A08-06）**：连接失败、连接超时、连接池超时（请求未到达上游），以及 HTTP `429`（限流拒绝，尊重 `Retry-After` 上限 5 秒）、`503`（网关无可用上游）在 `max_retries` 次数内退避重试；**读超时、`408`、`500/502/504` 均存在上游已受理处理的可能，按"结果未知"处理禁止盲目重发**，`400/401/403/422` 等请求或鉴权错误亦绝不重试。自检探测固定 `max_retries=0`，不掩盖首次连通失败。
2. **流式开流后不自动重发**：SSE 响应头（HTTP 200 且 `Content-Type` 为 `text/event-stream`）返回后进入流解析，此阶段网络中断、超时、非法 JSON/UTF-8、上游流内错误对象或提前 EOF（无终态）统一抛出 `LlmStreamInterruptedError`，携带 `content_emitted` 标记区分是否已向调用方产出增量正文。
3. **主备切换只发生在正文输出前**：`LlmRouter` 一旦已向调用方 yield 任意非空正文增量（`body_emitted=True`），后续任何错误**禁止**切换备用路由或拼接另一模型的文字，直接结束并报错；上游流关闭时主动断开连接并原样传播取消信号（`CancelledError` 不包装为模型错误）。
4. **错误码与对外口径**：模型侧所有上游错误（包括上游返回 401/403）在集成层统一标记错误码 `LLM_UNAVAILABLE`，避免把供应商密钥错误误报成用户登录令牌失效（`AUTH_EXPIRED`）；上游错误正文、异常堆栈、请求头与密钥不进入对外错误消息或普通日志。`messages` 仅接收字符串内容数组，参数非法（如 `temperature` 超出 `0～2`）在发起请求前直接拒绝。
5. **用量记录**：非流式取自响应 `usage`；流式若上游分块内包含 `usage` 则取流式值，未提供记 `None`（未知），绝不以 `0` 顶替；非流式用量与流式用量分开记录不互相顶替。
6. **路由优先级与地址安全（05:430、05:427）**：启用路由 `priority` 必须为正整数且互不重复（主默认 `1`、备默认 `10`），否则构造路由即抛配置错误；`base_url` 禁止包含用户名密码或查询参数/片段（防止凭据嵌入 URL），非本机回环地址（非 `127.0.0.1/localhost/::1`）强制 `https://`。

## 4. 验证命令与结果

- `uv run ruff check app tests`：通过；本次新增与修改的 Python 文件均经 `ruff format` 格式化（自动生成的 `app/api/registry.py` 保持原样未动）。
- 首次交付复跑（提交 `b5185dd`）：`uv run pytest` **71 passed**（原脚手架 18 项契约与 RAG 配置测试原样通过，未伪造 `/api/v1/health` 成功状态；新增 53 项覆盖地址规范化与 URL 禁凭据/https、非流式/流式、SSE 跨块汉字与 CRLF、超时重试边界（500/502/504/408 不重试、429/503 有限重试）、取消透传、正文后不拼接切换、`priority>0` 且不重复、`FINISHED`/`first_raw_token_ms` 口径命名、自检密钥脱敏与用量不顶替、TC52"首句前故障切备用：尝试次数=2、分项记录各次上游消耗"）。
- 说明：G1-A 范围内契约接口 `/api/v1/health`（API-001）仍保持脚手架 TODO 语义，数据库、认证与依赖就绪联合探活由后续基础设施任务统一接入后再替换。

## 5. 复核复验记录（2026-12-23）

- **复核人**：曾谞炫
- **复核结论**：**代码与替身测试复核通过并签署**；任务正式关闭待 G1 阶段门禁及当前提交真实模型自检重放闭环。
- **发现并修复**：非流式 HTTP 200 但响应缺少 `choices` 或 `message.content` 时，`_parse_completion()` 在 `_record_attempt()` 之前抛错，导致真实发出的主路由请求未进入 `attempts`。已在共享适配器记录 `invalid_response / status=200` 失败尝试后重抛，并在 `Backend/user-client/tests/test_llm_adapter.py` 与 `test_llm_spec_alignment.py` 补充断言及主备切换回归用例。
- **最小复现复核（MockTransport 本地替身复现）**：主路由返回 `200 {"unexpected":[]}`、备用成功时，现在记录 `attempts=2`：第 1 条 `primary / invalid_response / status=200`，第 2 条 `backup / ok / status=200`。
- **复跑结果**：
  - `Backend/user-client`：`uv run ruff check app tests` 通过。
  - `Backend/user-client`：LLM 相关测试 `54 passed`（`test_llm_adapter.py`、`test_llm_self_check.py`、`test_llm_spec_alignment.py`）。
  - `Backend/user-client`：纯测试子集 `74 passed`（含仓储、RAG 配置与健康门测试；未伪造 `/api/v1/health`）。
  - `Backend/ctr-client`：`uv run pytest --noconftest tests/test_scaffold.py` `11 passed`，`uv run ruff check app tests` 通过。
- **未重放范围（如实记录）**：5 个依赖 `localhost:55432` PostgreSQL 的 `test_route_resolver.py` 用例因当前环境端口未监听未运行；真实 DeepSeek/Agnes 自检因当前环境未配置 `.env`/密钥未重放，沿用本记录第 1 节 2026-12-22 的脱敏实测结果，不宣称当前已完成实时复验。
- **复核人签署**：曾谞炫　　**日期**：2026-12-23　　**结论**：代码与替身测试复核通过并签署（任务正式关闭待 G1 阶段门禁及当前提交真实模型自检重放闭环）
