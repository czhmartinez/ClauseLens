"""pdf 文本层解析（PyMuPDF）。无文本层（扫描件）明确报错，整本 OCR 由接入层兜底。

版面判定一律按几何信息，不靠「页面字数」猜：
- 扫描页：图片覆盖页面面积占比高 + 正文区字符密度低（页眉页脚/水印不会让扫描页漏 OCR）；
- 表格：逐页记录页码与 bbox，只合并「上表贴页底 + 下表贴页顶 + 相邻页 + 列对齐」的跨页表，
  且在渲染 blocks 之前合并（喂给 LLM 的只有一张合并表）；无线表用文本策略重试；
- 印章：字符几何（圆周排列的单字）识别，合并成一条 [印章文字：…] 标注；
- 同一行被拆成多片段（「甲 方」「年 月 日」）按行合并。
"""
from __future__ import annotations

from app.request_tracing import traced

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app.config import get_settings
from app.core.parsing.models import ParsedDocument


class PdfNoTextLayerError(RuntimeError):
    """PDF 无文本层（疑似扫描件）。"""


@dataclass
class _Line:
    text: str
    bbox: tuple[float, float, float, float]
    size: float
    horizontal: bool = True
    fixed: bool = False          # 印章标注等不参与行合并的合成行
    pts: list[tuple[float, float]] = field(default_factory=list)   # 短行的逐字字心（印章圆周识别用）


@dataclass
class _TableRec:
    rows: list[list[str]]
    bbox: tuple | None = None            # None=无位置信息（只能按内容规则合并）
    page: int | None = None              # 末页（合并后随续表推进）
    first_page: int | None = None        # 起始页：渲染位置
    page_height: float = 0.0
    col_bounds: list[float] = field(default_factory=list)


# ------------------------------------------------------------------ 表格

def _page_tables_with_boxes(page, strategy: str | None = None) -> tuple[list[list[list[str]]], list[tuple]]:
    """抽取本页表格（行列结构）及其实例区域（bbox）。

    bbox 用来把表格里的文字从正文流里剔除——PDF 文本层会把单元格按视觉顺序拍平成
    「合同总金额//¥70188.68 元¥4211.32 元¥74400 元」这种乱序行，直接喂给模型会被读成
    「金额是占位符/未填写」（真实误判）。表格改为按行列渲染。
    """
    entries = _page_table_entries(page, strategy)
    return [e[0] for e in entries], [e[1] for e in entries if e[1]]


def _page_table_entries(page, strategy: str | None = None) -> list[tuple[list[list[str]], tuple | None, list[float]]]:
    """本页每张表：(行列, bbox 或 None, 列左边界)。strategy=None 用默认带线策略。"""
    try:
        found = page.find_tables() if strategy is None else page.find_tables(strategy=strategy)
        entries = []
        for t in getattr(found, "tables", []) or []:
            try:
                rows = [[(c or "").strip() for c in row] for row in t.extract()]
            except Exception:  # noqa: BLE001 - 单表解析失败不影响其它表
                continue
            if rows and any(any(c for c in row) for row in rows):
                bbox = getattr(t, "bbox", None)
                bbox = tuple(bbox) if bbox else None
                if strategy == "text":
                    rows, bbox = _trim_text_table(t, rows, bbox)
                cells = [c for c in (getattr(t, "cells", None) or []) if c]
                entries.append((rows, bbox, sorted({round(c[0], 1) for c in cells})))
        return entries
    except Exception:  # noqa: BLE001 - 版本不支持/页面异常都降级
        return []


def _trim_text_table(t, rows: list[list[str]], bbox: tuple | None) -> tuple[list[list[str]], tuple | None]:
    """文本策略出的表会把上方的标题行、行间空白行一并圈进来：去掉全空行，并剥掉首尾只有一格有字的行
    （表题/段尾说明），bbox 同步收缩，被剥掉的行仍留在正文里。"""
    trows = list(getattr(t, "rows", None) or [])
    keep = [i for i, r in enumerate(rows) if any(r)]
    if len(trows) != len(rows):
        return [rows[i] for i in keep], bbox
    filled = {i: sum(1 for c in rows[i] if c) for i in keep}
    med = sorted(filled.values())[len(filled) // 2] if filled else 0
    floor = min(2, med)
    while keep and filled[keep[0]] < floor:
        keep.pop(0)
    while keep and filled[keep[-1]] < floor:
        keep.pop()
    if not keep:
        return [], bbox
    boxes = [trows[i].bbox for i in keep if getattr(trows[i], "bbox", None)]
    if boxes:
        # 行框比文字行框略小，外扩几 pt 才能把整行文字圈住（用于从正文流里剔除）
        pad = 3.0
        bbox = (min(b[0] for b in boxes) - pad, min(b[1] for b in boxes) - pad,
                max(b[2] for b in boxes) + pad, max(b[3] for b in boxes) + pad)
    return [rows[i] for i in keep], bbox


def _page_tables(page) -> list[list[list[str]]]:
    return _page_tables_with_boxes(page)[0]


def _inside_bbox(block: tuple, box: tuple) -> bool:
    """文字块是否完全落在表格区域内（只认完全包含，避免误删表格外的正文）。"""
    x0, y0, x1, y1 = block[:4]
    tx0, ty0, tx1, ty1 = box[:4]
    return x0 >= tx0 - 1 and y0 >= ty0 - 1 and x1 <= tx1 + 1 and y1 <= ty1 + 1


def _is_header_like(row: list[str]) -> bool:
    joined = "".join(c or "" for c in row)
    return any(k in joined for k in ("序号", "名称", "单价", "数量", "金额", "税率", "税额", "项目", "规格"))


def _has_summary_row(rows: list[list[str]]) -> bool:
    if not rows:
        return False
    tail = "".join(c or "" for c in rows[-1])
    return any(k in tail for k in ("合计", "总计", "总金额", "价税合计", "含税总价"))


def _cols_aligned(a: list[float], b: list[float], tol: float) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def _continues(prev: _TableRec, cur: _TableRec, edge_ratio: float, col_tol: float) -> bool:
    """cur 是否为 prev 的跨页续表。有位置信息时必须同时满足：相邻页 + 上表贴页底 + 下表贴页顶 + 列对齐。"""
    if not prev.rows or not cur.rows or len(prev.rows[0]) < 2:
        return False
    if _has_summary_row(prev.rows):       # 已写合计行=表已收尾
        return False
    if prev.bbox and cur.bbox and prev.page is not None and cur.page is not None:
        if cur.page != prev.page + 1:
            return False
        if prev.bbox[3] < prev.page_height * (1 - edge_ratio) or cur.bbox[1] > cur.page_height * edge_ratio:
            return False
        if prev.col_bounds and cur.col_bounds:
            return _cols_aligned(prev.col_bounds, cur.col_bounds, col_tol)
        return len(prev.rows[0]) == len(cur.rows[0])
    # 无位置信息（只有行列内容）：沿用内容规则，列数一致 + 重复表头/续行
    if len(prev.rows[0]) != len(cur.rows[0]):
        return False
    return prev.rows[0] == cur.rows[0] or (_is_header_like(prev.rows[0]) and not _is_header_like(cur.rows[0]))


_ROW_NO = re.compile(r"\d{1,4}")
_NUMBER_CELL = re.compile(r"[\d,，.]+%?")
_TOTAL_CELL = re.compile(r"合计|总计|小计|共计")


def _decimals(cell: str) -> int | None:
    """带小数点的数字格有几位小数（格内折行先接上）；其余返回 None。"""
    m = re.fullmatch(r"[\d,，]*\.(\d+)", re.sub(r"\s+", "", cell))
    return len(m[1]) if m else None


def _piece_fits(main: str, piece: str, piece_first: bool, column: list[str]) -> bool:
    """被分页切开的一格能否接回：``main`` 在带行号的那一片里，``piece`` 在没有行号的那一片里。

    文字直接接。数字要防着把另一行的数粘上来：带小数点或千分位的是完整数字，不接；数量、单价这类数字格
    只接小数的尾巴（「125.0000」+「00」），接出来的小数位数要和同列其他行一样。"""
    main, piece = re.sub(r"\s+", "", main), re.sub(r"\s+", "", piece)
    if not main or _TOTAL_CELL.search(piece):
        return False
    if not _NUMBER_CELL.fullmatch(piece):
        return True
    if not _NUMBER_CELL.fullmatch(main):
        return piece.isdigit()          # 文字格里折到下一行的数字（「LH3246 31.」+「75」）
    top, bottom = (piece, main) if piece_first else (main, piece)
    usual = Counter(d for d in map(_decimals, column) if d is not None).most_common(1)
    return bottom.isdigit() and _decimals(top) is not None and bool(usual) and _decimals(top) + len(bottom) == usual[0][0]


def _join_cut_row(head: list[list[str]], tail: list[list[str]]) -> list[list[str]]:
    """页接缝两侧的两行是同一行被分页切成的两片时，接回一行。

    单元格内容垂直居中，行号只会落在其中一片：后半截在续页（上一行有行号、续页第一行没有），或上半截留在
    上一页（上表最后一行没有行号、续页第一行有）。都满足才接：没有行号的那一片只在另一片有字的格里有字，
    各格都接得上（见 :func:`_piece_fits`），前后行号连着往下排（27、空、28）。
    各格用换行相接，与单元格内折行同样处理。"""
    if not head or not tail:
        return head + tail
    last, first = head[-1], tail[0]
    if len(last) != len(first):
        return head + tail
    upper, lower = last[0].strip(), first[0].strip()
    if _ROW_NO.fullmatch(upper) and not lower:
        main, piece, piece_first = last, first, False
        after = tail[1][0].strip() if len(tail) > 1 else None
        if after is not None and (not after or (_ROW_NO.fullmatch(after) and int(after) != int(upper) + 1)):
            return head + tail
    elif _ROW_NO.fullmatch(lower) and not upper and len(head) > 1:
        main, piece, piece_first = first, last, True
        before = head[-2][0].strip()
        if int(lower) != (int(before) + 1 if _ROW_NO.fullmatch(before) else 1):
            return head + tail
    else:
        return head + tail
    others = head[:-1] + tail[1:]
    filled = [i for i, c in enumerate(piece) if c.strip()]
    if not filled or not all(_piece_fits(main[i], piece[i], piece_first, [r[i] for r in others if i < len(r)])
                             for i in filled):
        return head + tail
    joined = [(f"{p}\n{m}" if piece_first else f"{m}\n{p}") if p.strip() else m for m, p in zip(main, piece)]
    return head[:-1] + [joined] + tail[1:]


def _merge_table_recs(recs: list[_TableRec], *, edge_ratio: float, col_tol: float) -> list[_TableRec]:
    if len(recs) <= 1:
        return recs
    merged: list[_TableRec] = [recs[0]]
    for cur in recs[1:]:
        prev = merged[-1]
        if _continues(prev, cur, edge_ratio, col_tol):
            tail = cur.rows[1:] if cur.rows[0] == prev.rows[0] else cur.rows     # 续页重复表头只保留一份
            merged[-1] = _TableRec(rows=_join_cut_row(prev.rows, tail), bbox=cur.bbox, page=cur.page,
                                   first_page=prev.first_page, page_height=cur.page_height,
                                   col_bounds=cur.col_bounds)
        else:
            merged.append(cur)
    return merged


def _merge_cross_page_tables(tables: list[list[list[str]]]) -> list[list[list[str]]]:
    """只有行列内容（无页码/bbox）时的跨页合并：列数一致 + 重复表头/续行（按内容规则）。"""
    s = get_settings()
    recs = [_TableRec(rows=t) for t in tables]
    return [r.rows for r in _merge_table_recs(recs, edge_ratio=s.pdf_table_edge_ratio,
                                              col_tol=s.pdf_table_col_tolerance)]


# ------------------------------------------------------------------ 行抽取与行合并

_SEAL_LINE_MAX_CHARS = 4       # 参与印章圆周判定的行最长字数（弧形文字被并行时一般不超过几个字）

def _extract_lines(page) -> list[_Line]:
    """按文本流顺序取每个视觉行（含 bbox/字号/方向）。"""
    out: list[_Line] = []
    for b in page.get_text("rawdict").get("blocks", []):
        if b.get("type") != 0:
            continue
        for ln in b.get("lines", []):
            spans = ln.get("spans", [])
            text = "".join(ch["c"] for sp in spans for ch in sp.get("chars", [])).rstrip()
            if not text.strip():
                continue
            size = max((sp.get("size", 0.0) for sp in spans), default=0.0) or 10.0
            d = ln.get("dir", (1.0, 0.0))
            pts: list[tuple[float, float]] = []
            if len(text.strip()) <= _SEAL_LINE_MAX_CHARS:
                # 电子印章的弧形文字常被 MuPDF 把相邻几个字并成一"行"，逐字记字心才能按圆周判定
                pts = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
                       for sp in spans for ch in sp.get("chars", []) if ch["c"].strip() and (b := ch["bbox"])]
            out.append(_Line(text=text, bbox=tuple(ln["bbox"]), size=float(size),
                             horizontal=abs(d[1]) < 0.1, pts=pts))
    return out


def _join_fragments(left: str, right: str) -> str:
    if left[-1].isascii() and left[-1].isalnum() and right[0].isascii() and right[0].isalnum():
        return left + " " + right
    return left + right


def _merge_row_fragments(lines: list[_Line], gap_factor: float, max_chars: int) -> list[_Line]:
    """把同一行里被拆开的短片段接回去（字间距很大的「甲 方」「日期：20 年 月 日」）。

    只合并流顺序上相邻、同一基线、水平间距 <= gap_factor × 字号、且至少一侧不超过 max_chars 字的片段，
    普通表格列间距远大于这个值，不会被粘成一格。
    """
    out: list[_Line] = []
    for ln in lines:
        prev = out[-1] if out else None
        if prev is not None and not prev.fixed and not ln.fixed and prev.horizontal and ln.horizontal:
            ph, ch = prev.bbox[3] - prev.bbox[1], ln.bbox[3] - ln.bbox[1]
            overlap = min(prev.bbox[3], ln.bbox[3]) - max(prev.bbox[1], ln.bbox[1])
            gap = ln.bbox[0] - prev.bbox[2]
            short = min(len(prev.text.strip()), len(ln.text.strip())) <= max_chars
            if short and overlap >= 0.6 * min(ph, ch) and -1 <= gap <= gap_factor * max(prev.size, ln.size):
                out[-1] = _Line(
                    text=_join_fragments(prev.text.rstrip(), ln.text.lstrip()),
                    bbox=(min(prev.bbox[0], ln.bbox[0]), min(prev.bbox[1], ln.bbox[1]),
                          max(prev.bbox[2], ln.bbox[2]), max(prev.bbox[3], ln.bbox[3])),
                    size=max(prev.size, ln.size))
                continue
        out.append(ln)
    return out


# ------------------------------------------------------------------ 印章

def _fit_circle(pts: list[tuple[float, float]]):
    """Kåsa 最小二乘圆拟合。共线/点太少返回 None。"""
    n = len(pts)
    if n < 3:
        return None
    sx = sum(x for x, _ in pts)
    sy = sum(y for _, y in pts)
    sxx = sum(x * x for x, _ in pts)
    syy = sum(y * y for _, y in pts)
    sxy = sum(x * y for x, y in pts)
    z = [x * x + y * y for x, y in pts]
    sz = sum(z)
    sxz = sum(x * zz for (x, _), zz in zip(pts, z))
    syz = sum(y * zz for (_, y), zz in zip(pts, z))
    a = [[sxx, sxy, sx], [sxy, syy, sy], [sx, sy, n]]
    b = [-sxz, -syz, -sz]

    def det(m):
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
                - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))

    d = det(a)
    if abs(d) < 1e-6:
        return None
    sol = []
    for k in range(3):
        m = [row[:] for row in a]
        for r in range(3):
            m[r][k] = b[r]
        sol.append(det(m) / d)
    cx, cy = -sol[0] / 2, -sol[1] / 2
    r2 = cx * cx + cy * cy - sol[2]
    return (cx, cy, math.sqrt(r2)) if r2 > 0 else None


def _components(centers: list[tuple[float, float]], link: float) -> list[list[int]]:
    parent = list(range(len(centers)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(centers)):
        for j in range(i + 1, len(centers)):
            if math.dist(centers[i], centers[j]) <= link:
                parent[find(i)] = find(j)
    groups: dict[int, list[int]] = {}
    for i in range(len(centers)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _detect_seal_groups(lines: list[_Line], min_chars: int, max_cv: float, min_arc: float) -> list[list[int]]:
    """识别圆周排列的单字（电子印章文字）：返回每枚印章涉及的行下标（含圆内的短文字，如「合同专用章」）。

    判据是几何而非文字内容：同一字号的短行聚成一簇，簇内逐字字心拟合到一个圆上（半径残差小），
    且弧度覆盖足够。签字页的「甲 方」「年 月 日」是共线排列，拟合不成圆，不会被误吞。
    """
    owners: list[int] = []
    centers: list[tuple[float, float]] = []
    for i, ln in enumerate(lines):
        if not ln.fixed:
            for pt in ln.pts:
                owners.append(i)
                centers.append(pt)
    if len(centers) < min_chars:
        return []
    med = sorted(lines[i].size for i in owners)[len(owners) // 2]
    groups: list[list[int]] = []
    for comp in _components(centers, 2.5 * med):
        if len(comp) < min_chars:
            continue
        sizes = [lines[owners[k]].size for k in comp]
        if max(sizes) > 1.4 * min(sizes):
            continue
        pts = [centers[k] for k in comp]
        fit = _fit_circle(pts)
        if fit is None:
            continue
        cx, cy, radius = fit
        if not (med <= radius <= 150):
            continue
        dists = [math.dist(p, (cx, cy)) for p in pts]
        mean_d = sum(dists) / len(dists)
        cv = math.sqrt(sum((d - mean_d) ** 2 for d in dists) / len(dists)) / radius
        if cv > max_cv:
            continue
        angles = sorted(math.degrees(math.atan2(p[1] - cy, p[0] - cx)) % 360 for p in pts)
        gaps = [(angles[(k + 1) % len(angles)] - angles[k]) % 360 for k in range(len(angles))]
        if 360 - max(gaps) < min_arc:
            continue
        members = {owners[k] for k in comp}
        # 圆内的短文字（「合同专用章」「★」）属于同一枚印章
        for i, ln in enumerate(lines):
            if i in members or ln.fixed or len(ln.text.strip()) > 8:
                continue
            c = ((ln.bbox[0] + ln.bbox[2]) / 2, (ln.bbox[1] + ln.bbox[3]) / 2)
            if math.dist(c, (cx, cy)) <= radius:
                members.add(i)
        groups.append(sorted(members))
    return groups


def _collapse_seals(lines: list[_Line], groups: list[list[int]]) -> list[_Line]:
    if not groups:
        return lines
    drop: dict[int, list[int]] = {g[0]: g for g in groups}
    gone = {i for g in groups for i in g}
    out: list[_Line] = []
    for i, ln in enumerate(lines):
        if i in drop:
            g = drop[i]
            text = "".join(lines[k].text.strip() for k in g)
            x0 = min(lines[k].bbox[0] for k in g)
            y0 = min(lines[k].bbox[1] for k in g)
            x1 = max(lines[k].bbox[2] for k in g)
            y1 = max(lines[k].bbox[3] for k in g)
            out.append(_Line(text=f"[印章文字：{text}]", bbox=(x0, y0, x1, y1), size=ln.size, fixed=True))
        elif i not in gone:
            out.append(ln)
    return out


# ------------------------------------------------------------------ 扫描页判定

def _union_area(rects: list[tuple[float, float, float, float]]) -> float:
    """矩形并集面积（坐标压缩扫描）：叠放的图片不重复计面积。"""
    if not rects:
        return 0.0
    xs = sorted({r[0] for r in rects} | {r[2] for r in rects})
    area = 0.0
    for x0, x1 in zip(xs, xs[1:]):
        spans = sorted((r[1], r[3]) for r in rects if r[0] <= x0 and r[2] >= x1)
        covered, cur = 0.0, None
        for y0, y1 in spans:
            if cur is None or y0 > cur[1]:
                if cur is not None:
                    covered += cur[1] - cur[0]
                cur = [y0, y1]
            else:
                cur[1] = max(cur[1], y1)
        if cur is not None:
            covered += cur[1] - cur[0]
        area += covered * (x1 - x0)
    return area


def _image_coverage(page) -> float:
    w, h = page.rect.width, page.rect.height
    if w <= 0 or h <= 0:
        return 0.0
    rects = []
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, w), min(y1, h)
        if x1 > x0 and y1 > y0:
            rects.append((x0, y0, x1, y1))
    return min(1.0, _union_area(rects) / (w * h))


def _body_chars(lines: list[_Line], height: float, margin_ratio: float) -> int:
    """正文区字数：去掉上下页眉页脚带（带内的页码/页脚/水印不算正文）。"""
    lo, hi = height * margin_ratio, height * (1 - margin_ratio)
    return sum(len(ln.text.strip()) for ln in lines if lo <= (ln.bbox[1] + ln.bbox[3]) / 2 <= hi)


def _is_scan_page(page, lines: list[_Line], cfg) -> bool:
    w, h = page.rect.width, page.rect.height
    if w <= 0 or h <= 0:
        return False
    if _image_coverage(page) < cfg.pdf_scan_image_coverage:
        return False
    return _body_chars(lines, h, cfg.pdf_scan_margin_ratio) / (w * h) < cfg.pdf_scan_text_density


# ------------------------------------------------------------------ 无线表

def _looks_tabular(lines: list[_Line]) -> bool:
    """页面是否存在「多行、多列、列起点对齐」的文字排布（无线表/三线表的特征）。

    普通段落的行都是整行通栏，不会出现同一行多个片段；双栏正文每格字数很长，这里一并排除。
    """
    rows: list[list[_Line]] = []
    for ln in sorted(lines, key=lambda l: (l.bbox[1] + l.bbox[3]) / 2):
        c = (ln.bbox[1] + ln.bbox[3]) / 2
        if rows and abs(c - sum((l.bbox[1] + l.bbox[3]) / 2 for l in rows[-1]) / len(rows[-1])) <= 0.5 * ln.size:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    multi = [r for r in rows if len(r) >= 2]
    if len(multi) < 3:
        return False
    if sum(len(l.text.strip()) for r in multi for l in r) / sum(len(r) for r in multi) > 25:
        return False
    starts: dict[int, int] = {}
    for r in multi:
        for b in {round(l.bbox[0] / 6) for l in r}:
            starts[b] = starts.get(b, 0) + 1
    return sum(1 for n in starts.values() if n >= 3) >= 2


def _accept_text_table(rows: list[list[str]]) -> bool:
    """文本策略出的表要过「像表」门槛：>=3 行 x 2 列，每列填充率够，单元格短（不是整段文字）。"""
    if len(rows) < 3:
        return False
    ncol = max(len(r) for r in rows)
    if ncol < 2:
        return False
    cells = [c for r in rows for c in r]
    if sum(1 for c in cells if c) / max(1, len(cells)) < 0.6:
        return False
    for k in range(ncol):
        col = [r[k] if k < len(r) else "" for r in rows]
        if sum(1 for c in col if c) / len(col) < 0.5:
            return False
    return max(len(c) for c in cells) <= 60


def _page_table_recs(page, pno: int, lines: list[_Line], cfg) -> list[_TableRec]:
    entries = _page_table_entries(page)
    if not entries and cfg.pdf_table_text_strategy and _looks_tabular(lines):
        entries = [e for e in _page_table_entries(page, "text") if e[1] and _accept_text_table(e[0])]
    h = page.rect.height
    return [_TableRec(rows=rows, bbox=bbox, page=pno, first_page=pno, page_height=h, col_bounds=bounds)
            for rows, bbox, bounds in entries]


# ------------------------------------------------------------------ 主流程

@dataclass
class _PageData:
    index: int
    lines: list[_Line]
    recs: list[_TableRec]
    is_scan: bool
    text_chars: int


@traced
def _analyze_page(page, pno: int, cfg) -> _PageData:
    lines = _extract_lines(page)
    scan = _is_scan_page(page, lines, cfg)
    text_chars = sum(len(ln.text.strip()) for ln in lines)
    if scan:
        recs: list[_TableRec] = []     # 扫描页整页走 OCR，文本层里的零碎文字不按表处理
    else:
        recs = _page_table_recs(page, pno, lines, cfg)
        boxes = [r.bbox for r in recs if r.bbox]
        if boxes:
            # 表格区域内的文字不再按视觉顺序进正文，改由按行列渲染
            lines = [ln for ln in lines if not any(_inside_bbox(ln.bbox, box) for box in boxes)]
    lines = _collapse_seals(lines, _detect_seal_groups(
        lines, cfg.pdf_seal_min_chars, cfg.pdf_seal_max_radius_cv, cfg.pdf_seal_min_arc_degrees))
    lines = _merge_row_fragments(lines, cfg.pdf_row_merge_gap_factor, cfg.pdf_row_merge_max_chars)
    return _PageData(index=pno, lines=lines, recs=recs, is_scan=scan, text_chars=text_chars)


def _ocr_mixed_pages(doc, pages: list[_PageData], cfg, report: dict) -> dict[int, list[str]]:
    """混排 PDF 的扫描页补 OCR：与整本扫描件共用线程池与页数上限（ocr_max_pages），结果按页号返回。"""
    from app.core.ocr import get_ocr_engine, ocr_page_images, render_doc_pages

    scan_idx = [p.index for p in pages if p.is_scan]
    report["scan_pages"] = [i + 1 for i in scan_idx]
    engine = get_ocr_engine(cfg)
    if not getattr(engine, "available", False):
        report["ocr_unavailable"] = True
        return {}
    todo, skipped = scan_idx[:cfg.ocr_max_pages], scan_idx[cfg.ocr_max_pages:]
    if skipped:
        report["ocr_truncated"] = True
        report["ocr_skipped_pages"] = [i + 1 for i in skipped]
    out: dict[int, list[str]] = {}
    for i, text, _, _ in ocr_page_images(render_doc_pages(doc, todo), engine, settings=cfg):
        out[i] = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    report["ocr_pages_done"] = sorted(i + 1 for i, t in out.items() if t)
    return out


@traced
def parse(path: str | Path, *, report: dict | None = None) -> ParsedDocument:
    """解析 PDF 文本层。``report`` 传入 dict 时写入混排扫描页的 OCR 情况
    （scan_pages / ocr_pages_done / ocr_unavailable / ocr_truncated / ocr_skipped_pages / total_pages），
    供接入层提示用户，不进正文。"""
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的明确提示
        raise RuntimeError("需要 PyMuPDF：pip install pymupdf") from exc

    cfg = get_settings()
    rep = report if report is not None else {}
    with fitz.open(str(path)) as doc:
        n_pages = len(doc)
        pages = [_analyze_page(page, pno, cfg) for pno, page in enumerate(doc)]
        rep["total_pages"] = n_pages
        text_total = sum(p.text_chars for p in pages)
        # 每页都是扫描页（或文本层为空）→ 视同无文本层，由接入层整本 OCR
        if text_total == 0 or (pages and all(p.is_scan for p in pages)):
            raise PdfNoTextLayerError(
                "PDF 无文本层（疑似扫描件）：请粘贴文本或上传含文本层的文件（OCR 留 v2）"
            )
        ocr_lines = _ocr_mixed_pages(doc, pages, cfg, rep) if any(p.is_scan for p in pages) else {}

    # 跨页表格先合并再渲染：blocks 里只会出现一张合并表
    merged = _merge_table_recs([r for p in pages for r in p.recs],
                               edge_ratio=cfg.pdf_table_edge_ratio, col_tol=cfg.pdf_table_col_tolerance)
    by_first: dict[int, list[_TableRec]] = {}
    for rec in merged:
        by_first.setdefault(rec.first_page, []).append(rec)

    blocks: list[str] = []
    for p in pages:
        have = {ln.text.strip() for ln in p.lines}
        blocks.extend(ln.text for ln in p.lines)
        # 扫描页补 OCR；页脚/水印这类文本层已有的行不重复追加。OCR 版面还原的每行已是一段或一个表格行，
        # 整页用空行连成一块，正文规范化不再把段与段猜着合并
        extra = [t for t in ocr_lines.get(p.index, []) if t.strip() not in have]
        if extra:
            blocks.append("\n\n".join(extra))
        for rec in by_first.get(p.index, []):
            for row in rec.rows:
                cells = [c for c in row if c]
                if cells:
                    blocks.append(" | ".join(cells))
    return ParsedDocument(blocks=blocks, tables=[r.rows for r in merged], source="pdf")
