"""OCR 引擎抽象：RapidOCR(onnxruntime) 跑 PP-OCR 系列 ONNX 模型 + 未装/失败降级为空。

推理后端用 onnxruntime（不要 paddlepaddle），体积轻、纯离线；模型首次按需下载缓存，故进程内缓存复用。
兼容新版 `rapidocr`（PP-OCRv5）与旧版 `rapidocr_onnxruntime` 两种包/返回形态。
"""
from __future__ import annotations

from app.request_tracing import traced

import importlib.util
import io
import logging
import threading
from functools import lru_cache
from typing import Protocol

log = logging.getLogger(__name__)


class OcrEngine(Protocol):
    available: bool

    @traced
    def recognize(self, image: bytes) -> str:
        """识别单张图片字节里的文字；失败/无字 返回空串。

        有文字框坐标时按版面还原输出：每段正文、每个表格行（「单元格 | 单元格」）各占一行，
        段与段之间空一行（空行是段落边界，正文规范化不再跨空行猜着合并）。"""
        ...


class NullOcrEngine:
    """降级引擎：不 OCR、不报错（rapidocr 未装 / ocr_enabled=False）。"""

    available = False

    @traced
    def recognize(self, image: bytes) -> str:  # noqa: ARG002
        return ""


def _rapid_texts(out) -> list[str]:
    """从 RapidOCR 返回里取识别文本，兼容新（结果对象 .txts）/旧（(list, elapse)）两种形态。"""
    if out is None:
        return []
    txts = getattr(out, "txts", None)        # 新 rapidocr：RapidOCROutput.txts
    if txts is not None:
        return [str(t) for t in txts if t]
    res = out[0] if isinstance(out, tuple) else out   # 旧：(result, elapse)，result=[[box, text, score], ...]
    if not res:
        return []
    texts: list[str] = []
    for line in res:
        if isinstance(line, (list, tuple)) and len(line) >= 2 and line[1]:
            texts.append(str(line[1]))
    return texts


def _rapid_lines_ordered(out) -> list[str]:
    """取识别文本并做几何行重建（5.1）：新版有 boxes → 按版面重建；旧版/无框 → 原顺序。"""
    if out is None:
        return []
    boxes = getattr(out, "boxes", None)
    txts = getattr(out, "txts", None)
    if boxes is not None and txts is not None and len(boxes) == len(txts):
        from app.core.ocr.line_rebuild import reconstruct_lines

        scores = getattr(out, "scores", None)
        # scores 可能是 numpy 数组：ndarray 走 `or` 会触发"truth value ambiguous"，
        # 且 zip 进 items 后 line_rebuild 的 `not box` 对 ndarray box 同样崩。
        # 统一转 Python list，契约对齐 line_rebuild 声明的 [[x,y],...] 普通 list。
        if scores is None or len(scores) != len(txts):
            scores = [0.0] * len(txts)
        else:
            scores = [float(s) for s in scores]
        items = [[_to_point_list(box), txt, sc] for box, txt, sc in zip(boxes, txts, scores) if txt]
        return reconstruct_lines(items)
    return _rapid_texts(out)


def _to_point_list(box) -> list:
    """把 numpy ndarray / 嵌套 tuple 的 box 统一为普通 list[[x,y],...]（line_rebuild 的真值判断安全）。"""
    if hasattr(box, "tolist"):
        box = box.tolist()
    return [list(p) if not isinstance(p, list) else p for p in box]


def _looks_rotated(out) -> bool:
    """整页文字是竖着的（横向表格被转 90° 排在竖版页面上）：多数文字框高明显大于宽。"""
    boxes, txts = getattr(out, "boxes", None), getattr(out, "txts", None)
    if boxes is None or txts is None:
        return False
    tall = total = 0
    for box, txt in zip(boxes, txts):
        if len(str(txt).strip()) < 2:
            continue
        pts = _to_point_list(box)
        w = max(p[0] for p in pts) - min(p[0] for p in pts)
        h = max(p[1] for p in pts) - min(p[1] for p in pts)
        total += 1
        tall += h > 1.5 * w
    return total >= 6 and tall >= 0.5 * total


def _orientation_score(out) -> float:
    """方向对的时候文字识别得又多又准：按「置信度 × 字数」累计。"""
    txts = getattr(out, "txts", None) or ()
    scores = getattr(out, "scores", None)
    if scores is None or len(scores) != len(txts):
        return float(sum(len(str(t)) for t in txts))
    return float(sum(float(s) * len(str(t)) for t, s in zip(txts, scores)))


class RapidOcrEngine:
    """RapidOCR（onnxruntime 后端，PP-OCR 系列 ONNX 模型），逐图识别。"""

    available = True

    def __init__(self) -> None:
        import inspect

        try:
            from rapidocr import RapidOCR  # 新统一包（PP-OCRv5）
        except ImportError:
            from rapidocr_onnxruntime import RapidOCR  # 旧包兜底
        self._ocr = RapidOCR()
        params = inspect.signature(self._ocr.__call__).parameters
        # 单字框用来补回被吞掉的空格、把跨单元格的文字分开；旧包没有这个参数
        self._char_boxes = "return_single_char_box" in params
        self._cls_param = "use_cls" in params

    def _run(self, img, **kw):
        if self._char_boxes:
            kw.update(return_word_box=True, return_single_char_box=True)
        return self._ocr(img, **kw)

    @traced
    def recognize(self, image: bytes) -> str:
        import numpy as np
        from PIL import Image

        from app.core.ocr.layout import layout_page, red_mask, remove_red_ink

        orig = np.asarray(Image.open(io.BytesIO(image)).convert("RGB"))
        clean, _ = remove_red_ink(orig)          # 红章压着的字去掉章再认
        seal = red_mask(orig)
        out = self._run(clean)
        if self._cls_param and _looks_rotated(out):
            # 横向表格转 90° 印在竖版页面上：两个方向各认一遍（不做行内 180° 纠正，倒着的那一面认不出字），取认得好的
            best = None
            for k in (1, 3):
                cand = np.ascontiguousarray(np.rot90(clean, k))
                score = _orientation_score(self._run(cand, use_cls=False))
                if best is None or score > best[0]:
                    best = (score, k)
            k = best[1]
            orig = np.ascontiguousarray(np.rot90(orig, k))
            clean = np.ascontiguousarray(np.rot90(clean, k))
            seal = np.ascontiguousarray(np.rot90(seal, k)) if seal is not None else None
            out = self._run(clean)
        lines = layout_page(clean, out, line_img=orig, removed=seal)
        if lines:
            return "\n\n".join(lines)
        return "\n".join(t for t in _rapid_lines_ordered(out) if t.strip())


# 本 Pod 同时最多两份 OCR（内存闸）。单份峰值 ~2GB，两份 ~4GB，卡在 12Gi limit 里。
# 全站另有 HeavySlot=4：发版双 Pod 时不会 2+2 再叠审查把节点打满。第 5 个排队。
OCR_MAX_CONCURRENT_DOCS = 2
OCR_SLOT = threading.BoundedSemaphore(OCR_MAX_CONCURRENT_DOCS)


@lru_cache(maxsize=1)
def _build_engine() -> OcrEngine:
    """构建并缓存引擎（模型初始化+按需下载昂贵，只做一次）。失败 → 降级为空。"""
    try:
        return RapidOcrEngine()
    except Exception as exc:  # noqa: BLE001
        log.warning("RapidOCR 初始化失败，OCR 降级为空：%s", exc)
        return NullOcrEngine()


@traced
def get_ocr_engine(settings) -> OcrEngine:
    """按设置返回引擎：未开 / 未装 rapidocr → NullOcrEngine（不报错）。"""
    if not getattr(settings, "ocr_enabled", False):
        return NullOcrEngine()
    if importlib.util.find_spec("rapidocr") is None and importlib.util.find_spec("rapidocr_onnxruntime") is None:
        return NullOcrEngine()
    return _build_engine()


@traced
def ocr_docx_images(data: bytes, engine: OcrEngine, *, min_bytes: int = 3000, max_images: int = 20,
                    info: dict | None = None) -> list[str]:
    """解包 docx 图片并逐张 OCR，返回非空文本列表。

    跳过过小图片（图标/logo）；单张失败不影响其余；NullOcrEngine 直接返回空。
    先滤掉小图再按 ``max_images`` 封顶（图标不占名额）；超出的图片不识别，
    ``info`` 传入 dict 时写入 truncated / total_images（过滤后可识别的图片总数）/ ocr_images，调用方据此告警。
    """
    if not getattr(engine, "available", False):
        return []
    from app.core.ocr.docx_images import extract_docx_images_from_bytes

    eligible = [(n, b) for n, b in extract_docx_images_from_bytes(data) if len(b) >= min_bytes]
    if info is not None:
        info.update(truncated=len(eligible) > max_images, total_images=len(eligible),
                    ocr_images=min(len(eligible), max_images))
    texts: list[str] = []
    if not eligible:
        return []
    from app.core.contract_lock import HeavySlot

    with OCR_SLOT, HeavySlot():  # 本 Pod 最多 2 份；全站最多 4 份（发版双 Pod 不会叠到 8）
        for name, blob in eligible[:max_images]:
            try:
                t = engine.recognize(blob).strip()
            except Exception as exc:  # noqa: BLE001
                log.warning("OCR 单图失败 %s：%s", name, exc)
                continue
            if t:
                texts.append(t)
    return texts
