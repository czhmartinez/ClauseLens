"""图片 OCR（RapidOCR/onnxruntime，跑 PP-OCR 系列 ONNX 模型，本地离线）。

把导入 docx 内嵌图片里的文字识别出来，作为「解析内容预览」的人工核对建议。
推理后端用 onnxruntime（不要 paddlepaddle），体积轻；模型按需下载缓存。

红线：
- 红线1：OCR 文本**绝不并入 full_text、绝不喂确定性执行器**（价税勾稽等只用结构化抽取字段）；
  仅落 `ExtractedFacts.ocr_texts` 作顾问信息，由人工核对。
- 红线2：**纯本地离线推理**，图片不出境——涉密合同亦可安全 OCR。

可选依赖：未装 `rapidocr` 时自动降级为空（不报错）。
"""
from __future__ import annotations

from app.core.ocr.docx_images import extract_docx_images_from_bytes
from app.core.ocr.engine import NullOcrEngine, OcrEngine, RapidOcrEngine, get_ocr_engine, ocr_docx_images
from app.core.ocr.pdf_scanned import (
    iter_ocr_pdf_pages, ocr_page_images, ocr_pdf_pages, pdf_page_count, render_doc_pages,
)

__all__ = [
    "extract_docx_images_from_bytes",
    "OcrEngine", "NullOcrEngine", "RapidOcrEngine",
    "get_ocr_engine", "ocr_docx_images", "ocr_pdf_pages", "iter_ocr_pdf_pages", "pdf_page_count",
    "ocr_page_images", "render_doc_pages",
]
