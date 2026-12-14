"""OpenAIAgentsBackend —— 用 openai-agents SDK 编排（P4）。

- 模型端点经分级路由（涉密→本地 LM Studio，`is_external=False`）；红线2 守在 `AgentBackend.run`
  边界（P3：涉密/海外敏感 + 外部端点 → `RoutingViolation`，`_execute` 永不触达）。
- 柔性工具（`web_search_law`，P2）包成 openai-agents 的 function_tool，过敏感度门控
  （涉密/敏感 → blocked 不联网，绝不把内容发出境）。
- **tracing 强制关闭**：agents SDK 默认把 trace 上传 OpenAI（合同内容/工具调用 = 泄密面），
  涉密尤其不可——这里无条件 `set_tracing_disabled(True)`。
- 无 instructions/input 的任务退回直跑 `run_fn`（与 NoneBackend 一致）。

`agents` / `openai` 惰性 import：仅真跑 agent 时加载，import 本模块不触发。
"""
from __future__ import annotations

from typing import Any

from app.config import ProviderConfig, Settings, get_settings
from app.core.agent.backend import AgentBackend, AgentTask, ToolRegistry
from app.core.llm.router import Sensitivity, select_provider
from app.core.tools.law_search import web_search_law


class OpenAIAgentsBackend(AgentBackend):
    name = "openai_sdk"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def resolve_endpoint(self, sensitivity: Sensitivity) -> ProviderConfig:
        _, provider = select_provider(sensitivity, self.settings)  # 分级路由 + 守护
        return provider

    def _execute(self, task: AgentTask, tools: ToolRegistry | None) -> Any:
        if not task.instructions and not task.input:
            # 无编排信息 → 退回直跑服务（与 NoneBackend 一致）
            if task.run_fn is not None:
                return task.run_fn()
            raise ValueError("OpenAIAgentsBackend 需要 instructions/input 或 run_fn")
        provider = self.resolve_endpoint(task.sensitivity)
        if getattr(provider, "api_style", "chat") == "anthropic":
            # Anthropic 端点不走 AsyncOpenAI(/chat/completions)，直接经 LLMClient 调用。
            from app.core.llm import provider_store

            msgs = [
                {"role": "system", "content": task.instructions},
                {"role": "user", "content": task.input},
            ]
            json_mode = task.kind in ("legal", "internal", "draft")
            return provider_store.client_for(provider).chat(msgs, json_mode=json_mode)
        return self._run_agent(task)

    def _run_agent(self, task: AgentTask) -> str:
        import asyncio

        # AsyncOpenAI 的连接池绑定创建时的 event loop；必须在 Runner 的 loop 内创建 client，
        # 否则跨 loop → APIConnectionError。故整体在一个 asyncio.run 内完成。
        return asyncio.run(self._run_agent_async(task))

    async def _run_agent_async(self, task: AgentTask) -> str:
        from agents import Agent, ModelSettings, Runner, set_tracing_disabled
        from agents.models.openai_chatcompletions import OpenAIChatCompletionsModel
        from openai import AsyncOpenAI

        set_tracing_disabled(True)  # 红线2：不把内容/工具调用 trace 上传 OpenAI
        provider = self.resolve_endpoint(task.sensitivity)
        from app.core.llm import provider_store

        deepseek_user_id = provider_store.deepseek_user_id_for(provider)
        client = AsyncOpenAI(base_url=provider.base_url, api_key=provider.api_key or "not-needed")
        try:
            model = OpenAIChatCompletionsModel(model=provider.model, openai_client=client)
            agent = Agent(
                name=task.name or task.kind,
                instructions=task.instructions,
                tools=self._build_tools(task),
                model=model,
                model_settings=ModelSettings(extra_body={"user_id": deepseek_user_id}) if deepseek_user_id else ModelSettings(),
            )
            result = await Runner.run(agent, task.input)
            return result.final_output
        finally:
            await client.close()  # 在 loop 内显式关，避免 "Event loop is closed" 噪音

    def _build_tools(self, task: AgentTask) -> list:
        from agents import function_tool

        sensitivity = task.sensitivity
        settings = self.settings
        tools: list = []
        if "search_law" in task.tool_names:
            @function_tool
            def search_law(query: str) -> str:
                """查中国现行法律法规，返回法条原文与官方来源（涉密/敏感自动禁用联网，不编造）。"""
                res = web_search_law(query, sensitivity=sensitivity, settings=settings)
                if not res.grounded:
                    return res.note or "未检索到权威来源，请勿编造法条。"
                srcs = "；".join(s.url for s in res.sources)
                return f"{res.answer}\n来源：{srcs}"

            tools.append(search_law)
        return tools
