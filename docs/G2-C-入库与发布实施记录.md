# G2-C 文档入库与发布实施记录

## 范围与实测

本工作树在最新 `main` 基础上落地 G2-C 可运行的离线闭环，API 状态仍按 8.4 保持 `TODO`，不替代负责人/复核人签字。

- **迁移**：新增 `0004_documents`，创建 `documents`、`document_versions`、`chunks`，约束解析/发布双状态、当前版本延迟外键、同区段软删、修订/块坐标；pgvector HNSW 与 `tsvector` GIN 索引。运行账号 `campusqa_app` 只有 SELECT/INSERT/UPDATE，无 DELETE/TRUNCATE；清理与回退使用迁移账号。
- **解析与分块**：仅接收文本 PDF/DOCX/PPTX；拒绝空文件、类型伪造、加密/旧格式与扫描件 OCR；按约 500 字符目标、最多 80 字符重叠生成带页码与全局码点坐标的知识块；保存模板原文与可核对片段。
- **任务与向量**：独立 Worker 以 `FOR UPDATE SKIP LOCKED` + `run_id`/租约领取修订；事务外解析/向量化，条件写回并校验块数/来源；失败写错误码且不覆盖线上旧版。当前离线环境使用确定性 `local-hash-v1` 1024 维归一化向量，真实 BGE-M3 生产模型接入和 G5 真实查询质量验收**尚未完成**。
- **API-032～047**：批量上传部分受理 202、文档筛选/详情、候选稿元数据更新、软删、原子发布、停用、重建候选稿、知识块分页/新增/编辑/软删/合并/拆分、版本列表与替代原件上传。发布前要求 `issuedOn`、`sourceUrl`、ready、非空块数及全部有效向量；停用即时退出 G2-D 可见查询。
- **G2-D 仓储**：`KnowledgeRepository` 新增 PostgreSQL 实现，使用与迁移同库的 `departments/topics/documents/document_versions` 只读查询，过滤当前发布版本/ready/块数/政策有效期并支持部门主题交集、排序分页；`DATABASE_URL` 未配置或连接失败保持 503。

## 验证

- Python 3.13.12 / PostgreSQL 16.16（pgvector 0.8.6、pg_trgm 1.6）、Ruff。
- 管理端全量：**88 passed, 0 skipped**（含真实 PostgreSQL API/迁移/权限、A01/A02/A03 与新增解析向量纯单测）。
- 真实库烟测：DOCX/PPTX/PDF 三格式批量上传逐件成功、坏文件 UNSUPPORTED_TYPE、处理 ready、补政策元数据、编辑/合并/拆分知识块、发布、停用、重新发布；G2-D PostgreSQL 仓储返回 3 份可见文档、禁用/未发布不泄露。临时测试数据仅写入隔离库。

## 尚未闭环

- 真正 BGE-M3 1024 维嵌入与重排服务、真实公开语料 ≥30 份、真实模型端到端问答未接入；本地哈希向量只用于隔离测试/离线闭环，不计作正式语义质量验收。
- API 034/037 等接口字段仍按已记录契约范围实现，正式 OpenAPI/契约回归与复核人签字待补；JSON 中 `API-032～047` 继续保留 `TODO`。
- G3-C 的反馈/问答审计依赖王祎豪负责的 `chat_sessions/chat_messages/message_citations` 与 G3-A 业务接口，当前主干与分支均无这些表/路由；梁展榕未越权创建他人迁移，待上游合入后接反馈与审计查询。
