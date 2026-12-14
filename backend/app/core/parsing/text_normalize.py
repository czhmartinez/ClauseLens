"""正文规范化（纯代码）：清掉「抽取产物」，别让版式问题被当成合同缺陷。

背景（真实反馈）：PDF 文本层是按**视觉行**输出的，一句话常被拆成两三行；
页码、页眉也会混进正文。这些在 LLM 眼里就是「语句断裂 / 格式混乱」，
于是「合同文本规范性」这类规则被误判为违反——问题出在解析，不在合同。

本模块只做确定性清洗（红线1：不是判定，是输入净化）：
1. 不可见字符（零宽、NBSP、全角空格）→ 普通空格；
2. 丢弃页码行（`- 3 -`、`第 3 页 共 10 页`、`Page 3 of 10`）；
3. 合并被硬换行拆开的句子（上一行没有句末标点、下一行不是条款编号/列表项/表格行）；
4. 英文行尾连字符断词（`profes-\\nsional` → `professional`）。

刻意保守：**不猜内容**。条款编号、列表符号、表格行一律不合并；
短标题（如「甲方：」）不合并；清洗统计写进 facts.notes，用户能看到动了什么。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# 句末标点：以这些结尾的行不并入下一行（「：」也要保留，否则「如下：」会把列表吞进去）
_TERMINAL = "。！？!?；;：:…"
_CLOSING = "）)】]」』”\"'》"

# 行首是这些 → 新条款/新条目，不与上一行合并
_NO_MERGE_PREFIX = re.compile(
    r"^(?:"
    r"第[一二三四五六七八九十百零〇0-9]+[章节条]"
    r"|[一二三四五六七八九十]+[、\.]"
    r"|[（(][一二三四五六七八九十0-9]+[）)]"
    r"|\d+[\.、]"
    r"|附件|附表"
    r"|[•·●○▪■◆\-—–]"
    # 字段标签行（「地址：」「统一社会信用代码：」）是独立字段，不能并进上一行
    r"|[一-龥A-Za-z]{1,10}[：:]"
    r")"
)

# 页码/页眉页脚（只认典型形态，避免误删正文）
_PAGE_ARTIFACTS = (
    # 单独的数字也可能是数量/金额，只有明确的页码标记才移除。
    re.compile(r"^[\-—–]+\s*\d{1,4}\s*[\-—–]+$"),
    re.compile(r"^第\s*\d+\s*页\s*(?:[/／]?\s*共?\s*\d+\s*页?)?\s*$"),
    re.compile(r"^[Pp]age\s+\d+\s*(?:of\s+\d+)?$"),
    re.compile(r"^\d+\s*/\s*\d+$"),
)

_INVISIBLE = re.compile(r"[​-‏⁠﻿]")
_SHORT_HEADING_MAX = 8   # 短于这个长度的行（如「甲方：」）不参与合并
# 独立合同/协议标题（如「电气材料采购合同」「设备采购合同（预付款）」）：长度常 >= 8 字，不能并入正文首段
_DOC_TITLE_RE = re.compile(r"^[\u4e00-\u9fffA-Za-z0-9（）()\-]{2,32}(?:合同|协议)(?:[（(][^）)]{1,12}[）)])?$")
_DOC_TITLE_SENTENCE_HINT = re.compile(
    r"(?:本合同|本协议|该合同|该协议|签订|签署|履行|变更|解除|终止|约定|按照|根据|依据|适用|执行|订立)"
)
# 部首补充区 U+2E81–U+2EF3（缺未分配的 U+2E9A）依次对应的标准汉字码位，取自 Unicode 字符库
# EquivalentUnifiedIdeograph.txt（13.0）。逐个遇到再补会漏：2026-11-25 的定标单里「门」是 ⻔，闭门器对不上合同
_RADICAL_SUPPLEMENT_EQUIV = (
    "5382 4E5B 4E5A 4E59 4EBB 5182 20628 5200 5202 535C 353E 5C0F 5C0F 5140 5C23 5C22 "
    "21BC2 5DF3 5E7A 5F51 5F50 5FC4 5FC3 624C 6535 65E1 65E5 6708 6B7A 6BCD 6C11 6C35 "
    "6C3A 706C 722B 722B 4E2C 725B 72AD 738B 24D14 76EE 793A 793B 25AD7 7CF9 7E9F 7F53 "
    "7F52 34C1 5197 2626B 7F8A 2634C 2634B 8002 8080 807F 8089 26951 8279 8279 8279 864E "
    "8864 8980 897F 89C1 89D2 278B2 8BA0 8D1D 27FB7 8F66 8FB6 8FB6 8FB6 9091 9485 9577 "
    "9578 957F 95E8 28E0F 961D 96E8 9752 97E6 9875 98CE 98DE 98DF 2967F 98E0 9963 29810 "
    "9A6C 9AA8 9B3C 9C7C 9E1F 5364 9EA6 9EC4 9EFE 6589 9F50 6B6F 9F7F 7ADC 9F99 9F9C "
    "4E80 9F9F "
)
# PDF 嵌入的子集字体（思源黑体）里几个码位共用一个字形，取字时落在码位小的那个：看着一样，复制、检索、比对都对不上
_CJK_RADICAL_TRANS = str.maketrans({
    **dict(zip((chr(cp) for cp in range(0x2E81, 0x2EF4) if cp != 0x2E9A),
               (chr(int(h, 16)) for h in _RADICAL_SUPPLEMENT_EQUIV.split()))),
    "⻯": "龙",      # 字符库给的是日文新字体「竜」，中文单据里按「龙」读
    "㬵": "胶",      # 扩展 A 区的月字旁异体，与「胶」共用字形（玻璃㬵）
    # 康熙部首区（U+2F00–U+2FD5）：「石」「自」「一」映射成 ⽯ ⾃ ⼀，NFKC 对这一区有标准对应字
    **{chr(cp): unicodedata.normalize("NFKC", chr(cp)) for cp in range(0x2F00, 0x2FD6)},
})


def normalize_cjk_radicals(text: str) -> str:
    """将 PDF 字体常见的部首字形（如 U+2ED3 ⻓、U+2F6F ⽯）映射为标准汉字。"""
    return (text or "").translate(_CJK_RADICAL_TRANS)


def _clean_chars(line: str) -> str:
    s = _INVISIBLE.sub("", line)
    s = s.replace(" ", " ").replace("　", " ")
    return s.rstrip()


def _is_page_artifact(line: str) -> bool:
    s = line.strip()
    return bool(s) and any(p.match(s) for p in _PAGE_ARTIFACTS)


def _is_table_row(line: str) -> bool:
    s = line.strip()
    return " | " in line or s.startswith("| ") or s.endswith(" |")


def _needs_space(left: str, right: str) -> bool:
    """英文单词跨行时补一个空格；中文直接相连。"""
    if not left or not right:
        return False
    return left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum()


def _looks_like_code(line: str) -> bool:
    """纯 ASCII、无空格、较短的整行，多半是编号/日期/金额等字段值（如 QUO-109026-F1G4Y4）。

    这类行不该并进下一段正文——PDF 的「标签：」与「值」常分两行，值是独立字段。
    """
    s = line.strip()
    if not s or len(s) > 24 or " " in s:
        return False
    return all(ch.isascii() for ch in s)


def _looks_like_doc_title(line: str) -> bool:
    """独立合同/协议标题行（如「电气材料采购合同」）：不含句子动词与标点，不与下一段合并。"""
    compact = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line))
    return (bool(compact)
            and bool(_DOC_TITLE_RE.fullmatch(compact))
            and not _DOC_TITLE_SENTENCE_HINT.search(compact))


def _should_merge(prev: str, cur: str) -> bool:
    if _is_table_row(prev) or _is_table_row(cur):
        return False
    if prev.startswith(_SEAL_MARK) or cur.startswith(_SEAL_MARK):   # 印章标注是独立一行
        return False
    p, c = prev.rstrip(), cur.strip()
    if not p or not c:
        return False
    ending = p.rstrip(_CLOSING)
    if ending and ending[-1] in _TERMINAL:  # 闭括号不代表收句，句号后的闭引号才代表收句
        return False
    # 下一行是新条款/新条目；但上一行括号没闭合时，「写：陆佰…」是「(大」的后半截，不是字段标签
    if _NO_MERGE_PREFIX.match(c) and not (re.search(r"[（(][^）)]*$", p) and _LABEL_START_RE.match(c)):
        return False
    if len(p) < _SHORT_HEADING_MAX:   # 短标题（甲方：/目录等）保持独立
        return False
    if _looks_like_doc_title(p):      # 独立合同标题（8 字以上）保持独立，否则合同名称抽不出来
        return False
    if _looks_like_code(p):           # 字段值（编号/日期/金额）
        return False
    return True


def _join(prev: str, cur: str) -> str:
    p, c = prev.rstrip(), cur.strip()
    # 英文行尾断词：profes- / sional → professional
    if p.endswith("-") and len(p) >= 2 and p[-2].isascii() and p[-2].isalpha() \
            and c[:1].isascii() and c[:1].isalpha():
        return p[:-1] + c
    return p + (" " if _needs_space(p, c) else "") + c


# 汉字与全角标点：折行接回时彼此之间不补空格
_CJK_RE = re.compile(r"[㐀-鿿豈-﫿⺀-⿟　-〿＀-￯]")
# 字段标签开头（「账号：」「地址：」）：单元格内换行接回时保留分隔，标签之间才分得开
_LABEL_START_RE = re.compile(r"^[一-鿿A-Za-z（）()]{1,10}[：:]")


def join_wrapped(left: str, right: str, *, in_cell: bool = False) -> str:
    """把折到下一行的文字接回：中文直接相连，字母数字之间补空格，跨行的数字（8,000.000 / 0）不拆开。"""
    a, b = left.rstrip(), right.strip()
    if not a:
        return b
    if not b:
        return a
    if in_cell and _LABEL_START_RE.match(b) and not re.search(r"[（(][^）)]*$", a):
        return a + " " + b
    la, rb = a[-1], b[0]
    if _CJK_RE.match(la) and _CJK_RE.match(rb):
        return a + b
    if la in "-/（(【“‘" or rb in "）)】”’、，。；：,.;:%":
        return a + b
    if la.isdigit() and re.match(r"[\d,，.]+(?:\s|$)", b):
        return a + b
    if _CJK_RE.match(la) and rb in "（(“":
        return a + b
    return a + " " + b


def _display_width(s: str) -> int:
    return sum(2 if _CJK_RE.match(ch) else 1 for ch in s)


def join_cell_lines(lines: list[str]) -> str:
    """文本层表格单元格里的折行接回（没有坐标，用字符显示宽度估计这一行有没有写满单元格）。

    字母数字跨行时：上一行写满了是单元格太窄把一个词截断（「YU-2-20-30 / -1.5m-2」「5.5 / kW」），不加空格；
    没写满是在原有空格处换行（「M2-25-32 / 7.5kW」），加空格。其余按 :func:`join_wrapped`。"""
    parts = [p.strip() for p in lines if p.strip()]
    if not parts:
        return ""
    widest = max(_display_width(p) for p in parts)
    text = parts[0]
    for prev, cur in zip(parts, parts[1:]):
        if re.search(r"[A-Za-z0-9.\-/]$", text) and re.match(r"[A-Za-z0-9.\-]", cur):
            full = (_display_width(prev) >= widest - 1 or text.endswith(("-", "/"))
                    or (text[-1].isdigit() and re.match(r"[\d,，.]+(?:\s|$)", cur) is not None))
            text = text + ("" if full else " ") + cur
        else:
            text = join_wrapped(text, cur, in_cell=True)
    return text


def _join_table_cells(row: str) -> str:
    """文本层表格行：单元格里的折行（「开槽机专用\\n锯片」「21,000.00\\n0000」）接回，每个单元格一段。"""
    return " | ".join(join_cell_lines(cell.splitlines()) for cell in row.split(" | "))


def is_table_row(line: str) -> bool:
    return _is_table_row(line)


def plain_row(line: str) -> str:
    """表格行拍平成空格分隔（给按行写的正则用，如价税表「1 名称 台 1.00 5300.00 5300.00」）。"""
    return " ".join(c for c in table_cells(line) if c) if _is_table_row(line) else line


def tables_from_rows(lines: list[str]) -> list[list[list[str]]]:
    """连续的「单元格 | 单元格」行组成一张表（扫描件版面还原的输出里没有单独的表格结构）。"""
    tables: list[list[list[str]]] = []
    cur: list[list[str]] = []
    for ln in lines:
        if _is_table_row(ln):
            cur.append(table_cells(ln))
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    return tables


def table_cells(row: str) -> list[str]:
    """「单元格 | 单元格」→ 单元格列表。行首行尾的空单元格在去空白后只剩「| 」「 |」，同样保留，列位置不能错。"""
    s = row.strip()
    if s.startswith("|"):
        s = " " + s
    if s.endswith("|"):
        s = s + " "
    return [c.strip() for c in s.split(" | ")]


def normalize_text(text: str, *, merge_wrapped: bool = False) -> str:
    """整段文本的便捷入口：按行规范化后用换行拼回。"""
    blocks, _ = normalize_blocks((text or "").splitlines(), merge_wrapped=merge_wrapped)
    return "\n".join(blocks)


def normalize_inline(text: str) -> str:
    """已确认属于同一摘录的视觉行接回一段；不改字、数字和标点。"""
    value = ""
    for line in (text or "").splitlines():
        line = _clean_chars(line).strip()
        if line:
            value += (" " if _needs_space(value, line) else "") + line
    return value


# 不含数字：表格序号列（1/2/3/4/5 各占一行）不是印章
_SEAL_CHAR_RE = re.compile(r"^[一-龥A-Z★☆（）()]+$")
_SEAL_MARK = "[印章文字："


def _coalesce_seal_fragments(lines: list[str], min_run: int | None = None,
                             max_chars: int | None = None) -> tuple[list[str], int]:
    """文本兜底：合并连续的印章单字行（如 北/森/云/计/算/有/限/公/司/合/同/专/用/章）。

    只用于没有字符几何信息的来源（扫描件 OCR 文本）；文本层 PDF 在 pdf_parser 里按字符几何
    （圆周排列）识别印章。这里的判据刻意收紧：连续 ``min_run`` 行、每行不超过 ``max_chars`` 字
    才合并，阈值取自 Settings（seal_fallback_*），避免把签字页的短行（「盖章」「日期」）吞掉。
    """
    from app.config import get_settings

    s = get_settings()
    min_run = s.seal_fallback_min_run if min_run is None else min_run
    max_chars = s.seal_fallback_max_chars if max_chars is None else max_chars
    out: list[str] = []
    run: list[str] = []
    coalesced = 0

    def flush() -> None:
        nonlocal run, coalesced
        if len(run) >= min_run:
            out.append(f"{_SEAL_MARK}{''.join(run)}]")
            coalesced += len(run) - 1
        else:
            out.extend(run)
        run = []

    for ln in lines:
        t = ln.strip()
        if len(t) <= max_chars and _SEAL_CHAR_RE.match(t):
            run.append(t)
        else:
            flush()
            out.append(ln)
    flush()
    return out, coalesced


@dataclass
class _Piece:
    text: str
    hard: bool      # 版面还原给出的段落 / 表格行：边界已按几何定好，不再按标点猜着合并
    page: int       # 所在块（扫描件一页一块）
    first: bool     # 块内第一段


def _continue_table_row(prev: str, cur: str) -> str | None:
    """表格一行跨页：续页第一行只有被截断的后半截文字（「 | 阳极有限公司 |  | 公司」），逐格接回上一页最后一行。"""
    if not (_is_table_row(prev) and _is_table_row(cur)):
        return None
    a, b = table_cells(prev), table_cells(cur)
    if len(a) != len(b) or all(b):
        return None
    if any(c and (_LABEL_START_RE.match(c) or re.fullmatch(r"\d+", c)) for c in b):
        return None
    return " | ".join(join_wrapped(x, y, in_cell=True) for x, y in zip(a, b))


def normalize_blocks(blocks: list[str], *, merge_wrapped: bool = False) -> tuple[list[str], dict]:
    """返回 (规范化后的行列表, 统计)。统计供调用方写进 notes（动了什么要让人看见）。

    ``merge_wrapped`` 只对**按视觉行输出**的来源开启（PDF 文本层 / 扫描件 OCR）：
    docx 段落、粘贴文本本身已是逻辑段落，强行合并会把「账号：xxx」与下一行
    「乙方（供货方）：…」粘成一句，反而制造新的格式问题。

    块内有空行时（扫描件 OCR 版面还原的输出），空行分开的每一段都是已定的段落或表格行，
    只在跨页处与上一页最后一段接（句子或表格行被分页截断）。
    """
    pieces: list[_Piece] = []
    removed = 0
    n_merged = 0
    for pi, block in enumerate(blocks):
        if merge_wrapped and "\n\n" in block:
            raw_parts, hard = block.split("\n\n"), True
        elif merge_wrapped and not _is_table_row(block):
            # 文本层 PDF 返回视觉行；表格行里的换行属于单元格，不能拆行。
            raw_parts, hard = block.splitlines(), False
        else:
            raw_parts, hard = [block], False
        texts: list[str] = []
        for raw in raw_parts:
            line = _clean_chars(raw)
            if not line.strip():
                continue
            if _is_page_artifact(line):
                removed += 1
                continue
            line = line.strip()
            if merge_wrapped and "\n" in line and _is_table_row(line):
                line = _join_table_cells(line)
            texts.append(line)
        pieces.extend(_Piece(t, hard, pi, i == 0) for i, t in enumerate(texts))

    if merge_wrapped:
        # 印章单字行只出现在没有版面信息的逐行文本里
        out: list[_Piece] = []
        run: list[_Piece] = []

        def flush() -> None:
            nonlocal n_merged
            if not run:
                return
            texts, k = _coalesce_seal_fragments([p.text for p in run])
            if k:
                n_merged += k
                out.extend(_Piece(t, False, run[0].page, run[0].first) for t in texts)
            else:
                out.extend(run)
            run.clear()

        for p in pieces:
            if p.hard:
                flush()
                out.append(p)
            else:
                run.append(p)
        flush()
        pieces = out

    merged: list[_Piece] = []
    for p in pieces:
        last = merged[-1] if merged else None
        if merge_wrapped and last is not None:
            if not last.hard and not p.hard and _should_merge(last.text, p.text):
                last.text = _join(last.text, p.text)
                n_merged += 1
                continue
            if last.hard and p.hard and p.first and p.page != last.page:
                row = _continue_table_row(last.text, p.text)
                if row is not None:
                    last.text = row
                    n_merged += 1
                    continue
                if (not _is_table_row(last.text) and not _is_table_row(p.text)
                        and _should_merge(last.text, p.text)):
                    last.text = join_wrapped(last.text, p.text)
                    n_merged += 1
                    continue
        merged.append(_Piece(p.text, p.hard, p.page, p.first))
    return [p.text for p in merged], {"merged": n_merged, "removed": removed}


_CO_BUYER_TAIL_RE = re.compile(
    r"(?:以上|上述)[一二三四五六七八九十百\d]+家(?:买方|卖方|需方|供方|采购方)?(?:单位|公司)?.*$"
)


def strip_party_summary_tail(value: str) -> str:
    """剥离紧邻多主体名单末尾的扫描件粘连汇总语（如「以上十家买方单位」）。"""
    return _CO_BUYER_TAIL_RE.sub("", value)
