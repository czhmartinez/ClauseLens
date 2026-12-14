"""规则库与类型映射导入（idempotent）。

judge_method 原样读入（rule_base.json 已由 build_rule_base.py 按 08 生成）；不在此改判。
注意：先 flush 分类再插规则，满足 rule.category_id 外键（PostgreSQL 强制；sqlite 默认不强制）。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.models import ContractType, Rule, RuleCategory

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "rules"
DEFAULT_PATH = DATA_DIR / "rule_base.json"
DEFAULT_CTYPE_INDEX = DATA_DIR / "ctype_index.json"

_RULE_FIELDS = [
    "category_id", "seq", "name", "condition", "judge_method", "severity",
    "owner_dept", "evidence_required", "remediation", "standard_position",
    "legal_basis_refs", "check_params", "screening_explanation", "is_spine",
    "needs_review", "enabled", "version",
]


def load_rule_base(path: Path = DEFAULT_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_ctype_index(path: Path = DEFAULT_CTYPE_INDEX) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


@traced
def import_rule_base(db: Session, data: dict) -> dict:
    version = data.get("version", "1.0")

    # 1) 先落所有分类并 flush（rule.category_id 外键依赖）
    n_cat = 0
    for cat in data["categories"]:
        db.merge(RuleCategory(id=cat["id"], name=cat["name"], enabled=True, version=version))
        n_cat += 1
    db.flush()

    # 2) 再插规则
    n_rule = needs_review = 0
    dist: dict[str, int] = {}
    for cat in data["categories"]:
        for r in cat["rules"]:
            db.merge(Rule(id=r["rule_id"], **{k: r.get(k) for k in _RULE_FIELDS}))
            n_rule += 1
            dist[r["judge_method"]] = dist.get(r["judge_method"], 0) + 1
            if r.get("needs_review"):
                needs_review += 1

    db.commit()
    return {"categories": n_cat, "rules": n_rule, "by_judge_method": dist, "needs_review": needs_review}


@traced
def import_rule_base_incremental(db: Session, data: dict) -> dict:
    """增量导入：只插入 db 中**不存在**的分类/规则，已存在的保留不动（不覆盖）。

    与 `import_rule_base`（merge=覆盖）相对：增量适合「补新规则、不动已有」；覆盖适合「全量刷新」。
    """
    from sqlalchemy import select as _select

    version = data.get("version", "1.0")
    existing_cats = set(db.execute(_select(RuleCategory.id)).scalars().all())
    existing_rules = set(db.execute(_select(Rule.id)).scalars().all())

    n_cat = 0
    for cat in data.get("categories", []):
        if cat["id"] not in existing_cats:
            db.add(RuleCategory(id=cat["id"], name=cat["name"], enabled=True, version=version))
            existing_cats.add(cat["id"])
            n_cat += 1
    db.flush()

    n_rule = 0
    for cat in data.get("categories", []):
        for r in cat.get("rules", []):
            if r["rule_id"] not in existing_rules:
                db.add(Rule(id=r["rule_id"], **{k: r.get(k) for k in _RULE_FIELDS}))
                existing_rules.add(r["rule_id"])
                n_rule += 1
    db.commit()
    return {"mode": "incremental", "categories_added": n_cat, "rules_added": n_rule}


@traced
def import_contract_types(db: Session, index: dict) -> dict:
    n = 0
    for name, cat_id in index.get("unambiguous", {}).items():
        db.merge(ContractType(name=name, category_id=cat_id))
        n += 1
    db.commit()
    return {"contract_types": n, "ambiguous": list(index.get("ambiguous", {}).keys())}
