"""知识库只读接口的响应 DTO 与查询参数约束。

冻结口径（G2-D）：
- ID 一律为十进制正整数字符串（1～9223372036854775807），前端不得转 JS Number；
- 选项接口只返回启用字典项，按 sortOrder、id 升序；
- 文档列表只返回当前可见文档的卡片字段，不包含摘要、章节、policy 等详情字段；
- 空值显式输出 null，字段按 camelCase 传输。
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, Field
from pydantic_core import PydanticCustomError

from app.schemas.common import Page, Schema

MAX_BIGINT = 9223372036854775807
_ID_PATTERN = re.compile(r"^[1-9][0-9]{0,18}$")


def _validate_id(value: str) -> str:
    if not _ID_PATTERN.fullmatch(value) or int(value) > MAX_BIGINT:
        raise PydanticCustomError(
            "id_format",
            "ID 必须是 1～{max} 的十进制正整数字符串",
            {"max": MAX_BIGINT},
        )
    return value


IdStr = Annotated[str, AfterValidator(_validate_id)]


class DepartmentItem(Schema):
    id: IdStr
    name: str
    sort_order: int = Field(alias="sortOrder", ge=0)


class TopicItem(Schema):
    id: IdStr
    name: str
    sort_order: int = Field(alias="sortOrder", ge=0)


class DepartmentList(Schema):
    items: list[DepartmentItem]


class TopicList(Schema):
    items: list[TopicItem]


class KbDocumentItem(Schema):
    id: IdStr
    title: str
    dept_id: IdStr = Field(alias="deptId")
    dept_name: str = Field(alias="deptName")
    topic_id: IdStr = Field(alias="topicId")
    topic_name: str = Field(alias="topicName")
    version_no: int = Field(alias="versionNo", ge=1)


class KbDocumentPage(Page[KbDocumentItem]):
    pass
