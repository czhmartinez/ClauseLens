"""规则 API（T1.4 读 / T7.4 写 / 升级3 详情+修改+留痕）。"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form, status
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.roles import Role
from app.core.rules.enums import JudgeMethod, Severity
from app.core.rules.repository import RuleRepository
from app.db import get_db
from app.deps import CurrentUser, get_current_user, require_role
from app.models import Rule, RuleChangeLog
from app.schemas.rule import CategoryOut, RuleChangeLogOut, RuleOut

router = APIRouter(prefix="/rules", tags=["rules"])


@router.get("/categories", response_model=list[CategoryOut])
@traced
def list_categories(db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    return RuleRepository(db).list_categories()


@router.get("", response_model=list[RuleOut])
@traced
def list_rules(category: str | None = Query(None), enabled_only: bool = Query(False),
               db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    return RuleRepository(db).list_rules(category_id=category, enabled_only=enabled_only)


@router.get("/{rule_id}/changelog", response_model=list[RuleChangeLogOut])
@traced
def rule_changelog(rule_id: str, db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    """单条规则的修改留痕（详情抽屉「修改留痕」区）：at 倒序、最多 50 条。登录即可读。"""
    if db.get(Rule, rule_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="规则不存在")
    return (db.query(RuleChangeLog).filter(RuleChangeLog.rule_id == rule_id)
            .order_by(RuleChangeLog.at.desc(), RuleChangeLog.id.desc()).limit(50).all())


# 详情编辑开放字段（快照/留痕覆盖全集；judge_method 走角色锁，见 update_rule）
_EDIT_FIELDS = ("enabled", "name", "condition", "severity", "remediation", "check_params",
                "standard_position", "judge_method", "owner_dept", "evidence_required",
                "screening_explanation", "needs_review", "legal_basis_refs")


class RuleUpdate(BaseModel):
    expected_version: str
    enabled: bool | None = None
    name: str | None = None
    condition: str | None = None
    severity: str | None = None
    remediation: str | None = None
    check_params: dict | None = None
    standard_position: dict | None = None   # playbook 立场（P0.3）：法务归口填可协商项立场
    judge_method: str | None = None         # 施工锁定：仅管理员可改，值限定 确定性|混合|LLM
    owner_dept: str | None = None
    evidence_required: bool | None = None
    screening_explanation: str | None = None
    needs_review: bool | None = None        # 「已人工确认」解除待确认标
    legal_basis_refs: list | None = None


def _bump(version: str) -> str:
    parts = version.split(".")
    try:
        parts[-1] = str(int(parts[-1]) + 1)
        return ".".join(parts)
    except (ValueError, IndexError):
        return version + ".1"


@router.put("/{rule_id}", response_model=RuleOut)
@traced
def update_rule(rule_id: str, body: RuleUpdate, db: Session = Depends(get_db),
                user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    rule = db.get(Rule, rule_id)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="规则不存在")

    # standard_position 允许显式清空（传 null）：立场被法务撤下时也需落库，故不用 exclude_none。
    changes = body.model_dump(exclude_unset=True)
    expected_version = changes.pop("expected_version")
    if not changes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无可更新字段")

    # 施工锁定①：judge_method 原样读入不自行改判——仅管理员可改、值合法、改动后仍须人工确认闭环。
    if "judge_method" in changes:
        if user.role != Role.ADMIN.value:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="判定方式仅管理员可改（施工锁定：分类变更须法务负责人确认）")
        if changes["judge_method"] not in {m.value for m in JudgeMethod}:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="judge_method 只能是 确定性 / 混合 / LLM")
        # 改判定方式影响执行器路由：未显式传 needs_review 时自动保持人工确认闭环（置 True）。
        if "needs_review" not in changes:
            changes["needs_review"] = True

    if "severity" in changes and changes["severity"] not in {s.value for s in Severity}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="severity 只能是 高 / 中 / 低")

    before = {k: getattr(rule, k) for k in _EDIT_FIELDS}

    action = "update"
    if "enabled" in changes:
        action = "enable" if changes["enabled"] else "disable"
    next_version = _bump(expected_version)
    after = {**before, **changes}
    changed = db.execute(
        update(Rule)
        .where(Rule.id == rule_id, Rule.version == expected_version)
        .values(**changes, version=next_version)
    )
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="规则已被他人更新，请刷新后重试")

    db.add(RuleChangeLog(rule_id=rule_id, action=action, before=before, after=after, operator=user.name))
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="rule_change", action=action, user_id=user.name, ai_or_human="human",
                verdict={"rule_id": rule_id, "changed_fields": sorted(changes.keys())},
                basis={"before": before, "after": after})
    return db.get(Rule, rule_id)


# ---- 导入规则（增量/覆盖）+ 批量启停（多选）----

class RuleImportRequest(BaseModel):
    mode: str = "incremental"           # incremental（只补新）| overwrite（覆盖刷新）
    data: dict                          # 规则库 JSON：{version, categories:[{id,name,rules:[...]}]}


@router.post("/import")
@traced
def import_rules(body: RuleImportRequest, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    return _run_import(body, db, user)


@router.post("/import-table")
def import_rule_table(file: UploadFile = File(...), mode: str = Form("incremental"),
                      db: Session = Depends(get_db),
                      user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    from app.knowledge.rule_tabular import MAX_UPLOAD, SheetError, read_rule_sheet

    try:
        data = read_rule_sheet(file.filename or "", file.file.read(MAX_UPLOAD + 1))
    except SheetError as exc:
        raise HTTPException(status_code=422, detail=exc.detail) from exc
    finally:
        file.file.close()
    return _run_import(RuleImportRequest(mode=mode, data=data), db, user)


def _run_import(body: RuleImportRequest, db: Session, user: CurrentUser):
    if body.mode not in ("incremental", "overwrite"):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="mode 只能是 incremental 或 overwrite")
    if not body.data.get("categories"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="导入数据缺少 categories（格式：{categories:[{id,name,rules:[...]}]}）")
    from app.knowledge.rule_loader import import_rule_base, import_rule_base_incremental

    result = import_rule_base(db, body.data) if body.mode == "overwrite" \
        else import_rule_base_incremental(db, body.data)
    from app.audit.audit_log import write_audit
    write_audit(db, kind="rule_change", action=f"import_{body.mode}", user_id=user.name, ai_or_human="human",
                verdict={"mode": body.mode, "result": result})
    return result


class BatchToggle(BaseModel):
    rule_ids: list[str]
    enabled: bool
    expected_versions: dict[str, str]


@router.post("/batch-toggle")
@traced
def batch_toggle(body: BatchToggle, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    action = "enable" if body.enabled else "disable"
    n = 0
    for rid in body.rule_ids:
        rule = db.get(Rule, rid)
        if rule is None:
            continue
        expected_version = body.expected_versions.get(rid)
        if expected_version is None:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"规则 {rid} 缺少版本号，请刷新后重试")
        before = {"enabled": rule.enabled}
        changed = db.execute(
            update(Rule)
            .where(Rule.id == rid, Rule.version == expected_version)
            .values(enabled=body.enabled, version=_bump(expected_version))
        )
        if changed.rowcount != 1:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"规则 {rid} 已被他人更新，请刷新后重试")
        db.add(RuleChangeLog(rule_id=rid, action=action, before=before, after={"enabled": body.enabled}, operator=user.name))
        n += 1
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="rule_change", action=f"batch_{action}", user_id=user.name, ai_or_human="human",
                verdict={"rule_ids": body.rule_ids, "updated": n, "enabled": body.enabled})
    return {"updated": n, "enabled": body.enabled}


