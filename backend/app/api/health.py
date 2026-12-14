"""健康检查路由。"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter

from app.config import get_settings

router = APIRouter(tags=["health"])


@router.get("/healthz")
@traced
async def healthz() -> dict[str, str]:
    """**必须是 async**：同步 ``def`` 端点跑在 anyio 线程池里，而审查是同步长请求

    （一次占 1 个线程、SSE 占 2 个，十几秒到两分钟不放）。业务把线程池占满时，同步的
    healthz 就跟着排队 → readiness 探针 3 秒超时连续失败 → pod 被摘出 endpoints →
    **明明在正常干活的服务对所有人 503**，接着 liveness 失败把它重启，在跑的审查全丢。
    协程直接在事件循环上跑，不进线程池，所以探针永远问得到"你还活着吗"。
    这里不查库、不调外部，纯读内存配置 —— 保持这样，别在探针里加 DB 检查（那又会被
    连接池排队卡住，把"库慢"放大成"服务死"）。
    """
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.app_name,
        "environment": settings.environment,
    }
