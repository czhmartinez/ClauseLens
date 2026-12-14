"""docx 解析（python-docx）：按文档顺序遍历段落 + 表格 → ParsedDocument。

表格内容按出现顺序并入 blocks（拍平为「单元1 | 单元2」行），使 full_text 含表格内容——
否则审查页右栏原文（渲染 full_text）会丢失表格里的主体/价税等内容。结构化 tables 仍单独保留，
供正则路径 extract_amounts_from_tables 使用。
"""
from __future__ import annotations

from app.request_tracing import traced

from pathlib import Path

from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.core.parsing.models import ParsedDocument


def _table_rows(table: Table) -> list[list[str]]:
    return [[cell.text.strip() for cell in row.cells] for row in table.rows]


def _row_line(row: list[str]) -> str:
    """一行表格 → 「单元1 | 单元2」（去空单元）；整行空则返回空串。"""
    cells = [c for c in row if c.strip()]
    return " | ".join(cells)


@traced
def parse(path: str | Path) -> ParsedDocument:
    doc = Document(str(path))
    blocks: list[str] = []
    tables: list[list[list[str]]] = []
    # 按文档顺序遍历 body 的直接子节点（段落 w:p 与表格 w:tbl 交织），保留原始排版顺序。
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            blocks.append(Paragraph(child, doc).text)
        elif isinstance(child, CT_Tbl):
            rows = _table_rows(Table(child, doc))
            tables.append(rows)
            for row in rows:
                line = _row_line(row)
                if line:
                    blocks.append(line)   # 表格内容并入正文流（full_text 含表格，审查页原文不丢）
    return ParsedDocument(blocks=blocks, tables=tables, source="docx")
