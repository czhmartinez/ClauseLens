"""执行器接口与统一结果模型。"""
from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel

from app.core.parsing.models import FIELD_LABELS, ExtractedFacts
from app.core.rules.enums import JudgeMethod, RuleStatus, Severity


class RuleResult(BaseModel):
    rule_id: str
    name: str
    status: RuleStatus
    judge_method: JudgeMethod
    severity: Severity
    evidence: str | None = None      # 命中原文片段 / 确定性抽取值
    reason: str | None = None        # 判定理由（确定性=计算明细）
    remediation: str | None = None
    detail: dict | None = None       # 确定性勾稽明细等结构化证据


class BaseExecutor(ABC):
    @abstractmethod
    def judge(self, rule, facts: ExtractedFacts, full_text: str) -> RuleResult: ...


def make_result(rule, status: RuleStatus, *, evidence=None, reason=None, detail=None, remediation=None) -> RuleResult:
    return RuleResult(
        rule_id=rule.id,
        name=rule.name,
        status=status,
        judge_method=JudgeMethod(rule.judge_method),
        severity=Severity(rule.severity),
        evidence=evidence,
        reason=reason,
        detail=detail,
        remediation=remediation if remediation is not None else getattr(rule, "remediation", None),
    )


def guard_extraction(rule, facts: ExtractedFacts, result: RuleResult,
                     hard: tuple[str, ...] = (), soft: tuple[str, ...] = ()) -> RuleResult:
    """抽取失败守卫（F-17，确定性执行器公共层，纯代码）。

    规则依赖的字段 field_status=="failed" 表示“上游抽取失败、真实情况未知”，与“文中确实没有”(absent)
    必须区分：前者不能判合同违反，统一转 NEEDS_CONFIRM（要素抽取失败，需人工核对）。
    - hard：必须已知才能下结论的字段；任一 failed → 转需确认。例外：detail.evidence_based=True 的违反
      （基于已抽到的具体数值的算术矛盾，如勾稽不平）不依赖缺失字段，保留。
    - soft：只影响“通过”的字段（缺它无法证明合规，但不妨碍已成立的违反）；failed 时仅把 PASS 降为需确认。
    """
    bad_hard = facts.failed_fields(hard)
    bad_soft = facts.failed_fields(soft)
    if not bad_hard and not bad_soft:
        return result
    detail = result.detail or {}
    if bad_hard:
        if result.status == RuleStatus.VIOLATED and detail.get("evidence_based"):
            return result
        failed = bad_hard + ([f for f in bad_soft if f not in bad_hard] if result.status == RuleStatus.PASS else [])
    else:
        if result.status != RuleStatus.PASS:
            return result
        failed = bad_soft
    labels = "、".join(FIELD_LABELS.get(f, f) for f in failed)
    return make_result(
        rule, RuleStatus.NEEDS_CONFIRM, evidence=result.evidence,
        reason=f"要素抽取失败（{labels}），无法据此判定，需人工核对原文",
        detail={
            "extraction_failed": True, "failed_fields": failed,
            "extraction_status": facts.extraction_status,
            "suppressed_status": result.status.value,
        },
        remediation="待模型服务恢复后重跑要素解析，或人工核对原文相应条款",
    )
