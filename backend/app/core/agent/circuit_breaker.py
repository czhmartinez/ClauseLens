"""Agent 熔断器（P-B）：agent 不稳定时自动熔断回退，审查/起草不中断。

三态：
- closed（正常）：请求照常走 agent 后端，记录成功/失败。
- open（熔断）：连续失败 ≥ `consecutive_failures` 或滑动窗口失败率 ≥ `failure_rate`（窗口内
  至少 `min_calls` 次调用）→ 熔断，`run()` 直接抛 `CircuitOpenError`（不触达 `_execute`），
  调用方（`as_chat` 既有降级逻辑）自动回退直连分级路由 LLM。
- half-open（半开试探）：熔断 `recovery_seconds` 后放行 1 次试探调用，成功即闭合恢复；
  失败则重新熔断计时。

红线2 守护不受影响：熔断检查在 `AgentBackend.run()` 的守护之后、`_execute` 之前；
熔断期间涉密合同的直连回退仍走分级路由（涉密→本地）。

指标：成功/失败/熔断拒绝计入 `observability.metrics`，`GET /metrics` 可见。
"""
from __future__ import annotations

import threading
import os
import socket
import time
from collections import deque


class CircuitOpenError(RuntimeError):
    """熔断中：agent 后端暂不可用，调用方应走降级路径。"""


_INSTANCE = os.environ.get("HOSTNAME") or socket.gethostname()


class CircuitBreaker:
    def __init__(
        self,
        *,
        consecutive_failures: int = 3,
        failure_rate: float = 0.5,
        window_size: int = 20,
        min_calls: int = 5,
        recovery_seconds: float = 60.0,
        now=time.monotonic,
    ) -> None:
        self.consecutive_failures = consecutive_failures
        self.failure_rate = failure_rate
        self.window_size = window_size
        self.min_calls = min_calls
        self.recovery_seconds = recovery_seconds
        self._now = now
        self._lock = threading.Lock()
        self._state = "closed"               # closed | open | half_open
        self._opened_at = 0.0
        self._consec_fail = 0
        self._window: deque[bool] = deque(maxlen=window_size)   # True=成功
        self.trip_total = 0                  # 累计熔断次数

    @property
    def state(self) -> str:
        with self._lock:
            if self._state == "open" and self._now() - self._opened_at >= self.recovery_seconds:
                return "half_open"
            return self._state

    def allow(self) -> bool:
        """是否放行本次调用。半开态放行试探；open 且未到恢复期则拒绝。"""
        with self._lock:
            if self._state == "open":
                if self._now() - self._opened_at >= self.recovery_seconds:
                    self._state = "half_open"
                    return True
                return False
            return True

    def record_success(self) -> None:
        with self._lock:
            self._consec_fail = 0
            self._window.append(True)
            if self._state == "half_open":
                self._state = "closed"       # 试探成功 → 恢复

    def record_failure(self) -> None:
        with self._lock:
            self._consec_fail += 1
            self._window.append(False)
            if self._state == "half_open":
                self._trip()                 # 试探失败 → 重新熔断
                return
            if self._consec_fail >= self.consecutive_failures:
                self._trip()
                return
            calls = len(self._window)
            if calls >= self.min_calls:
                fails = sum(1 for ok in self._window if not ok)
                if fails / calls >= self.failure_rate:
                    self._trip()

    def _trip(self) -> None:
        self._state = "open"
        self._opened_at = self._now()
        self.trip_total += 1

    def snapshot(self) -> dict:
        with self._lock:
            calls = len(self._window)
            fails = sum(1 for ok in self._window if not ok)
            state = self._state
            if state == "open" and self._now() - self._opened_at >= self.recovery_seconds:
                state = "half_open"
            return {
                # 熔断是**每副本各算各的**（业界惯例：Hystrix/resilience4j 也是每 JVM 一份）。
                # 共享状态要么引 Redis、要么每次失败写库，为这点收益不值——多副本下最坏结果
                # 只是"别的副本晚几次才熔断"，而熔断本身只是降级到直连 LLM，不中断功能。
                "instance": _INSTANCE,
                "state": state,
                "window_calls": calls,
                "window_failures": fails,
                "consecutive_failures": self._consec_fail,
                "trip_total": self.trip_total,
                "thresholds": {
                    "consecutive_failures": self.consecutive_failures,
                    "failure_rate": self.failure_rate,
                    "min_calls": self.min_calls,
                    "recovery_seconds": self.recovery_seconds,
                },
            }


_breakers: dict[str, CircuitBreaker] = {}
_breakers_lock = threading.Lock()


def get_circuit_breaker(backend_name: str) -> CircuitBreaker:
    """每个 agent 后端一个熔断器（进程级单例，指标随进程生命周期）。"""
    with _breakers_lock:
        br = _breakers.get(backend_name)
        if br is None:
            br = CircuitBreaker()
            _breakers[backend_name] = br
        return br


def reset_circuit_breakers() -> None:
    """测试用：清空全部熔断器状态。"""
    with _breakers_lock:
        _breakers.clear()
