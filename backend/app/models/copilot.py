"""AI 副驾会话表（copilot_session / copilot_message）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType


class CopilotSession(Base):
    __tablename__ = "copilot_session"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contract.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user_account.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class CopilotMessage(Base):
    __tablename__ = "copilot_message"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("copilot_session.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)        # user|assistant
    action: Mapped[str | None] = mapped_column(String(32))               # rewrite|find_internal|...
    scope: Mapped[str | None] = mapped_column(String(16))                # selection|contract|general
    selection: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[dict | None] = mapped_column(JSONType)             # rule_id / 法条出处
    model: Mapped[str | None] = mapped_column(String(64))
    route: Mapped[str | None] = mapped_column(String(32))
    at: Mapped[datetime] = mapped_column(server_default=func.now())
