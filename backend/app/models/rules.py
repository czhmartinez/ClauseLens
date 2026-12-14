"""规则与类型表（rule_category / rule / contract_type / rule_change_log）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, LargeBinary, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType


class RuleCategory(Base):
    __tablename__ = "rule_category"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # 如 "cat1"
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), default="1.0", nullable=False)


class Rule(Base):
    __tablename__ = "rule"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # rule_id 如 RAW-PURCHASE-014
    category_id: Mapped[str] = mapped_column(
        ForeignKey("rule_category.id"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    condition: Mapped[str] = mapped_column(Text, nullable=False)
    judge_method: Mapped[str] = mapped_column(String(16), nullable=False)  # 确定性|混合|LLM
    severity: Mapped[str] = mapped_column(String(8), nullable=False, default="中")  # 高|中|低
    owner_dept: Mapped[str | None] = mapped_column(String(32))
    evidence_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    remediation: Mapped[str | None] = mapped_column(Text)
    standard_position: Mapped[dict | None] = mapped_column(JSONType)
    legal_basis_refs: Mapped[list | None] = mapped_column(JSONType)
    check_params: Mapped[dict | None] = mapped_column(JSONType)
    screening_explanation: Mapped[str | None] = mapped_column(Text)
    is_spine: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 锁定约定①：judge_method 分类存疑时置 True 标出待人工确认，不自行改判。
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), default="1.0", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now()
    )


class ContractType(Base):
    """ctype_index：合同类型 → 规则集映射。"""

    __tablename__ = "contract_type"

    name: Mapped[str] = mapped_column(String(128), primary_key=True)
    category_id: Mapped[str] = mapped_column(
        ForeignKey("rule_category.id"), nullable=False, index=True
    )


class FormCtypeMap(Base):
    """友空间审批单模板（``pk_bo``）→ 本系统合同类型。

    每类合同在友空间是一张独立的审批单模板，从表单按钮进来时 ``pk_bo`` 就在地址上，
    落地即可按它预选类型，不必等解析后再由 AI 读正文判定。管理员在设置页维护。
    """

    __tablename__ = "form_ctype_map"

    pk_bo: Mapped[str] = mapped_column(String(64), primary_key=True)
    form_name: Mapped[str] = mapped_column(String(128), nullable=False)
    ctype: Mapped[str] = mapped_column(String(128), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class FormFieldMap(Base):
    """友空间表单字段编码 → 三方对齐里的用途（合同公司、供应商、合同名称、编号、金额）。

    字段编码是「拼音首字母_建字段时间戳」，同一前缀可能对应不同字段，必须按完整编码对照；
    从同一张表单复制出来的表单沿用原编码，所以一条对照能覆盖多张同源表单。管理员在设置页维护。
    """

    __tablename__ = "form_field_map"

    column_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    # 是否类字段（如「是否使用标准模板」）表示「是」的存储值：下拉框存的是选项编码，不是文字
    match_value: Mapped[str | None] = mapped_column(String(64))
    updated_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class WatermarkReference(Base):
    """登记的制式水印图案：合同文件里识别到其中任一图案，即视为套用了公司制式样式（触发与范本比对）。"""

    __tablename__ = "watermark_reference"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    image: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)   # PNG
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RuleChangeLog(Base):
    __tablename__ = "rule_change_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    rule_id: Mapped[str] = mapped_column(ForeignKey("rule.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)  # create|update|enable|disable
    before: Mapped[dict | None] = mapped_column(JSONType)
    after: Mapped[dict | None] = mapped_column(JSONType)
    operator: Mapped[str | None] = mapped_column(String(64))
    approved_by: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(server_default=func.now())
