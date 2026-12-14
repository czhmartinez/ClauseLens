"""审批意见的业务子类、编辑草稿和不可变发布版本。"""
from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType


class OpinionSubtype(Base):
    __tablename__ = 'opinion_subtype'
    __table_args__ = (UniqueConstraint('category_id', 'name'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[str] = mapped_column(ForeignKey('rule_category.id'), index=True)
    name: Mapped[str] = mapped_column(String(128))
    condition: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    version: Mapped[int] = mapped_column(Integer, default=1)


class OpinionTemplate(Base):
    __tablename__ = 'opinion_template'
    __table_args__ = (Index('uq_opinion_default', 'subtype_id', unique=True,
                           postgresql_where=text('is_default'), sqlite_where=text('is_default = 1')),)
    id: Mapped[int] = mapped_column(primary_key=True)
    subtype_id: Mapped[int] = mapped_column(ForeignKey('opinion_subtype.id'), index=True)
    name: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    fields: Mapped[list] = mapped_column(JSONType)
    requirements: Mapped[str] = mapped_column(Text, default='')
    version: Mapped[int] = mapped_column(Integer, default=1)
    published_version: Mapped[int | None] = mapped_column(Integer)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class OpinionTemplateRevision(Base):
    __tablename__ = 'opinion_template_revision'
    __table_args__ = (UniqueConstraint('template_id', 'version'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    template_id: Mapped[int] = mapped_column(ForeignKey('opinion_template.id'), index=True)
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict] = mapped_column(JSONType)
    published_by: Mapped[str] = mapped_column(String(64))
    published_at: Mapped[datetime] = mapped_column(server_default=func.now())
