"""审查证据包导出（借鉴 3.3）：一份可分享的 Word 报告，高风险在前、逐条带原文/依据/建议。

复用 python-docx（已在依赖），样式对齐 ``redline_export``；中文渲染由 Word 自身字体保证
（避开 reportlab 的 CJK 字体嵌入坑）。纯文档组装，不触达执行器/路由/grounding。
"""
from __future__ import annotations

from app.request_tracing import traced

from docx import Document
from docx.shared import RGBColor
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time_display import shanghai_time
from app.models import Contract, LegalRisk, ReviewRecord, RuleResult

_LEVEL_COLOR = {"高": RGBColor(0xC0, 0x39, 0x2B), "中": RGBColor(0xB8, 0x86, 0x0B), "低": RGBColor(0x27, 0x7A, 0x3E)}
_STATUS_LABEL = {"violation": "违反", "needs_confirm": "需确认", "pass": "通过", "not_applicable": "不适用"}


def _row_values(r: RuleResult) -> tuple[str, str, str]:
    status = _STATUS_LABEL.get(getattr(r.status, "value", r.status), str(r.status))
    sev = getattr(r.severity, "value", r.severity)
    return status, str(sev or "—"), (r.evidence or r.reason or "")


@traced
def build_evidence_docx(db: Session, review_id: int) -> tuple[bytes, str]:
    """生成审查证据包 docx，返回 (字节, 建议文件名)。review 不存在 → ValueError。"""
    rec = db.get(ReviewRecord, review_id)
    if rec is None:
        raise ValueError(f"审查记录不存在: {review_id}")
    contract = db.get(Contract, rec.contract_id)
    rule_rows = db.execute(
        select(RuleResult).where(RuleResult.review_id == review_id).order_by(RuleResult.id)
    ).scalars().all()
    legal_rows = db.execute(
        select(LegalRisk).where(LegalRisk.review_id == review_id).order_by(LegalRisk.id)
    ).scalars().all()

    doc = Document()
    doc.add_heading("本组织 AI 合同审查证据包", level=0)
    meta = doc.add_paragraph()
    meta.add_run(
        f"合同：{(contract.filename if contract else '—')}\n"
        f"审查编号：{review_id}　审查时间（北京时间）：{shanghai_time(rec.created_at).strftime('%Y-%m-%d %H:%M') if rec.created_at else '—'}\n"
        f"合同类型：{(contract.ctype if contract else None) or '—'}　"
        f"敏感度：{(contract.sensitivity if contract else None) or '—'}　"
        f"门槛结论：{rec.gate_status or '—'}　常法依据：{rec.grounding_mode or '—'}"
    )

    # 高风险摘要（高在前，逐条明细也按 高→中→低 排）
    level_rank = {"高": 0, "中": 1, "低": 2}
    legal_sorted = sorted(legal_rows, key=lambda r: (level_rank.get(r.level, 9), r.id))
    n_high = sum(1 for r in legal_rows if r.level == "高")
    n_violation = sum(1 for r in rule_rows if getattr(r.status, "value", r.status) in ("violation", "违反"))
    n_high_rules = sum(1 for r in rule_rows
                       if getattr(r.severity, "value", r.severity) == "高"
                       and getattr(r.status, "value", r.status) in ("violation", "违反", "需确认"))

    doc.add_heading("一、结论摘要", level=1)
    doc.add_paragraph(
        f"内规判定 {len(rule_rows)} 条（违反 {n_violation} 条）；"
        f"常法风险 {len(legal_rows)} 条（高 {n_high} / 中 {sum(1 for r in legal_rows if r.level == '中')} / "
        f"低 {sum(1 for r in legal_rows if r.level == '低')}）。"
    )
    if n_high_rules:
        doc.add_paragraph(f"高危内规项 {n_high_rules} 条（详见下表「严重度=高」行，须优先处理）。")
    doc.add_paragraph(
        "本证据包由 AI 辅助生成，法条依据均来自检索真实来源（未命中处已如实标注），"
        "最终结论须法务/外部律所核实；AI 输出不构成法律意见。"
    )

    doc.add_heading("二、常法风险明细（高风险在前）", level=1)
    if not legal_sorted:
        doc.add_paragraph("无（本次审查未产生常法风险条目，或常法步未执行）。")
    for i, r in enumerate(legal_sorted, 1):
        head = doc.add_paragraph()
        run = head.add_run(f"{i}. [{r.level}] {r.clause_ref or r.issue or '（未命名风险）'}")
        run.bold = True
        color = _LEVEL_COLOR.get(r.level)
        if color is not None:
            run.font.color.rgb = color
        if r.problematic_text:
            doc.add_paragraph(f"原文摘录：{r.problematic_text}", style="List Bullet")
        if r.issue and r.issue != r.clause_ref:
            doc.add_paragraph(f"风险描述：{r.issue}", style="List Bullet")
        if r.legal_basis:
            p = doc.add_paragraph(style="List Bullet")
            p.add_run("法条依据：").bold = True
            p.add_run(r.legal_basis)
            if not (r.basis_chunk_id or r.basis_source):
                p.add_run("（依据归属待复核）")
        else:
            doc.add_paragraph("法条依据：未命中检索来源（未编造法条编号），须法务核实。", style="List Bullet")
        if r.suggestion:
            doc.add_paragraph(f"修改建议：{r.suggestion}", style="List Bullet")

    doc.add_heading("三、内规判定明细", level=1)
    if not rule_rows:
        doc.add_paragraph("无（内规步未执行或无规则命中）。")
    else:
        table = doc.add_table(rows=1, cols=4)
        table.style = "Light Grid Accent 1"
        for cell, text in zip(table.rows[0].cells, ("规则", "结论", "严重度", "证据/理由")):
            cell.paragraphs[0].add_run(text).bold = True
        for r in rule_rows:
            status, sev, ev = _row_values(r)
            cells = table.add_row().cells
            cells[0].text = r.rule_id or "—"
            cells[1].text = status
            cells[2].text = sev
            cells[3].text = ev[:200]

    import io
    buf = io.BytesIO()
    doc.save(buf)
    base = (contract.filename.rsplit(".", 1)[0] if contract and contract.filename else f"review_{review_id}")
    return buf.getvalue(), f"审查证据包_{base}_{review_id}.docx"


@traced
def evidence_counts(db: Session, review_id: int) -> dict[str, int]:
    """摘要计数（测试与审计用）。"""
    n_rules = db.execute(
        select(func.count()).select_from(RuleResult).where(RuleResult.review_id == review_id)
    ).scalar_one()
    n_legal = db.execute(
        select(func.count()).select_from(LegalRisk).where(LegalRisk.review_id == review_id)
    ).scalar_one()
    return {"rule_results": n_rules, "legal_risks": n_legal}
