"""脱敏器（P2.3，落 TODO T10.3；2026-07 探索2 升级）：含商业秘密合同外送前替换敏感标识。

红线2 强化：当路由 ``route(TRADE_SECRET)`` 且 ``trade_secret_allow_redacted_domestic=True``
（requires_redaction=True，走国产/前沿外部 API）时，**先脱敏再外送**——把可直接定位到
"本组织/对手方"的敏感标识替换为可还原占位符。mapping 只留服务端，绝不随请求外发。

两档 profile：
- ``base``（默认，行为与旧版完全一致）：信用代码/银行账号/金额(半角单位)/法定代表人/公司主体名。
- ``all_external``（硬脱敏档）：base 五类 + 手机号 + 座机/传真 + 电子邮箱 + 全角金额单位
  （圆/万圆/亿圆/万/亿）。外发启用的外部端点时由 ``router.maybe_redact`` 自动选用。

脱敏维度（确定性正则，不用大模型=红线1 同源纪律）。

纯函数、无外部调用；同一次 redact 内同一原值映射到同一占位符（保证还原一致）。
mapping 的事后关联用 ``ref_id`` 短指纹（sha256 of canonical mapping），mapping 本体只经
``persist_mapping`` 落审计库，绝不外发。
"""
from __future__ import annotations

from app.request_tracing import traced

import hashlib
import json
import re
from dataclasses import dataclass, field


@dataclass
class RedactionResult:
    text: str
    mapping: dict[str, str] = field(default_factory=dict)   # 占位符 → 原值（仅服务端保留）
    redacted_kinds: list[str] = field(default_factory=list)  # 命中的敏感类别（审计用）
    profile: str = "base"                                    # 本次所用脱敏档位
    ref_id: str = ""                                         # mapping 短指纹（审计关联，不可逆推原值）


# 各类敏感标识的匹配模式（确定性正则）
_CREDIT_CODE = re.compile(r"\b[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}\b")
_BANK_ACCOUNT = re.compile(r"\b\d{12,19}\b")                        # 银行账号（12-19 位连续数字）
_AMOUNT_CN = re.compile(r"[一二三四五六七八九十百千万亿零壹贰叁肆伍陆柒捌玖拾]+元(?:整)?")
_AMOUNT_NUM = re.compile(r"\b\d+(?:,\d{3})*(?:\.\d+)?\s*(?:元|万元|亿元)")
# 硬脱敏档补充：全角/口头金额单位（「113万元整」「2.5亿圆」「货款 113万」）。
# 「万|亿」单字后缀无 \b 可守（中文间无 word-boundary），用负向断言挡掉「万里/亿分之一/万年」；
# 数字前置 (?<![\d.,]) 防止命中上一处已脱敏金额的片段（如「113【金额-N】」的「113」）。
# 放 _AMOUNT_NUM 之前执行——长单位（万元整/万圆/亿圆）优先，「113万元」一次命中不被切碎。
_AMOUNT_NUM_FULL = re.compile(
    r"(?<![\d.,])\d+(?:,\d{3})*(?:\.\d+)?\s*(?:万圆|亿圆|圆|万元整|亿元整|万(?!里|年|事|般|一)|亿(?!分|万))(?!整(?!体)|[一-龥])(?:整)?")
_LEGAL_REP = re.compile(r"(?:法定代表人|法人代表|负责人)[:：]?\s*([一-龥]{2,4})")
# 主体名脱敏：排除代词/角色词/常见介词与动词跨词吞并（防止把「乙方授予甲方及其关联公司」整句吞成【公司-N】），
# 后缀仅保留具备专名识别度的组织后缀（去掉裸「中心/厂/公司」以免误吞「机房中心」「关联公司」）。
_COMPANY_FORBID_CHARS = r"与和及或由向从为于在到把将对给被让跟同替按据依就因如若当虽但且并而则即乃非未不无已曾正再又也还只仅共各双甲乙丙丁本该其贵你我他她它的是了着过"
# 角色引导语（「甲方为」「买受人是」「委托方：」）：只作前缀吞掉、不进捕获组。
# 旧版只在首字符上排除「甲乙丙丁」，导致「甲方为北京XX公司」从「方」起匹配，占位符吞掉「方为」
# （mapping 值 '方为北京XX公司'），还原时角色词丢失。必须带连接词（为/是/系/冒号）才算引导语，
# 避免把「某某人民法院」这类正常名称前缀误吃。
_COMPANY_ROLE_LEAD = r"(?:[一-龥]{1,4}(?:方|人)(?:为|是|系|：|:)\s*)?"
_COMPANY = re.compile(
    _COMPANY_ROLE_LEAD
    + rf"(?![{_COMPANY_FORBID_CHARS}])"
    rf"((?:(?!(?:甲方|乙方|丙方|丁方|双方|各方|买方|卖方|供方|需方|关联|子公司|分公司|母公司|本公司|贵公司|第三方|授予|提供|委托|转让|许可|未经|同意|包括|系统的|所购|产品|服务))[一-龥（）()]){{2,24}}?"
    r"(?:(?:集团)?(?:股份有限公司|有限责任公司|有限公司)|集团|研究院|设计院|事务所))"
)
# 硬脱敏档新增三类联系方式
_MOBILE = re.compile(r"\b1[3-9]\d{9}\b")                            # 手机号
_PHONE = re.compile(r"\b\d{3,4}-\d{7,8}\b")                          # 座机/传真（区号-号码）
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

PROFILES: frozenset[str] = frozenset({"base", "all_external"})


def _ref_id(mapping: dict[str, str]) -> str:
    """mapping 的短指纹：sha256(canonical json)[:12]。审计只记指纹，mapping 本体不落日志。"""
    if not mapping:
        return ""
    canonical = json.dumps(mapping, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _redact_kind(text: str, pattern: re.Pattern, tag: str, mapping: dict[str, str],
                 counter: list[int], kinds: list[str]) -> str:
    """把 pattern 命中的每个唯一值替换为 ``{tag-N}``，同值复用同占位符。"""
    value_to_ph: dict[str, str] = {v: k for k, v in mapping.items() if k.startswith(f"【{tag}-")}
    def _sub(m: re.Match) -> str:
        val = m.group(0) if m.lastindex is None else m.group(1)
        full = m.group(0)
        if val in value_to_ph:
            ph = value_to_ph[val]
        else:
            counter[0] += 1
            ph = f"【{tag}-{counter[0]}】"
            value_to_ph[val] = ph
            mapping[ph] = val
        if tag not in kinds:
            kinds.append(tag)
        return full.replace(val, ph, 1) if m.lastindex is not None else ph
    return pattern.sub(_sub, text)


# 已知实体的最短长度：过短的字符串（如单字人名、「甲方」）精确替换会误伤正文，交给正则/NER 兜底。
_KNOWN_MIN_LEN = {"公司": 4, "法人": 2, "信用代码": 15, "账号": 8}


def _redact_known(text: str, entities, mapping: dict[str, str], counter: list[int],
                  kinds: list[str]) -> str:
    """按调用方已抽取的主体信息做**精确字符串替换**（优先于通用正则）。

    ``entities``：``str``（按「公司」处理）或 ``(原值, 类别)`` 元组，类别取自
    公司/法人/信用代码/账号。比正则可靠——正则靠后缀与边界猜公司名会误吞/漏切，
    而 facts.parties 里的名字是抽取阶段已经确认过的原文值。长的先换，避免短名是长名子串时留残片。
    """
    pairs: list[tuple[str, str]] = []
    for e in entities or ():
        val, tag = (e, "公司") if isinstance(e, str) else (e[0], e[1])
        val = (val or "").strip()
        if tag in _KNOWN_MIN_LEN and len(val) >= _KNOWN_MIN_LEN[tag] and val in text:
            pairs.append((val, tag))
    if not pairs:
        return text
    value_to_ph: dict[str, str] = {v: k for k, v in mapping.items()}
    out = text
    for val, tag in sorted(set(pairs), key=lambda p: len(p[0]), reverse=True):
        if val not in out:
            continue
        ph = value_to_ph.get(val)
        if ph is None:
            counter[0] += 1
            ph = f"【{tag}-{counter[0]}】"
            value_to_ph[val] = ph
            mapping[ph] = val
        if tag not in kinds:
            kinds.append(tag)
        out = out.replace(val, ph)
    return _redact_truncated_companies(out, entities, mapping, counter, kinds)


_TRUNCATED_MIN_LEN = 6   # 「示例组织股份有」「示例制造东区有限」；更短的片段（「示例组织」）是常用简称，不当截断处理


def _redact_truncated_companies(text: str, entities, mapping: dict[str, str], counter: list[int],
                                kinds: list[str]) -> str:
    """扫描件签章页 OCR 常把公司名截断（「示例组织股份有」+ 下一列文字），精确替换漏掉后，
    外送文本里抬头是占位符、签章页是原名片段：既泄露名称，模型也会误判两处主体不一致。
    片段是**唯一一家**已知公司名的前缀时，换成这家公司的占位符；几家共有的前缀（「示例制造」）不动。"""
    names = sorted({(e if isinstance(e, str) else e[0] if e[1] == "公司" else "").strip()
                    for e in entities or ()} - {""}, key=len, reverse=True)
    if not names:
        return text
    value_to_ph: dict[str, str] = {v: k for k, v in mapping.items()}
    out = text
    for name in names:
        for n in range(len(name) - 1, _TRUNCATED_MIN_LEN - 1, -1):
            frag = name[:n]
            if frag not in out or sum(other.startswith(frag) for other in names) > 1:
                continue
            ph = value_to_ph.get(name)
            if ph is None:
                counter[0] += 1
                ph = f"【公司-{counter[0]}】"
                value_to_ph[name] = ph
                mapping[ph] = name
            if "公司" not in kinds:
                kinds.append("公司")
            out = out.replace(frag, ph)
    return out


@traced
def redact(text: str, profile: str = "base", *, known_entities=(), keep_kinds=()) -> RedactionResult:
    """脱敏主入口：替换敏感标识为占位符，返回脱敏文本+还原映射。

    ``profile``：``base``（默认，旧五类，行为完全不变）/ ``all_external``（硬脱敏档，
    五类+手机号+座机+邮箱+全角金额单位）。mapping 的 key 是占位符（如 ``【公司-1】``）、
    value 是原值——只留服务端用于事后还原 LLM 输出里的占位符，**绝不随外发请求送出**。

    ``known_entities``：调用方已抽取的主体名等（见 ``_redact_known``），先于正则做精确替换。
    ``keep_kinds``：本次不脱敏的类别（如要素抽取的输出就是金额数值，占位符会让数值抽取失真）；
    默认空=全脱。
    """
    if profile not in PROFILES:
        raise ValueError(f"未知脱敏档位 profile={profile!r}（可选：{sorted(PROFILES)}）")
    keep = frozenset(keep_kinds)
    mapping: dict[str, str] = {}
    kinds: list[str] = []
    counter = [0]
    out = _redact_known(text, known_entities, mapping, counter, kinds)

    def _apply(pattern: re.Pattern, tag: str) -> None:
        nonlocal out
        if tag not in keep:
            out = _redact_kind(out, pattern, tag, mapping, counter, kinds)

    # 顺序：先结构性强的（信用代码/账号/金额），再法定代表人，最后主体名（最宽，放最后避免误吞）
    _apply(_CREDIT_CODE, "信用代码")
    _apply(_BANK_ACCOUNT, "账号")
    _apply(_AMOUNT_CN, "金额")
    if profile == "all_external":
        _apply(_AMOUNT_NUM_FULL, "金额")
    _apply(_AMOUNT_NUM, "金额")
    if profile == "all_external":
        _apply(_MOBILE, "手机")
        _apply(_PHONE, "电话")
        _apply(_EMAIL, "邮箱")
    _apply(_LEGAL_REP, "法人")
    _apply(_COMPANY, "公司")
    # L1 NER 召回增强（§3.1，默认开、可经 settings.ner_enabled 关）：all_external 档追加本地 NER
    # 抽取正则漏掉的裸实体（无「法定代表人」前缀的人名、无「有限公司」后缀的机构名、地名）。
    # 红线2：纯本地推理零外发；模型不可用 → NullNerEngine 返回空，自动回退纯正则（可降级）。
    # 红线1：NER 仅作脱敏召回增强，不进判定层。过滤「正则已覆盖」的占位符避免重复。
    # NER 已按实体类型（PERSON/ORG/LOC 映射表）与置信度（>=0.80）过滤，见 _redact_ner_entities。
    if profile == "all_external":
        out = _redact_ner_entities(out, mapping, counter, kinds)
    return RedactionResult(text=out, mapping=mapping, redacted_kinds=kinds,
                           profile=profile, ref_id=_ref_id(mapping))


_NER_STOPWORDS: frozenset[str] = frozenset({
    "希望", "进行", "同意", "提供", "确认", "通知", "要求", "保证", "承诺", "需要", "应当", "可以",
    "甲方", "乙方", "丙方", "丁方", "双方", "各方", "买方", "卖方", "供方", "需方", "委托方", "受托方",
    "许可方", "被许可方", "出租方", "承租方", "发包方", "承包方", "采购方", "供货方", "服务方", "客户",
    "关联公司", "子公司", "分公司", "母公司", "本公司", "贵公司", "第三方", "本合同", "本协议", "合同", "协议",
    "中国", "中华人民共和国", "人民币", "增值税", "专用发票", "普通发票", "服务器", "计算机", "互联网",
    "知识产权", "商业秘密", "不可抗力", "工作日", "自然日", "法定代表人", "统一社会信用代码",
})


def _redact_ner_entities(text: str, mapping: dict[str, str], counter: list[int],
                         kinds: list[str]) -> str:
    """L1 NER 召回增强：补正则漏掉的裸人名/机构名/地名。可降级（模型缺失→原样返回）。"""
    from app.core.parsing.ner import ner_sensitive_entities

    try:
        from app.config import get_settings
        enabled = get_settings().ner_enabled
    except Exception:  # noqa: BLE001 - 配置读取失败不挡脱敏
        enabled = True
    if not enabled:
        return text
    label_tag = {"PERSON": "人名", "ORG": "机构", "LOC": "地名", "GPE": "地名", "FAC": "地名"}
    out = text
    for ent in ner_sensitive_entities(text, enabled=True):
        tag = label_tag.get(ent.label)
        ent_txt = (ent.text or "").strip()
        if tag is None or not ent_txt or ent_txt in mapping.values():
            continue
        if ent_txt in _NER_STOPWORDS or getattr(ent, "score", 1.0) < 0.80:
            continue
        if ent.label == "ORG" and len(ent_txt) < 3:
            continue
        if "【" in ent_txt or "】" in ent_txt:
            continue
        # 该实体可能部分已被正则占位（如公司名整体已脱敏），只对仍在文中的原值替换
        if ent_txt not in out:
            continue
        counter[0] += 1
        ph = f"【{tag}-NER{counter[0]}】"
        mapping[ph] = ent_txt
        if tag not in kinds:
            kinds.append(tag)
        out = out.replace(ent_txt, ph)
    return out


def restore(text: str, mapping: dict[str, str]) -> str:
    """把 LLM 输出里的占位符按 mapping 还原为原值（仅服务端，输出给用户前调用）。"""
    out = text
    # 长占位符先替换，避免【公司-1】被【公司-10】部分覆盖（虽然【】边界已基本隔离）
    for ph in sorted(mapping, key=len, reverse=True):
        out = out.replace(ph, mapping[ph])
    return out


@traced
def persist_mapping(db, ref_id: str, mapping: dict[str, str], kinds: list[str],
                    profile: str, user=None) -> None:
    """把本次脱敏 mapping 落审计（哈希链留痕），供事后核对/还原追溯。

    **mapping 绝不外发、只落审计库**；外部请求里只有占位符与（可选的）ref_id。
    ``ref_id`` 与传入 mapping 不一致属调用方 bug——以实算指纹为准（不静默写错链）。
    """
    actual = _ref_id(mapping)
    ref = ref_id or actual
    if actual and ref_id and actual != ref_id:
        ref = actual
    from app.audit.audit_log import write_audit

    try:
        write_audit(db, kind="redaction", action="redact_send", user_id=user, ai_or_human="ai",
                    verdict={"ref_id": ref, "kinds": kinds, "profile": profile,
                             "placeholder_count": len(mapping)},
                    basis={"mapping": mapping})
    except Exception:
        # 审计落库失败（如长 LLM 事务被 Neon idle-in-transaction 断连）时，必须把会话从事务
        # 失败态复位——否则调用方后续的 db.commit() 会 PendingRollbackError 变 500。
        try:
            db.rollback()
        except Exception:  # noqa: BLE001 - 连接已死时 rollback 也可能抛，已尽力
            pass
        raise
