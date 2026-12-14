"""FastAPI 单体入口。"""
from __future__ import annotations

import logging

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import attachments, audit_export, auth, clauses, compare, contracts, copilot, dashboard, draft, eval as eval_api, features, feedback, health, integration, key_info, laws, review, review_history, rules, settings as settings_api, templates, users, webhooks
from app.config import DEFAULT_JWT_SECRET, get_settings
from app.core.contract_lock import CoordinationUnavailable
from app.core.llm_key import LlmKeyError
from app.core.roles import Role
from app.deps import require_role
from app.logging_config import setup_logging
from app.api import telemetry
from app.api import opinion_templates, upstream
from app.request_tracing import traced



@asynccontextmanager
async def _lifespan(_: FastAPI):
    """启动时把同步端点的线程池从 40 抬到 100。

    本服务几乎全是同步 ``def`` 端点，而审查是**长**同步请求：一次占 1 个线程（SSE 占 2 个），
    十几秒到两分钟不放。40 个听着不少，二十几个人同时审查就见底，之后所有请求（包括别人
    只是打开列表页）都在排队 —— 表现是"整个系统卡住"，而 CPU 闲着。
    线程很便宜：它们 99% 的时间阻塞在 LLM 的 socket 上，不占 CPU、GIL 也不挡。真正的天花板
    是连接池和 PgBouncer（见 db.py），不是这里。
    探针不吃这个池（healthz 是 async），所以放宽它不是拿探活换吞吐。
    """
    import anyio.to_thread

    anyio.to_thread.current_default_thread_limiter().total_tokens = 100
    yield


def _saturation() -> dict:
    """并发天花板读数：线程池 + DB 连接池（拿不到就如实 None，不猜）。"""
    out: dict[str, object] = {}
    try:
        import anyio.to_thread

        lim = anyio.to_thread.current_default_thread_limiter()
        out["threads"] = {"in_use": lim.borrowed_tokens, "total": lim.total_tokens}
    except Exception:  # noqa: BLE001 - 不在事件循环里（同步端点里其实拿得到，兜底而已）
        out["threads"] = None
    try:
        from app.db import engine

        p = engine.pool
        out["db_pool"] = {"checked_out": p.checkedout(), "size": p.size(),
                          "overflow": p.overflow()}
    except Exception:  # noqa: BLE001 - sqlite 的池没有这些方法
        out["db_pool"] = None
    return out


# JWT 密钥防呆：非开发/测试环境下，绝不允许用默认值或过短密钥签发 token——
# 否则任何人都能伪造管理员身份（含合同数据的操作权限）。失败关闭：不配就不起，pod CrashLoop
# 并在日志里说清楚（deploy 仓 base/env-secret.yaml 补 JWT_SECRET）。只拦服务进程 —— alembic /
# 脚本用不到 JWT，所以不放进 Settings 校验器，免得迁移 Job 被无关的键卡住。
def _assert_secret_strength(settings) -> None:
    env = (getattr(settings, "environment", "") or "").lower()
    if env in ("dev", "development", "test", "testing", ""):
        return  # 本地/测试允许默认密钥，不挡开发
    secret = settings.jwt_secret or ""
    if secret == DEFAULT_JWT_SECRET:
        raise RuntimeError(
            f"环境 environment={settings.environment!r} 下 jwt_secret 仍是默认值，"
            "任何人可伪造管理员 token。请注入强随机 JWT_SECRET（如 openssl rand -hex 32）后再启动。"
        )
    if len(secret) < 32:
        raise RuntimeError(
            f"环境 environment={settings.environment!r} 下 jwt_secret 长度过短（{len(secret)}<32 字符），"
            "不满足 HS256 抗暴力破解要求，请把 JWT_SECRET 换成 ≥32 字节强随机密钥。"
        )


def create_app() -> FastAPI:
    setup_logging()
    settings = get_settings()
    _assert_secret_strength(settings)
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description=(
            "ClauseLens 合同审查与起草 · 开放 API。\n\n"
            "**通用上游接入**：OA、ERP、CLM 可提交合同，不依赖指定供应商。契约见 `UPSTREAM-INTEGRATION.md`。\n\n"
            "- 认证：`POST /auth/login` 取 JWT，后续请求带 `Authorization: Bearer <token>`。\n"
            "- 接入：`POST /integration/v1/contracts`；审查按现有接口显式触发。\n"
            "- 数据安全：涉密/海外敏感合同的 LLM 调用只走配置的合规端点（路由层硬约束）；"
            "Webhook payload 只含审查元数据，绝不含合同正文。"
        ),
        contact={"name": "ClauseLens"},
        openapi_tags=[
            {"name": "auth", "description": "认证：登录取 JWT / 当前用户"},
            {"name": "integration", "description": "通用上游系统接入（v1）"},
            {"name": "contracts", "description": "合同接入：文本/文件上传、要素抽取（正则优先 + LLM 补缺）"},
            {"name": "review", "description": "双层审查：内规（SSE 逐条进度）+ 常法（grounding 不编造）"},
            {"name": "review-history", "description": "历史审核记录：列表/详情/删除"},
            {"name": "draft", "description": "合同起草：模板+修订意见+要点 → 修订版合同（可贴 playbook 立场）"},
            {"name": "copilot", "description": "AI 副驾：划选即问（解释/找内规/找常法/改写）"},
            {"name": "compare", "description": "合同比对：条款级增删改对照"},
            {"name": "clauses", "description": "标准条款库：法务自助维护 + 风险触发推荐"},
            {"name": "rules", "description": "内规规则库后台：浏览/导入/批量启停/playbook 立场"},
            {"name": "laws", "description": "常法库：法条切分入库/语义检索"},
            {"name": "feedback", "description": "审查纠错：误判/漏判反馈 → 晶体化为新规则"},
            {"name": "eval", "description": "评测与质量门槛：金标准评测 + go/no-go"},
            {"name": "dashboard", "description": "首页驾驶舱：态势/待办聚合"},
            {"name": "webhooks", "description": "Webhook 订阅：审查完成/高风险事件推送（HMAC 签名）"},
            {"name": "settings", "description": "系统设置：LLM provider 三档 / 智能体开关（管理员）"},
            {"name": "health", "description": "健康检查"},
        ],
        redoc_url=None,
        lifespan=_lifespan,
    )

    @app.exception_handler(CoordinationUnavailable)
    async def _coordination_unavailable(_: Request, exc: CoordinationUnavailable) -> JSONResponse:
        """分布式锁/全局闸失联时失败关闭，绝不退回各 Pod 的内存锁。"""
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    # LLM 请求级作用域（按人取网关 key + 一档一个连接池）。先加 = 最内层，紧贴路由。
    from app.core.llm.provider_store import LlmScopeMiddleware

    app.add_middleware(LlmScopeMiddleware)

    # 观测性（P1.5）：请求 ID/trace + 访问日志 + metrics；Sentry 可选（配 DSN 即启用）。
    from app.core.observability import ObservabilityMiddleware, metrics, setup_sentry

    if setup_sentry(settings.sentry_dsn, settings.environment):
        logging.getLogger(__name__).info("Sentry 已启用 env=%s", settings.environment)
    app.add_middleware(ObservabilityMiddleware)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=settings.cors_origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id", "X-Request-ID"],
    )

    @app.get("/metrics", include_in_schema=False)
    @traced
    def _metrics(_: object = Depends(require_role(Role.ADMIN))):
        """轻量进程指标（请求数/延迟分位/LLM 调用），供运营排障读数。

        **管理员限定**：原先无需鉴权——它会跟着 ingress 一起出去，把模型名、各端点延迟
        与调用量报给任何人。真要给 Prometheus 抓，另开一条带 token 的路，别把口敞着。

        另外报两个**并发天花板**的读数（多用户卡住时先看它们，别猜）：
        ``saturation.threads`` 同步端点线程池（长审查一次占 1-2 个，见 main._widen_thread_pool），
        ``saturation.db_pool`` 连接池占用（见 db.py；正常应接近 0，因为长 LLM 阶段不持连接）。
        """
        snap = metrics.snapshot()
        snap["saturation"] = _saturation()
        return snap

    @app.get("/mem", include_in_schema=False)
    @traced
    def _mem():
        """进程内存读数（RSS MB），供排障 OOM（status 137）。Linux 读 /proc，其他平台读 resource。
        无需鉴权（无敏感数据，仅一个数字）。"""
        try:
            with open("/proc/self/status") as f:
                for line in f:
                    if line.startswith("VmRSS"):
                        rss_mb = int(line.split()[1]) / 1024
                        return {"rss_mb": round(rss_mb, 1)}
        except OSError:
            pass
        import resource
        rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
        return {"rss_mb": round(rss_mb, 1)}

    @app.exception_handler(LlmKeyError)
    def _llm_key_error(_: Request, exc: LlmKeyError) -> JSONResponse:
        """取不到网关 key 不是 500：401 是运维配错、403 是这个人要去申请权限、502 是上游不通,
        三条要说的话完全不一样，`LlmKeyError` 一路带着码和文案，这里如实转出去。"""
        logging.getLogger(__name__).warning("AI 网关 key 取不到（HTTP %s）：%s", exc.status, exc.detail)
        return JSONResponse(status_code=exc.status, content={"detail": exc.detail})


    for module in (health, auth, users, features, rules, laws, clauses, compare, contracts, attachments, key_info, review, review_history, dashboard, copilot, draft, upstream, eval_api, settings_api, feedback, webhooks, templates, audit_export):
        app.include_router(module.router)
    if settings.legacy_upstream_adapter_enabled:
        app.include_router(integration.router)
    app.include_router(telemetry.router)
    app.include_router(opinion_templates.router)
    logging.getLogger(__name__).info("应用初始化完成 app=%s env=%s", settings.app_name, settings.environment)
    from app.request_tracing import setup_tracing
    setup_tracing(app)
    return app


app = create_app()
