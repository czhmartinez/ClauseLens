from __future__ import annotations

import re

from app.core.parsing.payment_plan import extract_payment_plan
from app.core.parsing.text_normalize import normalize_text

_LIABILITY = re.compile(r"违约|逾期|赔偿|罚款|滞纳|损失|诉讼费|仲裁费|廉政|退货|退还|退款")
_TAX_RATE = re.compile(r"税率\s*(?:为|是|[:：])?\s*(\d+(?:\.\d+)?)\s*[%％]|(\d+(?:\.\d+)?)\s*[%％]\s*(?:的)?\s*增值税|增值税(?:专用|普通)?发票\s*[（(]\s*(\d+(?:\.\d+)?)\s*[%％]\s*[）)]")
_EXCEPTION = re.compile(r"发票[^，,。；;]*(?:遗失|丢失|补办|作废)")
_NEGATED_PREPAY = re.compile(r"(?:不采用|不实行|不适用|不存在|禁止|取消|无需|不得|不予|不|非)\s*(?:全额)?预付")


def _financial_sentences(text: str) -> list[str]:
    sentences = []
    for sentence in re.findall(r"[^。；;\n]+[。；;]?", normalize_text(text, merge_wrapped=True)):
        kept = ""
        for clause in re.findall(r"[^，,、]+[，,、]?", sentence):
            deduction = re.search(r"扣除|抵扣|扣抵", clause) and not re.search(r"质保金|质量保证金|尾款|余款|可供抵扣", clause)
            contact = re.search(r"(?:付款|开票)(?:或开票)?信息", clause)
            if deduction or contact or _LIABILITY.search(clause) or _EXCEPTION.search(clause) or _NEGATED_PREPAY.search(clause):
                if kept.strip():
                    sentences.append(kept.strip().rstrip("，,、"))
                kept = ""
            else:
                kept += clause
        if kept.strip():
            sentences.append(kept.strip())
    return sentences


def _template_text(mode: str, payment: list[str], invoice: list[str],
                   settlement: list[str], rates: set[float]) -> str:
    def join(parts: list[str]) -> str:
        cleaned = []
        for part in parts:
            part = re.sub(r"^(?:注[:：]\s*)?[①②③④⑤⑥⑦⑧⑨⑩]\s*", "", part.strip())
            part = re.sub(r"^(?:\d+(?:\.\d+)*[、.．]?\s*)?(?:结算依据|付款方式|付款约定|发票约定|开票要求)\s*[:：]\s*", "", part.strip())
            part = part.strip(" ，,。；;\n")
            if part and part not in cleaned:
                cleaned.append(part)
        return "。".join(cleaned)

    terms = list(dict.fromkeys([*payment, *invoice]))
    first, second = [], []
    if mode == "postpaid":
        # 同一句中的结算依据与付款条件分别进入模板两项，避免丢条件或重复引用。
        for sentence in settlement:
            first.extend(re.findall(r"[^，,。；;]*(?:数量|验收清单|到货清单|入库单)[^。；;]*?结算", sentence))
        for sentence in terms:
            for clause in first:
                sentence = sentence.replace(clause, "", 1)
            if sentence.strip(" ，,。；;"):
                second.append(sentence)
    else:
        for sentence in terms:
            # 预付款与开票要求可能以逗号相连；开票的收款起算条件须一并保留。
            clauses = re.split(r"(?<=[，,])(?=(?:卖方|乙方|供方|供应商)[^。；;，,]*?(?:开具|开票))", sentence)
            for clause in clauses:
                (second if "发票" in clause else first).append(clause)

    # 独立价格条款中的税率填入发票要求，原文证据仍保留完整价格句。
    if len(rates) == 1:
        rate = next(iter(rates))
        second = [s.replace("增值税专用发票", f"税率{rate:g}%的增值税专用发票")
                  if "增值税专用发票" in s and not _TAX_RATE.search(s) else s for s in second]
    if mode == "postpaid":
        a = "结算依据：" + (join(first) or "【待确认：合同未识别到按数量结算的依据】")
        b = "付款方式：" + (join(second) or "【待确认：合同未识别到付款约定】")
    else:
        a = "付款方式：" + (join(first) or "【待确认：合同未识别到预付款约定】")
        b = join(second) or "【待确认：合同未识别到开票约定】"
    return f"1、{a}；\n2、{b}。"


def build_financial_opinion(text: str) -> dict:
    # 财务模板只组织合同事实；缺项不能用模板示例中的税率与期限补齐。
    sentences = _financial_sentences(text or "")
    payment = [s for s in sentences if re.search(r"付款|支付|预付|付清|付\s*\d|货款|电汇|承兑|尾款|余款|质保金|质量保证金", s)
               and not re.search(r"(?:合同价格|合同总价|价款)(?:包括|包含)[^。；;]*(?:无需|不再)另行支付", s)]
    invoice = [s for s in sentences if "发票" in s]
    tax = [s for s in sentences if _TAX_RATE.search(s)]
    settlement = [s for s in sentences if "结算" in s and re.search(r"数量|验收清单|到货清单|入库单", s)]
    pay_text = "；".join(payment)
    # 「付清全款…发货」是备件预付款合同范本的写法，没有「预付」二字，同样是全额预付
    prepaid = bool(re.search(r"全额预付|预付(?:全部|全额|100\s*%)(?:合同)?(?:金额|货款)?|预付合同金额(?:的)?100\s*%"
                             r"|付清全款[^。；;\n]{0,10}发货", pay_text))
    # 税率不能被同句的“收到货款”等文字误识别为分期付款比例。
    plan = extract_payment_plan(_TAX_RATE.sub("", pay_text)) or {}
    ratios = [r["ratio"] for r in plan.get("ratios", [])]
    ratios += [float(n) for n in re.findall(r"(?:预付|首付|支付|付款|付)(?:合同金额|合同价款|合同总价|货款|款项)?(?:的)?\s*(\d+(?:\.\d+)?)\s*[%％]", pay_text)]
    partial = (any(0 < n < 100 for n in ratios) or (plan.get("declared_count") or 0) > 1
               or bool(re.search(r"(?:预留|保留|留存|作为)[^。；;]{0,12}(?:质保金|质量保证金)|分期支付|余款|尾款", pay_text)))
    postpaid = bool(re.search(r"(?:到货|到达|验收|发票)[^。；;\n]{0,160}(?:后|之日起)[^。；;\n]{0,60}(?:支付|付款|付清|付全部|付货款|付\s*\d)", pay_text))
    mode = "other" if partial or (prepaid and postpaid) else "prepaid" if prepaid else "postpaid" if postpaid else "other"
    missing = []
    if mode == "other":
        missing.append("付款安排不属于全额预付款或一次性后付款，请财务确认适用意见。")
    if not payment:
        missing.append("未识别到付款条款。")
    if not invoice:
        missing.append("未识别到发票条款。")
    rates = {float(next(g for g in m.groups() if g is not None)) for s in tax for m in _TAX_RATE.finditer(s)}
    if not rates:
        missing.append("合同未识别到明确税率。")
    elif len(rates) > 1:
        missing.append("合同出现多个税率，请确认本次付款适用税率。")
    if invoice and not any("增值税专用发票" in s for s in invoice):
        missing.append("发票类型与财务模板要求的增值税专用发票不一致或未写明。")
    if mode == "prepaid" and invoice and not re.search(r"[\d一二三四五六七八九十]+\s*(?:个工作日|工作日|日|天)", "".join(invoice)):
        missing.append("发票条款未识别到开票期限。")
    if mode == "postpaid":
        if not settlement:
            missing.append("未识别到按数量结算的依据。")
        if not re.search(r"[\d一二三四五六七八九十]+\s*(?:个工作日|工作日|日|天)", pay_text):
            missing.append("付款条款未识别到付款期限。")
    sections = []
    settlement_only = [s for s in settlement if s not in payment]
    if mode == "postpaid" and settlement_only:
        sections.append("结算依据：" + " ".join(settlement_only))
    if payment:
        sections.append("付款约定：" + " ".join(payment))
    invoice_only = [s for s in invoice if s not in payment]
    if invoice_only:
        sections.append("发票约定：" + " ".join(invoice_only))
    tax_only = [s for s in tax if s not in payment and s not in invoice]
    if tax_only:
        sections.append("税率约定：" + " ".join(tax_only))
    evidence = list(dict.fromkeys([*settlement, *payment, *invoice, *tax]))
    opinion_text = (_template_text(mode, payment, invoice, settlement, rates)
                    if mode in ("prepaid", "postpaid") else
                    "\n".join(f"{i}、{s}" for i, s in enumerate(sections, 1)))
    if "【待确认：" in opinion_text and not missing:
        missing.append("财务模板所需条款未完整识别，请核对原文。")
    return {
        "mode": mode,
        "label": {"prepaid": "全额预付款", "postpaid": "后付款", "other": "其他付款安排"}[mode],
        "status": "需确认" if missing else "可复制",
        "text": opinion_text,
        "missing": missing,
        "evidence": evidence,
    }
