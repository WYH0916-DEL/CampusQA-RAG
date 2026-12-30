# Third-Party Notices

## PyMuPDF

- **组件**：PyMuPDF（Python 包名 `pymupdf`，导入名 `pymupdf`），当前锁定版本 `pymupdf==2.3`（见 `Backend/ctr-client/pyproject.toml`）。
- **上游与许可原文**：<https://github.com/pymupdf/PyMuPDF>；PyPI 元数据许可声明为 `Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`（GNU Affero General Public License v3.0 或 Artifex 商业许可双授权）。
- **本项目使用方式与许可口径**：本仓库仅在 CampusQA 校内教学/管理内部自用场景中，以未修改的上游 PyMuPDF 库公开 API 进行本地 PDF 文本与坐标解析；不修改 PyMuPDF 自身源码，不对外分发包含 PyMuPDF 的二进制、镜像或软件包。
- **后续触发义务**：若未来向校外第三方分发软件/容器镜像，或以网络服务形式向外部用户提供功能（涉及 AGPL-3.0 第 13 条远程网络交互条款），或校方对 AGPL-3.0 有其他合规要求，须先完成法务与许可复核，取得 Artifex 商业许可或替换为兼容许可的解析方案（备选调研见设计文档）。
- **关联设计文档**：[PDF解析PyMuPDF双栏与逐页缺页门禁详细设计](docs/PDF解析PyMuPDF双栏与逐页缺页门禁详细设计.md)
