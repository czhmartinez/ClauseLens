"""表单 · 合同 · 附件三方对齐（对比规则 ①②④⑤⑥ 中表单参与的五条）。

表单值在友空间接入时按「字段编码 → 用途」对照表取出，存在 ``extracted_facts.form_fields``；
合同与附件的值复用附件核对已有的抽取（合同主体要素、采购字段、定标单与评审表附件）。
每条规则把各方取值并排列出：全部一致才算一致；某一方不同就点名哪一方；该有的一方没取到值标需确认。
纯代码比对，不调模型；每次读取按当前事实重算，不落库。
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.core.parsing.models import ExtractedFacts
from app.core.parsing.procurement import (
    _ocr_confusable_fold,
    _same_buyer_set,
    _split_companies,
    contract_procurement,
    norm,
    numeric,
    party_name,
)
from app.models import Contract, FormFieldMap

OK, MISMATCH, CONFIRM = "一致", "不一致", "需确认"

# 用途 → (对比规则编号, 名称, 合同侧采购字段)
ROLES: dict[str, tuple[str, str, str]] = {
    "contract_company": ("①", "买方主体", "buyer"),
    "supplier": ("②", "供应商", "supplier"),
    "contract_name": ("④", "合同名称", "contract_name"),
    "contract_no": ("⑤", "合同编号", "contract_no"),
    "contract_amount": ("⑥", "合同金额", "gross_amount"),
}
# 对比规则里定标单参与的三条：没有定标单附件时，这三条缺附件一方
_AWARD_ROLES = ("contract_company", "supplier", "contract_amount")
# 不参与三方对齐、只作信号的表单字段：「是否使用标准模板」→ 认定制式的信号之一
FLAG_ROLES: dict[str, str] = {"standard_flag": "是否使用制式范本"}


def form_value(raw) -> str | None:
    """表单存储值 → 用于比对的文字。参照档案存「名称##档案编号」，取名称。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if "##" in text:
        text = text.split("##", 1)[0].strip()
    return text or None


def standard_flag(db, raw: dict) -> dict | None:
    """表单里「是否使用制式范本」的取值：{value: 是|否, field}；没配对照或表单没这个字段返回 None。

    下拉框存的是选项编码，按对照表登记的「是」的编码判断；接口若直接给文字「是」也认。"""
    for m in db.execute(select(FormFieldMap).where(FormFieldMap.role == "standard_flag")).scalars():
        if m.column_code in raw:
            stored = form_value(raw[m.column_code])
            yes = stored is not None and (stored == (m.match_value or "") or stored == "是")
            return {"value": "是" if yes else "否", "field": m.field_name}
    return None


def capture(db, contract_id: int, raw: dict) -> dict:
    """按字段对照表从友空间表单原始数据取值，写回合同（同一张表单再次接入时以最新表单为准）。"""
    mapping = db.execute(select(FormFieldMap)).scalars().all()
    values = {}
    for m in mapping:
        if m.column_code in raw and m.role in ROLES:
            values[m.role] = {"value": form_value(raw[m.column_code]), "field": m.field_name, "code": m.column_code}
    flag = standard_flag(db, raw)
    if flag is not None:
        values["standard_flag"] = flag
    contract = db.execute(select(Contract).where(Contract.id == contract_id).with_for_update()
                          .execution_options(populate_existing=True)).scalar_one()
    facts = dict(contract.extracted_facts or {})
    facts["form_fields"] = values
    contract.extracted_facts = facts
    flag_modified(contract, "extracted_facts")
    db.commit()
    return values


def _fmt_amount(v) -> str | None:
    n = numeric(v)
    return f"{n:,.2f}" if n is not None else (str(v) if v not in (None, "") else None)


def _same(role: str, a: str, b: str, tol: Decimal) -> bool:
    if role == "contract_amount":
        na, nb = numeric(a), numeric(b)
        return na is not None and nb is not None and abs(na - nb) <= tol
    if role == "contract_company":
        return norm(party_name(a)) == norm(party_name(b)) or _same_buyer_set(a, b)
    return norm(a) == norm(b)


def _one_of_buyers(a: str, b: str) -> bool:
    """一方是另一方共同买方中的一部分（集采合同：表单只选一家合同公司）。"""
    sa, sb = ({norm(x) for x in _split_companies(v)} for v in (a, b))
    return bool(sa and sb) and sa != sb and (sa < sb or sb < sa)


def _party(side: str, source: str, value) -> dict:
    return {"side": side, "source": source, "value": value if value not in ("", None) else None}


def _attachment_parties(role: str, awards: list[tuple[str, dict]], review_forms: list[tuple[str, dict]],
                        award_amounts: list) -> list[dict]:
    out = []
    if role in ("contract_company", "supplier"):
        key, label = ("organization", "需求组织") if role == "contract_company" else ("supplier", "中标供应商")
        out += [_party("附件", f"「{name}」{label}", fields.get(key)) for name, fields in awards]
    if role == "contract_amount" and awards:
        known = [a for a in award_amounts if a is not None]
        total = _fmt_amount(sum(known, Decimal(0))) if len(known) == len(award_amounts) else None
        out.append(_party("附件", f"定标单合计（{len(awards)} 份）" if len(awards) > 1 else f"「{awards[0][0]}」中标含税金额",
                          total))
    # 评审表附件是补充来源，对比规则不要求它写全：写了才列入，没写不算缺
    review_key = ROLES[role][2]
    out += [_party("附件", f"「{name}」评审表", fields.get(review_key)) for name, fields in review_forms
            if fields.get(review_key)]
    return out


def _conclude(role: str, parties: list[dict], tol: Decimal) -> tuple[str, str]:
    present = [p for p in parties if p["value"] is not None]
    missing = [p["source"] for p in parties if p["value"] is None]
    if len(present) < 2:
        return CONFIRM, f"可比对的来源不足：{'、'.join(missing) or '无'}未取到，请核对。"
    groups: list[list[dict]] = []
    for p in present:
        g = next((g for g in groups if _same(role, g[0]["value"], p["value"], tol)), None)
        if g is None:
            groups.append([p])
        else:
            g.append(p)
    if len(groups) == 1:
        if missing:
            return CONFIRM, f"已取到的各方一致；{'、'.join(missing)}未取到，请核对。"
        return OK, "各方一致。"
    biggest = max(len(g) for g in groups)
    main = next(g for g in groups if len(g) == biggest) if [len(g) for g in groups].count(biggest) == 1 else None
    odd = [p for p in present if main is None or p not in main]
    detail = (f"{'、'.join(p['source'] for p in odd)}与其余各方不同。" if main is not None
              else "各方取值互不相同。")
    if role == "contract_amount" and main is not None:
        base = numeric(main[0]["value"])
        gaps = [abs(numeric(p["value"]) - base) for p in odd if numeric(p["value"]) is not None]
        if base is not None and gaps:
            detail += f"相差 {max(gaps):,.2f} 元。"
    if missing:
        detail += f"{'、'.join(missing)}未取到。"
    # 定标单的需求组织常写到工厂、分公司一级，与签约主体不同不直接判错（与定标单核对同一口径）
    if all(p["source"].endswith("需求组织") for p in odd):
        return CONFIRM, detail + "需求组织与签约主体表述不同，请确认是否等效。"
    # 集采合同多家共同买方，表单「合同公司」只能选其中一家：属于共同买方之一不判错，交人工确认
    if role == "contract_company" and main is not None and all(_one_of_buyers(p["value"], main[0]["value"]) for p in odd):
        return CONFIRM, detail + "合同有多家共同买方，该方只写了其中一家，请确认签约主体。"
    if role == "contract_no" and len({_ocr_confusable_fold(p["value"]) for p in present}) == 1:
        return CONFIRM, "各方只差 OCR 易混字符（I/1、O/0 等），请对照合同原件确认编号。"
    return MISMATCH, detail + "请核对。"


def align(contract: ExtractedFacts, awards: list[tuple[str, dict]], award_amounts: list,
          review_forms: list[tuple[str, dict]], tol: float) -> dict | None:
    """三方对齐结果；合同不是从友空间表单接入的（没有 ``form_fields``）时返回 None。

    ``awards`` / ``review_forms``：(文件名, 采购字段) 列表；``award_amounts``：各定标单含税金额（未识别为 None）。"""
    form = getattr(contract, "form_fields", None)
    if form is None:
        return None
    cf = contract_procurement(contract).get("fields", {})
    tolerance = Decimal(str(tol))
    rows = []
    for role, (no, label, contract_key) in ROLES.items():
        f = form.get(role) or {}
        contract_value = cf.get(contract_key)
        parties = [_party("表单", f"表单「{f.get('field') or label}」", f.get("value")),
                   _party("合同", "合同正文", _fmt_amount(contract_value) if role == "contract_amount" else contract_value),
                   *_attachment_parties(role, awards, review_forms, award_amounts)]
        if role == "contract_amount":
            parties[0]["value"] = _fmt_amount(parties[0]["value"])
        # ①②⑥ 对比规则要求有定标单一方；没有任何附件提供该项时标缺，不算通过
        if role in _AWARD_ROLES and not any(p["side"] == "附件" for p in parties):
            parties.append(_party("附件", "定标单", None))
        status, detail = _conclude(role, parties, tolerance)
        rows.append({"rule": no, "key": role, "label": label, "parties": parties, "status": status, "detail": detail})
    statuses = {r["status"] for r in rows}
    return {"status": MISMATCH if MISMATCH in statuses else CONFIRM if CONFIRM in statuses else OK, "rows": rows}
