"""AI 副驾 schema。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

Action = Literal["rewrite", "find_internal", "find_legal", "explain", "ask"]


class CopilotContext(BaseModel):
    contract_id: int | None = None
    ctype: str | None = None
    matched_category: str | None = None
    full_text: str = ""
    history: list[dict] = []


class CopilotRequest(BaseModel):
    action: Action
    selection: str | None = None
    scope: Literal["selection", "contract", "general"] = "selection"
    user_prompt: str | None = None
    context: CopilotContext = CopilotContext()
    sensitivity: str = "一般国内"


class Citation(BaseModel):
    kind: str            # rule | law
    ref: str             # rule_id | 条文号
    name: str | None = None
    detail: str | None = None


class CopilotReply(BaseModel):
    action: str
    content: str
    citations: list[Citation] = []
    disclaimers: list[str] = []
    needs_human_review: bool = False
    # 改写动作的结构化结果：供「应用到起草」精确替换选区（FR-4.10-12）。
    revised: str | None = None
    rationale: str | None = None
    model: str | None = None
    route: str | None = None
