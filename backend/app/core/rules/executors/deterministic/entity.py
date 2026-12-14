"""主体信息完整性（确定性）。字段存在性校验，禁用大模型。"""
from __future__ import annotations

import re

from app.core.parsing.party_direction import BUYER, SELLER, resolve_party_direction
from app.core.rules.enums import RuleStatus, Severity
from app.core.rules.executors.base import make_result

_LABEL2ATTR = {
    "名称": "name", "统一社会信用代码": "tax_id", "纳税人识别号": "tax_id", "税号": "tax_id",
    "地址": "address", "住所": "address", "开户行": "bank", "账号": "account", "银行账号": "account",
    "法定代表人": "legal_rep", "联系方式": "contact", "联系电话": "contact",
}
_DEFAULT_LABELS = ["名称", "统一社会信用代码", "地址", "开户行", "账号", "法定代表人"]
# 按收付款角色区分必填字段（R-06）：收款方要能收款（开户行/账号），付款方要能开票（地址）。
# 规则 check_params.required_by_role 可覆盖（规则即数据）；方向不明时退回全字段。
_REQUIRED_BY_ROLE = {
    SELLER: ["名称", "统一社会信用代码", "法定代表人", "开户行", "账号"],   # 卖方=收款方
    BUYER: ["名称", "统一社会信用代码", "地址", "法定代表人"],            # 买方=付款方
}
_ROLE_ZH = {SELLER: "收款方", BUYER: "付款方"}

# GB 32100-2015 统一社会信用代码：18 位，字符集不含 I、O、S、V、Z，第 18 位为前 17 位的加权校验码。
_USCC_CHARS = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_USCC_WEIGHTS = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]


def _uscc_valid(code: str) -> bool:
    c = re.sub(r"\s", "", code).upper()
    if len(c) != 18 or any(ch not in _USCC_CHARS for ch in c):
        return False
    check = (31 - sum(_USCC_CHARS.index(ch) * w for ch, w in zip(c[:17], _USCC_WEIGHTS)) % 31) % 31
    return c[17] == _USCC_CHARS[check]


def judge(rule, facts, settings=None, full_text: str = ""):
    params = rule.check_params or {}
    required = params.get("required_fields") or _DEFAULT_LABELS
    by_role = {**_REQUIRED_BY_ROLE, **(params.get("required_by_role") or {})}
    if not facts.parties:
        return make_result(rule, RuleStatus.NEEDS_CONFIRM, reason="未抽到合同主体，需人工确认")

    direction = resolve_party_direction(facts, full_text or getattr(facts, "full_text", "") or "")
    allow_handler = "法定代表人/经办人" in (getattr(rule, "condition", None) or "")
    undetermined = False
    missing_map: dict[str, list[str]] = {}
    # 位数或校验位不对多半是扫描件识别错（盖章遮挡、多认一位），也可能原文就写错，两种都要对照原件
    bad_codes: dict[str, str] = {}
    for idx, p in enumerate(facts.parties):
        # 英文/涉外主体（_extract_en_parties 兜底抽的，name 为拉丁字母）：中文法定字段
        # （统一社会信用代码/法定代表人/开户行等）在英文合同无对应表述，缺属"未载明"不判违反；
        # 有名称即满足该方主体识别，其余按"涉外主体另行核验"提示。
        if p.name and not re.search(r"[一-鿿]", p.name):
            continue
        if p.tax_id and not _uscc_valid(p.tax_id):
            bad_codes[p.role or p.name or "未知方"] = p.tax_id
        trade = direction.trade_roles[idx] if idx < len(direction.trade_roles) else None
        if trade is None:
            undetermined = True
        need = by_role[trade] if trade in by_role else required
        miss = []
        for lab in need:
            attr = _LABEL2ATTR.get(lab)
            if not attr:
                continue
            has_val = bool(getattr(p, attr, None)) or (lab == "法定代表人" and allow_handler and bool(getattr(p, "handler", None)))
            if not has_val:
                miss.append(lab)
        if miss:
            key = p.role or p.name or "未知方"
            missing_map[f"{key}（{_ROLE_ZH[trade]}）" if trade in _ROLE_ZH else key] = miss

    # 仅"名称"缺失 = 实质违反（连主体名都没抽到，无法识别当事方）；其余字段
    # （税号/地址/法定代表人/开户行/账号）缺失属"未载明"——金标准/简化合同常只写公司名，
    # 缺这些不等于主体不全，不判违反，降级提示补全（阈值终值待归口确认，见开放问题②；
    # 不擅改 required_fields 数据）。
    no_name = {k: v for k, v in missing_map.items() if "名称" in v}
    if no_name:
        return make_result(
            rule, RuleStatus.VIOLATED,
            evidence="; ".join(f"{k}缺[{','.join(v)}]" for k, v in no_name.items()),
            reason="未识别到主体名称，无法确认当事方",
            detail={"missing": no_name, "required": required},
            remediation="补全各方主体名称",
        )
    if missing_map or bad_codes:
        reasons, evidence, remediation = [], [], []
        if missing_map:
            single_party_note = "仅识别到单方主体（缺少交易对手方）；且" if len(facts.parties) < 2 else ""
            dir_note = "；未能识别收付款方向，按全字段核对" if undetermined else ""
            reasons.append(f"{single_party_note}主体名称已识别，其余法定字段未载明，按收付款角色核对"
                           f"（收款方须含开户行及账号，付款方须含地址）{dir_note}")
            evidence += [f"{k}缺[{','.join(v)}]" for k, v in missing_map.items()]
            remediation.append("收款方补全税号/法定代表人/开户行/账号；付款方补全税号/地址/法定代表人")
        if bad_codes:
            reasons.append("统一社会信用代码位数或校验位不符合国家标准（应为 18 位），可能是扫描识别错误，请核对原件")
            evidence += [f"{k}信用代码「{v}」校验不通过" for k, v in bad_codes.items()]
            remediation.append("对照原件核对并更正信用代码")
        res = make_result(
            rule, RuleStatus.NEEDS_CONFIRM,
            evidence="; ".join(evidence),
            reason="；".join(reasons),
            detail={"missing": missing_map, "invalid_credit_codes": bad_codes, "required": required,
                    "party_count": len(facts.parties),
                    "direction_basis": direction.basis, "direction_undetermined": undetermined},
            remediation="；".join(remediation),
        )
        # 字段缺失属“未载明待补全”，不是实质违法：高危降为中危，避免占用高危阻断位
        if res.severity == Severity.HIGH:
            res.severity = Severity.MEDIUM
        return res
    if len(facts.parties) < 2:
        return make_result(
            rule, RuleStatus.NEEDS_CONFIRM,
            evidence="; ".join(p.role or p.name or "未知方" for p in facts.parties),
            reason="仅识别到单方主体（缺少交易对手方名称），需人工核对合同是否漏列相对方或属表格版式未识别",
            detail={"required": required, "parties": [p.role or p.name for p in facts.parties], "party_count": len(facts.parties)},
            remediation="核对并补全甲乙双方完整主体名称及基础信息",
        )
    foreign = [p for p in facts.parties if p.name and not re.search(r"[一-鿿]", p.name)]
    if foreign and not missing_map:
        # 纯英文/涉外主体：名称齐全即通过，但提示中文法定字段另行核验（不判违反、不算"齐全"）。
        return make_result(rule, RuleStatus.PASS,
                           reason="涉外主体名称齐全；英文合同无中文法定字段（税号/法定代表人）表述，另行核验",
                           detail={"required": required, "foreign_parties": [p.name for p in foreign]})
    return make_result(rule, RuleStatus.PASS, reason="各方主体信息齐全",
                       detail={"required": required, "parties": [p.role or p.name for p in facts.parties]})
