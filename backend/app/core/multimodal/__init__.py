"""多模态合同理解（P3.4）。VLM 版式/印章/表格结构理解，按敏感度路由（涉密走本地）。"""
from __future__ import annotations

from app.core.multimodal.layout import LayoutUnderstanding, is_enabled, understand_page_image

__all__ = ["LayoutUnderstanding", "is_enabled", "understand_page_image"]
