"""文档生成工具（P1 · 工具箱样板）：把合同/修订版文本排版成 Word。

provider 无关、纯代码（python-docx），是「Bounded Agent」工具箱里的一个柔性工具：
智能体（或当前的 FastAPI 接口）决定内容，本工具保证排版——中文字体、条款标题分级、
`【新增】/【新增条款】` 等修订标记上色（仿红线），附改动清单/未落实项/免责页脚。
"""
from __future__ import annotations

from app.request_tracing import traced

import io
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

_BODY_FONT = "宋体"
_HEAD_FONT = "黑体"
_MARK_RED = RGBColor(0xC0, 0x30, 0x30)

# 条款标题：第X条 / 一、二、… / 【新增条款】
_CLAUSE_RE = re.compile(r"^\s*(第\s*[一二三四五六七八九十百零0-9]+\s*条|[一二三四五六七八九十]+\s*[、．.]\s*\S|【新增条款】)")
# 子项：1、 / （1） / (1)
_SUBITEM_RE = re.compile(r"^\s*(\d+\s*[、．.)]|（[^）]{1,4}）|\([0-9一二三四五六七八九十]{1,3}\))")
# 修订标记：【…】（新增/修订/甲方新增要求等）
_MARK_RE = re.compile(r"(【[^】]*】)")


def _set_cjk(run, name: str) -> None:
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    for attr in ("w:eastAsia", "w:ascii", "w:hAnsi"):
        rfonts.set(qn(attr), name)


def _set_normal_default(doc: Document) -> None:
    st = doc.styles["Normal"]
    st.font.size = Pt(12)
    st.font.name = _BODY_FONT
    rpr = st.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), _BODY_FONT)


def _add_marked_runs(p, line: str, *, font: str, base_color: RGBColor | None = None) -> None:
    """逐段加 run：【…】标记上红+加粗，其余正常；保证中文字体。"""
    for part in _MARK_RE.split(line):
        if not part:
            continue
        run = p.add_run(part)
        _set_cjk(run, font)
        if part.startswith("【"):
            run.bold = True
            run.font.color.rgb = _MARK_RED
        elif base_color is not None:
            run.font.color.rgb = base_color


@traced
def build_contract_docx(
    text: str,
    *,
    title: str | None = None,
    changes: list[str] | None = None,
    open_items: list[str] | None = None,
    disclaimers: list[str] | None = None,
) -> bytes:
    doc = Document()
    _set_normal_default(doc)

    lines = (text or "").replace("\r\n", "\n").split("\n")
    # 取第一行短文本作标题（若调用方未给 title）
    first_idx = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    derived = ""
    if first_idx is not None and len(lines[first_idx].strip()) <= 40 and not _CLAUSE_RE.match(lines[first_idx]):
        derived = lines[first_idx].strip()
    doc_title = (title or derived or "合同（修订版）").strip()

    th = doc.add_paragraph()
    th.alignment = WD_ALIGN_PARAGRAPH.CENTER
    tr = th.add_run(doc_title)
    tr.bold = True
    tr.font.size = Pt(16)
    _set_cjk(tr, _HEAD_FONT)
    doc.add_paragraph()

    for i, raw in enumerate(lines):
        if first_idx is not None and i == first_idx and derived:
            continue  # 已用作标题
        line = raw.rstrip()
        if not line.strip():
            doc.add_paragraph()
            continue
        if _CLAUSE_RE.match(line):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            _add_marked_runs(p, line.strip(), font=_HEAD_FONT)
            for r in p.runs:
                if not r.bold:
                    r.bold = True
                    r.font.size = Pt(13)
        else:
            p = doc.add_paragraph()
            if _SUBITEM_RE.match(line):
                p.paragraph_format.left_indent = Pt(14)
            _add_marked_runs(p, line, font=_BODY_FONT)

    if changes:
        doc.add_paragraph()
        _heading(doc, "本次改动 / 落实")
        for c in changes:
            _bullet(doc, c)
    if open_items:
        _heading(doc, "未落实 / 需人工核实")
        for o in open_items:
            _bullet(doc, o)

    doc.add_paragraph()
    for d in (disclaimers or ["本文为 AI 生成初稿，关键条款需人工/外部律师定稿，不构成法律意见。"]):
        dp = doc.add_paragraph().add_run(d)
        dp.italic = True
        dp.font.size = Pt(9)
        dp.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
        _set_cjk(dp, _BODY_FONT)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _heading(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = True
    r.font.size = Pt(13)
    _set_cjk(r, _HEAD_FONT)


def _bullet(doc: Document, text: str) -> None:
    p = doc.add_paragraph(style="List Bullet")
    _add_marked_runs(p, text, font=_BODY_FONT)
