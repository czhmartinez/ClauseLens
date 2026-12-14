"""制式合同模板库 API。

- ``GET    /templates``              模板列表（登录即可；接入页下拉 / 友空间字典同源）
- ``GET    /templates/{id}``         详情（含全文）
- ``POST   /templates``              新建（粘贴文本；管理员/法务）
- ``POST   /templates/upload``       新建（docx/pdf/txt 文件，复用上传解析管线；管理员/法务）
- ``PUT    /templates/{id}``         编辑（内容变更未显式升版本号 → 自动 bump 末位；管理员/法务）
- ``POST   /templates/{id}/toggle``  启停（管理员/法务）
- ``DELETE /templates/{id}``         删除（仅管理员；被合同引用 → 409 建议停用）

红线3：模板文本由管理员/法务显式录入，不编造；所有写操作走 write_audit 留痕。
权限口径（写=管理员/法务）：归口拍板 4 确认后可收窄，对齐 clauses 范式实现。
"""
from __future__ import annotations

from app.request_tracing import traced

import base64
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, field_validator
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.api.contracts import _parse_upload, read_upload
from app.audit.audit_log import write_audit
from app.core.roles import Role
from app.db import get_db
from app.deps import CurrentUser, get_current_user, require_role
from app.models import Contract, ContractTemplate, WatermarkReference

router = APIRouter(prefix="/templates", tags=["templates"])

_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")   # 友空间字典键：ASCII slug


def _check_code(code: str) -> str:
    code = (code or "").strip()
    if not _CODE_RE.match(code):
        raise HTTPException(status_code=422,
                            detail="code 须为 ASCII 字母/数字/中划线/下划线（1-64 位），作友空间字典键")
    return code


def _bump_version(version: str) -> str:
    """内容变更未显式给新版本号时自动 bump 末位（1.0→1.1；非数字末位 → 追加 .1）。"""
    head, _, tail = (version or "1.0").rpartition(".")
    if tail.isdigit():
        return f"{head}.{int(tail) + 1}" if head else f"1.{int(tail) + 1}"
    return f"{version}.1"


class TemplateIn(BaseModel):
    code: str
    name: str
    ctype: str | None = None
    version: str = "1.0"
    full_text: str

    @field_validator("name")
    @classmethod
    def _name_nonempty(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("name 不能为空")
        return v.strip()

    @field_validator("full_text")
    @classmethod
    def _text_nonempty(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("full_text 不能为空")
        return v


class TemplateUpdate(BaseModel):
    expected_version: str
    name: str | None = None
    ctype: str | None = None
    version: str | None = None
    full_text: str | None = None


class TemplateToggle(BaseModel):
    expected_version: str


def _out(t: ContractTemplate, *, with_text: bool = False) -> dict:
    d = {
        "id": t.id, "code": t.code, "name": t.name, "ctype": t.ctype,
        "version": t.version, "is_active": t.is_active, "created_by": t.created_by,
        "n_chars": len(t.full_text or ""),
        "preview": (t.full_text or "")[:120],
    }
    if with_text:
        d["full_text"] = t.full_text
    return d


@router.get("")
@traced
def list_templates(
    ctype: str | None = None, active: bool | None = Query(None),
    q: str | None = None,
    db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user),
):
    """模板列表。``active`` 不传=全部（管理页），true=仅启用（接入页下拉/友空间字典）。"""
    stmt = select(ContractTemplate)
    if active is not None:
        stmt = stmt.where(ContractTemplate.is_active.is_(active))
    if ctype:
        stmt = stmt.where(or_(ContractTemplate.ctype == ctype, ContractTemplate.ctype.is_(None)))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(ContractTemplate.name.ilike(like), ContractTemplate.code.ilike(like)))
    rows = db.execute(stmt.order_by(ContractTemplate.code, ContractTemplate.id)).scalars().all()
    return {"items": [_out(t) for t in rows], "total": len(rows)}


# ---- 制式水印图案：合同文件里识别到即视为套用公司制式样式，触发与范本比对（免不免审仍由比对决定）----
# 路由须写在 /{template_id} 之前，否则 /templates/watermarks 会被当成模板 id。

def _watermark_view(db: Session) -> list[dict]:
    from app.core.parsing import watermark   # 图像库在 [ocr] 依赖组里，与 OCR 引擎一样用到时才加载
    rows = db.execute(select(WatermarkReference).order_by(WatermarkReference.id)).scalars().all()
    return [{"id": r.id, "name": r.name, "created_by": r.created_by,
             "created_at": r.created_at.isoformat() if r.created_at else None,
             "preview": "data:image/png;base64," + base64.b64encode(watermark.preview_png(r.image)).decode()}
            for r in rows]


@router.get("/watermarks")
@traced
def list_watermarks(db: Session = Depends(get_db),
                    _: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL))):
    return _watermark_view(db)


@router.post("/watermarks")
@traced
def add_watermark(file: UploadFile = File(...), name: str = Form(..., min_length=1, max_length=64),
                  db: Session = Depends(get_db), user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL))):
    """登记一个制式水印图案：可传水印图片，也可传带水印的 Word / PDF / .doc 样例，系统取出其中的水印图。"""
    from app.core.parsing import watermark
    image = watermark.extract_reference_image(file.filename or "", read_upload(file))
    if image is None:
        raise HTTPException(status_code=422,
                            detail="没有在文件里找到水印图案：请上传水印图片（png/jpg），或带图片水印的 Word、PDF 样例")
    row = WatermarkReference(name=name.strip(), image=image, created_by=user.name)
    db.add(row)
    db.commit()
    write_audit(db, kind="template", action="add:watermark", user_id=user.name, ai_or_human="human",
                verdict={"id": row.id, "name": row.name, "source_file": file.filename})
    return _watermark_view(db)


@router.delete("/watermarks/{watermark_id}")
@traced
def delete_watermark(watermark_id: int, db: Session = Depends(get_db),
                     user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL))):
    row = db.get(WatermarkReference, watermark_id)
    if row is None:
        raise HTTPException(status_code=404, detail="该水印图案不存在")
    name = row.name
    db.delete(row)
    db.commit()
    write_audit(db, kind="template", action="delete:watermark", user_id=user.name, ai_or_human="human",
                verdict={"id": watermark_id, "name": name})
    return _watermark_view(db)


@router.get("/{template_id}")
@traced
def get_template(template_id: int, db: Session = Depends(get_db),
                 _: CurrentUser = Depends(get_current_user)):
    t = db.get(ContractTemplate, template_id)
    if t is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    return _out(t, with_text=True)


@router.post("", status_code=201)
@traced
def create_template(body: TemplateIn, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL))):
    code = _check_code(body.code)
    if db.execute(select(ContractTemplate).where(ContractTemplate.code == code)).scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"code 已存在：{code}")
    t = ContractTemplate(code=code, name=body.name, ctype=body.ctype or None,
                         version=body.version or "1.0", full_text=body.full_text,
                         created_by=user.name)
    db.add(t)
    db.commit()
    db.refresh(t)
    write_audit(db, kind="template", action="create", user_id=user.name, ai_or_human="human",
                verdict={"template_id": t.id, "code": t.code, "name": t.name, "version": t.version})
    return _out(t, with_text=True)


@router.post("/upload", status_code=201)
@traced
def upload_template(
    file: UploadFile = File(...),
    code: str = Form(...), name: str = Form(...),
    ctype: str | None = Form(None), version: str = Form("1.0"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL)),
):
    """docx/pdf/txt 模板文件上传：复用合同上传同款解析管线（扫描件 OCR 兜底）。"""
    code = _check_code(code)
    if not (name or "").strip():
        raise HTTPException(status_code=422, detail="name 不能为空")
    if db.execute(select(ContractTemplate).where(ContractTemplate.code == code)).scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"code 已存在：{code}")
    try:
        parsed = _parse_upload(file.filename or "template", read_upload(file), ocr_fallback=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"模板文件解析失败：{exc}") from exc
    full_text = "\n".join(parsed.blocks)
    if not full_text.strip():
        raise HTTPException(status_code=422, detail="模板文件解析后无文本内容")
    t = ContractTemplate(code=code, name=name.strip(), ctype=ctype or None,
                         version=version or "1.0", full_text=full_text, created_by=user.name)
    db.add(t)
    db.commit()
    db.refresh(t)
    write_audit(db, kind="template", action="create", user_id=user.name, ai_or_human="human",
                verdict={"template_id": t.id, "code": t.code, "name": t.name,
                         "version": t.version, "source_file": file.filename,
                         "ocr": parsed.source == "pdf-ocr"})
    return _out(t, with_text=True)


@router.put("/{template_id}")
@traced
def update_template(template_id: int, body: TemplateUpdate, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL))):
    t = db.get(ContractTemplate, template_id)
    if t is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    changes = body.model_dump(exclude_unset=True)
    expected_version = changes.pop("expected_version")
    if not changes:
        raise HTTPException(status_code=400, detail="无可更新字段")
    if "full_text" in changes and not (changes["full_text"] or "").strip():
        raise HTTPException(status_code=422, detail="full_text 不能为空")
    before = {k: getattr(t, k) for k in changes}
    # 内容变更但未显式升版本号 → 自动 bump（版本是审查快照的可追溯锚，不能悄悄变内容）
    if "full_text" in changes and changes["full_text"] != t.full_text and "version" not in changes:
        changes["version"] = _bump_version(t.version)
    changed = db.execute(
        update(ContractTemplate)
        .where(ContractTemplate.id == template_id, ContractTemplate.version == expected_version)
        .values(**changes)
    )
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="模板已被他人更新，请刷新后重试")
    db.commit()
    t = db.get(ContractTemplate, template_id)
    write_audit(db, kind="template", action="update", user_id=user.name, ai_or_human="human",
                verdict={"template_id": template_id, "code": t.code,
                         "changed_fields": sorted(changes.keys()), "version": t.version},
                basis={"before": before, "after": changes})
    return _out(t, with_text=True)


@router.post("/{template_id}/toggle")
@traced
def toggle_template(template_id: int, body: TemplateToggle, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL))):
    t = db.get(ContractTemplate, template_id)
    if t is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    changed = db.execute(
        update(ContractTemplate)
        .where(ContractTemplate.id == template_id, ContractTemplate.version == body.expected_version)
        .values(is_active=not t.is_active, version=_bump_version(body.expected_version))
    )
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="模板已被他人更新，请刷新后重试")
    db.commit()
    t = db.get(ContractTemplate, template_id)
    write_audit(db, kind="template", action="toggle", user_id=user.name, ai_or_human="human",
                verdict={"template_id": template_id, "code": t.code, "is_active": t.is_active})
    return {"id": t.id, "is_active": t.is_active}


@router.delete("/{template_id}")
@traced
def delete_template(template_id: int, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(require_role(Role.ADMIN))):
    t = db.get(ContractTemplate, template_id)
    if t is None:
        raise HTTPException(status_code=404, detail="模板不存在")
    # 被合同引用时禁删（外键 RESTRICT 会 500），如实 409 建议停用——历史合同的可解释性不能断
    refs = db.execute(select(func.count(Contract.id)).where(Contract.template_id == template_id)).scalar_one()
    if refs:
        raise HTTPException(status_code=409,
                            detail=f"模板已被 {refs} 份合同引用，不能删除；可改为停用（停用后新合同不可选，历史记录仍可追溯）")
    code, name = t.code, t.name
    db.delete(t)
    db.commit()
    write_audit(db, kind="template", action="delete", user_id=user.name, ai_or_human="human",
                verdict={"template_id": template_id, "code": code, "name": name})
    return {"deleted": template_id}
