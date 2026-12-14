"""正文重构（LLM）：把被 PDF 版式打乱的文字还原成连贯正文，**保留原文、不改字**。

问题（真实反馈）：分栏、表格、页眉页脚会让 PDF 文本层把一句话拆成多行、把不同段落交错，
纯代码合行只能修「断行」，修不了「顺序错乱」——例如讲师简介和合同条款被穿插在一起。

本模块只做两件事：**接回断行** 与 **按条款顺序重排**。边界：
- 红线3（不编造）：输出必须通过**字符多重集校验**（纯代码）——去掉空白标点后，
  输出与输入的字符构成差异 ≤ ``text_restructure_max_diff``（默认 0.5%），且不得新增数字；
  整篇超限时按段落对齐原文，只把超限的段回退为原文行、其余段采用重构结果（不整篇丢弃）；
- 红线2：经 ``select_provider`` 分级路由（涉密/海外敏感走合规端点），不外发到别的端点；
- 只改顺序与断行，不增删、不改写、不总结；不确定就保持原样。
"""
from __future__ import annotations

from app.request_tracing import traced

import logging
import re
import unicodedata
from collections import Counter

from app.config import get_settings
from app.core.llm.router import Sensitivity
from app.core.parsing.text_normalize import _NO_MERGE_PREFIX

log = logging.getLogger(__name__)

_PUNCT_END = "。！？；：.!?;:"
_DIGITS = re.compile(r"\d")

_PROMPT = """你是合同文本还原工具。下面是 PDF 提取出的文字，因分栏/表格/分页导致句子被拆断、
段落顺序错乱。请**只还原原有的段落顺序与断句**，输出连贯的合同正文。

严格要求：
1. 不得增删任何文字、不得改写措辞、不得总结或解释；
2. 只允许：合并被断开的句子、把错位的段落按条款顺序归位、去掉明显重复的页眉页脚；
3. 无法确定顺序的地方保持原样；
4. 直接输出正文，不要 Markdown、不要说明、不要加标题。

【原文开始】
{text}
【原文结束】"""


def needs_restructure(text: str) -> bool:
    """是否需要 LLM 重构：确有版式打散——正文行里短行占比高，且多数行句末无标点。

    只数正文行：表格行（含 " | "）、条款标题与字段标签（「一、」「第三条」「地址：」）是正常的
    短行，不计入，否则排版正常的 PDF 也会触发（白耗 30-90s）。两项占比须同时超阈值（Settings）。
    """
    cfg = get_settings()
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < cfg.text_restructure_min_lines:
        return False
    body = [ln for ln in lines if " | " not in ln and not _NO_MERGE_PREFIX.match(ln)]
    if len(body) < cfg.text_restructure_min_lines // 2:
        return False
    short = sum(1 for ln in body if len(ln) < 20)
    no_end = sum(1 for ln in body if ln[-1] not in _PUNCT_END)
    return (short / len(body) > cfg.text_restructure_short_ratio
            and no_end / len(body) > cfg.text_restructure_noend_ratio)


def _signature(text: str) -> Counter:
    """字符构成（去空白标点、NFKC 归一）：用来判断「有没有改字」。"""
    return Counter(re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text or ""), flags=re.UNICODE))


def diff_ratio(before: str, after: str) -> float:
    """输出相对输入的字符构成差异比例（0 = 完全一致）。"""
    a, b = _signature(before), _signature(after)
    if not a:
        return 1.0
    changed = sum((a - b).values()) + sum((b - a).values())
    return changed / max(1, sum(a.values()))


@traced
def restructure_text(text: str, sensitivity: Sensitivity, *, chat=None) -> tuple[str | None, dict]:
    """LLM 重构正文。返回 ``(重构后的文本或 None, 统计)``；校验不过/失败返回 None（调用方回退原文）。"""
    if not text.strip():
        return None, {"accepted": False, "reason": "正文为空"}
    prompt = _PROMPT.format(text=text)
    try:
        if chat is not None:
            out = chat([{"role": "user", "content": prompt}], sensitivity)
        else:
            from app.core.llm import provider_store
            from app.core.llm.router import maybe_redact, select_provider

            _, provider = select_provider(sensitivity)          # 红线2：涉密→合规端点
            safe_prompt, mapping, _, _ = maybe_redact(sensitivity, prompt, provider=provider)
            out = provider_store.client_for(provider).chat([{"role": "user", "content": safe_prompt}])
            if mapping:
                from app.core.llm.redactor import restore

                out = restore(out, mapping)
    except Exception as exc:  # noqa: BLE001 - 重构失败不影响主流程，回退原文
        log.warning("正文重构失败（回退原文）：%s", exc)
        return None, {"accepted": False, "reason": f"LLM 调用失败：{exc}"}

    out = (out or "").strip()
    # 模型偶尔会套一层 code fence：整段被围起来时剥掉，否则校验会把围栏算成「多出来的字」
    fenced = re.fullmatch(r"```[A-Za-z]*\s*\n(.*)\n```", out, flags=re.S)
    if fenced:
        out = fenced.group(1).strip()
    if not out:
        return None, {"accepted": False, "reason": "模型返回空"}
    max_diff = get_settings().text_restructure_max_diff
    ratio = diff_ratio(text, out)
    if ratio <= max_diff and not _added_digits(text, out):
        if len(out) < len(text) * 0.8:
            return None, {"accepted": False, "reason": "输出明显短于原文，疑似删减"}
        return out, {"accepted": True, "diff": ratio, "in_len": len(text), "out_len": len(out)}
    log.warning("正文重构整篇校验不通过（字符差异 %.4f），按段落对齐回退超限段", ratio)
    fail_reason = ("新增了数字，疑似改写" if ratio <= max_diff
                   else f"字符构成差异 {ratio:.2%} 超限，疑似改写")
    merged, baseline, seg = _accept_by_segment(text, out, max_diff)
    if merged is None:
        return None, {"accepted": False, "reason": fail_reason, "diff": ratio, **seg}
    # 校验基准 = 原文去掉「模型删掉的重复页眉页脚」，这些行不算改字
    mratio = diff_ratio(baseline, merged)
    if mratio > max_diff or _added_digits(baseline, merged) or len(merged) < len(baseline) * 0.8:
        return None, {"accepted": False, "reason": fail_reason, "diff": ratio, **seg}
    return merged, {"accepted": True, "partial": True, "diff": mratio, "in_len": len(text),
                    "out_len": len(merged), **seg}


def _added_digits(before: str, after: str) -> bool:
    """重构后是否出现了原文没有的数字（金额/日期/比例被改写的典型痕迹，红线3）。"""
    a, b = Counter(_DIGITS.findall(unicodedata.normalize("NFKC", before))), \
        Counter(_DIGITS.findall(unicodedata.normalize("NFKC", after)))
    return bool(b - a)


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s or ""), flags=re.UNICODE)


def _accept_by_segment(original: str, rebuilt: str, max_diff: float) -> tuple[str | None, str, dict]:
    """按段落对齐：重构文的每一段拆回它所对应的原文行，段内出现的「不属于这些原文行」的字符超限就整段回退。

    重构只应做两件事：把断开的行接起来、调整段落顺序——所以一个合格的段 = 若干原文行的拼接。
    逐段把原文行（按字符串包含）认领出来，剩下没被认领的字符是模型新增/改写的内容：
    占段长比例 <= max_diff 且不含数字才采用该段，否则丢弃该段并把它对应的原文行按原位置插回。
    原文里出现多次、且已被别处认领的行（模型去掉的重复页眉页脚）不插回，并从校验基准里扣除。
    返回 (合并文, 校验基准文本, 统计)；没有任何段可采用或结果与原文无差别 → (None, 原文, 统计)。
    """
    o_lines = [ln.strip() for ln in original.splitlines() if ln.strip()]
    paras = [p.strip() for p in rebuilt.splitlines() if p.strip()]
    on = [_norm(ln) for ln in o_lines]
    by_len = sorted((i for i in range(len(o_lines)) if len(on[i]) >= 2), key=lambda i: -len(on[i]))
    claimed: dict[int, int] = {}                  # 原文行 -> 采用段的下标
    accepted: list[str] = []
    for para in paras:
        pn = _norm(para)
        if not pn:
            continue
        rem, mine = pn, []
        for i in by_len:
            if i in claimed:
                continue
            k = rem.find(on[i])
            if k >= 0:
                rem = rem[:k] + rem[k + len(on[i]):]
                mine.append(i)
        # 单字行（OCR 常把一个字单拎一行）只在它的前后行已被本段认领时才算本段的
        for i in range(len(o_lines)):
            if len(on[i]) == 1 and i not in claimed and (i - 1 in mine or i + 1 in mine) and on[i] in rem:
                rem = rem.replace(on[i], "", 1)
                mine.append(i)
        if len(rem) / len(pn) <= max_diff and not _DIGITS.search(rem):
            claimed.update({i: len(accepted) for i in mine})
            accepted.append(para)
    stat = {"segments": len(paras), "segments_accepted": len(accepted),
            "segments_reverted": len(paras) - len(accepted)}
    if not accepted:
        return None, original, stat

    claimed_norms = {on[i] for i in claimed}
    deduped = {i for i in range(len(o_lines)) if i not in claimed and on[i] and on[i] in claimed_norms}
    if sum(len(on[i]) for i in deduped) > get_settings().text_restructure_max_dedupe_share * sum(map(len, on)):
        deduped = set()          # 去掉的重复内容过多=更像截断/漏写，不当作去重
    orphan = [i for i in range(len(o_lines)) if i not in claimed and i not in deduped and on[i]]
    after: dict[int, list[str]] = {}               # 采用段下标 -> 紧随其后插入的原文行；-1 = 最前
    for i in orphan:
        anchor = next((claimed[j] for j in range(i - 1, -1, -1) if j in claimed), -1)
        after.setdefault(anchor, []).append(o_lines[i])
    out_lines = list(after.get(-1, []))
    for k, para in enumerate(accepted):
        out_lines.append(para)
        out_lines.extend(after.get(k, []))
    if out_lines == o_lines:
        return None, original, stat
    baseline = "\n".join(ln for i, ln in enumerate(o_lines) if i not in deduped)
    return "\n".join(out_lines), baseline, stat
