"""友空间导入的三项自动匹配：合同类型 / 敏感度 / 制式模板。

设计边界（与四条红线一致）：
- **自动化只做到「有据可查」为止**：每次匹配都返回来源与理由（mapping / ai / input / auto），
  写进导入响应，友空间与人工都能复核；匹配不到就诚实回退，绝不硬塞一个类型。
- **敏感度只升不降**：只在调用方没传档位时才自动定档，依据是原文密级标识（L0）
  与本地语义闸（L2，文本不出境）；已传的档位永不降级。自动档不会判「海外敏感」——
  这一档要靠业务显式传（是否需要视为海外敏感属业务判断）。
- **制式模板的安全性质不变**：免审范围仍由「合同 vs 模板」的确定性 diff 决定，
  选错模板 = 全文偏离 = 全文照审，不会因为自动匹配而漏审。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.llm.router import Sensitivity
from app.core.roles import Role  # noqa: F401  (供调用方按角色扩展时使用)
from app.services.template_deviation import diff_against_template

_MAP_PATH = Path(__file__).resolve().parents[2] / "data" / "integration" / "ctype_map.json"

# 敏感度档位严格度（只升不降的判断依据）
_SEVERITY = {Sensitivity.GENERAL.value: 0, Sensitivity.TRADE_SECRET.value: 1,
             Sensitivity.OVERSEAS_SENSITIVE.value: 2, Sensitivity.CLASSIFIED.value: 3}


# ---------- 合同类型 ----------

@traced
def load_ctype_map(path: Path | None = None) -> dict[str, str]:
    """友空间合同类型字典映射。文件缺失/损坏 → 空映射（退化为包含匹配 + 内容判定）。"""
    try:
        data = json.loads((path or _MAP_PATH).read_text(encoding="utf-8"))
        return {str(k).strip(): str(v).strip() for k, v in (data.get("map") or {}).items()}
    except Exception:  # noqa: BLE001 — 映射文件坏了不该阻断导入
        return {}


def _known_types() -> list[str]:
    from app.knowledge.rule_loader import load_ctype_index

    return list(load_ctype_index().get("unambiguous", {}).keys())


def _norm(s: str) -> str:
    return re.sub(r"[\s\-_（）()【】\[\]]+", "", (s or "").strip())


@traced
def resolve_ctype(db: Session, raw: str | None, full_text: str, *,
                  sensitivity: Sensitivity = Sensitivity.GENERAL,
                  use_ai: bool = True) -> tuple[str | None, str, str]:
    """合同类型判定：入参精确 → 字典映射 → 包含匹配 → 内容 AI 判定。

    返回 ``(ctype, source, reason)``；source ∈ input/mapping/fuzzy/ai/none。
    ctype 一定是 ctype_index 里的既有类型（AI 也只从候选里选，不编造）。
    """
    types = _known_types()
    raw = (raw or "").strip()

    if raw:
        if raw in types:
            return raw, "input", "调用方传入的类型即本系统类型"
        mapping = load_ctype_map()
        mapped = mapping.get(raw) or mapping.get(_norm(raw))
        if mapped and mapped in types:
            return mapped, "mapping", f"友空间类型「{raw}」按字典映射为「{mapped}」"
        # 包含匹配：唯一命中才认（多命中说明歧义，交给内容判定）
        needle = _norm(raw)
        hits = {t for t in types if needle and (needle in _norm(t) or _norm(t) in needle)}
        if len(hits) == 1:
            only = next(iter(hits))
            return only, "fuzzy", f"友空间类型「{raw}」包含匹配到「{only}」"

    if use_ai and (full_text or "").strip():
        from app.core.rules.ctype_suggester import suggest_ctype

        sug = suggest_ctype(full_text, types, sensitivity=sensitivity)
        if sug is not None:
            return sug.ctype, "ai", f"按合同内容判定为「{sug.ctype}」{('：' + sug.reason) if sug.reason else ''}"

    reason = ("友空间类型未在本系统类型表中、内容判定也未命中" if raw
              else "未传合同类型，内容判定未命中")
    return None, "none", reason


def known_types() -> list[str]:
    """本系统可选的合同类型（与 ``resolve_ctype`` 同一份清单）。"""
    return _known_types()


def form_ctype(db: Session, pk_bo: str) -> dict | None:
    """按友空间审批单模板查对照的合同类型；未配置，或类型已不在本系统类型表中 → None。"""
    from app.models import FormCtypeMap

    row = db.get(FormCtypeMap, (pk_bo or "").strip())
    if row is None or row.ctype not in _known_types():
        return None
    return {"ctype": row.ctype, "form_name": row.form_name}


# ---------- 敏感度 ----------

@traced
def resolve_sensitivity(raw: str | None, full_text: str, *, settings=None) -> tuple[str, str, str]:
    """敏感度定档：调用方传了就用（只升不降）；没传才自动定档。

    自动定档只看确定性与本地语义信号，且**不会判「海外敏感」**——该档属业务判断。
    返回 ``(sensitivity, source, reason)``；source ∈ input/auto/auto_default。
    """
    from app.config import get_settings

    settings = settings or get_settings()
    if raw:
        return raw, "input", "调用方传入"

    from app.core.parsing.sensitivity_hint import detect_sensitivity_signals

    sig = detect_sensitivity_signals(full_text)
    chosen = Sensitivity.GENERAL.value
    reason = ""
    if sig["state_secret"]:
        chosen = Sensitivity.CLASSIFIED.value
        reason = f"检测到国家秘密标识：{'、'.join(sig['state_secret'][:3])}"
    elif sig["commercial"]:
        chosen = Sensitivity.TRADE_SECRET.value
        reason = f"检测到商业秘密/保密标识：{'、'.join(sig['commercial'][:3])}"

    # L2 语义闸：只在比当前更严时升档（本地嵌入，文本不出境；不可用则自动降级）
    if getattr(settings, "semantic_gate_enabled", True):
        try:
            from app.core.parsing.semantic_gate import semantic_sensitivity_hint

            hint = semantic_sensitivity_hint(chosen, full_text)
            if hint and hint.suggested_upgrade and hint.hint \
                    and _SEVERITY.get(hint.hint, 0) > _SEVERITY.get(chosen, 0) \
                    and hint.hint != Sensitivity.OVERSEAS_SENSITIVE.value:
                chosen = hint.hint
                reason = (reason + "；" if reason else "") + hint.reason
        except Exception:  # noqa: BLE001 — 语义闸不可用不挡导入
            pass

    if reason:
        return chosen, "auto", reason
    return chosen, "auto_default", "未发现密级标识，按一般国内处理（可在友空间显式传档位覆盖）"


# ---------- 制式模板 ----------

@traced
def resolve_template(db: Session, *, ctype: str | None, full_text: str,
                     is_standard: bool, template_code: str | None) -> tuple[object | None, dict]:
    """制式模板解析：显式 code 优先；否则拿正文与候选模板逐份比对，选实质偏离最少、一致率最高的。

    候选为该类型的启用模板（没有则看全部启用模板）；一致率低于护栏（与内容明显不符）的不选，都不符就不猜。
    返回 ``(template|None, info)``，info 含 matched/by/reason，写进导入响应供复核。
    """
    from app.models import ContractTemplate

    if (template_code or "").strip():
        t = db.execute(select(ContractTemplate)
                       .where(ContractTemplate.code == template_code.strip())).scalar_one_or_none()
        if t is None:
            return None, {"matched": False, "by": "code",
                          "reason": f"模板 code 不存在：{template_code}"}
        if not t.is_active:
            return None, {"matched": False, "by": "code", "reason": f"模板「{t.name}」已停用"}
        return t, {"matched": True, "by": "code", "reason": f"按 code 指定「{t.name}」"}

    if not is_standard:
        return None, {"matched": False, "by": None, "reason": "非制式合同，不匹配模板"}

    active = db.execute(select(ContractTemplate)
                        .where(ContractTemplate.is_active.is_(True))).scalars().all()
    if not active:
        return None, {"matched": False, "by": None,
                      "reason": "标为制式合同，但模板库没有启用中的模板；按非标全量审查"}

    # 标准件、散装品两份范本几乎一样（一致率常只差 0.02），只比一致率分不开；先比实质偏离条数。
    same_type = [t for t in active if ctype and t.ctype == ctype]
    pool = same_type or active
    scored = []
    for t in pool:
        d = diff_against_template(t.full_text or "", full_text or "")
        scored.append((d.n_modified + d.n_added + d.n_deleted, -d.consistency_ratio, d, t))
    scored.sort(key=lambda x: (x[0], x[1]))
    fit = [x for x in scored if not x[2].low_consistency]
    if not fit:
        best_ratio = -scored[0][1] if scored else 0.0
        scope = f"该类型（{ctype}）的" if same_type else "全部"
        return None, {"matched": False, "by": None,
                      "reason": f"正文与{scope}启用模板都明显不符（一致率最高 {best_ratio:.0%}）；按非标全量审查"}
    n, _, d, best = fit[0]
    reason = f"正文最接近「{best.name}」（一致率 {d.consistency_ratio:.0%}，实质偏离 {n} 处）"
    if len(fit) > 1 and fit[1][0] == n and abs(fit[1][1] - fit[0][1]) < 0.01:
        reason += f"；与「{fit[1][3].name}」同样接近"
    return best, {"matched": True, "by": "content", "reason": reason,
                  "consistency": round(d.consistency_ratio, 3), "substantive": n}
