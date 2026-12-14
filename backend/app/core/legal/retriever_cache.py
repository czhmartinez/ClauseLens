"""InMemoryRetriever 进程级缓存（sqlite/dev 用）。

法条库一旦构建好，全库 3000+ chunk 在内存里只占 ~13MB；每次审查重 load 浪费 IO + embed。
缓存按"law_chunk 行数 + 嵌入器类型"作 key，库内容变了（数量变 / 重建）自动失效重建。
"""
from __future__ import annotations

import threading

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.legal.embeddings import Embedder
from app.core.legal.retriever import InMemoryRetriever
from app.models import LawChunk

_lock = threading.Lock()
_cache: dict[str, tuple[int, InMemoryRetriever]] = {}


def get_or_build(db: Session, embedder: Embedder, *, cache_key: str = "default") -> InMemoryRetriever:
    """取缓存的 InMemoryRetriever；行数变了就重建（库刚导入 / 重建后自动刷新）。"""
    n = db.execute(select(func.count()).select_from(LawChunk)).scalar_one()
    with _lock:
        cached = _cache.get(cache_key)
        if cached is not None and cached[0] == n:
            return cached[1]
        # 重建：用落库 embedding（HashEmbedder/BGE 均已写入 LawChunk.embedding）
        r = InMemoryRetriever.from_db(db, embedder)
        _cache[cache_key] = (n, r)
        return r


def invalidate(cache_key: str | None = None) -> None:
    """法条库重建后调用：清缓存让下次请求重 load。"""
    with _lock:
        if cache_key is None:
            _cache.clear()
        else:
            _cache.pop(cache_key, None)
