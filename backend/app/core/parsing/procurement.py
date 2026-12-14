from __future__ import annotations

import re
import unicodedata
from collections import Counter
from decimal import Decimal
from functools import partial

from app.core.parsing.models import ExtractedFacts
from app.core.parsing.party_direction import BUYER, SELLER, resolve_party_direction, role_word_side
from app.core.parsing.text_normalize import (
    is_table_row,
    join_cell_lines,
    normalize_cjk_radicals,
    plain_row,
    strip_party_summary_tail,
    table_cells,
)


FIELD_NAMES = {
    "supplier": "供应商", "buyer": "采购方", "organization": "需求组织",
    "handling_org": "经办单位",
    "gross_amount": "合同含税总额", "tax_rate": "税率", "payment_terms": "付款条件",
    "delivery_date": "交货日期", "contract_name": "合同名称", "contract_no": "合同编号",
}
_CO_BUYER_ROLES = tuple(f"买方{c}" for c in ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十"))
ALIASES = {
    "supplier": ("中标供应商", "推荐供应商名称", "供应商名称", "供方名称", "供应商", "供货方", "供方", "卖方"),
    "buyer": ("合同公司", "采购方", "需方名称", "买方", "需方", *_CO_BUYER_ROLES),
    "organization": ("需求组织", "需求单位", "使用单位"),
    "handling_org": ("经办单位",),
    "contract_no": ("合同编号", "协议编号"),
    "gross_amount": ("合同含税总额", "含税总价合计", "总价共约", "合同总金额", "合同金额", "价税合计",
                     "含税总金额", "含税总价", "合计金额", "含税合计", "中标含税金额"),
    "tax_rate": ("增值税税率", "税率"),
    "payment_terms": ("付款方式与节点", "付款条件", "付款方式", "支付方式", "结算方式"),
    "delivery_date": ("交货日期", "交付日期", "交货时间", "交货期"),
    "contract_name": ("合同名称",),
    "name": ("物料名称", "标的物名称", "货物名称", "产品名称", "备件名称", "品名", "名称", "名称及规格型号"),
    "spec": ("规格型号", "规格/型号", "型号规格", "规格", "型号"),
    "quantity": ("中标采购数量", "采购数量", "中标数量", "数量"),
    "unit": ("计量单位", "单位"),
    "gross_unit_price": ("中标含税单价", "含税单价", "含税价格"),
    "line_gross_amount": ("含税金额", "含税总额", "价税金额"),
    "line_amount": ("金额",),
}
_FIELD_LABELS = "|".join(re.escape(s) for key in FIELD_NAMES for s in ALIASES[key])
_CUT_META_LABELS = r"(?:签订时间|签订日期|签署时间|签署日期|签订地点|签署地点|单据日期|单据编号|经办人|经办部门)"
_TEXT_FIELDS = re.compile(
    rf"(?:^|[；;\t]| {{2,}}|\s+(?=(?:{_FIELD_LABELS}|{_CUT_META_LABELS})\s*[：:]))"
    rf"\s*(?:\d+[、.．]\s*)?({_FIELD_LABELS}|[甲乙丙丁]方[（(][^）)]+[）)])\s*[：:]\s*"
)
_EMPTY_MARKER = re.compile(r"^(?:[①②③④⑤⑥⑦⑧⑨⑩]|【[\s　]*】|[_＿]{2,}|[/\-]+)$")
_OCR_ITEM_ANCHOR = re.compile(
    r"^(\d{1,3})\s+(?:(.+?)\s+)?([台套个件只把支条张根块组对批箱瓶桶包米吨升克份项㎡卷袋副盘盒罐捆片双本册粒节]+)"
    r"\s+(\d+(?:\.\d+)?)\s+(\d+(?:,\d{3})*(?:\.\d+)?)\s+(\d+(?:,\d{3})*(?:\.\d+)?)\s*$"
)
_SPACED_KV_LABELS = ("单据编号", "单据日期", "供方名称", "需方名称", "供应商名称", "合同公司",
                     "经办单位", "合同名称", "合同编号", "合同金额")


# 直径符号的几种写法：希腊字母 Φ φ、西里尔字母 Ф ф、专用符号 ⌀、北欧字母 Ø ø。扫描件识别出来的和单据里敲的常不是同一个
_DIAMETER_SIGNS = str.maketrans(dict.fromkeys("φФф⌀Øø", "Φ"))


def norm(value) -> str:
    s = unicodedata.normalize("NFKC", normalize_cjk_radicals(str(value if value is not None else "")))
    return re.sub(r"\s+", "", s).rstrip(":。;").translate(_DIAMETER_SIGNS)


def party_name(value) -> str:
    s = normalize_cjk_radicals(str(value or ""))
    s = re.sub(r"[（(]\s*(?:签字|签章|盖章|公章|签字盖章)\s*[)）]", "", s)
    return strip_party_summary_tail(s).strip().strip("|").strip()


def spec_norm(value) -> str:
    return re.sub(r"(?<=\d)\*(?=\d)", "×", norm(value))


def header_unit(label: str) -> str:
    m = re.search(r"\(([^()]+)\)$", norm(label))
    return re.sub(r"^含税[,，]", "", m[1]) if m else ""


def field_key(label: str) -> str | None:
    label = norm(label)
    if re.match(r"[甲乙丙丁]方\(", label):
        return {SELLER: "supplier", BUYER: "buyer"}.get(role_word_side(label))
    unit = header_unit(label)
    inclusive = "含税" in label and "不含税" not in label
    label = re.sub(r"\([^()]+\)$", "", label)
    if inclusive and label in ("单价", "总价"):
        return "gross_unit_price" if label == "单价" else "line_gross_amount"
    key = next((key for key, aliases in ALIASES.items() if label in aliases), None)
    if key in ("gross_amount", "gross_unit_price", "line_gross_amount", "line_amount") and unit and unit.split("/", 1)[0] not in ("元", "人民币元", "万元", "含税"):
        return None
    return key


def _number_match(value):
    text = norm(value).replace(",", "")
    text = re.sub(r"^小写[:：]", "", text)
    text = re.sub(r"\((?:含税|大写[:：]?[零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟元圆整正]+)+\)$", "", text)
    return re.fullmatch(r"(?:人民币|[¥￥])?(-?\d+(?:\.\d+)?)\s*(万元|元|%)?", text)


def numeric(value) -> Decimal | None:
    m = _number_match(value)
    if not m:
        return None
    return Decimal(m[1]) * (10000 if m[2] == "万元" else 1)


def with_header_unit(value: str, unit: str) -> str:
    m = _number_match(value)
    unit = "元" if unit == "人民币元" else unit
    return m[1] + unit if m and not m[2] and unit in ("万元", "元", "%") else value


def _join_cell_lines(value) -> str:
    return join_cell_lines(normalize_cjk_radicals(str(value if value is not None else "")).splitlines())


def _is_empty_marker(value: str | None) -> bool:
    return bool(_EMPTY_MARKER.fullmatch((value or "").strip()))


def _join_wrapped_lines(parts: list[str]) -> str:
    """合并 OCR 单元格多行文本：中文字符紧邻时不额外插空格，其余以单空格连接。"""
    out = ""
    for part in parts:
        p = part.strip()
        if not p:
            continue
        if not out:
            out = p
        elif re.search(r"[\u4e00-\u9fff\u2f00-\u2fdf]$", out) and re.match(r"^[\u4e00-\u9fff\u2f00-\u2fdf]", p):
            out += p
        else:
            out += " " + p
    return out


def recover_ocr_procurement_rows(text: str, expected_gross: Decimal | None = None) -> list[dict] | None:
    """从无表格线的扫描件 OCR 正文中确定性还原「序号 名称 单位 数量 单价 总价」明细。

    仅在每个序号锚点行满足 ``qty * unit_price == line_gross``（容差 0.05 元）且给定
    ``expected_gross`` 时各行之和亦与之相等才返回；任一行算术无法闭合则返回 None，绝不猜测。
    版面还原输出的表格行（「1 | 名称 | 台 | 1.00 | …」）先拍平成空格分隔再按行匹配。
    """
    lines = [plain_row(ln.strip()) for ln in (text or "").splitlines() if ln.strip()]
    header_idx = None
    for idx, ln in enumerate(lines):
        nln = norm(ln)
        if all(k in nln for k in ("序号", "单位", "数量", "单价", "总价")) and ("名称" in nln or "规格" in nln):
            header_idx = idx
            break
    if header_idx is None:
        return None
    end_idx = len(lines)
    for idx in range(header_idx + 1, min(len(lines), header_idx + 80)):
        if re.match(r"^(?:含税总价合计|含税合计|价税合计|未税金额|注[：:])", norm(lines[idx])):
            end_idx = idx
            break
    body = lines[header_idx + 1:end_idx]
    anchors: list[tuple[int, re.Match[str]]] = []
    for idx, ln in enumerate(body):
        m = _OCR_ITEM_ANCHOR.match(ln)
        if m:
            anchors.append((idx, m))
    if not anchors:
        return None
    seqs = [int(m.group(1)) for _, m in anchors]
    if seqs != list(range(1, len(anchors) + 1)):
        return None

    rows: list[dict] = []
    prev_end = 0
    tol = Decimal("0.05")
    for k, (apos, m) in enumerate(anchors):
        above = body[prev_end:apos]
        next_apos = anchors[k + 1][0] if k + 1 < len(anchors) else len(body)
        if k + 1 < len(anchors):
            take_below = min(len(above), next_apos - apos - 1)
        else:
            take_below = len(body) - apos - 1
        below = body[apos + 1:apos + 1 + take_below]
        prev_end = apos + 1 + take_below

        qty_s, price_s, gross_s = m.group(4), m.group(5).replace(",", ""), m.group(6).replace(",", "")
        try:
            qty_d, price_d, gross_d = Decimal(qty_s), Decimal(price_s), Decimal(gross_s)
        except Exception:
            return None
        if abs(qty_d * price_d - gross_d) > tol:
            return None
        mid = m.group(2) or ""
        name = _join_wrapped_lines([*above, *([mid] if mid else []), *below])
        if not name or _is_empty_marker(name):
            return None
        rows.append({
            "name": name,
            "unit": m.group(3),
            "quantity": qty_s,
            "gross_unit_price": price_s,
            "line_gross_amount": gross_s,
            "source": f"正文明细第 {seqs[k]} 项",
        })
    if expected_gross is not None:
        total = sum(Decimal(r["line_gross_amount"]) for r in rows)
        if abs(total - expected_gross) > tol:
            return None
    return rows


def has_ocr_item_table_header(text: str) -> bool:
    """文本是否包含扫描件物料单价表头。"""
    return any(
        all(k in norm(ln) for k in ("序号", "单位", "数量", "单价", "总价")) and ("名称" in norm(ln) or "规格" in norm(ln))
        for ln in (text or "").splitlines()
    )


_HEADER_NOTE = re.compile(r"\([^()]{1,12}\)")


def _is_header_note_row(cells: list[str], header_cells: list[str]) -> bool:
    """表头下面紧跟的一行只有括号里的口径说明（「(含税，元)」），且都在有表头文字的列下面。"""
    filled = [i for i, c in enumerate(cells) if c]
    return (bool(filled) and len(cells) == len(header_cells)
            and all(header_cells[i] and _HEADER_NOTE.fullmatch(norm(cells[i])) for i in filled))


def _split_companies(value: str | None) -> list[str]:
    parts = [party_name(unicodedata.normalize("NFKC", p)) for p in re.split(r"[、,，;；]", value or "")]
    return [p for p in parts if p and not _is_empty_marker(p)]


def extract_procurement(text: str, tables: list, *, cell_text: bool = False) -> dict:
    """``cell_text``：扫描件版面还原的表格单元格常是「标签 取值」写在一格里（「单据日期 2026-11-04」
    「卖方：浙江…」），按表格列取值取不到，单元格逐个按正文行再取一遍字段。"""
    fields, evidence, items, conflicts = {}, {}, [], []
    supplier_bids: list[dict] = []
    co_buyers: list[str] = []
    co_buyer_ev: list[str] = []

    def remember(key, value, source, unit=""):
        value = str(value).strip()
        if not value or _is_empty_marker(value):
            return
        if key in ("supplier", "buyer"):
            value = party_name(value)
        if not value or _is_empty_marker(value):
            return
        value = with_header_unit(value, unit)
        same_number = (key == "gross_amount" and numeric(value) is not None
                       and numeric(fields.get(key)) == numeric(value))
        if key in fields and norm(fields[key]) != norm(value) and not same_number:
            # 同一字段的重复表述保留冲突，不用后出现的值覆盖前值。
            if key not in conflicts:
                conflicts.append(key)
        else:
            fields[key], evidence[key] = value, source

    prev_field_header: list[str | None] | None = None
    prev_field_units: list[str] = []
    for ti, table in enumerate(tables):
        header = None
        header_cells: list[str] = []
        header_row = -2
        field_header = None
        units = []
        # PyMuPDF 跨页/边框切分同一张供应商汇总表时，续表无表头且首列为连续行号：沿用上一表头列。
        if (table and prev_field_header and "supplier" in prev_field_header
                and len(table[0]) == len(prev_field_header)
                and not any(field_key(c) in FIELD_NAMES for c in table[0])
                and norm(table[0][0]).isdigit()):
            field_header = prev_field_header
            units = prev_field_units
        for ri, row in enumerate(table):
            # 文本层 PDF 的单元格带着折行（「8,000.000\n0」「浙江⻓远环\n保科技有限\n公司」），接回一段再用：
            # 核对时本来就去空白比较，接回只影响核对明细里显示的取值
            cells = [_join_cell_lines(v) for v in row]
            keys = [field_key(c) for c in cells]
            source = f"表 {ti + 1} 第 {ri + 1} 行"
            if header is not None and ri == header_row + 1 and _is_header_note_row(cells, header_cells):
                # 表头分两层：「单价」「总价」下面各有单独一格「(含税，元)」，并回表头再认列
                header_cells = [h + c for h, c in zip(header_cells, cells)]
                header = [field_key(c) for c in header_cells]
                units = [header_unit(c) for c in header_cells]
                continue
            if "name" in keys and ("quantity" in keys or "gross_unit_price" in keys):
                header = keys
                header_cells, header_row = cells, ri
                field_header = None
                prev_field_header = None
                units = [header_unit(c) for c in cells]
                continue
            if sum(k in FIELD_NAMES for k in keys) >= 2 and all(
                    k in FIELD_NAMES or norm(c) in ("", "行号", "序号") for c, k in zip(cells, keys)):
                # 供应商汇总表是按列取值，不能把“税率 | 中标含税金额”当成键值对。
                field_header = keys
                prev_field_header = keys
                header = None
                units = [header_unit(c) for c in cells]
                prev_field_units = units
                continue
            if field_header is not None:
                bid: dict[str, str] = {}
                for i, key in enumerate(field_header):
                    if key in FIELD_NAMES and i < len(cells):
                        val = cells[i]
                        if not _is_empty_marker(val):
                            bid[key] = with_header_unit(party_name(val) if key == "supplier" else val, units[i])
                        remember(key, val, source, units[i])
                if bid.get("supplier"):
                    supplier_bids.append({**bid, "source": source})
                continue
            total_labels = [i for i, c in enumerate(cells) if re.fullmatch(
                r"合计|总计|小计|价税合计|合计金额|含税合计|含税总价合计", re.sub(r"\([^()]+\)$", "", norm(c)))]
            if total_labels:
                # 合计行保留列口径；数量、税率和单价都不能冒充总额。
                inclusive = any("税" in cells[i] for i in total_labels) or "gross_unit_price" in (header or [])
                amount_columns = [i for i, k in enumerate(header or []) if k in ("gross_amount", "line_gross_amount")
                                  or (k == "line_amount" and inclusive)]
                candidates = amount_columns or [i for i, c in enumerate(cells) if numeric(c) is not None and "%" not in norm(c)]
                explicit_values = [i for i, c in enumerate(cells) if norm(c).startswith("小写:") and numeric(c) is not None]
                if len(explicit_values) == 1:
                    candidates = explicit_values
                if len(candidates) == 1:
                    i = candidates[0]
                    if not explicit_values and not amount_columns and header and i < len(header) and header[i] in ("quantity", "tax_rate", "gross_unit_price", "line_amount"):
                        continue
                    if i < len(cells) and numeric(cells[i]) is not None:
                        column_unit = units[i] if i in amount_columns else ""
                        total_unit = header_unit(cells[total_labels[0]])
                        if column_unit and total_unit and column_unit != total_unit:
                            if "gross_amount" not in conflicts:
                                conflicts.append("gross_amount")
                            evidence["gross_amount"] = f"{source}：金额列单位{column_unit}与合计单位{total_unit}不同"
                            continue
                        unit = column_unit or total_unit
                        # 小计仅作分段汇总，不是合同含税总额。
                        if not norm(cells[total_labels[0]]).startswith("小计"):
                            remember("gross_amount", cells[i], source, unit)
                continue
            if header is not None and cells and re.fullmatch(
                    r"未税金额|不含税金额|不含税价|税额|增值税额|税金", re.sub(r"\([^()]+\)$", "", norm(cells[0]))):
                continue        # 物料表下方的价税摘要行（扫描件「未税金额 | 大写：… | 小写：…」）不是物料
            if header is not None:
                item = {k: cells[i] for i, k in enumerate(header) if k and i < len(cells) and cells[i] and not _is_empty_marker(cells[i])}
                for k, unit in zip(header, units):
                    if k == "quantity" and unit:
                        item.setdefault("unit", unit)
                    if k == "gross_unit_price":
                        currency_unit = unit.split("/", 1)[0]
                        if "/" in unit:
                            price_unit = unit.split("/", 1)[1]
                            item["price_unit"] = price_unit
                            item.setdefault("unit", price_unit)
                        if k in item:
                            value = with_header_unit(item[k], currency_unit)
                            if currency_unit == "万元" and numeric(value) is not None:
                                item[k] = str(numeric(value))
                if item.get("name"):
                    # 单据自己的行号留着：核对结果要指到「定标单第几行」，表格位置里的「第 8 行」含表头，对不上原件
                    no = next((cells[i] for i, h in enumerate(header_cells)
                               if norm(h) in ("行号", "序号") and i < len(cells) and cells[i]), None)
                    items.append({**item, **({"row_no": no} if no else {}), "source": source})
                continue
            for i, key in enumerate(keys):
                if key not in FIELD_NAMES:
                    continue
                # 合并单元格可能为空或重复标签；下一字段是取值边界。
                for j in range(i + 1, len(cells)):
                    if not cells[j] or keys[j] == key:
                        continue
                    if keys[j] is None:
                        remember(key, cells[j], source, header_unit(cells[i]))
                    break
            # 一格里分条写的说明（评审表「合同重要内容描述」：1、物料名称… 3、付款方式：…），逐条按正文字段取
            for raw in row:
                entries = re.split(r"\n(?=\s*\d+[、.．])", str(raw or ""))
                if len(entries) < 2:
                    continue
                for entry in entries:
                    line = _join_cell_lines(entry)
                    m = _TEXT_FIELDS.match(line)
                    if m and field_key(m[1]) in FIELD_NAMES:
                        remember(field_key(m[1]), line[m.end():], f"{source}：{line}")

    raw_lines = text.splitlines()
    if cell_text:
        raw_lines = [c for ln in raw_lines for c in (table_cells(ln) if is_table_row(ln) else [ln]) if c]
    for line_no, line in enumerate(raw_lines, 1):
        # 表格已按单元格解析；拍平后的表格文本不能再次被当作字段值。
        if " | " in line:
            continue
        labels = list(_TEXT_FIELDS.finditer(line))
        for i, m in enumerate(labels):
            raw_lbl = norm(m[1])
            key = field_key(m[1])
            if not key:
                continue
            end = labels[i + 1].start() if i + 1 < len(labels) else len(line)
            val = line[m.end():end]
            val = re.split(rf"\s+{_CUT_META_LABELS}\s*[：:]?", val)[0]
            if re.fullmatch(r"买方[一二三四五六七八九十]+", raw_lbl):
                cname = party_name(val.strip())
                if cname and not _is_empty_marker(cname):
                    if cname not in co_buyers:
                        co_buyers.append(cname)
                    co_buyer_ev.append(f"正文第 {line_no} 行：{line.strip()}")
                continue
            remember(key, val, f"正文第 {line_no} 行：{line.strip()}")
        # 无冒号空格分隔的审批表键值行（如 集采价格评审表.pdf：供方名称 XXX / 需方名称 YYY）
        stripped = line.strip()
        if not labels and stripped:
            _extract_spaced_line_kv(raw_lines, line_no - 1, remember)

    if len(co_buyers) >= 2:
        fields["buyer"] = "、".join(co_buyers)
        evidence["buyer"] = "；".join(co_buyer_ev[:3])
        if "buyer" in conflicts:
            conflicts.remove("buyer")

    # 规则 ④：无显式「合同名称：」标签时，从前 5 行提取独立合同标题（如「泵采购合同」「风机叶轮采购合同」）
    if "contract_name" not in fields:
        for line_no, line in enumerate(raw_lines[:6], 1):
            compact_line = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line)).strip()
            if (compact_line and not _is_empty_marker(compact_line)
                    and not any(sep in compact_line for sep in ("：", ":", "|", "、"))
                    and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9（）()\-]{2,32}(?:合同|协议)", compact_line)):
                remember("contract_name", compact_line, f"正文第 {line_no} 行：{line.strip()}")
                break

    if not items and text:
        ocr_items = recover_ocr_procurement_rows(text)
        if ocr_items:
            items.extend(ocr_items)

    for key in ("supplier", "organization"):
        for item in items:
            if item.get(key):
                remember(key, item[key], item["source"])
    out: dict = {"fields": fields, "evidence": evidence, "items": items, "conflicts": conflicts}
    if supplier_bids:
        out["supplier_bids"] = supplier_bids
    return out


def _extract_spaced_line_kv(raw_lines: list[str], idx: int, remember) -> None:
    """提取无冒号空格分隔的审批表/评审表行首键值，如「供方名称 鞍山发蓝股份公司」及跨行需方列表。"""
    stripped = raw_lines[idx].strip()
    if any(ch in stripped for ch in ("。", "；")) and len(stripped) > 40:
        return
    # 同一行可能含两列，如「单据日期 2026-11-04 单据编号 JGSPB-2026110007」
    label_pat = "|".join(re.escape(lb) for lb in _SPACED_KV_LABELS)
    matches = list(re.finditer(rf"(?:^|\s)({label_pat})\s+(?!\s*[：:])", stripped))
    if not matches:
        return
    for mi, m in enumerate(matches):
        lbl = m.group(1)
        key = field_key(lbl)
        if not key:
            continue
        end = matches[mi + 1].start() if mi + 1 < len(matches) else len(stripped)
        val = stripped[m.end():end].strip()
        if not val or _is_empty_marker(val):
            continue
        # OCR 对垂直居中的多行需方单元格常在上方 1 行与下方 1 行输出首尾段
        if lbl == "需方名称" and len(matches) == 1:
            parts = []
            if idx > 0:
                prev = raw_lines[idx - 1].strip()
                if prev and not any(lb in prev for lb in _SPACED_KV_LABELS) and ("，" in prev or "," in prev):
                    parts.append(prev)
            parts.append(val)
            if idx + 1 < len(raw_lines) and val.endswith((",", "，")):
                nxt = raw_lines[idx + 1].strip()
                if nxt and not any(lb in nxt for lb in _SPACED_KV_LABELS):
                    parts.append(nxt)
            val = "".join(parts)
        remember(key, val, f"正文第 {idx + 1} 行：{stripped}")


def contract_procurement(facts: ExtractedFacts) -> dict:
    text = facts.cleaned_text or facts.full_text
    source = facts.procurement or extract_procurement(text, [])
    data = {**source, "fields": dict(source.get("fields", {})), "evidence": dict(source.get("evidence", {})),
            "conflicts": list(source.get("conflicts", []))}
    fields, evidence, conflicts = data["fields"], data["evidence"], data["conflicts"]
    direction = resolve_party_direction(facts, text)
    for key, side in (("supplier", SELLER), ("buyer", BUYER)):
        ordered_names: list[str] = []
        co_buyer_roles = side == BUYER
        for p, role in zip(facts.parties, direction.trade_roles):
            if role != side:
                continue
            nm = party_name(p.name)
            if nm and nm not in ordered_names:
                ordered_names.append(nm)
            if side == BUYER and not re.match(r"^\s*买方[一二三四五六七八九十]+$", p.role or ""):
                co_buyer_roles = False
        if len(ordered_names) == 1:
            fields[key] = ordered_names[0]
            evidence[key] = f"合同主体要素：{'卖方' if side == SELLER else '买方'} {fields[key]}"
            if key in conflicts:
                conflicts.remove(key)
        elif len(ordered_names) > 1:
            if side == BUYER and co_buyer_roles:
                fields[key] = "、".join(ordered_names)
                evidence[key] = f"合同主体要素：共同买方 {fields[key]}"
                if key in conflicts:
                    conflicts.remove(key)
            elif key not in conflicts:
                conflicts.append(key)
        elif not ordered_names and facts.parties:
            fields.pop(key, None)
            evidence.pop(key, None)
    if facts.amounts:
        for key in ("gross_amount", "tax_rate"):
            value = getattr(facts.amounts, key)
            if value is not None:
                fields[key] = f"{value * 100:g}%" if key == "tax_rate" else str(value)
                evidence[key] = f"合同价税要素：{FIELD_NAMES[key]} {fields[key]}"
        totals = {t["value"] for t in facts.amounts.totals if t.get("kind") == "grand"
                  and t.get("value") is not None and t["value"] != facts.amounts.net_amount}
        if len(totals) > 1 and "gross_amount" not in conflicts:
            conflicts.append("gross_amount")
    data["scanned"] = bool(getattr(facts, "scanned_pdf_ocr", False))    # 正文是 OCR 识别的：物料名可能有个别字认错
    return data


def _contract_value_for(cf: dict, key: str):
    if key == "organization":
        return cf.get("organization") or cf.get("buyer")
    if key == "handling_org":
        return cf.get("handling_org") or cf.get("organization") or cf.get("buyer")
    return cf.get(key)


def _same_buyer_set(cv: str | None, av: str | None) -> bool:
    c_parts = _split_companies(cv)
    a_parts = _split_companies(av)
    if len(c_parts) < 2 and len(a_parts) < 2:
        return False
    return {norm(x) for x in c_parts} == {norm(x) for x in a_parts}


_OCR_CONFUSABLE = str.maketrans({"I": "1", "l": "1", "|": "1", "O": "0", "o": "0"})


def _ocr_confusable_fold(v) -> str:
    return norm(v).translate(_OCR_CONFUSABLE)


def _compare(out: list[dict], tolerance: float, key, label, cv, av, *,
             number=False, comparable=True, detail="", conflict=False) -> None:
    status = "需确认"
    reason = detail
    if conflict:
        reason = "同一文件中该字段有不同表述，请核对原文。"
    elif cv in (None, "") or av in (None, ""):
        reason = "合同或附件未识别到该字段，请对照原文。"
    elif comparable:
        if number:
            cn, an = numeric(cv), numeric(av)
            if cn is not None and an is not None:
                if key == "tax_rate":
                    if any(n == 1 and "%" not in norm(v) for n, v in ((cn, cv), (an, av))):
                        comparable = False
                        reason = "税率 1 未注明百分号，无法确定是 1% 还是 100%，请确认口径。"
                    cn = cn * 100 if "%" not in norm(cv) and cn < 1 else cn
                    an = an * 100 if "%" not in norm(av) and an < 1 else an
                allowed = Decimal(0) if key.endswith(":quantity") or key == "tax_rate" else Decimal(str(tolerance))
                if comparable:
                    status = "一致" if abs(cn - an) <= allowed else "不一致"
                    if status == "不一致":
                        gap = f"{abs(cn - an).normalize():,f}"
                        reason = f"相差 {gap} 个百分点。" if key == "tax_rate" else f"相差 {gap}。"
            else:
                reason = "数值或计量口径未识别，请核对原文。"
        elif (spec_norm(cv) == spec_norm(av) if key.endswith(":spec")
              else (norm(cv) == norm(av) or (key == "buyer" and _same_buyer_set(cv, av)))):
            status = "一致"
        elif key == "contract_no" and _ocr_confusable_fold(cv) == _ocr_confusable_fold(av):
            # 扫描件合同编号常把 1 识别成 I、0 识别成 O（BJCG-2026I1-372）；
            # 只差这类字形时不判不一致，交人工对照原件。
            reason = "两者只差 OCR 易混字符（I/1、O/0 等），请对照合同原件确认编号。"
        else:
            status = "需确认" if key in ("payment_terms", "delivery_date", "organization") else "不一致"
            reason = "表述不同，请确认是否等效。" if status == "需确认" else "双方内容不同。"
    out.append({"key": key, "label": label, "contract": cv or None, "attachment": av or None,
                "status": status, "detail": reason or ("一致。" if status == "一致" else "双方数值不同。")})


def compare_fields(contract: dict, attachment: dict, kind: str, tolerance: float) -> list[dict]:
    """单据字段逐项对照：定标单只比供应商与需求组织，评审表比它自己写了的全部字段。"""
    out: list[dict] = []
    compare = partial(_compare, out, tolerance)
    cf, af = contract.get("fields", {}), attachment.get("fields", {})
    keys = ["supplier", "organization"] if kind == "award" else list(dict.fromkeys(["supplier", "gross_amount", *af]))
    for key in keys:
        if key not in FIELD_NAMES:
            continue
        compare(key, FIELD_NAMES[key], _contract_value_for(cf, key), af.get(key), number=key in ("gross_amount", "tax_rate"),
                conflict=key in contract.get("conflicts", []) or key in attachment.get("conflicts", []))
        c_ev, a_ev = contract.get("evidence", {}).get(key), attachment.get("evidence", {}).get(key)
        out[-1]["evidence"] = "；".join(filter(None, [c_ev, a_ev]))
        out[-1]["sources"] = [[who, ev] for who, ev in (("合同", c_ev), ("附件", a_ev)) if ev]
    return out


def compare_items(contract: dict, attachment: dict, tolerance: float) -> list[dict]:
    """以合同标的物为主，逐项到定标明细里找同名同规格的行，核对数量与含税单价。

    ``attachment["items"]`` 可以是多份定标单筛出来的明细行合在一起（见 services/attachments.check_awards）。
    每条核对项带 ``line``（合同标的物的行位置，0 起）或 ``row``（定标明细的行位置），调用方据此把结果
    归到合同的某一项、某一份定标单。"""
    out: list[dict] = []
    compare = partial(_compare, out, tolerance)
    ci, ai = contract.get("items", []), attachment.get("items", [])
    if not ci:
        return out      # 合同标的物没读出来时无从核对，不能把定标行都报成「合同未列明」；由调用方提示

    def same_item(c, a):
        cn, an = norm(c["name"]), norm(a["name"])
        cs, as_ = spec_norm(c.get("spec")), spec_norm(a.get("spec"))
        if cn == an and (not as_ or cs == as_):
            return True
        if cs and as_ and cs != as_:
            return False
        return bool(cn + cs) and (cn + cs) == (an + as_)

    def same_numbers(c, a):
        return all(numeric(c.get(k)) is not None and numeric(c.get(k)) == numeric(a.get(k))
                   for k in ("quantity", "gross_unit_price"))

    def label_of(row):
        return f"{row['name']} {row.get('spec') or ''}".strip()

    # 以合同标的物为主：逐条到定标单里找同名同规格的行；同名多行时用数量与含税单价都相符的那行。
    # 定标单里合同没有的行不逐行提示，只有已确认属于本合同买卖双方的行（attributed_rows）才提示漏签。
    candidates = []
    for c in ci:
        rows = [i for i, a in enumerate(ai) if same_item(c, a)]
        exact = [i for i in rows if same_numbers(c, ai[i])]
        candidates.append(exact if len(rows) > 1 and len(exact) == 1 else rows)
    claimed = Counter(rows[0] for rows in candidates if len(rows) == 1)
    one_to_one = {j for j, rows in enumerate(candidates) if len(rows) == 1 and claimed[rows[0]] == 1}
    taken = {candidates[j][0] for j in one_to_one}
    groups = _total_groups(ci, ai, candidates, one_to_one, taken)
    touched = {i for rows in candidates for i in rows}
    near = _near_candidates(ci, ai, candidates, touched | taken, one_char=bool(contract.get("scanned")))
    touched |= {i for rows in near.values() for i in rows}

    for j, c in enumerate(ci):
        rows = candidates[j]
        subject = label_of(c)
        if j in groups:
            lines, rows = groups[j]
            _compare_by_total(out, compare, ci, ai, j, lines, rows, subject)
            continue
        if j in near:
            rows = near[j]
            names = f"合同「{c['name']}」，定标「{'」「'.join(ai[i]['name'] for i in rows)}」"
            misread = all(_one_char_apart(_full_name(c), _full_name(ai[i])) for i in rows)
            compare(f"near:{j}", subject + " · 对应定标物料", c["name"], "、".join(ai[i]["name"] for i in rows))
            out[-1].update(subject=subject, status="需确认", line=j, rows=list(rows),
                           detail=(f"名称只差一个字（{names}），合同是扫描件，可能是文字识别的误差；"
                                   "数量与含税单价一致，请对照合同原件确认。" if misread else
                                   f"名称不完全相同（{names}），数量与含税单价一致，请确认是否同一物料。"),
                           evidence="；".join([f"合同{c['source']}", *(f"附件{ai[i]['source']}" for i in rows)]),
                           sources=[["合同", c["source"]], *(["附件", ai[i]["source"]] for i in rows)])
            continue
        if not rows:
            compare(f"extra:{j}", subject + " · 对应定标物料", c["name"], None)
            out[-1].update(subject=subject, evidence=f"合同{c['source']}", sources=[["合同", c["source"]]], line=j,
                           detail="定标单中未找到同名同规格物料，请核对名称、规格。")
            continue
        if j not in one_to_one:
            compare(f"item:c{j}:name", subject + " · 对应定标物料", c["name"], None)
            out[-1].update(subject=subject, detail="同名物料对应多行，需确认对应关系。", line=j, rows=list(rows),
                           evidence="；".join([f"合同{c['source']}", *(f"附件{ai[i]['source']}" for i in rows)]),
                           sources=[["合同", c["source"]], *(["附件", ai[i]["source"]] for i in rows)])
            continue
        i = rows[0]
        item = ai[i]
        prefix = f"item:{i}:"
        label = subject
        start = len(out)
        compare(prefix + "name", label + " · 物料", c["name"], item["name"])
        if c.get("spec") or item.get("spec"):
            compare(prefix + "spec", label + " · 规格", c.get("spec"), item.get("spec"))
        c_unit, a_unit = c.get("unit"), item.get("unit")
        if c_unit and a_unit:
            same_unit = norm(c_unit) == norm(a_unit)
        elif not a_unit and not item.get("price_unit"):
            same_unit = True
        else:
            same_unit = False
        compare(prefix + "quantity", label + " · 数量", c.get("quantity"), item.get("quantity"), number=True,
                comparable=same_unit, detail="单位不同或缺失，未自动换算。" if not same_unit else "")
        out[-1]["contract"] = " ".join(filter(None, [c.get("quantity"), c.get("unit")])) or None
        out[-1]["attachment"] = " ".join(filter(None, [item.get("quantity"), item.get("unit")])) or None
        cu, au = c.get("price_unit") or c.get("unit"), item.get("price_unit") or item.get("unit")
        if cu and au:
            same_price_unit = norm(cu) == norm(au)
        elif not au:
            same_price_unit = True
        else:
            same_price_unit = False
        compare(prefix + "gross_unit_price", label + " · 含税单价", c.get("gross_unit_price"), item.get("gross_unit_price"),
                number=True, comparable=same_price_unit, detail="计价单位不同或缺失，请核对。" if not same_price_unit else "")
        for check in out[start:]:
            check.update(subject=subject, evidence=f"合同{c['source']}；附件{item['source']}", line=j, row=i,
                         sources=[["合同", c["source"]], ["附件", item["source"]]])
    for i in attachment.get("attributed_rows") or []:
        if i in touched:
            continue
        item = ai[i]
        qty = " ".join(filter(None, [item.get("quantity"), item.get("unit")]))
        out.append({
            "key": f"unlisted:{i}", "label": label_of(item) + " · 合同未列明", "subject": label_of(item),
            "contract": None, "attachment": " × ".join(filter(None, [qty, item.get("gross_unit_price")])) or item["name"],
            "status": "不一致",
            "detail": "定标单中该物料中标给本合同卖方、需求组织为本合同买方，合同标的物明细未列明，请核对是否漏签。",
            "evidence": f"附件{item['source']}", "sources": [["附件", item["source"]]], "row": i,
        })
    return out


def _qty_text(values: list[Decimal], unit: str | None) -> str:
    parts = [f"{v.normalize():f}" for v in values]
    text = parts[0] if len(parts) == 1 else f"{' + '.join(parts)} = {f'{sum(values).normalize():f}'}"
    return f"{text} {unit}".strip() if unit else text


def _units_agree(c_units: set[str], a_units: set[str]) -> bool:
    """合同各行的单位一致；定标行写了单位的也要与之相同（定标单常不写单位）。"""
    return len(c_units) <= 1 and (not a_units or a_units == c_units)


def _total_groups(ci: list[dict], ai: list[dict], candidates: list[list[int]], one_to_one: set[int],
                  taken: set[int]) -> dict[int, tuple[list[int], list[int]]]:
    """一对一对不上的同名物料，按「合同几行 ↔ 定标几行」成组，组内含税单价、单位都相同时可以按数量合计核对。

    先认一对一精确对上的（taken 里的定标行不再参与），剩下的才合计，免得合计凑巧相等掩盖了本该报出的差异。
    返回 {合同行: (同组合同行, 同组定标行)}；单价或单位不一、数量读不出的组不在里面，仍按「对应多行」请人确认。"""
    pending = {j: [i for i in rows if i not in taken] for j, rows in enumerate(candidates)
               if rows and j not in one_to_one}
    out: dict[int, tuple[list[int], list[int]]] = {}
    seen: set[int] = set()
    for start in pending:
        if start in seen:
            continue
        lines, rows, todo = {start}, set(pending[start]), [start]
        while todo:                    # 共用定标行的合同行连成一组
            j = todo.pop()
            for k, ks in pending.items():
                if k not in lines and rows & set(ks):
                    lines.add(k)
                    rows |= set(ks)
                    todo.append(k)
        seen |= lines
        members = [ci[j] for j in lines] + [ai[i] for i in rows]
        prices = {numeric(m.get("gross_unit_price")) for m in members}
        qtys = [numeric(m.get("quantity")) for m in members]
        units_ok = _units_agree({norm(ci[j]["unit"]) for j in lines if ci[j].get("unit")},
                                {norm(ai[i]["unit"]) for i in rows if ai[i].get("unit")})
        if rows and len(prices) == 1 and None not in prices and None not in qtys and units_ok:
            for j in lines:
                out[j] = (sorted(lines), sorted(rows))
    return out


def _compare_by_total(out: list[dict], compare, ci: list[dict], ai: list[dict], j: int,
                      lines: list[int], rows: list[int], subject: str) -> None:
    c, unit = ci[j], next((ci[k].get("unit") for k in lines if ci[k].get("unit")), None)
    c_q, a_q = [numeric(ci[k]["quantity"]) for k in lines], [numeric(ai[i]["quantity"]) for i in rows]
    start = len(out)
    compare(f"group:c{j}:quantity", subject + " · 数量", str(sum(c_q)), str(sum(a_q)), number=True)
    out[-1].update(contract=_qty_text(c_q, unit), attachment=_qty_text(a_q, None))
    if out[-1]["status"] == "一致":
        out[-1]["detail"] = "同名同价物料按数量合计核对，一致。"
    compare(f"group:c{j}:gross_unit_price", subject + " · 含税单价", c.get("gross_unit_price"),
            ai[rows[0]].get("gross_unit_price"), number=True)
    sources = [*(["合同", ci[k]["source"]] for k in lines), *(["附件", ai[i]["source"]] for i in rows)]
    for check in out[start:]:
        check.update(subject=subject, line=j, rows=list(rows), sources=sources,
                     evidence="；".join(f"{who}{where}" for who, where in sources))


def _full_name(row: dict) -> str:
    return norm(row["name"]) + spec_norm(row.get("spec"))


def _one_char_apart(a: str, b: str) -> bool:
    """两个名称等长、只有一个位置不同，且不同的是汉字（「棉芯绱里子」与「棉芯绡里子」）。
    数字、字母不同的是另一种规格（165 与 160、M10 与 M12），不算。"""
    if len(a) != len(b):
        return False
    diff = [(x, y) for x, y in zip(a, b) if x != y]
    return len(diff) == 1 and all("一" <= ch <= "鿿" for ch in diff[0])


def _near_candidates(ci: list[dict], ai: list[dict], candidates: list[list[int]], used: set[int], *,
                     one_char: bool = False) -> dict[int, list[int]]:
    """找不到同名行的合同标的物：名称互相包含（「玻璃胶」与「玻璃胶 白色 300ml/瓶」）且数量、含税单价、单位都相同的
    定标行作为候选。``one_char``（合同正文是扫描件识别的）时，只差一个汉字的也作为候选。
    只给候选、不判一致：名称相近不等于同一种货。"""
    out: dict[int, list[int]] = {}
    for j, c in enumerate(ci):
        if candidates[j]:
            continue
        cn = norm(c["name"])
        c_full = cn + spec_norm(c.get("spec"))
        hits = []
        for i, a in enumerate(ai):
            an = norm(a["name"])
            alike = cn in an + spec_norm(a.get("spec")) or an in c_full or (one_char and _one_char_apart(c_full, _full_name(a)))
            if i in used or len(cn) < 2 or len(an) < 2 or not alike:
                continue
            same = all(numeric(c.get(k)) is not None and numeric(c.get(k)) == numeric(a.get(k))
                       for k in ("quantity", "gross_unit_price"))
            if same and _units_agree({norm(c["unit"])} if c.get("unit") else set(),
                                     {norm(a["unit"])} if a.get("unit") else set()):
                hits.append(i)
        if hits:
            out[j] = hits
            used = used | set(hits)
    return out
