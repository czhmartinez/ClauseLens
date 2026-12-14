"""多模态合同理解（P3.4）：扫描件图像的版式/印章/表格结构理解（VLM）。

与 RapidOCR（P1.4，纯文字识别）的分工：
- RapidOCR：把图像里的**文字**读出来（本地、快、够用于"待核对"）。
- VLM（本模块，可选）：理解**版式结构**——印章位置、签章区、表格结构、手写批注、要素方位，
  供"扫描件是否盖章/要素是否在签章区/表格要素抽取"等结构化判断。

红线：
- 红线2：VLM 调用按敏感度路由——**涉密/海外敏感走本地 VLM 端点**（is_external=False），
  一般国内可走外部多模态 API；经 ``select_provider`` 守护，与文本 LLM 同一红线。
- 红线1：VLM 输出只作**顾问信息/结构化要素的辅助**（标注"多模态·待核对"），
  **绝不直接喂确定性执行器**（价税勾稽等仍只用结构化抽取字段）。
- 红线3：VLM 未配置/不可用时如实降级为 RapidOCR 文字识别，不编造版式理解。

默认 off（``multimodal_enabled=False``）：无 VLM 端点时零行为变化（沿用 RapidOCR）。
"""
from __future__ import annotations

from app.request_tracing import traced

import base64
import logging
from dataclasses import dataclass, field

from app.config import Settings, get_settings
from app.core.llm.router import Sensitivity, select_provider

log = logging.getLogger(__name__)


@dataclass
class LayoutUnderstanding:
    """一页扫描件的版式理解结果。"""
    page: int
    has_seal: bool = False               # 是否检测到印章
    has_signature: bool = False          # 是否有手写签名
    has_table: bool = False              # 是否含表格
    summary: str = ""                    # 版式结构自然语言描述（VLM 输出）
    notes: list[str] = field(default_factory=list)
    multimodal: bool = False             # True=VLM 理解 / False=未启用（降级）


_LAYOUT_PROMPT = (
    "这是一页合同扫描件。请判断并以 JSON 返回（不要编造）："
    '{"has_seal":是否有红色印章(true/false),"has_signature":是否有手写签名(true/false),'
    '"has_table":是否含表格(true/false),"summary":"用一句话描述本页版式结构（如：标题+表格+落款签章区）"}'
)


def is_enabled(settings: Settings | None = None) -> bool:
    settings = settings or get_settings()
    return bool(getattr(settings, "multimodal_enabled", False))


@traced
def understand_page_image(image_png: bytes, *, page: int = 1,
                          sensitivity: Sensitivity = Sensitivity.GENERAL,
                          settings: Settings | None = None) -> LayoutUnderstanding:
    """对单页扫描件图像做 VLM 版式理解。未启用/失败 → 如实降级（multimodal=False）。

    涉密/海外敏感由 ``select_provider`` 路由到本地端点（红线2）；VLM 需支持图像输入的端点。
    """
    settings = settings or get_settings()
    if not is_enabled(settings):
        return LayoutUnderstanding(page=page, multimodal=False,
                                   notes=["多模态理解未启用（multimodal_enabled=False），沿用文字 OCR。"])

    try:
        _, provider = select_provider(sensitivity, settings)  # 红线2：涉密→本地端点
    except Exception as exc:  # noqa: BLE001
        log.warning("多模态路由失败，降级文字 OCR：%s", exc)
        return LayoutUnderstanding(page=page, multimodal=False, notes=[f"路由失败，降级文字 OCR：{exc}"])

    try:
        import json

        from app.core.llm import provider_store

        b64 = base64.b64encode(image_png).decode("ascii")
        # OpenAI 兼容多模态消息（image_url data URI）。本地 VLM（如 qwen-vl/llava）同协议。
        messages = [{
            "role": "user",
            "content": [
                {"type": "text", "text": _LAYOUT_PROMPT},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ],
        }]
        client = provider_store.client_for(provider)
        raw = client.chat(messages, json_mode=False)
        data = json.loads(raw[raw.find("{"):raw.rfind("}") + 1]) if "{" in raw else {}
        return LayoutUnderstanding(
            page=page,
            has_seal=bool(data.get("has_seal")),
            has_signature=bool(data.get("has_signature")),
            has_table=bool(data.get("has_table")),
            summary=str(data.get("summary", "")),
            multimodal=True,
            notes=["多模态版式理解（VLM），结果待人工核对（红线1：不直接喂确定性执行器）。"],
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("多模态理解失败（页 %d），降级文字 OCR：%s", page, exc)
        return LayoutUnderstanding(page=page, multimodal=False,
                                   notes=[f"VLM 不可用/失败，降级文字 OCR：{type(exc).__name__}"])
