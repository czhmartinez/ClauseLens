"""模板定义、分类目录与发布快照；固定正文仅通过具名字段替换。"""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from app.core.rules.ctype_match import match_category
from app.models import OpinionSubtype, OpinionTemplate, OpinionTemplateRevision
from app.services.key_info_service import APPROVAL_FIELD_SCHEMAS

SLOTS = re.compile(r'\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}')
SOURCE_FIELDS = {f['key']: {'key': f['key'], 'label': f['label'], 'hint': f['hint']}
                 for fields in APPROVAL_FIELD_SCHEMAS.values() for f in fields}


class OpinionField(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_]*$')
    label: str = Field(min_length=1)
    type: Literal['text', 'number', 'amount', 'percent', 'date', 'duration', 'choice'] = 'text'
    source: str = 'extract'
    hint: str = ''
    unit: str = ''
    include_unit: bool = False
    decimals: int | None = Field(default=None, ge=0, le=8)
    choices: list[str] = []
    on_missing: Literal['confirm', 'omit_paragraph'] = 'confirm'

    @model_validator(mode='after')
    def validate_source(self):
        if self.source != 'extract' and self.source not in SOURCE_FIELDS:
            raise ValueError('请选择已有合同字段或从原文提取')
        if self.source == 'extract' and not self.hint.strip():
            raise ValueError('从原文提取的字段必须填写提取说明')
        if self.type == 'choice' and not self.choices:
            raise ValueError('选项字段需要填写可选值')
        if self.type == 'duration' and not self.unit.strip():
            raise ValueError('期限字段需要明确日、工作日或月等单位')
        return self


class TemplateContent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1)
    body: str = Field(min_length=1)
    fields: list[OpinionField]
    requirements: str = ''

    @model_validator(mode='after')
    def validate_slots(self):
        keys = [f.key for f in self.fields]
        labels = [f.label.strip() for f in self.fields]
        if len(keys) != len(set(keys)) or len(labels) != len(set(labels)):
            raise ValueError('字段名称不能重复')
        slots = set(SLOTS.findall(self.body))
        if slots != set(keys):
            raise ValueError('正文中的字段与字段配置必须一一对应')
        remainder = SLOTS.sub('', self.body)
        if '{{' in remainder or '}}' in remainder:
            raise ValueError('正文包含无效字段，请通过插入字段设置')
        return self


def subtype_out(row):
    return {k: getattr(row, k) for k in ('id', 'category_id', 'name', 'condition', 'enabled', 'version')}


def template_out(row):
    return {k: getattr(row, k) for k in ('id', 'subtype_id', 'name', 'body', 'fields', 'requirements',
            'version', 'published_version', 'enabled', 'is_default')}


def revision_content(db, row):
    revision = db.scalar(select(OpinionTemplateRevision).where(
        OpinionTemplateRevision.template_id == row.id,
        OpinionTemplateRevision.version == row.published_version))
    return revision.content if revision else None


def catalog(db, ctype):
    category_id = match_category(db, ctype or '').category_id
    subtypes = db.scalars(select(OpinionSubtype).where(OpinionSubtype.category_id == category_id)
                         .order_by(OpinionSubtype.id)).all() if category_id else []
    templates = []
    for subtype in subtypes:
        if not subtype.enabled:
            continue
        rows = db.scalars(select(OpinionTemplate).where(OpinionTemplate.subtype_id == subtype.id,
            OpinionTemplate.enabled.is_(True), OpinionTemplate.published_version.is_not(None)).order_by(OpinionTemplate.id)).all()
        for row in rows:
            templates.append({'id': row.id, 'subtype_id': subtype.id, 'is_default': row.is_default,
                              'published_version': row.published_version, **revision_content(db, row)})
    return {'category_id': category_id, 'subtypes': [subtype_out(s) for s in subtypes if s.enabled], 'templates': templates}


def active_catalog(db, ctype):
    data = catalog(db, ctype)
    # 草稿不改变现有生成；已发布的分类即使用模板流程，停用后也不能悄悄回到自由摘录。
    category_id = data['category_id']
    exists = db.scalar(select(OpinionTemplate.id).join(OpinionSubtype).where(
        OpinionSubtype.category_id == category_id, OpinionTemplate.published_version.is_not(None)).limit(1))
    return data if exists is not None else None
