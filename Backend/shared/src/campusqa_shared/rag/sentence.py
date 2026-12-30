"""纯本地完整句切分缓冲与引用编号重排工具（无外部服务依赖）。"""

from __future__ import annotations

import re
from collections.abc import Callable

_SENTENCE_BOUNDARY_RE = re.compile(r"[。！？](?:\[\d+\])*|\n")


_LABEL_GROUP_RE = re.compile(r"(?:\[\d+\])+")


_LABEL_TAIL_RE = re.compile(
    r"(?:[ \t\r]*(?:\n[ \t\r]*)?)(?:\[\d+\](?:[ \t\r]*(?:\n[ \t\r]*)?)?)+"
)


_LABEL_PREFIX_WS_RE = re.compile(r"[ \t\r\n]+(?=\[\d+\])")


_PARTIAL_LABEL_TAIL_RE = re.compile(r"[ \t\r\n]*(?:\[\d+\])*\[\d*$")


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

        def append_unit(text: str, prefix: str = "") -> None:
            unit = prefix + text
            if not unit:
                return
            if _LABEL_GROUP_RE.sub("", unit).strip():
                units.append(unit)
                return
            labels = "".join(re.findall(r"\[\d+\]", unit))
            if labels and units:
                units[-1] = units[-1].rstrip() + labels

        while self._buf:
            match = _SENTENCE_BOUNDARY_RE.search(self._buf)
            if match is not None:
                end = match.end()
                if self._buf[match.start()] in "。！？":
                    suffix = self._buf[end:]
                    label_tail = _LABEL_TAIL_RE.match(suffix)
                    if label_tail is not None:
                        end += label_tail.end()
                    elif (
                        not final
                        and not _LABEL_RE.search(match.group(0)[1:])
                        and (not suffix.strip() or _PARTIAL_LABEL_TAIL_RE.fullmatch(suffix))
                    ):
                        break
                raw = _LABEL_PREFIX_WS_RE.sub("", self._buf[:end])
                self._buf = self._buf[end:]
                if raw.endswith("\n"):
                    text = raw[:-1].strip()
                    newline = "\n"
                else:
                    text = raw.strip()
                    newline = ""
                append_unit(text, self._pending_prefix)
                self._pending_prefix = newline
                continue
            if len(self._buf) > self._max:
                window = self._buf[: self._max]
                cut = max(window.rfind("，"), window.rfind(","))
                if cut >= self._max // 3:
                    unit = self._buf[: cut + 1].strip()
                    self._buf = self._buf[cut + 1 :]
                    append_unit(unit, self._pending_prefix)
                    self._pending_prefix = ""
                    continue
            if final:
                unit = self._buf.strip()
                self._buf = ""
                append_unit(unit, self._pending_prefix)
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
