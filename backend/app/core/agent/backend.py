"""智能体编排后端抽象（P3）。

把「用什么来编排」做成可插拔后端：默认 `NoneBackend`（直跑现有确定性服务，零行为变化），
P4/P5 接 OpenAI Agents SDK / Claude Agent SDK。

红线2（涉密不出境）焊在 `run()` 边界：任何后端执行前都必须经 `resolve_endpoint` 解析
其「编排所用的模型端点」，并由 `assert_not_external_for_sensitive` 守护——涉密/海外敏感
+ 外部端点 → 阻断。子类只实现 `resolve_endpoint`/`_execute`、**不重写 `run`**，守护即
不可绕过（守护测试钉死，见 `tests/test_agent_backend.py`）。

红线2 的另一半——**外发脱敏**——焊在 `as_chat()`：各服务自己那道脱敏闸都写成「chat 被注入
就跳过」（为的是测试 stub 不被污染），而 agent 的 chat 正是注入的那个，闸对它是敞开的。
所以 agent 这条路自己脱敏、自己还原，降级直连那条出口用的也是脱敏文本。

注：架构蓝图（14_md §3）把 `AgentBackend` 写为 Protocol、签名 `run(task, tools, *, sensitivity)`。
此处实现选 ABC 模板方法，把红线2 守护写死在 `run` 边界（子类无法绕过），并把 `sensitivity`
内聚进 `AgentTask`——这是对蓝图「红线2 守在模型端点」要求（14_md §2/§5.4）的更强落地。
"""
from __future__ import annotations

from app.request_tracing import traced

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

from app.config import ProviderConfig
from app.core.llm.router import (
    Sensitivity,
    assert_not_external_for_sensitive,
    route,
    select_provider,
)


@dataclass
class ToolRegistry:
    """工具箱占位（P3 最小形态）。确定性护栏工具 + 柔性工具在 P4 填充（14_md §4）。"""

    _tools: dict[str, Callable[..., Any]] = field(default_factory=dict)

    def register(self, name: str, fn: Callable[..., Any]) -> None:
        self._tools[name] = fn

    def get(self, name: str) -> Callable[..., Any]:
        return self._tools[name]

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)


@dataclass(frozen=True)
class AgentTask:
    """一次编排任务。

    两种用法（按后端）：
    - NoneBackend：`run_fn` = 已绑定参数的服务调用，直跑它（零行为变化）。
    - agent 后端（P4 OpenAIAgentsBackend）：`instructions` + `input` + `tool_names` 描述一个可
      编排的柔性子任务（agent 自主调工具）；无 instructions/input 时退回直跑 `run_fn`。
    """

    kind: str  # "review" | "draft" | "legal" | ...
    sensitivity: Sensitivity
    run_fn: Callable[[], Any] | None = None
    instructions: str = ""                      # agent 后端：系统指令
    input: str = ""                             # agent 后端：用户输入
    tool_names: tuple[str, ...] = ()            # agent 后端：启用哪些柔性工具（如 "search_law"）
    name: str = ""


@dataclass(frozen=True)
class AgentResult:
    output: Any  # 底层服务返回（ReviewResult / DraftReply / ...）
    backend: str  # "none" | "openai_sdk" | "claude_sdk"
    route_tier: str  # 编排端点的路由层级（local/domestic/frontier）
    endpoint: str  # 编排端点 provider 名
    sensitivity: str


def _coerce_json(text: str) -> str:
    """从 LLM/agent 输出提取合法 JSON（剥 ```json 围栏 + 取首尾大括号），校验；非法则抛 JSONDecodeError。"""
    import json
    import re

    s = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.+?)\s*```", s, re.DOTALL)
    if m:
        s = m.group(1).strip()
    i, j = s.find("{"), s.rfind("}")
    if i != -1 and j > i:
        s = s[i:j + 1]
    json.loads(s)  # 校验合法，非法抛 JSONDecodeError → 调用方降级
    return s


class AgentBackend(ABC):
    """编排后端基类。`run()` 焊入红线2 守护；子类实现 `resolve_endpoint`/`_execute`，不重写 `run`。"""

    name: str = "agent"

    @abstractmethod
    def resolve_endpoint(self, sensitivity: Sensitivity) -> ProviderConfig:
        """本后端编排所用的模型端点（按敏感度解析）。红线2 守护对其校验。"""

    @abstractmethod
    def _execute(self, task: AgentTask, tools: ToolRegistry | None) -> Any:
        """实际执行（子类实现）。NoneBackend 直跑 `task.run_fn`。"""

    @traced
    def run(self, task: AgentTask, tools: ToolRegistry | None = None) -> AgentResult:
        provider = self.resolve_endpoint(task.sensitivity)
        # 红线2：涉密/海外敏感 + 外部端点 → 阻断（焊在边界，任何后端不可绕过）。
        assert_not_external_for_sensitive(task.sensitivity, provider)
        # P-B 熔断（守护之后、_execute 之前）：agent 连续失败/失败率超阈值 → CircuitOpenError，
        # 调用方（as_chat 既有降级）自动回退直连分级路由 LLM，审查/起草不中断。off 后端不计。
        breaker = None
        if self.name != "none":
            from app.core.agent.circuit_breaker import CircuitOpenError, get_circuit_breaker
            from app.core.observability import record_agent_call

            breaker = get_circuit_breaker(self.name)
            if not breaker.allow():
                record_agent_call(self.name, "rejected")
                raise CircuitOpenError(f"agent 后端 {self.name} 熔断中，走降级路径")
        try:
            output = self._execute(task, tools)
        except Exception:
            if breaker is not None:
                breaker.record_failure()
                record_agent_call(self.name, "failure")
            raise
        if breaker is not None:
            breaker.record_success()
            record_agent_call(self.name, "success")
        return AgentResult(
            output=output,
            backend=self.name,
            route_tier=route(task.sensitivity).tier.value,
            endpoint=provider.name,
            sensitivity=task.sensitivity.value,
        )

    def as_chat(self, *, kind: str = "legal", tool_names: tuple[str, ...] = ("search_law",)):
        """把本后端包成服务期望的 chat 接口 `(messages, sensitivity) -> str`（chat 粒度 Bounded Agent）。

        system message → instructions、其余 → input；agent 可主动调工具（如 search_law 查法条）。
        **鲁棒性**：agent 抛异常，或（需 JSON 的子任务 legal/internal/draft）输出非合法 JSON →
        降级直连分级路由 provider（`json_mode` 保证合法 JSON），确保 agent 不稳也不废功能
        （常法/起草/副驾仍工作）。确定性骨架与 grounding/解析逻辑完全不变。

        **红线2 脱敏（闸在这儿合）**：外发前经 `maybe_redact`，档位由本后端真实解析出的端点
        决定（外发启用的外部端点 → all_external 硬档），输出按 mapping 还原。直连路径的脱敏
        写在各服务里，但它们一律「chat 被注入就跳过」（为的是测试 stub 不被污染）——agent
        这条路的 chat 正是注入的那个，服务侧那道闸对它是敞开的，所以必须在这里自己合上。
        降级直连那条出口用的也是脱敏后的文本，不留第二个出境口。
        mapping 只留在本函数内，绝不进 `AgentTask`（工具/SDK 都看不到原值）。
        """
        json_expected = kind in ("legal", "internal", "draft")

        def _chat(messages, sensitivity: Sensitivity) -> str:
            from app.core.llm.redactor import restore
            from app.core.llm.router import maybe_redact

            sys_parts = [m["content"] for m in messages if isinstance(m, dict) and m.get("role") == "system"]
            usr_parts = [m["content"] for m in messages if isinstance(m, dict) and m.get("role") != "system"]
            instructions = "\n".join(sys_parts) or "你是专业的合同法律审查助手。"
            try:
                provider = self.resolve_endpoint(sensitivity)
            except Exception:  # noqa: BLE001 — 端点取不到时按最保守规则判档；run() 会再取并报错
                provider = None
            send_input, redact_map, _kinds, _ref = maybe_redact(
                sensitivity, "\n\n".join(usr_parts), provider=provider)
            task = AgentTask(
                kind=kind, sensitivity=sensitivity,
                instructions=instructions, input=send_input, tool_names=tool_names,
            )
            try:
                out = self.run(task).output
                # 先 _coerce_json 再还原：还原值（公司名/金额…）不参与 JSON 结构提取。
                return restore(_coerce_json(out) if json_expected else out, redact_map)
            except Exception as exc:  # noqa: BLE001 — agent 不稳/输出非法 → 降级直连 LLM，不废功能
                import logging

                logging.getLogger(__name__).warning("agent(%s) 失败/输出非合法JSON，降级直连 LLM：%s", kind, exc)
                from app.core.llm import provider_store

                safe_messages = [{"role": "system", "content": instructions},
                                 {"role": "user", "content": send_input}]
                client = provider_store.client_for(self.resolve_endpoint(sensitivity))
                return restore(client.chat(safe_messages, json_mode=json_expected), redact_map)

        return _chat


class NoneBackend(AgentBackend):
    """默认 + 回退后端：直跑现有确定性服务，零行为变化。

    编排端点 = 分级路由按敏感度选定的 provider（与现有所有 LLM 调用点同一路由），
    故涉密/海外敏感天然走 local（`is_external=False`），不触发红线2 阻断。
    """

    name = "none"

    def resolve_endpoint(self, sensitivity: Sensitivity) -> ProviderConfig:
        _, provider = select_provider(sensitivity)  # 复用分级路由 + 守护
        return provider

    def _execute(self, task: AgentTask, tools: ToolRegistry | None) -> Any:
        if task.run_fn is None:
            raise ValueError("NoneBackend 需要 task.run_fn（无编排，直跑现有服务）")
        return task.run_fn()
