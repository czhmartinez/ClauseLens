"""ClaudeAgentBackend —— 用 claude-agent-sdk 编排（P5）。

认 **Anthropic Messages 协议**：经 `ClaudeAgentOptions.env` 的 `ANTHROPIC_BASE_URL`/
`ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_MODEL` 指向端点（per-call 隔离，不污染全局）。红线2 守在
`AgentBackend.run` 边界（涉密/海外敏感 + 外部端点 → `RoutingViolation`，`_execute` 不触达）。

⚠️ **端点协议**：claude-agent-sdk 走 Anthropic Messages（`/v1/messages`）——DeepSeek/OpenRouter/
Z.AI 原生支持，**OpenAI 格式端点（如 LM Studio）须经 LiteLLM 转一层**。现有分级 provider 默认是
OpenAI 格式，故涉密真跑需配**本地 Anthropic 协议端点**（LiteLLM 网关）。`setting_sources=[]`
隔离用户/项目配置（端点只认上面 env，防 CLI fallback 到出境账号）；`permission_mode=bypassPermissions`
免交互。`claude-agent-sdk` / `claude` CLI 惰性使用：import 本模块不触发。
"""
from __future__ import annotations

from typing import Any

from app.config import ProviderConfig, Settings, get_settings
from app.core.agent.backend import AgentBackend, AgentTask, ToolRegistry
from app.core.llm.router import Sensitivity, select_provider


class ClaudeAgentBackend(AgentBackend):
    name = "claude_sdk"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def resolve_endpoint(self, sensitivity: Sensitivity) -> ProviderConfig:
        _, provider = select_provider(sensitivity, self.settings)  # 分级路由 + 守护
        return provider

    def _execute(self, task: AgentTask, tools: ToolRegistry | None) -> Any:
        if not task.instructions and not task.input:
            if task.run_fn is not None:
                return task.run_fn()
            raise ValueError("ClaudeAgentBackend 需要 instructions/input 或 run_fn")
        import asyncio

        return asyncio.run(self._run_agent(task))

    def _build_law_tool(self, sensitivity: Sensitivity):
        """把 web_search_law 包成 claude-agent-sdk 的 in-process MCP 工具（过敏感度门控、不编造）。"""
        from claude_agent_sdk import tool

        settings = self.settings

        @tool("search_law", "查中国现行法律法规，返回法条原文与官方来源（涉密/敏感自动禁用联网，不编造）",
              {"query": str})
        async def search_law(args):
            from app.core.tools.law_search import web_search_law

            res = web_search_law(args["query"], sensitivity=sensitivity, settings=settings)
            if not res.grounded:
                text = res.note or "未检索到权威来源，请勿编造法条。"
            else:
                srcs = "；".join(s.url for s in res.sources)
                text = f"{res.answer}\n来源：{srcs}"
            return {"content": [{"type": "text", "text": text}]}

        return search_law

    async def _run_agent(self, task: AgentTask) -> str:
        from claude_agent_sdk import (
            AssistantMessage,
            ClaudeAgentOptions,
            TextBlock,
            create_sdk_mcp_server,
            query,
        )

        provider = self.resolve_endpoint(task.sensitivity)
        from app.core.llm import provider_store

        if provider_store.deepseek_user_id_for(provider):
            raise RuntimeError("claude_sdk 无法传递 DeepSeek metadata.user_id；将由调用方降级到已隔离的直连路径")
        env = {
            "ANTHROPIC_BASE_URL": provider.base_url,       # 须 Anthropic Messages 协议端点
            "ANTHROPIC_AUTH_TOKEN": provider.api_key or "not-needed",
            "ANTHROPIC_MODEL": provider.model,
            "ANTHROPIC_API_KEY": "",                        # 清继承的官方 key，防 CLI fallback 出境（红线2）
        }

        mcp_servers: dict = {}
        allowed_tools: list[str] = []
        if "search_law" in task.tool_names:                 # 柔性工具：过门控的联网查法条
            mcp_servers["law"] = create_sdk_mcp_server(
                name="law", version="1.0.0", tools=[self._build_law_tool(task.sensitivity)])
            allowed_tools.append("mcp__law__search_law")

        options = ClaudeAgentOptions(
            model=provider.model,
            system_prompt=task.instructions or "你是专业的合同法律审查助手。",
            env=env,
            setting_sources=[],                  # 隔离用户/项目配置（红线2：端点只认上面 env）
            permission_mode="bypassPermissions",
            mcp_servers=mcp_servers,
            allowed_tools=allowed_tools,
            max_turns=4,
        )
        parts: list[str] = []
        async for msg in query(prompt=task.input, options=options):
            if isinstance(msg, AssistantMessage):
                for block in msg.content:
                    if isinstance(block, TextBlock):
                        parts.append(block.text)
        return "".join(parts)
