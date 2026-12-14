"""要素抽取：从解析结果产出 ExtractedFacts，供 T3 确定性执行器判定。

两条抽取路径：
- 接入热路径（use_llm=True，用户指令 2026-06-25）：**全程 LLM 实时解析**——一次 LLM 把
  主体/价税/日期/份数/保证金 的“原文值”抽全（含表格内容），不再走正则；涉密/海外敏感经路由只走本地（红线2）。
- 评测 / parse_file（use_llm=False）：保留正则抽取，保障“确定性=100%”门槛的确定性测量与取正文。

不变量（红线1 / 锁定约定②）：抽取与判定分离——本模块只取“值”，勾稽/算术/阈值判定一律在确定性执行器（纯代码）；
LLM 抽取的值在 notes 标“待人工核对”+给勾稽算式供财务核对，且提示 LLM 绝不自行勾稽/算术/推断。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
import re
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

from app.core.parsing.clause_splitter import split_clauses
from app.core.parsing.payment_plan import extract_payment_plan
from app.core.parsing.procurement import (
    extract_procurement,
    has_ocr_item_table_header,
    recover_ocr_procurement_rows,
)
from app.core.parsing.text_normalize import (
    is_table_row,
    normalize_blocks,
    normalize_cjk_radicals,
    plain_row,
    strip_party_summary_tail,
    table_cells,
    tables_from_rows,
)
from app.core.parsing.models import (
    AmountTable,
    CopiesInfo,
    ExtractedFacts,
    ParsedDocument,
    PartyInfo,
    PriceTaxLine,
    TextRepair,
)

_CN_NUM = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
           "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
           "壹": 1, "贰": 2, "叁": 3, "肆": 4, "伍": 5, "陆": 6, "柒": 7, "捌": 8, "玖": 9, "拾": 10}

_PARTY_LABELS = ["甲方", "乙方", "丙方", "卖方", "买方", "供方", "需方",
                 "出租方", "承租方", "发包方", "承包方", "供货方", "采购方",
                 "委托方", "受托方", "服务方"]
# 字间只容水平空白（「甲 方」），支持集采共同主体编号（「买方一」～「买方十」），不跨换行。
_PARTY_ROLE_PAT = "|".join(r"[ \t　]*".join(list(lbl)) + r"[一二三四五六七八九十]{0,2}" for lbl in _PARTY_LABELS)

# 涉外/英文合同主体标签（大写标签 + 公司后缀名）。映射到中文角色供确定性执行器统一判定。
_EN_PARTY_LABELS = {
    "SELLER": "卖方", "BUYER": "买方", "SUPPLIER": "供方", "PURCHASER": "采购方",
    "VENDOR": "供方", "LICENSOR": "许可方", "LICENSEE": "被许可方",
    "PARTY A": "甲方", "PARTY B": "乙方",
}


def _extract_en_parties(text: str) -> list[PartyInfo]:
    """英文/涉外合同主体抽取：SELLER:/BUYER: 等大写标签 + 公司名（含 Ltd/Pte/Inc/Co.）。

    只在中文标签一个都没命中时作为兜底调用（避免中英混排合同重复抽）。
    """
    out: list[PartyInfo] = []
    for en_label, cn_role in _EN_PARTY_LABELS.items():
        m = re.search(
            rf"\b{re.escape(en_label)}\b\s*[:：]\s*([A-Za-z][A-Za-z0-9 ,.'&()&-]{{2,80}})",
            text,
        )
        if m:
            name = m.group(1).strip().rstrip(".,;")
            if name and not _is_invalid_party_name(name):
                out.append(PartyInfo(role=cn_role, name=name))
    return out


def _cn2int(s: str) -> int | None:
    s = s.strip()
    if s.isdigit():
        return int(s)
    if not s:
        return None
    if s == "十":
        return 10
    if "十" in s:
        a, _, b = s.partition("十")
        return (_CN_NUM.get(a, 1) if a else 1) * 10 + (_CN_NUM.get(b, 0) if b else 0)
    return _CN_NUM.get(s)


def _num(s: str | None) -> float | None:
    if not s:
        return None
    s = re.sub(r"[^\d.]", "", s.replace(",", "").replace("，", ""))
    try:
        return float(s)
    except ValueError:
        return None


def _search(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else None


# ---------- 中文大写金额（1.2 提取器补强：合同「价税合计（大写）壹佰壹拾叁万元整」场景） ----------
_CN_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9,
             "壹": 1, "贰": 2, "叁": 3, "肆": 4, "伍": 5, "陆": 6, "柒": 7, "捌": 8, "玖": 9}
_CN_SMALL_UNIT = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000}
_CN_BIG_UNIT = {"万": 10_000, "亿": 100_000_000}


def _cn_section_to_int(s: str) -> int | None:
    """「叁佰零五」→ 305（万/亿以下的小节，不含大单位）。"""
    if not s:
        return None
    total, num = 0, 0
    seen = False
    for ch in s:
        if ch in _CN_DIGIT:
            num = _CN_DIGIT[ch]
            seen = True
        elif ch in _CN_SMALL_UNIT:
            unit = _CN_SMALL_UNIT[ch]
            total += (num or 1) * unit   # 「十五」= 10+5 的十，num 前导空按 1
            num = 0
            seen = True
        else:
            return None
    if not seen:
        return None
    return total + num


def parse_chinese_amount(s: str | None) -> float | None:
    """中文数字金额 → 数值：「壹佰壹拾叁万」→ 1130000；「壹仟伍佰叁拾元零玖分」→ 1530.09。

    仅作「值」抽取（红线1：勾稽判定仍在确定性执行器）；解析不了 → None（不猜值）。
    """
    if not s:
        return None
    s = s.strip()
    s = re.sub(r"^(?:人民币|大写|[（(]\s*大写\s*[)）])\s*[:：]?", "", s)   # 前缀标签先剥掉
    cents = 0.0
    if ("角" in s or "分" in s) and re.search(r"[元圆]", s):
        yuan_s, coin_s = re.split(r"[元圆]", s, maxsplit=1)
        coin_s = re.sub(r"[整正\s（）()]", "", coin_s)
        cm = re.fullmatch(
            r"(?:[零〇]?([一二两三四五六七八九壹贰叁肆伍陆柒捌玖])角)?(?:[零〇]?([一二两三四五六七八九壹贰叁肆伍陆柒捌玖])分)?",
            coin_s,
        )
        if cm is None or (cm.group(1) is None and cm.group(2) is None):
            return None
        cents = (_CN_DIGIT[cm.group(1)] * 0.1 if cm.group(1) else 0.0) + (
            _CN_DIGIT[cm.group(2)] * 0.01 if cm.group(2) else 0.0
        )
        s = yuan_s
    s = re.sub(r"[元整正圆\s（）()￥¥,，]", "", s)
    if not s:
        return None
    if not any(ch in _CN_DIGIT or ch in _CN_SMALL_UNIT or ch in _CN_BIG_UNIT for ch in s):
        return None
    if re.search(r"[点．.]", s):   # 小数点大写（壹点五万）罕见，交给 LLM 补缺，不猜
        return None
    total, section = 0.0, ""
    for ch in s:
        if ch in _CN_BIG_UNIT:
            unit_val = _CN_BIG_UNIT[ch]
            base = _cn_section_to_int(section)
            if base is None:
                return None
            total = (total + base) * unit_val if ch == "亿" else total + base * unit_val
            section = ""
        else:
            section += ch
    if section == "":
        rest = 0
    else:
        rest = _cn_section_to_int(section)
        if rest is None:
            return None
        # 「三万五」：大单位后单字尾数是省略读法（五 = 五千）→ 按上一个大单位/10 折算
        if len(section) == 1 and section in _CN_DIGIT and total >= 10000:
            rest = _CN_DIGIT[section] * 1000
    return round(total + rest + cents, 2)


_CN_AMT = (
    r"([零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟]+"
    r"(?:\s*(?:万|亿))?(?:\s*[元圆](?:[零〇一二两三四五六七八九壹贰叁肆伍陆柒捌玖角分]+)?)?)\s*整?"
)


# ---------- 金额一致性事实（大写金额 / 标注合计）：只取值，判定在确定性执行器（红线1） ----------
# 「总额」口径：指向合同总价的一组叫法。刻意不含裸「合计金额」——它既可能是明细合计也可能是总额。
_GRAND_WORDS = (
    "含税总价合计", "总价共约", "合计总金额", "合同总金额", "合同总价款", "合同总价", "合同价款合计",
    "合同价款", "暂定总金额", "暂定总价", "价税合计", "含税总价", "含税总金额",
    "服务总费用(?:共计)?", "费用共计", "总费用", "费用总额", "总价款", "总金额", "总计",
)
# 总额标签**只维护这一份**：totals 一致性抽取与正文 gross_amount 抽取共用，避免两处各写一套漏「为」「价款」。
_GRAND_LABELS = r"(?:" + "|".join(_GRAND_WORDS) + r")"
# 正文 gross_amount 兜底额外认「合计金额」（表头/合计行常用），但它既可能是总额也可能是明细合计，
# 所以不进 totals 的“多处总额互洽”口径。
_GROSS_LABELS = r"(?:" + "|".join(_GRAND_WORDS + ("合计金额",)) + r")"
# 「明细」口径：指向若干明细行之和。
_SUBTOTAL_LABELS = r"(?:标的物合计|明细合计|货物合计|各项合计|以上合计|小计)"
# 数字前后加边界：不从数字中间起匹配；数字后紧跟 % 的是比例（「违约金为合同总金额的5%」）不是金额，
# 靠回溯让标签继续往后找真正的金额，而不是在匹配后再丢弃（丢弃会吞掉后面的真值）。
_AMOUNT_NUM = (r"(?:人民币|RMB|￥|¥)?[ \t]*(?<![\d.,，])([\d,，]+(?:\.\d+)?)(?!\d)(?![.,，]\d)(?![ \t]*[%％])"
               r"[ \t]*(万元|元)?")
_LABEL_GAP = r"[^。；;\n]{0,30}?"   # 标签与数字间允许「为/是/：/人民币/（含税）」等连接词
_TOTAL_TAXISH = ("未税", "不含税", "税额", "增值税额")   # 这些上下文里的数字不是合同总额口径
# 紧邻的下一串金额（表格拍平成一行时出现）：只允许数字/币种/斜杠/空格/元，隔了标点或中文就不算
_TAIL_AMOUNT = re.compile(r"^[ \t]*元?[ \t]*(?:[¥￥]|/|／)?[ \t]*[\d,，]+(?:\.\d+)?[ \t]*(?:万元|元)")

# 币种标记 → ISO 代码。顺序敏感：「美元」必须先于裸「元」判断，否则美元会被认成人民币。
_CCY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"美元|USD|\$", "USD"),
    (r"欧元|EUR|€", "EUR"),
    (r"日元|JPY|円", "JPY"),
    (r"英镑|GBP|£", "GBP"),
    (r"港币|港元|HKD", "HKD"),
    (r"人民币|CNY|RMB|￥|¥|元", "CNY"),
)


def _currency_in(segment: str) -> str | None:
    """从一段文本里认出币种；认不出返回 None（不猜）。"""
    for pat, code in _CCY_PATTERNS:
        if re.search(pat, segment or ""):
            return code
    return None


# 「声明币种」：合同明确写出结算/计价币种的措辞（与金额旁的自然标注不同，是有意声明）
_DECLARED_CCY = (
    r"(?:结算币种|合同币种|计价币种|交易币种|结算货币|计价货币)\s*(?:为|是|：|:)?\s*"
    r"(?:人民币|美元|欧元|日元|英镑|港币|港元|CNY|USD|EUR|JPY|GBP|HKD)"
    r"|以\s*(?:人民币|美元|欧元|日元|英镑|港币|港元)\s*(?:计价|结算)"
)


def extract_declared_currency(text: str) -> str | None:
    """抽取合同声明的结算/计价币种；没有声明返回 None（不把金额旁的标注当声明）。"""
    if not text:
        return None
    m = re.search(_DECLARED_CCY, text)
    return _currency_in(m.group(0)) if m else None


# 大小写配对：只在**同一处**「金额（大写：…）」或紧接括号内纯会计大写「300,000.00元（叁拾万元整）」里比对，
# 绝不跨句拿「首付款大写」去比「合同总额小写」。
_PAIR_LOWER_FIRST = re.compile(
    r"([\d,，]+(?:\.\d+)?)[ \t]*(万元|元)?[ \t]*整?[ \t]*[（(][ \t]*"
    r"(?:(?:大写[ \t]*[)）]?[ \t]*[:：]?[ \t]*(?:人民币)?[ \t]*" + _CN_AMT + r")"
    r"|(?:(?:人民币)?[ \t]*([零〇壹贰叁肆伍陆柒捌玖拾佰仟万亿]{2,})\s*元(?:整|正)?))"
)
_PAIR_UPPER_FIRST = re.compile(
    r"[（(]?[ \t]*大写[ \t]*[)）]?[ \t]*[:：]?[ \t]*(?:人民币)?[ \t]*" + _CN_AMT
    + r"[^。；;\n]{0,12}?[（(]?[ \t]*小写[ \t]*[)）]?[ \t]*[:：]?[ \t]*(?:人民币|RMB|￥|¥)?[ \t]*"
      r"([\d,，]+(?:\.\d+)?)"
)


def extract_upper_pairs(text: str) -> list[dict]:
    """抽取「小写金额 ↔ 大写金额」配对（同一处出现），供执行器比对大小写是否一致。

    只有**成对出现**才算证据：只看到大写或只看到小写都不做判断（不猜、不跨句配对）。
    """
    if not text:
        return []
    pairs: list[dict] = []
    for m in _PAIR_LOWER_FIRST.finditer(text):
        raw = _num(m.group(1))
        if raw is None:
            continue
        lower = raw * 10_000 if m.group(2) == "万元" else raw
        upper = parse_chinese_amount(m.group(3) or m.group(4))
        if upper is not None:
            pairs.append({"lower": lower, "upper": upper})
    for m in _PAIR_UPPER_FIRST.finditer(text):
        upper = parse_chinese_amount(m.group(1))
        lower = _num(m.group(2))
        if upper is not None and lower is not None:
            pairs.append({"lower": lower, "upper": upper})
    seen: set[tuple[float, float]] = set()
    out: list[dict] = []
    for p in pairs:
        key = (p["lower"], p["upper"])
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _labeled_amounts(text: str, labels: str) -> list[dict]:
    """找「标签 + 有限间隔 + 金额」，返回 [{label, value, currency, start}]（纯代码，认不出不猜）。

    totals 一致性与正文 gross_amount 抽取共用本函数，保证标签清单与过滤口径只有一份。
    """
    out: list[dict] = []
    for m in re.finditer(r"(" + labels + r")" + _LABEL_GAP + _AMOUNT_NUM, text):
        gap = text[m.end(1):m.start(2)]
        tail = text[m.end():m.end() + 30]
        # 付款时限和多金额列均不能作为单一合同总额。
        if re.search(r"支付|付款|签订|收到|发票|违约|赔偿", gap):
            continue
        if re.match(r"[\s_]*(?:个)?(?:工作日|日|天|个月|月|年)", tail):
            continue
        if re.match(r"\s*\|\s*(?:[¥￥]|人民币)?\s*[\d,，]+(?:\.\d+)?", tail):
            continue
        value = _num(m.group(2))
        if value is None:
            continue
        if m.group(3) == "万元":
            value *= 10_000
        # 标签后面**紧挨着**又是一串金额（PDF 把表格拍平成一行：合同总金额//未税 税额 合计）
        # → 这不是一个独立的总额口径，跳过，免得把「未税」当成「总额」去比对。
        # 只认「数字/币种/斜杠/空格/元」这类紧邻形态；隔了句号或中文就不算（避免误跳正常合同）。
        if _TAIL_AMOUNT.match(text[m.end():m.end() + 16]):
            continue
        ctx = text[max(0, m.start() - 8):m.start()]
        # 上一字段的数值/句界已结束其口径，不能把“税额：90元 价税合计”整体当成税额标签。
        ctx = re.split(r"[\d。，；;\n]", ctx)[-1]
        # 「不含税总金额」「总金额（未税）」这类不是合同总额口径，跳过不参与比对
        if any(k in ctx + m.group(0) for k in _TOTAL_TAXISH):
            continue
        out.append({
            "label": m.group(1), "value": value, "start": m.start(),
            # 币种看标签后 12 字窗口（含数字本身），认不出为 None
            "currency": _currency_in(m.group(0) + text[m.end():m.end() + 12]),
        })
    return out


def extract_amount_consistency(text: str) -> tuple[list[dict], list[dict]]:
    """抽取「大小写配对」与「带标签的合计/小计金额」，供确定性执行器比对。

    纯代码取值（不调大模型）；解析不出就不给值，绝不猜。
    返回 ``(upper_pairs, totals)``：
    - upper_pairs：``[{lower, upper}]``，同一处「小写（大写：…）」配对；
    - totals：``[{label, value, kind, currency}]``，kind 为 grand/subtotal。
    """
    if not text:
        return [], []
    pairs = extract_upper_pairs(text)

    totals: list[dict] = []
    for labels, kind in ((_GRAND_LABELS, "grand"), (_SUBTOTAL_LABELS, "subtotal")):
        for t in _labeled_amounts(text, labels):
            totals.append({"label": t["label"], "value": t["value"], "kind": kind,
                           "currency": t["currency"]})
    return pairs, totals


def attach_amount_consistency(at: AmountTable | None, full_text: str) -> AmountTable | None:
    """把一致性事实挂到金额表上（两套抽取路径共用，保证 LLM/正则路径口径一致）。"""
    pairs, totals = extract_amount_consistency(full_text)
    declared_ccy = extract_declared_currency(full_text)
    if at is None and not pairs and not totals and declared_ccy is None:
        return None
    at = at or AmountTable(source="prose")
    at.upper_pairs = pairs
    at.totals = totals
    at.currency_declared = declared_ccy
    return at


# ---------- 主体 ----------
def _clean_party_name(raw_name: str | None) -> str | None:
    if not raw_name:
        return None
    s = normalize_cjk_radicals(raw_name)
    s = re.sub(r"[（(]\s*(?:以下\s*简称|简称)[^）)]*[）)]", "", s)
    s = strip_party_summary_tail(s)
    # 表格行拍平后的残余竖线边界不能混进主体名
    s = s.strip().strip("|").strip().rstrip("，,；;。：: ")
    return s or None


# 主体名正向校验：组织后缀 / 个人姓名格式。黑名单（_INVALID_PARTY_PAT）只作补充。
_ORG_SUFFIX = (
    "有限责任公司", "股份有限公司", "有限公司", "公司", "集团", "研究院", "研究所", "研究中心", "中心", "事务所",
    "银行", "分行", "支行", "大学", "学院", "学校", "医院", "委员会", "协会", "合作社", "商会", "基金会",
    "工作室", "商行", "经营部", "门市部", "分部", "办事处", "厂", "局", "所", "站", "院", "社", "店",
    "有限合伙", "普通合伙", "特殊普通合伙", "合伙企业", "个体工商户", "农场",
)
# 常见姓氏（个人当事人：2-4 个汉字且首字为姓氏）。覆盖面够用即可——认不出的个人名交给 LLM/表格路径。
_SURNAMES = set(
    "王李张刘陈杨黄赵吴周徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾萧田董袁潘于蒋蔡余杜叶程苏魏吕丁任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦付方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
) | {"欧阳", "司马", "上官", "诸葛", "慕容", "令狐", "东方", "皇甫"}
# 字段名/角色名/条款动词：出现即说明这行不是主体名（跨行把「地址」「乙方」当名字的真实回归）
_NON_NAME_EXACT = {
    "地址", "住所", "电话", "联系电话", "联系方式", "传真", "邮编", "邮箱", "法定代表人", "负责人", "代表",
    "经办人", "委托代理人", "开户行", "开户银行", "账号", "帐号", "账户", "银行账号", "税号", "纳税人识别号",
    "统一社会信用代码", "名称", "全称", *_PARTY_LABELS,
}
_VERB_PHRASE = re.compile(r"负责|提供|应当|按照|根据|承担|履行|支付|交付|收取|享有|有权|不得|同意|委托|授权|以下|如下")


def _is_plausible_party_name(name: str) -> bool:
    """正向校验：像一个组织名或个人姓名才接受；条款叙述、字段名、跨行误抽一律拒绝。"""
    n = re.sub(r"\s+", "", name or "")
    if not n or n in _NON_NAME_EXACT or ":" in n or "：" in n:
        return False
    if re.search(r"[A-Za-z]{3,}", n):
        return True   # 涉外/拼音主体由 _is_invalid_party_name 的长度与黑名单把关
    if _VERB_PHRASE.search(n):
        return False
    # 去掉尾部括注（「某某有限公司（以下简称“X”）」「某某有限公司（北京分公司）」）再看后缀
    core = re.sub(r"[（(][^）)]*[）)]$", "", n)
    if any(core.endswith(suf) or suf in core for suf in _ORG_SUFFIX if len(suf) >= 2):
        return len(n) <= 45
    if core.endswith(_ORG_SUFFIX) and len(core) >= 3:
        return True
    return bool(re.fullmatch(r"[一-鿿]{2,4}", core)) and (core[0] in _SURNAMES or core[:2] in _SURNAMES)


_PARTY_FIELD_CUT = re.compile(
    r"[ \t　]+(?=(?:地址|住所|法定代表人|经办人|委托代理人|统一社会信用代码|纳税人识别号|"
    r"联系电话|电话|开户行|开户银行|账号|帐号|签订时间|签订日期|签署时间|签署日期|签订地点|签署地点|"
    r"(?:" + _PARTY_ROLE_PAT + r")(?:[（(][^）)\n]{0,20}[）)])?)[ \t]*[：:])"
)
_SEP = r"(?:[：:][ \t　]*|[ \t　]+)"   # 字段名与取值之间：冒号（可带水平空白）或空白；不跨行
_ATTR_LABEL_PAT = re.compile(
    r"(统一社会信用代码|纳税人识别号|税号|地址|住所|法定代表人|经办人|委托代理人|"
    r"开户银行|开户行|银行账号|账号|帐号|账户|联系电话|电话|联系方式)[ \t]*[：:]"
)
_TAX_ID_VAL = re.compile(r"([0-9A-HJ-NPQRTUWXY][0-9A-HJ-NPQRTUWXY ]{14,22}[0-9A-HJ-NPQRTUWXY])")
_ACCOUNT_VAL = re.compile(r"([0-9][0-9 \-]{5,29}[0-9])")


def _party_name_from_label(raw: str, text: str, value_end: int) -> str | None:
    """标签行取值 → 主体名。值先去简称括注、截到字段名/逗号，必须通过正向校验；
    冒号后为空时向下看一行，下一行同样要通过正向校验才采用。表格行只取本格或紧邻右格（「买方： | 公司名」）。"""
    # 表格里标签与取值分在相邻两格时，冒号后的水平空白已吃掉「 | 」前的空格，raw 以「| 」开头；
    # 只剥一格分隔线再截到下一个「|」，空值格（「|  | 卖方：…」）截成空串，不会越格误抓。
    cell = re.sub(r"^\|[ \t　]*", "", (raw or "").lstrip()).split("|")[0]
    val = _clean_party_name(_PARTY_FIELD_CUT.split(cell)[0])
    if val:
        val = re.split(r"[，,]", val)[0].strip() or None
    if val:
        return val if _is_plausible_party_name(val) else None
    nxt = re.match(r"[ \t　]*\r?\n[ \t　]*([^\n；;。]+)", text[value_end:])
    if nxt:
        cand = _clean_party_name(_PARTY_FIELD_CUT.split(nxt.group(1).split(" | ")[0])[0])
        if cand:
            cand = re.split(r"[，,]", cand)[0].strip()
            if cand and _is_plausible_party_name(cand):
                return cand
    return None


def _clean_attr_val(kind: str, raw: str) -> str | None:
    v = (raw or "").strip().rstrip("，,；;。：: ")
    if not v:
        return None
    if kind in ("统一社会信用代码", "纳税人识别号", "税号"):
        m = _TAX_ID_VAL.search(v)
        return re.sub(r"\s+", "", m.group(1)) if m else None
    if kind in ("账号", "帐号", "银行账号", "账户"):
        m = _ACCOUNT_VAL.search(v)
        return re.sub(r"[\s\-]+", "", m.group(1)) if m else None
    if kind in ("联系电话", "电话", "联系方式"):
        m = re.search(r"([0-9][0-9\-]{5,19})", v)
        return m.group(1) if m else None
    return v


def _assign_attr(p: PartyInfo, label: str, val: str | None) -> None:
    if not val:
        return
    if label in ("统一社会信用代码", "纳税人识别号", "税号") and not p.tax_id:
        p.tax_id = val
    elif label in ("地址", "住所") and not p.address:
        p.address = val
    elif label == "法定代表人" and not p.legal_rep:
        p.legal_rep = val
    elif label in ("经办人", "委托代理人") and not p.handler:
        p.handler = val
    elif label in ("开户行", "开户银行") and not p.bank:
        p.bank = val
    elif label in ("账号", "帐号", "银行账号", "账户") and not p.account:
        p.account = val
    elif label in ("联系电话", "电话", "联系方式") and not p.contact:
        p.contact = val


def _attr_key(v: str) -> str:
    return re.sub(r"[\s\-]+", "", v)


def _parallel_table_block(lines: list[str], i: int, hdr_re, out: list[PartyInfo]) -> int:
    """签署栏是表格（扫描件版面还原成「卖方：A | 买方：B」）：每一格按列归属，一格里可以有好几个字段。

    公章遮住的格子是空的，但列位置还在，不会把买方的经办人、账号记到卖方名下。返回下一行下标。"""
    cols: dict[int, PartyInfo] = {}
    for ci, cell in enumerate(table_cells(lines[i])):
        m = hdr_re.match(cell)
        if not m:
            continue
        name = _clean_party_name(_PARTY_FIELD_CUT.split(cell[m.end():])[0])
        if name and _is_plausible_party_name(name):
            cols[ci] = PartyInfo(role=re.sub(r"\s+", "", m.group(1)), name=name)
    if len(cols) < 2:
        return i + 1
    out.extend(cols.values())
    i += 1
    while i < len(lines) and is_table_row(lines[i]):
        cells = table_cells(lines[i])
        if sum(1 for c in cells if hdr_re.match(c)) >= 2:
            break                   # 下一组主体（集采合同四列一组）
        for ci, cell in enumerate(cells):
            party = cols.get(ci)
            if party is None:
                continue
            hits = list(_ATTR_LABEL_PAT.finditer(cell))
            for ai, am in enumerate(hits):
                end = hits[ai + 1].start() if ai + 1 < len(hits) else len(cell)
                _assign_attr(party, am.group(1), _clean_attr_val(am.group(1), cell[am.end():end]))
        i += 1
    return i


def _extract_parallel_party_blocks(text: str, ambiguous: set[str] | None = None) -> list[PartyInfo]:
    """抽取扫描件签署栏「卖方：A  买方：B」并排多列主体与逐行左/右对齐属性。

    ``ambiguous``：传入时收集「同一标签数少于列数」的取值（公章遮住一侧，剩下的值分不出属于哪一列）。"""
    lines = text.splitlines()
    hdr_re = re.compile(
        rf"({_PARTY_ROLE_PAT})(?:[（(][^）)\n]{{0,20}}[）)])?[ \t　]*[:：][ \t　]*"
    )
    out: list[PartyInfo] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if is_table_row(line):
            i = _parallel_table_block(lines, i, hdr_re, out)
            continue
        role_matches = list(hdr_re.finditer(line))
        if len(role_matches) < 2:
            i += 1
            continue
        cols: list[PartyInfo] = []
        for rm_idx, rm in enumerate(role_matches):
            seg_end = role_matches[rm_idx + 1].start() if rm_idx + 1 < len(role_matches) else len(line)
            raw_val = line[rm.end(1):seg_end]
            raw_val = re.sub(r"^(?:[（(][^）)\n]{0,20}[）)])?[ \t　]*[:：][ \t　]*", "", raw_val)
            name = _clean_party_name(_PARTY_FIELD_CUT.split(raw_val)[0])
            if name and _is_plausible_party_name(name):
                cols.append(PartyInfo(role=re.sub(r"\s+", "", rm.group(1)), name=name))
        if len(cols) < 2:
            i += 1
            continue
        out.extend(cols)
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if not nxt or nxt.startswith("注") or len(list(hdr_re.finditer(nxt))) >= 2:
                break
            attr_hits = list(_ATTR_LABEL_PAT.finditer(nxt))
            if not attr_hits:
                i += 1
                continue
            by_label: list[tuple[str, str]] = []
            for ai, am in enumerate(attr_hits):
                end = attr_hits[ai + 1].start() if ai + 1 < len(attr_hits) else len(nxt)
                by_label.append((am.group(1), nxt[am.end():end].strip()))
            same_counts: dict[str, int] = {}
            for lbl, _ in by_label:
                same_counts[lbl] = same_counts.get(lbl, 0) + 1
            seen_idx: dict[str, int] = {}
            for lbl, raw_v in by_label:
                cidx = seen_idx.get(lbl, 0)
                seen_idx[lbl] = cidx + 1
                if same_counts[lbl] == len(cols) and cidx < len(cols):
                    _assign_attr(cols[cidx], lbl, _clean_attr_val(lbl, raw_v))
                elif ambiguous is not None and (v := _clean_attr_val(lbl, raw_v)):
                    ambiguous.add(_attr_key(v))
            i += 1
    return out


def extract_parties(text: str) -> list[PartyInfo]:
    # 标签必须在行首或紧跟 ；;。 之后（同一行「甲方：A公司；乙方：B公司」）；
    # 冒号后只容水平空白、取值止于换行或 ；;。——不跨行，否则「甲方：⏎地址：…」会把下一行当主体名。
    label_re = re.compile(
        r"(?:^|[；;。])[ \t　]*(" + _PARTY_ROLE_PAT + r")(?:[（(][^）)\n]{0,20}[）)])?[ \t　]*[:：][ \t　]*([^\n；;。]*)",
        re.M,
    )
    matches = list(label_re.finditer(text))
    multi_role_re = re.compile(
        rf"({_PARTY_ROLE_PAT})(?:[（(][^）)\n]{{0,20}}[）)])?[ \t　]*[:：]"
    )
    parties: list[PartyInfo] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else min(len(text), m.end() + 300)
        window = text[start:end]
        role = re.sub(r"\s+", "", m.group(1))
        name = _party_name_from_label(m.group(2), text, m.end())
        if name is None:
            continue
        line_end = text.find("\n", m.end())
        header_line = text[text.rfind("\n", 0, start) + 1: line_end if line_end >= 0 else len(text)]
        if len(multi_role_re.findall(header_line)) >= 2:
            # 签署栏「卖方：A 买方：B」并排时，下面各行左右两列混在一起：公章遮住一侧后，
            # 只剩的那一侧值会被顺序窗口错记到首列主体。属性只认 _extract_parallel_party_blocks
            # 的列对齐结果，这里只取主体名。
            window = header_line
        def _attr(pat: str) -> str | None:
            raw = _search(pat, window)
            return _PARTY_FIELD_CUT.split(raw)[0].strip() or None if raw else None

        parties.append(PartyInfo(
            role=role,
            name=name,
            tax_id=_search(r"(?:统一社会信用代码|纳税人识别号|税号)[：:\s]*([0-9A-Z]{15,20})", window),
            address=_attr(r"(?:地址|住所)" + _SEP + r"([^\n]+)"),
            legal_rep=_attr(r"法定代表人" + _SEP + r"([^\n，,；;]+)"),
            handler=_attr(r"(?:经办人|委托代理人)" + _SEP + r"([^\n，,；;]+)"),
            bank=_attr(r"(?:开户行|开户银行)" + _SEP + r"([^\n，,；;]+)"),
            account=_search(r"(?:账号|帐号|银行账号|账户)[：:\s]*([0-9][0-9 \-]{5,29}[0-9])", window),
            contact=_search(r"(?:联系电话|电话|联系方式)[：:\s]*([0-9\-]{6,20})", window),
        ))
    parallel = _extract_parallel_party_blocks(text)
    return _dedupe_parties(parties + parallel) or _extract_en_parties(text)


def extract_parties_from_tables(tables: list[list[list[str]]] | None) -> list[PartyInfo]:
    """从表格（含北森式 4 列并排甲乙方表格或 2 列键值表）提取当事人信息。"""
    if not tables:
        return []
    out: list[PartyInfo] = []
    role_set = set(_PARTY_LABELS)
    for tbl in tables:
        slot_parties: dict[int, PartyInfo] = {}
        for row in tbl or []:
            cells = [(c or "").strip() for c in row]
            for ci in range(0, len(cells) - 1, 2):
                k_raw, val = cells[ci], cells[ci + 1].strip()
                if re.search(r"[：:][ \t　]*\S", k_raw):
                    # 「卖方：A ｜ 买方：B」每格自带取值，不是「标签 ｜ 取值」；按列归属交给 _extract_parallel_party_blocks
                    continue
                k = re.sub(r"[：:\s（）()]", "", k_raw)
                if not k or not val:
                    continue
                matched_role = next((r for r in role_set if k == r or k.startswith(r)), None)
                if matched_role and not _is_invalid_party_name(val):
                    p = PartyInfo(role=matched_role, name=_clean_party_name(val))
                    slot_parties[ci] = p
                    out.append(p)
                elif ci in slot_parties:
                    p = slot_parties[ci]
                    if any(x in k for x in ("统一社会信用代码", "纳税人识别号", "税号")) and not p.tax_id:
                        p.tax_id = val
                    elif any(x in k for x in ("地址", "住所")) and not p.address:
                        p.address = val
                    elif "法定代表人" in k and not p.legal_rep:
                        p.legal_rep = val
                    elif any(x in k for x in ("经办人", "委托代理人")) and not p.handler:
                        p.handler = val
                    elif any(x in k for x in ("开户行", "开户银行")) and not p.bank:
                        p.bank = val
                    elif any(x in k for x in ("账号", "帐号", "银行账号", "账户")) and not p.account:
                        p.account = val
                    elif any(x in k for x in ("电话", "联系电话", "联系方式")) and not p.contact:
                        p.contact = val
    return _dedupe_parties(out)


_INVALID_PARTY_PAT = re.compile(
    r"(?:乙方为甲方|甲方为乙方|向乙方|向甲方|收到|支付|汇入|账户|人民币|费用|发票|"
    r"工具|应用|落地|违约|本合同|本协议|盖章|签字|签章|日期|生效|提供.*服务)"
)


def _is_invalid_party_name(name: str) -> bool:
    """主体名明显无效（正则误抽）：邮箱、URL、纯数字/电话、单字、条款长句——这些不是公司主体名。"""
    name = name.strip()
    if "@" in name or "://" in name:
        return True
    if re.sub(r"[\s：:]", "", name) in _NON_NAME_EXACT:   # 「地 址」「乙方」这类字段名/角色名不是主体名
        return True
    if len(name) < 2 or len(name) > 45:
        return True
    if any(p in name for p in ("。", "；", "！", "？")):
        return True
    if _INVALID_PARTY_PAT.search(name):
        return True
    if re.fullmatch(r"[\d\-\s()（）.．]+", name):
        return True
    return False


def _fill_empty_fields(dst: PartyInfo, src: PartyInfo) -> None:
    """把 src 的非空字段填进 dst 的空字段（不覆盖 dst 已有值）。"""
    for fld in _PARTY_FIELDS:
        if getattr(dst, fld, None) is None and getattr(src, fld, None) is not None:
            setattr(dst, fld, getattr(src, fld))


_ORG_SUFFIX_RE = re.compile(r"(?:股份|责任)?有限公(?:司)?$|股份公司$|公司$")


def _same_role_ocr_dup(a: PartyInfo, b: PartyInfo) -> bool:
    """同角色且名称高度相似：扫描件盖章页常把抬头已完整抽出的公司名漏字/认错一两字
    （「重庆云禾浩晟商贸有限公司」→「重云禾浩贸有限公司」）；剥离通用公司后缀后核心名仍高度一致才合并，
    避免把同角色的兄弟子公司（「示例制造东区有限公司」与「示例制造西区有限公司」）误并。"""
    ra, rb = _norm_role(a.role), _norm_role(b.role)
    if not ra or ra != rb:
        return False
    na, nb = _norm_company(a.name), _norm_company(b.name)
    if not na or not nb or na == nb or SequenceMatcher(None, na, nb).ratio() < 0.8:
        return False
    ca, cb = _ORG_SUFFIX_RE.sub("", na), _ORG_SUFFIX_RE.sub("", nb)
    return len(ca) >= 4 and len(cb) >= 4 and SequenceMatcher(None, ca, cb).ratio() >= 0.75


def _dedupe_parties(parties: list[PartyInfo]) -> list[PartyInfo]:
    """清洗主体（gap A）：丢弃无效名（邮箱/电话误抽），按公司名去重并合并字段。
    真实合同里“甲方/乙方”在抬头/签署页/联系块重复出现，正则会抽出重复 + 把联系人邮箱当主体名。"""
    out: dict[str, PartyInfo] = {}
    for p in parties:
        nm = _clean_party_name(p.name) or ""
        if not nm or _is_invalid_party_name(nm):
            continue
        p.name = nm
        if nm in out:
            _fill_empty_fields(out[nm], p)
            continue
        dup = next((existing for existing in out.values() if _same_role_ocr_dup(existing, p)), None)
        if dup is not None:
            _fill_empty_fields(dup, p)
        else:
            out[nm] = p
    return list(out.values())


# ---------- 价税 ----------
_AMOUNT_HEADERS = {
    "unit_price": ["含税单价", "单价"],
    "qty": ["数量"],
    "net_amount": ["未税金额", "不含税金额", "不含税价", "未税"],
    "tax_amount": ["税额", "增值税额"],
    "gross_amount": ["价税合计", "含税总价", "含税金额", "含税总金额", "合计金额", "总金额", "总价", "合计"],
    "tax_rate": ["税率"],
}


def _amount_field_for_header(header: str) -> str | None:
    """表头 → 字段。**顺序敏感**：先认「不含税/未税」，否则「不含税金额」会被
    「含税金额」当成合计列（真实 bug：北森合同净额被读成价税合计）。"""
    h = (header or "").replace(" ", "").replace("\n", "")
    if not h:
        return None
    if any(k in h for k in ("不含税", "未税")):
        return "net_amount"
    if "税率" in h:
        return "tax_rate"
    if "税额" in h:
        return "tax_amount"
    if "单价" in h:
        return "unit_price"
    if "数量" in h:
        return "qty"
    if any(k in h for k in ("价税合计", "含税总价", "含税金额", "含税总金额", "合计金额",
                            "总金额", "总价", "合计")):
        return "gross_amount"
    return None


def _rate(val: str | None) -> float | None:
    n = _num(val)
    if n is None:
        return None
    return n / 100 if n > 1 else n


def extract_amounts_from_tables(tables: list[list[list[str]]]) -> AmountTable | None:
    for tbl in tables:
        if not tbl:
            continue
        header = tbl[0]
        colmap: dict[str, int] = {}
        for ci, h in enumerate(header):
            field = _amount_field_for_header(h)
            if field and field not in colmap:
                colmap[field] = ci
        if "gross_amount" in colmap or ("net_amount" in colmap and "tax_amount" in colmap):
            rows = tbl[1:]
            # 优先「合计/总金额/总计」那一行；没有就取最后一行（价税表通常合计在末尾）
            row = next((r for r in rows if any(any(k in c for k in ("合计", "总金额", "总计"))
                                               for c in r)), rows[-1] if rows else None)
            if not row:
                continue
            at = AmountTable(source="table")
            for field, ci in colmap.items():
                if ci < len(row):
                    if field == "tax_rate":
                        at.tax_rate = _rate(row[ci])
                    else:
                        setattr(at, field, _num(row[ci]))
            # 税率常只写在明细行（合计行的税率列是「/」）：合计行没有就回表内找第一个有效值
            if at.tax_rate is None and "tax_rate" in colmap:
                ci = colmap["tax_rate"]
                for r in rows:
                    v = _rate(r[ci]) if ci < len(r) else None
                    if v is not None:
                        at.tax_rate = v
                        break
            _fill_summary_rows(at, rows)
            at.line_items = _table_line_items(header, colmap, rows)
            return at
    return None


def _fill_summary_rows(at: AmountTable, rows: list[list[str]]) -> None:
    """物料表下方的价税摘要按行标注（「未税金额 | 大写：… | 小写：966.37元」），取该行的小写金额补空。"""
    for r in rows:
        label = re.sub(r"\s+", "", next((c for c in r if (c or "").strip()), ""))
        field = _amount_field_for_header(label)
        if field not in ("net_amount", "tax_amount", "gross_amount") or getattr(at, field) is not None:
            continue
        if _num(label) is not None or len(label) > 8:
            continue
        cells = [c for c in r[1:] if c]
        lower = [c for c in cells if "小写" in c]
        val = _num(lower[0]) if lower else next((n for c in reversed(cells) if (n := _num(c)) is not None), None)
        if val is not None:
            setattr(at, field, val)


def _table_line_items(header: list[str], colmap: dict[str, int], rows: list[list[str]]) -> list[PriceTaxLine]:
    """标的物明细行：单价列表头写明含税时，逐行取数量、含税单价、含税总价，供逐行与合计勾稽。
    单价或总价按万元计时两列口径不同，不做逐行相乘。"""
    if not all(k in colmap for k in ("unit_price", "qty", "gross_amount")) or "含税" not in header[colmap["unit_price"]]:
        return []
    if any("万" in header[colmap[k]] for k in ("unit_price", "gross_amount")):
        return []
    items = []
    for r in rows:
        vals = [_num(r[colmap[k]]) if colmap[k] < len(r) else None for k in ("unit_price", "qty", "gross_amount")]
        if None not in vals:
            items.append(PriceTaxLine(unit_price=vals[0], qty=vals[1], gross_amount=vals[2]))
    return items


def _extract_prose_component_amount(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    if not m:
        return None
    val = _num(m.group(1))
    if val is None:
        return None
    return val * 10_000 if m.lastindex and m.lastindex >= 2 and m.group(2) == "万元" else val


def extract_amounts_from_prose(text: str) -> AmountTable | None:
    at = AmountTable(source="prose")
    at.unit_price = _num(_search(r"含税单价[：:\s]*￥?([\d,\.]+)", text))
    at.qty = _num(_search(r"数量[：:\s]*([\d,\.]+)", text))
    _num_after_label = (
        r"(?:[：:\s]+(?:[（(]?\s*大写\s*[)）]?[：:\s]*[^。\n\d]{0,40}?[（(]?\s*小写\s*[)）]?[：:\s]*)?)?"
        r"(?:人民币|RMB|￥|¥)?[ \t]*([\d,，]+(?:\.\d+)?)[ \t]*(万元|元)?"
    )
    at.net_amount = _extract_prose_component_amount(
        r"(?:未税金额|不含税金额|不含税价)" + _num_after_label, text
    )
    at.tax_amount = _extract_prose_component_amount(
        r"(?<![不未含免])(?:税额|增值税额)" + _num_after_label, text
    )
    # 总额：与 totals 共用同一份标签清单与连接词间隔（为/是/人民币/（含税）等），第一处命中为准
    labeled = _labeled_amounts(text, _GROSS_LABELS)
    at.gross_amount = labeled[0]["value"] if labeled else None
    if at.gross_amount is None:
        # 常见写法「价税合计（大写）：柒仟伍佰元整（小写）：￥7,800.00」——上面间隔已能跨过大写取到小写；
        # 只写「（小写）」不带标签的兜底
        at.gross_amount = _num(_search(
            r"[（(]\s*小写\s*[)）]\s*[:：]?\s*(?:人民币|￥|¥)?\s*([\d,，]+(?:\.\d+)?)(?![\d.,，]*\s*[%％])", text))
    tax_m = re.search(
        r"(?:税率为?|增值税率)[：:\s]*([\d\.]+)\s*%|含\s*([\d\.]+)\s*%\s*(?:的)?(?:增值税|税率)",
        text,
    )
    at.tax_rate = _rate(tax_m.group(1) or tax_m.group(2)) if tax_m else None
    # 中文大写兜底（1.2）：「价税合计（大写）壹佰壹拾叁万元整」——标签后无小写数字时取大写，
    # 只补 gross_amount（大写通常只出现在合计行）；大写值与小写值冲突时以小写为准（不覆盖）。
    if at.gross_amount is None:
        # 括号/「大写」引出：价税合计（大写）壹佰壹拾叁万元整
        m = _search(_GROSS_LABELS + r"[^。\n]{0,20}?(?:大写|[（(])[^。\n]{0,8}?" + _CN_AMT, text)
        at.gross_amount = parse_chinese_amount(m)
    if at.gross_amount is None:
        # 「合同总金额为人民币壹佰壹拾叁万元整」：连接词「为/是/：」直接引出大写。必须以「元/圆」收尾，
        # 免得「合同总金额为一定比例」里的「一」被当成 1 元。
        m = _search(_GROSS_LABELS + r"[^。；;\n\d]{0,12}?(?:为|是|：|:)[ \t]*(?:人民币)?[ \t]*"
                    r"([零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟]+[ \t]*[元圆])", text)
        at.gross_amount = parse_chinese_amount(m)
    if any(v is not None for v in (at.unit_price, at.net_amount, at.tax_amount, at.gross_amount)):
        return at
    return None


_OCR_PRICE_REQUIRED = ("unit_price", "qty", "net_amount", "tax_amount", "gross_amount")


def _ocr_header_fields(line: str) -> list[str]:
    """识别一行 OCR 表头中的价税列，重叠别名（如“含税单价”/“单价”）只取最长项。"""
    hits: list[tuple[int, int, str]] = []
    for field, labels in _AMOUNT_HEADERS.items():
        found: tuple[int, int] | None = None
        for label in sorted(labels, key=len, reverse=True):
            pos = line.find(label)
            if pos >= 0:
                found = (pos, len(label))
                break
        if found is not None:
            hits.append((found[0], found[1], field))
    hits.sort()
    fields: list[str] = []
    occupied: list[tuple[int, int]] = []
    for start, length, field in hits:
        if any(start < end and start + length > begin for begin, end in occupied):
            continue
        occupied.append((start, start + length))
        fields.append(field)
    return fields


def _ocr_numbers(line: str) -> list[str]:
    """OCR 表格行中的数值单元格；仅认阿拉伯数字，模糊字符不擅自纠正。"""
    return re.findall(r"(?<![\d.])-?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:\.\d+)?\s*%?", line)


def _ocr_line(fields: list[str], values: list[str]) -> PriceTaxLine | None:
    if len(fields) != len(values):
        return None
    item = PriceTaxLine()
    for field, value in zip(fields, values):
        parsed = _rate(value) if field == "tax_rate" else _num(value)
        setattr(item, field, parsed)
    return item if all(getattr(item, field) is not None for field in _OCR_PRICE_REQUIRED) else None


def extract_amounts_from_ocr_table(pages: list[str]) -> AmountTable | None:
    """从扫描 PDF OCR 的价税/数量表提取可供确定性勾稽的值。

    只接受两种可证明列关系的形式：字段名与数值紧邻的摘要行，或表头后的数值列数严格一致的
    数据行。遇到模糊列、额外数字（规格、型号等）、缺字段时返回 None，由调用方转“需确认”；
    宁可少判也不让 OCR 猜测值进入确定性执行器。
    """
    # 版面还原输出的表格行先拍平成空格分隔：「含税总价合计 | 大写：… | 小写：13300.00元」与旧的逐行 OCR 形态一致
    lines = [plain_row(line.strip()) for page in pages for line in page.splitlines() if line.strip()]
    text = "\n".join(lines)

    # 很多扫描合同的“合计/价税摘要”本身就是「字段：数值」形式。这一形式不依赖列对齐，可信度最高。
    direct = extract_amounts_from_prose(text)
    if direct is not None and all(getattr(direct, field) is not None for field in _OCR_PRICE_REQUIRED):
        direct.source = "ocr-table"
        direct.line_items = [PriceTaxLine(**{field: getattr(direct, field) for field in _AMOUNT_FIELDS})]
        return direct

    for index, header in enumerate(lines):
        fields = _ocr_header_fields(header)
        if not all(field in fields for field in _OCR_PRICE_REQUIRED):
            continue
        rows: list[PriceTaxLine] = []
        # 表头后的连续数据行才属于该表；最多看 8 行，避免跨到下一段正文误配。
        for row in lines[index + 1:index + 9]:
            values = _ocr_numbers(row)
            if not values:
                if rows:
                    break
                continue
            if "合计" in row:
                break  # 有明细时用明细逐行勾稽；总计行列数往往不同，不能混配。
            item = _ocr_line(fields, values)
            if item is None:
                # 出现疑似数据行但列数/字段不可靠：整张表不用，不能静默跳过其中一行。
                rows = []
                break
            rows.append(item)
        if not rows:
            continue
        out = AmountTable(
            net_amount=sum(item.net_amount or 0 for item in rows),
            tax_amount=sum(item.tax_amount or 0 for item in rows),
            gross_amount=sum(item.gross_amount or 0 for item in rows),
            source="ocr-table",
            line_items=rows,
        )
        if len(rows) == 1:
            out.unit_price, out.qty = rows[0].unit_price, rows[0].qty
        rates = {item.tax_rate for item in rows}
        if len(rates) == 1:
            out.tax_rate = rates.pop()
        return out

    # 无统一表头的扫描件标的物表：仅当摘要三要素（未税+税额≈含税合计）严格闭合，
    # 且（无单价表头，或每条序号行均满足 单价×数量≈总价 且加总≈含税合计）时采用，绝不猜测。
    if (
        direct is not None
        and None not in (direct.net_amount, direct.tax_amount, direct.gross_amount)
        and abs(direct.net_amount + direct.tax_amount - direct.gross_amount) <= 0.05
    ):
        if has_ocr_item_table_header(text):
            rows = recover_ocr_procurement_rows(text, expected_gross=Decimal(str(direct.gross_amount)))
            if not rows:
                return None
            direct.line_items = [
                PriceTaxLine(
                    unit_price=float(r["gross_unit_price"]),
                    qty=float(r["quantity"]),
                    gross_amount=float(r["line_gross_amount"]),
                    tax_rate=direct.tax_rate,
                )
                for r in rows
            ]
            if len(direct.line_items) == 1:
                direct.unit_price = direct.line_items[0].unit_price
                direct.qty = direct.line_items[0].qty
        direct.source = "ocr-table"
        return direct
    return None
# ---------- 税率调整条款（三态） ----------
# untaxed_fixed：税率调整时未税价不变 / 含税价按新税率相应调整（内规要求的写法）
# taxed_fixed：含税价（或笼统“价格”）不因税率调整而变——与内规要求相悖
# unspecified：没写，或一句话里两种读法并存/只写“相应调整”这类说不清的（歧义不猜）
_P = r"[^。；;\n]"
_RA_ADJ_WORD = re.compile(r"调整|变化|变更|变动|调高|调低|上调|下调|提高|降低")
_UNTAXED_PRICE = r"(?:未税|不含税)(?:价格?|单价|金额|总价|价款)?"
_UNTAXED_PATS = [
    re.compile(_UNTAXED_PRICE + _P + r"{0,8}?(?:保持不变|不变|不作调整|不予调整|不调整|固定)"),
    re.compile(_UNTAXED_PRICE + _P + r"{0,6}?不(?:因|随|受)" + _P + r"{0,12}?税率"),
    re.compile(r"(?<!不)按" + _P + r"{0,8}?(?:新|调整后|最新|届时|当时)" + _P + r"{0,4}?税率"),
    # 「含税价…相应调整」：间隔里不许出现「不」，否则「含税价不因税率调整而调整」会被误当成随税率调整
    re.compile(r"含税(?:价格?|单价|总价|金额|价款)[^。；;\n不]{0,10}?(?:相应|同步|随之|据此)?调整"),
]
_TAXED_PATS = [
    re.compile(r"(?:价格|总价|单价|金额|价款)" + _P + r"{0,15}?不(?:因|随|受|会因|会随)" + _P + r"{0,15}?税率"),
    re.compile(r"不(?:因|随|受)" + _P + r"{0,8}?税率" + _P + r"{0,12}?(?:调整|变化|变更|变动)"),
    re.compile(r"税率" + _P + r"{0,20}?(?:调整|变化|变更|变动)" + _P + r"{0,15}?(?:价格|总价|单价|含税价格?|价款|合同金额)"
               + _P + r"{0,6}?(?:保持不变|维持不变|不变|不作调整|不予调整|不调整|不再调整)"),
    re.compile(r"含税(?:价格?|单价|总价|金额|价款)" + _P + r"{0,8}?(?:保持不变|不变|固定|不作调整|不予调整|不调整)"),
]


def extract_rate_adjust_mode(text: str) -> str:
    """税率调整条款三态（纯代码）：逐句判断，整份文本里两种读法并存则按歧义处理。"""
    modes: set[str] = set()
    for sent in re.split(r"[。；;\n]", text or ""):
        if not any(word in sent for word in ("税率", "税收政策")) or not _RA_ADJ_WORD.search(sent):
            continue
        blanked = sent
        untaxed = False
        for pat in _UNTAXED_PATS:
            for m in pat.finditer(sent):
                untaxed = True
                blanked = blanked.replace(m.group(0), "　" * len(m.group(0)))
        # 已被「未税价…」认领的片段不再参与含税价不变判断（「不含税价格不因税率调整」属未税口径）
        taxed = any(pat.search(blanked) for pat in _TAXED_PATS)
        if untaxed and not taxed:
            modes.add("untaxed_fixed")
        elif taxed and not untaxed:
            modes.add("taxed_fixed")
        elif untaxed and taxed:
            modes.add("unspecified")
    # 跨句：「若税率调整，……。未税价不变。」税率与未税价不变分在两句
    if not modes and ("税率调整" in text or "税率变化" in text) and ("未税价不变" in text or "不含税价不变" in text):
        modes.add("untaxed_fixed")
    return modes.pop() if len(modes) == 1 else "unspecified"


def _has_rate_adjust(text: str) -> bool:
    """兼容旧调用：是否约定了“税率调整时未税价不变”。"""
    return extract_rate_adjust_mode(text) == "untaxed_fixed"


def _apply_rate_adjust(at: AmountTable, text: str) -> None:
    at.rate_adjust_mode = extract_rate_adjust_mode(text)
    at.has_rate_adjust_clause = at.rate_adjust_mode == "untaxed_fixed"


# ---------- 日期 ----------
_DATE = r"(\d{4})\s*[-/年\.]\s*(\d{1,2})\s*[-/月\.]\s*(\d{1,2})"


def _parse_date(text: str, prefix: str) -> date | None:
    m = re.search(prefix + r"[：:\s]*" + _DATE, text)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _sign_date(text: str, prefix: str) -> date | None:
    """签订日期：标签写法「签订时间：2026年10月15日」优先；集采合同只在开头写
    「由以下各方于2027年01月15日在示例市签署」。"""
    d = _parse_date(text, prefix)
    if d is not None:
        return d
    m = re.search(r"于\s*" + _DATE + r"\s*日?\s*在[^，,。；;\n]{0,30}?(?:签订|签署)", text)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


# ---------- 份数 ----------
_COPY_NUM_PAT = r"[一二三四五六七八九十两壹贰叁肆伍陆柒捌玖拾\d]+"
# 制式合同的份数是下划线填空（「执 壹 份」），扫描件 OCR 常把下划线留成「壹_份」
_BLANK = r"[\s_＿]*"


def extract_copies(text: str) -> CopiesInfo | None:
    total = _search(rf"(?:一式|共计|共){_BLANK}({_COPY_NUM_PAT}){_BLANK}份", text)
    holding = r"(?:持有|留存|执有|保存|执|持|留|存)"
    originals = rf"正本{_BLANK}({_COPY_NUM_PAT}){_BLANK}份[，,、\s]*副本{_BLANK}({_COPY_NUM_PAT}){_BLANK}份"
    per_party = list(re.finditer(
        rf"(甲乙双方|双方|各方)?\s*各\s*(?:{holding})?{_BLANK}({originals}|{_COPY_NUM_PAT}{_BLANK}份)", text))
    each = re.sub(r"[\s_＿]+", "", per_party[0][2]) if per_party else None
    if total is None:
        # 各执正副本是单方份数；仅有明确双方时才乘二。
        for m in re.finditer(originals, text):
            if any(p.start() <= m.start() < p.end() for p in per_party):
                continue
            counts = [_cn2int(m[1]), _cn2int(m[2])]
            if all(n is not None for n in counts):
                total = str(sum(counts))
                break
    if total is None and per_party and per_party[0][1] in ("双方", "甲乙双方"):
        counts = [_cn2int(n) for n in re.findall(rf"({_COPY_NUM_PAT})\s*份", each)]
        if all(n is not None for n in counts):
            total = str(2 * sum(counts))
    if each is None:
        opposite = {"甲方": "乙方", "乙方": "甲方", "买方": "卖方", "卖方": "买方", "需方": "供方", "供方": "需方"}
        holdings = {}
        for m in re.finditer(rf"([甲乙丙丁戊]方|买方|卖方|需方|供方)\s*{holding}{_BLANK}({_COPY_NUM_PAT}){_BLANK}份", text):
            holdings.setdefault(m[1], m[2])
        if len(holdings) >= 2:
            roles, amounts = list(holdings), list(holdings.values())
            bilateral = len(roles) == 2 and opposite.get(roles[0]) == roles[1]
            each = amounts[0] if bilateral and amounts[0] == amounts[1] else "、".join(f"{role}{count}份" for role, count in holdings.items())
            if total is None:
                counts = [_cn2int(value) for value in amounts]
                if all(n is not None for n in counts):
                    total = str(sum(counts))
    # 份数、签署生效条款、补充协议条款各自独立抽取、互不连带：
    # 文本不含「份」不代表没有签署生效条款（纯“签字盖章后生效”的合同）。
    has_sig = (
        ("盖章" in text and ("签字" in text or "签署" in text) and "生效" in text)
        or bool(re.search(r"(?:签字|签署|签章|盖章|加盖[^\n。，]{0,12}章)[^。\n]{0,25}生效", text))
    )
    has_sup = "补充协议" in text and ("同等法律效力" in text or "同等效力" in text)
    if total is None and each is None and not has_sig and not has_sup:
        return None
    return CopiesInfo(
        total_copies=_cn2int(total) if total else None,
        party_copies=(each + "份") if each and not str(each).endswith("份") else each,
        has_signature_clause=has_sig,
        has_supplement_clause=has_sup,
    )


# ---------- 保证金 ----------
def extract_deposit_ratio(text: str) -> float | None:
    m = re.search(r"保证金[^。\n]{0,40}?(\d+(?:\.\d+)?)\s*%", text)
    return float(m.group(1)) / 100 if m else None


# ---------- 正则优先 + LLM 补缺（锁定约定②：只补“值”，判定仍纯代码；涉密走本地 红线2） ----------
_AMOUNT_FIELDS = ("unit_price", "qty", "net_amount", "tax_amount", "gross_amount", "tax_rate")
_PARTY_FIELDS = ("role", "name", "tax_id", "address", "legal_rep", "handler", "bank", "account", "contact")


def _text_window(text: str, head: int = 5000, tail: int = 2500) -> str:
    """长合同取首尾窗口喂 LLM：份数/签署日期常在末尾，纯截前 N 字会漏。"""
    if len(text) <= head + tail:
        return text
    return text[:head] + "\n…（中略）…\n" + text[-tail:]


def _loads_json(raw: str) -> dict:
    """稳健解析 LLM 返回：剥 ``` 围栏、取首尾花括号区间。"""
    s = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    i, j = s.find("{"), s.rfind("}")
    if 0 <= i < j:
        s = s[i : j + 1]
    return json.loads(s)


def _iso_date(v) -> date | None:
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return date.fromisoformat(v.strip()[:10])
    except ValueError:
        return None


def _coerce_num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return _num(v) if isinstance(v, str) else None


def _llm_extract_json(doc_text: str, sensitivity, *, repair_enabled: bool = False) -> tuple[dict, str]:
    """全程 LLM 实时抽取要素“值”（不判定）。经分级路由——涉密/海外敏感只走本地（红线2）。

    指令并入单条 user message（不放 system）：reasoning/Responses 模型对 system 指令处理不一致。
    抽取与判定分离（红线1/锁定约定②）：这里只取“原文值”，绝不勾稽/算术/推断；判定仍由确定性执行器纯代码做。
    repair_enabled：同轮调用附带文本修复点（OCR/错别字），开关见 Settings.text_repair_enabled。
    """
    from app.core.llm import provider_store
    from app.core.llm.router import select_provider

    _, provider = select_provider(sensitivity)  # 守护闸：涉密/海外敏感→合规端点，否则 RoutingViolation
    # 与常法/内规同一脱敏出口（外发启用的外部端点一律全类脱敏；涉密走合规端点不脱敏）。
    # keep_kinds=金额：本调用的输出就是金额数值（net/tax/gross），占位符会让「113万元」等
    # 还原成字符串后数值抽取失真，故金额类保留明文；其余类别（主体/信用代码/账号/联系方式）照常脱敏。
    # 此处尚无 facts，known_entities 为空，主体名由通用正则兜底。
    from app.core.llm.outbound import prepare_outbound
    send_doc, restore_out, _ = prepare_outbound(
        sensitivity, provider, body=doc_text, keep_kinds=("金额",))
    repair_schema = (
        ',"text_repairs":[{"original":"原文中连续出现的准确片段（一字不差）","corrected":"修复后片段",'
        '"reason":"结合上下文的判断依据","kind":"ocr_typo|typo|number|date|other"}]'
    )
    schema = (
        '{"parties":[{"role":"甲方","name":"公司全称","tax_id":"","address":"","legal_rep":"","handler":"","bank":"","account":"","contact":""}],'
        '"amounts":{"unit_price":0,"qty":0,"net_amount":0,"tax_amount":0,"gross_amount":0,"tax_rate":0.13},'
        '"sign_date":"YYYY-MM-DD","expire_date":"YYYY-MM-DD",'
        '"copies":{"total_copies":0,"party_copies":"","has_signature_clause":false,"has_supplement_clause":false},'
        '"deposit_ratio":0.1'
        + (repair_schema if repair_enabled else "")
        + "}"
    )
    repair_rules = ""
    if repair_enabled:
        repair_rules = (
            "5. text_repairs：仅当表述存在**影响原意的文字错误**时修复——OCR 误识别（形近字/多字/漏字）、"
            "明显错别字、标点异常致语义不通。逐处给出 original/corrected/reason/kind："
            "original 必须是原文连续字串、一字不差；corrected 只做**最小改动**修到通顺，"
            "禁止改写合法表述、禁止变更法律术语的通常写法、禁止改动数字位数；"
            "金额/数量/日期/比例中的数字错误 kind 标 number 或 date；没有把握的不列；"
            "超过 20 处时只列最有把握的 20 处。\n"
        )
    prompt = (
        "你是严谨的合同要素抽取器。从下面的合同（含表格内容）中抽取结构化要素的“原文值”。严格规则：\n"
        "1. 只抽取合同中确实出现的原文值，绝不做判定、勾稽、算术或推断；无法确定的字段填 null。\n"
        "2. parties 要**抽全所有签约当事人**（合同通常至少含甲方与乙方双方，逐一列出、不要漏方）；"
        "每方只填其单位/公司全称（如“示例组织股份有限公司”），并配套抽取统一社会信用代码、"
        "地址、法定代表人、开户行、账号、联系方式；绝不把服务范围/付款条款/签字栏/落款等文字误当主体名。\n"
        "3. 金额各自按原文填：net_amount(未税)/tax_amount(税额)/gross_amount(价税合计) 各取原文对应数字，"
        "不要自行相加减得出任何值；税率用小数（13%→0.13）。"
        "unit_price 与 qty 必须对应合同成交总额；报价表同时列原价与折后价时，"
        "原价单价不能填入折后总额的 unit_price，未明确给出成交单价时 unit_price 与 qty 填 null。\n"
        "4. 日期用 YYYY-MM-DD。\n"
        + repair_rules
        + f"严格只输出符合此 schema 的 JSON：{schema}\n\n"
        f"合同内容：\n{send_doc}"
    )
    client = provider_store.client_for(provider)
    try:
        raw = client.chat([{"role": "user", "content": prompt}], json_mode=True)
    except Exception:
        # 部分本地模型（如 LM Studio 上的 gemma）不支持 response_format=json_object → 400；
        # 降级为不带 json_mode，靠 prompt 强约束 + _loads_json 稳健解析（跨 provider 兼容）。
        raw = client.chat([{"role": "user", "content": prompt}])
    raw = restore_out(raw)
    # 返回具体模型名（不是档位名）：抽取说明显示"由 AI（deepseek-v4-pro）实时解析"，让用户看到实走哪个模型。
    return _loads_json(raw), provider.model


def _flatten_tables(tables: list[list[list[str]]]) -> str:
    """表格按行拍平为“单元1 | 单元2 | …”喂 LLM——docx 的主体/价税常在表格里，
    而 full_text 仅来自段落、不含表格（北森类合同乙方/价税丢失的根因）。"""
    lines: list[str] = []
    for ti, tbl in enumerate(tables or []):
        rows = [" | ".join(c.strip() for c in row if c and c.strip()) for row in tbl]
        rows = [r for r in rows if r]
        if rows:
            lines.append(f"【表{ti + 1}】")
            lines.extend(rows)
    return "\n".join(lines)


def _doc_text_for_llm(full_text: str, tables: list[list[list[str]]]) -> str:
    """喂 LLM 的完整文本：段落窗口 + 全部表格（表格不截断，确保表内主体/价税被看到）。"""
    tbl = _flatten_tables(tables)
    return _text_window(full_text) + (f"\n\n【表格内容】\n{tbl}" if tbl else "")


def _norm_role(role: str | None) -> str:
    """「甲方（采购方）」「甲 方」→「甲方」，用于跨来源按角色对齐同一当事人。"""
    return re.sub(r"[\s　]|[（(][^）)]*[）)]", "", role or "")


def _norm_company(name: str | None) -> str:
    return re.sub(r"[\s　（）()]|[（(]?(?:以下)?简称[^）)]*[）)]?", "", name or "")


def _same_party(a: PartyInfo, b: PartyInfo) -> bool:
    """同一当事人：公司名归一后相同/互相包含；名称不同则不认（不能把 A 公司的税号补给 B 公司）。"""
    na, nb = _norm_company(a.name), _norm_company(b.name)
    if na and nb:
        return na == nb or na in nb or nb in na
    return bool(_norm_role(a.role)) and _norm_role(a.role) == _norm_role(b.role)


def _build_parties(data: dict, tables: list[list[list[str]]] | None = None,
                   full_text: str = "") -> list[PartyInfo]:
    ps: list[PartyInfo] = []
    if isinstance(data.get("parties"), list):
        ps = [PartyInfo(**{k: p.get(k) for k in _PARTY_FIELDS})
              for p in data["parties"] if isinstance(p, dict)]
        ps = [p for p in ps if p.name and not _is_invalid_party_name(p.name)]
    # 抬头「买方六：XX公司」是首次出现的角色标签，OCR 最干净；LLM 常从签章页抄到带错字的名称
    # （「示例制造东区有限公可」），仅差个别字时以抬头名称为准。
    header: dict[str, str] = {}
    for hp in extract_parties(full_text):
        if hp.role and hp.name:
            header.setdefault(_norm_role(hp.role), hp.name)
    for lp in ps:
        hn = header.get(_norm_role(lp.role))
        if hn and lp.name and hn != lp.name and SequenceMatcher(None, hn, lp.name).ratio() >= 0.8:
            lp.name = hn
    ps = _dedupe_parties(ps)
    det = _dedupe_parties(extract_parties_from_tables(tables) + extract_parties(full_text))
    # 表格/正文标签抽取是确定性结果：对 LLM 已抽出的主体，按公司名（归一后）或角色对齐，
    # 无条件补它的空字段（税号/地址/开户行/账号/法人）——不覆盖 LLM 已有值，名称对不上的不补。
    for dp in det:
        for lp in ps:
            if _same_party(lp, dp) or (
                    not lp.name and _norm_role(lp.role) and _norm_role(lp.role) == _norm_role(dp.role)):
                _fill_empty_fields(lp, dp)
                break
    # 签署栏并排两列、公章遮住一侧时，只剩的经办人/账号等分不出属于哪一方：LLM 按顺序猜给
    # 首列主体（后付款合同把买方经办人、账号记到卖方）。确定性列对齐也给不出归属的值一律清掉，交人工核对。
    ambiguous: set[str] = set()
    _extract_parallel_party_blocks(full_text, ambiguous)
    for lp in ps:
        for fld in ("handler", "account", "bank", "legal_rep", "address", "contact"):
            v = getattr(lp, fld, None)
            if v and _attr_key(v) in ambiguous and not any(
                    _same_party(lp, dp) and getattr(dp, fld, None) and _attr_key(getattr(dp, fld)) == _attr_key(v)
                    for dp in det):
                setattr(lp, fld, None)
    # LLM 漏抽某方（只抽到甲方漏了表内乙方；集采合同十家买方漏掉其中一家）时，按缺失角色补入整方
    existing_roles = {_norm_role(p.role) for p in ps if p.role}
    for dp in det:
        if dp.role and _norm_role(dp.role) not in existing_roles and not any(_same_party(p, dp) for p in ps):
            ps.append(dp)
            existing_roles.add(_norm_role(dp.role))
    return _dedupe_parties(ps)


def _build_amounts(data: dict, full_text: str, tables: list[list[list[str]]] | None = None,
                   notes: list[str] | None = None) -> AmountTable | None:
    a = data.get("amounts") if isinstance(data, dict) else None
    at: AmountTable | None = None
    if isinstance(a, dict):
        at = AmountTable(source="llm", **{k: _coerce_num(a.get(k)) for k in _AMOUNT_FIELDS if k != "tax_rate"})
        at.tax_rate = _rate(str(a["tax_rate"])) if a.get("tax_rate") is not None else None

    # 表格结构化结果补 LLM 的缺（表格是确定性提取，比模型更可靠；只补空、不覆盖模型值）
    tbl = extract_amounts_from_tables(tables or [])
    if tbl is not None:
        if at is None:
            at = tbl
            if notes is not None:
                notes.append("价税三要素取自 PDF 表格结构解析（确定性提取）")
        else:
            filled = []
            for k in ("unit_price", "qty", "net_amount", "tax_amount", "gross_amount", "tax_rate"):
                if getattr(at, k) is None and getattr(tbl, k) is not None:
                    setattr(at, k, getattr(tbl, k))
                    filled.append(k)
            if not at.line_items and tbl.line_items:
                at.line_items = tbl.line_items
                filled.append("明细行")
            if filled and notes is not None:
                notes.append(f"价税要素部分取自 PDF 表格结构解析：{'、'.join(filled)}")

    # 正文金额兜底（如服务总费用共计人民币 300,000.00 元）
    prose_at = extract_amounts_from_prose(full_text)
    if prose_at is not None:
        if at is None:
            at = prose_at
        else:
            for k in ("unit_price", "qty", "net_amount", "tax_amount", "gross_amount", "tax_rate"):
                if getattr(at, k) is None and getattr(prose_at, k) is not None:
                    setattr(at, k, getattr(prose_at, k))

    if at is None:
        return None
    _exclude_original_price_basis(at, tables or [], notes)
    # 一致性事实（大写金额/标注合计）始终从原文纯代码补挂：不依赖 LLM 是否抽到金额
    at = attach_amount_consistency(at, full_text)
    if any(getattr(at, k) is not None for k in ("unit_price", "net_amount", "tax_amount", "gross_amount")):
        _apply_rate_adjust(at, full_text)
        return at
    # 没有核心金额字段，但有大写/合计事实时也保留（勾稽之外的一致性检查仍可用）
    if at.upper_pairs or at.totals:
        _apply_rate_adjust(at, full_text)
        return at
    return None


def _exclude_original_price_basis(at: AmountTable, tables: list[list[list[str]]],
                                  notes: list[str] | None) -> None:
    # 报价表明确分列原价和折后价时，两组金额不能跨口径相乘勾稽。
    if at.unit_price is None:
        return
    for table in tables:
        if not table:
            continue
        headers = [re.sub(r"\s+", "", cell) for cell in table[0]]
        discount = next((i for i, h in enumerate(headers)
                         if any(k in h for k in ("折后价", "优惠价")) and "单价" not in h), None)
        price = next((i for i, h in enumerate(headers)
                      if "单价" in h and not any(k in h for k in ("折后", "优惠", "成交"))), None)
        if discount is None or price is None:
            continue
        for row in table[1:]:
            if max(discount, price) >= len(row):
                continue
            if _num(row[price]) == at.unit_price and _num(row[discount]) is not None:
                at.unit_price = at.qty = None
                if notes is not None:
                    notes.append("报价表原价单价与折后成交金额口径不同，未将原价单价、数量用于合同总额勾稽；请核对成交单价。")
                return


def _build_copies(data: dict, full_text: str = "") -> CopiesInfo | None:
    c = data.get("copies")
    det = extract_copies(full_text) if full_text else None
    if not isinstance(c, dict):
        return det
    tc = c.get("total_copies")
    total = (int(tc) if isinstance(tc, (int, float)) and not isinstance(tc, bool)
             else (_cn2int(str(tc)) if tc else None))
    if total is None and det is not None:
        total = det.total_copies
    party_copies = c.get("party_copies") or (det.party_copies if det else None) or None
    has_sig = bool(c.get("has_signature_clause")) or bool(det and det.has_signature_clause)
    has_sup = bool(c.get("has_supplement_clause")) or bool(det and det.has_supplement_clause)
    if total is None and not party_copies and not has_sig and not has_sup:
        return det
    return CopiesInfo(
        total_copies=total,
        party_copies=party_copies,
        has_signature_clause=has_sig,
        has_supplement_clause=has_sup,
    )


def _verify_sign_date(llm_date: date | None, full_text: str) -> date | None:
    """防 LLM 幻觉篡改签订年份（如原文仅写 2026年01月09日 却被模型输出为 2025-01-09）。"""
    det_sign = _sign_date(full_text, r"(?:签订|签署|落款)(?:日期|时间)?")
    if llm_date is None:
        return det_sign
    all_dates: list[date] = []
    for y_s, m_s, d_s in re.findall(_DATE, full_text or ""):
        try:
            all_dates.append(date(int(y_s), int(m_s), int(d_s)))
        except ValueError:
            continue
    if not all_dates:
        return llm_date
    years_in_text = {d.year for d in all_dates}
    if llm_date.year not in years_in_text:
        if det_sign is not None:
            return det_sign
        for d in reversed(all_dates):
            if d.month == llm_date.month and d.day == llm_date.day:
                return d
        return all_dates[-1]
    return llm_date


def _build_deposit(data: dict) -> float | None:
    dr = _coerce_num(data.get("deposit_ratio"))
    if dr is None:
        return None
    return dr if dr <= 1 else dr / 100


# ---------- 文本修复（AI 结合上下文修复 OCR/错别字；门控纯代码，防 LLM 编造/乱改） ----------

_REPAIR_KINDS = {"ocr_typo", "typo", "number", "date", "other"}
_REPAIR_MAX = 20          # 与 prompt 约定一致，防输出膨胀
_DIGIT_RE = re.compile(r"\d")


def _norm_repair_kind(kind: object, original: str, corrected: str) -> str:
    """kind 白名单归一；任一侧含阿拉伯数字的强制 number——数字改错会污染价税勾稽输入，宁保守。"""
    k = str(kind or "").strip().lower()
    if k not in _REPAIR_KINDS:
        k = "typo"
    if k not in ("number", "date") and (_DIGIT_RE.search(original) or _DIGIT_RE.search(corrected)):
        k = "number"
    return k


def _build_repairs(raw: object, full_text: str) -> list[TextRepair]:
    """LLM 修复点 → 门控后的修复列表。纯代码校验，红线3：编造（原文不存在）的点直接丢弃。

    - original 必须 exact 出自 full_text；corrected 非空且 != original；同 original 去重。
    - kind=number/date（含数字变化）→ applied=False（待人工确认）；改动过大（长度比>2.5）同样降级。
    """
    if not isinstance(raw, list) or not full_text:
        return []
    out: list[TextRepair] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or len(out) >= _REPAIR_MAX:
            continue
        original = str(item.get("original") or "").strip()
        corrected = str(item.get("corrected") or "").strip()
        if not original or not corrected or corrected == original:
            continue
        if original not in full_text or original in seen:
            continue
        seen.add(original)
        kind = _norm_repair_kind(item.get("kind"), original, corrected)
        applied = kind not in ("number", "date")
        lo, hi = min(len(original), len(corrected)), max(len(original), len(corrected))
        if lo > 0 and hi / lo > 2.5:
            applied = False  # 改动幅度异常，保守降级为待确认
        reason = str(item.get("reason") or "").strip() or None
        out.append(TextRepair(original=original, corrected=corrected, reason=reason, kind=kind, applied=applied))
    return out


def apply_repairs(full_text: str, repairs: list[TextRepair]) -> str | None:
    """按 applied 标记把修复点应用到全文 → cleaned_text。每处只替换首次出现；无实际改动返 None。

    供 extractor（解析落库）与 PUT 修订端点共用，保证两端拼装口径一致。
    """
    applied = [r for r in repairs if r.applied]
    if not full_text or not applied:
        return None
    out = full_text
    for r in applied:
        if r.original in out:
            out = out.replace(r.original, r.corrected, 1)
    return out if out != full_text else None


def _field_found(facts: ExtractedFacts) -> dict[str, bool]:
    """各抽取字段是否有值（供 field_status 与失败回退判断共用）。"""
    cp = facts.copies
    return {
        "parties": bool(facts.parties),
        "amounts": facts.amounts is not None,
        "sign_date": facts.sign_date is not None,
        "expire_date": facts.expire_date is not None,
        "copies": bool(cp and cp.total_copies is not None and cp.party_copies),
        "signature_clause": bool(cp and cp.has_signature_clause),
        "deposit_ratio": facts.deposit_ratio is not None,
    }


def _mark_ok_status(facts: ExtractedFacts) -> None:
    """LLM 抽取成功：没抽到 = 文中确实没有（absent），可据此判违反。"""
    facts.extraction_status = "ok"
    facts.field_status = {k: ("found" if ok else "absent") for k, ok in _field_found(facts).items()}


def _mark_fallback_status(facts: ExtractedFacts) -> None:
    """LLM 抽取失败、只剩确定性回退：回退没抽到的字段是“未知”而非“没有”(failed)，
    确定性执行器据此转人工，不能把上游故障记到合同头上（F-17）。

    核心要素（主体至少两方 + 价税拆分齐全）没取全 → failed；核心取全、仅次要字段缺 → partial。
    """
    found = _field_found(facts)
    # 价税：拆分三要素齐全才算取到；只抽到合计一个数无法证明合同没写拆分
    found["amounts"] = bool(facts.amounts and facts.amounts.has_separation())
    found["parties"] = len(facts.parties) >= 2
    facts.field_status = {k: ("found" if ok else "failed") for k, ok in found.items()}
    facts.extraction_status = "failed" if not (found["parties"] and found["amounts"]) else "partial"
    if all(found.values()):
        facts.extraction_status = "partial"   # 模型失败过，回退结果仍须核对，不标 ok


@traced
def _llm_extract_all(full_text: str, tables: list[list[list[str]]], sensitivity,
                     *, source: str = "") -> ExtractedFacts:
    """全程 LLM 实时解析（用户指令 2026-06-25：不走正则/本地抽取）。一次 LLM 抽全要素“值”，
    判定仍由确定性执行器纯代码做（红线1）。失败 → 空 + 诚实提示，绝不静默退回正则垃圾。
    同轮按 Settings.text_repair_enabled 附带文本修复点（OCR/错别字，门控见 _build_repairs）。

    抽取前先做**正文重构**（Settings.text_restructure_enabled）：PDF 分栏/表格会把句子拆断、
    段落交错，纯代码合行修不了顺序。docx 段落天然为逻辑段落，跳过重构以节省 15-30s 延迟。"""
    from app.config import get_settings

    settings = get_settings()
    original_text = full_text
    restructure_note = ""
    if getattr(settings, "text_restructure_enabled", True) and source not in ("docx", "doc"):
        from app.core.parsing.text_restructure import needs_restructure, restructure_text

        if needs_restructure(full_text):
            rebuilt, info = restructure_text(full_text, sensitivity)
            if rebuilt:
                full_text = rebuilt
                restructure_note = (
                    f"正文已由 AI 重构：仅还原段落顺序与断句、未改字（字符构成差异 "
                    f"{info.get('diff', 0):.2%}）；原始识别文本已保留")
            else:
                restructure_note = f"正文重构未采用（{info.get('reason', '')}），审查使用原始识别文本"

    facts = ExtractedFacts(full_text=full_text)
    if restructure_note:
        facts.original_text = original_text if full_text != original_text else None
        facts.notes.append(restructure_note)
    repair_on = bool(settings.text_repair_enabled)
    try:
        data, pname = _llm_extract_json(_doc_text_for_llm(full_text, tables), sensitivity,
                                        repair_enabled=repair_on)
    except Exception as exc:  # noqa: BLE001 - LLM 失败如实提示，由用户重试/查端点，不退回正则
        # 表格与确定性结构抽取不依赖模型可用：端点挂了也先把主体/价税/份数取出来
        facts.parties = _build_parties({}, tables, full_text)
        facts.amounts = _build_amounts({}, full_text, tables, facts.notes)
        facts.copies = extract_copies(full_text)
        facts.sign_date = _sign_date(full_text, r"(?:签订|签署)(?:日期|时间)?")
        facts.expire_date = _parse_date(full_text, r"(?:有效期(?:至|截止)?|到期日|终止日期|合同期限至)")
        facts.deposit_ratio = extract_deposit_ratio(full_text)
        facts.payment_plan = extract_payment_plan(full_text)
        facts.notes.append(f"AI 实时解析失败：{exc}。请重试，或在「系统设置」检查模型端点。")
        _mark_fallback_status(facts)
        return facts

    facts.parties = _build_parties(data, tables, full_text)
    facts.amounts = _build_amounts(data, full_text, tables, facts.notes)
    facts.sign_date = _verify_sign_date(_iso_date(data.get("sign_date")), full_text)
    facts.expire_date = _iso_date(data.get("expire_date")) or _parse_date(
        full_text, r"(?:有效期(?:至|截止)?|到期日|终止日期|合同期限至)"
    )
    facts.copies = _build_copies(data, full_text)
    facts.deposit_ratio = _build_deposit(data)
    facts.payment_plan = extract_payment_plan(full_text)

    if repair_on:
        repairs = _build_repairs(data.get("text_repairs"), full_text)
        facts.text_repairs = repairs
        facts.cleaned_text = apply_repairs(full_text, repairs)
        if repairs:
            n_on = sum(1 for r in repairs if r.applied)
            n_off = len(repairs) - n_on
            facts.notes.append(
                f"文本修复：已应用 {n_on} 处、待确认 {n_off} 处"
                "（AI 结合上下文修复 OCR/错别字；数字/日期类须人工确认后才应用，请在解析预览核对）")

    _mark_ok_status(facts)
    got = [lbl for lbl, ok in (
        ("主体", bool(facts.parties)),
        ("价税", facts.amounts is not None),
        ("签订日期", facts.sign_date is not None),
        ("到期日期", facts.expire_date is not None),
        ("份数", facts.copies is not None),
        ("保证金比例", facts.deposit_ratio is not None),
    ) if ok]
    if got:
        note = f"以下要素由 AI（{pname}）实时解析、判定前请人工核对：{'、'.join(got)}"
        if facts.amounts is not None:
            at = facts.amounts
            note += f"（价税勾稽待核：未税 {at.net_amount} + 税额 {at.tax_amount} = 价税合计 {at.gross_amount}?）"
        facts.notes.append(note)
    return facts


def _apply_scanned_pdf_price_table(parsed: ParsedDocument, facts: ExtractedFacts) -> None:
    """扫描件价税只信可严格还原的 OCR 表格，LLM 抽取值不可直接供确定性勾稽。

    大小写配对/合计一致性事实（attach_amount_consistency）同样不从 OCR 正文挂上来：
    OCR 错字会直接变成「金额不一致·违反」，而这类结论无法区分是合同错还是识别错。
    """
    if parsed.source != "pdf-ocr":
        return
    amounts = extract_amounts_from_ocr_table(parsed.blocks)
    if amounts is None:
        facts.amounts = None
        facts.ocr_price_table_status = "needs_confirm"
        facts.notes.append(
            "扫描件 OCR 未能可靠还原价税/数量表（字段或列关系不完整），未进入确定性价税勾稽，需人工核对原页。"
        )
        return
    _apply_rate_adjust(amounts, facts.full_text)
    facts.amounts = amounts
    facts.ocr_price_table_status = "verified"
    facts.notes.append(
        f"扫描件 OCR 价税/数量表已结构化为 {len(amounts.line_items) or 1} 行并进入确定性勾稽；请仍核对原页。"
    )


def _extract_procurement_with_ocr_fallback(full_text: str, parsed: ParsedDocument) -> dict:
    if parsed.source == "pdf-ocr" and not parsed.tables:
        # 扫描件的表格由版面还原写成「单元格 | 单元格」行，这里还原成表格结构供按列取物料明细
        proc = extract_procurement(full_text, tables_from_rows(full_text.splitlines()), cell_text=True)
    else:
        proc = extract_procurement(full_text, parsed.tables)
    if not proc["items"] and parsed.source in ("pdf", "pdf-ocr") and parsed.blocks:
        ocr_items = recover_ocr_procurement_rows("\n".join(parsed.blocks))
        if ocr_items:
            proc["items"] = ocr_items
    return proc


# ---------- 主入口 ----------
@traced
def extract(parsed: ParsedDocument, *, use_llm: bool = False, sensitivity=None) -> ExtractedFacts:
    # 正文规范化（纯代码输入净化）：PDF 按视觉行输出，一句话常被拆成多行、页码混进正文——
    # 不先合回来，LLM 会把「版式产物」判成「语句断裂/格式混乱」（真实反馈）。
    # PDF 文本层 / 扫描件 OCR 是「按视觉行」输出，需要把断行合回来；docx 段落与粘贴文本不动。
    merge_wrapped = parsed.source in ("pdf", "pdf-ocr")
    blocks, norm = normalize_blocks(parsed.blocks, merge_wrapped=merge_wrapped)
    full_text, clauses = split_clauses(blocks)
    norm_note = ""
    if norm["merged"] or norm["removed"]:
        norm_note = (f"正文规范化：合并 {norm['merged']} 处换行断句、"
                     f"清除 {norm['removed']} 行页码/页眉（版式产物不参与审查判断）")

    # 用户指令（2026-06-25）：接入抽取改为全程 LLM 实时解析，不再走正则/本地抽取。
    # 仅 use_llm + sensitivity 时启用（接入热路径，涉密走本地 红线2）；判定仍由确定性执行器纯代码做（红线1）。
    # use_llm=False 保留正则路径（评测确定性测量 + parse_file 取正文，不能用非确定性 LLM 污染“确定性=100%”门槛）。
    if use_llm and sensitivity is not None:
        facts = _llm_extract_all(full_text, parsed.tables, sensitivity, source=parsed.source)
        facts.raw_clauses = clauses
        _apply_scanned_pdf_price_table(parsed, facts)
        facts.procurement = _extract_procurement_with_ocr_fallback(full_text, parsed)
        # 抽取失败时“未抽到”是上游故障而非合同缺失，已有“AI 实时解析失败”提示，不再叠加误导性的缺失说明
        if facts.extraction_status == "ok" and not facts.parties:
            facts.notes.append("未抽到主体（AI 未识别到签约当事人，请人工核对原文）")
        if facts.extraction_status == "ok" and facts.amounts is None:
            facts.notes.append("未抽到价税字段（AI 未识别到金额，请人工核对原文）")
        if norm_note:
            facts.original_text = "\n".join(parsed.blocks)
            facts.notes.append(norm_note)
        return facts

    # 正则路径（评测/parse_file）：抽取与判定分离，值供确定性执行器纯代码判定。
    amounts = attach_amount_consistency(
        extract_amounts_from_tables(parsed.tables) or extract_amounts_from_prose(full_text), full_text)
    if amounts is not None:
        _apply_rate_adjust(amounts, full_text)
    parties = _dedupe_parties(extract_parties_from_tables(parsed.tables) + extract_parties(full_text))
    facts = ExtractedFacts(
        parties=parties,
        amounts=amounts,
        sign_date=_sign_date(full_text, r"(?:签订|签署)(?:日期|时间)?"),
        expire_date=_parse_date(full_text, r"(?:有效期(?:至|截止)?|到期日|终止日期|合同期限至)"),
        copies=extract_copies(full_text),
        deposit_ratio=extract_deposit_ratio(full_text),
        payment_plan=extract_payment_plan(full_text),
        raw_clauses=clauses,
        full_text=full_text,
        procurement=_extract_procurement_with_ocr_fallback(full_text, parsed),
    )
    _apply_scanned_pdf_price_table(parsed, facts)
    if not facts.parties:
        facts.notes.append("未抽到主体（甲乙方标签缺失）")
    if facts.amounts is None:
        facts.notes.append("未抽到价税字段")
    if norm_note:
        facts.original_text = "\n".join(parsed.blocks)
        facts.notes.append(norm_note)
    return facts
