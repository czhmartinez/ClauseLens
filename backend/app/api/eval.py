"""评测 API（T7.5 + 运行器 T9.2）。"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.roles import Role
from app.db import get_db, release_conn
from app.deps import CurrentUser, get_chat, get_current_user, get_retriever, require_role
from app.knowledge.eval_set import eval_cases_from_db
from app.models import EvalRun
from app.services.eval_runner import evaluate_gate, run_eval
from app.services.quality_gate import load_gate_standard, quality_report

router = APIRouter(prefix="/eval", tags=["eval"])


@router.post("/run")
@traced
def run_eval_api(baseline_run_id: int | None = None,
                 db: Session = Depends(get_db),
                 user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE)),
                 chat=Depends(get_chat), retriever=Depends(get_retriever)):
    cases = eval_cases_from_db(db)
    if not cases:
        run = EvalRun(version="empty", metrics={"status": "评测集为空，请先导入 eval_case（T9.1）"})
        db.add(run)
        db.commit()
        db.refresh(run)
        return {"eval_run_id": run.id, "metrics": run.metrics, "gate": None, "report": None}

    release_conn(db)
    metrics = run_eval(db, cases, chat=chat, retriever=retriever)
    gate = evaluate_gate(metrics)  # 旧版（向后兼容）

    # 回归基线（FR-8-06）：可选指定历史 run 作基线，防"越改越差"。
    baseline = None
    if baseline_run_id is not None:
        base_run = db.get(EvalRun, baseline_run_id)
        if base_run and isinstance(base_run.metrics, dict):
            baseline = base_run.metrics.get("metrics")

    # 新版 go/no-go 报告（对齐业内最高标准 + 分类型放量 + 回归）。
    report = quality_report(metrics, metrics.get("by_ctype"), baseline=baseline)

    run = EvalRun(version="run", metrics={"metrics": metrics, "gate": gate, "report": report})
    db.add(run)
    db.commit()
    db.refresh(run)
    from app.audit.audit_log import write_audit
    write_audit(db, kind="eval", action="run_eval", user_id=user.name, ai_or_human="human",
                verdict={"eval_run_id": run.id, "n_cases": metrics.get("counts", {}).get("cases"),
                         "verdict": report["overall"]["verdict"], "baseline_run_id": baseline_run_id})
    return {"eval_run_id": run.id, "metrics": metrics, "gate": gate, "report": report}


@router.get("/run/{run_id}")
@traced
def get_eval(run_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    run = db.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="评测记录不存在")
    return {"id": run.id, "version": run.version, "metrics": run.metrics}


@router.get("/gate-standard")
@traced
def get_gate_standard(_: CurrentUser = Depends(get_current_user)):
    """只读暴露质量门槛标准（阈值=数据，对齐业内最高标准）。"""
    return load_gate_standard()
