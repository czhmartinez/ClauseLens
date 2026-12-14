"""扫描件 PDF 本地 OCR（P1.4）：无文本层的 PDF 渲染成图 → RapidOCR 识别文字。

红线 1：docx 内嵌图片 OCR 文本**只作人工核对的顾问信息**（落 facts.ocr_texts），
**绝不并入 full_text、绝不喂确定性执行器**。
扫描件整页 OCR 则是正文的唯一来源：作 blocks 落库（source=pdf-ocr 可溯源），
要素由 AI 抽取（接入热路径 LLM、涉密走本地 红线2），判定结果强制标注"须人工核对原文"。
红线 2：纯本地离线推理（PyMuPDF 渲染 + RapidOCR/onnxruntime），扫描件不出境。

进度（2026-08-19）：``iter_ocr_pdf_pages`` 暴露逐页完成迭代器，供 ``/upload/stream`` 流式
上报真实进度（done/total = 已识别的页数 / 渲染出的总页数，**不编造百分比**）。
``ocr_pdf_pages`` 保持同步返回（旧调用/测试零行为变化），内部复用同一渲染 + 逐页识别逻辑。
"""
from __future__ import annotations

from app.request_tracing import traced

import logging
from pathlib import Path
from typing import Iterator

from app.core.contract_lock import HeavySlot
from app.core.ocr.engine import OCR_SLOT, OcrEngine

log = logging.getLogger(__name__)


def pdf_page_count(path: str | Path) -> int:
    """PDF 总页数（只读元数据，不渲染）。读不到返回 0。

    供调用方判断 ``ocr_pdf_pages`` 是否发生页数截断——截断必须如实告知用户，
    否则系统会基于残缺正文出审查结论而用户无从知晓（红线：诚实的数据界定）。
    """
    try:
        import fitz  # PyMuPDF

        with fitz.open(str(path)) as doc:
            return doc.page_count
    except Exception as exc:  # noqa: BLE001 - 读不到页数不阻断 OCR，只是无法告知截断
        log.warning("读取 PDF 页数失败：%s", exc)
        return 0


def _render_pdf_pages(path: str | Path, *, max_pages: int, dpi: int) -> tuple[list[tuple[int, bytes]], int]:
    """把 PDF 逐页渲染成 PNG（PyMuPDF 快，串行）。返回 ([(页号, png 字节)], 总页数)；失败的页跳过。"""
    try:
        import fitz  # PyMuPDF
    except ImportError:
        log.warning("扫描件 OCR 需要 PyMuPDF")
        return [], 0

    page_images: list[tuple[int, bytes]] = []
    total_doc_pages = 0
    try:
        with fitz.open(str(path)) as doc:
            total_doc_pages = len(doc)
            zoom = dpi / 72.0
            mat = fitz.Matrix(zoom, zoom)
            for i, page in enumerate(doc):
                if i >= max_pages:
                    break
                try:
                    pix = page.get_pixmap(matrix=mat)
                    page_images.append((i, pix.tobytes("png")))
                except Exception as exc:  # noqa: BLE001
                    log.warning("扫描件第 %d 页渲染失败：%s", i + 1, exc)
    except Exception as exc:  # noqa: BLE001
        log.warning("扫描件 PDF 打开/渲染失败：%s", exc)
        return [], 0
    return page_images, total_doc_pages


@traced
def render_doc_pages(doc, indices: list[int], *, dpi: int = 150) -> list[tuple[int, bytes]]:
    """从已打开的 fitz 文档渲染指定页（0 起）为 PNG，失败的页跳过。供 pdf_parser 混排扫描页复用。"""
    import fitz

    mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
    out: list[tuple[int, bytes]] = []
    for i in indices:
        try:
            out.append((i, doc[i].get_pixmap(matrix=mat).tobytes("png")))
        except Exception as exc:  # noqa: BLE001
            log.warning("第 %d 页渲染失败：%s", i + 1, exc)
    return out


@traced
def _ocr_one(item: tuple[int, bytes], engine: OcrEngine, *, mm_enabled: bool,
             sensitivity=None, settings=None) -> tuple[int, str]:
    """单页 OCR（含可选 P3.4 VLM 版式理解）。失败 → 空串（不阻断其余页）。"""
    i, img = item
    try:
        t = engine.recognize(img).strip()
        if mm_enabled:
            try:
                from app.core.multimodal import understand_page_image
                lu = understand_page_image(img, page=i + 1, sensitivity=sensitivity, settings=settings)
                if lu.multimodal:
                    marks = []
                    if lu.has_seal:
                        marks.append("印章")
                    if lu.has_signature:
                        marks.append("手写签名")
                    if lu.has_table:
                        marks.append("表格")
                    layout_note = f"[多模态·待核对] 第{i + 1}页版式：{'、'.join(marks) or '无显著标记'}。{lu.summary}"
                    t = (t + "\n" + layout_note).strip() if t else layout_note
            except Exception as exc:  # noqa: BLE001
                log.warning("第 %d 页 VLM 理解失败（仅文字 OCR）：%s", i + 1, exc)
    except Exception as exc:  # noqa: BLE001
        log.warning("扫描件第 %d 页 OCR 失败：%s", i + 1, exc)
        t = ""
    return i, t


def _mm_enabled(sensitivity, settings) -> bool:
    if sensitivity is None:
        return False
    try:
        from app.core.multimodal import is_enabled
        return is_enabled(settings)
    except Exception:  # noqa: BLE001
        return False


def _ocr_workers(settings=None) -> int:
    """OCR 并行线程数。优先级：环境变量 OCR_WORKERS > settings.ocr_workers（默认 4）。

    内存护栏（2026-07-29 实测）：RapidOCR 单页识别峰值 ~1GB（det 模型对大图分配大张量），
    并发每线程再独立分配一份——2 线程 ~1.8GB、4 线程 ~2GB，顶破 2GB 套餐即 OOM status 137。
    默认值因此跟着部署规格走（内网 aicr-test 8核16G → 4）；小内存部署置 OCR_WORKERS=1
    就地降级为串行，无需改配置（崩溃远比慢严重）。
    """
    import os

    default = 4
    try:
        from app.config import get_settings

        default = getattr(settings or get_settings(), "ocr_workers", 4)
    except Exception:  # noqa: BLE001 - 配置不可用时退回安全默认，不阻断 OCR
        pass
    return max(1, int(os.environ.get("OCR_WORKERS", str(default))))


@traced
def ocr_page_images(items: list[tuple[int, bytes]], engine: OcrEngine, *, workers: int | None = None,
                    mm_enabled: bool = False, sensitivity=None, settings=None) -> Iterator[tuple[int, str, int, int]]:
    """线程池并行识别已渲染的页面图，按完成顺序 yield (页号, 文本, 已完成数, 总数)。

    扫描件整本 OCR（``iter_ocr_pdf_pages``）与混排 PDF 的扫描页（pdf_parser）共用这一处，
    并发数、单页失败降级策略、内存闸保持一致。
    """
    from concurrent.futures import as_completed
    from app.request_tracing import TraceThreadPoolExecutor as ThreadPoolExecutor

    from app.core.llm import provider_store

    total = len(items)
    if total == 0:
        return
    done = 0
    # 本 Pod 最多两份（OCR_SLOT）；全站最多 4 份（HeavySlot，发版双 Pod 不会叠到 8）。
    # 一份内部页与页仍多线程并行。先拿本 Pod 闸，再拿全站闸——排队时不占别人的全局槽。
    with OCR_SLOT, HeavySlot(), ThreadPoolExecutor(max_workers=workers or _ocr_workers(settings)) as ex:
        # mm_enabled 时 _ocr_one 里会调 VLM —— 那是一次真的模型调用，作用域得跟进线程，
        # 否则走网关的档在这里取不到人，每页静默退回纯文字 OCR（异常被逐页吞掉，看不见）。
        ocr_one = provider_store.scoped(_ocr_one)
        futures = {ex.submit(ocr_one, item, engine, mm_enabled=mm_enabled,
                             sensitivity=sensitivity, settings=settings): item for item in items}
        for fut in as_completed(futures):
            try:
                i, t = fut.result()
            except Exception:  # noqa: BLE001 - 单页异常不拖垮整体
                continue
            done += 1
            yield i, t, done, total


@traced
def iter_ocr_pdf_pages(path: str | Path, engine: OcrEngine, *, max_pages: int = 60, dpi: int = 150,
                       sensitivity=None, settings=None) -> Iterator[dict]:
    """逐页 OCR 迭代器：每完成一页 yield 一条进度事件，最后 yield 结果。

    yield 事件：
      {"phase": "ocr", "done": int, "total": int, "total_pages": int}   # 每页完成（done 递增）
      {"phase": "ocr_done", "texts": [str, ...], "truncated": bool,
       "total_pages": int, "ocr_pages": int}                            # 全部完成，按页序（非空页）

    ``total`` = 本次实际识别的页数（受 max_pages 限制），``total_pages`` = 文档总页数，
    ``truncated`` = 文档页数超过 max_pages、后续页未识别。截断信息只走结构化字段，
    **绝不往 texts（合同正文）里塞提示文字**——正文会进 full_text、LLM、条款切分与查重指纹。
    供 ``/upload/stream`` 流式上报**真实**进度，不编百分比。
    engine 不可用（NullOcrEngine）/ 无 PyMuPDF / 无页 → 直接 yield 空结果。
    并行数取 ``_ocr_workers()``（OCR_WORKERS > settings.ocr_workers，默认 4；内存护栏见该函数）。
    """
    empty = {"phase": "ocr_done", "texts": [], "truncated": False, "total_pages": 0, "ocr_pages": 0}
    if not getattr(engine, "available", False):
        yield empty
        return
    page_images, total_doc_pages = _render_pdf_pages(path, max_pages=max_pages, dpi=dpi)
    total = len(page_images)
    if total == 0:
        yield empty
        return

    results: dict[int, str] = {}
    for i, t, done, _ in ocr_page_images(page_images, engine, mm_enabled=_mm_enabled(sensitivity, settings),
                                         sensitivity=sensitivity, settings=settings):
        results[i] = t
        yield {"phase": "ocr", "done": done, "total": total, "total_pages": total_doc_pages}
    yield {"phase": "ocr_done", "texts": [results[i] for i, _ in page_images if results.get(i)],
           "truncated": total_doc_pages > max_pages, "total_pages": total_doc_pages, "ocr_pages": total}


@traced
def ocr_pdf_pages(path: str | Path, engine: OcrEngine, *, max_pages: int = 60, dpi: int = 150,
                  sensitivity=None, settings=None, info: dict | None = None) -> list[str]:
    """对扫描件 PDF 逐页渲染成图并 OCR，返回非空文本列表（一页一段）。

    - engine 不可用（NullOcrEngine）→ 直接返回空。
    - 限制页数（扫描件 OCR 昂贵）；单页失败不影响其余。
    - **线程并行**：渲染逐页串行（PyMuPDF 快）、OCR 识别用 ThreadPoolExecutor 并行
      （onnxruntime 推理释放 GIL，共享引擎线程安全）。线程数 ``Settings.ocr_workers`` 可配。
    - P3.4：``multimodal_enabled`` 且传了 sensitivity 时，每页额外做 VLM 版式理解
      （印章/签名/表格结构），结果以"多模态·待核对"标注附加（不并入 OCR 文字、红线1）。
    - ``info`` 传入 dict 时写入 truncated / total_pages / ocr_pages（调用方据此告警，正文不含提示）。
    - 等价于消费 ``iter_ocr_pdf_pages`` 的同步版本。
    """
    texts: list[str] = []
    for ev in iter_ocr_pdf_pages(path, engine, max_pages=max_pages, dpi=dpi,
                                 sensitivity=sensitivity, settings=settings):
        if ev["phase"] == "ocr_done":
            texts = ev["texts"]
            if info is not None:
                info.update(truncated=ev["truncated"], total_pages=ev["total_pages"], ocr_pages=ev["ocr_pages"])
    log.info("扫描件 OCR 完成：%d 页 / %d 线程", len(texts), _ocr_workers(settings))
    return texts
