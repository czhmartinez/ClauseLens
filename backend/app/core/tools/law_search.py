"""web_search_law —— 联网查真实法条工具（P2，柔性工具）。

补"法条库为空"的真实痛点：法条库未灌时，常法层只能 ungrounded（凭常识提示、不引用法条）。
本工具经 OpenAI/Azure Responses API 的内置 `web_search` 查【中国现行有效法律法规】原文 + 官方
来源链接（citations），作为常法 grounding 的真实依据。

红线：
- 红线2（涉密数据受控，2026-07 新语义）：**涉密/海外敏感**禁用外部联网（web_search 走海外
  搜索引擎，DeepSeek 保密协议管不到检索侧）→ 返回 blocked，绝不把内容发出境。
  **含商业秘密**走 domestic=DeepSeek（境内合规端点）且 query 已脱敏 → 放行。
- 红线3（不编造）：只有拿到**真实来源（sources）**才算 grounded；命中不到/未启用/失败一律
  如实说明、保持不编造。
- 默认开关 `law_search_enabled=False`（联网烧钱，显式开启）。
"""
from __future__ import annotations

from app.request_tracing import traced

import re
from dataclasses import dataclass, field
from typing import Protocol

from app.config import ProviderConfig, Settings, get_settings
from app.core.llm import provider_store
from app.core.llm.client import LLMClient
from app.core.llm.router import COMPLIANT_ONLY, Sensitivity

# 指令并入单条 user message（Responses API + reasoning 模型对 input 里的 system message 处理
# 不同，实测会让模型走偏拒绝；手动验证成功的形态即单条 user message）。
LAW_SEARCH_INSTRUCTION = (
    "请联网检索与下述问题相关的【中国现行有效法律法规】，给出法条原文与官方出处"
    "（优先国家法律法规数据库等权威来源），不要编造法条编号或内容；检索不到就直说未检索到，不要杜撰。"
)


@dataclass(frozen=True)
class LawSource:
    url: str
    title: str = ""


@dataclass
class LawSearchResult:
    grounded: bool                                       # 是否拿到真实来源（红线3：有 sources 才算）
    answer: str = ""                                     # 联网综合答案（含法条原文片段）
    sources: list[LawSource] = field(default_factory=list)
    note: str = ""                                       # 状态说明（未启用/门控/未命中/失败）
    blocked: bool = False                                # 因敏感度门控被拦（红线2）


class LawSearchProvider(Protocol):
    def search(self, query: str) -> tuple[str, list[LawSource]]:
        """返回 (综合答案, 来源列表)。无结果返回 ("", [])。"""
        ...


class NullLawSearch:
    """默认 provider：不联网、不编造。"""

    def search(self, query: str) -> tuple[str, list[LawSource]]:
        return "", []


class ResponsesWebSearch:
    """用 OpenAI/Azure Responses API 内置 web_search 查法条（带官方来源引用）。"""

    def __init__(self, provider: ProviderConfig, *, timeout: float = 120.0) -> None:
        self.provider = provider
        self.timeout = timeout

    def search(self, query: str) -> tuple[str, list[LawSource]]:
        messages = [{"role": "user", "content": f"{LAW_SEARCH_INSTRUCTION}\n\n问题：{query}"}]
        client = provider_store.client_for(self.provider)
        data = client.respond(messages, tools=[{"type": "web_search"}], timeout=self.timeout)
        answer = LLMClient._extract_responses_text(data)
        sources = [LawSource(url=c["url"], title=c["title"]) for c in LLMClient.extract_citations(data)]
        return answer, sources


# 轻量脱敏：放行 query 前去掉可能混入的 PII/金额（卫生兜底，不替代门控）。
_REDACT: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\d{17}[\dXx]"), "[身份证]"),
    (re.compile(r"[0-9A-HJ-NP-RTUWXY]{18}"), "[信用代码]"),  # 统一社会信用代码（18 位，排除 IOSVZ）
    (re.compile(r"1[3-9]\d{9}"), "[手机]"),
    (re.compile(r"(?:¥|￥|人民币)?\s*\d[\d,]*(?:\.\d+)?\s*(?:万元|万|元)"), "[金额]"),
]


def redact_query(query: str) -> str:
    for pat, repl in _REDACT:
        query = pat.sub(repl, query)
    return query


def _law_search_provider(settings: Settings) -> ProviderConfig:
    from app.core.llm import provider_store

    return provider_store.resolve(settings.law_search_tier, settings)


def _law_search_provider_enabled(settings: Settings) -> ProviderConfig | None:
    """law_search_tier 解析 + 尊重停用档：resolve() 不看 enabled，前端把 frontier 停用后
    这里仍会直连（曾致 agent 工具轮次对已停用 Azure 端点做真实 web_search，慢+烧钱）。
    档位停用 → None，调用方诚实返回未启用。"""
    p = _law_search_provider(settings)
    return p if getattr(p, "enabled", True) else None


@traced
def web_search_law(
    query: str,
    *,
    sensitivity: Sensitivity = Sensitivity.GENERAL,
    settings: Settings | None = None,
    provider: ProviderConfig | None = None,
    search: LawSearchProvider | None = None,
) -> LawSearchResult:
    """联网查法条（敏感度门控 + grounding 不编造）。

    门控矩阵（2026-08-24 产品决策拍板「各档位对法宝都放行」后）：
    - 一般国内/含商业秘密：法宝优先 → web_search 回落。
    - 涉密/海外敏感（COMPLIANT_ONLY）：**只放行北大法宝**（境内权威库），且 query 强制
      硬脱敏（all_external 档：主体名/金额/信用代码/法人/手机全占位）后发送；
      web_search（海外搜索引擎）仍禁——法宝未启用/网关凭据取不到时保持 blocked，不回落。
    """
    settings = settings or get_settings()
    if not settings.law_search_enabled:
        return LawSearchResult(grounded=False, note="外部联网法条检索未启用（law_search_enabled=False），保持不编造。")

    from app.core.tools.pkulaw import get_pkulaw_client, pkulaw_enabled

    # 涉密/海外敏感：法宝放行（硬脱敏），web_search 仍禁（红线2：海外搜索引擎协议管不到）。
    if sensitivity in COMPLIANT_ONLY:
        if not pkulaw_enabled(settings):
            return LawSearchResult(
                grounded=False, blocked=True,
                note=f"{sensitivity.value}：已禁用外部联网法条检索（web_search 走海外搜索引擎，红线2/合规），保持不编造。"
                     "（北大法宝为境内权威库、经拍板可对涉密放行——启用 pkulaw_enabled 即可用。）",
            )
        client = get_pkulaw_client(settings)
        if client is None:
            return LawSearchResult(
                grounded=False, blocked=True,
                note=f"{sensitivity.value}：北大法宝已启用但 AI 网关凭据取不到，无法检索，保持不编造。",
            )
        # 硬脱敏：涉密合同正文片段绝不裸发第三方——主体/金额/信用代码/法人/手机全占位。
        from app.core.llm.router import maybe_redact

        q, mapping, kinds, _ref = maybe_redact(sensitivity, query, hard=True)
        q = redact_query(q)  # 卫生兜底叠加
        from app.core.tools.pkulaw import PkulawLawSearch

        try:
            answer, sources = PkulawLawSearch(client).search(q)
        except Exception as exc:  # noqa: BLE001 - 法宝失败 → 涉密不回落 web_search，如实说明
            return LawSearchResult(
                grounded=False,
                note=f"{sensitivity.value}：北大法宝检索失败（{type(exc).__name__}），涉密不回落 web_search（红线2），保持不编造。",
            )
        if not sources:
            return LawSearchResult(grounded=False, answer=answer,
                                   note=f"{sensitivity.value}：北大法宝未命中相关法规，保持不编造。")
        note = (f"经北大法宝检索现行有效法规（境内权威库，含官方原文链接，仍须法务复核）；"
                f"查询已硬脱敏（{len(kinds)} 类 {len(mapping)} 处占位）。")
        return LawSearchResult(grounded=True, answer=answer, sources=sources, note=note)

    q = redact_query(query)  # 卫生兜底

    # 调用方显式注入 search（测试 stub / 特殊 provider）→ 直接用，跳过法宝优先分支。
    if search is not None:
        try:
            answer, sources = search.search(q)
        except Exception as exc:  # noqa: BLE001 - 检索失败 → 不编造，降级
            return LawSearchResult(grounded=False, note=f"联网检索失败（{type(exc).__name__}），保持不编造。")
        if not sources:
            return LawSearchResult(grounded=False, answer=answer, note="联网检索未命中权威来源，保持不编造。")
        return LawSearchResult(grounded=True, answer=answer, sources=sources,
                               note="经外部检索，含官方来源引用（仍须法务复核）。")

    # 北大法宝优先（2026-08-24 接入）：境内权威库、带时效性过滤、官方链接可溯源。
    # 未启用/网关凭据取不到/调用失败/未命中 → 逐级回落（web_search 或如实未命中），不编造不变。
    pkulaw_note = ""
    if pkulaw_enabled(settings):
        client = get_pkulaw_client(settings)
        if client is None:
            pkulaw_note = "北大法宝已启用但 AI 网关凭据取不到。"
        else:
            from app.core.tools.pkulaw import PkulawLawSearch
            try:
                answer, sources = PkulawLawSearch(client).search(q)
            except Exception as exc:  # noqa: BLE001 - 法宝失败回落 web_search，不阻断
                pkulaw_note = f"北大法宝检索失败（{type(exc).__name__}），回落联网检索。"
                import logging as _lg
                _lg.getLogger(__name__).warning("pkulaw search 失败：%s", exc)
            else:
                if sources:
                    return LawSearchResult(
                        grounded=True, answer=answer, sources=sources,
                        note="经北大法宝检索现行有效法规（含官方原文链接，仍须法务复核）。",
                    )
                # 红线3：法宝没命中 → 若有 web_search 档位则继续回落，否则如实未命中。
                if _law_search_provider_enabled(settings) is None:
                    return LawSearchResult(grounded=False, answer=answer,
                                           note="北大法宝未命中相关法规，保持不编造。")

    provider = provider or _law_search_provider_enabled(settings)
    if provider is None:
        return LawSearchResult(grounded=False, note=f"{pkulaw_note}联网法条检索档位（{settings.law_search_tier}）未启用，保持不编造。")
    impl = ResponsesWebSearch(provider)
    try:
        answer, sources = impl.search(q)
    except Exception as exc:  # noqa: BLE001 - 检索失败 → 不编造，降级
        return LawSearchResult(grounded=False, note=f"{pkulaw_note}联网检索失败（{type(exc).__name__}），保持不编造。")

    if not sources:
        # 红线3：没有真实来源不算 grounding，绝不把模型自由文本当依据。
        return LawSearchResult(grounded=False, answer=answer, note=f"{pkulaw_note}联网检索未命中权威来源，保持不编造。")
    return LawSearchResult(
        grounded=True, answer=answer, sources=sources,
        note=f"{pkulaw_note}经外部联网检索，含官方来源引用（仍须法务复核）。",
    )
