"""合同类型 → 规则集匹配（含关联交易二义性消解）。

二义性默认策略（开放问题①，可调）：要求调用方给出方向（采购/销售）二选一；
未给方向则返回 ambiguous=True 由上层让用户选择，不自行拍板。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ContractType

DEFAULT_INDEX = Path(__file__).resolve().parents[3] / "data" / "rules" / "ctype_index.json"


@lru_cache
def load_ctype_index(path: str | None = None) -> dict:
    return json.loads(Path(path or DEFAULT_INDEX).read_text(encoding="utf-8"))


@dataclass
class MatchResult:
    category_id: str | None = None
    ambiguous: bool = False
    candidates: dict | None = None
    reason: str = ""


@traced
def match_category(
    db: Session, ctype: str, relation: str | None = None, index: dict | None = None
) -> MatchResult:
    index = index or load_ctype_index()

    # 1) 精确命中（DB ctype_index）
    row = db.get(ContractType, ctype)
    if row:
        return MatchResult(category_id=row.category_id, reason="精确命中")

    # 2) 二义性（关联交易）：默认二选一
    amb = index.get("ambiguous", {})
    if ctype in amb:
        mapping = amb[ctype]
        if relation and relation in mapping:
            return MatchResult(category_id=mapping[relation], reason=f"二义性按方向[{relation}]归属")
        return MatchResult(
            ambiguous=True, candidates=mapping, reason="关联交易需指定采购/销售方向(二选一)"
        )

    # 3) fuzzy 包含
    rows = db.execute(select(ContractType)).scalars().all()
    hit_rows = [r for r in rows if ctype in r.name or r.name in ctype]
    hits = {r.category_id for r in hit_rows}
    if len(hits) == 1:
        return MatchResult(category_id=next(iter(hits)), reason="fuzzy 命中")
    if len(hits) > 1:
        return MatchResult(
            ambiguous=True,
            candidates={r.name: r.category_id for r in hit_rows},
            reason="fuzzy 多命中",
        )

    # 4) 未覆盖 → 仅常法
    return MatchResult(category_id=None, reason="未匹配到规则集(仅常法审核)")
