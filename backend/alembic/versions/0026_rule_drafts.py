"""data：新增内规草案规则（默认停用、标待归口确认）

背景（审计第三部分 R-07 / R-10b / R-10f，业务拍板）：常法提示词里长期点名保留的几类实质风险
（背靠背付款、或裁或审无效争议条款、发票主体不一致、固定总价外费用、SaaS 可用性、数据归属、
功能变更与下线），内规库里没有对应条目。先作为草案落库：

- enabled=False：内规引擎只跑启用规则（RuleRepository.list_rules(enabled_only=True)），草案不参与审查；
- needs_review=True：规则后台显示“待确认”，由归口部门（财务/法务）审定后在后台启用；
- version="draft-1"，id 形如 cat01-D01（与既有 catXX-NN 不冲突）。

内容来自 backend/data/rules/rule_drafts.json（与 rule_base.json 同结构，改草案改该文件）。
幂等：已存在同 id 则跳过，不覆盖法务已改过的草案；分类不存在则跳过（新库先导入规则库再用后台增量导入）。
downgrade 只删仍处于草案状态（needs_review 为真、id 带 -D）的规则。

Revision ID: 0026
Revises: 0025
Create Date: 2026-10-24
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0026"
down_revision: Union[str, None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DRAFTS_PATH = Path(__file__).resolve().parents[2] / "data" / "rules" / "rule_drafts.json"
_JSON = sa.JSON().with_variant(JSONB, "postgresql")

_rule = sa.table(
    "rule",
    sa.column("id", sa.String), sa.column("category_id", sa.String), sa.column("seq", sa.Integer),
    sa.column("name", sa.String), sa.column("condition", sa.Text), sa.column("judge_method", sa.String),
    sa.column("severity", sa.String), sa.column("owner_dept", sa.String),
    sa.column("evidence_required", sa.Boolean), sa.column("remediation", sa.Text),
    sa.column("standard_position", _JSON), sa.column("legal_basis_refs", _JSON),
    sa.column("check_params", _JSON), sa.column("screening_explanation", sa.Text),
    sa.column("is_spine", sa.Boolean), sa.column("needs_review", sa.Boolean),
    sa.column("enabled", sa.Boolean), sa.column("version", sa.String),
)
_COLS = [c.name for c in _rule.columns]


def upgrade() -> None:
    conn = op.get_bind()
    data = json.loads(DRAFTS_PATH.read_text(encoding="utf-8"))
    cats = {r[0] for r in conn.execute(sa.text("SELECT id FROM rule_category")).fetchall()}
    existing = {r[0] for r in conn.execute(sa.text("SELECT id FROM rule")).fetchall()}
    rows = []
    for cat in data["categories"]:
        if cat["id"] not in cats:
            continue
        for r in cat["rules"]:
            if r["rule_id"] in existing:
                continue
            row = {k: r.get(k) for k in _COLS if k != "id"}
            row["id"] = r["rule_id"]
            rows.append(row)
    if rows:
        op.bulk_insert(_rule, rows)


def downgrade() -> None:
    conn = op.get_bind()
    ids = [r["rule_id"] for cat in json.loads(DRAFTS_PATH.read_text(encoding="utf-8"))["categories"]
           for r in cat["rules"]]
    for rid in ids:
        # 只删仍是草案的行：法务确认后 needs_review 已清除，视为正式规则，保留
        draft = conn.execute(sa.text("SELECT 1 FROM rule WHERE id = :i AND needs_review = :t AND id LIKE '%-D%'"),
                             {"i": rid, "t": True}).first()
        if draft:
            # 改过草案会留变更日志（外键引用 rule.id），先删日志再删规则
            conn.execute(sa.text("DELETE FROM rule_change_log WHERE rule_id = :i"), {"i": rid})
            conn.execute(sa.text("DELETE FROM rule WHERE id = :i"), {"i": rid})
