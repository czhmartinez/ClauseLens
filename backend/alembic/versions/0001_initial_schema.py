"""initial schema — 第 5 章全部 15 张表 + pgvector 扩展 + ivfflat 索引

Revision ID: 0001
Revises:
Create Date: 2026-06-20
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB
NOW = sa.text("now()")


def upgrade() -> None:
    # pgvector 扩展（红线相关：法条 grounding 的向量检索底座）
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # —— 规则与类型 ——
    op.create_table(
        "rule_category",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("version", sa.String(32), nullable=False, server_default="1.0"),
    )
    op.create_table(
        "rule",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("category_id", sa.String(64), sa.ForeignKey("rule_category.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("condition", sa.Text(), nullable=False),
        sa.Column("judge_method", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False, server_default="中"),
        sa.Column("owner_dept", sa.String(32)),
        sa.Column("evidence_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("remediation", sa.Text()),
        sa.Column("standard_position", JSONB()),
        sa.Column("legal_basis_refs", JSONB()),
        sa.Column("check_params", JSONB()),
        sa.Column("screening_explanation", sa.Text()),
        sa.Column("is_spine", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("version", sa.String(32), nullable=False, server_default="1.0"),
        sa.Column("updated_at", sa.DateTime(), server_default=NOW),
    )
    op.create_index("ix_rule_category_id", "rule", ["category_id"])
    op.create_table(
        "contract_type",
        sa.Column("name", sa.String(128), primary_key=True),
        sa.Column("category_id", sa.String(64), sa.ForeignKey("rule_category.id"), nullable=False),
    )
    op.create_index("ix_contract_type_category_id", "contract_type", ["category_id"])
    op.create_table(
        "rule_change_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("rule_id", sa.String(64), sa.ForeignKey("rule.id"), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("before", JSONB()),
        sa.Column("after", JSONB()),
        sa.Column("operator", sa.String(64)),
        sa.Column("approved_by", sa.String(64)),
        sa.Column("at", sa.DateTime(), server_default=NOW),
    )
    op.create_index("ix_rule_change_log_rule_id", "rule_change_log", ["rule_id"])

    # —— 用户 ——
    op.create_table(
        "user_account",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("password_hash", sa.String(256)),
        sa.Column("created_at", sa.DateTime(), server_default=NOW),
    )

    # —— 法条向量库 ——
    op.create_table(
        "law_chunk",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("law_name", sa.String(128), nullable=False),
        sa.Column("article_no", sa.String(32)),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(256)),
        sa.Column("version", sa.String(32)),
        sa.Column("embedding", Vector(1024)),
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_law_chunk_embedding ON law_chunk "
        "USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
    )

    # —— 合同与审查 ——
    op.create_table(
        "contract",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("filename", sa.String(512)),
        sa.Column("ctype", sa.String(128)),
        sa.Column("sensitivity", sa.String(16), nullable=False, server_default="一般国内"),
        sa.Column("full_text", sa.Text()),
        sa.Column("clauses", JSONB()),
        sa.Column("extracted_facts", JSONB()),
        sa.Column("uploader", sa.String(64)),
        sa.Column("created_at", sa.DateTime(), server_default=NOW),
    )
    op.create_table(
        "review_record",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("contract_id", sa.Integer(), sa.ForeignKey("contract.id"), nullable=False),
        sa.Column("depth", sa.String(8), nullable=False),
        sa.Column("route_model", sa.String(64)),
        sa.Column("gate_status", sa.String(16)),
        sa.Column("created_by", sa.String(64)),
        sa.Column("created_at", sa.DateTime(), server_default=NOW),
    )
    op.create_index("ix_review_record_contract_id", "review_record", ["contract_id"])
    op.create_table(
        "rule_result",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("review_id", sa.Integer(), sa.ForeignKey("review_record.id"), nullable=False),
        sa.Column("rule_id", sa.String(64), sa.ForeignKey("rule.id")),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("severity", sa.String(8)),
        sa.Column("judge_method", sa.String(16)),
        sa.Column("evidence", sa.Text()),
        sa.Column("reason", sa.Text()),
        sa.Column("remediation", sa.Text()),
        sa.Column("detail", JSONB()),
    )
    op.create_index("ix_rule_result_review_id", "rule_result", ["review_id"])
    op.create_table(
        "legal_risk",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("review_id", sa.Integer(), sa.ForeignKey("review_record.id"), nullable=False),
        sa.Column("level", sa.String(8), nullable=False),
        sa.Column("clause_ref", sa.String(64)),
        sa.Column("problematic_text", sa.Text()),
        sa.Column("issue", sa.Text()),
        sa.Column("legal_basis", sa.Text()),
        sa.Column("basis_chunk_id", sa.Integer(), sa.ForeignKey("law_chunk.id")),
        sa.Column("suggestion", sa.Text()),
        sa.Column("revised_text", sa.Text()),
        sa.Column("confidence", sa.Float()),
    )
    op.create_index("ix_legal_risk_review_id", "legal_risk", ["review_id"])

    # —— 副驾 ——
    op.create_table(
        "copilot_session",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("contract_id", sa.Integer(), sa.ForeignKey("contract.id")),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user_account.id")),
        sa.Column("created_at", sa.DateTime(), server_default=NOW),
    )
    op.create_index("ix_copilot_session_contract_id", "copilot_session", ["contract_id"])
    op.create_table(
        "copilot_message",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.Integer(), sa.ForeignKey("copilot_session.id"), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("action", sa.String(32)),
        sa.Column("scope", sa.String(16)),
        sa.Column("selection", sa.Text()),
        sa.Column("content", sa.Text()),
        sa.Column("citations", JSONB()),
        sa.Column("model", sa.String(64)),
        sa.Column("route", sa.String(32)),
        sa.Column("at", sa.DateTime(), server_default=NOW),
    )
    op.create_index("ix_copilot_message_session_id", "copilot_message", ["session_id"])

    # —— 审计与评测 ——
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ts", sa.DateTime(), server_default=NOW),
        sa.Column("user_id", sa.String(64)),
        sa.Column("kind", sa.String(32)),
        sa.Column("contract_id", sa.Integer(), sa.ForeignKey("contract.id")),
        sa.Column("action", sa.String(64)),
        sa.Column("ai_or_human", sa.String(8)),
        sa.Column("verdict", JSONB()),
        sa.Column("basis", JSONB()),
        sa.Column("model", sa.String(64)),
        sa.Column("route", sa.String(32)),
        sa.Column("override", JSONB()),
    )
    op.create_table(
        "eval_case",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ctype", sa.String(128)),
        sa.Column("contract_text", sa.Text(), nullable=False),
        sa.Column("gold_internal", JSONB()),
        sa.Column("gold_legal", JSONB()),
        sa.Column("gold_basis", JSONB()),
        sa.Column("tags", JSONB()),
    )
    op.create_table(
        "eval_run",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(), server_default=NOW),
        sa.Column("version", sa.String(32)),
        sa.Column("metrics", JSONB()),
    )


def downgrade() -> None:
    for tbl in [
        "eval_run", "eval_case", "audit_log",
        "copilot_message", "copilot_session",
        "legal_risk", "rule_result", "review_record", "contract",
        "law_chunk", "user_account",
        "rule_change_log", "contract_type", "rule", "rule_category",
    ]:
        op.drop_table(tbl)
    op.execute("DROP EXTENSION IF EXISTS vector")
