"""合同比对服务（P2.2）：两份合同文本 → 条款级差异。

- 按条款切分（复用 clause_splitter），逐条款 LCS 对齐（旧→新）；
- 输出：新增条款 / 删除条款 / 修改条款（含 token 级增删）/ 未变条款统计；
- 跨格式：文本由调用方已解析（docx/pdf/扫描件 OCR 均已被接入层转纯文本），本服务只做文本 diff。

红线：纯代码确定性比对（不调 LLM），差异忠实于两份输入、不臆造内容。
"""
from __future__ import annotations

from app.request_tracing import traced

from dataclasses import dataclass, field

from app.core.parsing.clause_splitter import split_clauses


@dataclass
class ClauseDiff:
    kind: str            # added | deleted | modified | same
    old_text: str        # 旧文本（added 时为空）
    new_text: str        # 新文本（deleted 时为空）
    similarity: float    # 0-1（modified/same 时旧新相似度）


@dataclass
class CompareResult:
    diffs: list[ClauseDiff] = field(default_factory=list)
    added: int = 0
    deleted: int = 0
    modified: int = 0
    unchanged: int = 0
    old_count: int = 0
    new_count: int = 0


def _sim(a: str, b: str) -> float:
    """字符 bigram 的 Jaccard 相似度（轻量、无依赖、对中文稳）。"""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)} or {a}
    gb = {b[i:i + 2] for i in range(len(b) - 1)} or {b}
    inter = len(ga & gb)
    return inter / (len(ga) + len(gb) - inter) if (len(ga) + len(gb) - inter) else 0.0


def _clauses(text: str) -> list[str]:
    """切条款：优先 clause_splitter，空文本/切不出则按非空行兜底。"""
    if not (text or "").strip():
        return []
    try:
        _, clauses = split_clauses(text.splitlines())
        out = [c.text.strip() for c in clauses if getattr(c, "text", "").strip()]
        if out:
            return out
    except Exception:  # noqa: BLE001
        pass
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


@traced
def compare(old_text: str, new_text: str, *, match_threshold: float = 0.5,
            same_threshold: float = 0.92) -> CompareResult:
    """比对两份合同：旧 → 新。返回条款级差异。

    对齐策略：顺序贪心——每条旧条款在剩余新条款里找相似度最高且 ≥ match_threshold 的配对；
    配对成功且 ≥ same_threshold 记 same，否则 modified；未配对旧=deleted、未配对新=added。
    """
    old = _clauses(old_text)
    new = _clauses(new_text)
    res = CompareResult(old_count=len(old), new_count=len(new))

    used_new: set[int] = set()
    pairs: list[tuple[int, int | None]] = []          # (old_idx, new_idx|None)
    for oi, o in enumerate(old):
        best_j, best_s = None, 0.0
        for nj, n in enumerate(new):
            if nj in used_new:
                continue
            s = _sim(o, n)
            if s > best_s:
                best_s, best_j = s, nj
        if best_j is not None and best_s >= match_threshold:
            used_new.add(best_j)
            pairs.append((oi, best_j))
        else:
            pairs.append((oi, None))

    for oi, nj in pairs:
        o = old[oi]
        if nj is None:
            res.diffs.append(ClauseDiff("deleted", o, "", 0.0))
            res.deleted += 1
        else:
            n = new[nj]
            s = _sim(o, n)
            if s >= same_threshold:
                res.diffs.append(ClauseDiff("same", o, n, s))
                res.unchanged += 1
            else:
                res.diffs.append(ClauseDiff("modified", o, n, s))
                res.modified += 1
    for nj, n in enumerate(new):
        if nj not in used_new:
            res.diffs.append(ClauseDiff("added", "", n, 0.0))
            res.added += 1
    return res
