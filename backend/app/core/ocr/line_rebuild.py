"""OCR 行重建（借鉴 5.1）：把 OCR 散乱文字块按几何位置重建为有序文本行。

RapidOCR 返回的阅读顺序对多栏/表格版式不可靠；本模块按
「垂直重叠聚行 → 行内按 x 排序 → 大间隔补空格」重建，提升扫描件文字序与表格还原。
纯几何算法（红线1），不做任何语义判断；bbox 缺失时调用方回退原始顺序。
"""
from __future__ import annotations


def reconstruct_lines(ocr_result: list, y_overlap_threshold: float = 0.4,
                      x_overlap_threshold: float = 0.0) -> list[str]:
    """将 OCR 文字块重建为有序文本行。

    ``ocr_result``：``[[box, text, score], ...]``，box 为 4 点坐标 [[x,y],...]。
    返回每行一个字符串；输入空/无 bbox → 空列表。
    水平方向：任何重叠（同单元格多框/引擎切片）即拼接，相邻块空格分隔。
    """
    processed = []
    for b in ocr_result or []:
        try:
            box, text = b[0], b[1]
        except (TypeError, IndexError, KeyError):
            continue
        # box 可能是 numpy ndarray（新版 rapidocr）：`not box` 对多元素数组触发
        # "truth value ambiguous"，必须用 len() 判空（ndarray 与 list 都安全）。
        if not text or box is None or len(box) == 0:
            continue
        try:
            y_min = min(p[1] for p in box)
            y_max = max(p[1] for p in box)
            x_min = min(p[0] for p in box)
            x_max = max(p[0] for p in box)
        except (TypeError, IndexError):
            continue
        processed.append({
            "text": str(text), "y_min": y_min, "y_max": y_max,
            "x_min": x_min, "x_max": x_max,
            "center_y": (y_min + y_max) / 2.0, "height": max(y_max - y_min, 1e-6),
        })
    if not processed:
        return []

    processed.sort(key=lambda it: it["center_y"])

    # 垂直重叠 → 同一行
    rows: list[list[dict]] = []
    for item in processed:
        matched = False
        for row in rows:
            row_ymin = min(r["y_min"] for r in row)
            row_ymax = max(r["y_max"] for r in row)
            overlap = min(item["y_max"], row_ymax) - max(item["y_min"], row_ymin)
            if overlap > 0:
                min_h = min(item["height"], row_ymax - row_ymin)
                if min_h > 0 and (overlap / min_h) > y_overlap_threshold:
                    row.append(item)
                    matched = True
                    break
        if not matched:
            rows.append([item])

    # 行内按 x 排序；水平重叠（同单元格多框/引擎切片）→ 直接拼接；水平相邻（表格单元格）→ 空格分隔。
    result: list[str] = []
    for row in rows:
        row.sort(key=lambda x: x["x_min"])
        parts: list[str] = []
        cur = row[0]
        for nxt in row[1:]:
            overlap_x = min(cur["x_max"], nxt["x_max"]) - max(cur["x_min"], nxt["x_min"])
            if overlap_x > 0:
                cur = {**cur, "text": cur["text"] + nxt["text"],
                       "x_max": max(cur["x_max"], nxt["x_max"])}
            else:
                parts.append(cur["text"])
                cur = nxt
        parts.append(cur["text"])
        result.append(" ".join(p for p in parts if p))
    return [line for line in result if line.strip()]
