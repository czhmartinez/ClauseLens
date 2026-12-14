"""附件核对 API：上传附件 → 识别类型 → 与合同关键数字确定性比对。

数据落点：``Contract.extracted_facts.attachments``（JSON 列，无 schema 迁移）。
比对结果不落库：每次读取都按当前合同事实重算（纯代码、结果确定），合同要素被修订后自动跟随。
不调用大模型，附件内容不出服务器（图片/扫描件走本地 OCR）。
"""
from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.api.features import require_feature
from app.audit.audit_log import write_audit
from app.config import get_settings
from app.core.access import visible_contract
from app.core.parsing.models import ExtractedFacts
from app.db import get_db
from app.deps import CurrentUser, get_current_user
from app.models import Contract
from app.request_tracing import traced
from app.services import attachments as svc

router = APIRouter(prefix="/contracts", tags=["attachments"],
                   dependencies=[Depends(require_feature("feature_attachments"))])


class KindUpdate(BaseModel):
    kind: str


def _facts(c: Contract) -> ExtractedFacts:
    facts = ExtractedFacts.model_validate(c.extracted_facts or {})
    facts.full_text = facts.cleaned_text or c.full_text or facts.full_text
    return facts


def _locked(db: Session, contract_id: int, user: CurrentUser) -> Contract:
    """写操作：先做可见性校验，再行锁读取，避免两个附件同时上传互相覆盖（sqlite 忽略锁）。"""
    visible_contract(db, contract_id, user)
    return db.execute(select(Contract).where(Contract.id == contract_id).with_for_update()).scalar_one()


def _save(db: Session, c: Contract, attachments: list[dict]) -> None:
    raw = dict(c.extracted_facts or {})
    raw["attachments"] = attachments
    c.extracted_facts = raw
    flag_modified(c, "extracted_facts")     # JSON 列整体换值也要显式标脏，否则不发 UPDATE
    db.commit()
    db.refresh(c)


def _view(c: Contract) -> dict:
    s = get_settings()
    return {"contract_id": c.id, **svc.present(_facts(c), s.price_tax_tolerance),
            "import_warnings": (c.extracted_facts or {}).get("form_attachment_warnings", []),
            "limits": {"max_files": s.attachment_max_files, "max_mb": s.attachment_max_mb,
                       "max_pages": s.attachment_max_pages, "ocr_max_pages": s.attachment_ocr_max_pages,
                       "formats": list(svc.SUPPORTED_EXT)}}


@router.get("/{contract_id}/attachments")
@traced
def list_attachments(contract_id: int, db: Session = Depends(get_db),
                     user: CurrentUser = Depends(get_current_user)):
    return _view(visible_contract(db, contract_id, user))


@router.post("/{contract_id}/attachments")
@traced
def upload_attachment(contract_id: int, file: UploadFile = File(...), db: Session = Depends(get_db),
                      user: CurrentUser = Depends(get_current_user)):
    s = get_settings()
    name = file.filename or "附件"
    data = file.file.read()
    if len(data) > s.attachment_max_mb * 1024 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            f"附件超过 {s.attachment_max_mb}MB 上限：{name}")
    c = _locked(db, contract_id, user)
    current = list(_facts(c).attachments)
    if len(current) >= s.attachment_max_files:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"每份合同最多上传 {s.attachment_max_files} 个附件，请先删除不需要的附件。")
    try:
        parsed, info = svc.parse_attachment(name, data, s)
        record = svc.build_record(name, len(data), parsed, info, user.name)
    except svc.AttachmentFormatError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - 解析失败也留一条记录，界面如实显示原因
        record = svc.build_record(name, len(data), None, {"source": name.rsplit(".", 1)[-1].lower()},
                                  user.name, error=str(exc) or exc.__class__.__name__)
    # 友空间表单再接入同一文件时靠它认出已上传，不再重复建一条
    record["content_sha256"] = hashlib.sha256(data).hexdigest()
    _save(db, c, current + [record])
    write_audit(db, kind="contract", action="attachment_add", user_id=user.name, contract_id=c.id,
                ai_or_human="human",
                verdict={"attachment_id": record["id"], "filename": name, "kind": record["kind"],
                         "kind_source": record["kind_source"], "parse": record["parse"]["status"]})
    return _view(c)


@router.patch("/{contract_id}/attachments/{attachment_id}")
@traced
def set_attachment_kind(contract_id: int, attachment_id: str, body: KindUpdate,
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if body.kind not in {k["key"] for k in svc.load_kinds()}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"未知附件类型：{body.kind}")
    c = _locked(db, contract_id, user)
    items = list(_facts(c).attachments)
    att = next((a for a in items if a.get("id") == attachment_id), None)
    if att is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "附件不存在")
    before = att.get("kind")
    att.update(kind=body.kind, kind_source="manual", kind_reason=f"{user.name} 手动指定")
    _save(db, c, items)
    write_audit(db, kind="contract", action="attachment_kind", user_id=user.name, contract_id=c.id,
                ai_or_human="human",
                verdict={"attachment_id": attachment_id, "from": before, "to": body.kind})
    return _view(c)


@router.delete("/{contract_id}/attachments/{attachment_id}")
@traced
def delete_attachment(contract_id: int, attachment_id: str, db: Session = Depends(get_db),
                      user: CurrentUser = Depends(get_current_user)):
    c = _locked(db, contract_id, user)
    items = list(_facts(c).attachments)
    keep = [a for a in items if a.get("id") != attachment_id]
    if len(keep) == len(items):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "附件不存在")
    gone = next(a for a in items if a.get("id") == attachment_id)
    _save(db, c, keep)
    write_audit(db, kind="contract", action="attachment_delete", user_id=user.name, contract_id=c.id,
                ai_or_human="human", verdict={"attachment_id": attachment_id, "filename": gone.get("filename")})
    return _view(c)
