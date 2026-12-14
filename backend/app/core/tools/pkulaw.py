"""北大法宝 MCP 接入（法规语义检索 + 判例检索，经 AI 网关 LiteLLM）。

补"本地法条库覆盖有限（32 部）+ 判例完全缺失"的缺口。北大法宝是境内权威法律数据服务
（580万+ 法规 / 1.7亿+ 案例），返回带时效性/效力位阶/官方链接的真实法条与判例原文。

流量走法（2026-09-09）：本服务**不再直连** apim-gateway.pkulaw.com，也不再持有
PKULAW_TOKEN。调用打到 LiteLLM 的 ``/mcp-rest/tools/call``，鉴权用当前用户的网关
虚拟 key（跟调模型同一把，按人计额度）。法宝 token 配在网关 MCP 服务上。

网关侧要先登记（LiteLLM UI → MCP Servers → Add，或 config.yaml ``mcp_servers``）：
  alias / server_id = ``pkulaw``
  url               = https://apim-gateway.pkulaw.com/mcp-law-agg/mcp
  transport         = http
  auth_type         = bearer_token
  auth_value        = <PKULAW_TOKEN>

工具名仍是法宝官方全名（2026-08-24 实测，勿凭记忆改）：
  mcp-law-search-service.search_article / get_article
  mcp-case-search-service.search_case
``search_article`` 不传 timeliness 会混入「废止或失效」旧解释 → 默认强制现行有效（红线3）。
``get_article`` 对不存在条文返回空 article 字段（HTTP 200）→ 以原文非空判定命中。

红线：
- 红线2：上游 COMPLIANT_ONLY 门控原样生效（涉密/海外敏感在 web_search_law / search_cases
  入口处拦截，本模块不重复判断）。query 硬脱敏发生在出本服务之前，网关只看到占位后的查询。
- 红线3：只有拿到真实命中（法条原文非空 / 判例有案号或标题）才算 grounded；未启用/门控/
  未命中/失败一律如实说明，绝不编造。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
import threading
from typing import Any

import httpx

# LiteLLM 上登记的 alias，跟 REST 的 server_id 对上。改名要两边一起改。
MCP_SERVER_ID = "pkulaw"
MCP_REST_PATH = "/mcp-rest/tools/call"

TOOL_SEARCH_ARTICLE = "mcp-law-search-service.search_article"
TOOL_GET_ARTICLE = "mcp-law-search-service.get_article"
TOOL_SEARCH_CASE = "mcp-case-search-service.search_case"

TIMELINESS_VALID = "现行有效"


class PkulawError(RuntimeError):
    """北大法宝调用失败（网络/鉴权/协议错误）。"""


def gateway_root(base_url: str) -> str:
    """provider 的 base_url 带 ``/v1``（OpenAI 兼容），MCP REST 在网关根上。"""
    u = (base_url or "").rstrip("/")
    if u.endswith("/v1"):
        u = u[:-3]
    return u


def gateway_tier_for_mcp(settings=None) -> str | None:
    """哪一档勾了「经 AI 网关取 key」。优先合规档（涉密也走同一把网关）。"""
    from app.core.llm import provider_store

    settings = settings or get_settings_safe()
    order: list[str] = []
    ct = getattr(settings, "compliant_tier", None)
    if ct:
        order.append(ct)
    for t in provider_store.TIERS:
        if t not in order:
            order.append(t)
    for t in order:
        if provider_store.overrides_of(t).get("use_gateway_key"):
            return t
    return None


def _http_error_hint(exc: httpx.HTTPStatusError) -> str:
    resp = getattr(exc, "response", None)
    if resp is None:
        return ""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001  # 对方不一定回 JSON
        return ""
    if not isinstance(body, dict):
        return ""
    detail = body.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("message") or detail.get("error") or "")
    if isinstance(detail, str):
        return detail
    return ""


def _tool_result(payload: dict) -> dict:
    """LiteLLM REST 把 CallToolResult 放顶层；旧 JSON-RPC 包在 result 里。两种都认。"""
    inner = payload.get("result")
    if isinstance(inner, dict) and "content" in inner:
        return inner
    return payload


class PkulawMcpClient:
    """经 LiteLLM ``/mcp-rest/tools/call`` 调北大法宝工具。

    ``token`` 是当前用户的网关虚拟 key，不是法宝 token。
    线程安全：threading.local 按线程持有 httpx.Client（内规并发判定跑在线程池里）。
    """

    def __init__(self, token: str, *, base_url: str = "",
                 timeout: float = 30.0, server_id: str = MCP_SERVER_ID) -> None:
        if not token or not token.strip():
            raise PkulawError("AI 网关 key 为空")
        self.token = token.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.server_id = server_id
        self._local = threading.local()

    def _client(self) -> httpx.Client:
        c = getattr(self._local, "client", None)
        if c is None:
            bearer = f"Bearer {self.token}"
            c = httpx.Client(
                timeout=self.timeout,
                headers={
                    "Authorization": bearer,
                    "x-litellm-api-key": bearer,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            self._local.client = c
        return c

    @traced
    def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        """调一个 MCP 工具，返回 content[0].text 的 JSON 解析结果（非 JSON 文本原样返回，
        空内容返回 None）。isError=true 抛 PkulawError。"""
        try:
            r = self._client().post(
                self.base_url + MCP_REST_PATH,
                json={"server_id": self.server_id, "name": name, "arguments": args})
            r.raise_for_status()
            d = r.json()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            hint = _http_error_hint(exc)
            extra = f"：{hint}" if hint else ""
            if code in (401, 403):
                raise PkulawError(
                    f"AI 网关鉴权失败（HTTP {code}），检查网关 key 与北大法宝 MCP 权限{extra}"
                ) from exc
            raise PkulawError(f"AI 网关 MCP HTTP {code}{extra}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise PkulawError(f"北大法宝调用失败（{type(exc).__name__}）") from exc
        result = _tool_result(d if isinstance(d, dict) else {})
        if result.get("isError"):
            text = "".join(
                c.get("text", "") for c in result.get("content") or [] if isinstance(c, dict))
            raise PkulawError(text or "unknown error")
        content = result.get("content") or []
        text = ""
        if content and isinstance(content[0], dict):
            text = content[0].get("text", "") or ""
        if not text.strip():
            structured = result.get("structuredContent")
            return structured if structured is not None else None
        try:
            return json.loads(text)
        except ValueError:
            return text

    def search_articles(self, query: str, *, size: int = 10,
                        timeliness: str | None = TIMELINESS_VALID,
                        lib: str | None = None) -> list[dict[str, Any]]:
        """语义检索法条。默认只取「现行有效」（timeliness 过滤，红线3：不引已废止依据）。

        返回字段（实测）：gid/title/article/doc_no/timeliness/effectiveness/
        issue_department/issue_date/lib/url——官方原文 + pkulaw.com 可溯源链接。
        """
        args: dict[str, Any] = {"text": query, "size": max(1, min(size, 20))}
        if timeliness is not None:
            args["timeliness"] = timeliness
        if lib:
            args["lib"] = lib
        data = self.call_tool(TOOL_SEARCH_ARTICLE, args)
        if isinstance(data, str):
            raise PkulawError(data)
        return data if isinstance(data, list) else []

    def get_article(self, title: str, number: str) -> dict[str, Any] | None:
        """按法规标题+条号精确取条。不存在时官方返回空 article 字段 → 这里返回 None。"""
        data = self.call_tool(TOOL_GET_ARTICLE, {"title": title, "number": number})
        if isinstance(data, str):
            raise PkulawError(data)
        if not isinstance(data, dict) or not (data.get("article") or "").strip():
            return None
        return data

    def search_cases(self, query: str, *, size: int = 10,
                     case_type: str | None = None) -> list[dict[str, Any]]:
        """语义检索司法案例。返回字段（实测）：gid/title/case_number/case_type/doc_type/
        courthouse_name/decision_date/cause_of_action/ascertain/identified/referee_result/url/
        case_grade。"""
        args: dict[str, Any] = {"text": query, "size": max(1, min(size, 20))}
        if case_type:
            args["case_type"] = case_type
        data = self.call_tool(TOOL_SEARCH_CASE, args)
        if isinstance(data, str):
            raise PkulawError(data)
        return data if isinstance(data, list) else []


# ---- 插口适配 ──────────────────────────────────────────────────────────


class PkulawLawSearch:
    """填 ``LawSearchProvider`` 插口：search(query) → (综合答案文本, 来源列表)。

    把语义检索命中的真实法条拼成 answer 文本（含条文原文+时效性+效力位阶），来源取官方
    pkulaw.com 链接——sources 非空才被 web_search_law 认定 grounded（红线3 判定一行不改）。
    """

    def __init__(self, client: PkulawMcpClient, *, size: int = 8) -> None:
        self.client = client
        self.size = size

    def search(self, query: str) -> tuple[str, list]:
        from app.core.tools.law_search import LawSource

        rows = self.client.search_articles(query, size=self.size)
        sources: list[LawSource] = []
        lines: list[str] = []
        for row in rows:
            title = (row.get("title") or "").strip()
            article_text = (row.get("article") or "").strip()
            url = (row.get("url") or "").strip()
            if not article_text:
                continue  # 无正文的检索附条（期刊等）不进答案
            head = f"{title}"
            meta = [row.get("effectiveness") or "", row.get("doc_no") or ""]
            meta = [m for m in meta if m]
            if meta:
                head += f"（{'，'.join(meta)}）"
            no = ""
            art = article_text.split("　")[0].split("　")[0]
            if art.startswith("第") and len(art) <= 12:
                no = " " + art
            lines.append(f"{head}{no}：{article_text}")
            if url:
                sources.append(LawSource(url=url, title=title))
        return "\n\n".join(lines), sources


class PkulawCaseSearch:
    """填 ``CaseSearchProvider`` 插口：法宝判例 → CaseResult（复用元典字段映射管线）。

    字段映射（实测响应）：courthouse_name→court、cause_of_action→cause、decision_date→
    judgment_date、identified/referee_result→summary。case_grade 含「普通案例」以外的值
    （指导性案例/公报案例等）视为权威库 authoritative=True。
    """

    _NON_ORDINARY_GRADE = ("指导", "公报", "参考", "典型")

    def __init__(self, client: PkulawMcpClient, *, size: int = 5) -> None:
        self.client = client
        self.size = size

    def search(self, query: str, *, mode: str = "semantic", top_k: int = 10,
               filters: dict[str, Any] | None = None) -> list:
        from app.core.tools.case_search import CaseResult

        rows = self.client.search_cases(query, size=min(top_k, self.size) or self.size)
        out: list[CaseResult] = []
        for row in rows:
            grade = (row.get("case_grade") or "").strip()
            authoritative = any(k in grade for k in self._NON_ORDINARY_GRADE)
            summary_parts = [
                row.get(k) for k in ("ascertain", "identified") if (row.get(k) or "").strip()
            ]
            out.append(CaseResult(
                case_number=(row.get("case_number") or "").strip(),
                title=(row.get("title") or "").strip(),
                court=(row.get("courthouse_name") or "").strip(),
                case_category=(row.get("case_type") or "").strip(),
                cause=(row.get("cause_of_action") or "").strip(),
                doc_type=(row.get("doc_type") or "").strip(),
                judgment_date=(row.get("decision_date") or "").strip(),
                summary="\n".join(str(p) for p in summary_parts)[:1500],
                source_url=(row.get("url") or "").strip(),
                authoritative=authoritative,
            ))
        # parse_case_rows 的过滤逻辑这里内联：有案号或标题才算一条可读案例（红线3）
        return [c for c in out if c.case_number or c.title]


def get_pkulaw_client(settings=None) -> PkulawMcpClient | None:
    """用当前用户的网关 key 构造客户端。取不到（没勾走网关 / 没登录映射 / 网关挂了）→ None，
    调用方诚实降级，不报错中断审查。"""
    settings = settings or get_settings_safe()
    from app.core import llm_key
    from app.core.llm import provider_store

    tier = gateway_tier_for_mcp(settings)
    if not tier:
        return None
    try:
        cfg = provider_store.resolve(tier, settings=settings, with_key=True)
    except (provider_store.NoCurrentUser, llm_key.LlmKeyError):
        return None
    root = gateway_root(cfg.base_url)
    key = (cfg.api_key or "").strip()
    if not root or not key:
        return None
    return PkulawMcpClient(key, base_url=root)


def get_settings_safe():
    from app.config import get_settings
    return get_settings()


def pkulaw_enabled(settings=None) -> bool:
    settings = settings or get_settings_safe()
    return bool(getattr(settings, "pkulaw_enabled", False))
