"""付款分期事实抽取（纯代码）：声明期数 + 每期比例/金额。

只负责取值，不做判定——判定在 `executors/deterministic/payment.py`（红线1：确定性校验纯代码）。

抽取刻意保守：只认**带阶段词**（预付款/进度款/尾款/第X期…）且紧跟百分比或金额的表述，
不把违约金比例、保证金比例、日期数字卷进来；认不全就不给值，绝不猜。
"""
from __future__ import annotations

import re

_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

# 付款阶段词。「第X期」也用于交货/验收分期，故对这类标签要求附近出现付款动词（见 _PAY_VERB）。
_STAGE = (r"(?:第[一二三四五六七八九十\d]+期|首付款|首期付款|首期|预付款|定金|订金|进度款|"
          r"验收款|到货款|发货款|尾款|质保金|质量保证金|合同签订后|合同生效后|签约后|签订后)")
# 「签约后/生效后」也常用于交货、开工等时点，和「第X期」一样要求片段内有付款动词才算付款阶段
_NEEDS_PAY_VERB = ("第", "合同签订后", "合同生效后", "签约后", "签订后")
_PAY_VERB = re.compile(r"支付|付款|付清|预付|结算|付")

_RATIO = re.compile(r"(" + _STAGE + r")[^。；;\n]{0,40}?(\d+(?:\.\d+)?)\s*[%％]")
_AMOUNT = re.compile(r"(" + _STAGE + r")[^。；;\n]{0,40}?(\d[\d,]*(?:\.\d+)?)\s*(万元|元)")
_DECLARED = re.compile(r"分\s*([一二三四五六七八九十两\d]+)\s*期")


def _declared_count(text: str) -> int | None:
    m = _DECLARED.search(text)
    if not m:
        return None
    raw = m.group(1)
    if raw.isdigit():
        return int(raw)
    if raw in _CN_NUM:
        return _CN_NUM[raw]
    return None


def _is_payment_stage(text: str, label: str, start: int, end: int) -> bool:
    """「第X期」类标签要**匹配片段内**出现付款动词才算付款阶段。

    只看片段内（不外扩窗口）：否则「第一期交货比例30%」会被隔壁句子的「付款」误判进来。
    """
    if not label.startswith(_NEEDS_PAY_VERB):
        return True
    return bool(_PAY_VERB.search(text[start:end]))


def extract_payment_plan(text: str) -> dict | None:
    """返回 ``{declared_count, ratios:[{label,ratio}], amounts:[{label,amount}]}``；无分期信息返回 None。"""
    if not text:
        return None

    ratios: list[dict] = []
    for m in _RATIO.finditer(text):
        label = m.group(1)
        if not _is_payment_stage(text, label, m.start(), m.end()):
            continue
        ratios.append({"label": label, "ratio": float(m.group(2))})

    amounts: list[dict] = []
    for m in _AMOUNT.finditer(text):
        label = m.group(1)
        if not _is_payment_stage(text, label, m.start(), m.end()):
            continue
        value = float(m.group(2).replace(",", ""))
        if m.group(3) == "万元":
            value *= 10_000
        amounts.append({"label": label, "amount": value})

    declared = _declared_count(text)
    if declared is None and not ratios and not amounts:
        return None
    return {"declared_count": declared, "ratios": ratios, "amounts": amounts}
