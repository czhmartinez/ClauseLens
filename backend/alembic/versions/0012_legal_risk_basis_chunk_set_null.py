"""legal_risk.basis_chunk_id 外键改 ON DELETE SET NULL（修法条库重建/删法律 FK 违例）

背景（2026-08-03 Render pre-deploy 失败实证）：法条库灌库脚本是「按 law_name 删后重建」
（law_kb.import_one_law / delete_law），法条 TXT 指纹变化触发真重建时，DELETE law_chunk
被 legal_risk.basis_chunk_id 的外键 legal_risk_basis_chunk_id_fkey 拒绝（历史审查落的
风险行仍引用旧 chunk id）→ ForeignKeyViolation → pre-deploy exit 1。

basis_chunk_id 只是法条出处指针，法条内容真值在 basis_text（前端冷加载优先用 basis_text，
旧记录 NULL 时回退反推）。删除 chunk 时把指针置 NULL 不丢法条内容、不影响历史审查结论。
故外键改 ON DELETE SET NULL——既护住灌库「删后重建」，也护住管理员删单部法律。

只改约束、不动数据；可逆（downgrade 还原为默认 RESTRICT）。

Revision ID: 0012
Revises: 0011
Create Date: 2026-08-03
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = "legal_risk_basis_chunk_id_fkey"


def upgrade() -> None:
    op.drop_constraint(_FK, "legal_risk", type_="foreignkey")
    op.create_foreign_key(
        _FK, "legal_risk", "law_chunk", ["basis_chunk_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint(_FK, "legal_risk", type_="foreignkey")
    op.create_foreign_key(_FK, "legal_risk", "law_chunk", ["basis_chunk_id"], ["id"])
