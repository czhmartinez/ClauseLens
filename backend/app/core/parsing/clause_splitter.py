"""把段落统一切分为带编号与字符偏移的条款单元，保证可由偏移反查原文。"""
from __future__ import annotations

import re

from app.core.parsing.models import Clause, ParsedDocument

_RE_CHAPTER = re.compile(r"^第[一二三四五六七八九十百零〇0-9]+[章节]")
_RE_ARTICLE = re.compile(r"^第[一二三四五六七八九十百零〇0-9]+条")
_RE_DECIMAL = re.compile(r"^(\d+(?:\.\d+)+|\d+[\.、])")
_RE_CN_ITEM = re.compile(r"^[一二三四五六七八九十]+[、\.]")


def clause_no_level(line: str) -> tuple[str | None, int]:
    s = line.strip()
    m = _RE_CHAPTER.match(s)
    if m:
        return m.group(0), 1
    m = _RE_ARTICLE.match(s)
    if m:
        return m.group(0), 2
    m = _RE_DECIMAL.match(s)
    if m:
        tok = m.group(0)
        level = tok.count(".") + 2 if "." in tok else 2
        return tok.rstrip("、."), level
    m = _RE_CN_ITEM.match(s)
    if m:
        return m.group(0), 2
    return None, 0


def split_clauses(blocks: list[str]) -> tuple[str, list[Clause]]:
    parts: list[str] = []
    clauses: list[Clause] = []
    offset = 0
    for raw in blocks:
        text = raw.rstrip("\n")
        if text.strip():
            no, level = clause_no_level(text)
            clauses.append(Clause(no=no, level=level, text=text, char_span=(offset, offset + len(text))))
        parts.append(text)
        offset += len(text) + 1  # +1 for the joining newline
    return "\n".join(parts), clauses


def split_document(doc: ParsedDocument) -> tuple[str, list[Clause]]:
    return split_clauses(doc.blocks)
