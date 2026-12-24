# API-029 文档 PDF 预览实施记录

## 范围与状态

- 交付内容：用户端 API-029 `GET /api/v1/kb/documents/{id}/preview` 真实实现、受控文件卷 PDF 流式读取、前端 PDF.js 预览组件与阅读页真实联调。
- 分支：`feat/g3b-kb-pdf-preview`（已合并主干 `#31`（`5420993`，含 `0010_notifications` 与 API-023/024）及 `#33`；未新增数据库迁移、未新增第三方依赖；`pdfjs-dist` 已由 `Frontend/package.json` / `pnpm-lock.yaml` 锁定）。
- 运行态口径（本分支增量）：用户端挂载非仓储 **24** 项（API-001～020 20 项、API-022～024 3 项、API-029 1 项）＋ API-025～028 4 项真实 PostgreSQL 仓储；管理端挂载 **34** 项；用户端受保护 501 **3** 项（API-021、API-030/031）、管理端 19 项；全局 **`58+4+22=84`**。
- CSV 中 API-029 及全部 84 项仍为 `TODO`，G4-B 为 `进行中`；需 PR 合并主干并完成契约/权限负例实测与负责人、复核人签署后再按基线 8.4 解除。
- 本次不更改上传/转换 Worker、不生成预览 PDF、不实现 FAQ/标准问维护页与全文搜索交互；这些仍归上游或 G4-B 后续切片。

## 接口契约与后端实现

- `GET /api/v1/kb/documents/{id}/preview` 需登录鉴权，按当前用户可见性重新校验文档（复用 API-028 可见性规则）：草稿、未发布、停用、已删、过期或解析未就绪统一返回 `404 NOT_FOUND`，不暴露文档是否存在；未配置数据库或存储故障返回 `503 UNAVAILABLE`。
- 可选 `versionNo` 查询参数（正整数）：与当前线上版本不一致返回 `409 VERSION_CHANGED` 并带 `currentVersion`；未知或重复查询参数、非法 `id`/`versionNo` 返回 `422`。
- 预览文件选择：优先 `preview_path`（转换后的预览 PDF）；仅当文档类型为原生 `pdf` 且缺少 `preview_path` 时回退 `storage_path`；DOCX/PPTX 等缺少转换预览件时返回 `409 PREVIEW_UNAVAILABLE`，绝不伪造正文。
- 成功返回 `200 application/pdf` 流式响应；支持单段 `bytes` Range 返回 `206 Partial Content` 与 `Content-Range`。非法语法、多段 Range、空范围、越界或不可满足范围返回 `416 RANGE_NOT_SATISFIABLE` 并带 `Content-Range: bytes */size`。
- 响应头包含 `Accept-Ranges: bytes`、`Content-Length`、`Cache-Control: private, no-store`、`X-Content-Type-Options: nosniff` 与内联 `Content-Disposition: inline; filename="document-{id}.pdf"`；不返回任何文件系统路径、存储根或数据库地址。
- 分块读取（默认 64 KiB）并按需异步流式返回，不把整个 PDF 载入内存；响应结束、客户端断开或解析 Range 失败时始终关闭真实文件句柄。

## 受控文件卷与安全

- 新增 `Backend/user-client/app/modules/knowledge/preview.py`：相对路径拒绝绝对路径、Windows 盘符/UNC、`.`/`..`/空段与 NUL；解析符号链接后要求最终文件仍位于 `FILE_ROOT` 内且为普通文件，拒绝越界符号链接。
- `FILE_ROOT` 未配置/不可访问按 `503 UNAVAILABLE`，文件缺失/根目录不存在/不安全路径按 `409 PREVIEW_UNAVAILABLE`（可见但暂不可预览）。
- `Backend/user-client/app/core/config.py` 的 `file_root` 默认值由相对 `../storage` 调整为绝对 `Backend/ctr-client/storage`，与 `ctr-client` 默认文件卷一致，避免本机无 `.env` 时用户端读不到上传原件。
- 部署提醒：容器或跨主机部署时，`user-client` 与 `ctr-client` 必须挂载同一受控文件卷并通过 `FILE_ROOT` 显式指向该共享挂载目录；`Backend/user-client/.env.example` 已说明且不写入任何敏感值。本分支未修改 `deploy/docker-compose.yml`，也尚未执行任何云服务器部署或生产库操作。

## 前端实现

- `Frontend/src/api/preview.ts`：`fetchPreviewPdf` 携带 Bearer 令牌与 `Accept: application/pdf` 请求二进制流，校验 `Content-Type` 与非空响应，错误统一复用 `ApiError` 与 401 会话失效处理，并返回独立 `Uint8Array` 副本避免 PDF.js 转移底层 buffer。
- `Frontend/src/components/PdfPreview.vue`：按需异步加载 `pdfjs-dist`（构建产物为独立分包，不拖慢首屏），支持上一页/下一页、页码输入、总页数、放大/缩小、加载/解析/渲染错误与重试，卸载时销毁 PDF 文档与渲染任务。
- `Frontend/src/views/user/DocumentReaderView.vue`：真实模式不再请求 JSON 页数据，改用 `fetchPreviewPdf` + `PdfPreview`；目录跳转与页码输入同步当前页、`?page=` 查询参数与 PDF 页码；文档切换时重置页码并重新加载；开发预览模式保留示例 JSON 页与空态；收藏按钮防误删逻辑保持不变。

## 自动化验证

- 后端用户端：Ruff 全量通过；合并 #31 后离线全量 **585 passed / 74 skipped**（skipped 为需要隔离 PostgreSQL DSN 的既有真库用例，新增 API-029 用例全部通过）。新增 `tests/test_kb_document_preview.py` 覆盖文件选择、路径穿越/绝对路径/盘符/UNC/NUL/越界符号链接、单段 Range 合法/非法/多段/越界/非 ASCII 数字、200/206/416、全文件与分片流读取及句柄关闭、原生 PDF 与转换预览、版本 409、查询/ID 422、未登录 401、不可见 404、存储故障 503、空文件/缺文件 409、响应头与不泄露路径。
- 前端：`pnpm test` **26 files / 164 passed**（含 `preview.spec.ts`、`PdfPreview.spec.ts`、`DocumentReaderPdf.spec.ts` 与 #31 ProfileView 用例）；`pnpm run type-check`、改动文件 ESLint 与 `pnpm run build-only` 通过（PDF.js 生成独立异步分包）。
- 契约与文档：`python Backend/scripts/generate_contracts.py --check`、`python Backend/scripts/check_docs_consistency.py` 与 `git diff --check` 通过；CSV 84 项仍全部 `TODO`。
- 真库复核记录：`DGLZR` 已对合并前 head `103d60c` 完成独立复核并正式 Approve（隔离 PG16 用户端 **628 passed / 0 skipped / 0 failed**、前端 26 files / 160 passed）；合并主干 `#31` 产生新 head，按分支保护 `dismiss_stale_reviews_on_push` 需复核人对新 head 复核。
- 环境限制：当前开发机无隔离 PostgreSQL/Docker 测试库，未在本机复跑隔离 PG 全量，也未连接云服务器 `106.55.155.93` 或生产库；API-029 不新增迁移，合并前主干（#31）最近真库基线（用户 595 / 管理 193 / 平台 109 passed，0 skipped）保留为历史证据。

## 回退说明

- 后端路由、service/preview 模块与前端预览组件均为纯增量；如需回退，回退本分支提交即可恢复原 501 占位与阅读页 API-029 占位状态，不涉及数据库降级或数据迁移。
- 若 API-029 已随镜像部署后需临时关闭，可回滚 `user-client` 镜像到上一版本；前端静态资源可回滚到上一构建。部署前必须确认 `FILE_ROOT` 共享卷可读且不含越权文件。
