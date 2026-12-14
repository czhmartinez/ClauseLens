"""HTML → blocks 解析（粘贴 Word 表格还原 · 产品决策 2026-06-28）。

接入页 RichOriginal contenteditable 粘贴 Word 合同后，``el.innerHTML`` 携带 ``<table>``
结构上传到后端 ``ContractCreate.source_html``。本模块负责：

1) **sanitize 白名单**：bleach.clean 严格白名单，剥 ``<script>/<style>/<iframe>``、剥 ``mso-*``
   ``border:none`` 等 Word 内联噪音；防御 XSS（虽然 contenteditable 已 sanitize 一遍，
   后端必须再防御一层）。
2) **HTML → blocks**：用 BeautifulSoup 把 ``<tr>`` 拆成「角色: 名称」单行 blocks
   （表格里"甲方/乙方/税号/法定代表人"配对正则就能命中），表外段落原样保留。

红线 1：仅作"事实抽取的文本预处理"——结果仍喂给 ``extract(parsed)`` 走正则 + LLM 补缺路径，
        确定性执行器 / 规则引擎 / 路由 / grounding 都不读 source_html，照常只读 ``full_text``。
红线 2：sanitize 白名单不含外链资源（``<img src=>``/`<a href=>`），涉密合同原文不出境。
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup, NavigableString


_ALLOWED_TAGS = [
    "table", "thead", "tbody", "tfoot", "tr", "th", "td",
    "p", "br", "div", "span", "strong", "b", "em", "i", "u",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "blockquote", "pre",
]
# 显式不允许：script/style/iframe/object/embed/link/meta/img/a/audio/video/svg/o:p/w:*
# 属性最小集，不留 style/class/onclick/href/src 等
_ALLOWED_ATTRS: dict[str, list[str]] = {"td": ["colspan", "rowspan"], "th": ["colspan", "rowspan"]}


def sanitize_html(html: str) -> str:
    """白名单 sanitize：剥脚本/外链/样式，仅留结构标签。失败/为空返回 ``""``。"""
    if not html or not html.strip():
        return ""
    try:
        import bleach
    except ImportError:
        # 兜底：bleach 未装时返回空，避免半 sanitize 的脏 HTML 落库
        return ""
    return bleach.clean(html, tags=_ALLOWED_TAGS, attributes=_ALLOWED_ATTRS, strip=True)


_WS = re.compile(r"\s+")


def _own_rows(table, nested: bool) -> list:
    rows = table.find_all("tr")
    return [r for r in rows if r.find_parent("table") is table] if nested else rows


def _own_text(cell, nested: bool) -> str:
    """单元格自身文本：嵌套表格的文字归嵌套表，不并入外层单元格。"""
    if not nested:
        return _WS.sub(" ", cell.get_text(" ", strip=True)).strip()
    table = cell.find_parent("table")
    parts = (s.strip() for s in cell.find_all(string=True) if s.find_parent("table") is table)
    return _WS.sub(" ", " ".join(p for p in parts if p)).strip()


# 合并单元格补齐后的列宽上限：colspan 只扩展到这一列为止，补齐量随输入线性增长。
_MAX_SPAN_COLUMNS = 256


def html_to_tables(html: str) -> list[list[list[str]]]:
    soup = BeautifulSoup(html, "html.parser")
    tables = []
    for table in soup.find_all("table"):
        rows, occupied = [], {}
        nested = table.find("table") is not None
        for ri, row in enumerate(_own_rows(table, nested)):
            cells, col = [], 0
            for cell in row.find_all(["th", "td"], recursive=False):
                while occupied.get(col, 0) > ri:
                    cells.append("")
                    col += 1
                spans = []
                for attr in ("colspan", "rowspan"):
                    raw = str(cell.get(attr, "1"))
                    spans.append(min(int(raw), 1000) if raw.isdecimal() and int(raw) > 0 else 1)
                width, height = spans
                width = min(width, max(1, _MAX_SPAN_COLUMNS - col))
                cells.extend([_own_text(cell, nested), *([""] * (width - 1))])
                for offset in range(width):
                    occupied[col + offset] = ri + height
                col += width
            while occupied.get(col, 0) > ri:
                cells.append("")
                col += 1
            rows.append(cells)
        tables.append(rows)
    return tables


def html_to_blocks(html: str) -> list[str]:
    """HTML → blocks 列表（每个 block 是一行纯文本）。

    规则：
    - ``<table>`` 内每行 ``<tr>``：列 cell 文本用「：」(全角冒号) 串接，2 列时还原成
      「角色：名称」（直接匹配 extractor 的主体表正则 ``[甲乙丙丁戊]\\s*方[:：]``），≥3 列时
      用「｜」全角竖线分隔（保留分栏感、避免与冒号配对正则冲突）。表与表之间留空行。
    - ``<p>/<div>/<li>/<h*>`` 各自一行。
    - ``<br>`` 等价换行。
    - 空白行去重。
    """
    if not html or not html.strip():
        return []
    soup = BeautifulSoup(html, "html.parser")
    blocks: list[str] = []

    block_tags = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"}
    pending = []

    def flush():
        text = _WS.sub(" ", "".join(pending)).strip()
        if text:
            blocks.append(text)
        pending.clear()

    def visit(node):
        if isinstance(node, NavigableString):
            pending.append(str(node))
        elif node.name == "table":
            flush()
            nested = node.find("table") is not None
            for tr in _own_rows(node, nested):
                own = tr.find_all(["th", "td"], recursive=False)
                cells = [t for t in (_own_text(c, nested) for c in own) if t]
                if cells:
                    blocks.append(("：" if len(cells) == 2 else "｜").join(cells))
                if nested:
                    for inner in (t for c in own for t in c.find_all("table")):
                        if inner.find_parent("table") is node:
                            visit(inner)
        elif node.name == "br":
            flush()
        else:
            if node.name in block_tags:
                flush()
            for child in node.children:
                visit(child)
            if node.name in block_tags:
                flush()

    visit(soup)
    flush()

    # 去连续空行
    out: list[str] = []
    prev_blank = True
    for b in blocks:
        if not b.strip():
            if not prev_blank:
                out.append("")
                prev_blank = True
        else:
            out.append(b)
            prev_blank = False
    return out


def merge_pasted_blocks(html: str, text: str) -> list[str]:
    blocks = html_to_blocks(html)
    # text 是同一剪贴板内容的纯文本表示；仅补充 HTML 中没有的文本。
    normalize = lambda s: re.sub(r"[\s：:｜|]+", "", s)
    present = normalize("".join(blocks))
    return blocks + [line for line in text.splitlines() if normalize(line) and normalize(line) not in present]
