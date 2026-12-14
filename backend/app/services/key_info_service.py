"""关键信息提炼（审批填报场景）：确定性要素优先 + LLM 补缺 → 审批关键信息表 + 审批摘要。

边界（四条红线）：
- 红线1（确定性优先）：主体/金额/税率/日期/份数/保证金等要素**权威来自 ExtractedFacts**
  （接入热路径已抽取、判定由确定性执行器做）；本服务只用这些已抽取值，LLM 补抽的值
  **代码层强制不得覆盖**确定性要素，且标 source="llm" 待人工核对。
- 红线2（涉密走合规端点）：LLM 调用经 ``select_provider(sensitivity)``，涉密/海外敏感/
  含商业秘密由路由硬约束走合规端点，本服务不选模型。
- 红线3（不编造）：LLM prompt 显式要求缺值填 "" 严禁编造；LLM 失败/输出非法 JSON →
  诚实降级（仅确定性要素 + meta.note 说明），绝不静默编造字段值。

数据落点：结果写回 ``Contract.extracted_facts``（JSONType，无 schema 迁移）的
``approval_fields`` / ``summary`` / ``key_info_meta`` 三个 key；人工修订字段 source=="manual"，
refresh 重算时不覆盖（人工修订优先）。
"""
from __future__ import annotations

from app.request_tracing import traced

import logging
import re
from decimal import Decimal

from app.core.llm.router import Sensitivity
from app.core.parsing.extractor import _loads_json
from app.core.parsing.models import ExtractedFacts
from app.core.rules.ctype_match import load_ctype_index

log = logging.getLogger(__name__)

# ---------- 审批关键字段 schema（按 ctype 族） ----------
_COMMON: list[dict] = [
    {"key": "contract_name", "label": "合同名称", "hint": "合同标题/文件名"},
    {"key": "our_party", "label": "我方主体", "hint": "本组织侧签约主体全称"},
    {"key": "counterparty", "label": "对方主体", "hint": "对方签约主体全称"},
    {"key": "amount", "label": "合同金额（价税合计）", "hint": "含税总价，单位元"},
    {"key": "tax_rate", "label": "税率", "hint": "如 13%"},
    {"key": "payment_terms", "label": "付款方式与节点", "hint": "如：预付30% + 货到票到30日付清"},
    {"key": "performance_period", "label": "履约期限", "hint": "合同期限/有效期"},
    {"key": "sign_date", "label": "签订日期", "hint": "YYYY-MM-DD"},
    {"key": "deposit", "label": "保证金", "hint": "比例或金额"},
    {"key": "liability_brief", "label": "违约责任要点", "hint": "违约金比例/责任上限等一句话"},
    {"key": "dispute_resolution", "label": "争议解决方式", "hint": "诉讼（管辖法院）或仲裁（仲裁委）"},
    {"key": "ctype", "label": "合同类型", "hint": "17 集内规分类"},
]
_PROCUREMENT: list[dict] = [
    {"key": "subject_matter", "label": "标的物料", "hint": "采购标的名称/规格"},
    {"key": "quantity", "label": "数量", "hint": "含单位"},
    {"key": "unit_price", "label": "单价", "hint": "含税单价，单位元"},
    {"key": "delivery_period", "label": "交付期", "hint": "交货时间/批次"},
    {"key": "quality_standard", "label": "质量标准", "hint": "国标/行标/双方约定"},
]
_SALES: list[dict] = [
    {"key": "delivery_method", "label": "交付方式", "hint": "自提/送货/代办运输等"},
    {"key": "acceptance_standard", "label": "验收标准", "hint": "验收方法/异议期"},
    {"key": "payment_collection", "label": "回款节点", "hint": "赊销账期/回款安排"},
]
_EXPORT: list[dict] = [
    {"key": "trade_term", "label": "贸易术语", "hint": "FOB/CIF/EXW 等 Incoterms"},
    {"key": "settlement_currency", "label": "结算币种", "hint": "USD/EUR/CNY 等"},
    {"key": "payment_method", "label": "支付方式", "hint": "LC/TT/OA 等"},
    {"key": "shipment_port", "label": "装运港", "hint": "起运港口"},
]

APPROVAL_FIELD_SCHEMAS: dict[str, list[dict]] = {
    "general": _COMMON,
    "procurement": _COMMON + _PROCUREMENT,
    "sales": _COMMON + _SALES,
    "export": _COMMON + _EXPORT,
}

# 确定性要素（ExtractedFacts 权威值）→ 审批字段 key。LLM 对这些 key 的输出一律被覆盖回权威值。
REGEX_KEYS: frozenset[str] = frozenset({
    "contract_name", "our_party", "counterparty", "amount", "tax_rate",
    "sign_date", "deposit", "ctype", "quantity", "unit_price",
})


@traced
def family_for_ctype(ctype: str | None) -> str:
    """ctype → 审批字段族，已登记类型以类型索引为准。"""
    c = (ctype or "").strip()
    if not c:
        return "general"
    index = load_ctype_index()
    if c in index["ambiguous"]:
        return "general"
    category = index["unambiguous"].get(c)
    if category:
        if c == "固定资产":
            return "procurement"
        return {"cat01": "procurement", "cat02": "procurement", "cat03": "procurement",
                "cat07": "sales", "cat12": "export"}.get(category, "general")
    if "出口" in c or "外贸" in c:
        return "export"
    if "采购" in c or "原料" in c:
        return "procurement"
    if "销售" in c:
        return "sales"
    return "general"


# ---------- 审批摘要（纯代码组装，不编造） ----------
def _fmt_amount(v) -> str:
    return f"{v:,.2f}" if isinstance(v, (int, float)) else str(v)


def _summary_money(value: str, currency: str = "") -> str:
    """只格式化完整的数值金额；范围、暂估说明和已有外币写法保留原意。"""
    match = re.fullmatch(r"(人民币|[¥￥])?\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(万元|元)?", value)
    if not match:
        return value
    number = Decimal(match[2].replace(",", ""))
    precision = max(2, -number.as_tuple().exponent)
    unit = match[3] or ("元" if match[1] else currency or "元")
    return f"{number:,.{precision}f} {unit}"


def _summary_quantity(value: str) -> str:
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*([^\d\s.,，。至~～—-]*)", value)
    if not match:
        return value
    number = format(Decimal(match[1]), "f")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return number + match[2]


@traced
def build_summary(
    fields: list[dict],
    *,
    ctype: str | None = None,
    filename: str | None = None,
    family: str | None = None,
    facts: ExtractedFacts | None = None,
) -> str:
    """从**最终审批字段值**组装摘要：确定性抽取 + AI 补抽 + 人工修订都算数。

    分段边界由业务字段决定，保留字段内部的完整条件与标点。
    ``facts`` 仅补字段表没有的签约截止和份数，不覆盖最终字段。
    """
    val = {f.get("key"): re.sub(r"\s+", " ", f.get("value") or "").strip(" 。；;") for f in fields}
    fam = family or family_for_ctype(ctype)
    paragraphs: list[str] = []

    def add(label: str, value: str):
        if value:
            ending = "" if value.endswith(("。", "！", "？", ".", "!", "?")) else "。"
            paragraphs.append(f"{label}：{value}{ending}")

    ours, other = val.get("our_party"), val.get("counterparty")
    if ours and other:
        add("签约主体", f"我方：{ours}；对方：{other}")
    elif ours or other:
        add("签约主体", f"{'我方：' + ours if ours else '对方：' + other}（仅识别到一方，请核对）")
    if fam == "procurement":
        items = [val["subject_matter"]] if val.get("subject_matter") else []
        if val.get("quantity"):
            items.append(f"数量：{_summary_quantity(val['quantity'])}")
        add("采购标的", "；".join(items))

    money: list[str] = []
    if val.get("amount"):
        money.append(f"价税合计：{_summary_money(val['amount'], val.get('settlement_currency', ''))}")
    if val.get("tax_rate"):
        money.append(f"税率：{val['tax_rate']}")
    if fam == "procurement" and val.get("unit_price"):
        money.append(f"单价：{_summary_money(val['unit_price'], val.get('settlement_currency', ''))}")
    if val.get("settlement_currency"):
        money.append(f"结算币种：{val['settlement_currency']}")
    add("金额与税务", "；".join(money))

    if fam == "export":
        for key, label in (("trade_term", "贸易术语"), ("payment_method", "支付方式"), ("shipment_port", "装运港")):
            add(label, val.get(key, ""))
    for key, label in (
        ("delivery_period", "交付安排"), ("delivery_method", "交付方式"),
        ("performance_period", "履约期限"), ("payment_terms", "付款约定"),
        ("payment_collection", "回款安排"), ("acceptance_standard", "验收标准"),
        ("quality_standard", "质量标准"), ("deposit", "保证金"),
        ("liability_brief", "违约责任"), ("dispute_resolution", "争议解决"),
    ):
        add(label, val.get(key, ""))
    if facts is not None:
        from app.services.context_inject import get_signing_deadline

        dl = get_signing_deadline(facts)
        if dl:
            seg = f"须在 {dl['date']} 前谈成"
            days = dl.get("days_left")
            if days is not None:
                seg += f"（{'已过截止' if days < 0 else f'距今 {days} 天'}）"
            add("签约截止", seg)
        if facts.copies and facts.copies.total_copies:
            seg = f"合同一式 {facts.copies.total_copies} 份"
            if facts.copies.party_copies:
                holding = facts.copies.party_copies
                prefix = "" if re.search(r"[甲乙丙丁戊]方|买方|卖方|需方|供方|各执|各持", holding) else "双方各执 "
                seg += f"（{prefix}{holding}）"
            add("合同份数", seg)

    if not paragraphs:
        return "未抽取到可汇总的合同要素，请人工阅读原文填写审批信息。"
    name = val.get("contract_name") or filename or ""
    name = re.sub(r"\.(?:pdf|docx?|xlsx?|txt|rtf)$", "", name, flags=re.I)
    head_text = f"《{name.removeprefix('《').removesuffix('》')}》" if name else "本合同"
    ctype = val.get("ctype") or ctype
    if ctype:
        head_text += f"（{ctype}）"
    return "\n\n".join([head_text, *paragraphs])


# ---------- 确定性要素 → 审批字段值 ----------
def _fmt_pct(v: float | None) -> str:
    if v is None:
        return ""
    return f"{v:.0%}" if v == int(v * 100) / 100 else f"{v:.1%}"


def _base_role(role: str | None) -> str:
    """「买方三」「买方（需方）」→「买方」。"""
    r = re.sub(r"[\s　]|[（(][^）)]*[）)]", "", role or "")
    return re.sub(r"[一二三四五六七八九十0-9]+$", "", r)


@traced
def regex_field_values(facts: ExtractedFacts, *, ctype: str | None, filename: str | None) -> dict[str, str]:
    """从已抽取要素映射审批字段权威值（只给有值的字段；缺值留空由 LLM/人工补）。"""
    out: dict[str, str] = {}
    title = ((facts.procurement or {}).get("fields") or {}).get("contract_name")
    if title or filename:
        out["contract_name"] = title or filename
    parties = [p for p in facts.parties if p.name]
    # 多买方集采合同里「田东百矿三田碳素」「重庆锦旗碳素」等子公司名称不含「本组织」：
    # 与含「本组织」主体同一角色（买方一…买方十）的都算我方。
    our_roles = {_base_role(p.role) for p in parties if "本组织" in p.name and _base_role(p.role)}
    ours = [p for p in parties if "本组织" in p.name or _base_role(p.role) in our_roles]
    others = [p for p in parties if p not in ours]
    if ours:
        out["our_party"] = "、".join(p.name for p in ours if p.name)
    if others:
        out["counterparty"] = "、".join(p.name for p in others if p.name)
    a = facts.amounts
    if a is not None:
        if a.gross_amount is not None:
            out["amount"] = _fmt_amount(a.gross_amount)
        if a.tax_rate is not None:
            out["tax_rate"] = _fmt_pct(a.tax_rate)
        if a.qty is not None:
            out["quantity"] = _fmt_amount(a.qty)
        if a.unit_price is not None:
            out["unit_price"] = _fmt_amount(a.unit_price)
    if facts.sign_date:
        out["sign_date"] = facts.sign_date.isoformat()
    if facts.deposit_ratio is not None:
        out["deposit"] = _fmt_pct(facts.deposit_ratio)
    if ctype:
        out["ctype"] = ctype
    return out


# ---------- LLM 补缺（只补正则抽不出的字段；红线2 经路由；红线3 严禁编造） ----------
_PROMPT_HEAD = (
    "你是严谨的合同关键信息抽取器，服务于企业内部合同审批填报。从下面的合同内容中，"
    "按给定字段清单逐项抽取**原文值**。严格规则：\n"
    "1. 只填合同中确实出现的内容；合同未提及/无法确定的字段填 \"\"（空字符串），**严禁编造、推测、补全**。\n"
    "2. 每个字段值尽量简短（一两句话内），可摘取原文关键短语。\n"
    "3. 严格只输出 JSON 对象：{字段key: \"值\"}，不要输出任何解释、注释或 markdown 围栏。\n\n"
)


def _llm_chat(prompt: str, sensitivity: Sensitivity) -> str:
    """经统一路由及脱敏出口调用；协议兼容和重试由 LLM 客户端处理。"""
    from app.core.llm import provider_store
    from app.core.llm.outbound import prepare_outbound
    from app.core.llm.router import select_provider

    _, provider = select_provider(sensitivity)  # 守护闸：涉密/海外敏感→合规端点，否则 RoutingViolation
    outbound = prepare_outbound(sensitivity, provider, body=prompt)
    client = provider_store.client_for(provider)
    out = client.chat([{"role": "user", "content": outbound.send_text}], json_mode=True)
    return outbound.restore(out)


@traced
def llm_fill_approval_fields(*, ctype: str | None, facts: ExtractedFacts, full_text: str,
                             sensitivity: Sensitivity = Sensitivity.GENERAL,
                             filename: str | None = None,
                             chat=None,
                             keep_manual: list[dict] | None = None) -> dict:
    """提炼审批关键字段：确定性要素权威优先填入，LLM 只补缺（且不得覆盖权威值）。

    ``chat`` 注入点（测试 stub）：callable(prompt: str) -> str；None 走 select_provider+LLMClient。
    ``keep_manual``：已有人工修订字段（refresh 重算时保留 manual 值不被重算覆盖）。
    """
    family = family_for_ctype(ctype)
    schema = APPROVAL_FIELD_SCHEMAS[family]
    regex_vals = regex_field_values(facts, ctype=ctype, filename=filename)

    llm_vals: dict[str, str] = {}
    llm_used = False
    note = ""
    if (full_text or "").strip():
        field_list = "\n".join(f"- {f['key']}（{f['label']}）：{f['hint']}" for f in schema)
        prompt = (_PROMPT_HEAD + f"【字段清单】\n{field_list}\n\n【合同内容】\n{full_text}")
        try:
            call = chat if chat is not None else (lambda p: _llm_chat(p, sensitivity))
            data = _loads_json(call(prompt))
            llm_used = True
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, str) and v.strip():
                        llm_vals[k] = v.strip()
                    elif isinstance(v, (int, float)) and not isinstance(v, bool):
                        llm_vals[k] = str(v)
        except Exception as exc:  # noqa: BLE001 - LLM 失败诚实降级（红线3 不编造）
            log.warning("审批关键信息 LLM 补抽失败（降级为仅确定性要素）：%s", exc)
            note = "LLM 补抽不可用，仅确定性要素；付款方式/违约责任等着字段请人工填写。"
    else:
        note = "合同正文为空，仅确定性要素可用。"

    manual_by_key = {f.get("key"): f for f in (keep_manual or []) if f.get("source") == "manual"}

    fields: list[dict] = []
    for fdef in schema:
        key = fdef["key"]
        manual = manual_by_key.get(key)
        if manual is not None:
            # 人工修订优先：refresh 重算不覆盖（审计口径：人工确认为准）
            fields.append({"key": key, "label": fdef["label"],
                           "value": manual.get("value", ""), "source": "manual",
                           "missing": not bool((manual.get("value") or "").strip())})
            continue
        if regex_vals.get(key):
            fields.append({"key": key, "label": fdef["label"], "value": regex_vals[key],
                           "source": "regex", "missing": False})
            continue
        if llm_vals.get(key):
            fields.append({"key": key, "label": fdef["label"], "value": llm_vals[key],
                           "source": "llm", "missing": False})
            continue
        fields.append({"key": key, "label": fdef["label"], "value": "",
                       "source": "none", "missing": True})

    summary = build_summary(fields, ctype=ctype, filename=filename, family=family, facts=facts)
    return {
        "fields": fields,
        "summary": summary,
        "meta": {"ctype": ctype, "family": family, "llm_used": llm_used, "note": note},
    }


# ---------- 填报文本（复制到 OA/友空间审批单的纯文本格式） ----------
@traced
def format_approval_text(payload: dict) -> str:
    """把提炼结果格式化成填报文本：`【合同名称】XXX\\n【我方主体】…` + 摘要。"""
    lines = [f"【{f['label']}】{(f.get('value') or '').strip() or '（未填写）'}"
             for f in payload.get("fields", [])]
    summary = (payload.get("summary") or "").strip()
    if summary:
        lines.append("")
        lines.append(f"【审批摘要】{summary}")
    return "\n".join(lines)
