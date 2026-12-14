"""评测 runner（T9.2 / T9.4 / P0.2）。跑全量评测集，算 PRD 第8章指标；产出总体 + 分合同类型。

沙箱可算：Q1 确定性准确率、Q3 高严重度漏报率、Q6 幻觉率、Q7 误报率、Q8 定位准确率。
Q2/Q4/Q5（LLM/常法/法条）需法务金标准 + 真模型校准，数据缺失时返回 None（如实"待数据"，不编造）。

P0.2：runner 现在**消费金标准字段**——``gold_internal.by_rule``（内规，含 LLM/混合判定→Q2）、
``gold_legal``（常法风险→Q4 高危召回）、``gold_basis``（正确法条→Q5 法条准确率）。
金标准未标注的指标分母为 0 → 该指标 = None，闸门如实标"待数据"（红线：不编造评测数字）。

金标准 schema（P0.2 定稿，法务按此标注）：
- ``gold_internal.by_rule``: ``{规则名: "违反"|"通过"|"不适用"|"需确认"}`` —— 每条内规的期望判定。
  用于 Q1（确定性子集）、Q2（LLM/混合子集）、Q3（高 severity 漏报）、Q7（误报）。
- ``gold_internal.high_violations``: ``[规则名]`` —— 应判"违反"的高严重度内规。
- ``gold_legal.high_risks``: ``[{"issue" 或 "clause_ref" 或 "problematic_text"}]`` —— 应识别的高风险，
  按 issue/clause_ref/problematic_text 与预测 risk 匹配 → Q4 召回。
- ``gold_basis.expected_articles``: ``[{"law_name", "article_no"}]`` —— 应引用的真实法条，
  与检索/引用命中比对 → Q5 法条准确率。

go/no-go 闸门见 `services/quality_gate.py`（阈值对齐业内最高标准，规则即数据）。
本模块保留旧 `evaluate_gate`（4 硬指标，向后兼容），新报告走 quality_gate。
"""
from __future__ import annotations

from app.request_tracing import traced

from sqlalchemy.orm import Session

from app.core.llm.router import Sensitivity
from app.core.parsing.extractor import extract
from app.core.parsing.models import ParsedDocument
from app.core.rules.enums import RuleStatus
from app.services.internal_review import review_internal
from app.services.legal_review import review_legal

# 旧硬指标阈值（保留兼容；权威标准见 data/eval/quality_gate.json）
THRESHOLDS = {
    "Q1_确定性准确率": (">=", 0.99),
    "Q3_高严重度漏报率": ("<=", 0.02),
    "Q6_幻觉率": ("<=", 0.01),
    "Q8_定位准确率": (">=", 0.98),
}


def _ratio(a: int, b: int):
    return round(a / b, 4) if b else None


def _new_acc() -> dict:
    return {
        "cases": 0, "det_total": 0, "det_correct": 0, "high_total": 0, "high_missed": 0,
        "viol_pred": 0, "false_pos": 0, "cited": 0, "ungrounded": 0, "loc_total": 0, "loc_ok": 0,
        # P0.2 金标准驱动：
        "llm_total": 0, "llm_correct": 0,                 # Q2 LLM/混合判定
        "legal_high_total": 0, "legal_high_hit": 0,       # Q4 常法高风险召回
        "basis_total": 0, "basis_hit": 0,                 # Q5 法条准确率
    }


def _merge(dst: dict, src: dict) -> None:
    for k, v in src.items():
        dst[k] += v


def _metrics(a: dict) -> dict:
    return {
        "Q1_确定性准确率": _ratio(a["det_correct"], a["det_total"]),
        "Q3_高严重度漏报率": _ratio(a["high_missed"], a["high_total"]),
        "Q6_幻觉率": _ratio(a["ungrounded"], a["cited"]),
        "Q7_误报率": _ratio(a["false_pos"], a["viol_pred"]),
        "Q8_定位准确率": _ratio(a["loc_ok"], a["loc_total"]),
        "Q2_LLM准确率": _ratio(a["llm_correct"], a["llm_total"]),
        "Q4_常法高风险召回": _ratio(a["legal_high_hit"], a["legal_high_total"]),
        "Q5_法条准确率": _ratio(a["basis_hit"], a["basis_total"]),
        "counts": {"cases": a["cases"], "det_total": a["det_total"],
                   "high_total": a["high_total"], "cited": a["cited"],
                   "llm_total": a["llm_total"], "legal_high_total": a["legal_high_total"],
                   "basis_total": a["basis_total"]},
    }


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5 or 1.0
    nb = sum(x * x for x in b) ** 0.5 or 1.0
    return dot / (na * nb)


def _match_text(gold: dict, *vals: str | None, embedder=None, sim_threshold: float = 0.72) -> bool:
    """金标准匹配：先子串容错（快路径），不中则**语义相似度**兜底（救"识别了但措辞不同"）。

    Q4 bad case 分析发现 ~5/20 漏报是 `_match_text` 子串太脆（金标准与 LLM 语义同一条风险、
    措辞不同）。``embedder`` 非 None 时启用语义匹配（评测注入 BGEEmbedder；单测注入 HashEmbedder
    保持快速）；None 时保持纯子串（向后兼容）。
    """
    golds = [g for g in (gold.get("issue"), gold.get("clause_ref"), gold.get("problematic_text")) if g]
    preds = [p for p in vals if p]
    for g in golds:
        for p in preds:
            if g == p or g in p or p in g:
                return True
    if embedder is None or not golds or not preds:
        return False
    # 语义兜底：gold 的 issue/clause_ref/problematic_text 与预测任一字段相似度超阈值即命中。
    # problematic_text 是原文片段，与 issue 语义差异大，只对 issue/clause_ref 做语义匹配更准。
    g_texts = [g for g in (gold.get("issue"), gold.get("clause_ref")) if g] or golds
    g_vecs = embedder.embed(g_texts)
    p_vecs = embedder.embed(preds)
    for gv in g_vecs:
        for pv in p_vecs:
            if _cosine(gv, pv) >= sim_threshold:
                return True
    return False


def _accumulate_case(db: Session, case: dict, acc: dict, *, chat=None, retriever=None,
                     skip_llm: bool = False, skip_legal: bool = False, match_embedder=None) -> None:
    """单条用例累计。

    ``skip_llm``：内规跳过 LLM/混合规则（快测 Q1/Q8，确定性测量不被 LLM 污染）。
    ``skip_legal``：跳过常法（快测只跑内规确定性，不烧常法 LLM）。
    """
    acc["cases"] += 1
    facts = extract(ParsedDocument(blocks=(case["contract_text"] or "").splitlines(), source="text"))
    internal = review_internal(db, case.get("ctype") or "", facts, facts.full_text,
                               sensitivity=Sensitivity.GENERAL, chat=chat, skip_llm=skip_llm)
    gold = case.get("gold_internal") or {}
    by_rule = gold.get("by_rule", {})
    pred = {r.name: r for r in internal.rules}

    for name, expected in by_rule.items():
        r = pred.get(name)
        if r is None:
            continue
        jm = r.judge_method.value
        if jm == "确定性":
            acc["det_total"] += 1
            if r.status.value == expected:
                acc["det_correct"] += 1
        elif jm in ("LLM", "混合") and not skip_llm:     # P0.2：Q2 也消费金标准（LLM/混合判定子集）
            acc["llm_total"] += 1
            if r.status.value == expected:
                acc["llm_correct"] += 1

    for name in gold.get("high_violations", []):
        acc["high_total"] += 1
        r = pred.get(name)
        if not (r and r.status == RuleStatus.VIOLATED):
            acc["high_missed"] += 1

    for r in internal.rules:
        if r.judge_method.value == "确定性" and r.status == RuleStatus.VIOLATED:
            acc["viol_pred"] += 1
            if by_rule.get(r.name) in ("通过", "不适用"):
                acc["false_pos"] += 1

    if retriever is not None and not skip_legal:
        legal = review_legal(retriever, facts.full_text, ctype=case.get("ctype"), chat=chat)
        risks = list(legal.risks)
        for rk in risks:
            if rk.legal_basis:
                acc["cited"] += 1
                if not rk.grounded:
                    acc["ungrounded"] += 1
            if rk.problematic_text:
                acc["loc_total"] += 1
                if rk.problematic_text in facts.full_text:
                    acc["loc_ok"] += 1

        # P0.2 Q4 常法高风险召回：gold_legal.high_risks 应识别的高风险，与预测匹配
        gold_legal = case.get("gold_legal") or {}
        for g in gold_legal.get("high_risks", []):
            acc["legal_high_total"] += 1
            hit = any(rk.level == "高" and _match_text(g, rk.issue, rk.clause_ref, rk.problematic_text,
                                                        embedder=match_embedder)
                      for rk in risks)
            if hit:
                acc["legal_high_hit"] += 1

        # P0.2 Q5 法条准确率：gold_basis.expected_articles 应引用的真实法条，与引用/检索命中比对
        gold_basis = case.get("gold_basis") or {}
        expected = gold_basis.get("expected_articles", [])
        if expected:
            # 预测引用的法条号集合（risk.legal_basis 文本里出现 article_no）
            # 只统计模型自选的依据：系统按议题派生的依据（basis_origin=derived）不是模型的判断，
            # 计入会把检索命中冒充成“法条准确”。
            cited_text = " ".join(rk.legal_basis or "" for rk in risks if rk.basis_origin != "derived")
            for exp in expected:
                acc["basis_total"] += 1
                no = exp.get("article_no") or ""
                if no and no in cited_text:
                    acc["basis_hit"] += 1


@traced
def run_eval(db: Session, cases: list[dict], *, chat=None, retriever=None,
             skip_llm: bool = False, skip_legal: bool = False,
             semantic_match: bool = True) -> dict:
    """全量评测。``skip_llm``/``skip_legal``：快测模式（内规确定性 + 常法全跳），
    Q1/Q8 秒级出不烧 LLM；默认 False 为完整评测（Q1-Q8）。

    ``semantic_match``：Q4 金标准匹配用语义相似度兜底（救"识别了但措辞不同"），
    默认开（评测注入 BGEEmbedder；与法条检索同嵌入器）；关则纯子串（向后兼容）。
    """
    match_embedder = None
    if semantic_match and not skip_legal:
        try:
            from app.core.legal.embedder_factory import default_embedder
            match_embedder = default_embedder()
        except Exception:  # noqa: BLE001 — 嵌入器不可用退纯子串，不阻塞评测
            match_embedder = None
    overall = _new_acc()
    by_ct: dict[str, dict] = {}
    for case in cases:
        one = _new_acc()
        _accumulate_case(db, case, one, chat=chat, retriever=retriever,
                         skip_llm=skip_llm, skip_legal=skip_legal, match_embedder=match_embedder)
        _merge(overall, one)
        ct = case.get("ctype") or "（未指定）"
        _merge(by_ct.setdefault(ct, _new_acc()), one)

    metrics = _metrics(overall)
    # 分合同类型指标（分类型放量 FR-8-05）。旧扁平键保持不变，向后兼容。
    metrics["by_ctype"] = {ct: _metrics(a) for ct, a in by_ct.items()}
    return metrics


@traced
def evaluate_gate(metrics: dict) -> dict:
    """旧版闸门（4 硬指标，向后兼容）。新报告请用 services/quality_gate.quality_report。"""
    items = {}
    overall = True
    for key, (op, thr) in THRESHOLDS.items():
        val = metrics.get(key)
        if val is None:
            items[key] = {"value": None, "threshold": thr, "op": op, "pass": None}
            continue
        ok = val >= thr if op == ">=" else val <= thr
        items[key] = {"value": val, "threshold": thr, "op": op, "pass": ok}
        overall = overall and ok
    return {"pass": overall, "items": items}
