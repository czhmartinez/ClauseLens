"""L2 语义闸（敏感/涉密灰色地带判别，2026-09-18 合规体系 §3.1 落地）。

定位（三层架构 L0/L1/L2 的 L2）：
- L0 正则/DLP 拦确定性已知格式（信用代码/账号/密级关键词）——判定层唯一入口（红线1）。
- L1 本地 NER 补裸实体召回（人名/机构名）。
- **L2 本模块**：当 L0/L1 都拿不准时，对文本整体做「是否涉密/敏感」的语义判别，
  处理灰色地带（无密级关键词但语义上像涉密，或有密级词但实为引用法规的误报）。

实现（选型原则 §3.1：阻力最小路径）：**本地嵌入（bge，红线2 不出境）+ 类别质心余弦分类**——
复用项目已在用的 ``default_embedder()``（bge 优先、未装自动降级 HashEmbedder 兜底），
直出结构化标签，零新增重依赖、CPU 可跑。

红线约束（与本项目四条红线对齐，测试钉死）：
- 红线1：本模块**只做召回增强/升档提示，绝不进判定层**——不触碰任何确定性执行器/价税勾稽。
- 红线2：嵌入一律本地（bge），文本不出境；涉密场景同样本地，零外部调用。
- 业务拍板权在人：**只许保守升档**（用户选了宽松档但语义像涉密 → 提示升档）；
  **禁止自动降档/自动放行**（用户选了涉密，语义不像也不降）。模型不替人改判。
- 可降级：嵌入器不可用/置信不足 → 返回 hint=None，回退纯 L0（不挡主流程、不报错）。
"""
from __future__ import annotations

from app.request_tracing import traced

import math
from dataclasses import dataclass, field

# 敏感度档位（与 core/llm/router.py Sensitivity 对齐，此处用字符串避免循环依赖）。
_SEVERITY_ORDER = {"一般国内": 0, "含商业秘密": 1, "海外敏感": 2, "涉密": 3}

# 类别质心种子样本（v1 先验：每类若干代表性表述，嵌入取均值作该类质心）。
# 通用演示语句，用于区分保密等级，不绑定行业或组织。
# 提升行业文本的判别贴合度。真实标注语料到位后应替换为实测样本（选型原则：杠杆在标注数据质量）。
_SEEDS: dict[str, list[str]] = {
    "涉密": [
        "本文件机密★三年，未经批准不得复制、转发或向第三方披露。",
        "机密级事项，涉及国防军工科研生产，知悉范围严格限定。",
        "本合同所载技术参数属国家秘密，泄密将依法追究责任。",
        "绝密★长期，仅限授权人员在保密场所查阅。",
        # 依法定密或者受管制的项目文件
        "本合同所附项目文件依法定密，密级为机密★五年。",
        "本项目技术档案按国家秘密管理，未经批准不得提供。",
    ],
    "含商业秘密": [
        "本条所涉价格、配方、客户名单属商业秘密，双方负有保密义务。",
        "未经书面同意，任何一方不得向第三方泄露本合同商业条款。",
        "本协议附件包含公司核心技术秘密与经营信息，须严格保密。",
        "保密期内，乙方不得利用甲方商业秘密从事竞争性业务。",
        # 通用示例：设计、工艺、成本和定价
        "产品设计和供应商报价属甲方商业秘密，乙方不得外泄。",
        "未公开的设备图纸和测试数据为公司核心技术秘密。",
        "阳极炭块的理化指标、合格率与单位成本数据属商业秘密，严禁外传。",
        "设备改造图纸、专用工装设计与供应商价格信息均系商业秘密。",
        "本合同单价、折扣及年度采购量为商业敏感信息，未经同意不得披露。",
    ],
    "一般国内": [
        "甲乙双方本着平等自愿原则订立本合同。",
        "本合同一式两份，双方各执一份，签字盖章后生效。",
        "甲方按约定时间向乙方支付货款，乙方按期交付货物。",
        "因履行本合同发生争议，双方应友好协商解决。",
        # 常规采购、设备买卖和加工承揽的一般条款
        "甲方向乙方采购包装材料，规格、数量以订单为准，按适用标准验收。",
        "乙方供应零部件一批，质量符合行业标准，货到付款。",
        "设备保修期一年，保修范围内免费维修更换零部件。",
        "货物交付地点为甲方指定仓库，运输费用由乙方承担。",
    ],
}


@dataclass(frozen=True)
class SemanticHint:
    """语义闸输出（结构化标签）。hint=None 表示降级（置信不足/嵌入不可用），回退纯 L0。"""
    hint: str | None           # 语义判别的最可能档位；None=降级
    confidence: float          # 最高相似度（0..1）
    margin: float              # 与次优档位的差距（越大越确定）
    suggested_upgrade: bool    # 是否建议升档（hint 严格严于 chosen）
    reason: str                # 人读说明（供前端/审计）
    backend: str               # 实际用的嵌入器（bge / hash-fallback）


class SemanticSensitivityGate:
    """L2 语义闸：本地嵌入 + 类别质心余弦相似度分类。可降级、只升档、涉密本地。"""

    def __init__(self, embedder=None, *, min_confidence: float = 0.62, min_margin: float = 0.04):
        # embedder 默认 None → 惰性取 default_embedder()（bge 优先，未装降级 hash）。
        # min_confidence/min_margin：置信门槛，低于则不给出判别（回退 None，不误报）。
        self._embedder = embedder
        self._centroids: dict[str, list[float]] | None = None
        self._backend = ""
        self.min_confidence = min_confidence
        self.min_margin = min_margin

    # ---- 嵌入与质心（惰性构建）----
    def _get_embedder(self):
        if self._embedder is None:
            from app.core.legal.embedder_factory import default_embedder, has_bge

            self._embedder = default_embedder()
            self._backend = "bge" if has_bge() else "hash-fallback"
        elif not self._backend:
            # 外部注入（测试/自定义 embedder）：标注入类型名，审计可溯源实际后端。
            self._backend = f"injected:{type(self._embedder).__name__}"
        return self._embedder

    def _build_centroids(self) -> dict[str, list[float]]:
        if self._centroids is not None:
            return self._centroids
        emb = self._get_embedder()
        centroids: dict[str, list[float]] = {}
        for label, samples in _SEEDS.items():
            vecs = emb.embed(samples)
            dim = len(vecs[0])
            mean = [sum(v[i] for v in vecs) / len(vecs) for i in range(dim)]
            centroids[label] = _normalize(mean)
        self._centroids = centroids
        return centroids

    def _embedder_name(self) -> str:
        self._get_embedder()
        return self._backend

    # ---- 判别 ----
    def classify(self, text: str) -> SemanticHint | None:
        """对文本做语义判别。返回 SemanticHint；置信不足/嵌入不可用返回 None（降级回 L0）。"""
        if not (text or "").strip():
            return None
        try:
            emb = self._get_embedder()
            vec = _normalize(emb.embed([_truncate(text)])[0])
            centroids = self._build_centroids()
        except Exception:  # noqa: BLE001 - 嵌入不可用不挡主流程，降级回 L0
            return None
        sims = {label: _cos(vec, c) for label, c in centroids.items()}
        ranked = sorted(sims.items(), key=lambda kv: kv[1], reverse=True)
        (best, best_sim), (_, second_sim) = ranked[0], ranked[1]
        confidence = (best_sim + 1) / 2  # 余弦[-1,1] → [0,1]，便于读
        margin = best_sim - second_sim
        if best_sim < self.min_confidence or margin < self.min_margin:
            return None  # 置信不足：不给出判别，回退纯 L0（不误报）
        return SemanticHint(
            hint=best, confidence=round(confidence, 3), margin=round(margin, 3),
            suggested_upgrade=False,  # 由 semantic_sensitivity_hint 结合 chosen 填
            reason=f"语义判别倾向「{best}」（相似度 {confidence:.2f}，领先次优 {margin:.2f}）",
            backend=self._embedder_name(),
        )


_DEFAULT_GATE: SemanticSensitivityGate | None = None


@traced
def semantic_sensitivity_hint(chosen: str, text: str, gate: SemanticSensitivityGate | None = None) -> SemanticHint | None:
    """对「用户所选档位 + 文本」给语义升档提示。只升档不降档（业务拍板权在人）。

    chosen=用户当前选择的敏感度；text=合同文本。返回带 suggested_upgrade 的 SemanticHint；
    降级/置信不足/语义档位不严于所选 → 返回 None 或 suggested_upgrade=False。
    """
    global _DEFAULT_GATE
    if gate is None:
        if _DEFAULT_GATE is None:
            _DEFAULT_GATE = SemanticSensitivityGate()
        gate = _DEFAULT_GATE
    hint = gate.classify(text)
    if hint is None or hint.hint is None:
        return None
    # 只升档：语义判别严格严于所选档位才提示；不比所选更严 → 不打扰（也绝不降档）。
    upgrade = _SEVERITY_ORDER.get(hint.hint, 0) > _SEVERITY_ORDER.get(chosen, 0)
    return SemanticHint(
        hint=hint.hint, confidence=hint.confidence, margin=hint.margin,
        suggested_upgrade=upgrade,
        reason=(f"语义判别倾向「{hint.hint}」（相似度 {hint.confidence:.2f}），"
                + ("严于当前所选档位，建议升档复核。" if upgrade else "未严于当前所选档位，无需升档。")),
        backend=hint.backend,
    )


# ---- 工具 ----

def _truncate(text: str, limit: int = 2000) -> str:
    """嵌入前截断：长合同取首部+中部+尾部拼接，覆盖密级标识常见位置（开头/结尾落款）。"""
    t = text.strip()
    if len(t) <= limit:
        return t
    head = t[: limit // 2]
    tail = t[-limit // 4:]
    mid_start = max(0, len(t) // 2 - limit // 8)
    mid = t[mid_start: mid_start + limit // 4]
    return head + "\n" + mid + "\n" + tail


def _normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))
