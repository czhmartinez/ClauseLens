"""起草 API。POST /draft → 修订起草；POST /draft/export.docx → 导出排版 Word（工具箱·文档生成工具）。"""
from __future__ import annotations

from app.request_tracing import traced

import io
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.features import require_feature
from app.audit.audit_log import write_draft_audit
from app.core.contract_lock import ContractWork, HeavyBusy
from app.db import get_db
from app.deps import CurrentUser, get_chat, get_current_user
from app.schemas.draft import DraftRequest
from app.services.docx_export import build_contract_docx
from app.services.draft_service import DraftService

router = APIRouter(prefix="/draft", tags=["draft"])
_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@router.get("/redlines", dependencies=[Depends(require_feature("feature_draft"))])
@traced
def draft_redlines(ctype: str = "", relation: str | None = None, scenario: str | None = None,
                   db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    """起草页「红线与注意点」数据源：按合同类型从规则库**纯代码**聚合（零 LLM、不编造）。

    红线=该类型高危启用规则（起草必须保住的核心条款，用户逐项勾选后经 POST /draft 回传）；
    注意点=中危规则的整改/核对提示（签署前需核对的点）。playbook 立场缺失如实 has_position=false。
    """
    if not ctype.strip():
        return {"ctype": "", "matched_category": None, "ambiguous": False,
                "redlines": [], "checkpoints": [], "positions_filled": 0}
    from app.core.rules.ctype_match import match_category
    m = match_category(db, ctype, relation=relation)
    if m.ambiguous:
        return {"ctype": ctype, "matched_category": None, "ambiguous": True, "candidates": m.candidates,
                "reason": m.reason, "redlines": [], "checkpoints": [], "positions_filled": 0}
    if not m.category_id:
        return {"ctype": ctype, "matched_category": None, "ambiguous": False, "reason": m.reason,
                "redlines": [], "checkpoints": [], "positions_filled": 0}
    import json as _json

    from app.core.rules.repository import RuleRepository
    from app.services.position_negotiator import resolve_position
    redlines, checkpoints = [], []
    for r in RuleRepository(db).list_rules(category_id=m.category_id, enabled_only=True):
        if r.severity == "高":
            pos = resolve_position(r.standard_position, scenario) if r.standard_position else None
            redlines.append({
                "rule_id": r.id, "name": r.name, "condition": (r.condition or "")[:200],
                "severity": r.severity, "owner_dept": r.owner_dept,
                "position": _json.dumps(pos, ensure_ascii=False) if pos else None,
                "has_position": bool(pos)})
        elif r.severity == "中":
            checkpoints.append({
                "rule_id": r.id, "name": r.name,
                "note": (r.remediation or r.condition or "")[:200],
                "owner_dept": r.owner_dept})
    return {"ctype": ctype, "matched_category": m.category_id, "ambiguous": False,
            "redlines": redlines, "checkpoints": checkpoints,
            "positions_filled": sum(1 for x in redlines if x["has_position"])}


@router.post("", dependencies=[Depends(require_feature("feature_draft"))])
@traced
def create_draft(
    body: DraftRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    chat=Depends(get_chat),
):
    work = ContractWork(None, exclusive=False)
    try:
        work.acquire()
    except HeavyBusy as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    try:
        reply = DraftService(db, chat=chat).draft(body)
        write_draft_audit(db, body, reply, user_id=user.name)
        return reply.model_dump()
    finally:
        work.release()


class DraftExportRequest(BaseModel):
    draft_text: str
    title: str | None = None
    changes: list[str] = []
    open_items: list[str] = []
    disclaimers: list[str] = []


@router.post("/export.docx")
@traced
def export_draft(body: DraftExportRequest, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user)):
    """把（可能已人工编辑的）合同/修订版文本排版成 Word 导出。纯代码生成，不调 LLM。

    **不挂功能开关**：修改建议页（feature_revision）也复用这个导出，把起草关掉不应连带
    打不开修订稿导出；这里是纯文档转换，不产生起草能力。
    """
    if not body.draft_text.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="draft_text 不能为空")
    data = build_contract_docx(
        body.draft_text, title=body.title, changes=body.changes,
        open_items=body.open_items, disclaimers=body.disclaimers,
    )
    from app.audit.audit_log import write_audit
    write_audit(db, kind="export", action="export_draft_docx", user_id=user.name, ai_or_human="human",
                verdict={"title": body.title, "n_changes": len(body.changes or [])})
    fname = ((body.title or "合同修订版").strip()[:40] or "合同修订版") + ".docx"
    headers = {"Content-Disposition": f"attachment; filename=draft.docx; filename*=UTF-8''{quote(fname)}"}
    return StreamingResponse(io.BytesIO(data), media_type=_DOCX_MIME, headers=headers)
