"""发往 LLM 的内容的唯一组装出口（红线2 机制层）。

之前每个调用点（常法 / 内规 / 类型建议 / 要素抽取）各自「拼接 → 脱敏 → 截断」，顺序和口径不一：
- 常法先脱敏正文、再把 OCR/签约背景原样拼到尾部 → 上下文块未脱敏外发；
- 常法再对拼好的文本 ``[:6000]`` 截断 → 正文一长，尾部的 OCR/背景被截掉；
- 抽取自带一份正则副本且只在「含商业秘密」时才脱敏，一般国内合同发原文给外部端点。

本模块把顺序固定为：**截断预算分配 → 拼接 → 脱敏（一次、同一份 mapping）→ 返回还原函数**。
截断在脱敏之前做：占位符长度与原值不同，先脱敏再截会让预算失真，也会让 mapping 里堆满
根本没发出去的实体。

脱敏口径沿用 ``router.maybe_redact``：
- 涉密 / 海外敏感（COMPLIANT_ONLY）：只走合规端点，**不脱敏**（协议保护；路由层另有硬约束）；
- 其余：``provider.is_external and enabled`` → all_external 全类硬脱敏；含商业秘密按路由决策走 base 档；
- ``known_entities`` 优先做精确替换，通用正则只作兜底。
"""
from __future__ import annotations

from app.request_tracing import traced

from typing import Callable, Iterable, NamedTuple

from app.core.llm.router import COMPLIANT_ONLY, Sensitivity, maybe_redact

# 上下文块最多占预算的比例：保证正文至少保留一半，上下文块也不会被正文挤掉。
CONTEXT_BUDGET_RATIO = 0.5


class Outbound(NamedTuple):
    send_text: str
    restore: Callable[[str], str]
    audit_info: dict


def known_entities_from_facts(facts) -> list[tuple[str, str]]:
    """从已抽取的 facts 取主体名/法人/信用代码/账号，供脱敏做精确替换。

    抽取阶段已确认过的原文值，比正则猜公司名可靠；取不到就返回空，退回通用正则。
    """
    out: list[tuple[str, str]] = []
    for p in getattr(facts, "parties", None) or []:
        def _get(key: str) -> str:
            v = p.get(key) if isinstance(p, dict) else getattr(p, key, None)
            return str(v).strip() if v else ""
        for key, tag in (("name", "公司"), ("legal_rep", "法人"), ("tax_id", "信用代码"), ("account", "账号")):
            val = _get(key)
            if val:
                out.append((val, tag))
    return out


def _allocate(body: str, blocks: list[str], max_chars: int | None) -> tuple[str, list[str], bool]:
    """给上下文块预留预算，再截正文。返回 (正文, 上下文块, 正文是否被截)。"""
    if max_chars is None:
        return body, blocks, False
    ctx_total = sum(len(b) for b in blocks)
    ctx_budget = min(ctx_total, int(max_chars * CONTEXT_BUDGET_RATIO))
    kept: list[str] = []
    remaining = ctx_budget
    for b in blocks:                       # 靠前的块优先级高；超预算时从最后一块起被截
        piece = b[:remaining] if remaining > 0 else ""
        if piece:
            kept.append(piece)
        remaining -= len(piece)
    body_budget = max_chars - sum(len(b) for b in kept)
    return body[:body_budget], kept, len(body) > body_budget


@traced
def prepare_outbound(
    sensitivity: Sensitivity, provider, *, body: str, context_blocks: Iterable[str] = (),
    max_chars: int | None = None, known_entities=(), redact: bool = True, keep_kinds=(),
    settings=None,
) -> Outbound:
    """组装发往 LLM 的正文 + 上下文块，返回 ``(send_text, restore_fn, audit_info)``。

    - ``body``：合同正文（可被截断）；``context_blocks``：OCR / 签约背景 / 立场等（按优先级排序，
      最低优先级放最后；总量不超过 ``max_chars`` 的一半，正文过长时它们仍会发出）。
    - ``max_chars``：正文+上下文块的总字符上限；None 不截断。
    - ``redact=False``：测试注入 chat stub 时跳过脱敏（不碰网络、不污染 stub 断言），仍做拼接/截断。
    - ``keep_kinds``：本次不脱敏的类别，仅要素抽取使用（输出就是该类数值）。

    ``audit_info``：``mapping``（仅服务端，绝不外发）/ ``kinds`` / ``ref_id`` / ``body_truncated`` /
    ``body_chars_sent`` / ``context_chars_sent``。
    """
    blocks = [b for b in context_blocks if b]
    body_t, blocks_t, truncated = _allocate(body, blocks, max_chars)
    joined = body_t + "".join(blocks_t)

    mapping: dict[str, str] = {}
    kinds: list[str] = []
    ref_id = ""
    send_text = joined
    if redact:
        # 涉密/海外敏感走合规端点不脱敏：不把 provider 传给 maybe_redact，否则外部合规端点会被自动判成硬脱敏档。
        eff_provider = None if sensitivity in COMPLIANT_ONLY else provider
        send_text, mapping, kinds, ref_id = maybe_redact(
            sensitivity, joined, settings, provider=eff_provider,
            known_entities=known_entities, keep_kinds=keep_kinds)

    def _restore(text: str) -> str:
        if not text or not mapping:
            return text
        from app.core.llm.redactor import restore
        return restore(text, mapping)

    return Outbound(send_text, _restore, {
        "mapping": mapping, "kinds": kinds, "ref_id": ref_id,
        "body_truncated": truncated, "body_chars_sent": len(body_t),
        "context_chars_sent": sum(len(b) for b in blocks_t),
    })
