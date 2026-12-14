"""中文嵌入抽象。BGEEmbedder（本地 bge 系列，红线2 不出境）/ HashEmbedder（零依赖，开发与离线回归）。

模型与维度经环境变量可配（2026-07-29 起默认 bge-small-zh-v1.5/512 维）：
- ``BGE_MODEL``：默认 ``BAAI/bge-small-zh-v1.5``。原 bge-m3(1024) 模型加载峰值 ~1.2GB 超
  Render starter 内存 OOM；换小模型峰值 ~300MB。改模型时同步改 ``EMBEDDING_DIM``（见 models/law.py）。
- 一致性约束：入库向量与检索查询向量必须同一嵌入器（同一模型+同一维度），否则余弦无意义。
"""
from __future__ import annotations

from app.request_tracing import traced

import hashlib
import math
import os
import threading
from pathlib import Path
from typing import Protocol

# 默认嵌入模型与维度（2026-07-29 从 bge-m3/1024 切到 bge-small-zh-v1.5/512，治 starter OOM）。
DEFAULT_BGE_MODEL = os.environ.get("BGE_MODEL", "BAAI/bge-small-zh-v1.5")
DEFAULT_EMBEDDING_DIM = int(os.environ.get("EMBEDDING_DIM", "512"))


class Embedder(Protocol):
    dim: int

    @traced
    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class HashEmbedder:
    """确定性、零依赖的嵌入：字符 2-gram 散列入桶 + L2 归一。

    非语义级，仅用于管线连通与检索排序的离线冒烟/回归；真实语义检索用 BGEEmbedder。
    """

    def __init__(self, dim: int = DEFAULT_EMBEDDING_DIM) -> None:
        self.dim = dim

    def _tokens(self, text: str) -> list[str]:
        text = text.strip()
        grams = [text[i:i + 2] for i in range(len(text) - 1)]
        return grams or ([text] if text else ["∅"])

    @traced
    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            v = [0.0] * self.dim
            for tok in self._tokens(t):
                idx = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % self.dim
                v[idx] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


class BGEEmbedder:
    """本地中文嵌入（bge 系列，延迟加载 sentence-transformers）。模型/维度经环境变量可配。"""

    _MODEL_CACHE: dict[str, object] = {}

    def __init__(self, model_name: str = DEFAULT_BGE_MODEL, dim: int = DEFAULT_EMBEDDING_DIM) -> None:
        self.dim = dim
        self.model_name = model_name
        self._model = None
        self._mu = threading.Lock()

    @traced
    def _load(self):
        with self._mu:
            return self._load_unlocked()

    def _load_unlocked(self):
        if self._model is None:
            cached = self._MODEL_CACHE.get(self.model_name)
            if cached is not None:
                self._model = cached
                return self._model
            # 红线2：嵌入模型一律本地。sentence_transformers 加载时即使模型已在 HF 缓存，
            # 仍会向 huggingface.co / hf-mirror.com 发 HEAD 探活（etag），且 huggingface_hub
            # 在模块首次导入时已固化 HF_HUB_OFFLINE 常量——故必须显式传 local_files_only=True。
            _cache_dir = (Path.home() / ".cache" / "huggingface" / "hub"
                          / ("models--" + self.model_name.replace("/", "--")))
            is_cached = _cache_dir.exists()
            if is_cached:
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            from sentence_transformers import SentenceTransformer  # lazy, 本地

            if is_cached:
                try:
                    self._model = SentenceTransformer(self.model_name, local_files_only=True)
                except TypeError:
                    self._model = SentenceTransformer(self.model_name)
            else:
                self._model = SentenceTransformer(self.model_name)
            self._MODEL_CACHE[self.model_name] = self._model
        return self._model

    @traced
    def embed(self, texts: list[str]) -> list[list[float]]:
        # 单例后多人同时 encode 同一份权重：SentenceTransformer 非线程安全，串行化。
        with self._mu:
            vecs = self._load_unlocked().encode(texts, normalize_embeddings=True)
        return [list(map(float, v)) for v in vecs]
