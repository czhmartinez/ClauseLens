"""首页驾驶舱聚合 API（纯读库 · 角色自适应可见范围）。

``GET /dashboard/stats``：KPI 概览 + 趋势 + 风险结构 + 门槛分布 + 内规违反归口。
``GET /dashboard/todo``：待我处理（``通过但需确认``）+ 最近高危（Top N）。

红线：**全程纯读库聚合**，不触达确定性执行器 / 分级路由 / grounding（红线 1/2/3 零影响）。
可见范围（①）：决策层（管理员/法务/财务）看全局；业务员仅看自己创建的（``created_by == 本人``）。
每个指标都对应真实落库字段，空库返回空态（0 / null），不造 mock。
"""
from __future__ import annotations

from app.request_tracing import traced

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import cast, func, or_, select, String
from sqlalchemy.orm import Session

from app.core.roles import Role
from app.core.time_display import shanghai_time
from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser, get_current_user, require_role
from app.models import (
    Contract, ContractTemplate, EvalCase, EvalRun, LawChunk, LegalRisk, ReviewRecord, Rule, RuleResult,
)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

# 涉密 / 海外敏感：红线 2（2026-07 新语义）要求 LLM 调用只走合规端点（compliant_tier，
# 默认 domestic=DeepSeek）；route_model 存 tier 值，合规证据=涉密审查的 route_model==合规档。
_CLASSIFIED = ["涉密", "海外敏感"]
_DECISION_ROLES = {Role.ADMIN.value, Role.LEGAL.value, Role.FINANCE.value}
_PERIOD_DAYS = {"month": 30, "quarter": 90, "year": 365}


def _scope_conds(user: CurrentUser) -> tuple[list, str]:
    """① 决策层全局；业务看自己跑的审查及自己合同被他人跑出的审查。"""
    if user.role in _DECISION_ROLES:
        return [], "global"
    own_contract_ids = select(Contract.id).where(Contract.uploader == user.name)
    return [or_(ReviewRecord.created_by == user.name, ReviewRecord.contract_id.in_(own_contract_ids))], "self"


def _utcnow() -> datetime:
    """UTC now；ORM 在 SQL 参数绑定时存成数据库的无时区 UTC。"""
    return datetime.now(timezone.utc)


def _since(period: str) -> datetime:
    return _utcnow() - timedelta(days=_PERIOD_DAYS.get(period, 30))


def _week_start(dt: datetime):
    """按北京时间确定周一，用于趋势分桶。"""
    d = shanghai_time(dt).date()
    return d - timedelta(days=d.weekday())


@router.get("/stats")
@traced
def dashboard_stats(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    period: str = Query("month", pattern="^(month|quarter|year)$"),
):
    scope_conds, scope = _scope_conds(user)
    since = _since(period)
    period_conds = [*scope_conds, ReviewRecord.created_at >= since]
    review_ids_subq = select(ReviewRecord.id).where(*period_conds)
    high_ids_subq = select(LegalRisk.review_id).where(LegalRisk.level == "高")

    # —— KPI ——
    total_all = db.execute(
        select(func.count()).select_from(ReviewRecord).where(*scope_conds)
    ).scalar_one()
    period_total = db.execute(
        select(func.count()).select_from(ReviewRecord).where(*period_conds)
    ).scalar_one()
    high_risk_intercepted = db.execute(
        select(func.count()).select_from(ReviewRecord).where(
            *period_conds,
            or_(ReviewRecord.gate_status == "未通过", ReviewRecord.id.in_(high_ids_subq)),
        )
    ).scalar_one()
    avg_dur = db.execute(
        select(func.avg(ReviewRecord.duration_ms)).where(
            *period_conds, ReviewRecord.duration_ms.isnot(None)
        )
    ).scalar_one()

    # 涉密本地处理率（合规证据，红线 2）：分母=涉密/海外敏感数，分子=其中走本地的
    classified_base = (
        select(ReviewRecord.id)
        .join(Contract, ReviewRecord.contract_id == Contract.id)
        .where(*period_conds, Contract.sensitivity.in_(_CLASSIFIED))
    )
    classified_total = db.execute(
        select(func.count()).select_from(classified_base.subquery())
    ).scalar_one()
    compliant_tier = get_settings().compliant_tier
    classified_local = db.execute(
        select(func.count()).select_from(
            classified_base.where(ReviewRecord.route_model == compliant_tier).subquery()
        )
    ).scalar_one()

    # 期间合同金额（价税合计，来源 extracted_facts.amounts.gross_amount）：
    # JSON 列跨库无统一 SQL 提取，Python 侧解析（纯读库，不触达执行器）。
    # 只统计 period 内有审查记录的合同；未识别金额的合同不计入分母（rate 可为 null）。
    period_amount_rows = db.execute(
        select(Contract.extracted_facts)
        .join(ReviewRecord, ReviewRecord.contract_id == Contract.id)
        .where(*period_conds)
    ).scalars().all()
    amount_sum, amount_count = 0.0, 0
    for ef in period_amount_rows:
        try:
            amt = (ef or {}).get("amounts", {}) if isinstance(ef, dict) else None
            gross = (amt or {}).get("gross_amount")
            if isinstance(gross, (int, float)) and gross > 0:
                amount_sum += float(gross)
                amount_count += 1
        except (AttributeError, TypeError):
            continue

    kpi = {
        "total_all": total_all,
        "period_total": period_total,
        "high_risk_intercepted": high_risk_intercepted,
        "high_risk_rate": round(high_risk_intercepted / period_total, 4) if period_total else None,
        "avg_duration_ms": int(avg_dur) if avg_dur is not None else None,
        "classified_total": classified_total,
        "classified_local": classified_local,
        "classified_local_rate": round(classified_local / classified_total, 4) if classified_total else None,
        # 金额维度（决策层加购）：期间已审查合同价税合计与有金额合同数。
        "period_amount_sum": round(amount_sum, 2),
        "period_amount_count": amount_count,
    }

    # —— 趋势（按周分桶，零填充整个区间）——
    created_list = db.execute(select(ReviewRecord.created_at).where(*period_conds)).scalars().all()
    counts: dict = {}
    for dt in created_list:
        if dt is None:
            continue
        ws = _week_start(dt)
        counts[ws] = counts.get(ws, 0) + 1
    trend = []
    w, now_ws = _week_start(since), _week_start(_utcnow())
    while w <= now_ws:
        trend.append({"week": w.isoformat(), "count": counts.get(w, 0)})
        w = w + timedelta(days=7)

    # —— 风险三色（常法 LegalRisk）——
    risk_levels = {"高": 0, "中": 0, "低": 0}
    for level, n in db.execute(
        select(LegalRisk.level, func.count())
        .where(LegalRisk.review_id.in_(review_ids_subq))
        .group_by(LegalRisk.level)
    ).all():
        if level in risk_levels:
            risk_levels[level] = n

    # —— 门槛结论分布 ——
    gate = {"通过": 0, "通过但需确认": 0, "未通过": 0}
    for st, n in db.execute(
        select(ReviewRecord.gate_status, func.count()).where(*period_conds).group_by(ReviewRecord.gate_status)
    ).all():
        if st in gate:
            gate[st] += n
        elif st == "待复核":
            gate["通过但需确认"] += n

    # —— 内规违反 · 按归口部门 ——
    dept_violations = [
        {"owner_dept": dept or "未归口", "count": n}
        for dept, n in db.execute(
            select(Rule.owner_dept, func.count())
            .select_from(RuleResult)
            .join(Rule, RuleResult.rule_id == Rule.id)
            .where(RuleResult.status == "违反", RuleResult.review_id.in_(review_ids_subq))
            .group_by(Rule.owner_dept)
            .order_by(func.count().desc())
        ).all()
    ]

    return {
        "scope": scope, "period": period,
        "kpi": kpi, "trend": trend, "risk_levels": risk_levels,
        "gate": gate, "dept_violations": dept_violations,
    }


def _high_count(db: Session, review_id: int) -> int:
    return db.execute(
        select(func.count()).select_from(LegalRisk)
        .where(LegalRisk.review_id == review_id, LegalRisk.level == "高")
    ).scalar_one()


def _brief(db: Session, rec: ReviewRecord, con: Contract) -> dict:
    return {
        "review_id": rec.id, "contract_id": rec.contract_id,
        "filename": con.filename, "ctype": con.ctype, "sensitivity": con.sensitivity,
        "gate_status": rec.gate_status, "high_count": _high_count(db, rec.id),
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
    }


@router.get("/todo")
@traced
def dashboard_todo(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    limit: int = Query(8, ge=1, le=50),
):
    scope_conds, scope = _scope_conds(user)
    high_ids_subq = select(LegalRisk.review_id).where(LegalRisk.level == "高")

    todo_rows = db.execute(
        select(ReviewRecord, Contract).join(Contract, ReviewRecord.contract_id == Contract.id)
        .where(*scope_conds, ReviewRecord.gate_status.in_(["通过但需确认", "待复核"]))
        .order_by(ReviewRecord.created_at.desc(), ReviewRecord.id.desc()).limit(limit)
    ).all()
    recent_rows = db.execute(
        select(ReviewRecord, Contract).join(Contract, ReviewRecord.contract_id == Contract.id)
        .where(*scope_conds, or_(ReviewRecord.gate_status == "未通过", ReviewRecord.id.in_(high_ids_subq)))
        .order_by(ReviewRecord.created_at.desc(), ReviewRecord.id.desc()).limit(limit)
    ).all()

    return {
        "scope": scope,
        "todo": [_brief(db, rec, con) for rec, con in todo_rows],
        "recent_high": [_brief(db, rec, con) for rec, con in recent_rows],
    }


# ── 上线就绪度（``GET /dashboard/readiness``）──────────────────────────────────
# 把"M3 收口卡在数据"变成界面状态：法条库/金标准/立场库/模板/评测结论/待确认清零，
# 每项真实落库计数，三档（未开始/进行中/就绪）。仅决策层可读（业务员 403）。
# 目标值为码内常量（改阈值不改码的反面：这些是运营目标，无外部契约，随业务调整改这里）。
LAW_CHUNKS_TARGET = 2000      # 常法库条块规模目标（当前官方原文 32 部 ≈3844 条）
EVAL_CASES_TARGET = 30        # 评测金标准用例目标（法务标注）
TEMPLATES_ACTIVE_TARGET = 5   # 启用制式模板目标


def _three_tier(current: int, target: int, *, zero_goal: bool = False) -> str:
    """三档状态：zero_goal=True 为清零型（==0 就绪，>0 进行中，无"未开始"）。"""
    if zero_goal:
        return "ready" if current == 0 else "in-progress"
    if current <= 0:
        return "not-started"
    return "ready" if current >= target else "in-progress"


def _count(db: Session, *conds, model) -> int:
    return db.execute(select(func.count()).select_from(model).where(*conds)).scalar_one()


@router.get("/readiness")
@traced
def dashboard_readiness(
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE)),
):
    rules_enabled = _count(db, Rule.enabled.is_(True), model=Rule)
    # JSONType 把 Python None 落成 JSON 'null'（非 SQL NULL），须同时排除两种空形态
    rules_position = _count(
        db, Rule.enabled.is_(True), Rule.standard_position.isnot(None),
        cast(Rule.standard_position, String) != "null", model=Rule)
    rules_needs_review = _count(
        db, Rule.enabled.is_(True), Rule.needs_review.is_(True), model=Rule)
    law_chunks = _count(db, model=LawChunk)
    law_names = db.execute(select(func.count(func.distinct(LawChunk.law_name)))).scalar_one()
    eval_cases = _count(db, model=EvalCase)
    templates_active = _count(db, ContractTemplate.is_active.is_(True), model=ContractTemplate)

    latest_run = db.execute(
        select(EvalRun).order_by(EvalRun.id.desc()).limit(1)
    ).scalar_one_or_none()
    eval_verdict, eval_at = None, None
    if latest_run is not None:
        eval_at = latest_run.at.isoformat() if latest_run.at else None
        m = latest_run.metrics if isinstance(latest_run.metrics, dict) else {}
        # 防御三形态：None / {"status": ...}（空集提示）/ 完整 {"metrics","gate","report"}
        v = (m.get("report") or {}).get("overall") or {}
        if isinstance(v.get("verdict"), str):
            eval_verdict = v["verdict"]

    items = [
        {
            "key": "law_chunks", "label": "常法库灌库",
            "status": _three_tier(law_chunks, LAW_CHUNKS_TARGET),
            "current": law_chunks, "target": LAW_CHUNKS_TARGET,
            "display": f"{law_chunks} 条 / {law_names} 部",
            "link": "/laws", "hint": "官方原文法条灌库，常法审查才有真实依据（grounding）",
        },
        {
            "key": "eval_cases", "label": "评测金标准标注",
            "status": _three_tier(eval_cases, EVAL_CASES_TARGET),
            "current": eval_cases, "target": EVAL_CASES_TARGET,
            "display": f"{eval_cases}/{EVAL_CASES_TARGET} 例",
            "link": "/gate", "hint": "法务标注金标准用例，到位后评测才出真 go/no-go",
        },
        {
            "key": "rules_position", "label": "内规标准立场填写",
            "status": _three_tier(rules_position, rules_enabled) if rules_enabled else "not-started",
            "current": rules_position, "target": rules_enabled,
            "display": f"{rules_position}/{rules_enabled} 条",
            "link": "/rules", "hint": "法务为启用内规填写标准立场，起草才能贴立场（空则降级标注）",
        },
        {
            "key": "rules_needs_review", "label": "待人工确认规则清零",
            "status": _three_tier(rules_needs_review, 0, zero_goal=True),
            "current": rules_needs_review, "target": 0,
            "display": f"待确认 {rules_needs_review} 条",
            "link": "/rules", "hint": "导入时存疑的条目需逐条确认判定方式，不清零不上量",
        },
        {
            "key": "templates_active", "label": "制式模板维护",
            "status": _three_tier(templates_active, TEMPLATES_ACTIVE_TARGET),
            "current": templates_active, "target": TEMPLATES_ACTIVE_TARGET,
            "display": f"启用 {templates_active}/{TEMPLATES_ACTIVE_TARGET} 套",
            "link": "/templates", "hint": "制式模板到位后，预置内容一致的内规审查自动免审",
        },
        {
            "key": "eval_latest", "label": "最近一次评测结论",
            "status": ("not-started" if latest_run is None
                       else "ready" if eval_verdict == "go" else "in-progress"),
            "current": 1 if latest_run else 0, "target": 1,
            "display": ("未运行" if latest_run is None
                        else " · ".join(p for p in [eval_verdict or "数据不足",
                                                    eval_at[:10] if eval_at else ""] if p)),
            "link": "/gate", "hint": "质量门槛总闸：硬指标不达标即 no-go 转人工/外审",
        },
    ]
    ready = sum(1 for it in items if it["status"] == "ready")
    return {"scope": "global", "ready": ready, "total": len(items), "items": items}
