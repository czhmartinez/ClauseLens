"""扫描件页面版面还原：OCR 文字框 → 按阅读顺序排好的段落与表格行（纯几何与颜色，不做语义判断，红线1）。

2026-11-19 合同模板包实跑暴露的问题与对应处理：

- 公章：红章压在正文上，OCR 读出「郑州科」「专用」等碎字插进句子，还挡住章下面的黑字。
  识别前去掉红色像素（:func:`remove_red_ink`），章下的「经办人：朱学跃」「账号：…」也能认出来。
- 行序：章字框有七八行高，旧的聚行把行的上下范围随成员不断扩大，几行并成一行、顺序打乱。
  这里按成员上下沿的平均值聚行，过高的竖长框不参与聚行（:func:`_group_rows`）。
- 表格：单元格里折行的文字被识别成独立的行，和其他列混在一起。页面有表格线时按线还原单元格，
  每个表格行输出一行「单元格 | 单元格」，单元格内的多行接回一段（:func:`_detect_tables`）。
- 段落：只有占满整行宽度、且下一行既不缩进也不是编号的行才与下一行接成一段；其余换行都是段落边界，
  段落之间用空行分隔，正文规范化据此不再按标点猜着合并。
- 空格：单字框间距明显大于字宽处补回 OCR 吞掉的空格（只在字母、数字之间，如「25-32 7.5kW」）。
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

import numpy as np

from app.core.parsing.text_normalize import join_wrapped

# 印章红：红通道高于绿、蓝，黑字三通道相等。两档阈值（样本实测）：
# - 送 OCR 前去章用严档（R−max(G,B)>50）：只去饱和的章墨，章下黑字笔画边缘带一点粉色也保留，
#   放宽到 22 时章下的「91330825…」会被认成「01330825…」；
# - 判断某条直线、某个大框是不是章用宽档（>22）：扫描件章色偏粉，实测 R≈160–205、R−max(G,B)≈25–48。
_RED_MIN = 100
_RED_MARGIN_OCR = 50
_RED_MARGIN_SEAL = 22


def red_mask(img: np.ndarray, *, margin: int = _RED_MARGIN_SEAL) -> np.ndarray | None:
    """印章红像素掩码；灰度图返回 None。"""
    if img.ndim != 3 or img.shape[2] < 3:
        return None
    r = img[..., 0].astype(np.int16)
    g = img[..., 1].astype(np.int16)
    b = img[..., 2].astype(np.int16)
    return (r > _RED_MIN) & (r - np.maximum(g, b) > margin)

_CHECKBOX_CHARS = "□☐☑☒■"
# 段落起始标记：编号、条目、勾选框等（这些行即使上一行写满了也另起一段）
_PARA_START_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百零〇0-9]+[章节条款]"
    r"|[一二三四五六七八九十]+[、.．]"
    r"|[（(][一二三四五六七八九十0-9]{1,3}[）)]"
    r"|\d{1,3}[、.．](?!\d)"                                  # 1. / 2、（「2天」「2.5kW」不算）
    r"|\d{1,3}(?:[.．]\d{1,3})+(?=\s*[一-鿿])"        # 2.1卖方 / 3.2.1
    r"|[①②③④⑤⑥⑦⑧⑨⑩]"
    r"|[□☐☑☒■◆●•▪]"
    r"|附件|附表|注[：:])"
)


@dataclass
class _Glyph:
    text: str
    x0: float
    x1: float


@dataclass
class _Box:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    glyphs: list[_Glyph] = field(default_factory=list)

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class _Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    max_gap: float = 0.0   # 行内相邻文字框的最大间距：大间距是「卖方：… 签订时间：…」这类并排字段


@dataclass
class _Seg:
    pos: float   # 横线的 y / 竖线的 x
    a: float     # 起点（横线 x0 / 竖线 y0）
    b: float     # 终点


@dataclass
class _Cell:
    x0: float
    y0: float
    x1: float
    y1: float
    row: int
    col: int
    items: list[_Box] = field(default_factory=list)


@dataclass
class _Table:
    x0: float
    y0: float
    x1: float
    y1: float
    cells: list[_Cell]
    n_rows: int


def remove_red_ink(img: np.ndarray) -> tuple[np.ndarray, int]:
    """送 OCR 前去掉红章：返回去章后的图像副本与去掉的像素数（灰度图原样返回）。"""
    mask = red_mask(img, margin=_RED_MARGIN_OCR)
    if mask is None:
        return img, 0
    n = int(mask.sum())
    if not n:
        return img, 0
    out = img.copy()
    out[mask] = 255
    return out, n


def _points(box) -> list[tuple[float, float]]:
    if hasattr(box, "tolist"):
        box = box.tolist()
    return [(float(p[0]), float(p[1])) for p in box]


def _is_ascii_alnum(ch: str) -> bool:
    return len(ch) == 1 and ch.isascii() and ch.isalnum()


def _respace(text: str, glyphs: list[_Glyph]) -> str:
    """单字框间距明显大于字宽的字母/数字之间补回空格（OCR 把「25-32 7.5kW」认成「25-327.5kW」）。"""
    chars = [c for c in text if not c.isspace()]
    if len(glyphs) != len(chars) or "".join(g.text for g in glyphs) != "".join(chars):
        return text
    widths = [g.x1 - g.x0 for g in glyphs if _is_ascii_alnum(g.text)]
    if len(widths) < 2:
        return text
    cw = statistics.median(widths)
    out: list[str] = []
    gi = 0
    for ch in text:
        if ch.isspace():
            out.append(ch)
            continue
        if gi and out and not out[-1].isspace():
            prev, cur = glyphs[gi - 1], glyphs[gi]
            if _is_ascii_alnum(prev.text) and _is_ascii_alnum(cur.text) and cur.x0 - prev.x1 > 0.6 * cw:
                out.append(" ")
        out.append(ch)
        gi += 1
    return "".join(out)


def boxes_from_output(out) -> list[_Box]:
    """把 RapidOCR 结果（boxes / txts / word_results）转成文字框；没有坐标时返回空列表。"""
    boxes = getattr(out, "boxes", None)
    txts = getattr(out, "txts", None)
    if boxes is None or txts is None or len(boxes) != len(txts):
        return []
    words = getattr(out, "word_results", None)
    result: list[_Box] = []
    for i, (box, txt) in enumerate(zip(boxes, txts)):
        if not txt or not str(txt).strip():
            continue
        try:
            pts = _points(box)
        except (TypeError, IndexError, ValueError):
            continue
        if not pts:
            continue
        glyphs: list[_Glyph] = []
        if words is not None and i < len(words) and words[i]:
            for w in words[i]:
                try:
                    gp = _points(w[2])
                except (TypeError, IndexError, ValueError):
                    glyphs = []
                    break
                glyphs.append(_Glyph(text=str(w[0]), x0=min(p[0] for p in gp), x1=max(p[0] for p in gp)))
        text = _respace(str(txt), glyphs) if glyphs else str(txt)
        result.append(_Box(text=text, x0=min(p[0] for p in pts), y0=min(p[1] for p in pts),
                           x1=max(p[0] for p in pts), y1=max(p[1] for p in pts), glyphs=glyphs))
    return result


def _median_height(boxes: list[_Box]) -> float:
    hs = [b.h for b in boxes if len(b.text.strip()) >= 2 and b.h > 0]
    if not hs:
        hs = [b.h for b in boxes if b.h > 0]
    return statistics.median(hs) if hs else 20.0


def _removed_ratio(b: _Box, removed, ink) -> float:
    """框内被去掉的红墨占（红墨 + 剩余墨迹）的比例；没有去红信息时为 0。"""
    if removed is None or ink is None:
        return 0.0
    y0, y1 = max(0, int(b.y0)), int(b.y1) + 1
    x0, x1 = max(0, int(b.x0)), int(b.x1) + 1
    red = int(removed[y0:y1, x0:x1].sum())
    return red / max(1, red + int(ink[y0:y1, x0:x1].sum()))


def _is_stray(b: _Box, h_med: float, removed=None, ink=None) -> bool:
    """章字残留或竖排碎字：不参与聚行和段落。

    样本实测：章字残留框高是正文行高的 2.2–5.6 倍、框内去掉的红墨占 38%–100%（「专用」「郑州」「德机」
    「合同专用」）；标题等大字最高 1.52 倍。没有去红信息（灰度扫描）时只认高大于宽的竖长框。
    """
    if b.h <= 2.0 * h_med:
        return False
    return b.h > 1.5 * b.w or _removed_ratio(b, removed, ink) >= 0.3


def _group_rows(boxes: list[_Box], h_med: float) -> list[list[_Box]]:
    """按竖直重叠聚成视觉行：行的上下沿取成员平均值，不随单个大框扩张。"""
    rows: list[dict] = []
    for b in sorted(boxes, key=lambda x: x.cy):
        best, best_ratio = None, 0.0
        for row in rows[-6:]:
            top, bottom = row["y0"], row["y1"]
            overlap = min(b.y1, bottom) - max(b.y0, top)
            if overlap <= 0:
                continue
            small, big = sorted((max(b.h, 1e-6), max(bottom - top, 1e-6)))
            if big > 1.8 * small:
                continue        # 高度差太多的不是同一行（大框会把上下几行都罩住）
            ratio = overlap / small
            if ratio > 0.5 and ratio > best_ratio:
                best, best_ratio = row, ratio
        if best is None:
            rows.append({"items": [b], "y0": b.y0, "y1": b.y1})
        else:
            best["items"].append(b)
            n = len(best["items"])
            best["y0"] += (b.y0 - best["y0"]) / n
            best["y1"] += (b.y1 - best["y1"]) / n
    out = []
    for row in sorted(rows, key=lambda r: (r["y0"] + r["y1"]) / 2):
        out.append(sorted(row["items"], key=lambda x: x.x0))
    return out


def _row_line(items: list[_Box]) -> _Line:
    parts: list[str] = []
    prev = None
    max_gap = 0.0
    for it in items:
        t = it.text.strip()
        if not t:
            continue
        if prev is not None and parts and it.x0 < prev.x1 - 0.5 * min(prev.h, it.h):
            parts[-1] = parts[-1] + t            # 水平重叠：同一段文字被切成两个框
        else:
            if prev is not None:
                max_gap = max(max_gap, it.x0 - prev.x1)
            parts.append(t)
        prev = it
    return _Line(text=" ".join(parts), x0=min(i.x0 for i in items), y0=min(i.y0 for i in items),
                 x1=max(i.x1 for i in items), y1=max(i.y1 for i in items), max_gap=max_gap)


def _binarize(img: np.ndarray):
    import cv2

    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if img.ndim == 3 else img
    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)
    return bw


def _segments(mask, horizontal: bool, min_len: int, max_thick: float, removed=None, bw=None) -> list[_Seg]:
    import cv2

    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    segs: list[_Seg] = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i][:5])
        if horizontal:
            # 扫描件轻微弯曲会让 1500px 长线的包围盒略高于 max_thick；按平均线宽（area/w）判粗细，同时限死包围盒斜度
            if not (w >= min_len and area / w <= max_thick and h <= max(max_thick, 0.04 * w)):
                continue
        else:
            if not (h >= min_len and area / h <= max_thick and w <= max(max_thick, 0.04 * h)):
                continue
        if removed is not None:
            own = labels[y:y + h, x:x + w] == i
            if bw is not None:
                own_ink = own & (bw[y:y + h, x:x + w] > 0)
                if own_ink.any():
                    own = own_ink
            if removed[y:y + h, x:x + w][own].mean() > 0.5:
                continue        # 红章圆环在切线方向形成的短直段，不是表格线
        if horizontal:
            segs.append(_Seg(pos=y + h / 2, a=x, b=x + w))
        else:
            segs.append(_Seg(pos=x + w / 2, a=y, b=y + h))
    # 同一条线被扫描断成几截（相隔一两个像素）：接回一条，否则覆盖率不够，两格会被误当成合并单元格。
    # 跨 round(pos / 3) 桶时 s.a 不单调，必须双向检查区间相接并同步更新 last.a，否则前段会被静默吞掉
    merged: list[_Seg] = []
    for s in sorted(segs, key=lambda s: (round(s.pos / 3), s.a)):
        last = merged[-1] if merged else None
        if last is not None and abs(last.pos - s.pos) <= 3 and s.a <= last.b + 4 and s.b >= last.a - 4:
            last.a = min(last.a, s.a)
            last.b = max(last.b, s.b)
        else:
            merged.append(_Seg(pos=s.pos, a=s.a, b=s.b))
    return merged


def _cluster(values: list[float], tol: float) -> list[float]:
    out: list[list[float]] = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def _covered(segs: list[_Seg], pos: float, a: float, b: float, tol: float) -> bool:
    """同一条格线在格内断成两截时按并集总覆盖率判定，避免把带小断口的实线误判为合并单元格。"""
    spans = sorted((max(s.a, a), min(s.b, b)) for s in segs
                   if abs(s.pos - pos) <= tol and min(s.b, b) > max(s.a, a))
    if not spans:
        return False
    total = 0.0
    ca, cb = spans[0]
    for sa, sb in spans[1:]:
        if sa <= cb:
            cb = max(cb, sb)
        else:
            total += cb - ca
            ca, cb = sa, sb
    total += cb - ca
    return total >= 0.6 * (b - a)


def _checkbox_state(bw, x0: float, y0: float, x1: float, y1: float) -> str | None:
    """区域内有方框时判断是否打勾：返回 ☑ / ☐；不是方框返回 None。

    OCR 对勾选框的置信度只有 0.5 左右，同一个框换张图就可能认丢（☑本合同… → 本合同…），
    而选的是哪一项决定质保等条款是否适用，所以按图像重新判定。样本实测：打勾的框内墨迹占 30%–38%，空框 0%。
    """
    import cv2

    reg = bw[max(0, int(y0)):int(y1) + 1, max(0, int(x0)):int(x1) + 1]
    if reg.size == 0:
        return None
    n, lab, stats, _ = cv2.connectedComponentsWithStats(reg, connectivity=8)
    h_reg = reg.shape[0]
    for i in range(1, n):
        x, y, w, h = (int(v) for v in stats[i][:4])
        if not (0.45 * h_reg <= h <= 1.1 * h_reg and 0.7 <= w / max(h, 1) <= 1.4):
            continue
        comp = lab[y:y + h, x:x + w] == i
        t = max(1, int(round(min(w, h) * 0.18)))
        edges = (comp[:t, :].mean(), comp[-t:, :].mean(), comp[:, :t].mean(), comp[:, -t:].mean())
        if min(edges) < 0.45:
            continue
        inner = reg[y + t:y + h - t, x + t:x + w - t] > 0
        if inner.size == 0:
            continue
        return "☑" if inner.mean() > 0.10 else "☐"
    return None


def _fix_checkboxes(b: _Box, bw) -> None:
    """按图像校正勾选框：已认出的框重判是否打勾；字间空出一个字宽的位置有方框时补上。"""
    chars = [c for c in b.text if not c.isspace()]
    if not b.glyphs or len(chars) != len(b.glyphs):
        return
    out: list[str] = []
    gi = 0
    prev_x1 = b.x0
    for ch in b.text:
        if ch.isspace():
            out.append(ch)
            continue
        g = b.glyphs[gi]
        gi += 1
        if g.x0 - prev_x1 >= 0.6 * b.h:
            mark = _checkbox_state(bw, prev_x1, b.y0, g.x0, b.y1)
            if mark:
                out.append(mark)
        if ch in _CHECKBOX_CHARS:
            ch = _checkbox_state(bw, g.x0 - 2, b.y0, g.x1 + 2, b.y1) or ch
        out.append(ch)
        prev_x1 = g.x1
    b.text = "".join(out)


_SKEW_MIN = 0.002       # 每 1000 像素差 2 像素以内不算歪
_SKEW_MAX = 0.05        # 约 2.9°；再歪就不是扫描时放偏了一点，不在这里处理
_PERSPECTIVE_MAX = 0.08  # 手机拍件/进纸器梯形畸变单边斜率上限（约 4.6°）


def _skew_slope(bw, h_med: float) -> float:
    """页面歪斜的斜率（向右每走 1 像素，横线下移多少像素），按长横线的走向取；不到两条长横线或基本不歪时为 0。"""
    import cv2

    width = bw.shape[1]
    hk = max(20, width // 40)
    hmask = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (hk, 1)))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(hmask, connectivity=8)
    thick = max(6.0, h_med * 0.4)
    lines: list[tuple[float, int]] = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i][:5])
        if w < 0.2 * width or area / w > thick:
            continue        # 短线走向不准；又宽又厚的是色块不是线
        ys, xs = np.nonzero(labels[y:y + h, x:x + w] == i)
        lines.append((float(np.polyfit(xs, ys, 1)[0]), w))
    if len(lines) < 2:
        return 0.0
    lines.sort()
    half, run = sum(w for _, w in lines) / 2, 0
    for slope, w in lines:          # 按线长加权取中位数，个别画歪的线不影响
        run += w
        if run >= half:
            return slope if _SKEW_MIN <= abs(slope) <= _SKEW_MAX else 0.0
    return 0.0


def _long_lines(bw, horizontal: bool, h_med: float, removed=None) -> list[tuple[float, float, float, float, float]]:
    """提取用于透视/剪切纠偏的长表框线，返回 (slope, intercept, start, end, center)。
    横线拟合 y = slope * x + intercept；竖线拟合 x = slope * y + intercept。"""
    import cv2

    height, width = bw.shape[:2]
    if horizontal:
        k = max(20, width // 40)
        dil = cv2.dilate(bw, np.ones((3, 1), np.uint8))
        mask = cv2.morphologyEx(dil, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k, 1)))
        min_len = 0.2 * width
    else:
        k = max(20, height // 40)
        dil = cv2.dilate(bw, np.ones((1, 3), np.uint8))
        mask = cv2.morphologyEx(dil, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, k)))
        min_len = 0.15 * height
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    thick = max(8.0, h_med * 0.5)
    out: list[tuple[float, float, float, float, float]] = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i][:5])
        if horizontal:
            if w < min_len or area / w > thick or y < 5 or y + h > height - 5:
                continue
        else:
            if h < min_len or area / h > thick or x < 5 or x + w > width - 5:
                continue
        own = labels[y:y + h, x:x + w] == i
        if removed is not None:
            own_ink = own & (bw[y:y + h, x:x + w] > 0)
            if own_ink.any() and removed[y:y + h, x:x + w][own_ink].mean() > 0.5:
                continue
        ys, xs = np.nonzero(own)
        if horizontal:
            slope, b = (float(v) for v in np.polyfit(xs + x, ys + y, 1))
            if abs(slope) <= _PERSPECTIVE_MAX:
                out.append((slope, b, float(x), float(x + w), y + h / 2))
        else:
            slope, b = (float(v) for v in np.polyfit(ys + y, xs + x, 1))
            if abs(slope) <= _PERSPECTIVE_MAX:
                out.append((slope, b, float(y), float(y + h), x + w / 2))
    return out


def _perspective_matrix(bw, h_med: float, removed=None) -> tuple[np.ndarray | None, bool]:
    """用表格最外侧两横两竖长线求四点透视纠偏矩阵，同时纠正梯形透视与进纸器剪切（横竖线斜率不同）。
    返回 (matrix, has_straight_grid)：若外框本来端正（四边斜率都小于 _SKEW_MIN），返回 (None, True) 跳过旋转。"""
    import cv2

    height, width = bw.shape[:2]
    hl = sorted(_long_lines(bw, True, h_med, removed), key=lambda t: t[4])
    vl = sorted(_long_lines(bw, False, h_med, removed), key=lambda t: t[4])
    if len(hl) < 2 or len(vl) < 2:
        return None, False
    top, bot = hl[0], hl[-1]
    left, right = vl[0], vl[-1]
    if bot[4] - top[4] < 0.15 * height or right[4] - left[4] < 0.2 * width:
        return None, False
    # 四条外框线必须相互交叠，防止页眉孤立横线与正文竖线误拼
    margin = 2.0 * h_med
    if (top[3] < left[4] - margin or top[2] > right[4] + margin
            or bot[3] < left[4] - margin or bot[2] > right[4] + margin
            or left[3] < top[4] - margin or left[2] > bot[4] + margin
            or right[3] < top[4] - margin or right[2] > bot[4] + margin):
        return None, False
    if max(abs(top[0]), abs(bot[0]), abs(left[0]), abs(right[0])) < _SKEW_MIN:
        return None, True
    if abs(top[0] - bot[0]) > _PERSPECTIVE_MAX or abs(left[0] - right[0]) > _PERSPECTIVE_MAX:
        return None, False

    def _intersect(hline, vline) -> list[float]:
        mh, bh = hline[0], hline[1]
        mv, bv = vline[0], vline[1]
        y = (mh * bv + bh) / (1.0 - mh * mv)
        return [mv * y + bv, y]

    src = np.array([
        _intersect(top, left), _intersect(top, right), _intersect(bot, right), _intersect(bot, left),
    ], dtype=np.float32)
    x0 = (src[0][0] + src[3][0]) / 2
    x1 = (src[1][0] + src[2][0]) / 2
    y0 = (src[0][1] + src[1][1]) / 2
    y1 = (src[2][1] + src[3][1]) / 2
    if x1 - x0 < 0.2 * width or y1 - y0 < 0.15 * height:
        return None, False
    dst = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float32)
    return cv2.getPerspectiveTransform(src, dst), False


def _warp_point(m: np.ndarray, x: float, y: float) -> tuple[float, float]:
    w = float(m[2, 0] * x + m[2, 1] * y + m[2, 2])
    return float(m[0, 0] * x + m[0, 1] * y + m[0, 2]) / w, float(m[1, 0] * x + m[1, 1] * y + m[1, 2]) / w


def _warp_perspective(bw, removed, boxes: list[_Box], m: np.ndarray):
    """按透视矩阵把线图、去红掩码和文字框（含单字横坐标）同步投影到正交网格坐标系。"""
    import cv2

    height, width = bw.shape[:2]
    # 150 DPI 扫描件的 1px 细格线用 INTER_NEAREST 透视重采样会随机掉点断线；线性插值后按阈值回二值保连续
    bw = (cv2.warpPerspective(bw, m, (width, height), flags=cv2.INTER_LINEAR, borderValue=0) > 100).astype(np.uint8) * 255
    if removed is not None:
        removed = cv2.warpPerspective(removed.astype(np.uint8), m, (width, height),
                                      flags=cv2.INTER_NEAREST, borderValue=0) > 0
    moved: list[_Box] = []
    for b in boxes:
        nx0, _ = _warp_point(m, b.x0, b.cy)
        nx1, _ = _warp_point(m, b.x1, b.cy)
        _, ny0 = _warp_point(m, b.cx, b.y0)
        _, ny1 = _warp_point(m, b.cx, b.y1)
        glyphs = [_Glyph(text=g.text, x0=_warp_point(m, g.x0, b.cy)[0], x1=_warp_point(m, g.x1, b.cy)[0])
                  for g in b.glyphs]
        moved.append(_Box(text=b.text, x0=nx0, y0=ny0, x1=nx1, y1=ny1, glyphs=glyphs))
    return bw, removed, moved


def _deskew(bw, removed, boxes: list[_Box], slope: float):
    """把线图、去红掩码和文字框按斜率一起转正，只用来找表格线和把字归到格里；送去识别的图不动。"""
    import math

    import cv2

    height, width = bw.shape[:2]
    m = cv2.getRotationMatrix2D((width / 2, height / 2), math.degrees(math.atan(slope)), 1.0)
    bw = cv2.warpAffine(bw, m, (width, height), flags=cv2.INTER_NEAREST)
    if removed is not None:
        removed = cv2.warpAffine(removed.astype(np.uint8), m, (width, height), flags=cv2.INTER_NEAREST) > 0
    moved: list[_Box] = []
    for b in boxes:
        dx = m[0, 0] * b.cx + m[0, 1] * b.cy + m[0, 2] - b.cx
        dy = m[1, 0] * b.cx + m[1, 1] * b.cy + m[1, 2] - b.cy
        moved.append(_Box(text=b.text, x0=b.x0 + dx, y0=b.y0 + dy, x1=b.x1 + dx, y1=b.y1 + dy,
                          glyphs=[_Glyph(text=g.text, x0=g.x0 + dx, x1=g.x1 + dx) for g in b.glyphs]))
    return bw, removed, moved


def _rectify(bw, removed, boxes: list[_Box], h_med: float):
    """优先按表格四边做透视纠偏（兼容梯形与剪切畸变）；没有成片长网格时退回旧刚性转正。"""
    m, straight = _perspective_matrix(bw, h_med, removed)
    if m is not None:
        return _warp_perspective(bw, removed, boxes, m)
    if not straight:
        slope = _skew_slope(bw, h_med)
        if slope:
            return _deskew(bw, removed, boxes, slope)
    return bw, removed, boxes


def _detect_tables(bw, h_med: float, removed=None) -> list[_Table]:
    """按表格线还原单元格（合并单元格按「两格之间没有分隔线」判定）。没有完整网格的区域不当表格。"""
    import cv2

    height, width = bw.shape[:2]
    hk = max(20, width // 40)
    # RapidOCR 文字框带上下留白，常接近单行单元格高度（33px vs 34px）；取 0.9*h_med 既高于字形竖笔画，又不抹掉单行竖隔线
    vk = max(12, int(round(h_med * 0.9)))
    thick = max(6.0, h_med * 0.4)
    # 1–2px 细线经扫描或透视采样后会出现 1px 阶梯断点；沿法向扩 1px 桥接阶梯，不拉长线段
    hdil = cv2.dilate(bw, np.ones((3, 1), np.uint8))
    vdil = cv2.dilate(bw, np.ones((1, 3), np.uint8))
    hmask = cv2.morphologyEx(hdil, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (hk, 1)))
    vmask = cv2.morphologyEx(vdil, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, vk)))
    hsegs = _segments(hmask, True, hk, thick, removed, bw)
    vsegs = _segments(vmask, False, vk, thick, removed, bw)
    if len(hsegs) < 2 or len(vsegs) < 2:
        return []
    grid = cv2.dilate(cv2.bitwise_or(hmask, vmask), np.ones((5, 5), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(grid, connectivity=8)
    tol = max(4.0, 0.35 * h_med)
    tables: list[_Table] = []
    for i in range(1, n):
        x, y, w, h = (int(v) for v in stats[i][:4])
        if w < 3 * h_med or h < 1.5 * h_med:
            continue
        hs = [s for s in hsegs if y - 3 <= s.pos <= y + h + 3 and s.a >= x - 3 and s.b <= x + w + 3]
        vs = [s for s in vsegs if x - 3 <= s.pos <= x + w + 3 and s.a >= y - 3 and s.b <= y + h + 3]
        ys = _cluster([s.pos for s in hs], tol)
        xs = _cluster([s.pos for s in vs], tol)
        if vs and ys:
            # 表格跨页：本页最后一行没有底线（或续页第一行没有顶线），竖线却一直延伸到页边，按竖线端点补一条边界
            v_top, v_bottom = min(s.a for s in vs), max(s.b for s in vs)
            if v_bottom - ys[-1] > 0.8 * h_med:
                ys.append(v_bottom)
            if ys[0] - v_top > 0.8 * h_med:
                ys.insert(0, v_top)
        if hs and xs:
            # 左右不封边的表格：横线比最外侧竖线长出一列，按横线端点补左右边界
            long_h = [s for s in hs if s.b - s.a >= 0.5 * w]
            if long_h:
                h_left, h_right = min(s.a for s in long_h), max(s.b for s in long_h)
                if xs[0] - h_left > 0.8 * h_med:
                    xs.insert(0, h_left)
                if h_right - xs[-1] > 0.8 * h_med:
                    xs.append(h_right)
        if len(ys) < 2 or len(xs) < 2 or (len(ys) - 1) * (len(xs) - 1) < 2:
            continue
        nr, nc = len(ys) - 1, len(xs) - 1
        parent = list(range(nr * nc))

        def find(k: int) -> int:
            while parent[k] != k:
                parent[k] = parent[parent[k]]
                k = parent[k]
            return k

        def union(p: int, q: int) -> None:
            rp, rq = find(p), find(q)
            if rp != rq:
                parent[max(rp, rq)] = min(rp, rq)

        for r in range(nr):
            for c in range(nc):
                if c + 1 < nc and not _covered(vs, xs[c + 1], ys[r], ys[r + 1], tol):
                    union(r * nc + c, r * nc + c + 1)
                if r + 1 < nr and not _covered(hs, ys[r + 1], xs[c], xs[c + 1], tol):
                    union(r * nc + c, (r + 1) * nc + c)
        groups: dict[int, list[tuple[int, int]]] = {}
        for r in range(nr):
            for c in range(nc):
                groups.setdefault(find(r * nc + c), []).append((r, c))
        cells: list[_Cell] = []
        for members in groups.values():
            r0 = min(r for r, _ in members)
            c0 = min(c for _, c in members)
            r1 = max(r for r, _ in members)
            c1 = max(c for _, c in members)
            cells.append(_Cell(x0=xs[c0], y0=ys[r0], x1=xs[c1 + 1], y1=ys[r1 + 1], row=r0, col=c0))
        if len(cells) < 2:
            continue
        tables.append(_Table(x0=xs[0], y0=ys[0], x1=xs[-1], y1=ys[-1], cells=cells, n_rows=nr))
    return tables


def _cell_of(cells: list[_Cell], x: float, y: float) -> _Cell | None:
    for cell in cells:
        if cell.x0 - 2 <= x <= cell.x1 + 2 and cell.y0 - 2 <= y <= cell.y1 + 2:
            return cell
    return None


def _split_by_cells(b: _Box, cells: list[_Cell]) -> list[tuple[_Cell, _Box]] | None:
    """一个文字框跨了几个单元格（字贴着竖线时常见）：按单字框中心分到各自单元格。"""
    if not b.glyphs:
        return None
    chars = [c for c in b.text if not c.isspace()]
    if len(chars) != len(b.glyphs):
        return None
    pieces: list[tuple[_Cell, list[str], float, float]] = []
    gi = 0
    pending_space = False
    for ch in b.text:
        if ch.isspace():
            pending_space = True
            continue
        g = b.glyphs[gi]
        gi += 1
        cell = _cell_of(cells, (g.x0 + g.x1) / 2, b.cy)
        if cell is None:
            return None
        if pieces and pieces[-1][0] is cell:
            if pending_space:
                pieces[-1][1].append(" ")
            pieces[-1][1].append(ch)
            pieces[-1] = (cell, pieces[-1][1], pieces[-1][2], g.x1)
        else:
            pieces.append((cell, [ch], g.x0, g.x1))
        pending_space = False
    return [(cell, _Box(text="".join(chars_).strip(), x0=x0, y0=b.y0, x1=x1, y1=b.y1))
            for cell, chars_, x0, x1 in pieces]


_ASCII_WRAP_LEFT = re.compile(r"[A-Za-z0-9.\-/]$")
_ASCII_WRAP_RIGHT = re.compile(r"^[A-Za-z0-9]")


def _rows_text(items: list[_Box], h_med: float, width: float) -> str:
    """单元格内多行接回。字母数字跨行时看上一行有没有写满单元格：写满是单元格太窄把一个词截断
    （「规格：65 / UHB-ZK-M」「8,000.000 / 0」），不加空格；没写满是在原有空格处换行（「2-25-32 / 7.5kW」），加空格。"""
    lines = [_row_line(row) for row in _group_rows(items, h_med)]
    text = ""
    prev: _Line | None = None
    for ln in lines:
        if prev is not None and _ASCII_WRAP_LEFT.search(text) and _ASCII_WRAP_RIGHT.match(ln.text):
            full = (prev.x1 - prev.x0 >= width - 1.2 * h_med
                    or text.endswith(("-", "/"))
                    or (text[-1].isdigit() and re.match(r"[\d,，.]+(?:\s|$)", ln.text) is not None))
            text = text + ("" if full else " ") + ln.text
        else:
            text = join_wrapped(text, ln.text, in_cell=True)
        prev = ln
    return text


def _cell_text(items: list[_Box], h_med: float, width: float) -> str:
    """单元格文字。左边是标签、右边是多行取值（表单「需方名称 | 示例组织…」）时分两栏各自接，
    否则标签会被夹进取值中间（「…示例设备有限公需方名称 司，示例市…」）。"""
    ordered = sorted(items, key=lambda b: b.x0)
    best_gap, split_at = 0.0, None
    reach = ordered[0].x1
    for i in range(1, len(ordered)):
        # 左栏所有框都结束在右栏所有框开始之前才算两栏（表单的标签栏与取值框只隔 8–14 像素）；
        # 同一栏的多行文字首行一直写到右边，不会被误分
        gap = ordered[i].x0 - reach
        if gap > 0.15 * h_med and gap > best_gap:
            best_gap, split_at = gap, i
        reach = max(reach, ordered[i].x1)
    if split_at is None:
        text = _rows_text(items, h_med, width)
    else:
        left, right = ordered[:split_at], ordered[split_at:]
        right_width = width - (min(b.x0 for b in right) - min(b.x0 for b in left))
        text = f"{_rows_text(left, h_med, width)} {_rows_text(right, h_med, right_width)}"
    # 字贴着竖线时 OCR 会把表格线认成「|」；单元格之间用「 | 」分隔，单元格里不能留竖线
    return re.sub(r"\s*[|｜]\s*", " ", text).strip()


def _table_rows(table: _Table, h_med: float) -> list[str]:
    rows: list[str] = []
    for r in range(table.n_rows):
        own = [c for c in table.cells if c.row == r]
        if not own:
            continue
        # 上面合并下来的格在本行留空位，列位置不能错：表头「序号」跨两行，旁边「单价」下面另有一格「(含税，元)」
        above = [c for c in table.cells if c.row < r and c.y1 > own[0].y0 + 1]
        cells = sorted([*own, *above], key=lambda c: c.col)
        texts = [_cell_text(c.items, h_med, c.x1 - c.x0) if c.items and c.row == r else "" for c in cells]
        if any(t.strip() for t in texts):
            rows.append(" | ".join(t.strip() for t in texts))
    return rows


def _paragraphs(lines: list[_Line], h_med: float) -> list[str]:
    """按几何接段落：上一行写满整行、且本行不缩进不是编号、两行间没有大的竖直空隙，才接成一段。"""
    if not lines:
        return []
    long_lines = [ln for ln in lines if len(ln.text) >= 8]
    if len(long_lines) < 3:
        return [ln.text for ln in lines]
    left = float(np.percentile([ln.x0 for ln in long_lines], 15))
    right = float(np.percentile([ln.x1 for ln in long_lines], 85))
    char = h_med
    out: list[str] = []
    prev: _Line | None = None
    for ln in lines:
        # 续行顶格；或上一行是编号/勾选项、续行与它的起点对齐（悬挂缩进）
        continues = prev is not None and (
            ln.x0 < left + 1.2 * char
            or (abs(ln.x0 - prev.x0) <= 0.6 * char and _PARA_START_RE.match(prev.text) is not None))
        if (prev is not None and out and continues
                and prev.x1 >= right - 2.0 * char
                and prev.x0 <= left + 2.5 * char
                and ln.y0 - prev.y1 < 1.2 * char
                and prev.max_gap < 2.0 * char and ln.max_gap < 2.0 * char
                and not out[-1].rstrip().endswith(("：", ":"))      # 「…签署：」后面是逐条列出的各方
                and not _PARA_START_RE.match(ln.text)):
            out[-1] = join_wrapped(out[-1], ln.text)
        else:
            out.append(ln.text)
        prev = ln
    return out


def layout_page(img: np.ndarray, out, *, line_img: np.ndarray | None = None, removed=None) -> list[str]:
    """一页 OCR 结果 → 按阅读顺序的段落与表格行（每个元素是一段或一个表格行）。

    ``img``：送去识别的图（RGB，已去红章）；``out``：RapidOCR 结果；``line_img``：找表格线与勾选框用的原图
    （红章盖住的表格线在原图里是连续的，去红后会断）；``removed``：去红时被去掉的像素掩码。
    没有坐标时返回空列表，调用方回退旧的逐行输出。
    """
    boxes = boxes_from_output(out)
    if not boxes:
        return []
    h_med = _median_height(boxes)
    ink = (img.min(axis=2) if img.ndim == 3 else img) < 150
    body = [b for b in boxes if not _is_stray(b, h_med, removed, ink)]
    bw = _binarize(line_img if line_img is not None else img)
    for b in body:
        _fix_checkboxes(b, bw)
    # 扫描件常见放偏、进纸器剪切或手机拍件梯形畸变：先按表格四边透视纠偏（或刚性转正），再找格线并把字归入单元格
    bw, removed, body = _rectify(bw, removed, body, h_med)
    tables = _detect_tables(bw, h_med, removed)
    flow: list[_Box] = []
    for b in body:
        table = next((t for t in tables if t.x0 - 2 <= b.cx <= t.x1 + 2 and t.y0 - 2 <= b.cy <= t.y1 + 2), None)
        if table is None:
            flow.append(b)
            continue
        cell = _cell_of(table.cells, b.cx, b.cy)
        spans = cell is not None and (b.x0 < cell.x0 - 0.5 * h_med or b.x1 > cell.x1 + 0.5 * h_med)
        if spans:
            pieces = _split_by_cells(b, table.cells)
            if pieces:
                for c, piece in pieces:
                    c.items.append(piece)
                continue
        if cell is None:
            flow.append(b)
        else:
            cell.items.append(b)
    long_boxes = [b for b in body if len(b.text) >= 8]
    if len(long_boxes) >= 5:
        # 页边空白里的字（骑缝章、装订记号「↓」「C」「发」）不属于正文任何一行
        right_edge = float(np.percentile([b.x1 for b in long_boxes], 85))
        left_edge = float(np.percentile([b.x0 for b in long_boxes], 15))
        flow = [b for b in flow if not (b.x0 > right_edge + 0.5 * h_med or b.x1 < left_edge - 0.5 * h_med)]
    blocks: list[tuple[float, list[str]]] = []
    lines = [_row_line(row) for row in _group_rows(flow, h_med)]
    # 段落只在两张表之间的连续文字里接，不跨表格
    bounds = sorted(t.y0 for t in tables)
    segment: list[_Line] = []
    seg_index = 0

    def flush() -> None:
        if segment:
            blocks.append((segment[0].y0, _paragraphs(list(segment), h_med)))
            segment.clear()

    for ln in lines:
        while seg_index < len(bounds) and (ln.y0 + ln.y1) / 2 > bounds[seg_index]:
            flush()
            seg_index += 1
        segment.append(ln)
    flush()
    for t in tables:
        rows = _table_rows(t, h_med)
        if rows:
            blocks.append((t.y0, rows))
    out_lines: list[str] = []
    for _, texts in sorted(blocks, key=lambda b: b[0]):
        out_lines.extend(t for t in texts if t.strip())
    return out_lines
