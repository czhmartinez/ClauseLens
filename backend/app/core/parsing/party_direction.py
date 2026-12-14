"""我方角色与交易方向识别（R-03，纯代码，红线 1 同源：不调用大模型）。

「甲方/乙方」只是签约顺序，本身不代表买卖方向：同一家公司在采购合同里可以是乙方、在销售合同里可以是甲方。
方向只认两类证据，依次采用，证据不足就返回 unknown（宁可中立也不猜）：
  1. 显式买卖角色词——角色括号（甲方（采购方））、同位语（以下简称“需方”）、角色栏本身就是买方/卖方；
  2. 付款条款推断——“价款由甲方支付”“向乙方支付”等，付款方=买方、收款方=卖方。

本模块只回答“谁是买方/卖方、我方在哪一边”；收付款字段核对（entity）、立场提示（context_inject）、
合同类型方向校验（check_ctype_direction）都消费它，口径只在这里定一份。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# 角色词→方向。长词在前，扫描时命中即抹掉，避免「接受服务方」被「服务方」重复命中成卖方。
_ROLE_WORDS: tuple[tuple[str, str], ...] = (
    ("接受服务方", "buyer"), ("服务提供方", "seller"),
    ("买受人", "buyer"), ("购买方", "buyer"), ("购货方", "buyer"), ("订货方", "buyer"),
    ("采购方", "buyer"), ("委托方", "buyer"), ("发包方", "buyer"), ("发包人", "buyer"),
    ("定作人", "buyer"), ("承租方", "buyer"), ("买方", "buyer"), ("需方", "buyer"), ("客户", "buyer"),
    ("出卖人", "seller"), ("销售方", "seller"), ("供货方", "seller"), ("供应方", "seller"),
    ("供应商", "seller"), ("受托方", "seller"), ("承包方", "seller"), ("承包人", "seller"),
    ("承揽人", "seller"), ("出租方", "seller"), ("服务方", "seller"), ("卖方", "seller"), ("供方", "seller"),
)
_ORDINAL = ("甲", "乙", "丙", "丁")
_ORDINAL_LABELS = tuple(f"{o}方" for o in _ORDINAL)

# 付款条款里的主体指代：只认序号方（买卖角色词已在第 1 步处理）
_LBL = "(" + "|".join(_ORDINAL_LABELS) + ")"
_PAYEE_PATS = (
    re.compile(r"向\s*" + _LBL + r"\s*(?:指定账户\s*)?(?:支付|付款|预付|结算|汇)"),
    re.compile(r"(?:支付|付款|结算)\s*给\s*" + _LBL),
    re.compile(r"(?:支付|付|汇)至\s*" + _LBL),
)
_PAYER_PATS = (
    re.compile(r"由\s*" + _LBL + r"\s*(?:负责)?(?:支付|承担|付款)"),
    re.compile(_LBL + r"\s*(?:应当|应|须|需要|需|将|同意|负责|必须)?\s*(?:在[^，。；\n]{0,25}?(?:后|内|前)|按[^，。；\n]{0,12}?)?"
                      r"(?:向[^，。；\n]{0,8}?)?(?:支付|付款|预付|付清|结清)"),
)

# 付款方向只看“价款类”分句：违约金/赔偿的付款方向与交易方向相反（卖方违约付给买方），不能混算
_PRICE_WORDS = re.compile(r"价款|货款|合同款|合同价|服务费|款项|租金|预付款|进度款|尾款|质保金|对价|结算款|应付")
_PENALTY_WORDS = re.compile(r"违约金|赔偿|罚|滞纳|损失|退还|返还|补偿|保证金")

BUYER, SELLER = "buyer", "seller"
_SIDE_ZH = {BUYER: "买方（付款方）", SELLER: "卖方（收款方）"}


@dataclass
class PartyDirection:
    our_side: str                       # buyer | seller | internal | unknown
    our_roles: list[str] = field(default_factory=list)       # 我方主体在合同中的角色栏原文（如 甲方（委托方））
    counterpart_internal: bool = False  # 对方也是集团主体（our_side == internal）
    basis: str = ""                     # 人话依据；不含主体名称，可随提示词外发
    # 与 facts.parties 等长：每个主体的买卖角色 buyer / seller / None（未能确定）
    trade_roles: list[str | None] = field(default_factory=list)
    # internal 时我方各主体的买卖角色，如 ["buyer", "seller"]；识别不到则为空
    our_trade_roles: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"our_side": self.our_side, "our_roles": list(self.our_roles),
                "counterpart_internal": self.counterpart_internal, "basis": self.basis,
                "our_trade_roles": list(self.our_trade_roles)}


def get_group_keywords() -> tuple[str, ...]:
    """集团主体名录（config.group_entity_keywords，/settings 可改）。"""
    from app.config import get_settings

    return tuple(k for k in (get_settings().group_entity_keywords or []) if k)


def is_group_entity(name: str | None, keywords: tuple[str, ...] | None = None) -> bool:
    kws = keywords if keywords is not None else get_group_keywords()
    return bool(name) and any(k in name for k in kws)


def role_word_side(text: str | None) -> str | None:
    """文本里的显式买卖角色词→方向；买卖词同时出现（互相矛盾）或没有→None。"""
    if not text:
        return None
    rest, found = text, set()
    for word, side in sorted(_ROLE_WORDS, key=lambda x: -len(x[0])):
        if word in rest:
            found.add(side)
            rest = rest.replace(word, "")
    return next(iter(found)) if len(found) == 1 else None


def _bare_label(role: str | None) -> str | None:
    """角色栏里的序号方（甲方/乙方…），去掉括号说明；买卖角色词本身返回 None。"""
    m = re.match(r"\s*([甲乙丙丁])\s*方", role or "")
    return f"{m.group(1)}方" if m else None


def _designation_side(label: str, name: str | None, text: str) -> tuple[str | None, str]:
    """序号方在正文里的买卖标注：「甲方（采购方）」「甲方：…（以下简称“需方”）」。返回 (方向, 原文依据)。"""
    sides: dict[str, str] = {}
    for m in re.finditer(re.escape(label) + r"\s*[（(]\s*([^）)\n]{1,12}?)\s*[）)]", text):
        s = role_word_side(m.group(1))
        if s:
            sides.setdefault(s, m.group(0))
    # 同位语：以下简称只在同一行内、紧跟甲方标签或主体名之后才算，避免串到别的主体
    anchors = [re.escape(label) + r"\s*[:：]"]
    if name:
        anchors.append(re.escape(name))
    for anc in anchors:
        for m in re.finditer(anc + r"[^\n]{0,80}?以下(?:简称|称)\s*[“\"「『‘']?([^”\"」』’'）)\s，,]{1,8})", text):
            s = role_word_side(m.group(1))
            if s:
                sides.setdefault(s, f"{label}以下简称「{m.group(1)}」")
    if len(sides) == 1:
        side, src = next(iter(sides.items()))
        return side, src
    return None, ""


def _payment_roles(text: str, labels: list[str]) -> dict[str, str]:
    """付款条款推断：对尚未确定的序号方，按“由X支付/向Y支付”推出买方/卖方。冲突或无证据不下结论。"""
    payer = {l: 0 for l in labels}
    payee = {l: 0 for l in labels}
    for clause in re.split(r"[。；;\n]", text):
        if not _PRICE_WORDS.search(clause) or _PENALTY_WORDS.search(clause):
            continue
        for pat in _PAYER_PATS:
            for m in pat.finditer(clause):
                if m.group(1) in payer:
                    payer[m.group(1)] += 1
        for pat in _PAYEE_PATS:
            for m in pat.finditer(clause):
                if m.group(1) in payee:
                    payee[m.group(1)] += 1
    out: dict[str, str] = {}
    if len(labels) == 2:
        a, b = labels
        buy_a, buy_b = payer[a] + payee[b], payer[b] + payee[a]
        if buy_a and not buy_b:
            out = {a: BUYER, b: SELLER}
        elif buy_b and not buy_a:
            out = {b: BUYER, a: SELLER}
        return out
    for l in labels:                       # 三方及以上：只认该方自身单向证据
        if payer[l] and not payee[l]:
            out[l] = BUYER
        elif payee[l] and not payer[l]:
            out[l] = SELLER
    return out


def resolve_party_direction(facts, full_text: str = "") -> PartyDirection:
    """识别各主体的买卖角色，并判定我方（集团主体）所处方向。"""
    parties = list(getattr(facts, "parties", None) or [])
    text = full_text or getattr(facts, "full_text", "") or ""
    if not parties:
        return PartyDirection("unknown", basis="未识别到合同主体，无法判断我方买卖方向")

    kws = get_group_keywords()
    n = len(parties)
    roles: list[str | None] = [None] * n
    src: list[str] = [""] * n

    # 1) 角色栏自带买卖词（含括号说明）
    for i, p in enumerate(parties):
        s = role_word_side(p.role)
        if s:
            roles[i], src[i] = s, f"角色栏标注为「{p.role}」"
    # 2) 正文对序号方的买卖标注
    for i, p in enumerate(parties):
        label = _bare_label(p.role)
        if roles[i] is None and label:
            s, why = _designation_side(label, p.name, text)
            if s:
                roles[i], src[i] = s, f"合同写明{why}"
    # 3) 付款条款推断（仅对仍未确定的序号方）
    pending = {i: _bare_label(p.role) for i, p in enumerate(parties) if roles[i] is None and _bare_label(p.role)}
    if pending and text:
        known_labels = [lbl for lbl in (_bare_label(p.role) for p in parties) if lbl]
        # 两方合同里一方已由角色词确定时，付款方向推断仍按两个序号方整体判，避免单向证据被另一方误吞
        by_pay = _payment_roles(text, list(dict.fromkeys(known_labels)))
        for i, lbl in pending.items():
            if lbl in by_pay:
                roles[i], src[i] = by_pay[lbl], f"按付款条款推断（{lbl}为{'付款' if by_pay[lbl] == BUYER else '收款'}一方）"
    # 4) 两方合同：一方已知另一方未知 → 取反
    if n == 2:
        for i, j in ((0, 1), (1, 0)):
            if roles[i] and roles[j] is None:
                roles[j] = SELLER if roles[i] == BUYER else BUYER
                src[j] = "对方已确定，另一方取反"

    our_idx = [i for i, p in enumerate(parties) if is_group_entity(p.name, kws)]
    other_idx = [i for i in range(n) if i not in our_idx]
    our_labels = [(parties[i].role or "我方") for i in our_idx]

    if not our_idx:
        return PartyDirection("unknown", trade_roles=roles,
                              basis="合同主体中未识别到集团主体（可在系统设置的「集团主体名录」补充），无法判断我方买卖方向")
    if len(our_idx) >= 2 and not other_idx:
        known = [roles[i] for i in our_idx if roles[i]]
        desc = "、".join(f"{parties[i].role or '一方'}为{_SIDE_ZH[roles[i]]}" for i in our_idx if roles[i])
        return PartyDirection("internal", our_roles=our_labels, counterpart_internal=True,
                              trade_roles=roles, our_trade_roles=known,
                              basis="签约双方均为集团内部主体" + (f"（{desc}）" if desc else ""))
    if not other_idx:                                   # 只抽到我方单方
        return PartyDirection("unknown", our_roles=our_labels, trade_roles=roles,
                              basis="仅识别到我方单方主体，缺少交易对手，无法判断买卖方向")

    sides = {roles[i] for i in our_idx}
    if len(sides) == 1 and None not in sides:
        side = sides.pop()
        i = our_idx[0]
        return PartyDirection(side, our_roles=our_labels, trade_roles=roles,
                              basis=f"我方（{parties[i].role or '我方'}）{src[i]}，处于{_SIDE_ZH[side]}一侧")
    return PartyDirection(
        "unknown", our_roles=our_labels, trade_roles=roles,
        basis="甲方/乙方只是签约顺序，不代表买卖方向；合同中未找到明确的买方/卖方（采购方/供货方等）标注，"
              "也无法从付款条款推断付款方")


# ---- 合同类型方向校验 ----

_PROCUREMENT_CATS = {"cat01", "cat02", "cat03"}
_SALES_CATS = {"cat07", "cat12"}
# 同类别里买卖不定的类型：不据此校验
_DIRECTION_NEUTRAL = {"资产", "国际货物买卖合同", "关联交易合同"}


def ctype_direction_class(ctype: str | None) -> str | None:
    """合同类型归属：procurement（我方作买方的类型）/ sales（我方作卖方的类型）/ None（不定）。"""
    name = (ctype or "").strip()
    if not name or name in _DIRECTION_NEUTRAL:
        return None
    from app.core.rules.ctype_match import load_ctype_index

    cat = load_ctype_index().get("unambiguous", {}).get(name)
    if cat in _PROCUREMENT_CATS:
        return "procurement"
    if cat in _SALES_CATS:
        return "sales"
    if "采购" in name:
        return "procurement"
    if "销售" in name or "出口" in name:
        return "sales"
    return None


def check_ctype_direction(ctype: str | None, direction: PartyDirection | None) -> str | None:
    """合同类型与我方买卖方向冲突时的人话提示；无冲突 / 无法判断返回 None。只提示，不改类型。"""
    if direction is None or not (ctype or "").strip():
        return None
    ctype = ctype.strip()
    if direction.our_side == "internal":
        if ctype == "关联交易合同":
            return None
        return (f"集团内部关联交易：签约双方均为集团主体，当前合同类型为「{ctype}」，"
                "请确认按关联交易口径审查（定价公允性、价税合规）。")
    cls = ctype_direction_class(ctype)
    if cls == "sales" and direction.our_side == BUYER:
        return (f"合同类型「{ctype}」属销售类，但本合同中我方为买方/付款方（{direction.basis}），"
                "合同类型可能选错，请确认（系统不会自动更改类型）。")
    if cls == "procurement" and direction.our_side == SELLER:
        return (f"合同类型「{ctype}」属采购类，但本合同中我方为卖方/收款方（{direction.basis}），"
                "合同类型可能选错，请确认（系统不会自动更改类型）。")
    return None


def ctype_warning_for(ctype: str | None, facts, full_text: str = "") -> str | None:
    """便捷入口：按合同要素现算方向后校验类型。facts 为空返回 None。"""
    if facts is None or not (ctype or "").strip():
        return None
    return check_ctype_direction(ctype, resolve_party_direction(facts, full_text))
