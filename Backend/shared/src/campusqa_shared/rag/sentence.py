"""纯本地完整句切分缓冲与引用编号重排工具（无外部服务依赖）。"""

from __future__ import annotations

import re
from collections.abc import Callable

_SENTENCE_BOUNDARY_RE = re.compile(r"[。！？](?:\[\d+\])*|\n")


_LABEL_GROUP_RE = re.compile(r"(?:\[\d+\])+")


_LABEL_RE = re.compile(r"\[(\d+)\]")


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
                raw = self._buf[: match.end()]
                self._buf = self._buf[match.end() :]
                if raw.endswith("\n"):
                    text = raw[:-1].strip()
                    newline = "\n"
                else:
                    text = raw.strip()
                    newline = ""
                if text:
                    unit = self._pending_prefix + text
                    if _LABEL_GROUP_RE.sub("", unit).strip():
                        units.append(unit)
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
                unit = self._buf.strip()
                self._buf = ""
                if unit and _LABEL_GROUP_RE.sub("", unit).strip():
                    units.append(self._pending_prefix + unit)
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
