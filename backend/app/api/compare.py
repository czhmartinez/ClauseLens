"""合同比对 API（P2.2）。三种来源：上传两份文件 / 粘贴两段文本 / 引用两份已存合同。

- ``POST /compare/text``     粘贴两段文本比对
- ``POST /compare/files``    上传两份文件（docx/pdf/txt，跨格式；扫描件走 OCR）比对
- ``POST /compare/contracts``引用两份已落库合同比对
返回条款级差异（added/deleted/modified/same + token 级增删由前端用 redlineDiff 渲染）。
"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.contracts import _parse_upload, read_upload
from app.api.features import require_feature
from app.core.access import visible_contract
from app.db import get_db
from app.deps import CurrentUser, get_current_user
from app.models import Contract
from app.services.compare_service import compare

router = APIRouter(prefix="/compare", tags=["compare"],
                   dependencies=[Depends(require_feature("feature_compare"))])


def _result(r) -> dict:
    return {
        "added": r.added, "deleted": r.deleted, "modified": r.modified, "unchanged": r.unchanged,
        "old_count": r.old_count, "new_count": r.new_count,
        "diffs": [
            {"kind": d.kind, "old_text": d.old_text, "new_text": d.new_text, "similarity": round(d.similarity, 3)}
            for d in r.diffs
        ],
    }


class TextCompareRequest(BaseModel):
    old_text: str
    new_text: str
    old_label: str | None = None
    new_label: str | None = None


@router.post("/text")
@traced
def compare_text(body: TextCompareRequest, _: CurrentUser = Depends(get_current_user)):
    if not body.old_text.strip() or not body.new_text.strip():
        raise HTTPException(status_code=400, detail="两段文本都不能为空")
    r = compare(body.old_text, body.new_text)
    return {**_result(r), "old_label": body.old_label, "new_label": body.new_label}


@router.post("/files")
@traced
def compare_files(
    old_file: UploadFile = File(...), new_file: UploadFile = File(...),
    _: CurrentUser = Depends(get_current_user),
):
    """跨格式比对：两份文件各自解析成纯文本（含扫描件 OCR 兜底）后比对。"""
    try:
        old_parsed = _parse_upload(old_file.filename or "old", read_upload(old_file), ocr_fallback=True)
        new_parsed = _parse_upload(new_file.filename or "new", read_upload(new_file), ocr_fallback=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=422, detail=f"文件解析失败：{exc}") from exc
    old_text = "\n".join(old_parsed.blocks)
    new_text = "\n".join(new_parsed.blocks)
    if not old_text.strip() or not new_text.strip():
        raise HTTPException(status_code=422, detail="文件解析后无文本内容")
    r = compare(old_text, new_text)
    return {**_result(r), "old_label": old_file.filename, "new_label": new_file.filename,
            "old_ocr": old_parsed.source == "pdf-ocr", "new_ocr": new_parsed.source == "pdf-ocr"}


class ContractCompareRequest(BaseModel):
    old_contract_id: int
    new_contract_id: int


@router.post("/contracts")
@traced
def compare_contracts(body: ContractCompareRequest, db: Session = Depends(get_db),
                      user: CurrentUser = Depends(get_current_user)):
    # 两份合同都必须对当前用户可见（业务岗仅本人上传；否则等于借比对读他人合同全文）
    old = visible_contract(db, body.old_contract_id, user)
    new = visible_contract(db, body.new_contract_id, user)
    r = compare(old.full_text or "", new.full_text or "")
    return {**_result(r), "old_label": old.filename, "new_label": new.filename,
            "old_contract_id": old.id, "new_contract_id": new.id}
