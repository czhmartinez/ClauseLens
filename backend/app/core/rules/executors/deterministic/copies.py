"""合同份数与生效要件（确定性）。存在性校验，禁用大模型。"""
from __future__ import annotations

from app.core.rules.enums import RuleStatus
from app.core.rules.executors.base import make_result


def judge(rule, facts, full_text: str = "", settings=None):
    c = facts.copies
    if c is None:
        return make_result(rule, RuleStatus.NEEDS_CONFIRM, reason="未抽到合同份数/生效信息，需人工确认")

    missing: list[str] = []
    if c.total_copies is None:
        missing.append("合同份数")
    if not c.party_copies:
        missing.append("各执份数")
    if not c.has_signature_clause:
        missing.append("签字+盖章生效要件")
    # 补充协议同等效力约定属"未载明"而非"要件缺失"（简化合同常不写，同主体字段逻辑，
    # 阈值终值待归口确认，开放问题②）——不并入 missing，单独降级提示。
    supplement_missing = not c.has_supplement_clause

    detail = {
        "total_copies": c.total_copies, "party_copies": c.party_copies,
        "has_signature_clause": c.has_signature_clause, "has_supplement_clause": c.has_supplement_clause,
    }
    if missing:
        return make_result(
            rule, RuleStatus.VIOLATED, evidence="缺失：" + "、".join(missing),
            reason="份数与生效要件不完整", detail={**detail, "missing": missing},
            remediation="明确一式几份、各执份数、签字盖章生效",
        )
    if supplement_missing:
        return make_result(
            rule, RuleStatus.NEEDS_CONFIRM,
            reason="份数与签字盖章生效要件齐备；补充协议同等效力约定未载明，建议补充",
            detail=detail,
            remediation="可补充“补充协议与本合同具有同等法律效力”约定",
        )
    return make_result(rule, RuleStatus.PASS, reason="份数与生效要件齐备", detail=detail)
