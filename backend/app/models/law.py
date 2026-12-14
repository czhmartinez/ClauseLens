"""法条向量库表（law_chunk）。pgvector 承载常法 grounding 检索。

ivfflat 余弦索引在迁移中创建（需 pgvector 扩展）。结构在 T0.2 建好，
建库/灌数见 T4.1（app/knowledge/law_kb.py）。

embedding 列跨方言：postgresql 用 pgvector.Vector(EMBEDDING_DIM)（生产），sqlite 退化为
JSON（沙箱单测）——同 JSONType 模式，避免 sqlite 测试因 "vector" 类型未知报错。

维度变更（2026-07-29）：bge-m3(1024) → bge-small-zh-v1.5(512)。bge-m3 模型加载峰值 ~1.2GB
超 Render starter 内存 OOM；换小模型内存 ~300MB。维度改了，迁移 0009 清库重建 + 重灌。
"""
from __future__ import annotations

import os

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

# 与本地中文嵌入模型维度对齐。bge-small-zh-v1.5=512；改模型经 EMBEDDING_DIM 环境变量同步。
EMBEDDING_DIM = int(os.environ.get("EMBEDDING_DIM", "512"))

# 生产 PostgreSQL → pgvector Vector(EMBEDDING_DIM)；沙箱 sqlite → JSON 退化（list[float] 存进去）
EmbeddingType = JSON().with_variant(Vector(EMBEDDING_DIM), "postgresql")


class LawChunk(Base):
    __tablename__ = "law_chunk"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    law_name: Mapped[str] = mapped_column(String(128), nullable=False)
    article_no: Mapped[str | None] = mapped_column(String(32))
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str | None] = mapped_column(String(256))
    version: Mapped[str | None] = mapped_column(String(32))
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType)
