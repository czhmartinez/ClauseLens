"""审查纠错表（review_feedback，P2.4 纠错晶体化）。

法务对审查结果（内规规则判定 / 常法风险）的纠错：误判（系统报违反/风险但实为合规）、
漏判（系统未报但实有风险）、改法（系统建议不当、法务给正确修订）。
纠错可一键"沉淀"为新规则/评测用例，规则库自我进化（竞对无此闭环的差异化能力）。

红线：纠错内容由法务人工录入，不编造；沉淀为新规则默认 needs_review=True 待归口确认后才生效。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType


class ReviewFeedback(Base):
    __tablename__ = "review_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("review_record.id"), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)   # internal_rule | legal_risk
    target_key: Mapped[str] = mapped_column(String(128), nullable=False)   # rule_id 或 legal-{i}
    target_name: Mapped[str | None] = mapped_column(String(255))           # 规则名/常法 issue（冗余便于列表）
    kind: Mapped[str] = mapped_column(String(16), nullable=False)          # false_positive误判 | missed漏判 | wrong_fix改法
    system_output: Mapped[str | None] = mapped_column(Text)                # 系统原输出（判定/建议）
    correction: Mapped[str] = mapped_column(Text, nullable=False)          # 法务纠错内容（正确判定/正确修订）
    comment: Mapped[str | None] = mapped_column(Text)                      # 备注
    crystallized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # 是否已沉淀
    crystallized_to: Mapped[dict | None] = mapped_column(JSONType)         # 沉淀去向 {type: rule|eval, id}
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
