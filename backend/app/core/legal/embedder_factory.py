"""嵌入器选择工厂：灌库（build_law_kb/import_one_law）与运行时检索（deps.get_retriever）共用。

红线 2：嵌入模型一律本地（bge 系列），法条原文不出境，不命中任何外部嵌入 API。
策略：**BGE 优先（语义质量），未装 sentence-transformers 时降级 HashEmbedder（零依赖兜底）**。

关键一致性约束：**入库向量必须与检索查询向量用同一嵌入器（同模型+同维度）**，否则余弦相似度
无意义。因此灌库与检索都经 ``default_embedder()`` 取同一逻辑，避免"库存 Hash、查询用 BGE"错配。
"""
from __future__ import annotations

import importlib.util
import threading

from app.core.legal.embeddings import DEFAULT_BGE_MODEL, DEFAULT_EMBEDDING_DIM, Embedder

_lock = threading.Lock()
_bge: dict[tuple[str, int], Embedder] = {}


def has_bge() -> bool:
    """sentence-transformers 是否可用（决定能否跑本地语义嵌入 bge）。"""
    return importlib.util.find_spec("sentence_transformers") is not None


def default_embedder(*, dim: int = DEFAULT_EMBEDDING_DIM) -> Embedder:
    """默认嵌入器：BGE（语义）优先，未装则 HashEmbedder（确定性兜底）。

    灌库与运行时检索都从这里取，保证两端嵌入器一致（同模型+同维度）。
    BGE 按 (模型名, 维度) 进程内单例：权重只 load 一次。多人同时常法不能各 load 一份
    把 pod 内存叠穿（部署按常驻 ~1G 估的）。HashEmbedder 无权重，不必缓存。
    """
    if not has_bge():
        from app.core.legal.embeddings import HashEmbedder
        return HashEmbedder(dim=dim)
    from app.core.legal.embeddings import BGEEmbedder

    key = (DEFAULT_BGE_MODEL, dim)
    with _lock:
        inst = _bge.get(key)
        if inst is None:
            inst = BGEEmbedder(model_name=DEFAULT_BGE_MODEL, dim=dim)
            _bge[key] = inst
        return inst


def reset_default_embedder() -> None:
    """测试用：清掉 BGE 单例。生产不要调。"""
    with _lock:
        _bge.clear()
