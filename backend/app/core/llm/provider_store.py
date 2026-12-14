"""Provider 档位解析：``resolve(tier)`` = 环境变量默认值 + DB 覆盖 + 按人取的网关 key。

三层，后一层盖前一层：

1. **环境变量 / .env**（``DOMESTIC_PROVIDER__*`` 等嵌套变量）—— 永远是默认值。
2. **``provider_override`` 表**（管理员在 /settings 页面改的）—— 某列为 NULL 就不覆盖。
   没写过这张表的环境行为跟以前完全一样。
3. **按人取的 AI 网关 key** —— 该档 ``use_gateway_key=True`` 时，``api_key`` 换成当前
   用户在网关的那把（见 ``app/core/llm_key.py``），配置里填的 api_key 不再被使用。

关于第 2 层的历史：2026-09-02 删过一次热改层（0016 建 app_kv、0017 当天 drop），理由是
「落盘要挂 PVC，backend 有状态」和「生产从没用过」。这次不落盘、走 PG，第一条不成立；
接网关之后模型和 team 白名单会变，第二条也失效了。

为什么整个是**请求级作用域**（不是进程级缓存、也不是全局单例）
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
一个请求进来时读一次覆盖快照，请求期间所有解析都用这一份，请求结束丢掉。三件事一起解决：

* **多副本下不会新旧配置并存。** 进程级缓存的话，管理员改完设置，别的副本要等重启才看到。
  请求级的最大陈旧窗口就是「一个在途请求的时长」—— 那是物理下限，任何方案都消不掉。
  不需要 TTL、不需要副本间通信、不需要改完滚 Pod。
* **一次审查十几次构造塌成一次查库。** 以前一次审查会构造十几个 ``LLMClient``，每个都带
  一个 ``httpx.Client`` 连接池。现在同一档在同一请求内复用一个。
* **多用户会话隔离。** 全局单例在这里是**错的**：key 变成按人取之后，一个进程内同时跑着
  多个用户的请求，共用一个 client 会把 A 的 key 用在 B 的请求上。请求级天然隔离。

为什么用户也走 contextvar：``LLMClient`` 在十几处被构造，散在 extractor / rules executors /
agent backend / multimodal 里，那些函数本身跟「谁在用」无关，把用户一路穿参数下去要改一遍
全链路。已确认本服务**没有任何后台任务**（无定时器、无 celery、无 BackgroundTasks，生产
容器只跑 uvicorn），所以每次调模型都必然在请求上下文里 —— 取不到用户只会是编程错误，
那时候明确报错，不静默用空 key。

红线2 守护点：涉密档由路由层 ``assert_compliant_for_sensitive`` 阻断（判的是 base_url+model
跟 ``compliant_tier`` 那档一不一致，不看 is_external）。``is_external`` 不进覆盖表 ——
脱敏逻辑按原有的来。
"""
from __future__ import annotations

import contextvars
import hashlib
import hmac
import threading
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import ProviderConfig, Settings, get_settings
from app.core import llm_key

# adversarial = 对抗复核异构档（SPEC-19 v2）：不进路由降级链（select_provider 只认
# local/domestic/frontier），仅由对抗复核服务显式取用。
TIERS: tuple[str, ...] = ("local", "domestic", "frontier", "adversarial")



@dataclass
class _Scope:
    """一个请求期间的 LLM 上下文。由 ``begin_request`` 建、``end_request`` 拆。"""

    external_user_id: str | None = None
    identity_source: str | None = None
    canonical_employee_no: str | None = None
    overrides: dict[str, dict] | None = None     # None = 这个请求还没查过库
    clients: dict[str, object] = field(default_factory=dict)   # tier -> LLMClient
    clients_lock: threading.Lock = field(default_factory=threading.Lock)
    gateway_key: str | None = None               # None = 这个请求还没向用户中心要过


_SCOPE: contextvars.ContextVar[_Scope | None] = contextvars.ContextVar("llm_scope", default=None)


class NoCurrentUser(RuntimeError):
    """走 AI 网关但取不到当前用户。只会在请求上下文外调模型时发生 —— 那是编程错误。"""


def begin_request() -> contextvars.Token:
    """请求入口调。返回的 token 交给 ``end_request``。"""
    return _SCOPE.set(_Scope())


def end_request(token: contextvars.Token) -> None:
    """请求出口调：关掉这次请求建的连接池，再把上下文还原。

    关闭的责任从调用点搬到了这里。以前每处都是 ``with LLMClient(...) as client:``，各关各的；
    现在同一档在同一请求内共享一个，**调用点不能再用 ``with``** —— 第一个 with 退出就会把
    共享的那个关掉，同一请求里后面的调用全拿到已关闭的连接池。所以那些调用点改成直接
    ``client = provider_store.client_for(provider)``，关闭只在这一处。
    """
    scope = _SCOPE.get()
    if scope is not None:
        for c in scope.clients.values():
            close = getattr(c, "close", None)
            if close is not None:
                try:
                    close()
                except Exception:  # noqa: BLE001  # 关连接池失败不该影响这次响应
                    pass
        scope.clients.clear()
    _SCOPE.reset(token)


def set_current_user(
    external_user_id: str | None,
    db: Session | None = None,
    *,
    identity_source: str | None = "yonyou",
    canonical_employee_no: str | None = None,
) -> None:
    """把当前用户 + 本次请求的覆盖快照挂进上下文。请求外调用是空操作。

    快照在这里读而不是在中间件里：中间件手上没有 db session，而这个函数由 ``get_current_user``
    调用，session 正好在手。顺带把「一个请求查一次覆盖表」落到了鉴权那一次查询旁边，
    不认证的路径（healthz / login / 静态）一次库都不多查。
    """
    scope = _SCOPE.get()
    if scope is not None:
        scope.external_user_id = external_user_id or None
        scope.identity_source = identity_source or None
        scope.canonical_employee_no = canonical_employee_no or None
        if db is not None:
            _overrides(db)


def _overrides(db: Session | None) -> dict[str, dict]:
    scope = _SCOPE.get()
    if scope is not None and scope.overrides is not None:
        return scope.overrides          # 本次请求已经查过，直接用
    if db is None:
        # 没给 session：当作「没有覆盖」，**不缓存这个结论** —— 否则同一个请求里后面
        # 那些带 db 的调用点也拿不到覆盖值了。别在这里自己开库连接：resolve() 在很深的
        # 调用链里被调，偷偷建 session 会漏连接。
        return {}
    from app.models import ProviderOverride

    rows = db.execute(select(ProviderOverride)).scalars().all()
    result = {
        r.tier: {
            k: v
            for k, v in (
                ("base_url", r.base_url), ("model", r.model), ("api_key", r.api_key),
                ("api_style", r.api_style), ("timeout_seconds", r.timeout_seconds),
                ("max_retries", r.max_retries), ("no_cache", r.no_cache),
                ("enabled", r.enabled), ("use_gateway_key", r.use_gateway_key),
            )
            if v is not None                      # NULL = 不覆盖这一项
        }
        for r in rows
    }
    if scope is not None:
        scope.overrides = result
    return result


def overrides_of(tier: str, db: Session | None = None) -> dict:
    """这一档哪几项来自覆盖表（/settings 要能标出「改过」与「来自环境变量」）。"""
    return dict(_overrides(db).get(tier) or {})


def reload_overrides(db: Session) -> None:
    """写完覆盖表后刷新本次请求的快照 —— 否则这一次响应回的还是写之前的值。"""
    scope = _SCOPE.get()
    if scope is not None:
        scope.overrides = None
    _overrides(db)


def resolve(tier: str, settings: Settings | None = None, db: Session | None = None,
            *, with_key: bool = True) -> ProviderConfig:
    """``with_key=False`` = 只要这一档的配置长什么样，不要能用的 key。

    /settings 页面就是这种：它渲染的是端点和模型，不该为了显示一行字去替当前用户取一把
    网关 key —— 本地密码账号（admin/faw/cw）根本没有统一登录映射，取不到，整页会 500。
    """
    settings = settings or get_settings()
    base: ProviderConfig = getattr(settings, f"{tier}_provider")
    over = dict(_overrides(db).get(tier) or {})
    use_gateway_key = bool(over.pop("use_gateway_key", False))

    # name 始终归一为档位名：经 .env 嵌套变量（DOMESTIC_PROVIDER__BASE_URL 等）配置时，pydantic
    # 用嵌套字段重建 ProviderConfig，未给 __NAME 则落到类默认 "local" → domestic/frontier 会被
    # 错标成 local（污染 /settings 显示、红线2 报错文案、审计端点名）。按 tier 校正。
    merged = base.model_copy(update={**over, "name": tier})
    if not use_gateway_key:
        return merged
    if not with_key:
        return merged.model_copy(update={"api_key": ""})

    # 走网关：key 按人取，配置里填的那个不再被使用（界面上那栏也是置灰的）。
    scope = _SCOPE.get()
    if scope is None:
        raise NoCurrentUser(
            f"档位 '{tier}' 配了走 AI 网关，但当前不在请求上下文里，取不到用户 —— "
            "本服务不该有脱离请求的模型调用"
        )
    if not scope.external_user_id:
        # 在请求里但这个人没有 SSO 映射：本地密码账号（admin/faw/cw）就是这样。不是编程错误，
        # 跟 llm_key 那边「用户中心查不到你」同一句话、同一个码，别让他看见 500。
        raise llm_key.LlmKeyError("这个账号没有统一登录映射，请从友空间重新进入本系统", status=403)
    # 一个请求最多要一次，请求结束就丢（不做进程级长缓存：网关那边删掉 key 之后，攥着旧值的
    # 副本会一直 401 到 pod 重启。重取会让用户中心「先查后建」把它照原值重建回来）。
    # 失败不写进 scope：第一次要不到多半是权限还没配好，缓存失败等于配好了他也用不了。
    if scope.gateway_key is None:
        scope.gateway_key = llm_key.fetch_key(scope.external_user_id, src=scope.identity_source or "yonyou")
    return merged.model_copy(update={"api_key": scope.gateway_key})


def deepseek_user_id_for(provider: ProviderConfig) -> str | None:
    if not provider.deepseek_user_id_enabled:
        return None
    scope = _SCOPE.get()
    if scope is None:
        raise NoCurrentUser("DeepSeek user_id 隔离只能在已认证的请求上下文中使用")
    if not scope.canonical_employee_no:
        raise llm_key.LlmKeyError("用户中心未提供可跨来源对应的真实工号，无法启用 DeepSeek 用户隔离", status=403)
    secret = get_settings().deepseek_user_id_hmac_secret
    if not secret:
        raise llm_key.LlmKeyError("DeepSeek 用户隔离未配置：请设置 deepseek_user_id_hmac_secret", status=503)
    digest = hmac.new(
        secret.encode("utf-8"),
        f"deepseek:{scope.canonical_employee_no}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"ds_v1_{digest}"


def _client_for_provider(provider: ProviderConfig):
    from app.core.llm.client import LLMClient

    deepseek_user_id = deepseek_user_id_for(provider)
    if deepseek_user_id is None:
        return LLMClient(provider)
    return LLMClient(provider, deepseek_user_id=deepseek_user_id)


def client_for(provider: ProviderConfig):
    """本次请求内该档的 ``LLMClient``，**同一请求复用同一个**。

    按 ``provider.name`` 归档 —— ``resolve()`` 把 name 归一成了档位名，所以调用点手上
    那个 provider 无论来自 ``select_provider`` 还是直接 ``resolve``，都自带档位身份，
    不用再把 tier 一路穿下来。名字不是已知档位（测试里手搓的 ProviderConfig）→ 不入缓存。

    **不能做成进程级单例**：key 按人取之后，一个进程内同时跑着多个用户的请求，共用一个
    client 会把 A 的 key 用在 B 的请求上。请求级才是对的隔离粒度。

    **调用点不要再写 ``with``**：返回的是共享实例，with 退出会把它关掉，同一请求里后面的
    调用就拿到已关闭的连接池了。关闭统一由 ``end_request`` 负责。

    请求上下文外调用会退化成「每次新建」并且**没人关** —— 那是测试和离线脚本的场景，
    让它能跑；生产代码别依赖这个行为（生产没有脱离请求的模型调用，见模块头）。
    """
    scope = _SCOPE.get()
    if scope is None or provider.name not in TIERS:
        return _client_for_provider(provider)
    # 同一请求可能从多个工作线程同时进来；dict.setDefault 只能保证最终值，不会阻止多个
    # LLMClient/httpx 连接池被先构造再丢弃。这个锁仅作用于该请求，不会串行化不同用户。
    with scope.clients_lock:
        cached = scope.clients.get(provider.name)
        if cached is None:
            cached = _client_for_provider(provider)
            scope.clients[provider.name] = cached
        return cached


class LlmScopeMiddleware:
    """请求级 LLM 作用域的挂载点。**纯 ASGI，不是 BaseHTTPMiddleware**。

    差别在 SSE：``BaseHTTPMiddleware.dispatch`` 拿到响应对象就返回了，body 是之后才被消费的
    —— 在那里 ``end_request`` 会在流还没开始推的时候就把连接池关掉。纯 ASGI 的
    ``await self.app(...)`` 要等 body 全部 send 完才返回，作用域正好盖住整个流。
    （同一个坑 2026-09-04 在 yield 依赖上踩过一次，见 ``db.new_session_like``。）
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        token = begin_request()
        try:
            await self.app(scope, receive, send)
        finally:
            end_request(token)


def scoped(fn):
    """把当前的 LLM 作用域带进线程池。**在提交方线程上调用**（取的是那时的上下文）。

    ``contextvars`` 不跨线程 —— 工作线程起手是空上下文，``_SCOPE.get()`` 会拿到 None，
    于是走网关的档在线程里全部 ``NoCurrentUser``，client 也退化成每次新建且没人关。
    规则引擎、审查 SSE、对抗复核这三处都在线程池里调模型，提交时都得包一层。

    不用 ``copy_context()``：那东西复制的是**调用它的那一刻**的上下文，在工作线程里调等于
    复制了个空的；而在提交方复制一次又不能给多条任务共用（同一个 Context 不能被两个线程
    同时 enter）。直接搬这一个变量最省事，工作线程复用前也一定 reset 干净。
    """

    scope = _SCOPE.get()

    def _run(*args, **kwargs):
        token = _SCOPE.set(scope)
        try:
            return fn(*args, **kwargs)
        finally:
            _SCOPE.reset(token)

    return _run
