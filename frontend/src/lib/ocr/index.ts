import { browserSpan } from "@/lib/tracing";

/* 浏览器端 OCR 统一入口：扫描件 PDF → 识别文本（PDF 不出浏览器）。
 *
 * 用法（IntakePage 导入流程）：
 *   const r = await ocrScannedPdfInBrowser(file, { tier, onProgress });
 *   if (r) → 用 r.text 作为合同正文（标 OCR·待核对）；null → 降级服务端 OCR/原提示。
 *
 * 红线2：PDF 与识别全程在浏览器，只有识别后的文本可能被上层上传（与粘贴文本同级）。
 * 红线1：返回的文本标 ocr:true，调用方须按「OCR·待核对」处理，不直接喂确定性执行器。
 */
import { getOcrEngine, ocrSupported } from "./loader";
import type { BrowserOcrTier } from "./loader";
import { isScannedPdf, loadPdf } from "./pdf";

export interface BrowserOcrResult {
  text: string;        // 全部页识别文本（分页连接）
  pages: number;       // 识别页数
  durationMs: number;  // 总用时
  ocr: true;           // 标记：这是 OCR 结果，待人工核对
}

export interface BrowserOcrOptions {
  tier: BrowserOcrTier;                   // 浏览器档（browser_small / browser_tiny），决定加载哪组模型
  maxPages?: number;                    // 识别页数上限（默认 15，与服务端一致）
  onProgress?: (msg: string) => void;   // 进度回调（「识别第 X/Y 页…」/「下载模型…」）
}

/**
 * 对扫描件 PDF 在浏览器本地 OCR，返回识别文本。
 * 非扫描件 / 浏览器不支持 / 识别无字 → null（调用方降级服务端）。
 */
export async function ocrScannedPdfInBrowser(
  file: File,
  opts: BrowserOcrOptions,
): Promise<BrowserOcrResult | null> {
  return browserSpan("browser.ocr", async span => {
    if (!ocrSupported()) return null;
    const maxPages = opts.maxPages ?? 15;

    const data = await file.arrayBuffer();
    // 仅扫描件走浏览器 OCR（带文字层的 PDF 服务端直接读文本，更快更准）。
    // 注意：pdfjs getDocument 会 detach 传入的 ArrayBuffer，故 isScannedPdf 与 loadPdf 各传一份拷贝。
    if (!(await isScannedPdf(data.slice(0)))) return null;

    const t0 = performance.now();
    const engine = await browserSpan("browser.ocr.models", () => getOcrEngine(opts.tier, opts.onProgress), span);
    const pdf = await loadPdf(data.slice(0));
    const n = Math.min(pdf.numPages, maxPages);

    const pageTexts: string[] = [];
    for (let p = 1; p <= n; p++) {
      opts.onProgress?.(`识别第 ${p}/${n} 页…`);
      const canvas = await browserSpan("browser.ocr.render", () => pdf.renderPage(p, 2.0), span, { "app.document.page.index": p });
      const lines = await browserSpan("browser.ocr.page", () => engine.ocrPage(canvas), span, { "app.document.page.index": p });
      const pageText = lines.map((l) => l.text).join("\n");
      if (pageText.trim()) pageTexts.push(pageText);
    }

    const text = pageTexts.join("\n\n");
    if (!text.trim()) return null;
    return { text, pages: pageTexts.length, durationMs: Math.round(performance.now() - t0), ocr: true as const };
  }, undefined, { "app.document.filename": file.name });
}
