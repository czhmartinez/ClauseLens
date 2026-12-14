"""合同类型自动建议（方案A，2026-07-29）：LLM 看合同内容从已建类型里推荐最匹配的。

动机：内规审查靠「合同类型 → 规则集」映射命中，类型靠人手动选、选错/不选则内规
整个静默跳过（用户误以为坏了）。本模块在解析时给出 Top1-2 建议 + 理由，**仅供用户
确认、不替人拍板**；LLM 失败/无把握 → 返回空建议，流程降级为「不选仅按通用判断」，
不影响主流程。

红线2：经 select_provider 路由，涉密/海外敏感走合规端点（DeepSeek），合同内容不外泄到其他端点。
红线1：本模块只做「类型建议」，不抽取、不判定；判定仍由确定性执行器/规则引擎做。
"""
from __future__ import annotations

from app.request_tracing import traced

import json
import logging
from dataclasses import dataclass

from app.core.llm.router import Sensitivity

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class CtypeSuggestion:
    ctype: str          # 推荐的合同类型（来自已建类型清单）
    reason: str = ""    # 一句话理由（供用户判断）


_PROMPT = """你是示例组织股份有限公司（及其下属子公司，简称"我方/本组织"）的合同分类助手。从下述【候选合同类型】中，为该合同选最匹配的 1 个；实在无法判断就返回空。
只返回 JSON：{{"ctype": "类型名 或 空字符串", "reason": "一句话理由"}}
严格规则：
1. ctype 必须原样取自候选清单、不得编造新类型；不确定就填空字符串。
2. 先判断【交易方向与我方角色】：
   - 若我方（本组织）是采购方/买方/委托方/接受服务方（如购买设备/组件/备件、购买软件SaaS、采购内训/培训/咨询服务），**严禁选任何「销售合同」**（即使文中作为背景提及组织主营产品也不得选主营业务销售合同）：
     · 内训/培训/管理咨询/顾问服务 → 优先选「咨询服务合同」或「技术/管理服务合同」；
     · 软件/SaaS/云服务/系统开发/技术支持 → 优先选「技术服务合同」或「技术开发合同」；
     · 备件/组件/零星物资采购 → 优先选「备件采购合同」或「其他采购及采购费用合同」；
     · 生产原材料及配套原料运输采购 → 选「原材料采购合同」。
   - 只有我方（本组织）作为卖方/供货方对外销售其主营产品时，才可选「主营业务销售合同」。

【候选合同类型】
{types}

【合同开头】
{head}"""


def _correct_direction_mismatch(ctype: str, head: str, candidates: list[str]) -> str:
    """确定性方向护栏：采购/内训/培训/咨询/软件服务合同绝不误归入销售合同。"""
    if "销售" not in ctype:
        return ctype
    title_region = head[:300]
    if any(k in title_region for k in ("内训", "培训", "训练营", "咨询", "顾问")):
        for target in ("咨询服务合同", "技术/管理服务合同"):
            if target in candidates:
                return target
    if any(k in title_region for k in ("采购", "购买", "购销")) and "销售合同" not in title_region:
        if any(k in title_region for k in ("备件", "组件", "配件", "零件")) and "备件采购合同" in candidates:
            return "备件采购合同"
        for target in ("其他采购及采购费用合同", "原材料采购合同"):
            if target in candidates:
                return target
    return ctype


@traced
def suggest_ctype(full_text: str, candidates: list[str], *,
                  sensitivity: Sensitivity = Sensitivity.GENERAL,
                  settings=None) -> CtypeSuggestion | None:
    """对合同全文建议最匹配的类型。无把握/失败 → None（降级，不阻塞流程）。"""
    if not full_text.strip() or not candidates:
        return None
    from app.config import get_settings
    settings = settings or get_settings()
    try:
        from app.core.llm import provider_store
        from app.core.llm.outbound import prepare_outbound
        from app.core.llm.router import select_provider

        _, provider = select_provider(sensitivity, settings)  # 红线2：涉密→合规端点
        head_raw = full_text[:1500]
        send_head, restore_out, _ = prepare_outbound(
            sensitivity, provider, body=head_raw, max_chars=1500, settings=settings)
        prompt = _PROMPT.format(types="\n".join(f"- {t}" for t in candidates),
                                head=send_head)
        client = provider_store.client_for(provider)
        raw = client.chat([{"role": "user", "content": prompt}], json_mode=True)
        raw = restore_out(raw)
        data = json.loads(raw[raw.find("{"):raw.rfind("}") + 1]) if "{" in raw else {}
        ctype = (data.get("ctype") or "").strip()
        if ctype and ctype in candidates:
            ctype = _correct_direction_mismatch(ctype, head_raw, candidates)
            return CtypeSuggestion(ctype=ctype, reason=(data.get("reason") or "").strip())
        return None
    except Exception as exc:  # noqa: BLE001 - 建议失败不阻塞，降级为无建议
        log.warning("合同类型建议失败（降级为无建议）：%s", exc)
        return None
