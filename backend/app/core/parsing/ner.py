"""L1 本地 NER（裸实体召回增强，2026-09-18 合规体系 §3.1 落地）。

定位（三层架构 L0/L1/L2 的 L1）：补 L0 正则抓不全的**裸实体**——
人名（联系人/经办人，无「法定代表人」前缀）、无后缀机构名（"华为""中铝"这类不带
「有限公司/集团」后缀的）、地址地名。这些正是脱敏与敏感提示的正则盲区。

模型：``ckiplab/bert-base-chinese-ner``（BERT-base 中文 NER，OntoNotes 标签集），
**CPU 本地推理、零外发**（红线2：涉密/商业秘密文本不出境）。

红线约束（测试钉死）：
- 红线1：本模块**只做召回增强**，产出喂给「脱敏增强 + 敏感提示」，**绝不进判定层**
  （不触碰价税勾稽等确定性执行器）；是否脱敏/拦截由 L0 确定性规则拍板。
- 红线2：纯本地推理，文本不出境；模型加载走 HF 缓存（已缓存则强制 offline）。
- 可降级：模型未装/加载失败 → ``get_ner_engine()`` 返回 ``NullNerEngine``，
  所有调用方拿到空结果、自动回退纯 L0，不挡主流程。

实体清洗：该模型对中文按 subword 切分、输出带空格且实体常被切碎（"示 例 组 织 股 份 有 限 公"
+ "司"），``extract_entities`` 负责去空格、合并相邻同类型碎片为完整实体。
"""
from __future__ import annotations

from app.request_tracing import traced

import os
import threading
from dataclasses import dataclass
from pathlib import Path

NER_MODEL = os.environ.get("NER_MODEL", "ckiplab/bert-base-chinese-ner")

# 召回增强关注的实体类型（其余 DATE/CARDINAL/QUANTITY 等已由 L0 正则覆盖或不敏感，不重复召回）。
_FOCUS_LABELS = {"PERSON", "ORG", "LOC", "GPE", "FAC"}


@dataclass(frozen=True)
class NerEntity:
    text: str       # 清洗后的实体原文（去空格、合并碎片）
    label: str      # PERSON / ORG / LOC / GPE / FAC
    score: float    # 模型置信度


def _clean(span: str) -> str:
    """去 subword 空格与 ## 前缀：'示 例 组 织' → '示例组织'；'##11' → '11'。"""
    return span.replace(" ", "").replace("##", "")


class NerEngine:
    """本地中文 NER（BERT token-classification pipeline），惰性加载模型。"""

    def __init__(self, model_name: str = NER_MODEL):
        self.model_name = model_name
        self._pipe = None
        self._failed = False
        # 多条内规在线程池里并发脱敏：同一 transformers pipeline 并发加载或推理会卡死或崩溃
        # （2026-11-19 模板包实跑，整个后端无响应），加载与推理都串行。
        self._lock = threading.Lock()

    @traced
    def _load(self):
        if self._pipe is not None:
            return self._pipe
        with self._lock:
            return self._load_locked()

    def _load_locked(self):
        if self._pipe is None:
            # 镜像内目录（NER_MODEL=/models/ner，构建期烤入）：直读，不经 HF 缓存判断与下载开关。
            if Path(self.model_name).is_dir():
                from transformers import pipeline  # lazy，本地

                self._pipe = pipeline("token-classification", model=self.model_name,
                                      aggregation_strategy="simple")
                return self._pipe
            # 红线2：模型一律本地。已缓存 → 强制 offline 直读（HF 被墙防假死，与 BGE 同款处理）；
            # 未缓存 → 仅在 settings.ner_model_download 开启时才联网下载（默认关=不下载，回退降级）。
            cache = Path.home() / ".cache" / "huggingface" / "hub" / ("models--" + self.model_name.replace("/", "--"))
            if cache.exists():
                os.environ.setdefault("HF_HUB_OFFLINE", "1")
                os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            else:
                try:
                    from app.config import get_settings
                    allow_download = get_settings().ner_model_download
                except Exception:  # noqa: BLE001
                    allow_download = False
                if not allow_download:
                    # 未缓存且未允许下载 → 抛错由 extract_entities 捕获降级（不联网、不卡死）。
                    raise RuntimeError(f"NER 模型未缓存且 ner_model_download=关，降级纯正则：{self.model_name}")
                os.environ.pop("HF_HUB_OFFLINE", None)
                os.environ.pop("TRANSFORMERS_OFFLINE", None)
            from transformers import pipeline  # lazy，本地

            self._pipe = pipeline("token-classification", model=self.model_name,
                                  aggregation_strategy="simple")
        return self._pipe

    @traced
    def extract_entities(self, text: str) -> list[NerEntity]:
        """抽取关注类型的实体，去空格+合并相邻同类碎片。模型不可用返回 []（降级）。"""
        if not (text or "").strip() or self._failed:
            return []
        try:
            pipe = self._load()
        except Exception:  # noqa: BLE001 - 加载失败降级空结果，回退纯 L0
            # 记住失败：加载可能卡在联网下载数分钟，每次外发脱敏都重来会把每个请求拖到分钟级
            self._failed = True
            return []
        try:
            with self._lock:  # 同一 pipeline 并发推理会崩溃或卡死，串行调用
                raw = pipe(text[:4000])  # 截断防爆显存/超时，长文本取前段足够抽主体/人名
        except Exception:  # noqa: BLE001 - 推理失败降级空结果，回退纯 L0
            return []
        return _merge_fragments(raw)


class NullNerEngine:
    """降级引擎：模型不可用时的零操作实现（返回空，调用方自动回退纯 L0）。"""

    @traced
    def extract_entities(self, text: str) -> list[NerEntity]:
        return []


_engine: NerEngine | None = None


def get_ner_engine(enabled: bool = True):
    """取 NER 引擎；enabled=False 或 transformers 不可用 → NullNerEngine（可降级红线）。"""
    global _engine
    if not enabled:
        return NullNerEngine()
    import importlib.util
    if importlib.util.find_spec("transformers") is None or importlib.util.find_spec("torch") is None:
        return NullNerEngine()
    if _engine is None:
        _engine = NerEngine()
    return _engine


def _merge_fragments(raw: list[dict]) -> list[NerEntity]:
    """把相邻同类型碎片合并成完整实体（'示 例 组 织 股 份 有 限 公'+'司' → '示例组织股份有限公司'）。

    该模型对中文常把长实体切成多段；pipeline aggregation 已合并 B/I/E 子词，
    这里再按「label 相同且原文位置相邻/重叠」二次合并，并清洗空格。
    """
    items = []
    for e in raw:
        label = e.get("entity_group", "")
        if label not in _FOCUS_LABELS:
            continue
        items.append({"label": label, "start": e.get("start", 0), "end": e.get("end", 0),
                      "text": _clean(e.get("word", "")), "score": float(e.get("score", 0.0))})
    items.sort(key=lambda x: x["start"])
    merged: list[dict] = []
    for it in items:
        if not it["text"]:
            continue
        # 与上一个实体同类且紧邻/重叠（间隔≤1字符，容忍去空格前的分隔）→ 合并
        if merged and merged[-1]["label"] == it["label"] and it["start"] - merged[-1]["end"] <= 1:
            merged[-1]["text"] += it["text"]
            merged[-1]["end"] = max(merged[-1]["end"], it["end"])
            merged[-1]["score"] = min(merged[-1]["score"], it["score"])
        else:
            merged.append(dict(it))
    # 去重保序（同文本同类型只留一个），过滤过短无意义碎片（单字非 PERSON 通常无召回价值）
    seen = set()
    out: list[NerEntity] = []
    for m in merged:
        key = (m["label"], m["text"])
        if key in seen:
            continue
        seen.add(key)
        if len(m["text"]) < 2 and m["label"] != "PERSON":
            continue
        out.append(NerEntity(text=m["text"], label=m["label"], score=round(m["score"], 3)))
    return out


@traced
def ner_sensitive_entities(text: str, *, enabled: bool = True) -> list[NerEntity]:
    """对外入口：抽取文本中的敏感裸实体（人名/机构/地名）。降级时返回 []。"""
    return get_ner_engine(enabled).extract_entities(text)
