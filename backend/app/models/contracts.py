"""合同与审查结果表（contract / review_record / rule_result / legal_risk）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, JSONType


class Contract(Base):
    __tablename__ = "contract"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    filename: Mapped[str | None] = mapped_column(String(512))
    ctype: Mapped[str | None] = mapped_column(String(128))
    sensitivity: Mapped[str] = mapped_column(String(16), default="一般国内", nullable=False)
    full_text: Mapped[str | None] = mapped_column(Text)
    # 原文 HTML（粘贴/docx 导入留的结构化表格 + 段落），仅服务于 UI 显示对齐。
    # R-001：判定层确定性执行器 / 规则引擎 / 抽取器仍只读 full_text 纯文本，不读这列。
    # R-002：与正文一同走分级路由（无外链资源，sanitize 白名单），涉密合同不出境。
    original_html: Mapped[str | None] = mapped_column(Text)
    clauses: Mapped[list | None] = mapped_column(JSONType)            # 结构化条款
    extracted_facts: Mapped[dict | None] = mapped_column(JSONType)    # ExtractedFacts
    # 审批关键信息的乐观锁版本；人工保存与异步重提炼都以它作条件更新。
    key_info_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 制式合同标记（0013 加列）：显式定向选择模板（用户选/友空间传 code），不做模糊匹配。
    # 审查时与模板做确定性 diff（services/template_deviation），预置内容（未变条款）内规免审；
    # 免审范围由 diff 决定、不由声明决定（标错模板=全文皆偏离=全文照审，天然防"标制式逃审"）。
    template_id: Mapped[int | None] = mapped_column(ForeignKey("contract_template.id"))
    # 同一份合同识别（0016 加列，services/contract_dedupe）：biz_key=友空间单据号/合同编号，
    # 修订版共用故不唯一；text_sha256=原始输入规范化后的精确指纹，作 biz_key 缺失时的兜底。
    biz_key: Mapped[str | None] = mapped_column(String(128), index=True)
    text_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    # Stable, caller-scoped idempotency for normalized upstream submissions.
    upstream_key: Mapped[str | None] = mapped_column(String(64), index=True, unique=True)
    upstream_submission: Mapped[dict | None] = mapped_column(JSONType)
    uploader: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ReviewRecord(Base):
    __tablename__ = "review_record"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    contract_id: Mapped[int] = mapped_column(
        ForeignKey("contract.id"), nullable=False, index=True
    )
    depth: Mapped[str] = mapped_column(String(8), nullable=False)       # 初筛|专家
    route_model: Mapped[str | None] = mapped_column(String(64))
    gate_status: Mapped[str | None] = mapped_column(String(16))         # 通过|未通过|通过但需确认
    created_by: Mapped[str | None] = mapped_column(String(64))
    # 出解时长（毫秒）：端点内计算审查耗时；旧记录 / 未计时为 NULL（均值只算非空行）。
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    # 常法 grounding 模式（0004 加列）：library_hit / web_search / ungrounded / blocked
    # 持久化真值，前端冷加载历史时优先用本列；旧记录 NULL 时前端回退到 basis_chunk_id/web_citations 反推。
    # R-003 守护：模式真值由 LegalReviewer.review 显式 set，前端展示与依据一一对应不编造。
    grounding_mode: Mapped[str | None] = mapped_column(String(16))
    # 制式合同偏离快照（0013 加列）：本次审查所用模板 + diff 统计
    # {code,name,version,n_same,n_fill,n_modified,n_added,n_deleted,zero_substantive,low_consistency}。
    # 历史冷加载据此解释"为何内规免审/全审"（红线3 可审计）；非标合同为 NULL。
    template_snapshot: Mapped[dict | None] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RuleResult(Base):
    __tablename__ = "rule_result"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(
        ForeignKey("review_record.id"), nullable=False, index=True
    )
    rule_id: Mapped[str | None] = mapped_column(ForeignKey("rule.id"))
    status: Mapped[str] = mapped_column(String(8), nullable=False)      # 通过|违反|需确认|不适用
    severity: Mapped[str | None] = mapped_column(String(8))
    judge_method: Mapped[str | None] = mapped_column(String(16))
    evidence: Mapped[str | None] = mapped_column(Text)                  # 命中原文片段
    reason: Mapped[str | None] = mapped_column(Text)
    remediation: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict | None] = mapped_column(JSONType)               # 确定性勾稽明细等


class LegalRisk(Base):
    __tablename__ = "legal_risk"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(
        ForeignKey("review_record.id"), nullable=False, index=True
    )
    level: Mapped[str] = mapped_column(String(8), nullable=False)       # 高|中|低
    # 风险分类六维度（0011 加列，借鉴升级 2.2）：liability|termination|payment|ip|governing_law|other
    # 由 LegalReviewer 归一化（未知→other）；旧记录 NULL → 前端按 other 兜底。
    category: Mapped[str | None] = mapped_column(String(24))
    clause_ref: Mapped[str | None] = mapped_column(String(64))
    problematic_text: Mapped[str | None] = mapped_column(Text)
    issue: Mapped[str | None] = mapped_column(Text)
    legal_basis: Mapped[str | None] = mapped_column(Text)
    # grounding 落库：法条依据必须可溯源到 law_chunk（库内 grounding）。
    # ondelete=SET NULL：法条库「按 law_name 删后重建」时旧 chunk 被删，这里指针置 NULL
    # （法条内容真值在 basis_text，指针只作出处），不阻断灌库/删法律（迁移 0012）。
    basis_chunk_id: Mapped[int | None] = mapped_column(ForeignKey("law_chunk.id", ondelete="SET NULL"))
    # web grounding（0003 加列）：法条库为空时由 web_search_law 返回的真实官方来源 url + title。
    # basis_source = 主要来源 url（单字符串，前端"常法依据"行直接展示），冷加载历史也能拿到。
    # web_citations = 多来源完整列表 [{url, title}]，供前端渲染"来源 ① ② ③"可点击链接。
    # 红线3：未联网/未命中时这两列为 NULL，前端按存在与否降级，不编造。
    basis_source: Mapped[str | None] = mapped_column(Text)
    web_citations: Mapped[list | None] = mapped_column(JSONType)
    suggestion: Mapped[str | None] = mapped_column(Text)
    revised_text: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    # 对抗复核（0014 加列，SPEC-19）：挑战者裁决/理由/来源。NULL=未跑对抗复核。
    # 裁决只标注不删除；高危被驳回存 disputed 不生效（召回保护，对抗不静默覆盖原结论）。
    adv_verdict: Mapped[str | None] = mapped_column(String(16))
    adv_reason: Mapped[str | None] = mapped_column(Text)
    adv_origin: Mapped[str | None] = mapped_column(String(16))
    # 依据来源（0019 加列）：model=模型自选法条 / derived=系统按议题检索匹配（须法务复核）/ NULL=无依据或旧记录。
    # 落库是为了冷加载能区分两者，否则历史记录里系统匹配的依据会被当成模型自选、丢掉复核标记。
    basis_origin: Mapped[str | None] = mapped_column(String(16))
