"""规则读取 repository（供 API 与引擎复用）。"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Rule, RuleCategory


class RuleRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_categories(self) -> list[RuleCategory]:
        return list(self.db.execute(select(RuleCategory).order_by(RuleCategory.id)).scalars())

    def list_rules(
        self, category_id: str | None = None, enabled_only: bool = False
    ) -> list[Rule]:
        stmt = select(Rule)
        if category_id:
            stmt = stmt.where(Rule.category_id == category_id)
        if enabled_only:
            stmt = stmt.where(Rule.enabled.is_(True))
        stmt = stmt.order_by(Rule.category_id, Rule.seq)
        return list(self.db.execute(stmt).scalars())

    def get_rule(self, rule_id: str) -> Rule | None:
        return self.db.get(Rule, rule_id)

    def counts_by_judge_method(self) -> dict[str, int]:
        rows = self.db.execute(
            select(Rule.judge_method, func.count()).group_by(Rule.judge_method)
        ).all()
        return {jm: n for jm, n in rows}
