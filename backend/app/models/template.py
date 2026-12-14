"""制式合同模板表（contract_template）。

制式合同预置内容已经法务/财务认可：合同显式标记为某模板（用户选择 / 友空间传 code）后，
系统与模板做确定性 diff（services/template_deviation），预置内容（未变条款）内规免审。
- code 是友空间对接的字典键（is_standard=1 时 template_code 必填，按 code 精准匹配）。
- 模板预置内容的占位符（【】/____/××× 等）识别规则见 template_deviation._PLACEHOLDER_RE。
- 红线3：模板文本由管理员/法务显式录入，不编造；version 改版留痕（审计）。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ContractTemplate(Base):
    __tablename__ = "contract_template"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)  # 友空间字典键
    name: Mapped[str] = mapped_column(String(255), nullable=False)          # 模板名（如「设备采购合同（年度）」）
    ctype: Mapped[str | None] = mapped_column(String(128), index=True)      # 适用合同类型；None=通用
    version: Mapped[str] = mapped_column(String(32), default="1.0", nullable=False)
    full_text: Mapped[str] = mapped_column(Text, nullable=False)            # 模板正文（含占位符）
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
