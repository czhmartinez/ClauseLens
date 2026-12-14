"""标准条款库表（clause_library，P2.1）。

按合同类型/风险点组织的标准条款，检测到风险时自动推荐+一键插入；法务自助维护。
红线3：条款文本由法务/管理员显式录入，不编造；source 记录来源（内规/法务/官方模板）。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType


class ClauseLibrary(Base):
    __tablename__ = "clause_library"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ctype: Mapped[str | None] = mapped_column(String(128), index=True)   # 适用合同类型；None=通用
    category: Mapped[str] = mapped_column(String(64), index=True)         # 条款类别（价款/违约/交付/保密/争议…）
    title: Mapped[str] = mapped_column(String(255), nullable=False)       # 条款名
    body: Mapped[str] = mapped_column(Text, nullable=False)               # 条款正文（可含【待补充：字段】占位）
    risk_tags: Mapped[list | None] = mapped_column(JSONType)              # 关联风险点（规则名/常法 issue 关键词）
    source: Mapped[str | None] = mapped_column(String(255))               # 来源（内规/法务/官方模板），不编造
    owner_dept: Mapped[str | None] = mapped_column(String(32))            # 归口（法务/财务/安环）
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), default="1.0", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
