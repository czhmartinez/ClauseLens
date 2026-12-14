"""跨条款对账提示（R-10a/e）：数量前后不一致、生效要件不一致、引用附件未随附。

纯代码（正则 + 计数），不调用大模型（红线1）；输出只是“提示”，不进内规门槛、不改判定；
抽取不到就不报，不猜。每条提示带原文证据区间，供前端点击定位。

接口固定：``find_cross_clause_hints(full_text) -> list[dict]``，每项
``{"kind": "quantity"|"effective"|"attachment", "title": str, "detail": str,
"evidences": [{"text": str, "start": int, "end": int}]}``，start/end 为 full_text 内字符偏移。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_to_int(s: str) -> int | None:
    """中文数字/阿拉伯数字 → 整数（支持到 999）；解析不了返回 None。"""
    s = s.strip()
    if s.isdigit():
        return int(s)
    if not s or any(ch not in _CN_DIGIT and ch not in "十百" for ch in s):
        return None
    total, cur = 0, 0
    for ch in s:
        if ch in _CN_DIGIT:
            cur = _CN_DIGIT[ch]
        elif ch == "十":
            total += (cur or 1) * 10
            cur = 0
        else:  # 百
            total += (cur or 1) * 100
            cur = 0
    return total + cur


def _ev(text: str, start: int, end: int) -> dict:
    return {"text": text[start:end].strip(), "start": start, "end": end}


# ---------------------------------------------------------------- 数量

_NUM = r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十]+)"
_UNIT = r"(?:人天|课时|场|次|期|人|套|台|份|个|轮|批)"
# 前一字符不能是数字/小数点/“第”/字母（排除 300,000、1.5、第3次、V3），也不能是“数字,”（千分位）
_QTY_RE = re.compile(
    rf"(?<![0-9.第A-Za-z])(?<![0-9],)({_NUM})(?:\s*(?:-|－|—|~|～|至|到)\s*({_NUM}))?\s*({_UNIT})")
_STOP_POST = set("，。；：:、,;\n（()）0123456789")
_MARKERS = r"(?:共计|合计|总计|共有|共|不少于|至少|不超过|约)"
_PRE_COLON = re.compile(rf"([^，。；：:\n]{{2,18}})[：:]\s*{_MARKERS}?\s*$")
_PRE_MARKER = re.compile(rf"([^，。；：:\n]{{2,14}}?){_MARKERS}\s*$")
_FILLERS = ("定制", "专题", "实战", "原则上", "服务", "项目", "费用", "具体", "相关", "的", "等", "约", "含", "包括", "包含")
_MODALITY = ("线上", "线下")
# 份数/账期/日期类计量：不是业务交付数量，排除
_COPY_CONTEXT = re.compile(r"一式|各执|各持|各一|正本|副本|原件|份数")
_TIME_OBJECTS = ("工作日", "自然日", "日历日", "交易日", "月", "年", "周", "小时", "百分点")


@dataclass
class _Qty:
    lo: float
    hi: float
    raw: str
    start: int
    end: int
    modality: str | None
    tokens: frozenset[str]
    label: str = ""
    _post_empty: bool = field(default=False, repr=False)


def _num_value(tok: str) -> float | None:
    try:
        return float(tok)
    except ValueError:
        v = _cn_to_int(tok)
        return None if v is None else float(v)


def _object_tokens(obj: str) -> tuple[str | None, frozenset[str]]:
    obj = re.sub(r"^\d+[、.．]\s*", "", obj.strip())
    modality = next((m for m in _MODALITY if m in obj), None)
    for w in _MODALITY + _FILLERS:
        obj = obj.replace(w, "")
    toks = {t for t in re.split(r"[/、及和与或,，\s]+", obj) if len(t) >= 2}
    return modality, frozenset(toks)


def _extract_quantities(text: str) -> list[_Qty]:
    ms = list(_QTY_RE.finditer(text))
    out: list[_Qty] = []
    for idx, m in enumerate(ms):
        lo_s, hi_s, unit = m.group(1), m.group(2), m.group(3)
        lo = _num_value(lo_s)
        hi = _num_value(hi_s) if hi_s else lo
        if lo is None or hi is None or hi < lo:
            continue
        # 对象：优先取数量词后紧随的名词短语
        post_start = m.end()
        j = post_start
        while j < len(text) and j - post_start < 18 and text[j] not in _STOP_POST:
            j += 1
        post = text[post_start:j].rstrip("及和与或")
        if "服务" in post:   # 对象短语到“……服务”为止，后面多是并列的另一服务项
            post = post[:post.index("服务") + 2]
        win = text[max(0, m.start() - 20):m.end() + 20]
        if unit == "份" and (_COPY_CONTEXT.search(win) or post.startswith(("合同", "协议", "正本", "副本"))):
            continue
        if post.startswith(_TIME_OBJECTS):
            continue
        obj_start, obj_end, obj = post_start, post_start + len(post), post
        if len(post) < 2:
            # 数量在句末/对象前置（“线下培训/工作坊：共计3次”“线下培训共计3次”）：只认带冒号或“共计”标记的前置对象，
            # 其余前置文本多半是动词短语，宁可不抽。
            line_start = max(text.rfind("\n", 0, m.start()), text.rfind("。", 0, m.start()),
                             text.rfind("；", 0, m.start())) + 1
            pre = text[line_start:m.start()]
            pm = _PRE_COLON.search(pre) or _PRE_MARKER.search(pre)
            if not pm:
                out.append(_Qty(lo, hi, m.group(0), m.start(), m.end(), None, frozenset(), _post_empty=True))
                continue
            obj = pm.group(1)
            obj_start = line_start + pm.start(1)
            obj_end = m.end()
        modality, toks = _object_tokens(obj)
        if not toks:
            continue
        label = "/".join(sorted(toks))
        out.append(_Qty(lo, hi, text[min(obj_start, m.start()):max(obj_end, m.end())], min(obj_start, m.start()),
                        max(obj_end, m.end()), modality, toks, label))
    # “1-2次3次线下培训”这类紧邻数量词：前者借用后者的对象
    for i in range(len(out) - 1):
        a, b = out[i], out[i + 1]
        if a._post_empty and not a.tokens and a.end == b.start and b.tokens:
            a.modality, a.tokens, a.label = b.modality, b.tokens, b.label
            a._post_empty = False
            a.raw = text[a.start:b.end]
            a.end = b.end
    return [q for q in out if q.tokens]


def _fmt_range(q: _Qty) -> str:
    f = lambda v: str(int(v)) if v == int(v) else str(v)  # noqa: E731
    return f(q.lo) if q.lo == q.hi else f"{f(q.lo)}-{f(q.hi)}"


def _quantity_hints(text: str) -> list[dict]:
    qs = _extract_quantities(text)
    hints: list[dict] = []
    seen: set[tuple] = set()
    done: list[tuple[frozenset, list[tuple[int, int]]]] = []   # (数值集合, 证据区间)：同一处文字不重复报
    for i, a in enumerate(qs):
        for b in qs[i + 1:]:
            if a.modality != b.modality:
                continue
            shared = a.tokens & b.tokens
            if not shared:
                continue
            if not (a.hi < b.lo or b.hi < a.lo):   # 区间有交集不判冲突（如 4-6 与 5）
                continue
            key = (frozenset(shared), _fmt_range(a), _fmt_range(b))
            if key in seen or (key[0], key[2], key[1]) in seen:
                continue
            seen.add(key)
            vals = frozenset((_fmt_range(a), _fmt_range(b)))
            spans = [(a.start, a.end), (b.start, b.end)]
            if any(v == vals and any(s1 < e2 and s2 < e1 for s1, e1 in spans for s2, e2 in sp) for v, sp in done):
                continue
            done.append((vals, spans))
            obj = "/".join(sorted(shared))
            hints.append({
                "kind": "quantity",
                "title": f"「{obj}」数量前后不一致：{_fmt_range(a)} 与 {_fmt_range(b)}",
                "detail": (f"同一服务/交付项在不同位置的数量不一致（{_fmt_range(a)}{'' if not a.modality else '，' + a.modality}"
                           f" vs {_fmt_range(b)}）。请核对以哪一处为准，并统一表述，避免履约和计费争议。"),
                "evidences": [_ev(text, a.start, a.end), _ev(text, b.start, b.end)],
            })
            if len(hints) >= 5:
                return hints
    return hints


# ---------------------------------------------------------------- 生效要件

_EFFECT_RE = re.compile(r"(?:之日起|之日|之时|起|后|时|即)生效")
_FEATURES = (
    ("签字", re.compile(r"签字|签署|签名|签订")),
    ("盖章", re.compile(r"盖章|公章|印章|签章|合同专用章")),
    ("法定代表人/授权代表", re.compile(r"法定代表人|授权代表|负责人")),
)


def _effective_hints(text: str) -> list[dict]:
    found: dict[frozenset, tuple[int, int]] = {}
    prev_end = 0
    for m in _EFFECT_RE.finditer(text):
        # 条件窗口：向前到句界/上一个“生效”，最多 45 字
        floor = max(prev_end, m.start() - 45)
        for sep in ("。", "；", "\n"):
            p = text.rfind(sep, floor, m.start())
            if p >= 0:
                floor = p + 1
        prev_end = m.end()
        window = text[floor:m.end()]
        feats = frozenset(name for name, rx in _FEATURES if rx.search(window[:len(window) - len(m.group(0))]))
        if not feats & {"签字", "盖章"}:
            continue   # 不含签字/盖章要件的“生效”（如“自本合同生效之日起计算”）不是生效条件的定义
        # 证据起点：窗口里最后一个逗号之前若没有任何签字/盖章要件，从逗号后开始（去掉“一式两份，各持一份，”之类前缀）
        cut = max(window.rfind("，", 0, len(window)), window.rfind(",", 0, len(window)))
        if cut >= 0 and not any(rx.search(window[:cut]) for _, rx in _FEATURES):
            floor += cut + 1
        found.setdefault(feats, (floor, m.end()))
    if len(found) < 2:
        return []
    evidences = []
    for feats, (s, e) in found.items():
        s2 = s
        while s2 < e and text[s2] in " \t\r、.．0123456789":   # 去掉“2、”之类序号
            s2 += 1
        evidences.append(_ev(text, s2, e))
    req = "；".join("、".join(sorted(f)) for f in found)
    return [{
        "kind": "effective",
        "title": f"生效要件表述不一致（{len(found)} 种）",
        "detail": (f"合同对生效条件出现了不同的要求（{req}）。生效时点直接决定合同效力与履约起算，"
                   "请统一为一种明确的生效要件。"),
        "evidences": evidences,
    }]


# ---------------------------------------------------------------- 附件引用

_ATTACH_NUM_RE = re.compile(r"(附件|附表|附录)\s*([一二三四五六七八九十百〇零0-9]+)")
_DOC_GROUPS = (
    ("工作说明书/SOW", re.compile(r"工作说明书|项目说明书|项目方案|(?<![A-Za-z])SOW(?![A-Za-z])", re.I)),
    ("报价单", re.compile(r"报价单")),
    ("技术协议", re.compile(r"技术协议")),
)
_HEADING_BAD = re.compile(r"[，。；见按依据照以详如于由为]")
_PRIORITY_RE = re.compile(r"为准|优先")


def _lines(text: str):
    pos = 0
    for ln in text.split("\n"):
        yield pos, ln
        pos += len(ln) + 1


def _is_heading(line: str) -> bool:
    s = line.strip()
    return bool(s) and len(s) <= 40 and not _HEADING_BAD.search(s)


def _sentences(text: str):
    pos = 0
    for part in re.split(r"(?<=[。；\n])", text):
        if part.strip():
            yield pos, part
        pos += len(part)


def _attachment_hints(text: str) -> list[dict]:
    hints: list[dict] = []
    sentences = list(_sentences(text))
    lines = list(_lines(text))

    def priority_for(pattern_hit) -> tuple[int, int] | None:
        for s_pos, sent in sentences:
            if pattern_hit(sent) and _PRIORITY_RE.search(sent):
                return s_pos, s_pos + len(sent.rstrip("\n"))
        return None

    # 1) 具名文档（工作说明书/SOW/报价单/技术协议）
    for label, rx in _DOC_GROUPS:
        refs = [m for m in rx.finditer(text)]
        if not refs:
            continue
        if any(_is_heading(ln) and rx.search(ln) for _, ln in lines):
            continue   # 全文存在该文档的标题行/表头行 → 视为已随附
        first = refs[0]
        s_pos, sent = next(((p, s) for p, s in sentences if p <= first.start() < p + len(s)),
                           (first.start(), first.group(0)))
        evid = [_ev(text, s_pos, s_pos + len(sent.rstrip("\n")))]
        prio = priority_for(lambda s, rx=rx: bool(rx.search(s)))
        if prio:
            if prio[0] != s_pos:
                evid.append(_ev(text, prio[0], prio[1]))
            hints.append({
                "kind": "attachment",
                "title": f"未随附的「{label}」被约定优先于主合同",
                "detail": (f"合同约定与「{label}」不一致时以其为准/优先适用，但全文未见该文档的正文或标题行。"
                           "优先于主合同的文件不在合同内，等于把权利义务交给一份未锁定的单方文件，"
                           "请要求随合同一并附具并签章确认，或删除优先条款。"),
                "evidences": evid,
            })
        else:
            hints.append({
                "kind": "attachment",
                "title": f"引用了「{label}」，但全文未见对应附件",
                "detail": f"合同多处提到「{label}」，全文未见其正文或标题行。请确认是否随合同一并提交；未附具则相关约定无法对照执行。",
                "evidences": evid,
            })

    # 2) 编号附件（附件一/附表2…）：按编号归一后核对是否存在标题行
    by_no: dict[tuple[str, int], list[re.Match]] = {}
    for m in _ATTACH_NUM_RE.finditer(text):
        n = _cn_to_int(m.group(2))
        if n is not None:
            by_no.setdefault((m.group(1), n), []).append(m)
    for (kind, n), refs in by_no.items():
        heading = False
        for pos, ln in lines:
            m = _ATTACH_NUM_RE.match(ln.strip())
            if m and (m.group(1), _cn_to_int(m.group(2))) == (kind, n) and _is_heading(ln):
                heading = True
                break
        if heading:
            continue
        first = refs[0]
        s_pos, sent = next(((p, s) for p, s in sentences if p <= first.start() < p + len(s)),
                           (first.start(), first.group(0)))
        label = f"{kind}{first.group(2)}"
        evid = [_ev(text, s_pos, s_pos + len(sent.rstrip("\n")))]
        prio = priority_for(lambda s, k=kind, n=n: any(
            (mm.group(1), _cn_to_int(mm.group(2))) == (k, n) for mm in _ATTACH_NUM_RE.finditer(s)))
        if prio:
            if prio[0] != s_pos:
                evid.append(_ev(text, prio[0], prio[1]))
            hints.append({
                "kind": "attachment",
                "title": f"未随附的「{label}」被约定优先于主合同",
                "detail": f"合同约定以「{label}」为准/优先适用，但全文未见该附件。请要求附具并签章，或删除优先条款。",
                "evidences": evid,
            })
        else:
            hints.append({
                "kind": "attachment",
                "title": f"引用了「{label}」，但全文未见对应附件",
                "detail": f"正文引用了「{label}」，全文未见该附件的标题或内容。请确认是否随合同一并提交。",
                "evidences": evid,
            })
    return hints


def find_cross_clause_hints(full_text: str) -> list[dict]:
    """跨条款对账提示。无可抽取内容返回 []；顺序：数量 → 生效 → 附件。"""
    text = full_text or ""
    if not text.strip():
        return []
    return _quantity_hints(text) + _effective_hints(text) + _attachment_hints(text)
