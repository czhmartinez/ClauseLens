"""智能体编排后端选择入口（P3）。

`get_agent_backend` 按 `settings.agent_mode` 选后端：`off`→`NoneBackend`（默认、零行为变化）。

P3 自包含：本工厂与 `NoneBackend` 由守护测试覆盖，**暂不接入 review/draft API 热路径**
（接入留待 P4 接真 SDK 时一并做，见 `15_md §5` 风险1）。误配成未实现的 mode 显式报错，
绝不静默降级到 off（防 P4 前的端点配错被吞）。
"""
from __future__ import annotations

from app.config import Settings, get_settings
from app.core.agent.backend import (
    AgentBackend,
    AgentResult,
    AgentTask,
    NoneBackend,
    ToolRegistry,
)

__all__ = [
    "AgentBackend",
    "AgentResult",
    "AgentTask",
    "NoneBackend",
    "ToolRegistry",
    "get_agent_backend",
]


def get_agent_backend(settings: Settings | None = None) -> AgentBackend:
    settings = settings or get_settings()
    mode = settings.agent_mode
    if mode == "off":
        return NoneBackend()
    if mode == "openai_sdk":
        from app.core.agent.openai_backend import OpenAIAgentsBackend

        return OpenAIAgentsBackend(settings)
    if mode == "claude_sdk":
        from app.core.agent.claude_backend import ClaudeAgentBackend

        return ClaudeAgentBackend(settings)
    # 未知 mode → 显式报错，绝不静默降级（防误配）。
    raise NotImplementedError(
        f"未知 AGENT_MODE={mode!r}；支持 'off'/'openai_sdk'/'claude_sdk'。"
    )
