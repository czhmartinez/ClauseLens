"""友空间同表单附件接入：复用附件解析和核对，保留内容版本与人工指定类型。"""
from __future__ import annotations

import hashlib
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.config import get_settings
from app.core import yonyou_form
from app.db import release_conn
from app.models import Contract
from app.services import attachments


def _identity(file):
    url = urlsplit(file.get("url") or "")
    source = file.get("file_key") or f"{url.netloc}{url.path}:{file.get('name', '')}"
    return hashlib.sha256(source.encode()).hexdigest()


def file_record(file, data, uploader, settings):
    name = file.get("name") or "附件"
    if len(data) > settings.attachment_max_mb * 1024 * 1024:
        raise ValueError(f"附件超过 {settings.attachment_max_mb}MB 上限")
    parsed, info = attachments.parse_attachment(name, data, settings)
    record = attachments.build_record(name, len(data), parsed, info, uploader)
    record.update(form_source=_identity(file), content_sha256=hashlib.sha256(data).hexdigest())
    return record


def _same_file(existing, record):
    if existing.get("content_sha256"):
        return existing["content_sha256"] == record["content_sha256"]
    # 存量手动上传没存内容哈希，只能按文件名加字节数认
    return existing.get("filename") == record["filename"] and existing.get("size") == record["size"]


def merge_records(current, incoming, limit):
    merged, warnings = list(current), []
    for record in incoming:
        prior = [a for a in merged if a.get("form_source") == record["form_source"]]
        if any(a.get("content_sha256") == record.get("content_sha256") and
               a["parse"]["status"] == record["parse"]["status"] for a in prior):
            continue
        # 同一文件已由人手动上传、或经另一张表单接入过（同内容的合同会复用同一份记录）
        if record.get("content_sha256") and any(
                _same_file(a, record) for a in merged if a.get("form_source") != record["form_source"]):
            continue
        if len(merged) >= limit:
            warnings.append(f"{record['filename']} 未接入：已达到 {limit} 个附件上限，请在附件核对中处理。")
            continue
        if prior:
            warnings.append(f"{record['filename']} 内容或解析结果有变更，已保留各版本，请核对后删除失效版本。")
        merged.append(record)
    return merged, warnings


def companions(files, main_file):
    """合同正文以外、去掉重复的表单文件：接入页预告与实际接入用同一份清单。"""
    seen, out = {_identity(main_file)}, []
    for file in files:
        identity = _identity(file)
        if identity not in seen:
            seen.add(identity)
            out.append(file)
    return out


def import_companions(db, contract_id, files, main_file, uploader):
    settings = get_settings()
    incoming, warnings = [], []
    release_conn(db)
    for file in companions(files, main_file):
        if len(incoming) >= settings.attachment_max_files:
            warnings.append(f"{file['name']} 未接入：表单附件超过 {settings.attachment_max_files} 个上限。")
            continue
        try:
            data = yonyou_form.download_file(file["url"])
            record = file_record(file, data, uploader, settings)
        except Exception as exc:  # 单附件下载/解析失败仍须展示，其余文件继续接入。
            message = str(exc) if isinstance(exc, (attachments.AttachmentFormatError, ValueError)) else type(exc).__name__
            record = attachments.build_record(file["name"], 0, None, {}, uploader,
                                              error=f"友空间附件接入失败：{message}。可在附件核对中重新上传。")
            record.update(form_source=_identity(file), content_sha256=None)
            warnings.append(f"{file['name']} 接入失败，请在附件核对中查看并重新上传。")
        incoming.append(record)
    contract = db.execute(select(Contract).where(Contract.id == contract_id).with_for_update()
                          .execution_options(populate_existing=True)).scalar_one()
    raw = dict(contract.extracted_facts or {})
    merged, merge_warnings = merge_records(raw.get("attachments", []), incoming, settings.attachment_max_files)
    raw["attachments"] = merged
    raw["form_attachment_warnings"] = list(dict.fromkeys(warnings + merge_warnings))
    contract.extracted_facts = raw
    flag_modified(contract, "extracted_facts")
    db.commit()
    return {"count": len(merged), "warnings": raw["form_attachment_warnings"]}
