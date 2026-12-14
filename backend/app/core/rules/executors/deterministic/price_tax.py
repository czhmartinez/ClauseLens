"""价税分离三向勾稽（确定性·旗舰）。纯代码，禁用大模型。判定与抽取分离。

除三向勾稽外，本规则还承担**金额口径一致性**的两项校验（与勾稽同源，都是「金额是否自洽」）：
- 大写金额 与 小写金额 是否一致；
- 明细合计（标的物合计/小计）与 合同总额 是否一致，以及文中多处总额是否互相矛盾。

两项事实由 `core/parsing/extractor.extract_amount_consistency` 纯代码抽取（红线1），
本模块只做比对，不做任何推断；缺值即跳过，绝不猜测。
"""
from __future__ import annotations

from app.core.rules.enums import RuleStatus, Severity
from app.core.rules.executors.base import make_result

# 原文里出现这些词，说明合同**写了**价税分离；若此时系统仍没抽到完整三要素，
# 那是我们的抽取缺口（表格/扫描件），不能据此判合同违反。
_SEPARATION_SIGNALS = ("未税金额", "不含税金额", "税额", "增值税额", "增值税", "税率")


def _chk(checks: list[dict], label: str, lhs, rhs, tol: float) -> None:
    if lhs is None or rhs is None:
        return
    diff = lhs - rhs
    checks.append({"项": label, "左值": round(lhs, 4), "右值": round(rhs, 4),
                   "差额": round(diff, 4), "通过": abs(diff) <= tol})


def _currency_checks(a, checks: list[dict]) -> None:
    """币种一致性：声明币种与金额标注币种要对得上；未声明时不允许同一合同出现两种总额币种。

    只在原文**写了币种**时比对；金额旁没有币种标记就跳过（不猜）。
    """
    declared = getattr(a, "currency_declared", None)
    currencies = [t.get("currency") for t in (a.totals or []) if t.get("currency")]
    if declared and currencies:
        bad = sorted({c for c in currencies if c != declared})
        if bad:
            checks.append({"项": "合同币种与金额标注", "左值": declared,
                           "右值": "/".join(bad), "差额": None, "通过": False})
    elif not declared:
        distinct = sorted(set(currencies))
        if len(distinct) > 1:
            checks.append({"项": "合同金额币种唯一", "左值": "/".join(distinct),
                           "右值": "", "差额": None, "通过": False})


def _consistency_checks(a, checks: list[dict], tol: float) -> None:
    """金额口径一致性：大写/小写、明细合计/总额、多处总额互洽。

    只比对**原文明确标注**的口径（提取器已排除「不含税/未税/税额」上下文）；
    没有对应原文事实就跳过——不把「没看到」当成「不一致」。
    """
    # ① 大小写：只比**同一处配对**（「90,000 元（大写：玖万元整）」），不跨句拿分期金额比合同总额
    for pair in getattr(a, "upper_pairs", []) or []:
        label = f"金额大写与小写（{pair.get('lower'):g} 元）" if pair.get("lower") is not None else "金额大写与小写"
        _chk(checks, label, pair.get("upper"), pair.get("lower"), tol)

    totals = a.totals or []
    grands = sorted({round(float(t["value"]), 2) for t in totals if t.get("kind") == "grand"})
    # 合同同时写了未税总额与含税总额时，未税那个不是「合同总额口径」，排除
    if a.net_amount is not None:
        grands = [v for v in grands if abs(v - float(a.net_amount)) > tol]
    if len(grands) > 1:
        checks.append({"项": "文中多处合同总金额", "左值": grands[0], "右值": grands[-1],
                       "差额": round(grands[-1] - grands[0], 4), "通过": False})

    subs = [float(t["value"]) for t in totals if t.get("kind") == "subtotal"]
    if subs and len(grands) == 1:
        _chk(checks, "明细合计与合同总金额", round(sum(subs), 2), grands[0], tol)

    # ③ 币种
    _currency_checks(a, checks)


def _failed_text(failed: list[str]) -> str:
    """失败项文案：标签本身是「X与Y一致」，单独列出来读者会误以为通过了，补一句括号说明。"""
    return "、".join(f"{name}（不通过）" for name in failed)


def judge(rule, facts, settings):
    tol = settings.price_tax_tolerance
    a = facts.amounts
    if getattr(facts, "ocr_price_table_status", None) == "needs_confirm":
        return make_result(
            rule, RuleStatus.NEEDS_CONFIRM,
            reason="扫描件 OCR 未能可靠还原价税/数量表，未执行自动价税勾稽，请人工核对原页",
        )
    evi = None
    if a is not None:
        evi = (f"含税单价={a.unit_price} 数量={a.qty} 未税={a.net_amount} "
               f"税额={a.tax_amount} 价税合计={a.gross_amount} 税率={a.tax_rate}")

    # 一致性校验独立于「价税分离是否齐全」：只有总额、没有分离表的合同也要查
    checks: list[dict] = []
    if a is not None:
        _consistency_checks(a, checks, tol)
    failed = [c["项"] for c in checks if not c["通过"]]

    if a is None or not a.has_separation():
        # 已发现的算术矛盾不能被另一组缺失字段降为“无法判断”。
        if failed and any(k in (facts.full_text or "") for k in _SEPARATION_SIGNALS):
            return make_result(
                rule, RuleStatus.VIOLATED, evidence=evi,
                reason="金额不一致：" + _failed_text(failed),
                detail={"checks": checks, "failed": failed, "tolerance": tol, "evidence_based": True},
                remediation="核对原文中的金额及其口径，并补齐价税信息",
            )
        # 证据不足 ≠ 合同违规。系统自己没抽到（扫描件/表格版式）不能判合同「违反」，
        # 否则会把我们的抽取能力问题记到合同头上（真实误报的来源之一）。
        text = getattr(facts, "full_text", "") or ""
        mentioned = [k for k in _SEPARATION_SIGNALS if k in text]
        if a is None:
            return make_result(
                rule, RuleStatus.NEEDS_CONFIRM, evidence=evi,
                reason="系统未从合同中抽取到金额要素（可能受扫描件/表格版式影响），"
                       "无法判定价税是否分离，请人工核对原文",
                detail={"checks": checks, "tolerance": tol, "system_limitation": True},
                remediation="人工核对合同是否载明含税单价/未税金额/增值税额/价税合计",
            )
        if mentioned:
            return make_result(
                rule, RuleStatus.NEEDS_CONFIRM, evidence=evi,
                reason=f"原文提到价税分离要素（{'、'.join(mentioned[:3])}），"
                       "但系统未完整抽取到未税/税额/合计（可能表格或扫描件版式），"
                       "无法判定，请人工核对",
                detail={"checks": checks, "failed": failed, "tolerance": tol,
                        "system_limitation": True, "signals": mentioned},
                remediation="人工核对合同价税分离表；如确未载明，再要求补充",
            )
        reason = "未做价税分离：缺未税金额/税额/价税合计的拆分"
        if failed:
            reason += "；另发现 " + _failed_text(failed)
        res = make_result(
            rule, RuleStatus.VIOLATED, evidence=evi, reason=reason,
            detail={"checks": checks, "failed": failed, "tolerance": tol, "evidence_based": bool(failed)},
            remediation="补充含税单价/未税金额/增值税额/价税合计的价税分离表，并约定税率调整时未税价不变",
        )
        # 仅缺价税拆分表但无大小写/总额算术冲突时，降为中风险（不触发高危硬阻断，算术错配仍保持高危阻断）
        if not failed:
            res.severity = Severity.MEDIUM
        return res

    # 扫描件 OCR 价税表有明细行时逐行勾稽，不能只看跨行汇总后恰好相等的总数。
    items = a.line_items or [a]
    for i, item in enumerate(items):
        prefix = f"第{i + 1}行" if a.line_items else ""
        _chk(checks, f"{prefix}单价×数量≈价税合计",
             item.unit_price * item.qty if item.unit_price is not None and item.qty is not None else None,
             item.gross_amount, tol)
        _chk(checks, f"{prefix}未税+税额≈价税合计",
             item.net_amount + item.tax_amount if item.net_amount is not None and item.tax_amount is not None else None,
             item.gross_amount, tol)
        _chk(checks, f"{prefix}未税×税率≈税额",
             item.net_amount * item.tax_rate if item.net_amount is not None and item.tax_rate is not None else None,
             item.tax_amount, tol)
    line_grosses = [it.gross_amount for it in a.line_items]
    if len(line_grosses) > 1 and None not in line_grosses:
        _chk(checks, "各行含税总价合计≈价税合计", round(sum(line_grosses), 2), a.gross_amount, tol)
    if a.line_items and all(it.net_amount is None for it in a.line_items):
        _chk(checks, "未税+税额≈价税合计",
             a.net_amount + a.tax_amount if a.net_amount is not None and a.tax_amount is not None else None,
             a.gross_amount, tol)
        _chk(checks, "未税×税率≈税额",
             a.net_amount * a.tax_rate if a.net_amount is not None and a.tax_rate is not None else None,
             a.tax_amount, tol)

    failed = [c["项"] for c in checks if not c["通过"]]
    if failed:
        return make_result(
            rule, RuleStatus.VIOLATED, evidence=evi,
            reason="价税勾稽不一致：" + _failed_text(failed),
            detail={"checks": checks, "failed": failed, "tolerance": tol, "evidence_based": True},
            remediation="核对含税单价、数量、未税金额、税额、价税合计，使三向勾稽一致",
        )
    if not a.has_rate_adjust_clause:
        if a.rate_adjust_mode == "taxed_fixed":
            # 约定含税价固定，税率变动时由我方吸收，与内规“税率调整时未税价不变”相悖：仍判违反。
            res = make_result(
                rule, RuleStatus.VIOLATED, evidence=evi,
                reason="价税勾稽一致，但合同约定含税价不因税率调整而变，与“税率调整时未税价不变”的内规要求不符",
                detail={"checks": checks, "tolerance": tol, "rate_adjust_only": True,
                        "rate_adjust_mode": a.rate_adjust_mode},
                remediation="将“含税价不因税率调整而变”改为“税率调整时未税价不变、含税价按新税率相应调整”",
            )
            res.severity = Severity.LOW
            return res
        # 仅“没写/歧义”：未税、税额、含税已自洽，缺的只是一条补充约定，属提示项，
        # 走 advisory 机制（展示但不计入违规与门槛），整改建议照常给出。
        res = make_result(
            rule, RuleStatus.NEEDS_CONFIRM, evidence=evi,
            reason="价税勾稽一致，但未约定“税率调整时未税价不变”，建议补充（提示项，不计入违规）",
            detail={"checks": checks, "tolerance": tol, "rate_adjust_only": True,
                    "rate_adjust_mode": a.rate_adjust_mode, "advisory": True},
            remediation="增加“税率调整时未税价不变”条款",
        )
        res.severity = Severity.LOW
        return res
    return make_result(rule, RuleStatus.PASS, evidence=evi,
                       reason="价税三向勾稽一致且已约定税率调整规则",
                       detail={"checks": checks, "tolerance": tol})
