"""Webhook 推送服务（P2.5）：事件发生时向订阅方 POST 推送（HMAC 签名）。

- ``emit(db, event, payload)``：找到订阅了该 event 且 enabled 的订阅，逐个 POST。
- 签名：``X-Signature: sha256=HMAC(secret, body)``（订阅方校验推送真实性）。
- 容错：单个订阅失败（网络/4xx/5xx）只记日志、不影响主流程（审查不被推送拖垮）。

红线：payload 只含**审查元数据**（review_id/门槛/风险等级/合同 id/文件名），
**不含合同正文**——推送不外泄合同内容。
"""
from __future__ import annotations

from app.request_tracing import traced

import hashlib
import hmac
import json
import logging

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WebhookSubscription

log = logging.getLogger(__name__)

REVIEW_COMPLETED = "review.completed"
RISK_HIGH = "risk.high"
ALL_EVENTS = (REVIEW_COMPLETED, RISK_HIGH)


def _sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


@traced
def emit(db: Session, event: str, payload: dict) -> int:
    """向订阅了 ``event`` 的订阅方推送 payload。返回成功推送数。"""
    rows = db.execute(
        select(WebhookSubscription).where(WebhookSubscription.enabled.is_(True))
    ).scalars().all()
    targets = [s for s in rows if event in (s.events or "").split(",")]
    if not targets:
        return 0

    body = json.dumps({"event": event, "data": payload}, ensure_ascii=False).encode("utf-8")
    sent = 0
    for s in targets:
        headers = {"Content-Type": "application/json", "X-Event": event}
        if s.secret:
            headers["X-Signature"] = _sign(s.secret, body)
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.post(s.url, content=body, headers=headers)
            if resp.status_code < 400:
                sent += 1
            else:
                log.warning("webhook 推送失败 %s → %s：HTTP %s", event, s.url, resp.status_code)
        except Exception as exc:  # noqa: BLE001
            log.warning("webhook 推送异常 %s → %s：%s", event, s.url, exc)
    return sent
