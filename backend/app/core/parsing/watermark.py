"""制式水印识别：文件里有没有管理员登记的参考水印图案，安装时不附参考图。

只认图案，不认文件名或正文：图案形状归一（裁到外框、缩到固定尺寸、二值化）后比重合度，
与颜色、深浅、透明度、缩放无关。纯本地计算，不外发、不调模型。

各格式的取法：
- docx：页眉里的 VML 水印形状（Word「图片水印」）、衬于文字下方的图片，以及页眉里的其他图片；
- PDF：页面上的图片对象（WPS/Word 导出时水印是一个大图片，常带 ``/Artifact /Watermark`` 标记）；
  没有对上的再把前几页渲染成图，在页面中部找浅色图案（扫描件、打印再扫描、图片被拍平的 PDF）；
- .doc：复合文档各数据流里内嵌的 PNG/JPEG 图片，以及「WordPictureWatermark」水印形状名；
- 图片（png/jpg）：按扫描件的办法在图上找。
识别不到不等于没有水印：扫描后水印被洗得很淡时找不出来，调用方按「未识别」处理，可人工勾选制式。
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from xml.etree import ElementTree as etree

import cv2
import fitz
import numpy as np
from PIL import Image

from app.core.parsing.doc_parser import _CfbReader
from app.request_tracing import traced

_SIG_W, _SIG_H = 160, 60
_RASTER_DPI = 72
_RASTER_PAGES = 3
_IMAGE_EXT = (".png", ".jpg", ".jpeg")
_NS = {
    "v": "urn:schemas-microsoft-com:vml",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
}
_R_ID = f"{{{_NS['r']}}}id"
_R_EMBED = f"{{{_NS['r']}}}embed"
_PNG_RE = re.compile(rb"\x89PNG\r\n\x1a\n")
_JPEG_RE = re.compile(rb"\xff\xd8\xff[\xc0-\xfe]")
_WATERMARK_NAMES = ("WordPictureWatermark", "PowerPlusWaterMarkObject")


@dataclass
class Reference:
    name: str
    shape: np.ndarray       # 0/255 图案，裁到外框
    sig: np.ndarray         # 0/1，_SIG_W × _SIG_H


def shape_of(img: Image.Image) -> np.ndarray | None:
    """图片 → 图案形状（0/255，裁到外框）。有透明度用透明度，否则用相对背景的深浅；纯色图返回 None。"""
    rgba = np.array(img.convert("RGBA"))
    alpha = rgba[..., 3].astype(np.float32)
    if alpha.max() - alpha.min() > 32:
        ink = alpha
    else:
        gray = cv2.cvtColor(rgba[..., :3], cv2.COLOR_RGB2GRAY).astype(np.float32)
        border = np.concatenate([gray[0], gray[-1], gray[:, 0], gray[:, -1]])
        ink = np.abs(gray - np.median(border))
    if ink.max() - ink.min() < 8:
        return None
    ink = cv2.normalize(ink, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    _, mask = cv2.threshold(ink, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _sig(shape: np.ndarray) -> np.ndarray:
    return (cv2.resize(shape, (_SIG_W, _SIG_H), interpolation=cv2.INTER_AREA) > 64).astype(np.uint8)


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """两个签名的重合度（允许 1 像素偏差），0~1。"""
    kernel = np.ones((3, 3), np.uint8)
    da, db = cv2.dilate(a, kernel), cv2.dilate(b, kernel)
    return float(((a & db).sum() + (b & da).sum()) / max(1, a.sum() + b.sum()))


def reference(name: str, data: bytes) -> Reference | None:
    shape = shape_of(Image.open(io.BytesIO(data)))
    return Reference(name, shape, _sig(shape)) if shape is not None else None


def _best(images: list[tuple[bytes, str]], refs: list[Reference]) -> tuple[float, str | None, str | None]:
    """候选图片里与参考图案最像的一张：(分数, 参考名, 出处)。图片解不开就跳过。"""
    best = (0.0, None, None)
    for data, where in images:
        try:
            shape = shape_of(Image.open(io.BytesIO(data)))
        except Exception:  # noqa: BLE001 - 损坏或不支持的内嵌图片（如 WMF）只是跳过这张，不影响其余
            continue
        if shape is None:
            continue
        sig = _sig(shape)
        for ref in refs:
            score = similarity(sig, ref.sig)
            if score > best[0]:
                best = (score, ref.name, where)
    return best


# ---------- docx ----------

def _docx_images(data: bytes) -> tuple[list[tuple[bytes, str]], bool]:
    """页眉/正文里的水印候选图片，以及有没有 Word 水印形状（不论是不是登记的图案）。"""
    images, has_mark = [], False
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        parts = sorted(n for n in names if re.fullmatch(r"word/(header\d*|document)\.xml", n))
        for part in parts:
            rels_name = str(PurePosixPath(part).parent / "_rels" / (PurePosixPath(part).name + ".rels"))
            rels = {}
            if rels_name in names:
                for rel in etree.fromstring(z.read(rels_name)):
                    rels[rel.get("Id")] = str(PurePosixPath("word") / rel.get("Target", ""))
            root = etree.fromstring(z.read(part))
            header = "header" in part
            picked = []
            for shape in root.iter(f"{{{_NS['v']}}}shape"):
                is_mark = any(k in (shape.get("id") or "") for k in _WATERMARK_NAMES)
                has_mark |= is_mark
                for img in shape.iter(f"{{{_NS['v']}}}imagedata"):
                    if is_mark or header:
                        picked.append((img.get(_R_ID), "Word 页眉水印" if is_mark else "Word 页眉图片"))
            for anchor in root.iter(f"{{{_NS['wp']}}}anchor"):
                if anchor.get("behindDoc") == "1":
                    picked += [(blip.get(_R_EMBED), "Word 衬于文字下方的图片")
                               for blip in anchor.iter(f"{{{_NS['a']}}}blip")]
            if header:   # 页眉里嵌入或浮动的图片（WPS 常把水印做成页眉图片）
                picked += [(blip.get(_R_EMBED), "Word 页眉图片") for blip in root.iter(f"{{{_NS['a']}}}blip")]
            for rid, where in picked:
                target = rels.get(rid)
                if target and target in names:
                    images.append((z.read(target), where))
    return images, has_mark


# ---------- PDF ----------

def _pdf_object_images(doc: fitz.Document) -> tuple[list[tuple[bytes, str]], bool]:
    images, has_mark = [], False
    for i in range(min(doc.page_count, _RASTER_PAGES)):
        page = doc[i]
        has_mark |= b"/Watermark" in page.read_contents()
        width = page.rect.width
        for img in page.get_images(full=True):
            xref, smask = img[0], img[1]
            rects = page.get_image_rects(xref)
            if not rects or max(r.width for r in rects) < 0.2 * width:
                continue   # 小图（印章、二维码、logo 角标）不是整页水印
            # 水印图案常在透明蒙版里（底图是纯色），两张都拿来比
            for x in filter(None, (smask, xref)):
                images.append((doc.extract_image(x)["image"], f"PDF 第 {i + 1} 页水印图片"))
    return images, has_mark


def _page_gray(pix: fitz.Pixmap) -> np.ndarray:
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w).copy()


def raster_score(gray: np.ndarray, ref: Reference) -> float:
    """在页面图里找参考图案：取浅色像素（排除黑色正文），多尺度模板匹配，只认中心在页面中部的位置。"""
    g = gray.astype(np.int16)
    bg = int(np.percentile(g, 90))
    light = ((g < bg - 6) & (g > 150)).astype(np.uint8) * 255
    light = cv2.morphologyEx(light, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    height, width = gray.shape
    best = 0.0
    for frac in np.linspace(0.35, 0.95, 13):
        tw = int(width * frac)
        th = int(tw * ref.shape.shape[0] / ref.shape.shape[1])
        if th >= height or th < 10:
            continue
        res = cv2.matchTemplate(light, cv2.resize(ref.shape, (tw, th), interpolation=cv2.INTER_AREA),
                                cv2.TM_CCOEFF_NORMED)
        ys, xs = np.mgrid[0:res.shape[0], 0:res.shape[1]]
        center = (np.abs((xs + tw / 2) / width - 0.5) <= 0.18) & (np.abs((ys + th / 2) / height - 0.5) <= 0.28)
        if center.any():
            best = max(best, float(res[center].max()))
    return best


def _raster(pages: list[np.ndarray], refs: list[Reference], threshold: float) -> tuple[float, str | None, str | None]:
    """逐页找图案；多页文件要至少两页对上（水印每页都有，单页偶然像不算）。"""
    best_ref, best_scores = None, []
    for ref in refs:
        scores = [raster_score(p, ref) for p in pages]
        if not best_scores or max(scores) > max(best_scores):
            best_ref, best_scores = ref, scores
    if best_ref is None or not best_scores:
        return 0.0, None, None
    need = 1 if len(pages) == 1 else 2
    hits = sorted(best_scores, reverse=True)
    score = hits[need - 1] if len(hits) >= need else 0.0
    return score, best_ref.name, f"版面识别（前 {len(pages)} 页中 {sum(s >= threshold for s in best_scores)} 页）"


# ---------- .doc ----------

def _doc_images(data: bytes) -> tuple[list[tuple[bytes, str]], bool]:
    cfb = _CfbReader(data)
    images, has_mark = [], False
    for name in cfb.entries:
        stream = cfb.read_stream(name) if name != "Root Entry" else None
        if not stream:
            continue
        has_mark |= any(k.encode("utf-16-le") in stream or k.encode() in stream for k in _WATERMARK_NAMES)
        images += [(stream[m.start():], f".doc 内嵌图片（{name} 流）") for m in _PNG_RE.finditer(stream)]
        images += [(stream[m.start():], f".doc 内嵌图片（{name} 流）") for m in _JPEG_RE.finditer(stream)]
    return images, has_mark


def extract_reference_image(filename: str, data: bytes) -> bytes | None:
    """登记水印用：图片原样取；Word/PDF/.doc 样例取文件里的水印图（水印形状优先，其次最大的候选图）。

    返回 PNG 字节，缩到 1600 像素以内；找不到图案返回 None。"""
    ext = PurePosixPath(filename.lower()).suffix
    if ext in _IMAGE_EXT:
        candidates = [data]
    elif ext == ".docx":
        images, _ = _docx_images(data)
        candidates = [d for d, where in sorted(images, key=lambda x: "水印" not in x[1])]
    elif ext == ".pdf":
        images, _ = _pdf_object_images(fitz.open(stream=data, filetype="pdf"))
        candidates = [d for d, _ in images]
    elif ext == ".doc":
        images, _ = _doc_images(data)
        candidates = [d for d, _ in images]
    else:
        return None
    for raw in candidates:
        try:
            img = Image.open(io.BytesIO(raw))
            img.load()
        except Exception:  # noqa: BLE001 - 解不开的候选图跳过，看下一张
            continue
        if shape_of(img) is None:
            continue
        img = img.convert("RGBA")
        img.thumbnail((1600, 1600))
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue()
    return None


def preview_png(data: bytes, width: int = 240) -> bytes:
    """登记图案的预览：图案形状画在白底上（浅色水印原图在白底上几乎看不见）。"""
    shape = shape_of(Image.open(io.BytesIO(data)))
    canvas = np.full(shape.shape, 255, np.uint8)
    canvas[shape > 0] = 90
    img = Image.fromarray(canvas)
    img.thumbnail((width, width))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------- 入口 ----------

@traced
def detect(filename: str, data: bytes, refs: list[Reference], *,
           object_min: float, raster_min: float) -> dict:
    """返回 {checked, found, reference, score, method, has_watermark_object, note}。

    ``found``：对上了登记的参考图案；``has_watermark_object``：文件里有水印对象（不论图案是不是登记的）。"""
    ext = PurePosixPath(filename.lower()).suffix
    out = {"checked": True, "found": False, "reference": None, "score": 0.0, "method": None,
           "has_watermark_object": False, "note": None}
    if not refs:
        return {**out, "checked": False, "note": "未登记制式水印图案"}
    if ext not in (".docx", ".pdf", ".doc", *_IMAGE_EXT):
        return {**out, "checked": False, "note": f"{ext or '该'}格式不含水印"}
    if ext == ".docx":
        images, has_mark = _docx_images(data)
    elif ext == ".doc":
        images, has_mark = _doc_images(data)
    elif ext == ".pdf":
        doc = fitz.open(stream=data, filetype="pdf")
        images, has_mark = _pdf_object_images(doc)
    else:
        images, has_mark = [], False
    out["has_watermark_object"] = has_mark
    score, ref_name, where = _best(images, refs)
    if score >= object_min:
        return {**out, "found": True, "reference": ref_name, "score": round(score, 3), "method": where}
    if ext == ".pdf":
        pages = [_page_gray(doc[i].get_pixmap(dpi=_RASTER_DPI, colorspace=fitz.csGRAY))
                 for i in range(min(doc.page_count, _RASTER_PAGES))]
    elif ext in _IMAGE_EXT:
        img = Image.open(io.BytesIO(data)).convert("L")
        img.thumbnail((int(8.27 * _RASTER_DPI * 1.5), int(11.69 * _RASTER_DPI * 1.5)))
        pages = [np.array(img)]
    else:
        pages = []
    if pages:
        rscore, rname, rwhere = _raster(pages, refs, raster_min)
        if rscore >= raster_min:
            return {**out, "found": True, "reference": rname, "score": round(rscore, 3), "method": rwhere}
    if has_mark:
        out["note"] = "文件有水印，但图案不是登记的制式水印"
    return out
