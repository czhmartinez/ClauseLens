"""付款分期的确定性前置校验（纯代码）。

挂在**混合规则**「付款条件与履约进度匹配性」上：只做算术闭合，不做语义判断。
- 比例：合同声明「分 N 期」且恰好识别到 N 期比例 → 合计必须等于 100%；
- 金额：同样前提下识别到 N 期金额、且合同有价税合计 → 合计必须等于合同总额。

**只在证据齐全时下结论**（声明期数与识别期数一致）；否则返回 None，
交给原 LLM 语义判定——避免抽取不全被误报成"付款条款有问题"（误报比漏报更伤信任）。
"""
from __future__ import annotations

from app.core.rules.enums import RuleStatus
from app.core.rules.executors.base import make_result

RATIO_TOLERANCE = 0.5      # 百分比容差（30.5+69.5 这类小数写法）


def judge(rule, facts):
    """有确定性证据且不闭合 → 返回 VIOLATED；否则 None（交回 LLM 执行器）。"""
    plan = getattr(facts, "payment_plan", None)
    if not plan:
        return None
    declared = plan.get("declared_count")
    ratios = plan.get("ratios") or []
    amounts = plan.get("amounts") or []

    checks: list[dict] = []
    if declared and len(ratios) == declared:
        total = round(sum(r["ratio"] for r in ratios), 4)
        checks.append({"项": "各期付款比例合计 100%", "左值": total, "右值": 100.0,
                       "差额": round(total - 100.0, 4),
                       "通过": abs(total - 100.0) <= RATIO_TOLERANCE})

    gross = facts.amounts.gross_amount if getattr(facts, "amounts", None) else None
    if declared and gross and len(amounts) == declared:
        total = round(sum(a["amount"] for a in amounts), 2)
        checks.append({"项": "各期付款金额合计=合同总额", "左值": total, "右值": round(gross, 2),
                       "差额": round(total - gross, 2),
                       "通过": abs(total - gross) <= max(1.0, gross * 0.001)})

    failed_checks = [c for c in checks if not c["通过"]]
    if not failed_checks:
        return None          # 算术闭合或无足够证据 → 交回 LLM 语义判定
    plan_text = "、".join(
        f"{r['label']} {r['ratio']:g}%" for r in ratios
    ) or "、".join(f"{a['label']} {a['amount']:,.2f} 元" for a in amounts)
    return make_result(
        rule, RuleStatus.VIOLATED,
        evidence=f"合同声明分{declared}期；识别到：{plan_text}",
        reason="付款分期与金额不匹配：" + "；".join(
            f"{c['项']}（{c['左值']} ≠ {c['右值']}）" for c in failed_checks),
        detail={"checks": checks, "failed": [c["项"] for c in failed_checks], "declared_count": declared},
        remediation="核对各期付款比例/金额，使合计与合同总额一致（比例合计 100%、金额合计等于价税合计）",
    )


# ---- 100% 预付提示（R-10d）----
# 单期比例=100% 且该期是预付/定金/签约后付款：付款完全前置，没有与交付/验收挂钩。
# 只做事实提示（NEEDS_CONFIRM + advisory，不计门槛），不改上面的比例合计判定。
_PREPAY_LABELS = ("预付", "首付", "首期", "定金", "订金", "签约后", "签订后", "合同生效后")
PREPAY_REASON = "约定 100% 预付，未与交付/验收节点挂钩，请核对对方违约责任与退款保障"


def prepay_hit(facts) -> dict | None:
    """付款计划里“预付类标签且比例≥100%”的那一期；没有返回 None。"""
    plan = getattr(facts, "payment_plan", None) or {}
    for r in plan.get("ratios") or []:
        label = str(r.get("label") or "")
        if any(k in label for k in _PREPAY_LABELS) and float(r.get("ratio") or 0) >= 100 - RATIO_TOLERANCE:
            return {"label": label, "ratio": r["ratio"]}
    return None


def prepay_advisory(rule, facts):
    """100% 预付提示结果；未命中返回 None。"""
    hit = prepay_hit(facts)
    if hit is None:
        return None
    return make_result(
        rule, RuleStatus.NEEDS_CONFIRM,
        evidence=f"{hit['label']} {hit['ratio']:g}%", reason=PREPAY_REASON,
        detail={"advisory": True, "prepay_100": hit},
        remediation="将付款拆分为预付 + 到货/验收 + 质保分期，或要求预付款保函 / 明确退款与违约责任",
    )
