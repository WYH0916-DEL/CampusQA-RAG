"""SSE 帧编码、完整句切分缓冲与引用编号重排纯函数。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel

# 中文句末标点（可带紧跟的 [n] 引用角标）或换行作为切句边界；英文句点不切以免劈开小数与版本号。
_SENTENCE_BOUNDARY_RE = re.compile(r"[。！？](?:\[\d+\])*|\n")
_LABEL_GROUP_RE = re.compile(r"(?:\[\d+\])+")
_LABEL_RE = re.compile(r"\[(\d+)\]")
MAX_UNPUNCTUATED_LENGTH = 1200


def encode_sse_event(event_name: str, data: Mapping[str, Any] | BaseModel) -> bytes:
    """编码单行 JSON 的标准 SSE 帧（UTF-8 字节）。"""

    payload_dict = (
        data.model_dump(mode="json", by_alias=True) if isinstance(data, BaseModel) else dict(data)
    )
    payload = json.dumps(payload_dict, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event_name}\ndata: {payload}\n\n".encode()


def encode_sse_comment(text: str) -> bytes:
    """编码冒号开头的 SSE 注释保活帧（前端 SseParser 自动忽略）。"""

    safe = text.replace("\r", " ").replace("\n", " ")
    return f": {safe}\n\n".encode()


class SentenceBuffer:
    """跨上游增量缓冲，只输出完整结论单元；尾句在 flush 时输出。"""

    def __init__(self, *, max_unpunctuated: int = MAX_UNPUNCTUATED_LENGTH) -> None:
        self._buf = ""
        self._max = max_unpunctuated

    def feed(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buf += delta
        return self._drain(final=False)

    def flush(self) -> list[str]:
        return self._drain(final=True)

    def _drain(self, *, final: bool) -> list[str]:
        units: list[str] = []
        while self._buf:
            match = _SENTENCE_BOUNDARY_RE.search(self._buf)
            if match is not None:
                raw = self._buf[: match.end()]
                unit = raw.strip()
                self._buf = self._buf[match.end() :].lstrip("\r\n")
                if unit:
                    units.append(unit)
                continue
            if len(self._buf) > self._max:
                window = self._buf[: self._max]
                cut = max(window.rfind("，"), window.rfind(","))
                if cut >= self._max // 3:
                    unit = self._buf[: cut + 1].strip()
                    self._buf = self._buf[cut + 1 :]
                    if unit:
                        units.append(unit)
                    continue
            if final:
                unit = self._buf.strip()
                self._buf = ""
                if unit:
                    units.append(unit)
            break
        return units


def relabel_sentence(sentence: str, rank_of_evidence: Callable[[int], int]) -> str:
    """把句中证据编号 [n] 映射为最终引用 rank，并按 rank 升序去重紧凑输出。"""

    if not _LABEL_RE.search(sentence):
        return sentence

    def _replace_group(match: re.Match[str]) -> str:
        ranks = {rank_of_evidence(int(idx)) for idx in _LABEL_RE.findall(match.group(0))}
        return "".join(f"[{rank}]" for rank in sorted(ranks))

    return _LABEL_GROUP_RE.sub(_replace_group, sentence)
