/* PDF 渲染（pdfjs-dist）+ 扫描件检测。
 *
 * 扫描件判定：PDF 无文本层（首页提取文本为空/极少）→ 需走 OCR。
 * 渲染：页面 → canvas（供 OCR 引擎识别）。
 */
import * as pdfjsLib from "pdfjs-dist";

// worker 走打包资源（Vite ?url）
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

pdfjsLib.GlobalWorkerOptions.workerSrc = workerUrl;

export interface PdfDoc {
  numPages: number;
  renderPage: (pageNo: number, scale?: number) => Promise<HTMLCanvasElement>;
}

/** 加载 PDF（ArrayBuffer）为可渲染文档。 */
export async function loadPdf(data: ArrayBuffer): Promise<PdfDoc> {
  const pdf = await pdfjsLib.getDocument({ data }).promise;
  return {
    numPages: pdf.numPages,
    async renderPage(pageNo: number, scale = 2.0): Promise<HTMLCanvasElement> {
      const page = await pdf.getPage(pageNo);
      const viewport = page.getViewport({ scale });
      const canvas = document.createElement("canvas");
      canvas.width = viewport.width;
      canvas.height = viewport.height;
      await page.render({ canvas, canvasContext: canvas.getContext("2d")!, viewport }).promise;
      return canvas;
    },
  };
}

/** 是否扫描件：首页可提取文本 < 阈值（基本无文本层）→ true。 */
export async function isScannedPdf(data: ArrayBuffer): Promise<boolean> {
  try {
    const pdf = await pdfjsLib.getDocument({ data }).promise;
    // 取前 2 页文本，少于一阈值即视为扫描件
    let text = "";
    for (let p = 1; p <= Math.min(2, pdf.numPages); p++) {
      const page = await pdf.getPage(p);
      const content = await page.getTextContent();
      text += content.items.map((it) => ("str" in it ? it.str : "")).join("");
    }
    return text.replace(/\s/g, "").length < 30; // 几乎无文字 → 扫描件
  } catch {
    return false; // 解析失败不冒进，交给服务端兜底
  }
}
