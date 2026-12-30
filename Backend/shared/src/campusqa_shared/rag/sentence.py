"""纯本地完整句切分缓冲与引用编号重排工具（无外部服务依赖）。"""

from __future__ import annotations

import re
from collections.abc import Callable

_SENTENCE_BOUNDARY_RE = re.compile(r"[。！？](?:[ \t]*\[\d+\])*|\n")


_LABEL_GROUP_RE = re.compile(r"(?:\[\d+\])+")


_LABEL_RE = re.compile(r"\[(\d+)\]")


_PARTIAL_LABEL_TAIL_RE = re.compile(r"\[\d*$")


_NEWLINE_LABEL_GROUP_RE = re.compile(r"[ \t]*\r?\n[ \t]*\[\d+\](?:[ \t]*\[\d+\])*")


_NEWLINE_BEFORE_LABEL_RE = re.compile(r"\s*\n\s*(?=\[)")


MAX_UNPUNCTUATED_LENGTH = 1200


class SentenceBuffer:
    """跨上游增量缓冲，只输出完整结论单元；尾句在 flush 时输出。"""

    def __init__(self, *, max_unpunctuated: int = MAX_UNPUNCTUATED_LENGTH) -> None:
        self._buf = ""
        self._max = max_unpunctuated
        self._pending_prefix = ""

    def feed(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buf += delta
        return self._drain(final=False)

    def flush(self) -> list[str]:
        return self._drain(final=True)

    def discard_tail(self) -> int:
        """丢弃未闭合尾句（上游截断时使用），返回被丢弃的字符数。"""

        dropped = len(self._buf) + len(self._pending_prefix)
        self._buf = ""
        self._pending_prefix = ""
        return dropped

    def _drain(self, *, final: bool) -> list[str]:
        units: list[str] = []
        while self._buf:
            match = _SENTENCE_BOUNDARY_RE.search(self._buf)
            if match is not None:
                raw_end = match.end()
                is_punct_boundary = self._buf[match.start()] in "。！？"
                # 句末标点后换行紧跟标签行时一并吸收；已在同句带标签则不跨行合并下一个标签。
                if is_punct_boundary and not _LABEL_RE.search(self._buf[:raw_end]):
                    nl_match = _NEWLINE_LABEL_GROUP_RE.match(self._buf, raw_end)
                    if nl_match is not None:
                        raw_end = nl_match.end()
                raw = self._buf[:raw_end]
                rest = self._buf[raw_end:]
                # 跨 chunk 前瞻：句末标点尚未带标签且后面暂时只有空白/未闭合标签时暂缓输出，
                # 等后续标签到达或 flush 收口，避免无标签句先被核验器误判 missing_label。
                rest_probe = _PARTIAL_LABEL_TAIL_RE.sub("", _LABEL_RE.sub("", rest)).strip()
                if (
                    not final
                    and not _LABEL_RE.search(raw)
                    and not rest_probe
                    and (is_punct_boundary or self._buf[match.start()] == "\n")
                ):
                    break
                self._buf = rest
                if raw.endswith("\n"):
                    text = raw[:-1].strip()
                    newline = "\n"
                else:
                    text = raw.strip()
                    newline = ""
                text = _NEWLINE_BEFORE_LABEL_RE.sub("", text)
                if text:
                    unit = self._pending_prefix + text
                    if _LABEL_GROUP_RE.sub("", unit).strip():
                        units.append(unit)
                    elif units:
                        # 纯标签片段兜底：拼回上一已输出单元末尾，不产出只含标签的空壳句。
                        units[-1] = units[-1] + text
                self._pending_prefix = newline
                continue
            if len(self._buf) > self._max:
                window = self._buf[: self._max]
                cut = max(window.rfind("，"), window.rfind(","))
                if cut >= self._max // 3:
                    unit = self._buf[: cut + 1].strip()
                    self._buf = self._buf[cut + 1 :]
                    if unit and _LABEL_GROUP_RE.sub("", unit).strip():
                        units.append(self._pending_prefix + unit)
                        self._pending_prefix = ""
                    continue
            if final:
                unit = _NEWLINE_BEFORE_LABEL_RE.sub("", self._buf.strip())
                self._buf = ""
                if unit and _LABEL_GROUP_RE.sub("", unit).strip():
                    units.append(self._pending_prefix + unit)
                    self._pending_prefix = ""
                elif unit and units:
                    units[-1] = units[-1] + unit
                    self._pending_prefix = ""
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
