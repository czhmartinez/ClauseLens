"""数据迁移：「合同文本规范性」降为低危提示（advisory），不计入违规

背景（2026-10-22 业务拍板）：该规则检查的是错别字/语病/格式体例，属于「细枝末节」，
与实质风险混在一起按「违反」呈现，放大了「扣字眼」的观感（生产统计：6 条违反里 4 条
证据在原文定位不到）。改为：
- severity 降为「低」；
- check_params.advisory = true → 引擎把「违反」转成「需确认 · 不计入违规」，
  门槛计算（compute_gate）排除这类条目。

只改这 17 条规则的 severity 与 check_params，其余字段与规则不动；可逆（downgrade 复原）。

Revision ID: 0023
Revises: 0022
Create Date: 2026-10-22
"""
from __future__ import annotations

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: Union[str, None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RULE_NAME = "合同文本规范性"
NOTE = "形式类规则：违反只作提示，不计入违规（2026-10-22 业务拍板）"


def _as_dict(v) -> dict:
    if isinstance(v, dict):
        return dict(v)
    if isinstance(v, str) and v.strip():
        try:
            parsed = json.loads(v)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _update(check_params_fn, severity: str) -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, check_params FROM rule WHERE name = :n"), {"n": RULE_NAME}
    ).fetchall()
    is_pg = conn.dialect.name == "postgresql"
    stmt = ("UPDATE rule SET severity = :s, check_params = "
            + ("CAST(:p AS jsonb)" if is_pg else ":p") + " WHERE id = :i")
    for rid, raw in rows:
        params = check_params_fn(_as_dict(raw))
        conn.execute(sa.text(stmt), {
            "s": severity,
            "p": json.dumps(params, ensure_ascii=False),
            "i": rid,
        })


def _demote_params(params: dict) -> dict:
    params["advisory"] = True
    params["advisory_note"] = NOTE
    return params


def _restore_params(params: dict) -> dict:
    params.pop("advisory", None)
    params.pop("advisory_note", None)
    return params


def upgrade() -> None:
    _update(_demote_params, "低")


def downgrade() -> None:
    _update(_restore_params, "中")
