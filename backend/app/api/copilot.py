"""副驾 API（T7.3）。"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.features import require_feature
from app.audit.audit_log import write_copilot_audit
from app.core.contract_lock import ContractBusy, ContractWork, HeavyBusy, LockLost
from app.db import get_db
from app.deps import DECISION_ROLES, CurrentUser, assert_can_view, get_chat, get_current_user, get_retriever
from app.models import Contract, CopilotMessage, CopilotSession
from app.schemas.copilot import CopilotRequest
from app.services.copilot_service import CopilotService

router = APIRouter(prefix="/copilot", tags=["copilot"],
                   dependencies=[Depends(require_feature("feature_copilot"))])


@router.post("")
@traced
def copilot(body: CopilotRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
            chat=Depends(get_chat), retriever=Depends(get_retriever)):
    cid = body.context.contract_id
    if cid is not None:
        contract = db.get(Contract, cid)
        if contract is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="合同不存在")
        assert_can_view(contract.uploader, user)
    work = ContractWork(cid, exclusive=cid is not None)
    try:
        if not work.acquire():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ContractBusy(cid or 0)))
    except HeavyBusy as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    try:
        reply = CopilotService(db, retriever=retriever, chat=chat).handle(body)
        if not work.still_held():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(LockLost(cid or 0)))
        sess = CopilotSession(contract_id=cid, user_id=user.id)
        db.add(sess)
        db.flush()
        db.add(CopilotMessage(session_id=sess.id, role="user", action=body.action, scope=body.scope,
                              selection=body.selection, content=body.user_prompt, model=reply.model, route=reply.route))
        db.add(CopilotMessage(session_id=sess.id, role="assistant", action=body.action, scope=body.scope,
                              content=reply.content, citations=[c.model_dump() for c in reply.citations],
                              model=reply.model, route=reply.route))
        db.commit()
        write_copilot_audit(db, body, reply, user_id=user.name)
        return {"session_id": sess.id, **reply.model_dump()}
    finally:
        work.release()


@router.get("/session/{session_id}")
@traced
def get_session(session_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    sess = db.get(CopilotSession, session_id)
    if sess is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在")
    # 会话消息里带合同片段：新会话按 user_account 主键；老会话没记 user_id 才退到合同上传者。
    if user.role in DECISION_ROLES:
        pass
    elif sess.user_id is not None:
        if sess.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权查看该副驾会话")
    elif sess.contract_id is not None:
        c = db.get(Contract, sess.contract_id)
        assert_can_view(c.uploader if c is not None else None, user)
    else:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权查看该副驾会话")
    msgs = db.execute(select(CopilotMessage).where(CopilotMessage.session_id == session_id)
                      .order_by(CopilotMessage.id)).scalars().all()
    return {"session_id": sess.id, "contract_id": sess.contract_id,
            "messages": [{"role": m.role, "action": m.action, "content": m.content,
                          "citations": m.citations} for m in msgs]}
