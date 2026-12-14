"""审查质量自进化（P3.3）：扫描纠错数据 + 评测回归 → 生成"新规则建议"推送法务确认。

闭环（竞对无此能力，差异化护城河）：
  法务纠错（P2.4 review_feedback）→ 本服务聚合分析 → 识别规则盲区/高频误判 →
  生成"新规则建议 / 评测用例建议"（rule_suggestion）→ 法务确认 → 沉淀进规则库 → 审查更准。

红线：
- 建议**由确定性聚合生成**（统计纠错频次/盲区分布），不编造；
- 每条建议须人工确认（confirmed=False 默认）才沉淀，绝不自动改规则库。
"""
from __future__ import annotations

from app.request_tracing import traced

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ReviewFeedback


@dataclass
class RuleSuggestion:
    kind: str                 # new_rule（新规则）| tune_rule（调原规则）| eval_case（评测用例）
    title: str
    rationale: str            # 依据（来自多少条纠错、哪些 review）
    suggested_condition: str  # 建议的规则判定条件 / 评测点
    source_feedback_ids: list[int] = field(default_factory=list)
    priority: str = "中"      # 高|中|低（按纠错频次/严重度）


@dataclass
class EvolutionReport:
    total_feedback: int
    pending_feedback: int          # 未沉淀的纠错数
    false_positive_top: list[dict]  # 高频误判规则（top，需调原规则）
    missed_top: list[dict]          # 高频漏判点（需新增规则）
    suggestions: list[RuleSuggestion] = field(default_factory=list)


@traced
def analyze(db: Session, *, limit: int = 500) -> EvolutionReport:
    """聚合 review_feedback，识别规则盲区与高频误判，生成进化建议。"""
    # 决策行（adopt 采纳 / reject 驳回，修改建议页留痕）不是纠错，不参与聚合——
    # 否则 pending_feedback 会把未沉淀的决策行误算成"待沉淀纠错"。
    # 采纳=正向纠错信号（法务确认建议正确），留待进化后续消费（如正向评测用例）。
    rows = db.execute(
        select(ReviewFeedback)
        .where(ReviewFeedback.kind.in_(("false_positive", "missed", "wrong_fix")))
        .order_by(ReviewFeedback.id.desc())
        .limit(limit)
    ).scalars().all()
    rep = EvolutionReport(
        total_feedback=len(rows),
        pending_feedback=sum(1 for r in rows if not r.crystallized),
        false_positive_top=[], missed_top=[], suggestions=[],
    )
    if not rows:
        return rep

    # 高频误判（false_positive）：同一 target 被标误判 ≥1 次 → 提示调原规则
    fp: dict[str, list] = {}
    for r in rows:
        if r.kind == "false_positive":
            fp.setdefault(r.target_key or r.target_name or "?", []).append(r)
    for key, rs in sorted(fp.items(), key=lambda kv: -len(kv[1]))[:5]:
        name = rs[0].target_name or key
        rep.false_positive_top.append({"target": key, "name": name, "count": len(rs)})
        rep.suggestions.append(RuleSuggestion(
            kind="tune_rule", title=f"修订规则「{name}」的误判",
            rationale=f"{len(rs)} 条法务纠错标记该规则误判（系统报违反/风险但实为合规）",
            suggested_condition=rs[0].correction[:200],
            source_feedback_ids=[r.id for r in rs],
            priority="高" if len(rs) >= 3 else "中",
        ))

    # 高频漏判（missed）：同一类漏判点 → 提示新增规则
    ms: dict[str, list] = {}
    for r in rows:
        if r.kind == "missed":
            ms.setdefault(r.target_name or r.target_key or "?", []).append(r)
    for name, rs in sorted(ms.items(), key=lambda kv: -len(kv[1]))[:5]:
        rep.missed_top.append({"name": name, "count": len(rs)})
        rep.suggestions.append(RuleSuggestion(
            kind="new_rule", title=f"新增规则「{name}」",
            rationale=f"{len(rs)} 条法务纠错标记系统漏判该风险（应报未报）",
            suggested_condition=rs[0].correction[:200],
            source_feedback_ids=[r.id for r in rs],
            priority="高" if len(rs) >= 3 else "中",
        ))

    # 评测用例建议：有代表性的纠错 → 沉淀为金标准评测用例（防回归）
    for r in rows[:3]:
        if r.kind in ("false_positive", "missed") and r.correction:
            rep.suggestions.append(RuleSuggestion(
                kind="eval_case", title=f"评测用例：{r.target_name or r.target_key}",
                rationale=f"来自 review #{r.review_id} 的{r.kind}纠错，防同类回归",
                suggested_condition=f"合同片段判定应为：{r.correction[:150]}",
                source_feedback_ids=[r.id],
                priority="低",
            ))
    return rep
