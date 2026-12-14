"""Excel（.xlsx）解析：每个工作表 → 一张表格 + 按行拼接的文本块。

结算单、价格清单大多是 Excel。只读单元格的**缓存值**（``data_only=True``）：
公式单元格取 Excel 上次保存时算好的结果；从未被 Excel 打开保存过的文件（程序生成）
公式缓存为空，读到的就是空——宁可缺值转人工核对，也不自己重算公式。
"""
from __future__ import annotations

import datetime as _dt
from decimal import Decimal
from pathlib import Path

from app.core.parsing.models import ParsedDocument


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        # 780.0 → "780"；避免 1.2e+06 这类科学计数法，后续金额正则读不出来
        return format(Decimal(repr(v)).normalize(), "f") if v != int(v) else str(int(v))
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v.date().isoformat() if isinstance(v, _dt.datetime) else v.isoformat()
    return str(v).strip()


def parse(path: str | Path, *, max_rows: int = 2000, max_sheets: int = 10) -> ParsedDocument:
    """返回 ``ParsedDocument(source="xlsx")``；超出行数/工作表上限的部分不读，并在 blocks 末尾说明。"""
    from openpyxl import load_workbook

    wb = load_workbook(str(path), data_only=True, read_only=True)
    blocks: list[str] = []
    tables: list[list[list[str]]] = []
    try:
        sheets = wb.worksheets
        for ws in sheets[:max_sheets]:
            rows: list[list[str]] = []
            truncated = False
            for i, raw in enumerate(ws.iter_rows(values_only=True)):
                if i >= max_rows:
                    truncated = True
                    break
                cells = [_cell(v) for v in raw]
                while cells and not cells[-1]:
                    cells.pop()
                if any(cells):
                    rows.append(cells)
            if not rows:
                continue
            width = max(len(r) for r in rows)
            rows = [r + [""] * (width - len(r)) for r in rows]
            tables.append(rows)
            blocks.append(f"【工作表：{ws.title}】")
            blocks.extend(" | ".join(c for c in r if c) for r in rows)
            if truncated:
                blocks.append(f"（工作表「{ws.title}」超过 {max_rows} 行，后续行未读取）")
        if len(sheets) > max_sheets:
            blocks.append(f"（共 {len(sheets)} 个工作表，只读取前 {max_sheets} 个）")
    finally:
        wb.close()
    return ParsedDocument(blocks=blocks, tables=tables, source="xlsx")
