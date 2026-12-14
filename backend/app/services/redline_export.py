"""Word 红线批注导出（FR-4.7-04）。

把一次审查的内规违反/需确认 + 常法风险，以 Word 原生批注（python-docx>=1.2 add_comment）
落到合同正文对应条款：证据文本（evidence / problematic_text）命中段落则高亮该片段并挂批注；
命中不到原文的意见，文末单列（红线3：不编造、命中不到如实说明，不硬塞进正文）。

纯代码生成（读 DB + python-docx），不调用任何 LLM。
"""
from __future__ import annotations

from app.request_tracing import traced

import io
from datetime import datetime

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.shared import Pt, RGBColor
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.time_display import SHANGHAI
from app.models import Contract, LegalRisk, ReviewRecord, Rule, RuleResult

_TONE_HL = {
    "high": WD_COLOR_INDEX.PINK,
    "med": WD_COLOR_INDEX.YELLOW,
    "low": WD_COLOR_INDEX.BRIGHT_GREEN,
}
_DISCLAIMER = (
    "本文档由 AI 合同审查系统自动生成（内规层 + 常法层批注）。依据均来自内规库与法条库检索；"
    "命中不到合同原文的意见已在文末单列、未在正文标注。AI 不出具法律意见，外法域条款不作实质判断，"
    "关键条款请人工 / 外部律师定稿。"
)


class _Annot:
    __slots__ = ("kind", "frag", "tone", "title", "body")

    def __init__(self, kind: str, frag: str, tone: str, title: str, body: str):
        self.kind = kind      # internal | legal
        self.frag = frag      # 用于在正文定位的证据原文
        self.tone = tone      # high | med | low
        self.title = title
        self.body = body


def _collect_annots(db: Session, review_id: int) -> list[_Annot]:
    annots: list[_Annot] = []
    rules = db.execute(
        select(RuleResult).where(RuleResult.review_id == review_id)
    ).scalars().all()
    for r in rules:
        if r.status not in ("违反", "需确认"):
            continue
        rule = db.get(Rule, r.rule_id) if r.rule_id else None
        name = (rule.name if rule else None) or r.rule_id or "内规"
        body = "\n".join(
            x for x in (
                f"问题：{r.reason}" if r.reason else "",
                f"整改：{r.remediation}" if r.remediation else "",
                f"依据：内规 {r.rule_id}" if r.rule_id else "",
            ) if x
        )
        annots.append(_Annot(
            "internal", (r.evidence or "").strip(),
            "high" if r.status == "违反" else "med",
            f"[内规·{r.severity or '—'}] {name}（{r.status}）", body,
        ))
    risks = db.execute(
        select(LegalRisk).where(LegalRisk.review_id == review_id)
    ).scalars().all()
    for x in risks:
        tone = "high" if x.level == "高" else "med" if x.level == "中" else "low"
        body = "\n".join(
            b for b in (
                f"问题：{x.issue}" if x.issue else "",
                f"建议：{x.suggestion}" if x.suggestion else "",
                f"改写：{x.revised_text}" if x.revised_text else "",
                f"依据：{x.legal_basis}" if x.legal_basis else "",
            ) if b
        )
        annots.append(_Annot(
            "legal", (x.problematic_text or "").strip(), tone,
            f"[常法·{x.level}风险] {x.issue or ''}".strip(), body,
        ))
    return annots


def _ranges_in(text: str, annots: list[_Annot]) -> list[tuple[int, int, _Annot]]:
    """返回 [(start, end, annot)]，跳过重叠（与前端 AnnotatedDoc 同策略）。"""
    found = []
    for a in annots:
        if len(a.frag) < 4:
            continue
        i = text.find(a.frag)
        if i >= 0:
            found.append((i, i + len(a.frag), a))
    found.sort(key=lambda t: t[0])
    out: list[tuple[int, int, _Annot]] = []
    cur = 0
    for s, e, a in found:
        if s < cur:
            continue
        out.append((s, e, a))
        cur = e
    return out


def _count(db: Session, review_id: int) -> dict[str, int]:
    def rc(**w):
        q = select(func.count()).select_from(RuleResult).where(RuleResult.review_id == review_id)
        for k, v in w.items():
            q = q.where(getattr(RuleResult, k) == v)
        return db.execute(q).scalar_one()

    def lc(level):
        return db.execute(
            select(func.count()).select_from(LegalRisk)
            .where(LegalRisk.review_id == review_id, LegalRisk.level == level)
        ).scalar_one()

    return {
        "内规违反": rc(status="违反"), "内规需确认": rc(status="需确认"),
        "常法高风险": lc("高"), "常法中风险": lc("中"), "常法低风险": lc("低"),
    }


@traced
def build_redline_docx(db: Session, review_id: int) -> tuple[bytes, str]:
    """返回 (docx_bytes, filename)。命中不到原文的意见进文末汇总，不编造定位。"""
    rec = db.get(ReviewRecord, review_id)
    if rec is None:
        raise ValueError("审查记录不存在")
    contract = db.get(Contract, rec.contract_id)
    full_text = (contract.full_text if contract else None) or ""
    annots = _collect_annots(db, review_id)

    doc = Document()
    doc.add_heading("合同审查红线批注", level=0)
    meta = doc.add_paragraph()
    meta.add_run(
        f"合同：{(contract.filename if contract else None) or '—'}    "
        f"类型：{(contract.ctype if contract else None) or '—'}    "
        f"敏感度：{(contract.sensitivity if contract else None) or '—'}\n"
    ).font.size = Pt(9)
    meta.add_run(
        f"审查档位：{rec.depth}    门槛结论：{rec.gate_status or '—'}    "
        f"生成时间（北京时间）：{datetime.now(SHANGHAI):%Y-%m-%d %H:%M}"
    ).font.size = Pt(9)
    dis = doc.add_paragraph().add_run(_DISCLAIMER)
    dis.italic = True
    dis.font.size = Pt(8)
    dis.font.color.rgb = RGBColor(0x80, 0x80, 0x80)
    doc.add_paragraph()

    doc.add_heading("合同正文（含批注）", level=1)
    used: set[int] = set()
    for line in (full_text.split("\n") if full_text else []):
        p = doc.add_paragraph()
        if not line:
            continue
        rngs = _ranges_in(line, annots)
        if not rngs:
            p.add_run(line)
            continue
        cur = 0
        for s, e, a in rngs:
            if s > cur:
                p.add_run(line[cur:s])
            hit = p.add_run(line[s:e])
            hit.font.highlight_color = _TONE_HL.get(a.tone, WD_COLOR_INDEX.YELLOW)
            doc.add_comment(runs=[hit], text=f"{a.title}\n{a.body}".strip(),
                            author="AI审查", initials="AI")
            used.add(id(a))
            cur = e
        if cur < len(line):
            p.add_run(line[cur:])

    unplaced = [a for a in annots if id(a) not in used]
    if unplaced:
        doc.add_heading("未定位到原文的审查意见（请人工核对条款位置）", level=1)
        for a in unplaced:
            pp = doc.add_paragraph(style="List Bullet")
            pp.add_run(a.title).bold = True
            if a.body:
                pp.add_run("　" + a.body.replace("\n", "；"))

    doc.add_heading("审查结论摘要", level=1)
    counts = _count(db, review_id)
    table = doc.add_table(rows=1, cols=2)
    table.style = "Light Grid Accent 1"
    table.rows[0].cells[0].text = "项目"
    table.rows[0].cells[1].text = "数量"
    for k, v in counts.items():
        cells = table.add_row().cells
        cells[0].text = k
        cells[1].text = str(v)
    if unplaced:
        cells = table.add_row().cells
        cells[0].text = "其中未定位到原文"
        cells[1].text = str(len(unplaced))

    buf = io.BytesIO()
    doc.save(buf)
    base = (contract.filename if contract and contract.filename else "contract")
    base = base.rsplit(".", 1)[0]
    return buf.getvalue(), f"{base}_红线.docx"
