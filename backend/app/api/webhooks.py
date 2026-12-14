"""Webhook 订阅管理 API（P2.5，管理员）。"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.roles import Role
from app.db import get_db
from app.deps import CurrentUser, get_current_user, require_role
from app.models import WebhookSubscription
from app.services.webhook_service import ALL_EVENTS

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


class WebhookIn(BaseModel):
    url: str
    events: str                    # 逗号分隔：review.completed,risk.high
    secret: str | None = None
    enabled: bool = True


def _out(s: WebhookSubscription) -> dict:
    return {"id": s.id, "url": s.url, "events": s.events, "enabled": s.enabled,
            "has_secret": bool(s.secret), "created_by": s.created_by}


@router.get("/events")
@traced
def list_events(_: CurrentUser = Depends(get_current_user)):
    return {"events": list(ALL_EVENTS)}


@router.get("")
@traced
def list_webhooks(db: Session = Depends(get_db), _: CurrentUser = Depends(require_role(Role.ADMIN))):
    rows = db.execute(select(WebhookSubscription).order_by(WebhookSubscription.id.desc())).scalars().all()
    return {"items": [_out(s) for s in rows]}


@router.post("", status_code=201)
@traced
def create_webhook(body: WebhookIn, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(require_role(Role.ADMIN))):
    bad = [e for e in body.events.split(",") if e and e not in ALL_EVENTS]
    if bad:
        raise HTTPException(status_code=422, detail=f"未知事件：{bad}；可选 {list(ALL_EVENTS)}")
    s = WebhookSubscription(**body.model_dump(), created_by=user.name)
    db.add(s)
    db.commit()
    db.refresh(s)
    from app.audit.audit_log import write_audit
    write_audit(db, kind="webhook", action="create", user_id=user.name, ai_or_human="human",
                verdict={"webhook_id": s.id, "url": s.url, "events": s.events})
    return _out(s)


@router.delete("/{webhook_id}")
@traced
def delete_webhook(webhook_id: int, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(require_role(Role.ADMIN))):
    s = db.get(WebhookSubscription, webhook_id)
    if s is None:
        raise HTTPException(status_code=404, detail="订阅不存在")
    db.delete(s)
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="webhook", action="delete", user_id=user.name, ai_or_human="human",
                verdict={"webhook_id": webhook_id, "url": s.url})
    return {"deleted": webhook_id}
