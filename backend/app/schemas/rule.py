"""规则相关 Pydantic schema（API 输出）。"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.rules.enums import JudgeMethod, Severity


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    enabled: bool
    version: str


class RuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    category_id: str
    seq: int
    name: str
    condition: str
    judge_method: JudgeMethod
    severity: Severity
    owner_dept: str | None = None
    evidence_required: bool
    remediation: str | None = None
    check_params: dict | None = None
    standard_position: dict | None = None   # playbook 立场（P0.3）：法务归口填可协商项立场，起草贴立场
    screening_explanation: str | None = None
    legal_basis_refs: list | None = None    # 关联法条引用（内规 grounding 到常法的依据线索）
    is_spine: bool
    needs_review: bool
    enabled: bool
    version: str
    updated_at: datetime | None = None


class RuleChangeLogOut(BaseModel):
    """规则修改留痕（GET /rules/{rule_id}/changelog）。"""
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    before: dict | None = None
    after: dict | None = None
    operator: str | None = None
    at: datetime
