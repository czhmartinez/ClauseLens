"""常法层 Pydantic schema。"""
from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class LawCitation(BaseModel):
    """单条法条来源（url + 可选标题）。web_search_law 返回的官方引用——红线3 grounding 凭据。"""
    url: str
    title: str | None = None


class RefCase(BaseModel):
    """单条参考判例（元典 yd_case_search 真实命中）。

    **判例不是 grounding 依据**——常法 grounding 只认真实法条；判例仅作"参考判例"
    附加展示，帮法务理解司法实践倾向，不进 legal_basis、不算 grounded（红线3 边界）。
    """
    case_number: str = ""                  # 案号（真实凭据）
    title: str = ""
    court: str = ""
    case_category: str = ""                # 案件类别
    cause: str = ""                        # 案由
    doc_type: str = ""                     # 文书种类
    judgment_date: str = ""                # 裁判日期
    summary: str = ""                      # 摘要/裁判要旨片段
    source_url: str = ""
    authoritative: bool = False            # 是否权威案例库（典型/参考案例）


class LegalRiskOut(BaseModel):
    level: str                       # 高|中|低
    category: str = "other"          # 风险分类六维度（2.2）：liability|termination|payment|ip|governing_law|other
    clause_ref: str | None = None
    problematic_text: str | None = None
    issue: str | None = None
    legal_basis: str | None = None
    basis_chunk_id: int | None = None
    basis_source: str | None = None        # 主要法条来源 URL（前端"常法依据"行直接展示）
    web_citations: list[LawCitation] = Field(default_factory=list)  # 多来源完整列表（前端"来源"链接）
    suggestion: str | None = None
    revised_text: str | None = None
    confidence: float | None = None
    grounded: bool = False            # 法条依据是否命中真实来源（库内 chunk 或联网 citation）
    needs_human_review: bool = False  # abstain / 未 grounding
    # 依据来源：model=LLM 自选且命中检索结果；derived=LLM 未给依据，代码按议题重搜派生（过相关性下限，须法务复核）；
    # None=无依据或联网/未接库路径。评测 Q5（法条准确）只统计 model，派生不计入。
    basis_origin: str | None = None
    # 对抗复核（SPEC-19，默认关）：挑战者裁决 + 理由 + 来源。裁决只标注、从不删除发现；
    # 高危被驳回不生效，转 disputed 升级法务裁决（对抗不静默覆盖原结论，召回保护）。
    adv_verdict: str | None = None    # confirmed|downgraded|refuted|disputed；None=未跑对抗复核
    adv_reason: str | None = None     # 挑战者理由（downgraded/disputed 时含原级别/建议级别）
    adv_origin: str | None = None     # None=原审查发现；hunter=漏报猎人补漏发现


class LegalReviewResult(BaseModel):
    overall_risk: str
    risks: list[LegalRiskOut] = []
    foreign_law: bool = False
    abstained: bool = False
    notes: list[str] = []
    # grounding 整体状态：library_hit（法条库命中）/ web_search（联网获取）/ ungrounded（未引用）/ blocked（红线2 禁联网）。
    # 前端按此在 LegalPanel 顶部展示横幅，向法务说明本次依据真实性。
    grounding_mode: str = "ungrounded"
    # 参考判例（元典检索，附加信息）。**非 grounding 依据**——法条才是；仅帮法务理解司法实践倾向。
    ref_cases: list[RefCase] = []

    @model_validator(mode="after")
    def _empty_without_basis_needs_review(self) -> "LegalReviewResult":
        # 实时结果与冷加载（review_serialization.overall_risk）共用本规则，刷新前后结论一致。
        if no_basis_without_risks(self.risks, self.grounding_mode) and not self.foreign_law:
            self.overall_risk = NEEDS_REVIEW
            self.abstained = True
        return self


NEEDS_REVIEW = "需人工复核"
NO_BASIS_MODES = ("ungrounded", "blocked")


def no_basis_without_risks(risks, grounding_mode: str | None) -> bool:
    """无法条依据且没有形成风险项：不能当作「低风险」回显。"""
    return not risks and grounding_mode in NO_BASIS_MODES
