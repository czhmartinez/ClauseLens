"""财务和管理员维护审批模板；试填按合同归属读取，发布保留不可变版本。"""
import json
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.audit_log import write_audit
from app.core.access import visible_contract
from app.core.roles import Role
from app.db import get_db
from app.deps import CurrentUser, require_role
from app.models import OpinionSubtype, OpinionTemplate, OpinionTemplateRevision, RuleCategory
from app.services.opinion_templates import SOURCE_FIELDS, TemplateContent, subtype_out, template_out
from app.services import financial_assessment
from app.core.rules.ctype_match import match_category
from app.request_tracing import traced

router = APIRouter(prefix='/opinion-templates', tags=['opinion-templates'],
                   dependencies=[Depends(require_role(Role.ADMIN, Role.FINANCE))])


class SubtypeIn(BaseModel):
    category_id: str
    name: str = Field(min_length=1)
    condition: str = Field(min_length=1)
    enabled: bool = True


class SubtypeUpdate(SubtypeIn):
    expected_version: int
    enabled: bool = True


class TemplateIn(TemplateContent):
    subtype_id: int
    enabled: bool = True


class TemplateUpdate(TemplateIn):
    expected_version: int
    enabled: bool = True


class PublishIn(BaseModel):
    expected_version: int
    is_default: bool = True


class StarterIn(BaseModel):
    category_id: str


class PreviewIn(TemplateIn):
    contract_id: int


def required(db, model, row_id):
    row = db.get(model, row_id)
    if row is None:
        raise HTTPException(404, '配置不存在')
    return row


def save(db, user, action, data):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '同一分类下的子类名称已存在，请刷新核对') from None
    write_audit(db, kind='opinion_template', action=action, user_id=user.name, ai_or_human='human', verdict=data)


def change(db, model, row_id, version, values):
    required(db, model, row_id)
    try:
        result = db.execute(update(model).where(model.id == row_id, model.version == version)
                            .values(**values, version=version + 1))
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '同一分类下的子类名称已存在') from None
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, '配置已被更新，请刷新后重试')
    db.flush()
    db.expire_all()
    return db.get(model, row_id)


@router.get('')
@traced
def list_all(db: Session = Depends(get_db)):
    return {'categories': [{'id': r.id, 'name': r.name} for r in db.scalars(select(RuleCategory).order_by(RuleCategory.id))],
            'subtypes': [subtype_out(r) for r in db.scalars(select(OpinionSubtype).order_by(OpinionSubtype.id))],
            'templates': [template_out(r) for r in db.scalars(select(OpinionTemplate).order_by(OpinionTemplate.id))],
            'sources': list(SOURCE_FIELDS.values())}


@router.post('/starter')
@traced
def load_starter(body: StarterIn, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(require_role(Role.ADMIN, Role.FINANCE))):
    required(db, RuleCategory, body.category_id)
    seeds = json.loads((Path(__file__).resolve().parents[2] / 'data/opinion_templates/spares.json').read_text())
    created = []
    for seed in seeds:
        subtype = db.scalar(select(OpinionSubtype).where(OpinionSubtype.category_id == body.category_id,
                                                        OpinionSubtype.name == seed['subtype']['name']))
        if subtype is None:
            # 新子类先停用：启用即参与合同匹配，未经财务确认的草稿条件会与现有（可能改过名的）子类同时成立，
            # 让原本能自动匹配的合同落到「未能唯一确定」。财务核对条件、启用子类后再发布模板。
            subtype = OpinionSubtype(category_id=body.category_id, enabled=False, **seed['subtype'])
            db.add(subtype)
            db.flush()
        exists = db.scalar(select(OpinionTemplate.id).where(OpinionTemplate.subtype_id == subtype.id,
                                                          OpinionTemplate.name == seed['template']['name']))
        if exists is None:
            content = TemplateContent.model_validate(seed['template'])
            row = OpinionTemplate(subtype_id=subtype.id, created_by=user.name, **content.model_dump())
            db.add(row)
            created.append(content.name)
    save(db, user, 'load_starter', {'category_id': body.category_id, 'created': created})
    return {'created': created}


@router.post('/preview')
@traced
def preview(body: PreviewIn, db: Session = Depends(get_db), user: CurrentUser = Depends(require_role(Role.ADMIN, Role.FINANCE))):
    c = visible_contract(db, body.contract_id, user)
    subtype = required(db, OpinionSubtype, body.subtype_id)
    if match_category(db, c.ctype or '').category_id != subtype.category_id:
        raise HTTPException(422, '试填合同须属于模板绑定的合同分类')
    spec = {**body.model_dump(exclude={'contract_id'}), 'id': 0, 'published_version': None, 'is_default': True}
    directory = {'category_id': subtype.category_id, 'subtypes': [subtype_out(subtype)], 'templates': [spec]}
    started = time.perf_counter()
    opinion = financial_assessment.generate(db, c, financial_assessment.context(db, c),
        template_catalog=directory, template_selection={'template_id': 0})
    return {**opinion, 'duration_ms': int((time.perf_counter() - started) * 1000)}


@router.post('/subtypes', status_code=201)
@traced
def create_subtype(body: SubtypeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(require_role(Role.ADMIN, Role.FINANCE))):
    required(db, RuleCategory, body.category_id)
    row = OpinionSubtype(**body.model_dump())
    db.add(row)
    save(db, user, 'create_subtype', body.model_dump())
    return subtype_out(row)


@router.put('/subtypes/{subtype_id}')
@traced
def update_subtype(subtype_id: int, body: SubtypeUpdate, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(require_role(Role.ADMIN, Role.FINANCE))):
    original = required(db, OpinionSubtype, subtype_id)
    if original.category_id != body.category_id:
        raise HTTPException(422, '已有子类不能移动到其他合同分类，请在目标分类新建')
    row = change(db, OpinionSubtype, subtype_id, body.expected_version, body.model_dump(exclude={'expected_version'}))
    save(db, user, 'update_subtype', {'subtype_id': subtype_id})
    return subtype_out(row)


@router.post('', status_code=201)
@traced
def create_template(body: TemplateIn, db: Session = Depends(get_db), user: CurrentUser = Depends(require_role(Role.ADMIN, Role.FINANCE))):
    required(db, OpinionSubtype, body.subtype_id)
    row = OpinionTemplate(**body.model_dump(), created_by=user.name)
    db.add(row)
    save(db, user, 'create_template', {'name': body.name, 'subtype_id': body.subtype_id})
    return template_out(row)


@router.put('/{template_id}')
@traced
def update_template(template_id: int, body: TemplateUpdate, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(require_role(Role.ADMIN, Role.FINANCE))):
    original = required(db, OpinionTemplate, template_id)
    if original.subtype_id != body.subtype_id:
        raise HTTPException(422, '已有模板不能移动到其他子类，请复制后绑定')
    row = change(db, OpinionTemplate, template_id, body.expected_version, body.model_dump(exclude={'expected_version'}))
    save(db, user, 'update_draft', {'template_id': template_id, 'version': row.version})
    return template_out(row)


@router.post('/{template_id}/publish')
@traced
def publish(template_id: int, body: PublishIn, db: Session = Depends(get_db),
            user: CurrentUser = Depends(require_role(Role.ADMIN, Role.FINANCE))):
    row = required(db, OpinionTemplate, template_id)
    subtype = db.scalar(select(OpinionSubtype).where(OpinionSubtype.id == row.subtype_id).with_for_update())
    if not subtype.enabled or not row.enabled:
        raise HTTPException(422, '请先启用子类和模板')
    content = TemplateContent.model_validate(template_out(row), extra='ignore').model_dump()
    version = (row.published_version or 0) + 1
    if body.is_default:
        db.execute(update(OpinionTemplate).where(OpinionTemplate.subtype_id == subtype.id,
            OpinionTemplate.id != row.id, OpinionTemplate.is_default.is_(True))
            .values(is_default=False, version=OpinionTemplate.version + 1))
    row = change(db, OpinionTemplate, row.id, body.expected_version,
                 {'published_version': version, 'is_default': body.is_default})
    db.add(OpinionTemplateRevision(template_id=row.id, version=version, content=content, published_by=user.name))
    save(db, user, 'publish', {'template_id': row.id, 'version': version})
    return template_out(row)


@router.get('/{template_id}/versions/{version}')
@traced
def get_revision(template_id: int, version: int, db: Session = Depends(get_db)):
    row = db.scalar(select(OpinionTemplateRevision).where(OpinionTemplateRevision.template_id == template_id,
                                                         OpinionTemplateRevision.version == version))
    if row is None:
        raise HTTPException(404, '模板版本不存在')
    return {'template_id': template_id, 'version': version, **row.content}


@router.get('/{template_id}/versions')
@traced
def list_versions(template_id: int, db: Session = Depends(get_db)):
    required(db, OpinionTemplate, template_id)
    return [{'version': row.version, 'published_by': row.published_by, 'published_at': row.published_at.isoformat(),
             **row.content} for row in db.scalars(select(OpinionTemplateRevision)
             .where(OpinionTemplateRevision.template_id == template_id).order_by(OpinionTemplateRevision.version.desc()))]
