"""law_chunk embedding 维度 1024 → 512（bge-m3 → bge-small-zh-v1.5）

背景（2026-07-29）：bge-m3(1024) 模型加载峰值 ~1.2GB，超 Render starter 内存被 OOM
（pre-deploy 反复 "Cause could not be determined" 根因）。换 bge-small-zh-v1.5(512)
内存峰值 ~300MB，starter 可跑。

向量维度变了，旧向量全部失效 → 清空 law_chunk（法条由 pre-deploy / build_law_kb 用新模型重灌）。
embedding 列类型 ALTER 为 vector(512)，并重建 ivfflat 余弦索引。

不可逆（维度缩小），但法条原文在 data/laws/*.txt、可随时重灌，数据无损。

Revision ID: 0009
Revises: 0008
Create Date: 2026-07-29
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_DIM = 512
OLD_DIM = 1024


def upgrade() -> None:
    # 仅 PostgreSQL 有 vector 类型；sqlite 沙箱是 JSON，无需 ALTER。
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    # 清库（旧 1024 维向量全部失效，法条由 build_law_kb 用新模型重灌）
    op.execute("DELETE FROM law_chunk")
    op.execute("DROP INDEX IF EXISTS ix_law_chunk_embedding")
    op.execute(f"ALTER TABLE law_chunk ALTER COLUMN embedding TYPE vector({NEW_DIM})")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_law_chunk_embedding ON law_chunk "
        "USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute("DELETE FROM law_chunk")
    op.execute("DROP INDEX IF EXISTS ix_law_chunk_embedding")
    op.execute(f"ALTER TABLE law_chunk ALTER COLUMN embedding TYPE vector({OLD_DIM})")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_law_chunk_embedding ON law_chunk "
        "USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
    )
