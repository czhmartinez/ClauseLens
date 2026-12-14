"""制式合同偏离检测：合同 vs 指定模板的确定性 diff，划定内规免审范围。

设计要点（2026-08-12 拍板）：
- **免审范围由 diff 决定、不由声明决定**——标错模板 = 全文皆偏离 = 全文照审，天然防"标制式逃审"。
- **填空洞识别**：制式合同使用时必然填空（【 】/____/××× 处填价格/主体/日期），填空不算实质偏离
  （但填进去的值仍由确定性执行器勾稽——红线1，模板管不到每单的数）。
- **删除模板条款必告警**（对方删我方条款是最危险信号），且触发全量审查。
- 纯代码确定性，不调 LLM（红线1）、纯本地不出境（红线2）。

与 compare_service 的关系：复用其 ``_clauses``（条款切分）/ ``_sim``（bigram 相似度）积木，
但**对齐策略不同**——compare 是版本比对的无序贪心（match_threshold=0.5），模板 diff 的双方同源于
模板、条款顺序保持，且填空会使短条款相似度骤降（如「甲方：【 】」填后 sim≈0.12 被误判删除+新增），
故这里用**顺序对齐 + 窗口前看**（order-aware），这是"零偏离免审"在真实模板上成立的关键。

v1 保守：零实质偏离才免 LLM/hybrid 内规；有任何实质偏离 → 全量审查 + 偏离高亮
（仅偏离条款收窄留 v2——"缺失类规则"在收窄文本上会误报，需例外机制）。
"""
from __future__ import annotations

from app.request_tracing import traced

import difflib
import re
import unicodedata
from dataclasses import dataclass, field

from app.services.compare_service import _clauses, _sim

# 占位符正则表（采购模板到位后可按真实写法扩充；识别失败的方向是"多审"=安全向，宁窄勿宽）：
# 【…】（含【待补充：…】）、连续下划线（半/全角）、××、〈…〉、空白括号、XX（大写占位，如 XX公司）、多空格填空哨兵
_BLANK_SENTINEL = "\uE001"
_PLACEHOLDER_RE = re.compile(
    r"(?:【[^】]{0,60}】|[_＿]{2,}|[×✕✖]{2,}|〈[^〉]{0,60}〉|[（(][\s　]{0,6}[）)]|[XＸ]{2,}|\uE001)[%‰]?"
)
_CIRCLE_MARKER_RE = re.compile(r"[\u2460-\u2469]")
_AUTO_NUM_PREFIX_RE = re.compile(
    r"^(?:[一二三四五六七八九十]+|[0-9]+|[（(][一二三四五六七八九十0-9]+[）)])[、.．\s]+"
)
_SINGLE_SPACE_UNIT_BLANK_RE = re.compile(
    r"(?<=[于在执第共按满行后式年月市])[ \t　]+(?=(?:[年月日市区县省份天个份%‰]|年的))"
)
_TRAILING_LABEL_COLON_RE = re.compile(
    r"^[\u4e00-\u9fffA-Za-z0-9（）()\s]{1,20}[:：]\s*$"
)
_CHECKBOX_OLD = frozenset("□☐")
_CHECKBOX_NEW = frozenset("□☐☑☒■✓✔√")

# 条款级标点：填入值里出现这些 → 疑似"填空时附加了额外内容"（如 「公司名，地址：…」），保守判实质；千分位数字逗号（13,300）除外。
_CLAUSE_PUNCT = frozenset("，。；：、;:")
_NON_THOUSANDS_COMMA_RE = re.compile(r"(?<!\d),|,(?!\d{3}(?!\d))")


def _has_clause_punct(span: str) -> bool:
    return any(p in span for p in _CLAUSE_PUNCT) or bool(_NON_THOUSANDS_COMMA_RE.search(span))


# 字距拉开的标题（「采 购 合 同」）：字间单空格是排版，不是填空位
_SPACED_TITLE_RE = re.compile(r"^(?:[一-鿿] ){2,}[一-鿿]\S{0,4}$", re.M)
# 范本标题前补标的名称（「采购合同」→「泵采购合同」）
_TITLE_SUFFIXES = ("合同", "协议", "协议书", "订单")
# 份数条款后接的结束语：范本里单独成行，合同常并进上一行
_END_MARK_RE = re.compile(r"^[（(]?以下(?:无正文|空白)[）)]?[。]?$")
# 货物明细：范本空行只有行号；合同数据行以行号开头、带两处以上带小数的数字（数量、单价、金额）
_BLANK_ITEM_ROW_RE = re.compile(r"^\d{1,3}(?:\s*\|\s*)*$")
_ITEM_ROW_RE = re.compile(r"^\d{1,3}(?:\s*\|\s*|\s+)(?!\d*[.、．])\S")
_DECIMAL_RE = re.compile(r"\d+\.\d{1,4}")
# 签署栏「标签：值」（合同常把两行并成一行：「电话：… 开户行：…」）
_FORM_LABEL_RE = re.compile(r"([一-鿿]{1,10})[:：]")


def _join_spaced_title(text: str) -> str:
    return _SPACED_TITLE_RE.sub(lambda m: m.group(0).replace(" ", ""), text)


def _is_blank_item_row(clause: str) -> bool:
    return bool(_BLANK_ITEM_ROW_RE.match(_PLACEHOLDER_RE.sub("", clause).strip()))


def _is_item_row(clause: str) -> bool:
    return bool(_ITEM_ROW_RE.match(clause)) and len(_DECIMAL_RE.findall(clause)) >= 2


def _form_labels(clause: str) -> list[str]:
    return [m.group(1) for m in _FORM_LABEL_RE.finditer(clause)]


def _is_filled_form_row(clause: str, blank_labels: set[str]) -> bool:
    """签署栏几行并成一行填写：开头就是标签，两个以上标签且都是范本空表格行里的标签，
    填的值里没有条款级标点（「卖方：某公司，附加免责」这种夹带约定的不算填写）。"""
    labels = _form_labels(clause)
    first = _FORM_LABEL_RE.search(clause)
    if len(labels) < 2 or first is None or clause[:first.start()].strip() or not set(labels) <= blank_labels:
        return False
    values = _FORM_LABEL_RE.split(clause)[2::2]
    return not any(p in v for v in values for p in "，。；;")

# 列表展示上限（计数不受限）；超出时计数仍在、列表截断，前端按计数提示（不静默截断）。
_LIST_CAP = 50

# 一致率护栏：(未变+填空)/合同条款数 低于此值 → 声明模板与内容明显不符，提示并全量审查。
_LOW_CONSISTENCY = 0.5

# 顺序对齐阈值：≥ 此相似度直接在窗口内配对；低于 _PAIR_FLOOR 才拆成 删除+新增。
# 介于两者之间时按"顺序保持"假设配对（短条款填空后相似度骤降，靠位置保对齐）。
_MATCH_THRESHOLD = 0.25
_PAIR_FLOOR = 0.10
_WINDOW = 24         # 前看窗口：容忍表格行数与 OCR 合行导致的跨度错位
_SAME_THRESHOLD = 0.92


@dataclass
class DeviationReport:
    n_same: int = 0                 # 未变条款（模板预置内容，免审）
    n_fill: int = 0                 # 填空条款（仅占位符被填值，免审；值由确定性执行器勾稽）
    n_modified: int = 0             # 实质修改条款（审）
    n_added: int = 0                # 新增条款（审）
    n_deleted: int = 0              # 删除模板条款（告警 + 触发全量审查）
    consistency_ratio: float = 0.0  # (same+fill)/合同条款数
    zero_substantive: bool = False  # 零实质偏离（仅填空/未变）→ 内规 LLM/hybrid 免跑
    low_consistency: bool = False   # 一致率护栏：声明模板与内容明显不符
    fill_items: list[dict] = field(default_factory=list)        # [{template, contract}]
    deviation_clauses: list[dict] = field(default_factory=list) # [{kind, template, contract}] modified/added
    deleted_clauses: list[str] = field(default_factory=list)    # 被删的模板条款原文

    @traced
    def to_dict(self) -> dict:
        return {
            "n_same": self.n_same, "n_fill": self.n_fill, "n_modified": self.n_modified,
            "n_added": self.n_added, "n_deleted": self.n_deleted,
            "consistency_ratio": round(self.consistency_ratio, 3),
            "zero_substantive": self.zero_substantive, "low_consistency": self.low_consistency,
            "fill_items": self.fill_items, "deviation_clauses": self.deviation_clauses,
            "deleted_clauses": self.deleted_clauses,
        }

    @traced
    def snapshot(self, template) -> dict:
        """ReviewRecord.template_snapshot 落库用（统计+模板标识+删除条款原文；删除是告警项，审批人翻历史记录时要看到删了什么）。"""
        return {
            "code": template.code, "name": template.name, "version": template.version,
            "n_same": self.n_same, "n_fill": self.n_fill, "n_modified": self.n_modified,
            "n_added": self.n_added, "n_deleted": self.n_deleted,
            "consistency_ratio": round(self.consistency_ratio, 3),
            "zero_substantive": self.zero_substantive, "low_consistency": self.low_consistency,
            "deleted_clauses": self.deleted_clauses,
        }


_CELL_SEP_RE = re.compile(r"[ \t　]*\|[ \t　]*")
_BLANK_CELL_LABEL_RE = re.compile(r"(?<=[:：])[ \t　]*(?=\||$)", re.M)


def _normalize(text: str) -> str:
    """去除①～⑩注释圈码 + NFKC 归一（全/半角标点、全角下划线统一）+ 折叠空白——防粘贴/OCR 形态差异误报实质偏离。

    表格单元格分隔符「|」折叠成空格：.doc/.docx 解析出的表格行带「|」，扫描件 OCR 文本没有。"""
    t = _CIRCLE_MARKER_RE.sub("", text or "")
    t = unicodedata.normalize("NFKC", t)
    t = _CELL_SEP_RE.sub(" ", t)
    return _join_spaced_title(re.sub(r"[ \t　]+", " ", t))


def _mark_blanks(text: str) -> str:
    t = re.sub(r"(?<=\S)[ \t　]{2,}(?=\S)|^[ \t　]{2,}(?=方)", _BLANK_SENTINEL, text, flags=re.M)
    t = _SINGLE_SPACE_UNIT_BLANK_RE.sub(_BLANK_SENTINEL, t)
    return t


def _normalize_template_with_blanks(text: str) -> str:
    """保留模板中多空格、特定单位前单空格（于 年 月 等）为填空哨兵，供填空识别使用。"""
    t = _CIRCLE_MARKER_RE.sub("", text or "")
    t = unicodedata.normalize("NFKC", t)
    # 签署栏「地址: | 地址:」每个空单元格都是填空位（只处理表格行，普通「2.质量要求:」标题不动）
    t = "\n".join(_BLANK_CELL_LABEL_RE.sub(_BLANK_SENTINEL, ln) if "|" in ln else ln for ln in t.split("\n"))
    t = _CELL_SEP_RE.sub(" ", t)
    t = _join_spaced_title(t)
    t = _mark_blanks(t)
    return re.sub(r"[ \t　]+", " ", t)


def _strip_missing_autonum(old_clause: str, new_clause: str) -> tuple[str, str]:
    """仅当一侧缺省 Word 自动编号、另一侧带章节编号前缀时剥离该前缀（两侧均有编号时保留原样）。"""
    has_old = bool(_AUTO_NUM_PREFIX_RE.match(old_clause))
    has_new = bool(_AUTO_NUM_PREFIX_RE.match(new_clause))
    if has_old == has_new:
        return old_clause, new_clause
    if not has_old:
        return old_clause, _AUTO_NUM_PREFIX_RE.sub("", new_clause, count=1)
    return _AUTO_NUM_PREFIX_RE.sub("", old_clause, count=1), new_clause


def _sim_clause(old_clause: str, new_clause: str) -> float:
    a, b = _strip_missing_autonum(old_clause, new_clause)
    return _sim(a, b)


def _is_placeholder_span(span: str) -> bool:
    """模板侧被替换的片段是否**整体由占位符构成**（占位符之间只允许空白）。

    保守向：片段里含任何非占位符文字 → False（判实质修改，多审不错放）。
    """
    return not _PLACEHOLDER_RE.sub("", span).strip()


def _is_checkbox_toggle(old_span: str, new_span: str) -> bool:
    o = old_span.strip()
    n = new_span.strip()
    return bool(o and n and set(o) <= _CHECKBOX_OLD and set(n) <= _CHECKBOX_NEW)


def _is_fill_only(old_clause: str, new_clause: str) -> bool:
    """modified 条款对是否仅为"填空"或勾选框打勾。

    - replace hunk：模板侧须为占位符/占位符内部区段或勾选框（□→☑），且填入值不含条款级标点；
    - insert hunk：仅允许插入在占位符括号内部（如 【】→【万分之五】）且不含条款级标点；
    - delete hunk：除空白外，仅允许随百分比填空删除占位符自带的 %/‰；其余删除判实质。
    """
    old_cmp = _mark_blanks(old_clause)
    # 以冒号收尾的标签（「签订地点：」「合同编号：」）后面就是填写位
    if re.search(r"[:：]\s*$", old_cmp):
        old_cmp = old_cmp.rstrip() + _BLANK_SENTINEL
    old_compact, new_compact = _compact(_PLACEHOLDER_RE.sub("", old_cmp)), _compact(new_clause)
    if (len(old_compact) <= 12 and old_compact.endswith(_TITLE_SUFFIXES) and new_compact.endswith(old_compact)
            and len(new_compact) - len(old_compact) <= 20 and not _has_clause_punct(new_compact[:-len(old_compact)])):
        return True   # 标题前补标的名称
    # 范本里单独成行的「（以下无正文）」被合同并到份数条款末尾
    tail = re.search(r"[（(]?以下(?:无正文|空白)[）)]?[。]?\s*$", new_clause)
    if tail and not re.search(r"以下(?:无正文|空白)", old_cmp):
        new_clause = new_clause[:tail.start()].rstrip()
    # .doc 里的勾选框符号解析成了半角「(」且没有配对的右括号
    lost_box = old_cmp.startswith("(") and old_cmp.count("(") > old_cmp.count(")")
    spans = [(m.start(), m.end()) for m in _PLACEHOLDER_RE.finditer(old_cmp)]
    sm = difflib.SequenceMatcher(None, old_cmp, new_clause, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            added = new_clause[j1:j2]
            if not added.strip():
                continue
            if any(s < i1 < e for s, e in spans) and not _has_clause_punct(added):
                continue
            if lost_box and i1 == 0 and set(added.strip()) <= _CHECKBOX_NEW:
                continue
            return False
        if tag == "delete":
            removed = old_cmp[i1:i2]
            if not removed.strip():
                continue
            if removed in ("%", "‰") and any(s <= i1 and i2 <= e for s, e in spans):
                continue
            if _is_placeholder_span(removed):
                continue   # 填写位没填，空着
            if lost_box and i1 == 0 and removed == "(":
                continue
            return False
        old_span = old_cmp[i1:i2]
        new_span = new_clause[j1:j2]
        if lost_box and i1 == 0 and old_span == "(" and set(new_span.strip()) <= _CHECKBOX_NEW:
            continue
        if _has_clause_punct(new_span):
            return False
        if _is_checkbox_toggle(old_span, new_span):
            continue
        if _is_placeholder_span(old_span) or any(s <= i1 and i2 <= e for s, e in spans):
            continue
        return False
    return True


def _align(old: list[str], new: list[str]) -> list[tuple[int | None, int | None]]:
    """顺序对齐：模板衍生的合同保持条款顺序，窗口前看消解插入/删除段。

    返回 (old_idx|None, new_idx|None) 对；None 侧分别表示 deleted / added。
    """
    pairs: list[tuple[int | None, int | None]] = []
    i = j = 0
    n, m = len(old), len(new)
    while i < n and j < m:
        direct_sim = _sim_clause(old[i], new[j])
        if direct_sim >= _MATCH_THRESHOLD:
            pairs.append((i, j)); i += 1; j += 1
            continue
        # 窗口内分别找 old[i] 的最佳新位置、new[j] 的最佳旧位置（消解插入/删除段）
        best_oj, best_os = None, 0.0
        for jj in range(j, min(m, j + _WINDOW)):
            s = _sim_clause(old[i], new[jj])
            if s > best_os:
                best_os, best_oj = s, jj
        best_ni, best_ns = None, 0.0
        for ii in range(i, min(n, i + _WINDOW)):
            s = _sim_clause(old[ii], new[j])
            if s > best_ns:
                best_ns, best_ni = s, ii
        if best_oj is not None and best_os >= _MATCH_THRESHOLD and best_os >= best_ns:
            pairs.extend((None, jj) for jj in range(j, best_oj))   # 中间的新条款 = added
            pairs.append((i, best_oj)); i, j = i + 1, best_oj + 1
        elif best_ni is not None and best_ns >= _MATCH_THRESHOLD:
            pairs.extend((ii, None) for ii in range(i, best_ni))   # 中间的旧条款 = deleted
            pairs.append((best_ni, j)); i, j = best_ni + 1, j + 1
        elif direct_sim >= _PAIR_FLOOR:
            pairs.append((i, j)); i += 1; j += 1                   # 顺序保持假设下的位置配对
        else:
            pairs.append((i, None)); pairs.append((None, j)); i += 1; j += 1
    pairs.extend((ii, None) for ii in range(i, n))
    pairs.extend((None, jj) for jj in range(j, m))
    return pairs


def _rescue_unpaired(pairs, old: list[str], new: list[str], old_marked: list[str]):
    """顺序对齐后复核未配对条款：
    - 与某条新增条款几乎相同（≥ _SAME_THRESHOLD）= 条款整体挪了位置，按未变配回；
    - 空表格行（「地址: 地址:」）与某条新增条款恰好是它填值后的样子 = 填空，按填空配回。"""
    lone_new = [nj for oi, nj in pairs if oi is None]
    taken: set[int] = set()
    moved: dict[int, int] = {}
    for oi, nj in pairs:
        if nj is not None or oi is None:
            continue
        free = [jj for jj in lone_new if jj not in taken]
        best = max(free, key=lambda jj: _sim_clause(old[oi], new[jj]), default=None)
        if best is not None and _sim_clause(old[oi], new[best]) >= _SAME_THRESHOLD:
            moved[oi] = best
            taken.add(best)
        elif _is_blank_form_row(old_marked[oi]):
            filled = [jj for jj in free if _is_fill_only(*_strip_missing_autonum(old_marked[oi], new[jj]))]
            if filled:
                best = max(filled, key=lambda jj: _sim_clause(old[oi], new[jj]))
                moved[oi] = best
                taken.add(best)
    out = []
    for oi, nj in pairs:
        if oi is not None and nj is None and oi in moved:
            out.append((oi, moved[oi]))
        elif oi is None and nj in taken:
            continue
        else:
            out.append((oi, nj))
    return out


_COMPACT_DROP_RE = re.compile(r"[\s\uE001]+")


def _compact(text: str) -> str:
    return _COMPACT_DROP_RE.sub("", text)


def _content_present(template_clause: str, contract_compact: str) -> bool:
    """模板条款去掉填空位后的每一段文字，是否按原顺序都出现在合同全文里。

    扫描件 OCR 会把表头、空表格行、签署栏标签行与相邻内容并成一行，条款级对齐找不到它，
    但文字其实都在——不算删除。只要有一段文字在合同里找不到，仍判删除（安全向）。"""
    segments = _segments(template_clause)
    if not segments:
        return True
    pos = 0
    for seg in segments:
        k = contract_compact.find(seg, pos)
        if k < 0:
            break
        pos = k + len(seg)
    else:
        return True
    # \u516C\u7AE0\u538B\u5B57\u65F6 OCR \u4F1A\u628A\u76F8\u90BB\u884C\u7684\u5B57\u7A7F\u63D2\u8FDB\u6765\uFF08\u300C\u5EF6\u957F1.\u8D28\u4FDD\u671F\u5185\u2026\u2026\u5FB7\u673A20%\uFF0C\u5EF6\u957F\u65F6\u95F4\u300D\uFF09\uFF0C
    # \u9010\u6BB5\u7CBE\u786E\u67E5\u627E\u5931\u8D25\uFF1B\u6309\u987A\u5E8F\u5339\u914D\u7684\u8FDE\u7EED\u7247\u6BB5\uFF08\u22654 \u5B57\uFF09\u8986\u76D6\u6761\u6B3E 90% \u4EE5\u4E0A\uFF0C\u4ECD\u89C6\u4E3A\u6587\u5B57\u90FD\u5728\u3002
    clause = "".join(segments)
    sm = difflib.SequenceMatcher(None, clause, contract_compact, autojunk=False)
    covered = sum(b.size for b in sm.get_matching_blocks() if b.size >= 4)
    return covered >= 0.9 * len(clause)


_LABEL_ONLY_RE = re.compile(r"[\u4E00-\u9FFFA-Za-z\uFF08\uFF09()]{1,10}[:\uFF1A]")


def _segments(template_clause: str) -> list[str]:
    return [seg for seg in re.split(r"[\s\uE001]+", _PLACEHOLDER_RE.sub(_BLANK_SENTINEL, template_clause)) if seg]


def _is_blank_form_row(template_clause: str) -> bool:
    """\u7B7E\u7F72\u680F\u300C\u90AE\u7BB1: \u90AE\u7BB1:\u300D\u8FD9\u7C7B\u53EA\u6709\u5B57\u6BB5\u6807\u7B7E\u3001\u6CA1\u6709\u7EA6\u5B9A\u5185\u5BB9\u7684\u7A7A\u8868\u683C\u884C\u3002"""
    segs = _segments(template_clause)
    return bool(segs) and all(_LABEL_ONLY_RE.fullmatch(s) for s in segs)


@traced
def resolve_contract_template(db, contract):
    """按 contract.template_id 取模板并 diff。返回 (template, report, note)。

    - 未标记制式 → (None, None, None)；
    - 模板不存在/已停用 → (None, None, 提示 note)，调用方按非标全量审查（不阻断，诚实标注）。
    """
    from app.models import ContractTemplate

    tid = getattr(contract, "template_id", None)
    if not tid:
        return None, None, None
    t = db.get(ContractTemplate, tid)
    if t is None:
        return None, None, "声明的制式模板不存在，按非标合同全量审查"
    if not t.is_active:
        return None, None, f"制式模板「{t.name}」已停用，按非标合同全量审查"
    return t, diff_against_template(t.full_text, contract.full_text or ""), None


@traced
def diff_against_template(template_text: str, contract_text: str) -> DeviationReport:
    """合同 vs 模板确定性 diff。输入先 NFKC 归一；条款切分复用 compare_service._clauses。

    合同侧入库前已按来源做过正文规范化（PDF 合行/去页码）；模板是人工录入的段落文本，
    这里只做 NFKC + 折叠空白，不再二次合行（否则会把「账号：」「乙方：」粘成一句）。
    """
    old_marked_raw = _clauses(_normalize_template_with_blanks(template_text))
    old = [re.sub(r"[ \t　]+", " ", c.replace(_BLANK_SENTINEL, " ")).strip() for c in old_marked_raw]
    old_marked = [
        c + _BLANK_SENTINEL if _TRAILING_LABEL_COLON_RE.match(c) else c
        for c in old_marked_raw
    ]
    new = _clauses(_normalize(contract_text))
    rep = DeviationReport()
    pairs = _rescue_unpaired(_align(old, new), old, new, old_marked)
    compact = _compact(" ".join(new))
    has_blank_items = any(_is_blank_item_row(c) for c in old)
    blank_labels = {lb for c in old_marked if _is_blank_form_row(c) for lb in _form_labels(c)}

    def filled_row(oi: int | None, nj: int) -> bool:
        """货物明细行、签署栏的填写内容：范本留了空行/空栏，合同按单填写，不是新增约定。"""
        if (oi is None or _is_blank_item_row(old[oi])) and has_blank_items and _is_item_row(new[nj]):
            return True
        return (oi is None or _is_blank_form_row(old_marked[oi])) and _is_filled_form_row(new[nj], blank_labels)

    # PDF 按版面断行：一句话的后半截常被挪到下一行（「…后生效。」｜「扫描件具有同等法律效力。（以下无正文）」）。
    # 相邻两对合起来只差填写内容时，两对都按填写处理。
    joined_fill: set[int] = set()
    for k in range(len(pairs) - 1):
        (a, b), (c, d) = pairs[k], pairs[k + 1]
        if None in (a, b, c, d) or c != a + 1 or d != b + 1:
            continue
        if _sim_clause(old[a], new[b]) >= _SAME_THRESHOLD and _sim_clause(old[c], new[d]) >= _SAME_THRESHOLD:
            continue
        if _is_fill_only(*_strip_missing_autonum(old_marked[a] + old_marked[c], new[b] + new[d])):
            joined_fill.update((k, k + 1))
    # 反过来：范本里一行被拆成几行（旧版 .doc 解析把表头单元格内换行拆开：「…单价」「（含税，元）总价」…），
    # 合同是完整一行。后面紧跟的未配对范本行并上来只差填写内容时，按填写处理。
    for k, (a, b) in enumerate(pairs):
        if a is None or b is None or k in joined_fill or _sim_clause(old[a], new[b]) >= _SAME_THRESHOLD:
            continue
        merged, want, taken = old_marked[a], a + 1, [k]
        for t in range(k + 1, min(len(pairs), k + 7)):   # 碎行之间可能夹着合同新增的明细行，跳过它们
            oi, nj = pairs[t]
            if oi is None:
                continue
            if nj is not None or oi != want or len(taken) > 3:
                break
            merged += old_marked[oi]
            taken.append(t)
            want += 1
            if _is_fill_only(*_strip_missing_autonum(merged, new[b])):
                joined_fill.update(taken)
                break

    unpaired_ok = 0   # 没对上合同条款、但判为未变/填空的模板条款：不进一致率分子（分母是合同条款数）
    for k, (oi, nj) in enumerate(pairs):
        if k in joined_fill:
            rep.n_fill += 1
            if nj is None:
                unpaired_ok += 1      # 并进上一行的范本碎行：不占合同条款数
            elif len(rep.fill_items) < _LIST_CAP:
                rep.fill_items.append({"template": old[oi], "contract": new[nj]})
            continue
        if oi is not None and nj is None and _content_present(old_marked[oi], compact):
            rep.n_same += 1      # 模板原文仍在合同里，只是被 OCR/排版并进相邻行
            unpaired_ok += 1
            continue
        if oi is not None and nj is None and (_is_blank_form_row(old_marked[oi]) or _is_blank_item_row(old[oi])):
            rep.n_fill += 1      # 合同省掉了没填的字段行（如邮箱）或多余的空明细行，不是删除约定内容
            unpaired_ok += 1
            if len(rep.fill_items) < _LIST_CAP:
                rep.fill_items.append({"template": old[oi], "contract": ""})
            continue
        if nj is not None and filled_row(oi, nj):
            rep.n_fill += 1
            if len(rep.fill_items) < _LIST_CAP:
                rep.fill_items.append({"template": old[oi] if oi is not None else "", "contract": new[nj]})
            continue
        if oi is None:
            rep.n_added += 1
            if len(rep.deviation_clauses) < _LIST_CAP:
                rep.deviation_clauses.append({"kind": "added", "template": "", "contract": new[nj]})
        elif nj is None:
            rep.n_deleted += 1
            if len(rep.deleted_clauses) < _LIST_CAP:
                rep.deleted_clauses.append(old[oi])
        elif _sim_clause(old[oi], new[nj]) >= _SAME_THRESHOLD:
            rep.n_same += 1
        else:
            marked_cmp, new_cmp = _strip_missing_autonum(old_marked[oi], new[nj])
            if _is_fill_only(marked_cmp, new_cmp):
                rep.n_fill += 1
                if len(rep.fill_items) < _LIST_CAP:
                    rep.fill_items.append({"template": old[oi], "contract": new[nj]})
            else:
                rep.n_modified += 1
                if len(rep.deviation_clauses) < _LIST_CAP:
                    rep.deviation_clauses.append(
                        {"kind": "modified", "template": old[oi], "contract": new[nj]})
    rep.consistency_ratio = (rep.n_same + rep.n_fill - unpaired_ok) / max(1, len(new))
    rep.zero_substantive = (rep.n_modified + rep.n_added + rep.n_deleted) == 0
    rep.low_consistency = rep.consistency_ratio < _LOW_CONSISTENCY
    return rep
