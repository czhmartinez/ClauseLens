"""签约背景上下文（反馈 4，产品决策拍板）：业务方声明的签约背景，注入 LLM 判定/审查 prompt。

边界（红线 1/2/3 硬约束，测试钉死）：
- **只影响 LLM/hybrid 判定**（severity 可降级、reason 点名背景条目）；**确定性执行器零接触**
  （价税勾稽/日期/份数/主体/保证金判定与背景无关，永远按原始事实判定）。
- **背景与正文走同一出口 ``outbound.prepare_outbound``**（预算 → 拼接 → 一次脱敏，同一份 mapping）——
  背景含主体名/金额时与正文同批脱敏，LLM 输出里引用背景的占位符才能按同一 mapping 还原；
  涉密/海外敏感路由不变（合规端点不脱敏）。
- **背景不作为法条依据**（红线 3）：prompt 显式声明"未经核实、仅供权衡"。
- **软化可审计**：降级条目须在 reason 中点名背景条目原文；当次审查把生效快照写进响应
  ``context_applied`` + 审计 basis；软化只调内存中的判定结果，**不落库**（冷加载永远显示
  系统原始判定，快照解释当次为何软化）。
"""
from __future__ import annotations

import re

from app.request_tracing import traced

# 背景区块硬上限：防截断稀释（send_text[:6000] 拼接背景后尾部正文被挤掉）。
MAX_ITEMS = 5
MAX_ITEM_CHARS = 500

# 降级方向（只降一级；低不可再降；status 不可被背景反转——违反只能降级 severity，不能改判通过）。
_DOWNGRADE = {"高": "中", "中": "低"}

_PROMPT_HEADER = (
    "\n\n【签约背景（业务方声明，未经核实）】\n"
    "以下背景仅供权衡违约/责任类条款的可接受度；不影响确定性规则（价税勾稽、日期、份数、"
    "主体、保证金）的判定，不作为法条依据。背景充分时可把该条 severity 降一级（高→中、中→低），"
    "并在 reason 中点名依据的背景条目原文；status（违反/通过）不可因背景反转。"
)


@traced
def get_business_context(facts) -> list[dict]:
    """从 ExtractedFacts（extra=allow）取 business_context 条目；无则 []。"""
    raw = getattr(facts, "business_context", None)
    if not isinstance(raw, list):
        return []
    return [x for x in raw if isinstance(x, dict) and str(x.get("text") or "").strip()]


@traced
def get_signing_deadline(facts) -> dict | None:
    """从 ExtractedFacts 取签约截止（signing_deadline={date, note}）。反馈 2：时间节点入背景。
    返回 {"date": "YYYY-MM-DD", "note": "...", "days_left": int}；无则 None。"""
    raw = getattr(facts, "signing_deadline", None)
    if not isinstance(raw, dict) or not raw.get("date"):
        return None
    out = {"date": str(raw["date"]), "note": str(raw.get("note") or "")}
    try:
        from datetime import date as _d
        dl = _d.fromisoformat(str(raw["date"]))
        out["days_left"] = (dl - _d.today()).days
    except ValueError:
        pass
    return out


@traced
def format_business_context(facts) -> str:
    """把背景条目 + 签约时效渲染为 prompt 区块（背景最多 5 条、每条截 500 字，放合同全文之后）。
    无背景亦无时效则 ""。时效（反馈 2）一并注入——都是"纸面外的签约上下文"，共用注入点。"""
    items = get_business_context(facts)
    parts: list[str] = []
    if items:
        lines = [f"- {str(x['text']).strip()[:MAX_ITEM_CHARS]}" for x in items[:MAX_ITEMS]]
        parts.append(_PROMPT_HEADER + "\n" + "\n".join(lines))
    tp = format_time_pressure(facts)
    if tp:
        parts.append(tp)
    return "".join(parts)


@traced
def format_time_pressure(facts) -> str:
    """签约截止时间区块（反馈 2）：时效是输入项不是判定项——影响处理建议的优先级与方式
    （如争议解决/账期是否拖过签约窗口），不影响风险是否存在、不影响确定性规则（红线1）。"""
    dl = get_signing_deadline(facts)
    if not dl:
        return ""
    days = dl.get("days_left")
    head = f"【签约时效】本合同须在 {dl['date']} 前谈成"
    if days is not None:
        head += f"（{'已过截止' if days < 0 else f'距今 {days} 天'}）"
    if dl.get("note"):
        head += f"：{dl['note'][:200]}"
    return ("\n\n" + head + "。请结合此时效给出处理方式建议：对可能拖过签约窗口的条款（如异地仲裁/长账期/"
            "长验收周期），优先建议可快速落地的替代或补充协议安排；时效不改变风险是否成立，只影响处理建议的优先级。")


@traced
def apply_context_softening(results, facts) -> list[dict]:
    """门槛软化（拍板允许）：对 LLM/hybrid 判定结果，背景条目存在且 reason 点名该条目原文时
    severity 降一级（只调内存中的判定结果，落库前由调用方恢复原值）。

    返回软化快照 [{rule_id, name, from, to, context_text}]；无软化返回 []。
    确定性判定（judge_method=确定性）永不软化（红线 1）。
    """
    from app.core.rules.enums import JudgeMethod

    items = get_business_context(facts)
    if not items:
        return []
    texts = [str(x["text"]).strip()[:MAX_ITEM_CHARS] for x in items[:MAX_ITEMS]]
    applied: list[dict] = []
    for r in results:
        try:
            jm = r.judge_method if isinstance(r.judge_method, JudgeMethod) else JudgeMethod(str(r.judge_method))
        except ValueError:
            continue
        if jm == JudgeMethod.DETERMINISTIC:
            continue                                   # 红线 1：确定性判定永不软化
        cur = r.severity.value if hasattr(r.severity, "value") else str(r.severity)
        if cur not in _DOWNGRADE:
            continue                                   # 低/无级不再降
        reason = str(getattr(r, "reason", "") or "")
        cited = next((t for t in texts if t and t in reason), None)
        if cited is None:
            continue                                   # 未点名背景条目 → 不软化（prompt 约束的后端校验）
        from app.core.rules.enums import Severity
        r.severity = Severity(_DOWNGRADE[cur])
        applied.append({"rule_id": getattr(r, "rule_id", None), "name": getattr(r, "name", ""),
                        "from": cur, "to": _DOWNGRADE[cur], "context_text": cited})
    return applied


@traced
def restore_severities(results, applied: list[dict]) -> None:
    """落库前恢复原始 severity（软化不落库：历史冷加载永远显示系统原始判定）。"""
    if not applied:
        return
    by_rid = {a["rule_id"]: a["from"] for a in applied}
    from app.core.rules.enums import Severity
    for r in results:
        rid = getattr(r, "rule_id", None)
        if rid in by_rid:
            r.severity = Severity(by_rid[rid])


_BUYER_FOCUS = (
    "请严格站在【我方作为买方/委托方】立场审查：重点防范预付款比例过高或100%先款后货、对方交付/服务数量缩水或前后矛盾、"
    "无上限差旅费/附加费由我方承担、对方免除或限制自身违约责任、单方未附工作说明书(SOW)反客为主、定制成果知识产权归对方垄断。"
)
_SELLER_FOCUS = (
    "请严格站在【我方作为卖方/服务方】立场审查：重点防范回款账期过长或背靠背付款、验收标准不明或无限期拖延验收、"
    "违约金/赔偿责任无上限、质保期过长或超范围连带责任。"
)


@traced
def detect_our_stance(facts, full_text: str = "") -> str:
    """生成我方立场提示注入 LLM 审查（R-03）。方向由 ``resolve_party_direction`` 决定——
    「甲方/乙方」本身不代表买卖，方向不明时提示中立审查并注明，不凭签约顺序猜立场。
    提示不含主体真名（防外发泄露）。"""
    from app.core.parsing.party_direction import resolve_party_direction

    if not (getattr(facts, "parties", None) or []):
        return ""
    d = resolve_party_direction(facts, full_text)
    head = "\n\n【我方角色与商业立场】"
    if d.our_side == "internal":
        return (
            head + "本合同签约双方均为集团内部关联主体，"
            "属内部关联交易，重点关注定价公允性、价税合规与核心条款自洽，对集团内主体的违约惩罚与担保不作对外严苛要求。"
        )
    if d.our_side == "buyer":
        stance, focus = "买方/采购方/委托方（付款与接受交付/服务的一方）", _BUYER_FOCUS
    elif d.our_side == "seller":
        stance, focus = "卖方/供货方/服务方（交付产品/服务并收款的一方）", _SELLER_FOCUS
    else:
        return head + f"未能确定我方买卖方向（{d.basis}），请中立审查并在结论中注明。"
    return f"{head}我方在合同中的角色为「{'/'.join(d.our_roles)}」，处于【{stance}】地位。{focus}"


@traced
def legal_context_parts(facts, full_text: str = "") -> tuple[str, str, list]:
    """常法的上下文三件套：(签约背景+我方立场, OCR 区块, 已知主体实体)。

    分开返回是为了让 ``prepare_outbound`` 按优先级分配预算：OCR 通常最长、优先级最低，
    正文过长时先截 OCR 而不是挤掉签约背景。三个调用点（一键审查/分步常法/一次性审查）共用。
    """
    from app.core.llm.outbound import known_entities_from_facts
    biz = f"{format_business_context(facts)}{detect_our_stance(facts, full_text)}{format_scan_notice(facts)}"
    return biz, format_ocr_context(facts, full_text), known_entities_from_facts(facts)


def format_scan_notice(facts) -> str:
    """扫描件合同的识别口径说明：表格串行、字符粘连、印章压字是 OCR 产物，不是合同文本缺陷。

    不加这段时，内规「合同文本规范性」与常法都会把识别错乱当成合同风险报出（2026-11-19 模板包实跑）。"""
    if not getattr(facts, "scanned_pdf_ocr", False):
        return ""
    return ("\n\n【文本来源】本合同正文由扫描件 OCR 识别：表格行列串行、字符粘连或拆散、印章压字带入的杂字、"
            "页眉页脚残留都是识别产物，不是合同原文的问题，不要据此提示排版、表述混乱或标的约定不清的风险；"
            "条款内容因识别不全而无法判断时判「需确认」。")


@traced
def format_ocr_context(facts, full_text: str = "") -> str:
    """将 facts.ocr_texts 渲染为 LLM 辅助审查文本（F-02），不污染确定性抽取（红线1）。"""
    ocr_list = getattr(facts, "ocr_texts", None) if facts is not None else None
    if not isinstance(ocr_list, list) or not ocr_list:
        return ""
    # 扫描件逐页 OCR 文本就是正文本身（版面还原后段落间有空行、跨页句子已接回），去掉空白再比对，不重复塞给模型
    base = re.sub(r"\s+", "", full_text or "")
    extra = [str(t).strip() for t in ocr_list
             if str(t).strip() and re.sub(r"\s+", "", str(t))[:30] not in base]
    if not extra:
        return ""
    return "\n\n【附件/图片OCR识别内容（仅供LLM审查参考，须人工核对）】\n" + "\n".join(extra)
