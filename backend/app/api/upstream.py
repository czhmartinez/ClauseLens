"""Provider-neutral intake. Upstream systems push normalized data; we never fetch their URLs."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.contracts import (
    DATA_NOTICE_VERSION, _parse_upload, _persist, _record_data_notice, _upload_limit_bytes,
    enforce_upload_limit,
)
from app.audit.audit_log import write_audit
from app.core.llm.router import Sensitivity
from app.core.parsing.models import ParsedDocument
from app.deps import CurrentUser, get_current_user, get_db
from app.models import Contract, ReviewRecord
from app.services.form_alignment import ROLES
from app.services.integration_match import known_types, resolve_sensitivity, resolve_template

class SubmissionRoute(APIRoute):
    """Do not put submitted contract data into the validation response."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                details = [{"loc": list(e["loc"][:-1] if e["type"] == "extra_forbidden" else e["loc"]),
                            "type": e["type"]} for e in exc.errors()]
                raise HTTPException(422, details) from exc

        return handle


router = APIRouter(prefix="/integration/v1", tags=["integration"], route_class=SubmissionRoute)
TrimmedValue = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
SensitivityCode = Literal["standard", "trade_secret", "overseas_sensitive", "classified"]
FIELD_VALUE = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
SENSITIVITIES = {
    "standard": Sensitivity.GENERAL,
    "trade_secret": Sensitivity.TRADE_SECRET,
    "overseas_sensitive": Sensitivity.OVERSEAS_SENSITIVE,
    "classified": Sensitivity.CLASSIFIED,
}
RANK = {member.value: i for i, member in enumerate(SENSITIVITIES.values())}
CODE_FOR = {member.value: code for code, member in SENSITIVITIES.items()}
_CLASSIFICATION_HEADER = re.compile(
    r"^\s*(?:密级\s*[:：]\s*(?:绝密|机密|秘密)(?:级)?|"
    r"(?:security\s+)?classification\s*:\s*(?:top secret|secret|classified))\s*$",
    re.IGNORECASE | re.MULTILINE,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class UpstreamReference(StrictModel):
    system: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    record_id: TrimmedValue
    revision: TrimmedValue


class TextDocument(StrictModel):
    kind: Literal["text"]
    text: Annotated[str, StringConstraints(min_length=1, max_length=2_000_000)]
    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=220)] | None = None

    @model_validator(mode="after")
    def nonempty_text(self):
        if not self.text.strip():
            raise ValueError("Contract text is blank.")
        return self


class FileDocument(StrictModel):
    kind: Literal["file"]
    file_base64: str = Field(min_length=4)
    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=220)]


class ApprovalFields(StrictModel):
    # Values have known business meaning, independent of the upstream field identifiers.
    contract_company: FIELD_VALUE | None = Field(None, description="Buyer legal name")
    supplier: FIELD_VALUE | None = Field(None, description="Supplier legal name")
    contract_name: FIELD_VALUE | None = None
    contract_no: FIELD_VALUE | None = None
    contract_amount: FIELD_VALUE | None = Field(None, description="Total including tax, in contract currency")


class UpstreamContractIn(StrictModel):
    source: UpstreamReference
    document: Annotated[TextDocument | FileDocument, Field(discriminator="kind")]
    contract_type: TrimmedValue | None = None
    sensitivity: SensitivityCode
    data_notice_version: TrimmedValue
    data_notice_accepted: StrictBool
    template_code: TrimmedValue | None = None
    approval_fields: ApprovalFields | None = None


class Receipt(StrictModel):
    source: UpstreamReference
    contract_id: int
    review_id: int | None
    status: Literal["imported", "review_recorded"]
    replayed: bool
    contract_type: str | None
    sensitivity: SensitivityCode
    sensitivity_raised: bool
    open_path: str


def _digest(*parts: object) -> str:
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _plain_filename(name: str | None) -> str | None:
    if name and (any(x in name for x in ("/", "\\", ":")) or name in {".", ".."}
                 or any(ord(x) < 32 or ord(x) == 127 for x in name)):
        raise HTTPException(422, "filename must be a plain file name.")
    return name


def _parse_document(document: TextDocument | FileDocument) -> ParsedDocument:
    if isinstance(document, TextDocument):
        return ParsedDocument(blocks=document.text.splitlines(), source="text")
    filename = _plain_filename(document.filename)
    if not filename or not filename.lower().endswith((".pdf", ".docx", ".txt")):
        raise HTTPException(422, "Supported file extensions: .pdf, .docx, .txt.")
    if len(document.file_base64) > ((_upload_limit_bytes() + 2) // 3) * 4:
        raise HTTPException(413, "Contract file exceeds upload limit.")
    try:
        data = base64.b64decode(document.file_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, "file_base64 must be valid base64.") from exc
    if not data:
        raise HTTPException(422, "Contract file is empty.")
    enforce_upload_limit(data)
    try:
        return _parse_upload(filename, data, ocr_fallback=True)
    except Exception as exc:
        raise HTTPException(422, "Contract file could not be parsed.") from exc


def _existing(db: Session, key: str, user: CurrentUser) -> Contract | None:
    return db.scalar(select(Contract).where(Contract.upstream_key == key, Contract.uploader == user.name))


def _receipt(db: Session, contract: Contract, replayed: bool) -> Receipt:
    latest = db.scalar(select(ReviewRecord.id).where(ReviewRecord.contract_id == contract.id)
                       .order_by(ReviewRecord.id.desc()).limit(1))
    meta = contract.upstream_submission or {}
    return Receipt(
        source=UpstreamReference.model_validate(meta["source"]), contract_id=contract.id,
        review_id=latest, status="review_recorded" if latest is not None else "imported",
        replayed=replayed, contract_type=contract.ctype, sensitivity=CODE_FOR[contract.sensitivity],
        sensitivity_raised=bool(meta.get("sensitivity_raised")), open_path=f"/intake?contract={contract.id}",
    )


def _verify_replay(contract: Contract, request_hash: str) -> None:
    if (contract.upstream_submission or {}).get("request_sha256") != request_hash:
        raise HTTPException(409, "This revision already exists with different data. Submit a new revision.")


@router.get("/capabilities")
def capabilities(_: CurrentUser = Depends(get_current_user)):
    return {
        "version": "1", "document_formats": ["text", "txt", "pdf", "docx"],
        "contract_types": known_types(), "sensitivity": list(SENSITIVITIES),
        "approval_fields": list(ApprovalFields.model_fields),
        "data_notice_version": DATA_NOTICE_VERSION, "data_notice_path": "/contracts/data-notice",
        "max_file_bytes": _upload_limit_bytes(), "auto_review": False,
    }


@router.post("/contracts", response_model=Receipt, status_code=201, responses={200: {"model": Receipt}})
def submit(body: UpstreamContractIn, response: Response, db: Session = Depends(get_db),
           user: CurrentUser = Depends(get_current_user)):
    if body.data_notice_version != DATA_NOTICE_VERSION or body.data_notice_accepted is not True:
        raise HTTPException(422, "Read and accept the current data notice before submitting.")
    _plain_filename(body.document.filename)
    if isinstance(body.document, FileDocument) and len(body.document.file_base64) > ((_upload_limit_bytes() + 2) // 3) * 4:
        raise HTTPException(413, "Contract file exceeds upload limit.")
    key = _digest(user.id, body.source.system, body.source.record_id, body.source.revision)
    request_hash = _digest(body.model_dump(mode="json"))
    found = _existing(db, key, user)
    if found is not None:
        _verify_replay(found, request_hash)
        response.status_code = 200
        return _receipt(db, found, True)

    if body.contract_type and body.contract_type not in known_types():
        raise HTTPException(422, "Unknown contract_type; see /integration/v1/capabilities.")
    parsed = _parse_document(body.document)
    full_text = "\n".join(parsed.blocks or [])
    if not full_text.strip():
        raise HTTPException(422, "The contract contains no readable text.")
    stated = SENSITIVITIES[body.sensitivity].value
    detected, _, _ = resolve_sensitivity(None, full_text)
    if _CLASSIFICATION_HEADER.search(full_text[:1600]):
        detected = Sensitivity.CLASSIFIED.value
    effective = detected if RANK[detected] > RANK[stated] else stated
    template_id = None
    if body.template_code:
        template, info = resolve_template(db, ctype=body.contract_type, full_text=full_text,
                                          is_standard=True, template_code=body.template_code)
        if template is None:
            raise HTTPException(422, info.get("reason") or "Template unavailable.")
        template_id = template.id

    values = body.approval_fields.model_dump(exclude_none=True) if body.approval_fields else {}
    normalized = {k: {"value": v, "field": ROLES[k][1], "code": k} for k, v in values.items()}
    family_key = "upstream:" + _digest(user.id, body.source.system, body.source.record_id)
    is_ocr = parsed.source == "pdf-ocr"
    try:
        contract = _persist(
            db, parsed=parsed, filename=body.document.filename, ctype=body.contract_type,
            sensitivity=effective, uploader=user.name, template_id=template_id, biz_key=family_key,
            ocr_texts=list(parsed.blocks) if is_ocr else None, scanned_pdf=is_ocr,
            upstream_key=key, upstream_submission={
                "source": body.source.model_dump(), "request_sha256": request_hash,
                "sensitivity_raised": effective != stated, "data_notice_version": DATA_NOTICE_VERSION,
            }, normalized_form_fields=normalized,
        )
    except IntegrityError:
        # Another request may win the DB unique check while this request is parsing.
        db.rollback()
        contract = _existing(db, key, user)
        if contract is None:
            raise
        _verify_replay(contract, request_hash)
        response.status_code = 200
        return _receipt(db, contract, True)

    _record_data_notice(db, contract_id=contract.id, user_name=user.name, sensitivity=effective)
    write_audit(db, kind="integration", action="upstream_v1_import", user_id=user.name,
                contract_id=contract.id, ai_or_human="human",
                verdict={"system": body.source.system, "sensitivity": effective,
                         "normalized_field_count": len(normalized), "source_digest": key})
    return _receipt(db, contract, False)
