"""法条检索（RAG）。PgVectorRetriever（生产，pgvector 余弦）/ InMemoryRetriever（沙箱）。"""
from __future__ import annotations

from app.request_tracing import traced

import math
import threading
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.legal.embeddings import Embedder
from app.db import release_conn
from app.models import LawChunk


@dataclass
class LawHit:
    chunk_id: int
    law_name: str
    article_no: str | None
    text: str
    source: str | None
    score: float


class LawRetriever(Protocol):
    @traced
    def search(self, query: str, top_k: int = 5, law_names: list[str] | None = None) -> list[LawHit]:
        ...


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return dot / (na * nb)


class InMemoryRetriever:
    """开发 / 沙箱用：全库 chunk + 向量保存在内存，余弦计算 in-process。

    适合：sqlite（无 pgvector）、单测、离线回归。生产仍用 PgVectorRetriever。

    全库向量一次性 embed 进内存（规模小，bge-small-zh 512 维），完全可承受；构建时一次性 embed 全库。
    """

    def __init__(self, chunks: list[LawHit], embedder: Embedder, vectors: dict[int, list[float]]) -> None:
        self.chunks = chunks
        self.embedder = embedder
        self.vectors = vectors

    @classmethod
    def from_items(cls, items: list[dict], embedder: Embedder) -> "InMemoryRetriever":
        vecs = embedder.embed([it["text"] for it in items])
        chunks = [LawHit(it["chunk_id"], it["law_name"], it.get("article_no"), it["text"], it.get("source"), 0.0) for it in items]
        vectors = {it["chunk_id"]: v for it, v in zip(items, vecs)}
        return cls(chunks, embedder, vectors)

    @classmethod
    def from_db(cls, db: Session, embedder: Embedder, *, use_db_embedding: bool = True) -> "InMemoryRetriever":
        """从 ``law_chunk`` 表加载全部 chunk + 已落库的向量；缺向量则当场重 embed。

        ``use_db_embedding=True``（默认）：优先用落库的 embedding，省去重算 embed。
        生产 BGE / 开发 HashEmbedder 都已写入 LawChunk.embedding，本类直接读用。
        """
        rows = db.execute(select(LawChunk)).scalars().all()
        chunks: list[LawHit] = []
        vectors: dict[int, list[float]] = {}
        missing: list[LawChunk] = []
        for r in rows:
            chunks.append(LawHit(r.id, r.law_name, r.article_no, r.text, r.source, 0.0))
            v = r.embedding if use_db_embedding else None
            if v is None:
                missing.append(r)
            else:
                # pgvector 返回 list[float]；sqlite JSON 返回 list；统一转 list
                vectors[r.id] = list(v) if not isinstance(v, list) else v
        if missing:
            # 落库向量缺失（多见于历史数据 / 维度不一致）→ 当场补 embed
            vecs = embedder.embed([m.text for m in missing])
            for m, v in zip(missing, vecs):
                vectors[m.id] = v
        return cls(chunks, embedder, vectors)

    @traced
    def search(self, query: str, top_k: int = 5, law_names: list[str] | None = None) -> list[LawHit]:
        """检索 top_k 条最相似法条；law_names 过滤候选范围（LLM 选库后用）。"""
        candidates = self.chunks if not law_names else [c for c in self.chunks if c.law_name in law_names]
        if not candidates:
            return []
        q = self.embedder.embed([query])[0]
        scored = [(c, _cosine(q, self.vectors[c.chunk_id])) for c in candidates]
        scored.sort(key=lambda cs: cs[1], reverse=True)
        return [LawHit(c.chunk_id, c.law_name, c.article_no, c.text, c.source, score) for c, score in scored[:top_k]]


class PgVectorRetriever:
    def __init__(self, db: Session, embedder: Embedder) -> None:
        self.db = db
        self.embedder = embedder
        # 长合同分段常法会在线程池里共用同一个 retriever（agent_orchestrator），而 Session 非线程安全：
        # 查询 + 还连接这一小段串行化（毫秒级）；嵌入计算在锁外，仍可并行。
        self._db_lock = threading.Lock()

    @traced
    def search(self, query: str, top_k: int = 5, law_names: list[str] | None = None) -> list[LawHit]:
        qvec = self.embedder.embed([query])[0]
        # JSON().with_variant(Vector) 的 InstrumentedAttribute 不暴露 pgvector 操作符
        # （variant 只在 DDL/编译期解析）——显式 cast 成 Vector 才能调 cosine_distance。
        from pgvector.sqlalchemy import Vector
        from sqlalchemy import cast

        from app.models.law import EMBEDDING_DIM

        dist = cast(LawChunk.embedding, Vector(EMBEDDING_DIM)).cosine_distance(qvec).label("dist")
        stmt = select(LawChunk, dist)
        if law_names:
            stmt = stmt.where(LawChunk.law_name.in_(law_names))
        with self._db_lock:
            rows = self.db.execute(stmt.order_by(dist).limit(top_k)).all()
            hits = [LawHit(lc.id, lc.law_name, lc.article_no, lc.text, lc.source, 1.0 - float(d)) for lc, d in rows]
            # 检索是只读的，取完就把事务关掉：紧接着就是常法那次几十秒的 LLM 调用，
            # 而调用方（reviewer）手上没有 session，只有这里能关（见 db.release_conn）。
            release_conn(self.db)
        return hits
