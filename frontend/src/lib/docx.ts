import { browserSpan } from "@/lib/tracing";

// docx → 富文本 HTML 的客户端转换（接入页「原文预览」用）。
//
// 经实证（mammoth 1.12）：文本框文字（VML / DrawingML / mc:AlternateContent 自带去重）、
// inline / 浮动(anchor) / VML 三类**栅格图片**均已正确提取并内联为 data URI——无需额外兜底。
// 唯一真实残留缺口：**矢量图（EMF/WMF/TIFF，常见于印章/签名）**——mammoth 会输出
// `data:image/x-emf` 的 <img> 并自带警告，浏览器解码不了 → 显示为破图（且本地 OCR 也读不了矢量图）。
// 故这里把「浏览器无法渲染的图」替换为清晰占位标注：块级图片要么显示（栅格）、要么诚实占位（矢量），
// 绝不静默丢失。纯客户端、零联网：原文不出境（红线2）。

// 浏览器无法内联渲染的图片 data URI 类型（mammoth 仍会照原 content-type 输出）。
const UNRENDERABLE_IMG = /<img\b[^>]*\bsrc="data:image\/(?:x-emf|emf|x-wmf|wmf|tiff?|x-tiff?)[^"]*"[^>]*>/gi;

/** 把 mammoth 输出里浏览器渲染不了的矢量图 <img> 换成占位标注（不静默丢图）。返回新 html + 替换数。 */
export function neutralizeUnrenderableImages(html: string): { html: string; count: number } {
  let count = 0;
  const out = html.replace(UNRENDERABLE_IMG, () => {
    count += 1;
    return '<span class="docx-img-fallback">🖼 矢量图（EMF/WMF，如印章/签名）· 浏览器无法预览，如需识别请在 Word 中转为图片后重新导入</span>';
  });
  return { html: out, count };
}

/**
 * docx 文件 → 富文本 HTML（保留表格/列表/加粗/文本框文字/栅格图片，匹配「从 Word 粘贴」效果）。
 * 动态 import mammoth → 仅导入 docx 时按需加载，不拖首屏。
 */
export async function importDocxHtml(file: File): Promise<string> {
  return browserSpan("browser.docx", async () => {
    const mammoth = (await import("mammoth")).default;
    const arrayBuffer = await file.arrayBuffer();
    const { value } = await mammoth.convertToHtml({ arrayBuffer });   // 默认内联图片转 data URI
    return neutralizeUnrenderableImages(value).html;
  }, undefined, { "app.document.filename": file.name });
}
