"""门槛计算（Gate）。引擎只算，门槛策略（强提示/硬阻断）可配。"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.rules.enums import JudgeMethod, RuleStatus, Severity
from app.core.rules.executors.base import RuleResult


@dataclass
class Gate:
    status: str                                   # 通过 | 未通过 | 通过但需确认 | 待复核
    violations: list[RuleResult] = field(default_factory=list)
    confirms: list[RuleResult] = field(default_factory=list)
    high_violations: list[RuleResult] = field(default_factory=list)
    blocking: bool = False                         # 是否触发阻断动作（按门槛策略）


def compute_gate(results: list[RuleResult], block_only_high_severity: bool = True,
                 extraction_status: str | None = None) -> Gate:
    """``extraction_status``：要素抽取整体状态（ExtractedFacts.extraction_status）；不传时从结果里
    确定性执行器打的抽取失败标记推断（detail.extraction_status），调用方无需改动也生效。

    抽取 failed = 核心要素没取到：确定性规则的“违反”缺乏可信依据，一律不计入违反，门槛给“待复核”；
    其余（LLM 语义规则）若自身有违反仍如实计入。partial 时依赖失败字段的规则已由执行器转需确认，
    依赖已抽到/确实没有的字段的违反照常计入。
    """
    # 提示类（advisory）条目只展示、不参与门槛：格式/体例问题不该把合同判成「未通过」
    results = [r for r in results if not (r.detail or {}).get("advisory")]
    extraction_failed = (extraction_status == "failed"
                         or any((r.detail or {}).get("extraction_status") == "failed" for r in results))
    violations = [r for r in results if r.status == RuleStatus.VIOLATED
                  and not (extraction_failed and r.judge_method == JudgeMethod.DETERMINISTIC)]
    confirms = [r for r in results if r.status == RuleStatus.NEEDS_CONFIRM
                or (extraction_failed and r.status == RuleStatus.VIOLATED
                    and r.judge_method == JudgeMethod.DETERMINISTIC)]
    highs = [r for r in violations if r.severity == Severity.HIGH]
    llm_errors = [r for r in confirms if (r.detail or {}).get("llm_error")]

    if violations:
        status = "未通过"
    elif extraction_failed:
        status = "待复核"
    elif confirms:
        if results and len(llm_errors) >= max(1, (len(results) + 1) // 2):
            status = "待复核"
        else:
            status = "通过但需确认"
    else:
        status = "通过"

    blocking = bool(highs) if block_only_high_severity else bool(violations)
    return Gate(status=status, violations=violations, confirms=confirms, high_violations=highs, blocking=blocking)
