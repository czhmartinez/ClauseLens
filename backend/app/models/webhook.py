"""Webhook 订阅表（webhook_subscription，P2.5 开放集成）。

外部系统（如用友友空间）订阅事件（审查完成/高危风险），系统在事件发生时 POST 推送到目标 URL。
secret 用于 HMAC 签名（X-Signature 头），订阅方校验推送真实性。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class WebhookSubscription(Base):
    __tablename__ = "webhook_subscription"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    url: Mapped[str] = mapped_column(String(512), nullable=False)          # 推送目标
    events: Mapped[str] = mapped_column(String(255), nullable=False)       # 逗号分隔：review.completed,risk.high
    secret: Mapped[str | None] = mapped_column(String(128))                # HMAC 签名密钥（可选）
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
