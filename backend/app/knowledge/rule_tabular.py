"""Convert a bounded Excel/CSV rule sheet into the existing JSON import model."""
from __future__ import annotations

import csv
import io
import json
from pathlib import PurePath
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

MAX_UPLOAD = 2 * 1024 * 1024
MAX_ROWS = 2000
MAX_COLS = 40

REQUIRED = {"category_id", "category_name", "rule_id", "name", "condition", "judge_method", "severity"}
EXTRAS = {"seq", "remediation", "owner_dept", "evidence_required", "is_spine", "needs_review",
          "enabled", "version", "check_params", "standard_position", "legal_basis_refs", "screening_explanation"}
ALIASES = dict(zip(
    ("分类编码", "分类名称", "规则编号", "规则名称", "规则原文", "判定方式", "严重度", "序号", "整改建议",
     "归口", "需证据", "主干规则", "待确认", "启用", "版本", "判定参数", "立场", "关联法条", "初筛说明"),
    ("category_id", "category_name", "rule_id", "name", "condition", "judge_method", "severity", "seq", "remediation",
     "owner_dept", "evidence_required", "is_spine", "needs_review", "enabled", "version", "check_params", "standard_position",
     "legal_basis_refs", "screening_explanation"), strict=True))
METHOD = {"deterministic": "确定性", "hybrid": "混合", "llm": "LLM", "确定性": "确定性", "混合": "混合"}
SEVERITY = {"high": "高", "medium": "中", "low": "低", "高": "高", "中": "中", "低": "低"}
YES = {"true", "yes", "1", "是", "启用"}
NO = {"false", "no", "0", "否", "停用"}


class SheetError(ValueError):
    def __init__(self, code: str, row: int | None = None, field: str | None = None):
        self.detail = {"code": code, "row": row, "field": field}
        super().__init__(code)


def _csv_rows(body: bytes):
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = body.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise SheetError("invalid_csv") from exc
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        for n, values in enumerate(reader, 1):
            yield n, values
    except csv.Error as exc:
        raise SheetError("invalid_csv", reader.line_num) from exc


def _xlsx_rows(body: bytes):
    book = None
    try:
        with ZipFile(io.BytesIO(body)) as archive:
            entries = archive.infolist()
            if len(entries) > 256 or sum(e.file_size for e in entries) > 20 * 1024 * 1024:
                raise SheetError("sheet_too_large")
        book = load_workbook(io.BytesIO(body), read_only=True, data_only=False, keep_links=False)
        if not book.worksheets:
            raise SheetError("empty_sheet")
        sheet = book.worksheets[0]
        if (sheet.max_column or 0) > MAX_COLS or (sheet.max_row or 0) > MAX_ROWS + 1:
            raise SheetError("sheet_too_large")
        # Do not trust cached dimension metadata when reading third-party workbooks.
        sheet.reset_dimensions()
        for n, cells in enumerate(sheet.iter_rows(), 1):
            if any(cell.data_type in {"f", "e"} for cell in cells):
                raise SheetError("unsupported_cell", n)
            yield n, [cell.value for cell in cells]
    except SheetError:
        raise
    except (BadZipFile, InvalidFileException, KeyError, ValueError, TypeError, OverflowError, SyntaxError, OSError) as exc:
        raise SheetError("invalid_xlsx") from exc
    finally:
        if book:
            book.close()


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def read_rule_sheet(filename: str, body: bytes) -> dict:
    suffix = PurePath(filename).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise SheetError("unsupported_format")
    if len(body) > MAX_UPLOAD:
        raise SheetError("sheet_too_large")
    rows = _csv_rows(body) if suffix == ".csv" else _xlsx_rows(body)
    try:
        return _parse_rows(rows)
    finally:
        rows.close()


def _invalid_json_constant(_: str):
    raise ValueError("non-finite JSON number")


def _parse_rows(rows) -> dict:
    categories: dict[str, dict] = {}
    seen: set[str] = set()
    fields: list[str] | None = None
    for n, raw in rows:
        if n > MAX_ROWS + 1 or len(raw) > MAX_COLS:
            raise SheetError("sheet_too_large", n)
        values = [_text(cell) for cell in raw]
        if any("\x00" in v for v in values):
            raise SheetError("invalid_cell", n)
        if not any(values):
            continue
        if fields is None:
            while values and values[-1] == "":
                values.pop()
            fields = [ALIASES.get(x, x.lower()) for x in values]
            if len(set(fields)) != len(fields) or set(fields) - REQUIRED - EXTRAS:
                raise SheetError("invalid_headers", n)
            missing = sorted(REQUIRED - set(fields))
            if missing:
                raise SheetError("missing_column", n, missing[0])
            continue
        if any(values[len(fields):]):
            raise SheetError("extra_cells", n)
        rec = dict(zip(fields, values, strict=False))

        def field(key: str, limit: int, *, required: bool = False) -> str:
            value = rec.get(key, "")
            if len(value) > limit or (required and not value):
                raise SheetError("invalid_cell", n, key)
            return value

        cid = field("category_id", 64, required=True)
        category_name = field("category_name", 128, required=True)
        rid = field("rule_id", 64, required=True)
        if rid in seen:
            raise SheetError("duplicate_rule", n, "rule_id")
        seen.add(rid)
        cat = categories.setdefault(cid, {"id": cid, "name": category_name, "rules": []})
        if cat["name"] != category_name:
            raise SheetError("category_name_conflict", n, "category_name")
        rule = {
            "category_id": cid, "rule_id": rid,
            "name": field("name", 255, required=True),
            "condition": field("condition", 20000, required=True),
            "remediation": field("remediation", 20000) or None,
            "owner_dept": field("owner_dept", 32) or None,
            "screening_explanation": field("screening_explanation", 10000) or None,
            "version": field("version", 32) or "1.0",
        }
        for key, options in (("judge_method", METHOD), ("severity", SEVERITY)):
            rule[key] = options.get(rec.get(key, "").lower())
            if rule[key] is None:
                raise SheetError("invalid_choice", n, key)
        try:
            raw_seq = rec.get("seq", "")
            rule["seq"] = int(raw_seq) if raw_seq else len(cat["rules"]) + 1
            if not 1 <= rule["seq"] <= 2**31 - 1:
                raise ValueError("not a positive integer")
        except ValueError as exc:
            raise SheetError("invalid_cell", n, "seq") from exc
        for key, default in (("enabled", True), ("evidence_required", True), ("is_spine", False), ("needs_review", False)):
            raw_bool = rec.get(key, "").lower()
            if raw_bool not in YES | NO | {""}:
                raise SheetError("invalid_choice", n, key)
            rule[key] = default if not raw_bool else raw_bool in YES
        for key, shape in (("check_params", dict), ("standard_position", dict), ("legal_basis_refs", list)):
            val = field(key, 12000)
            if not val:
                continue
            try:
                parsed = json.loads(val, parse_constant=_invalid_json_constant)
                # Database JSON must not contain non-finite numbers or lone surrogate characters.
                wire = json.dumps(parsed, ensure_ascii=False, allow_nan=False)
                wire.encode("utf-8")
                if "\\u0000" in wire or not isinstance(parsed, shape):
                    raise ValueError()
            except (ValueError, TypeError, RecursionError) as exc:
                raise SheetError("invalid_json_cell", n, key) from exc
            rule[key] = parsed
        cat["rules"].append(rule)
    if not categories:
        raise SheetError("empty_sheet")
    return {"version": "1.0", "categories": list(categories.values())}
