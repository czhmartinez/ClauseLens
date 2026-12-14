"""自主红线 + 立场协商（P3.2）：基于 playbook 立场生成"红线主张 + 谈判空间"。

读取规则 ``standard_position``（法务归口填的 playbook 立场，如
``{"立场": "我方优先", "可让渡": "付款节点≤45天", "底线": "违约金不低于LPR四倍"}``），
对每条立场的**可协商项**生成结构化谈判策略：
- ``claim``（红线主张）：我方应坚持的最优条款表述；
- ``fallback``（可让渡空间）：谈判中最多可退到哪一步（来自 standard_position.可让渡）；
- ``floor``（底线）：不可突破的红线（来自 standard_position.底线），人处理例外。

红线：
- 红线2：本服务只**组装立场数据**给上游（起草/审查的 LLM 提示），本身不调 LLM、不碰路由；
  外送内容由调用方按敏感度路由（涉密走本地）。
- 红线3：立场全部来自 ``standard_position``（法务填的真实 playbook），**缺失项如实标
  "未设立场"**，绝不编造谈判空间。

确定性：本模块纯代码（解析 standard_position 结构化字段），不做模糊推断。
"""
from __future__ import annotations

from app.request_tracing import traced

from dataclasses import dataclass, field


@dataclass
class NegotiationItem:
    rule_id: str
    rule_name: str
    stance: str            # 立场（如"我方优先"）
    claim: str             # 红线主张（最优条款表述）
    fallback: str          # 可让渡空间（最多退到哪）
    floor: str             # 底线（不可突破）
    has_position: bool     # 是否设了立场（False=未设，如实标注）


@dataclass
class NegotiationStrategy:
    items: list[NegotiationItem] = field(default_factory=list)
    positioned: int = 0            # 设了立场的条数
    unpositioned: int = 0          # 未设立场的条数
    summary: str = ""


# standard_position dict 里各意图字段的候选键（法务填写习惯的宽容匹配）
_STANCE_KEYS = ("立场", "主张", "stance")
_FALLBACK_KEYS = ("可让渡", "可协商", "让步空间", "退让", "可接受范围", "fallback")
_FLOOR_KEYS = ("底线", "红线", "不可接受", "底线值", "floor")
_CLAIM_KEYS = ("主张条款", "红线主张", "目标条款", "红线条款", "claim")

# 立场意图键的并集：用于区分"扁平立场对象" vs "{场景: 立场} 场景字典"。
_INTENT_KEYS = frozenset(_STANCE_KEYS + _FALLBACK_KEYS + _FLOOR_KEYS + _CLAIM_KEYS +
                         ("优先级", "让步策略"))


def _first(sp: dict, keys: tuple[str, ...]) -> str:
    for k in keys:
        v = sp.get(k)
        if v:
            return str(v)
    return ""


def _is_scenario_map(sp: dict) -> bool:
    """判断 standard_position 是"场景字典"（{场景: 立场对象}）还是扁平立场对象。

    场景字典：没有任何立场意图键，且值都是 dict。扁平对象：含 立场/可让渡/底线 等意图键。
    """
    if not isinstance(sp, dict) or not sp:
        return False
    if _INTENT_KEYS & sp.keys():
        return False
    return all(isinstance(v, dict) for v in sp.values())


@traced
def resolve_position(sp: dict | None, scenario: str | None) -> dict | None:
    """从 standard_position 解析出当前场景的扁平立场对象。

    - 扁平对象（含意图键）→ 原样返回（单场景立场，向后兼容）。
    - 场景字典 → 优先取 ``scenario`` 对应项；取不到回退 None（不跨场景误用立场，红线3）。
    """
    if not sp:
        return None
    if _is_scenario_map(sp):
        if scenario and scenario in sp:
            return sp[scenario]
        return None  # 场景字典但当前场景无立场 → 不编造、不跨场景误用
    return sp


@traced
def build_strategy(rules_with_position: list[tuple[str, str, dict | None]],
                   scenario: str | None = None) -> NegotiationStrategy:
    """从 [(rule_id, rule_name, standard_position)] 构建谈判策略。

    ``scenario``：当前合同业态（可配置的业务场景，如“原材料采购”）。
    standard_position 为场景字典时按 scenario 取对应当前业态的立场；
    为扁平对象时直接用（单场景立场）。无立场 → has_position=False 如实标注。
    """
    strat = NegotiationStrategy()
    for rule_id, name, sp in rules_with_position:
        flat = resolve_position(sp, scenario)
        if not flat:
            strat.items.append(NegotiationItem(
                rule_id=rule_id, rule_name=name, stance="", claim="", fallback="", floor="",
                has_position=False))
            strat.unpositioned += 1
            continue
        stance = _first(flat, _STANCE_KEYS)
        claim = _first(flat, _CLAIM_KEYS) or stance
        fallback = _first(flat, _FALLBACK_KEYS)
        floor = _first(flat, _FLOOR_KEYS)
        strat.items.append(NegotiationItem(
            rule_id=rule_id, rule_name=name, stance=stance, claim=claim,
            fallback=fallback, floor=floor, has_position=True))
        strat.positioned += 1
    strat.summary = (
        f"立场协商策略：{strat.positioned} 条已设立场（含红线主张/可让渡/底线），"
        f"{strat.unpositioned} 条未设立场（按通用公平条款，待 playbook 填充）。"
    )
    return strat


@traced
def strategy_prompt_block(strat: NegotiationStrategy) -> str:
    """把谈判策略渲染成 LLM 提示块（供起草/自主红线注入）。

    只放**已设立场**的项；未设立场的如实一句话带过（不编造谈判空间）。
    """
    if strat.positioned == 0:
        return "（playbook 立场为空：按通用公平条款起草，不臆造我方谈判空间。）"
    lines = ["【我方谈判策略（playbook 立场，须据此出红线主张+让渡空间）】"]
    for it in strat.items:
        if not it.has_position:
            continue
        seg = f"- {it.rule_name}：主张「{it.claim or it.stance}」"
        if it.fallback:
            seg += f"；可让渡至「{it.fallback}」"
        if it.floor:
            seg += f"；底线「{it.floor}」（不可突破，人处理例外）"
        lines.append(seg)
    if strat.unpositioned:
        lines.append(f"（另有 {strat.unpositioned} 条未设立场：按通用公平条款，不臆造让渡空间。）")
    return "\n".join(lines)
