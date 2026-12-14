"""评测集结构与加载（T9.1）。eval_case：脱敏合同 + 法务金标准。"""
from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import EvalCase

DEFAULT_EVAL_FILE = Path(__file__).resolve().parents[2] / "data" / "eval" / "sample_eval.json"


def load_eval_file(path: Path = DEFAULT_EVAL_FILE) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["cases"] if isinstance(data, dict) else data


def load_eval_cases(db: Session, path: Path = DEFAULT_EVAL_FILE) -> int:
    cases = load_eval_file(path)
    for c in cases:
        db.add(EvalCase(
            ctype=c.get("ctype"), contract_text=c["contract_text"],
            gold_internal=c.get("gold_internal"), gold_legal=c.get("gold_legal"),
            gold_basis=c.get("gold_basis"), tags=c.get("tags"),
        ))
    db.commit()
    return len(cases)


def eval_cases_from_db(db: Session) -> list[dict]:
    rows = db.execute(select(EvalCase)).scalars().all()
    return [{
        "id": r.id, "ctype": r.ctype, "contract_text": r.contract_text,
        "gold_internal": r.gold_internal, "gold_legal": r.gold_legal,
        "gold_basis": r.gold_basis, "tags": r.tags,
    } for r in rows]
