"""制式合同认定信号：文件里的制式水印、友空间表单「是否使用标准模板」、接入时人工勾选。

任一信号都只触发「按正文选范本、与范本逐条比对」；免不免审仍由比对结果（零实质偏离）决定，信号本身不放行。
表单选「否」不当否决：该字段目前在表单里隐藏、恒为默认值「否」。两个信号矛盾时写提示，交审批人核对。
结果存 ``extracted_facts.standard_signals``，只对此后接入的合同生效。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.config import get_settings
from app.core.parsing.text_normalize import normalize_blocks
from app.models import Contract, WatermarkReference
from app.services.integration_match import resolve_template


def references(db) -> list:
    # 图像库在 [ocr] 依赖组里，与 OCR 引擎一样用到时才加载
    from app.core.parsing import watermark
    out = []
    for row in db.execute(select(WatermarkReference).order_by(WatermarkReference.id)).scalars():
        ref = watermark.reference(row.name, row.image)
        if ref is not None:
            out.append(ref)
    return out


def detect_watermark(db, filename: str, data: bytes) -> dict:
    from app.core.parsing import watermark
    settings = get_settings()
    return watermark.detect(filename or "", data, references(db),
                            object_min=settings.watermark_object_min, raster_min=settings.watermark_raster_min)


def notes(watermark: dict | None, form_flag: dict | None, template_info: dict | None) -> list[str]:
    out = []
    wm_found = bool(watermark and watermark.get("found"))
    if wm_found and form_flag and form_flag.get("value") == "否":
        out.append(f"文件带制式水印，但表单「{form_flag.get('field')}」选的是「否」，请核对是否套用了制式范本。")
    if form_flag and form_flag.get("value") == "是" and watermark and watermark.get("checked") and not wm_found:
        out.append(f"表单「{form_flag.get('field')}」选了「是」，但文件里没有识别到制式水印，请核对。")
    if watermark and watermark.get("note") and not wm_found:
        out.append(watermark["note"] + "。")
    if template_info and template_info.get("matched") is False and (wm_found or (form_flag or {}).get("value") == "是"):
        out.append(f"有制式信号，但未选定范本：{template_info.get('reason')}")
    return out


def for_upload(db, *, filename: str, data: bytes | None, parsed, ctype: str | None,
               manual: bool, form_flag: dict | None = None) -> tuple[int | None, dict]:
    """接入时识别水印；没有人工指定范本且有制式信号时按正文选范本。返回 (自动选中的模板 id, 信号记录)。"""
    watermark = detect_watermark(db, filename, data) if data else None
    triggered = bool(watermark and watermark.get("found")) or (form_flag or {}).get("value") == "是"
    template, info = None, None
    if triggered and not manual:
        blocks, _ = normalize_blocks(parsed.blocks or [], merge_wrapped=parsed.source in ("pdf", "pdf-ocr"))
        template, info = resolve_template(db, ctype=ctype, full_text="\n".join(blocks),
                                          is_standard=True, template_code=None)
    signals = {"watermark": watermark, "form_flag": form_flag, "manual": manual,
               "template_auto": ({**info, "template": {"code": template.code, "name": template.name}}
                                 if template is not None else info),
               "notes": notes(watermark, form_flag, info)}
    return (template.id if template is not None else None), signals


def add_form_flag(db, contract_id: int, form_flag: dict | None) -> None:
    """友空间表单接入：合同落库后补上表单「是否使用范本」的取值，并按两个信号重算提示。"""
    contract = db.get(Contract, contract_id)
    signals = dict((contract.extracted_facts or {}).get("standard_signals") or {})
    signals["form_flag"] = form_flag
    signals["notes"] = notes(signals.get("watermark"), form_flag, signals.get("template_auto"))
    record(db, contract_id, signals)


def record(db, contract_id: int, signals: dict) -> None:
    contract = db.execute(select(Contract).where(Contract.id == contract_id).with_for_update()
                          .execution_options(populate_existing=True)).scalar_one()
    facts = dict(contract.extracted_facts or {})
    facts["standard_signals"] = signals
    contract.extracted_facts = facts
    flag_modified(contract, "extracted_facts")
    db.commit()
