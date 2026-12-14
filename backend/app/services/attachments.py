"""附件独立解析：定标单、评审表、结算单和价格清单与合同字段做确定性比对。

附件不并入合同正文，以免将不同单据的金额误作合同内部冲突。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from decimal import Decimal
from app.core.parsing.extractor import (
    _amount_field_for_header,
    _build_amounts,
    _currency_in,
    _num,
)
from app.core.parsing.models import AmountTable, ExtractedFacts, ParsedDocument
from app.core.parsing.text_normalize import normalize_blocks, tables_from_rows
from app.core.parsing.procurement import (
    compare_fields,
    compare_items,
    contract_procurement,
    extract_procurement,
    _split_companies as _proc_companies,
    norm as _proc_norm,
    numeric as _proc_numeric,
)

from app.services.form_alignment import align

_TYPES_PATH = Path(__file__).resolve().parents[2] / "data" / "attachments" / "attachment_types.json"

SUPPORTED_EXT = (".doc", ".docx", ".pdf", ".xlsx", ".txt", ".png", ".jpg", ".jpeg")
_IMAGE_EXT = (".png", ".jpg", ".jpeg")
_TEXT_KEEP = 20_000         # 附件文本只留这么多用于主体名称核对与预览，不存全文
_EXCERPT = 600

ARCHIVE = "archive"
OK, MISMATCH, CONFIRM = "一致", "不一致", "需确认"


# ---------- 类型识别 ----------

@lru_cache(maxsize=1)
def load_kinds() -> list[dict]:
    data = json.loads(_TYPES_PATH.read_text(encoding="utf-8"))
    return list(data["kinds"])


def kind_meta(key: str) -> dict:
    for k in load_kinds():
        if k["key"] == key:
            return k
    return next(k for k in load_kinds() if k["key"] == ARCHIVE)


def classify(filename: str, text: str) -> tuple[str, str, str]:
    """返回 ``(kind, source, reason)``；source ∈ filename / content / none。"""
    stem = Path(filename or "").stem
    if any(w in stem for w in ("对比规则", "校验规则", "审查规则")):
        return ARCHIVE, "filename", "规则说明文档仅存档"
    for k in load_kinds():
        for kw in k.get("filename_keywords") or []:
            if kw and kw in stem:
                return k["key"], "filename", f"文件名含「{kw}」"
    head = re.sub(r"\s+", "", (text or "")[:400])
    head_clean = re.sub(r"《[^》]{0,80}》", "", head)
    for k in load_kinds():
        for kw in k.get("content_keywords") or []:
            if kw and kw in head_clean:
                return k["key"], "content", f"文件开头出现「{kw}」"
    return ARCHIVE, "none", "未识别到核对单据类型，可手动指定"


# ---------- 解析 ----------

class AttachmentFormatError(ValueError):
    """格式不支持（如 .doc / .xls）：直接拒收，不落库。"""


def _limit_pdf_pages(path: str, max_pages: int) -> tuple[str, int, bool]:
    """超过页数上限时另存前 N 页为临时文件。返回 (待解析路径, 总页数, 是否截断)。"""
    import fitz

    with fitz.open(path) as doc:
        total = doc.page_count
        if total <= max_pages:
            return path, total, False
        part = fitz.open()
        part.insert_pdf(doc, from_page=0, to_page=max_pages - 1)
        fd, cut = tempfile.mkstemp(suffix=".pdf")
        os.close(fd)
        part.save(cut)
        part.close()
        return cut, total, True


def parse_attachment(name: str, data: bytes, settings) -> tuple[ParsedDocument, dict]:
    """解析附件，返回 ``(ParsedDocument, info)``。info 记录页数、是否截断、是否 OCR。"""
    from app.core.parsing import doc_parser, docx_parser, pdf_parser, xlsx_parser

    suffix = Path(name).suffix.lower()
    if suffix == ".xls":
        raise AttachmentFormatError("暂不支持旧版 .xls，请在 Excel 中另存为 .xlsx 后上传。")
    if suffix not in SUPPORTED_EXT:
        raise AttachmentFormatError(
            f"不支持的附件格式「{suffix or '无扩展名'}」，可上传 Word(.doc/.docx)、PDF、Excel(.xlsx)、图片(.png/.jpg)。")
    if suffix == ".doc":
        try:
            parsed = doc_parser.parse_bytes(data)
        except ValueError as exc:
            raise AttachmentFormatError(str(exc)) from exc
        return parsed, {"source": "doc", "pages": None, "parsed_pages": None,
                        "truncated": False, "ocr": False}

    info: dict = {"source": suffix.lstrip("."), "pages": None, "parsed_pages": None,
                  "truncated": False, "ocr": False}
    fd, tmp = tempfile.mkstemp(suffix=suffix)
    cut: str | None = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if suffix == ".docx":
            return docx_parser.parse(tmp), info
        if suffix == ".xlsx":
            parsed = xlsx_parser.parse(tmp, max_rows=settings.attachment_max_rows)
            info["truncated"] = any("未读取" in b or "只读取前" in b for b in parsed.blocks[-2:])
            return parsed, info
        if suffix == ".txt":
            return ParsedDocument(blocks=data.decode("utf-8", errors="ignore").splitlines(), source="text"), info
        if suffix in _IMAGE_EXT:
            from app.core.contract_lock import HeavySlot
            from app.core.ocr import get_ocr_engine
            from app.core.ocr.engine import OCR_SLOT

            with OCR_SLOT, HeavySlot():
                text = get_ocr_engine(settings).recognize(data) or ""
            info.update(ocr=True, source="image-ocr")
            if not text.strip():
                raise ValueError("图片未识别到文字（本地 OCR 不可用或图片不清晰）")
            # 整页一块：版面还原用空行分段，拆成单行会丢掉段落边界
            return ParsedDocument(blocks=[text], source="pdf-ocr"), info

        # PDF：先截前 N 页，再按文本层解析；没有文本层走本地 OCR（再限页数）
        cut, total, truncated = _limit_pdf_pages(tmp, settings.attachment_max_pages)
        info.update(pages=total, parsed_pages=min(total, settings.attachment_max_pages), truncated=truncated)
        try:
            return pdf_parser.parse(cut), info
        except pdf_parser.PdfNoTextLayerError:
            from app.core.ocr import get_ocr_engine, ocr_pdf_pages

            ocr_info: dict = {}
            texts = ocr_pdf_pages(cut, get_ocr_engine(settings),
                                  max_pages=settings.attachment_ocr_max_pages, info=ocr_info)
            if not texts:
                raise ValueError("PDF 无文本层（扫描件），本地 OCR 不可用或未识别到文字") from None
            done = ocr_info.get("ocr_pages") or len(texts)
            info.update(ocr=True, source="pdf-ocr", parsed_pages=done,
                        truncated=truncated or bool(ocr_info.get("truncated")))
            return ParsedDocument(blocks=texts, source="pdf-ocr"), info
    finally:
        for p in {tmp, cut} - {None}:
            try:
                os.unlink(p)
            except OSError:
                pass


# ---------- 金额事实抽取（纯代码） ----------

def _reheader(tbl: list[list[str]]) -> list[list[str]]:
    """Excel/表格常有标题行、表头不在第一行：找到第一行「至少能认出两个金额列」的作为表头。"""
    for i, row in enumerate(tbl[:10]):
        mapped = {f for f in (_amount_field_for_header(c) for c in row) if f}
        if len(mapped) >= 2:
            return tbl[i:]
    return tbl


_TOTAL_ROW = ("合计", "总计", "总金额", "合 计")


def table_detail_sum(tables: list[list[list[str]]]) -> dict | None:
    """明细行金额合计 vs 表内「合计」行：{column, detail_sum, total, rows}。认不出返回 None。"""
    for tbl in tables:
        if len(tbl) < 3:
            continue
        header = tbl[0]
        col = next((i for i, h in enumerate(header) if _amount_field_for_header(h) == "gross_amount"), None)
        if col is None:
            col = next((i for i, h in enumerate(header) if _amount_field_for_header(h) == "net_amount"), None)
        if col is None:
            continue
        details: list[float] = []
        total: float | None = None
        for row in tbl[1:]:
            joined = "".join(row)
            v = _num(row[col]) if col < len(row) else None
            if any(k in joined for k in _TOTAL_ROW):
                total = v
                break
            if "小计" in joined:
                continue
            if v is not None:
                details.append(v)
        if details and total is not None:
            return {"column": header[col], "detail_sum": round(sum(details), 2),
                    "total": total, "rows": len(details)}
    return None


def extract_attachment_facts(parsed: ParsedDocument) -> tuple[dict, str]:
    """返回金额、采购字段、物料明细及规范化全文。"""
    blocks, _ = normalize_blocks(parsed.blocks, merge_wrapped=parsed.source in ("pdf", "pdf-ocr"))
    text = "\n".join(blocks)
    tables = [_reheader(t) for t in parsed.tables if t]
    if parsed.source == "pdf-ocr" and any("\n\n" in b for b in parsed.blocks):
        # 扫描件审批表/评审表经版面还原，键值在表格行的单元格里（「需方名称 示例组织…」）
        procurement = extract_procurement(text, tables_from_rows(blocks), cell_text=True)
    elif parsed.source == "pdf-ocr":
        # 没有版面信息的逐行 OCR：保留原始分行结构以便无冒号键值和跨行单元格还原
        procurement = extract_procurement("\n".join(parsed.blocks or []), parsed.tables)
    else:
        procurement = extract_procurement(text, parsed.tables)
    at = _build_amounts({}, text, tables)
    currency = None
    if at is not None:
        currency = at.currency_declared or next((t["currency"] for t in at.totals if t.get("currency")), None)
    if currency is None:
        currency = _currency_in(text[:3000])
    return {
        "amounts": at.model_dump() if at else None,
        "detail": table_detail_sum(tables),
        "currency": currency,
        "tables": len(tables),
        "procurement": procurement,
    }, text


def build_record(name: str, size: int, parsed: ParsedDocument | None, info: dict,
                 uploader: str, *, error: str | None = None) -> dict:
    """新附件记录（落 extracted_facts.attachments）。解析失败也记一条，界面如实显示失败原因。"""
    facts, text = ({}, "")
    if parsed is not None:
        facts, text = extract_attachment_facts(parsed)
    kind, source, reason = classify(name, text)
    return {
        "id": uuid.uuid4().hex[:12],
        "filename": name,
        "size": size,
        "kind": kind, "kind_source": source, "kind_reason": reason,
        "uploaded_by": uploader,
        "uploaded_at": datetime.now().isoformat(timespec="seconds"),
        "parse": {**info, "status": "failed" if error else "ok", "error": error, "chars": len(text)},
        "facts": facts,
        "text": text[:_TEXT_KEEP],
    }


# ---------- 合同 vs 附件比对（纯代码） ----------

def _fmt(v) -> str | None:
    """金额：千分位两位小数。"""
    if v is None:
        return None
    return f"{v:,.2f}" if isinstance(v, (int, float)) else str(v)


def _pct(v) -> str | None:
    """税率：0.13 → 13%。"""
    return None if v is None else f"{v * 100:g}%"


def _item(key: str, label: str, contract, attachment, status: str, detail: str) -> dict:
    return {"key": key, "label": label, "contract": contract, "attachment": attachment,
            "status": status, "detail": detail}


def _norm_name(s: str) -> str:
    return re.sub(r"[\s（）()【】\[\]·•]", "", s or "")


def _amount(a: AmountTable | None, field: str):
    return getattr(a, field, None) if a is not None else None


def _amount_basis(ca: AmountTable | None, aa: AmountTable | None) -> tuple[str, float | None, float | None]:
    """取双方都有的口径：优先含税合计，其次不含税金额。"""
    for field, label in (("gross_amount", "含税金额"), ("net_amount", "不含税金额")):
        cv, av = _amount(ca, field), _amount(aa, field)
        if cv is not None and av is not None:
            return label, cv, av
    return "金额", _amount(ca, "gross_amount") or _amount(ca, "net_amount"), \
        _amount(aa, "gross_amount") or _amount(aa, "net_amount")


def _att_proc(att: dict) -> dict:
    facts = att.get("facts") or {}
    return facts.get("procurement") or extract_procurement(att.get("text", ""), [])


def _company_keys(value) -> set[str]:
    return {_proc_norm(p) for p in _proc_companies(value)} - {""}


def _award_row_states(att_proc: dict, contract_proc: dict) -> list[dict[str, bool | None]]:
    """定标单每一行的中标供应商、需求组织是不是本合同的卖方、买方；合同或这一行没写的记 None。
    行内没写组织或供应商的取表头值。"""
    cf, c_conf = contract_proc.get("fields", {}), contract_proc.get("conflicts", [])
    af, a_conf = att_proc.get("fields") or {}, att_proc.get("conflicts") or []
    targets = {
        "supplier": set() if "supplier" in c_conf else _company_keys(cf.get("supplier")),
        "organization": ((set() if "organization" in c_conf else _company_keys(cf.get("organization")))
                         | (set() if "buyer" in c_conf else _company_keys(cf.get("buyer")))),
    }
    header = {d: (None if d in a_conf else af.get(d)) for d in targets}

    def state(item: dict, dim: str) -> bool | None:
        keys = _company_keys(item.get(dim) or header[dim])
        if not targets[dim] or not keys:
            return None
        return keys <= targets[dim]

    return [{d: state(it, d) for d in targets} for it in att_proc.get("items") or []]


def _matched_dims(att_procs: list[dict], contract_proc: dict) -> set[str]:
    """合同卖方、买方在这批定标单里至少有一行对得上的那几项（supplier / organization）。"""
    return {d for proc in att_procs for s in _award_row_states(proc, contract_proc) for d, hit in s.items() if hit}


def _scope_award_procurement(att_proc: dict, contract_proc: dict, matched: set[str] | frozenset = frozenset()) -> dict:
    """规则①②先行：定标单明细先按「需求组织 = 合同买方」「中标供应商 = 合同卖方」收敛，再比物料。

    ``matched`` 是同一份合同的全部定标单里对得上的项（:func:`_matched_dims`）。卖方（或买方）在整批定标单里
    一行都对不上，是名称写法不同或附件选错：不按该项收敛，差异由规则①②的比对提示。只要有一份对得上，写法就没有
    问题，其余定标单里对不上的行就是别家的行，照样筛掉——哪怕这一份整份都不是本合同的。
    两项都对上的行记入 ``attributed_rows``：这些行的物料合同里没有要提示漏签；行被收敛过时规则⑥只合计留下的行。
    """
    af, a_conf = att_proc.get("fields") or {}, att_proc.get("conflicts") or []
    items = att_proc.get("items") or []
    states = _award_row_states(att_proc, contract_proc)
    usable = sorted({d for s in states for d, hit in s.items() if hit} | set(matched))
    kept = [i for i, s in enumerate(states) if not any(s[d] is False for d in usable)]
    scoped = {
        **att_proc,
        "fields": dict(af),
        "evidence": dict(att_proc.get("evidence") or {}),
        "items": [items[i] for i in kept],
        "conflicts": list(a_conf),
        "attributed_rows": [n for n, i in enumerate(kept) if all(states[i].values())],
        "dropped_rows": len(items) - len(kept),
    }
    for dim in usable:
        values = {it.get(dim) for it in scoped["items"] if it.get(dim)}
        if len({_proc_norm(v) for v in values}) == 1:
            scoped["fields"][dim] = next(iter(values))
            scoped["conflicts"] = [c for c in scoped["conflicts"] if c != dim]
    if len(kept) < len(items):
        # 规则⑥：留下的行逐行「数量 × 含税单价」求和，整张表的合计行或供应商汇总金额不再适用。
        scoped["fields"].pop("gross_amount", None)
        scoped["conflicts"] = [c for c in scoped["conflicts"] if c != "gross_amount"]
        return scoped

    c_conf = contract_proc.get("conflicts", [])
    target = set() if "supplier" in c_conf else _company_keys(contract_proc.get("fields", {}).get("supplier"))
    bids = att_proc.get("supplier_bids") or []
    matched_bids = [b for b in bids if target and _company_keys(b.get("supplier")) <= target]
    if target and len({_proc_norm(b.get("supplier")) for b in bids}) > 1 and matched_bids:
        # 只有供应商汇总表、没有逐行中标供应商时，按汇总表里本合同卖方那一行取供应商与金额。
        scoped["fields"]["supplier"] = matched_bids[0]["supplier"]
        scoped["evidence"]["supplier"] = matched_bids[0].get("source", scoped["evidence"].get("supplier", ""))
        scoped["conflicts"] = [c for c in scoped["conflicts"] if c != "supplier"]
        amts = {b.get("gross_amount") for b in matched_bids if b.get("gross_amount")}
        if len(amts) == 1:
            scoped["fields"]["gross_amount"] = matched_bids[0]["gross_amount"]
            scoped["evidence"]["gross_amount"] = matched_bids[0].get("source", "")
            scoped["conflicts"] = [c for c in scoped["conflicts"] if c != "gross_amount"]
    return scoped


def _award_gross_total(proc: dict) -> Decimal | None:
    if "gross_amount" not in (proc.get("conflicts") or []):
        v = _proc_numeric((proc.get("fields") or {}).get("gross_amount"))
        if v is not None:
            return v
    items = proc.get("items") or []
    if not items:
        # 明细行都被筛掉了：这份定标单里没有本合同的行，对本合同的金额是 0，不是「没识别到金额」
        return Decimal(0) if proc.get("dropped_rows") else None
    total = Decimal(0)
    for it in items:
        q, p = _proc_numeric(it.get("quantity")), _proc_numeric(it.get("gross_unit_price"))
        if q is None or p is None:
            return None
        total += q * p
    return total


def _worst(checks: list[dict]) -> str:
    statuses = {c["status"] for c in checks}
    return MISMATCH if MISMATCH in statuses else CONFIRM if CONFIRM in statuses else OK


def _award_total(contract_proc: dict, names: list[str], amounts: list[Decimal | None], tol: float) -> dict:
    """规则⑥：各定标单属于本合同的明细行合计，与合同含税总额核对。"""
    c_gross = (_proc_numeric(contract_proc.get("fields", {}).get("gross_amount"))
               if "gross_amount" not in contract_proc.get("conflicts", []) else None)
    c_str = _fmt(float(c_gross)) if c_gross is not None else None
    many = len(amounts) > 1
    label = f"多定标单合并含税总额（{len(amounts)} 份）" if many else "定标含税总额与合同总额一致"
    unknown = [n for n, a in zip(names, amounts) if a is None]
    if unknown:
        detail = (f"{'、'.join(f'「{n}」' for n in unknown)}未识别到含税金额，无法合并核对。" if many
                  else "合同或定标单未识别到含税总额，请核对原文。")
        return _item("award_gross_amount", label, c_str, None, CONFIRM, detail)
    total = sum(amounts, Decimal(0))
    a_str = _fmt(float(total))
    if c_gross is None:
        return _item("award_gross_amount", label, None, a_str, CONFIRM,
                     "合同未识别到含税总额，请核对原文。" if many else "合同或定标单未识别到含税总额，请核对原文。")
    if abs(c_gross - total) <= Decimal(str(tol)):
        return _item("award_gross_amount", label, c_str, a_str, OK,
                     "多份定标单合并含税总额与合同总额一致。" if many else "一致。")
    gap = _fmt(float(abs(c_gross - total)))
    return _item("award_gross_amount", label, c_str, a_str, MISMATCH,
                 f"多份定标单合并总额与合同相差 {gap} 元。" if many else f"相差 {gap} 元。")


def check_awards(contract: ExtractedFacts, awards: list[dict], tol: float) -> dict:
    """合同标的物对全部定标单（业务口径 2026-11-25）。

    ① 各定标单先筛出需求组织、中标供应商与合同买卖双方对得上的明细行；② 筛出的行合在一起，按合同标的物逐项找
    名称、数量、含税单价相符的那一行；③ 结果以合同标的物为主列出，每项带对应的附件和行号。

    合同里有、哪份定标单都没有的物料，以及合计金额，是合同一级的结论，只出现一次，不记到每份定标单头上；
    ``shares[k]`` 是第 k 份定标单自己的核对项（供应商、需求组织、对上它的合同标的物、它多出来的行）。"""
    contract_proc = contract_procurement(contract)
    files, pool, owner, where, attributed = [], [], [], [], []
    raws = [_att_proc(att) for att in awards]
    matched = _matched_dims(raws, contract_proc)
    for k, (att, raw) in enumerate(zip(awards, raws)):
        scoped = _scope_award_procurement(raw, contract_proc, matched)
        name = att.get("filename") or "定标单"
        attributed += [len(pool) + i for i in scoped.get("attributed_rows") or []]
        for it in scoped.get("items") or []:
            owner.append(k)
            # 定标单自己的行号最好找；没有行号列时用表格位置
            where.append(f"行号 {it['row_no']}" if it.get("row_no") else it.get("source", ""))
            pool.append({**it, "source": f"「{name}」{it.get('source', '')}"})
        files.append({"name": name, "raw": raw, "scoped": scoped})

    def place(i: int) -> dict:
        return {"attachment_id": awards[owner[i]].get("id"), "filename": files[owner[i]]["name"], "row": where[i]}

    def public(check: dict, **more) -> dict:
        return {k: v for k, v in check.items() if k not in ("line", "row", "rows")} | more

    checks = compare_items(contract_proc, {"items": pool, "attributed_rows": attributed}, tol)
    shares: list[list[dict]] = []
    for f in files:
        if not f["scoped"].get("items") and f["scoped"].get("dropped_rows"):
            # 整份都不是本合同的行：它的供应商、需求组织不必再逐项对
            shares.append([_item("items", "物料明细", None, None, CONFIRM,
                                 "这份定标单里没有需求组织、中标供应商都与本合同相符的明细行。")])
            continue
        shares.append(compare_fields(contract_proc, f["scoped"], "award", tol))
        if not f["scoped"].get("items"):
            shares[-1].append(_item("items", "物料明细", None, None, CONFIRM,
                                    "这份定标单里没有需求组织、中标供应商都与本合同相符的明细行。" if f["raw"].get("items")
                                    else "附件未识别到物料明细，请核对表头与原件。"))
    lines = []
    for j, c in enumerate(contract_proc.get("items") or []):
        own = [x for x in checks if x.get("line") == j]
        rows = sorted({r for x in own for r in ([x["row"]] if "row" in x else x.get("rows") or [])})
        no = str(c.get("row_no") or j + 1)
        qty = " ".join(filter(None, [c.get("quantity"), c.get("unit")]))
        line = {"no": no, "subject": own[0]["subject"], "quantity": qty or None, "unit_price": c.get("gross_unit_price"),
                "status": _worst(own), "places": [place(i) for i in rows],
                "checks": [public(x, line_no=no) for x in own]}
        lines.append(line)
        for k in sorted({owner[i] for i in rows}):      # 同名多行跨了几份定标单时，每份都要看
            shares[k] += line["checks"]
    unlisted = []
    for x in checks:
        if x["key"].startswith("unlisted:"):
            unlisted.append(public(x, place=place(x["row"])))
            shares[owner[x["row"]]].append(public(x))

    amounts = [_award_gross_total(f["scoped"]) for f in files]
    total = _award_total(contract_proc, [f["name"] for f in files], amounts, tol)
    notice = None
    if not lines:
        notice = ("合同是扫描件，标的物明细表没有读出来，只核对了合计金额，请对照原件逐项核对。"
                  if getattr(contract, "scanned_pdf_ocr", False) else "合同缺少可核对的物料明细，请重新接入原件。")
    overall = [*lines, *unlisted, total, *([{"status": CONFIRM}] if notice else [])]
    return {
        "status": _worst(overall), "notice": notice, "lines": lines, "unlisted": unlisted, "total": total,
        "files": [{"attachment_id": att.get("id"), "filename": f["name"],
                   "amount": _fmt(float(a)) if a is not None else None}
                  for att, f, a in zip(awards, files, amounts)],
        "shares": shares,
    }


def _awards_of(contract: ExtractedFacts, att: dict | None = None) -> list[dict]:
    """合同名下解析成功的定标单；``att`` 不在其中时（尚未挂到合同上）一并算上。"""
    awards = [a for a in contract.attachments or []
              if a.get("kind") == "award" and a.get("parse", {}).get("status") == "ok"]
    if att is not None and _award_index(awards, att) is None:
        awards.append(att)
    return awards


def _award_index(awards: list[dict], att: dict) -> int | None:
    return next((k for k, a in enumerate(awards) if a is att or (a.get("id") and a.get("id") == att.get("id"))), None)


def run_checks(kind: str, contract: ExtractedFacts, att: dict, tol: float, awards: dict | None = None) -> list[dict]:
    """逐项比对，返回 [{key, label, contract, attachment, status, detail}]。存档类附件返回空。

    定标单返回的是这一份自己的核对项，取自 :func:`check_awards` 的合并核对；``awards`` 是已经算好的那份结果
    （``present`` 一次算好、逐份取用），不传时现算。"""
    meta = kind_meta(kind)
    if not meta.get("review") or att.get("parse", {}).get("status") != "ok":
        return []
    facts = att.get("facts") or {}
    if kind in ("award", "review_form"):
        if kind == "award":
            group = _awards_of(contract, att)
            checks = list((awards or check_awards(contract, group, tol))["shares"][_award_index(group, att)])
        else:
            checks = compare_fields(contract_procurement(contract), _att_proc(att), kind, tol)
        if att.get("parse", {}).get("truncated"):
            checks.append(_item("truncated", "附件完整性", None, None, CONFIRM, "附件仅解析了部分内容，请核对未读取部分。"))
        return checks
    aa = AmountTable(**facts["amounts"]) if facts.get("amounts") else None
    ca = contract.amounts
    out: list[dict] = []
    label_k = meta["label"]

    # 1. 金额与合同总额：结算单可以是分期结算，只要求不超过；价格清单应与合同总额一致
    basis, cv, av = _amount_basis(ca, aa)
    if av is None:
        out.append(_item("amount", f"{label_k}金额", _fmt(cv), None, CONFIRM,
                         f"{label_k}中未识别到合计金额，请人工核对。"))
    elif cv is None:
        out.append(_item("amount", f"{label_k}金额", None, _fmt(av), CONFIRM,
                         "合同中未识别到总金额，无法比对。"))
    elif kind == "settlement":
        ok = av <= cv + tol
        out.append(_item("amount", f"结算{basis}不超过合同总额", _fmt(cv), _fmt(av), OK if ok else MISMATCH,
                         ("结算金额与合同总额相等。" if abs(av - cv) <= tol else
                          f"结算金额占合同总额 {av / cv:.1%}。") if ok else
                         f"结算金额超出合同总额 {_fmt(av - cv)} 元。"))
    else:
        ok = abs(av - cv) <= tol
        out.append(_item("amount", f"清单{basis}与合同总额一致", _fmt(cv), _fmt(av), OK if ok else MISMATCH,
                         "一致。" if ok else f"相差 {_fmt(abs(av - cv))} 元。"))

    # 2. 税率
    cr, ar = _amount(ca, "tax_rate"), _amount(aa, "tax_rate")
    if cr is not None and ar is not None:
        ok = abs(cr - ar) < 1e-6
        out.append(_item("tax_rate", "税率一致", _pct(cr), _pct(ar), OK if ok else MISMATCH,
                         "一致。" if ok else "附件税率与合同不一致。"))
    elif cr is not None or ar is not None:
        out.append(_item("tax_rate", "税率一致", _pct(cr), _pct(ar), CONFIRM,
                         ("附件" if ar is None else "合同") + "中未识别到税率。"))

    # 3. 单价（结算单）：附件单价可能按含税或不含税口径填写，两种口径任一相符即算一致
    cu, au = _amount(ca, "unit_price"), _amount(aa, "unit_price")
    if kind == "settlement" and cu is not None and au is not None:
        net_cu = cu / (1 + cr) if cr else None
        ok = abs(au - cu) <= tol or (net_cu is not None and abs(au - net_cu) <= max(tol, 0.005 * cu))
        out.append(_item("unit_price", "结算单价与合同单价一致", _fmt(cu), _fmt(au), OK if ok else MISMATCH,
                         "一致。" if ok else "结算单价与合同约定单价（含税或不含税口径）都不相符。"))

    # 4. 数量（结算单）：累计结算数量不超过合同数量
    cq, aq = _amount(ca, "qty"), _amount(aa, "qty")
    if kind == "settlement" and cq is not None and aq is not None:
        ok = aq <= cq + tol
        out.append(_item("qty", "结算数量不超过合同数量", f"{cq:g}", f"{aq:g}", OK if ok else MISMATCH,
                         "未超出。" if ok else f"超出合同数量 {aq - cq:g}。"))

    # 5. 附件自身：明细合计 vs 合计行；未税 + 税额 = 价税合计
    det = facts.get("detail")
    if det:
        ok = abs(det["detail_sum"] - det["total"]) <= tol
        out.append(_item("detail_sum", f"{label_k}明细合计与合计行一致", None,
                         f"明细 {_fmt(det['detail_sum'])} / 合计 {_fmt(det['total'])}", OK if ok else MISMATCH,
                         f"{det['rows']} 行明细加总与合计行一致。" if ok else
                         f"{det['rows']} 行明细加总比合计行{'多' if det['detail_sum'] > det['total'] else '少'} "
                         f"{_fmt(abs(det['detail_sum'] - det['total']))} 元。"))
    an, at_, ag = _amount(aa, "net_amount"), _amount(aa, "tax_amount"), _amount(aa, "gross_amount")
    if None not in (an, at_, ag):
        ok = abs(an + at_ - ag) <= tol
        out.append(_item("self_tax", f"{label_k}未税金额 + 税额 = 含税金额", None,
                         f"{_fmt(an)} + {_fmt(at_)} = {_fmt(ag)}", OK if ok else MISMATCH,
                         "一致。" if ok else f"相差 {_fmt(abs(an + at_ - ag))} 元。"))

    # 6. 币种
    cc = (ca.currency_declared if ca else None) or next(
        (t.get("currency") for t in (ca.totals if ca else []) if t.get("currency")), None)
    ac = facts.get("currency")
    if cc and ac:
        out.append(_item("currency", "币种一致", cc, ac, OK if cc == ac else MISMATCH,
                         "一致。" if cc == ac else "附件币种与合同不一致。"))

    # 7. 合同双方名称：附件里常用简称，找不到只提示核对、不判不一致
    text = _norm_name(att.get("text") or "")
    for p in contract.parties:
        if not p.name:
            continue
        found = _norm_name(p.name) in text
        out.append(_item(f"party:{p.name}", f"附件中出现{p.role or '合同方'}名称", p.name,
                         "已出现" if found else "未找到", OK if found else CONFIRM,
                         "一致。" if found else "附件中没有找到该名称全称（可能使用了简称），请人工核对。"))
    return out


def attachment_status(kind: str, att: dict, checks: list[dict]) -> str:
    if att.get("parse", {}).get("status") != "ok":
        return "解析失败"
    if not kind_meta(kind).get("review"):
        return "仅存档"
    if any(c["status"] == MISMATCH for c in checks):
        return "存在不一致"
    if any(c["status"] == CONFIRM for c in checks):
        return "需人工确认"
    return "核对一致"


def check_settlements(contract: ExtractedFacts, settlements: list[dict], tol: float) -> dict | None:
    """多份结算单累计不超过合同总额（每份自己的核对见 run_checks）。只有一份时单份核对已经覆盖，返回 None。"""
    if len(settlements) < 2:
        return None
    ca, files, bases = contract.amounts, [], set()
    cv = None
    for att in settlements:
        am = (att.get("facts") or {}).get("amounts")
        basis, cv_, av = _amount_basis(ca, AmountTable(**am) if am else None)
        cv = cv_ if cv is None else cv
        bases.add(basis)
        files.append({"attachment_id": att.get("id"), "filename": att.get("filename") or "结算单",
                      "amount": _fmt(av), "_value": av})
    values = [f.pop("_value") for f in files]
    label = f"结算累计不超过合同总额（{len(files)} 份）"
    unknown = [f["filename"] for f, v in zip(files, values) if v is None]
    if unknown:
        total = _item("settlement_total", label, _fmt(cv), None, CONFIRM,
                      f"{'、'.join(f'「{n}」' for n in unknown)}未识别到金额，无法累计核对。")
    elif len(bases) > 1:
        total = _item("settlement_total", label, _fmt(cv), _fmt(sum(values)), CONFIRM,
                      "各结算单的金额口径不同（含税与不含税混用），请核对后再累计。")
    elif cv is None:
        total = _item("settlement_total", label, None, _fmt(sum(values)), CONFIRM, "合同中未识别到总金额，无法累计核对。")
    else:
        acc = sum(values)
        ok = acc <= cv + tol
        total = _item("settlement_total", label, _fmt(cv), _fmt(acc), OK if ok else MISMATCH,
                      f"结算累计占合同总额 {acc / cv:.1%}。" if ok else f"结算累计超出合同总额 {_fmt(acc - cv)} 元。")
    return {"status": total["status"], "basis": next(iter(bases)), "total": total, "files": files}


def _form_alignment(contract: ExtractedFacts, awards: list[dict], tol: float) -> dict | None:
    """表单 · 合同 · 附件三方对齐；定标单取按本合同买卖双方收敛后的字段，与定标单核对同一口径。"""
    contract_proc = contract_procurement(contract)
    raws = [_att_proc(a) for a in awards]
    matched = _matched_dims(raws, contract_proc)
    scoped = [(a.get("filename") or "定标单", _scope_award_procurement(raw, contract_proc, matched))
              for a, raw in zip(awards, raws)]
    # 整份都没有本合同明细行的定标单不是这份合同的单据，不作为对齐的一方
    scoped = [(n, s) for n, s in scoped if s.get("items") or not s.get("dropped_rows")]
    review_forms = [(a.get("filename") or "评审表", _att_proc(a).get("fields") or {})
                    for a in contract.attachments
                    if a.get("kind") == "review_form" and a.get("parse", {}).get("status") == "ok"]
    return align(contract, [(n, s.get("fields") or {}) for n, s in scoped],
                 [_award_gross_total(s) for _, s in scoped], review_forms, tol)


def present(contract: ExtractedFacts, tol: float) -> dict:
    """附件列表的对外视图：每次读取都按当前合同事实重算比对（纯代码、结果确定）。

    ``award_check`` 是合同标的物对全部定标单的逐项核对（没有解析成功的定标单时为 None）；
    各定标单 ``checks`` 里只有它自己的核对项。"""
    group = _awards_of(contract)
    awards = check_awards(contract, group, tol) if group else None
    items = []
    for att in contract.attachments:
        kind = att.get("kind") or ARCHIVE
        meta = kind_meta(kind)
        checks = run_checks(kind, contract, att, tol, awards)
        facts = att.get("facts") or {}
        am = facts.get("amounts") or {}
        items.append({
            "id": att["id"], "filename": att["filename"], "size": att.get("size"),
            "kind": kind, "kind_label": meta["label"], "reviewed": bool(meta.get("review")),
            "kind_source": att.get("kind_source"), "kind_reason": att.get("kind_reason"),
            "uploaded_by": att.get("uploaded_by"), "uploaded_at": att.get("uploaded_at"),
            "parse": att.get("parse") or {},
            "facts": {k: am.get(k) for k in ("gross_amount", "net_amount", "tax_amount",
                                             "tax_rate", "unit_price", "qty")}
                     | {"currency": facts.get("currency"), "detail": facts.get("detail")},
            "checks": checks,
            "status": attachment_status(kind, att, checks),
            "excerpt": (att.get("text") or "")[:_EXCERPT],
        })
    summary = {s: sum(1 for i in items if i["status"] == s)
               for s in ("核对一致", "存在不一致", "需人工确认", "仅存档", "解析失败")}
    settlements = [a for a in contract.attachments
                   if a.get("kind") == "settlement" and a.get("parse", {}).get("status") == "ok"]
    return {"items": items, "summary": summary,
            "award_check": awards and {k: v for k, v in awards.items() if k != "shares"},
            "settlement_check": check_settlements(contract, settlements, tol),
            "form_alignment": _form_alignment(contract, group, tol),
            "kinds": [{"key": k["key"], "label": k["label"], "review": bool(k.get("review"))}
                      for k in load_kinds()]}
