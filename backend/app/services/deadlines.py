"""关键日期推导引擎（借鉴 1.4）：从「到期前 N 天/个月 通知/续约」条款推导绝对日期。

纯日历算术（红线1 确定性）：锚点日期（expire_date 等）由抽取层给「值」，
本模块只做偏移计算与表述解析，不调 LLM、不做法律判断。
月/年偏移含月底钳制（1月31日 + 1个月 → 2月28日），stdlib 实现，无新依赖。
"""
from __future__ import annotations

from app.request_tracing import traced

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta

_CN_NUM = {"零": 0, "〇": 0, "一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9}

# 「到期前 60 天」「期满前 30 日」「届满前三个月」「届满前 1 个月」
_REL_RE = re.compile(
    r"(?P<anchor>有效期届满|合同期满|合同到期|到期|期满|届满|终止)"
    r"(?P<dir>前|后)\s*"
    r"(?P<n>[0-9]+|[零〇一二两三四五六七八九十]{1,3})\s*"
    r"(?P<unit>个?工作日|个?日|天|个?周|个?月|个?年)"
)


@dataclass(frozen=True)
class DerivedDeadline:
    label: str             # 「到期前 60 天」
    absolute_date: date    # 推导出的绝对日期
    anchor: date           # 锚点日期（如到期日）
    direction: str         # before | after
    offset: int            # 偏移量（已带方向语义前的绝对值）
    unit: str              # days | business_days | weeks | months | years
    quote: str = ""        # 原文片段（供人工核对）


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


def _to_days(n: int, unit: str) -> int:
    """换算成天数（用于 .ics 偏移；月/年按 30/365 近似，仅日历提醒展示用）。"""
    if "年" in unit:
        return n * 365
    if "月" in unit:
        return n * 30
    if "周" in unit:
        return n * 7
    return n


def _add_months(anchor: date, months: int) -> date:
    """月偏移 + 月底钳制（stdlib 版 relativedelta）：1月31日 + 1个月 → 2月28/29日。"""
    m = anchor.month - 1 + months
    year = anchor.year + m // 12
    month = m % 12 + 1
    day = min(anchor.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


@traced
def derive_date(anchor: date, offset_count: int, offset_unit: str, direction: str = "before") -> date:
    """纯日历算术：offset_unit ∈ days|business_days|weeks|months|years；direction ∈ before|after。

    月/年偏移含月底钳制；工作日近似 = 自然日 × 7/5 上取整（保守提前）。
    """
    n = -offset_count if direction == "before" else offset_count
    if offset_unit == "days":
        return anchor + timedelta(days=n)
    if offset_unit == "business_days":
        days = -(-abs(n) * 7 // 5)  # 近似：每周 5 个工作日
        return anchor + timedelta(days=days if n > 0 else -days)
    if offset_unit == "weeks":
        return anchor + timedelta(weeks=n)
    if offset_unit == "months":
        return _add_months(anchor, n)
    if offset_unit == "years":
        return _add_months(anchor, n * 12)
    raise ValueError(f"未知偏移单位: {offset_unit}")


def _unit_of(raw: str) -> str:
    if "工作日" in raw:
        return "business_days"
    if "年" in raw:
        return "years"
    if "月" in raw:
        return "months"
    if "周" in raw:
        return "weeks"
    return "days"


@traced
def derive_deadlines(full_text: str, anchors: dict[str, date | None]) -> list[DerivedDeadline]:
    """从合同全文提取「到期/期满 + 前/后 + N + 单位」相对日期，结合锚点推导绝对日期。

    ``anchors``：锚点名 → 日期（如 {"expire_date": date(2026,12,31)}）；锚点缺失的条款
    直接跳过（不给猜测日期——宁缺不编，交人工核对）。无锚点/无表述 → 空列表。

    注：``_REL_RE`` 只匹配「到期/期满/届满/终止」类表述，这些语义上都锚定到期日，
    故取第一个非空锚点（调用方把 expire_date 放最前）。字典接口是为将来扩展
    「签订之日起 N 天内」（应锚定 sign_date）预留——届时需改为按锚词匹配锚点名，
    不能再取第一个。
    """
    anchor_date = next((d for d in anchors.values() if d is not None), None)
    if anchor_date is None or not full_text:
        return []
    out: list[DerivedDeadline] = []
    seen: set[tuple] = set()
    for m in _REL_RE.finditer(full_text):
        n = _cn2int(m.group("n"))
        if n is None or n <= 0 or n > 3650:
            continue
        unit = _unit_of(m.group("unit"))
        direction = "before" if m.group("dir") == "前" else "after"
        label = f"{m.group('anchor')}{m.group('dir')} {n} {_unit_label(unit)}"
        try:
            absolute = derive_date(anchor_date, n, unit, direction)
        except (ValueError, OverflowError):
            continue
        # 去重：按（日期+参数+归一化原文句）。「合同到期」长词与「到期」短词在同一处会重复命中，
        # 两者原文片段归一化后相同 → 合并；但同日的不同事项（付尾款 vs 交验收报告）原文不同 → 各自保留。
        quote_start = max(0, m.start() - 10)
        quote = full_text[quote_start:m.end() + 30].replace("\n", " ")
        norm = re.sub(r"[\s，。；、,.]", "", quote).replace("合同", "")
        key = (absolute, direction, n, unit, norm)
        if key in seen:
            continue
        seen.add(key)
        out.append(DerivedDeadline(
            label=label, absolute_date=absolute, anchor=anchor_date,
            direction=direction, offset=n, unit=unit,
            quote=quote,
        ))
    out.sort(key=lambda d: d.absolute_date)
    return out


def _unit_label(unit: str) -> str:
    return {"days": "天", "business_days": "个工作日", "weeks": "周",
            "months": "个月", "years": "年"}[unit]


@traced
def build_ics(deadlines: list[DerivedDeadline], *, calendar_name: str = "合同关键日期") -> str:
    """生成 .ics（RFC 5545，全天事件 + 用户日历时区当日 09:00 提醒）；标题含锚点与原文表述。

    纯字符串拼装（不引 ics 库，避免新依赖）；DTSTAMP 由调用方注入时间戳。
    """
    from datetime import datetime, timezone

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//clauselens-contract-review//deadlines//CN",
        f"X-WR-CALNAME:{calendar_name}",
    ]
    for d in deadlines:
        day = d.absolute_date.strftime("%Y%m%d")
        summary = f"{d.label}（锚点 {d.anchor.isoformat()}）"
        desc = (d.quote or d.label).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", " ")
        uid = f"{day}-{abs(hash((d.label, d.anchor))) % 10**8}@clauselens"
        lines += [
            "BEGIN:VEVENT",
            f"UID:{uid}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{day}",
            f"SUMMARY:{summary}",
            f"DESCRIPTION:{desc}",
            "BEGIN:VALARM",
            "TRIGGER:PT9H",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{summary}",
            "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
