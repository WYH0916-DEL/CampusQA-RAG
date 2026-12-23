"""用户端知识库文档可见性规则（G2-D 冻结）。

规则来源：05 数据库设计与数据字典（documents / document_versions / 政策适用范围）：
发布状态与解析状态独立；用户端只能看到 publish_status='published'、当前发布版本
（current_version）等于目标修订且该修订 status='ready'、chunk_count>0、政策有效期
在当前业务日期（Asia/Shanghai）内的文档。文档主表 status 是最新任务状态，新候选稿
解析失败不得屏蔽仍可用的已发布修订，因此这里不读取 documents.status。

本模块是可见性规则的唯一纯函数实现；后续 Postgres 仓库的 SQL WHERE 条件必须与此
保持一致，检索/搜索链路复用同一规则（检索另叠加身份适用性条件）。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class DocumentVisibilityState:
    """判定一份文档当前是否对用户可见所需的最小状态快照。"""

    publish_status: str
    current_version: int | None
    version_no: int
    version_status: str
    chunk_count: int
    valid_from: date | None = None
    valid_to: date | None = None


def is_visible(state: DocumentVisibilityState, *, today: date) -> bool:
    """返回文档在业务日期 today 是否对用户端可见。

    - 仅 publish_status='published'（草稿、停用、已删一律不可见）；
    - 当前发布版本必须存在且 ready、chunk_count>0；
    - valid_from/valid_to 双端包含，null 表示不限。
    """

    if state.publish_status != "published":
        return False
    if state.current_version is None or state.current_version != state.version_no:
        return False
    if state.version_status != "ready":
        return False
    if state.chunk_count <= 0:
        return False
    if state.valid_from is not None and state.valid_from > today:
        return False
    if state.valid_to is not None and state.valid_to < today:
        return False
    return True
