"""合同起草 schema（重构：基于模板 + 修订意见 + 关键要点的修订起草）。

真实场景：拿公司/对方合同模板（或上一版正文），结合修订意见（含内规/常法审核结果、法务
意见）与关键核心要点，由 LLM 综合内规合规与公司立场，产出修订后的完整合同。
立场来自 playbook(standard_position)，命中不到如实说明、绝不编造（红线3）。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DraftStance = Literal["pro_us", "neutral"]
STANCE_LABEL: dict[str, str] = {"pro_us": "偏我方", "neutral": "中性"}
DRAFT_DISCLAIMER = "本文为 AI 生成初稿，关键条款需人工/外部律师定稿，不构成法律意见。"


class DraftRequest(BaseModel):
    template: str = ""                 # 原合同/模板正文（核心输入）
    revisions: str = ""                # 修订意见（含内规/常法审核结果、法务意见）
    key_points: str = ""               # 关键核心要点补充
    ctype: str = ""                    # 可选：注入内规合规/立场上下文
    scenario: str | None = None        # 可选：业态场景（可配置的业务场景，如“原材料采购”）——
                                       # playbook 立场按场景取用（多场景规则取当前业态立场）
    stance: DraftStance = "pro_us"
    relation: str | None = None        # 关联交易方向（消解二义性）
    instructions: str | None = None
    sensitivity: str = "一般国内"
    # 起草页「红线」卡用户逐项勾选的高危规则 id（GET /draft/redlines 的 redlines[*].rule_id）。
    # 服务端按匹配类别+启用态重新解析后才注入提示（客户端只选、内容以库为准，红线3）。
    redline_rule_ids: list[str] = Field(default_factory=list)


class DraftReply(BaseModel):
    ctype: str
    stance: str
    matched_category: str | None = None
    draft_text: str = ""                                    # 修订后完整合同
    changes: list[str] = Field(default_factory=list)        # 落实了哪些修订/要点
    open_items: list[str] = Field(default_factory=list)     # 未落实/需人工/须外部律所
    playbook_status: str = ""
    playbook_used: list[str] = Field(default_factory=list)
    missing_positions: list[str] = Field(default_factory=list)
    compliance_points: list[str] = Field(default_factory=list)
    redlines_applied: list[str] = Field(default_factory=list)  # 本次注入的红线规则名（用户勾选、服务端重解析）
    disclaimers: list[str] = Field(default_factory=list)
    needs_human_review: bool = False
    ambiguous: bool = False
    candidates: dict | None = None
    model: str | None = None
    route: str | None = None
