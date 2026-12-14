"""从 docx 字节流解包内嵌图片（纯 stdlib zipfile，无重依赖，始终可用）。

docx = zip 包，图片在 `word/media/`。从 bytes 直接解包（不落临时文件，避开 Windows 文件锁）。
"""
from __future__ import annotations

from app.request_tracing import traced

import io
import zipfile

_IMG_EXT = {"png", "jpg", "jpeg", "bmp", "tif", "tiff", "gif", "webp", "emf", "wmf"}
# emf/wmf 是矢量图（Office 公式/形状常见），OCR 引擎多不支持位图化，调用方按需过滤。
_RASTER_EXT = {"png", "jpg", "jpeg", "bmp", "tif", "tiff", "gif", "webp"}


@traced
def extract_docx_images_from_bytes(data: bytes, *, raster_only: bool = True) -> list[tuple[str, bytes]]:
    """返回 [(media 内文件名, 图片字节)]。非 docx / 损坏 / 无图片 → 空列表（不抛）。"""
    exts = _RASTER_EXT if raster_only else _IMG_EXT
    out: list[tuple[str, bytes]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                low = name.lower()
                if not low.startswith("word/media/"):
                    continue
                ext = low.rsplit(".", 1)[-1] if "." in low else ""
                if ext in exts:
                    out.append((name, z.read(name)))
    except (zipfile.BadZipFile, OSError, KeyError):
        return []
    return out
