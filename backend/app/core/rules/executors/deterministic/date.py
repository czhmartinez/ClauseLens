"""签订日期合理性（确定性）。纯日期算术，禁用大模型。"""
from __future__ import annotations

import re
from datetime import date as _date, datetime

from app.core.rules.enums import RuleStatus, Severity
from app.core.rules.executors.base import make_result
from app.core.time_display import SHANGHAI


def _sign_date_from_ocr(facts, sign: _date) -> bool:
    """签署日期是否取自 OCR 识别：整份为扫描件（正文即 OCR），或图片 OCR 文本里出现了该日期。
    OCR 数字易错（3/8、1/7），日期又直接决定年份与时效判断，来自 OCR 的一律请人对照原件。"""
    if getattr(facts, "scanned_pdf_ocr", False):
        return True
    pat = re.compile(rf"{sign.year}\s*[年\-./]\s*0?{sign.month}\s*[月\-./]\s*0?{sign.day}")
    return any(pat.search(str(t or "")) for t in (getattr(facts, "ocr_texts", None) or []))


def judge(rule, facts, settings, today: _date | None = None):
    sign = facts.sign_date
    if sign is None:
        return make_result(rule, RuleStatus.NEEDS_CONFIRM, reason="未抽到签订日期，需人工确认")

    ref = today or datetime.now(SHANGHAI).date()
    expire = facts.expire_date
    detail = {
        "sign_date": sign.isoformat(),
        "expire_date": expire.isoformat() if expire else None,
        "ref_year": ref.year, "ref_month": ref.month,
        "tolerance_months": settings.date_tolerance_months,
    }

    if expire and sign > expire:
        return make_result(
            rule, RuleStatus.VIOLATED,
            evidence=f"签订日期={sign.isoformat()} 到期日={expire.isoformat()}",
            reason="倒签：签订日期晚于合同到期日", detail=detail,
            remediation="更正签订日期，禁止倒签过期合同",
        )

    year_ok = sign.year == ref.year
    if not year_ok:
        if ref.month == 1 and sign.year == ref.year - 1 and sign.month == 12:
            year_ok = True
        elif ref.month == 12 and sign.year == ref.year + 1 and sign.month == 1:
            year_ok = True
    from_ocr = _sign_date_from_ocr(facts, sign)
    reasons: list[str] = []
    if not year_ok:
        # 跨年长协、历史合同补审、识别误差都会让年份对不上，本身不足以认定违规：交人确认
        reasons.append(f"签署年份与审批年份不一致，请核对是否为跨年长协/历史合同补审或识别误差"
                       f"（签订日期年份 {sign.year}，审批年份 {ref.year}）")
    if from_ocr:
        reasons.append("签署日期来自 OCR 识别，可能存在识别误差，请对照原件核对")
    if reasons:
        detail["from_ocr"] = from_ocr
        res = make_result(
            rule, RuleStatus.NEEDS_CONFIRM, evidence=f"签订日期={sign.isoformat()}",
            reason="；".join(reasons), detail=detail, remediation="核对签订日期，使其与审批期间一致",
        )
        res.severity = Severity.MEDIUM
        return res
    return make_result(rule, RuleStatus.PASS, evidence=f"签订日期={sign.isoformat()}",
                       reason="签订日期合理（年份匹配、未倒签）", detail=detail)
