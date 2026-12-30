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

    def _absorb_labels(self, end: int) -> int:
        pos = end
        while pos < len(self._buf):
            j = pos
            while j < len(self._buf) and self._buf[j] in " \t\r\n":
                j += 1
            lm = re.match(r"\[\d+\]", self._buf[j:])
            if lm is None:
                break
            pos = j + lm.end()
        return pos

    def _safe_to_cut(self, raw: str, pos: int, final: bool) -> bool:
        if final:
            return True
        if _LABEL_GROUP_RE.search(raw):
            rest = self._buf[pos:]
            if rest and "[" in rest and re.fullmatch(r"[\s\[]*\d*", rest):
                return False
            return True
        rest_no_full = re.sub(r"\[\d+\]", "", self._buf[pos:]).strip()
        return not (rest_no_full == "" or re.fullmatch(r"\[\d*", rest_no_full) is not None)

    def _drain(self, *, final: bool) -> list[str]:
        units: list[str] = []
        while self._buf:
            pos = None
            m = re.search(r"[。！？]|\n", self._buf)
            if m is not None:
                p = self._absorb_labels(m.end())
                rp = re.sub(r"[ \t\r\n]+(?=\[\d+\])", "", self._buf[:p]).strip()
                if self._safe_to_cut(rp, p, final):
                    pos = p
                elif len(self._buf) <= self._max:
                    break
            if pos is None:
                if final:
                    pos = len(self._buf)
                elif len(self._buf) > self._max:
                    window = self._buf[: self._max]
                    cut = max(window.rfind("，"), window.rfind(","))
                    if cut >= self._max // 3:
                        p = self._absorb_labels(cut + 1)
                        rp = re.sub(r"[ \t\r\n]+(?=\[\d+\])", "", self._buf[:p]).strip()
                        if self._safe_to_cut(rp, p, False):
                            pos = p
                    if pos is None:
                        break
                else:
                    break
            raw = self._buf[:pos]
            self._buf = self._buf[pos:]
            text = re.sub(r"[ \t\r\n]+(?=\[\d+\])", "", raw).strip()
            newline = "\n" if raw.endswith("\n") else ""
            if not text:
                if newline:
                    self._pending_prefix = newline
                continue
            if _LABEL_GROUP_RE.fullmatch(text):
                self._pending_prefix = newline
                continue
            units.append(self._pending_prefix + text)
            self._pending_prefix = newline
        return units


def relabel_sentence(sentence: str, rank_of_evidence: Callable[[int], int]) -> str:
    """把句中证据编号 [n] 映射为最终引用 rank，并按 rank 升序去重紧凑输出。"""

    if not _LABEL_RE.search(sentence):
        return sentence

    def _replace_group(match: re.Match[str]) -> str:
        ranks = {rank_of_evidence(int(idx)) for idx in _LABEL_RE.findall(match.group(0))}
        return "".join(f"[{rank}]" for rank in sorted(ranks))

    return _LABEL_GROUP_RE.sub(_replace_group, sentence)
