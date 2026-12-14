"""search_cases —— 元典判例检索工具（参考判例，柔性工具）。

补"常法只有法条 grounding、缺真实判例参考"的痛点：法条告诉法务"法律怎么规定"，
判例告诉法务"法院怎么判"。本工具经元典（yuandian_law）`yd_case_search` 检索中国司法
裁判案例（语义/权威案例库），作为常法审查的**参考判例**附加信息。

定位边界（与法条检索严格分离）：
- **判例不是 grounding 依据**——常法 grounding 只认真实法条（库内 chunk 或联网 citation）。
  判例只作为"参考判例"附加展示，帮法务理解司法实践倾向，不进 legal_basis、不算 grounded。
- 红线2（涉密数据受控）：**涉密/海外敏感**禁用外部检索 → 返回 blocked，绝不把查询发出境。
  查询词只含案由/关键词/法律议题，**绝不含合同正文**（调用方负责传入摘要级 query，
  这里再做一道 PII/金额脱敏卫生兜底）。
- 红线3（不编造）：只有拿到**真实案例（带案号）**才返回；未启用/门控/未命中/失败一律
  如实说明、返回空列表，绝不编造案号或判决内容。
- 默认开关 `case_search_enabled=False`（显式开启）。

实现说明：`yd_case_search` 是 MCP 数据源工具（kimi-datasource），其调用在 MCP 客户端
会话里可用，**不在 FastAPI 后端进程内直接可用**。因此 `YuandianCaseSearch` 把"实际怎么调"
抽象成可注入的 ``transport`` callable——生产/部署环境由接入层注入真实 transport（例如经
MCP 桥、或内部 HTTP 代理到元典开放接口），单元测试注入 stub。未配置 transport 时退化为
``NullCaseSearch``（返回空），守红线3 不编造。
"""
from __future__ import annotations

from app.request_tracing import traced

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from app.config import Settings, get_settings
from app.core.llm.router import COMPLIANT_ONLY, Sensitivity
from app.core.tools.law_search import redact_query

# 语义检索给 LLM 的查询指令前缀（引导其产出"法院怎么判"类自然语言问题）。
CASE_SEARCH_HINT = (
    "检索与下述合同法律风险议题相关的中国司法裁判案例（优先民事案件、判决/裁定书），"
    "关注法院对同类条款的认定倾向；检索不到就直说，不要杜撰案号或判决内容。"
)


@dataclass(frozen=True)
class CaseResult:
    """单条参考判例（真实检索命中，红线3 凭据=案号）。"""
    case_number: str = ""                  # 案号（红线3：有案号才算真实案例）
    title: str = ""                        # 案件标题
    court: str = ""                        # 经办法院
    case_category: str = ""                # 案件类别（民事案件/行政案件…）
    cause: str = ""                        # 案由
    doc_type: str = ""                     # 文书种类（判决书/裁定书…）
    judgment_date: str = ""                # 裁判日期 yyyy-MM-dd
    summary: str = ""                      # 摘要/裁判要旨片段
    source_url: str = ""                   # 来源链接（若有）
    authoritative: bool = False            # 是否权威案例库（典型/参考案例）


@dataclass
class CaseSearchResult:
    grounded: bool = False                 # 是否拿到真实案例（有案号，红线3）
    cases: list[CaseResult] = field(default_factory=list)
    note: str = ""                         # 状态说明（未启用/门控/未命中/失败）
    blocked: bool = False                  # 因敏感度门控被拦（红线2）


# transport：把 yd_case_search 的参数字典发出去、拿回原始结果行（list[dict]）。
# 生产由接入层注入（MCP 桥 / HTTP 代理）；测试注入 stub。返回原始记录列表。
CaseTransport = Callable[[dict[str, Any]], list[dict[str, Any]]]


class CaseSearchProvider(Protocol):
    def search(self, query: str, *, mode: str = "semantic", top_k: int = 10,
               filters: dict[str, Any] | None = None) -> list[CaseResult]:
        """检索判例，返回真实命中列表。无结果返回 []。"""
        ...


class NullCaseSearch:
    """默认 provider：不检索、不编造。"""

    def search(self, query: str, *, mode: str = "semantic", top_k: int = 10,
               filters: dict[str, Any] | None = None) -> list[CaseResult]:
        return []


# ---- 元典返回字段 → CaseResult 的列名映射（兼容多种上游列名；CSV 表头可能中英文混排）----
_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "case_number": ("case_number", "案号", "ah", "case_no", "wsah"),
    "title": ("title", "标题", "案件名称", "bt", "ajmc", "case_title"),
    "court": ("court", "法院", "经办法院", "fy", "jbfy", "court_name"),
    "case_category": ("case_category", "案件类别", "ajlb", "wenshu_type"),
    "cause": ("cause", "案由", "ay", "causes"),
    "doc_type": ("doc_type", "文书种类", "wslb", "wszl", "doc_type_name"),
    "judgment_date": ("judgment_date", "裁判日期", "结案日期", "cprq", "jard", "judgmentdate"),
    "summary": ("summary", "摘要", "裁判要旨", "主要内容", "content", "bt_zy", "zy"),
    "source_url": ("source_url", "url", "链接", "source", "wj_url", "detail_url"),
}


def _pick(row: dict[str, Any], key: str) -> str:
    for alias in _FIELD_ALIASES[key]:
        v = row.get(alias)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _row_to_case(row: dict[str, Any], *, authoritative: bool) -> CaseResult:
    return CaseResult(
        case_number=_pick(row, "case_number"),
        title=_pick(row, "title"),
        court=_pick(row, "court"),
        case_category=_pick(row, "case_category"),
        cause=_pick(row, "cause"),
        doc_type=_pick(row, "doc_type"),
        judgment_date=_pick(row, "judgment_date"),
        summary=_pick(row, "summary"),
        source_url=_pick(row, "source_url"),
        authoritative=authoritative or bool(row.get("authoritative") or row.get("is_authoritative")),
    )


def parse_case_rows(rows: list[dict[str, Any]], *, authoritative: bool = False) -> list[CaseResult]:
    """把原始记录行解析为 CaseResult 列表，过滤无案号的空行（红线3：案号是真实凭据）。"""
    out: list[CaseResult] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        c = _row_to_case(row, authoritative=authoritative)
        if c.case_number or c.title:   # 至少有案号或标题才算一条可读案例
            out.append(c)
    return out


def parse_cases_csv(text: str, *, authoritative: bool = False) -> list[CaseResult]:
    """解析 yd_case_search 落盘的 CSV 文本为 CaseResult 列表（transport 落 CSV 时用）。"""
    if not text or not text.strip():
        return []
    reader = csv.DictReader(io.StringIO(text))
    return parse_case_rows(list(reader), authoritative=authoritative)


class YuandianCaseSearch:
    """元典判例检索（经 yd_case_search）。实际传输层可注入（见模块 docstring）。

    ``mode``：semantic（语义，默认）/ keyword_pt（普通库关键词）/ keyword_qw（权威库关键词）。
    """

    def __init__(self, transport: CaseTransport, *, default_mode: str = "semantic") -> None:
        self.transport = transport
        self.default_mode = default_mode

    def search(self, query: str, *, mode: str | None = None, top_k: int = 10,
               filters: dict[str, Any] | None = None) -> list[CaseResult]:
        mode = mode or self.default_mode
        params: dict[str, Any] = {"mode": mode, "top_k": top_k}
        if mode == "semantic":
            params["query"] = query
        else:
            params["full_text"] = query   # 关键词模式：全文关键词
        for k, v in (filters or {}).items():
            if v is not None:
                params[k] = v
        rows = self.transport(params)
        return parse_case_rows(rows, authoritative=(mode == "keyword_qw"))


@traced
def search_cases(
    query: str,
    *,
    sensitivity: Sensitivity = Sensitivity.GENERAL,
    settings: Settings | None = None,
    search: CaseSearchProvider | None = None,
    transport: CaseTransport | None = None,
    mode: str = "semantic",
    top_k: int = 10,
    filters: dict[str, Any] | None = None,
) -> CaseSearchResult:
    """检索参考判例（敏感度门控 + 不编造）。失败/未命中 → 空列表，绝不阻断常法审查。

    ``query`` 必须是案由/关键词/法律议题级摘要，**绝不含合同正文**（调用方负责；
    这里再做一道 PII/金额脱敏卫生兜底，复用 law_search 的 redact_query）。

    门控矩阵（2026-08-24 产品决策拍板「各档位对法宝都放行」后）：
    - 一般国内/含商业秘密：元典 transport 或法宝补位。
    - 涉密/海外敏感（COMPLIANT_ONLY）：**只放行北大法宝**（境内权威库），query 本就是
      议题级关键词、再叠加硬脱敏兜底；元典/其他外部检索仍禁——法宝未启用时保持 blocked。
    """
    settings = settings or get_settings()
    if not getattr(settings, "case_search_enabled", False):
        return CaseSearchResult(note="判例检索未启用（case_search_enabled=False），不返回参考判例。")

    from app.core.tools.pkulaw import PkulawCaseSearch, get_pkulaw_client, pkulaw_enabled

    # 涉密/海外敏感：法宝放行（境内权威库 + 议题级关键词 + 硬脱敏兜底），其他外部检索仍禁。
    if sensitivity in COMPLIANT_ONLY:
        if not pkulaw_enabled(settings):
            return CaseSearchResult(
                blocked=True,
                note=f"{sensitivity.value}：已禁用外部判例检索（红线2/合规），不返回参考判例。"
                     "（北大法宝为境内权威库、经拍板可对涉密放行——启用 pkulaw_enabled 即可用。）",
            )
        client = get_pkulaw_client(settings)
        if client is None:
            return CaseSearchResult(
                blocked=True,
                note=f"{sensitivity.value}：北大法宝已启用但 AI 网关凭据取不到，不返回参考判例。",
            )
        from app.core.llm.router import maybe_redact

        q, mapping, kinds, _ref = maybe_redact(sensitivity, query, hard=True)
        q = redact_query(q)
        try:
            cases = PkulawCaseSearch(client).search(q, mode=mode, top_k=top_k, filters=filters)
        except Exception as exc:  # noqa: BLE001 - 检索失败 → 空列表，不阻断、不编造
            return CaseSearchResult(note=f"判例检索失败（{type(exc).__name__}），不返回参考判例。")
        if not cases:
            return CaseSearchResult(note="判例检索未命中相关案例，不返回参考判例。")
        return CaseSearchResult(
            grounded=True, cases=cases,
            note=(f"经北大法宝检索到 {len(cases)} 条参考判例（境内权威库；仅供法务参考，非法律意见，须人工核实）；"
                  f"查询已硬脱敏（{len(kinds)} 类 {len(mapping)} 处占位）。"),
        )

    if search is None:
        if transport is None:
            # 元典传输层缺位 → 北大法宝判例检索（2026-08-24 接入）补位；仍未配置则退化为空，不编造。
            client = get_pkulaw_client(settings) if pkulaw_enabled(settings) else None
            if client is not None:
                search = PkulawCaseSearch(client)
            else:
                return CaseSearchResult(
                    note="判例检索传输层未配置（元典经 MCP/桥接入，后端进程内无直连），不返回参考判例。"
                )
        else:
            search = YuandianCaseSearch(transport)

    q = redact_query(query)  # 卫生兜底：去掉可能混入的 PII/金额
    try:
        cases = search.search(q, mode=mode, top_k=top_k, filters=filters)
    except Exception as exc:  # noqa: BLE001 - 检索失败 → 空列表，不阻断、不编造
        return CaseSearchResult(note=f"判例检索失败（{type(exc).__name__}），不返回参考判例。")

    if not cases:
        return CaseSearchResult(note="判例检索未命中相关案例，不返回参考判例。")
    return CaseSearchResult(
        grounded=True, cases=cases,
        note=f"经北大法宝检索到 {len(cases)} 条参考判例（仅供法务参考，非法律意见，须人工核实）。",
    )
