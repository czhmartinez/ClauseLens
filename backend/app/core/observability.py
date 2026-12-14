"""观测性（P1.5）：请求 ID/trace 贯穿 + 访问日志 + 轻量 metrics + 可选 Sentry。

零重依赖、生产可用：
- ``request_id_var``：每请求一个 uuid，contextvar 贯穿（日志 record、响应头 X-Request-ID）。
- ``Metrics``：进程内累计（请求数/按路径状态码/延迟直方/LLM 调用与延迟），``GET /metrics`` 出 JSON。
  不引 prometheus_client（避免新依赖），格式即供运营/排障读数。
- ``ObservabilityMiddleware``：计时 + 访问日志（method/path/status/duration_ms/request_id）+ 慢请求告警
  + 未捕获异常记 error 并交给 Sentry（若启用）。
- Sentry：装了 sentry_sdk 且配了 SENTRY_DSN 即启用（可选、不装不报错）。

红线：中间件只读 method/path/status/时长，**不读请求体/响应体**——合同内容不进日志、不进 Sentry。
"""
from __future__ import annotations

import logging
import threading
import os
import socket
import time
import uuid
from contextvars import ContextVar

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

# 每请求 ID（contextvar，异步安全；日志 filter 与响应头共用）
request_id_var: ContextVar[str] = ContextVar("request_id", default="")

logger = logging.getLogger("app.access")
_SLOW_MS = 3000.0  # 慢请求告警阈值


class RequestIdFilter(logging.Filter):
    """把 request_id 注入每条日志 record（JsonFormatter 读取输出）。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003 - logging API
        record.request_id = request_id_var.get() or "-"
        return True


class Metrics:
    """进程内轻量指标（线程安全）。生产多 worker 时为每 worker 独立计数（可接受，用于排障读数）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.requests_total = 0
        self.errors_total = 0
        self.by_path_status: dict[str, int] = {}
        self.latency_ms: list[float] = []          # 保留近 N 条算分位
        self.llm_calls = 0
        self.llm_latency_ms: list[float] = []
        self.agent_calls: dict[str, dict[str, int]] = {}   # P-B：{backend: {success/failure/rejected: n}}

    def record_request(self, path: str, status: int, duration_ms: float) -> None:
        with self._lock:
            self.requests_total += 1
            if status >= 500:
                self.errors_total += 1
            key = f"{path} {status}"
            self.by_path_status[key] = self.by_path_status.get(key, 0) + 1
            self.latency_ms.append(duration_ms)
            if len(self.latency_ms) > 2000:
                self.latency_ms = self.latency_ms[-2000:]

    def record_llm(self, duration_ms: float) -> None:
        with self._lock:
            self.llm_calls += 1
            self.llm_latency_ms.append(duration_ms)
            if len(self.llm_latency_ms) > 1000:
                self.llm_latency_ms = self.llm_latency_ms[-1000:]

    def record_agent_call(self, backend: str, outcome: str) -> None:
        with self._lock:
            b = self.agent_calls.setdefault(backend, {"success": 0, "failure": 0, "rejected": 0})
            b[outcome] = b.get(outcome, 0) + 1

    @staticmethod
    def _pct(sorted_vals: list[float], q: float) -> float | None:
        if not sorted_vals:
            return None
        i = min(len(sorted_vals) - 1, int(q * len(sorted_vals)))
        return round(sorted_vals[i], 1)

    def snapshot(self) -> dict:
        with self._lock:
            lat = sorted(self.latency_ms)
            llm = sorted(self.llm_latency_ms)
            return {
                # 多副本：这些数**只是这一个副本的**。/metrics 经 ingress 会随机落到某个 pod，
                # 数字忽大忽小不是 bug —— 带上 instance 才看得懂是谁的。要全局视图请让
                # Prometheus 分别抓每个 pod（这本来就是它的工作模型），别在应用里合并。
                "instance": INSTANCE,
                "uptime_s": round(time.time() - self.started_at, 1),
                "requests_total": self.requests_total,
                "errors_total": self.errors_total,
                "latency_ms": {"p50": self._pct(lat, 0.5), "p95": self._pct(lat, 0.95), "p99": self._pct(lat, 0.99)},
                "llm": {"calls": self.llm_calls,
                        "latency_ms": {"p50": self._pct(llm, 0.5), "p95": self._pct(llm, 0.95)}},
                "agent": {k: dict(v) for k, v in sorted(self.agent_calls.items())},
                "by_path_status": dict(sorted(self.by_path_status.items(), key=lambda kv: -kv[1])[:50]),
            }


INSTANCE = os.environ.get("HOSTNAME") or socket.gethostname()   # k8s 里就是 pod 名

metrics = Metrics()


def record_llm(duration_ms: float) -> None:
    """LLM 调用点埋点（router/client 调用后记录）。"""
    metrics.record_llm(duration_ms)


def record_agent_call(backend: str, outcome: str) -> None:
    """P-B：agent 后端调用埋点（success/failure/rejected=熔断拒绝）。"""
    metrics.record_agent_call(backend, outcome)


class ObservabilityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request_id_var.set(rid)
        t0 = time.perf_counter()
        path = request.url.path
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001
            dur = (time.perf_counter() - t0) * 1000
            metrics.record_request(path, 500, dur)
            logger.error("unhandled %s %s %.1fms rid=%s: %s", request.method, path, dur, rid, exc, exc_info=True)
            _sentry_capture(exc)
            raise
        dur = (time.perf_counter() - t0) * 1000
        metrics.record_request(path, response.status_code, dur)
        response.headers["X-Request-ID"] = rid
        log = logger.warning if dur >= _SLOW_MS else logger.info
        log("%s %s %s %.1fms rid=%s", request.method, path, response.status_code, dur, rid)
        return response


def _sentry_capture(exc: Exception) -> None:
    try:
        import sentry_sdk  # type: ignore
        sentry_sdk.capture_exception(exc)
    except Exception:  # noqa: BLE001
        pass


def setup_sentry(dsn: str | None, environment: str) -> bool:
    """装了 sentry_sdk 且配了 DSN 才启用；返回是否启用。"""
    if not dsn:
        return False
    try:
        import sentry_sdk  # type: ignore
        sentry_sdk.init(dsn=dsn, environment=environment, traces_sample_rate=0.1)
        return True
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("Sentry 初始化失败（忽略，不影响运行）：%s", exc)
        return False
