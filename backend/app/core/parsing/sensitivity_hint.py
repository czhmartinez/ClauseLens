"""敏感度误标兜底提示（确定性，零 LLM，红线1 同源纪律）。

**问题**：整条数据出境合规链（分级路由 + 脱敏）的入口是「接入时人工选对敏感度」。
守护闸 `assert_compliant_for_sensitive` 只能拦「标了涉密却路由错」，拦不住「标错了」——
一份涉密合同若操作员没改下拉框（默认「一般国内」），就会按一般国内路由且连脱敏都不触发。

**本模块职责**：在接入侧做**确定性密级/敏感标识检测**，当文本含密级标识但用户选的敏感度
偏宽松时，**强提示**（写进 notes + 返回 ContractOut.sensitivity_warning），把「纯人工兜底」
升级为「人工 + 代码提醒」。

**边界（不越权）**：
- 只提示、**不替人改判**——sensitivity 仍以用户选择为准（业务拍板权在人）。
- 纯关键词/正则匹配，确定性、可解释、零外发；不误判升级，也不因检测不到就放行责任。
- 检测不到 ≠ 不涉密（脱敏标识可能不在正文），提示是「加强项」而非「担保项」。
"""
from __future__ import annotations

import re

# 国家秘密密级标识（《保守国家秘密法》）：绝密/机密/秘密 + 可选「★期限」。
_STATE_SECRET = re.compile(r"(绝密|机密|秘密)\s*(?:级|★)")
# 商业秘密 / 工作秘密常见密级或警示标识（企业口径，宽匹配覆盖「商密」「内部资料」等）。
_COMMERCIAL = re.compile(
    r"(商业秘密|商密|工作秘密|内部资料|保密资料|严格保密|机密文件|"
    r"保密协议约定|仅供内部|不得外传|限制分发)"
)


def detect_sensitivity_signals(text: str) -> dict[str, list[str]]:
    """检测文本中的密级/敏感标识，返回命中的确定性信号（去重）。

    返回 ``{"state_secret": [...], "commercial": [...]}``；均为命中的去重字面量。
    纯函数、无外部调用。
    """
    if not (text or "").strip():
        return {"state_secret": [], "commercial": []}
    state = sorted({m.group(1) for m in _STATE_SECRET.finditer(text)})
    comm = sorted({m.group(0) for m in _COMMERCIAL.finditer(text)})
    return {"state_secret": state, "commercial": comm}


def sensitivity_warning(sensitivity: str, text: str) -> str | None:
    """若文本密级信号强于用户所选敏感度，返回强提示文案；一致/无信号返回 None。

    提示分级：
    - 检出国家秘密标识但敏感度非「涉密」→ 强提示（最高优先）。
    - 检出商业秘密标识但敏感度为「一般国内」→ 提示升级为「含商业秘密」（触发脱敏外送档）。
    其余（已选涉密/含商业秘密）→ None（选择已覆盖信号，不打扰）。
    """
    sig = detect_sensitivity_signals(text)
    if sig["state_secret"] and sensitivity != "涉密":
        return (
            f"⚠️ 检测到国家秘密标识（{'、'.join(sig['state_secret'])}），但当前敏感度为「{sensitivity}」。"
            "若本合同确属涉密，请将敏感度改为「涉密」——涉密合同的 LLM 调用只走合规端点（红线2），"
            "选错档位会导致其按一般国内路由外发。如确认为误命中（如引用法规条文），可忽略本提示。"
        )
    if sig["commercial"] and sensitivity == "一般国内":
        return (
            f"⚠️ 检测到商业秘密/保密标识（{'、'.join(sig['commercial'][:3])}），但当前敏感度为「一般国内」。"
            "若本合同含商业秘密，建议改为「含商业秘密」——外发前将自动脱敏（信用代码/账号/金额/主体等）。"
            "如确认为误命中，可忽略本提示。"
        )
    return None
