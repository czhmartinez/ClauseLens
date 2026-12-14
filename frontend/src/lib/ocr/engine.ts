/* 浏览器端 PP-OCR 引擎（det + rec，纯 onnxruntime-web，无 opencv.js）。
 *
 * 与后端 rapidocr (PP-OCRv6_small) 用同一批 ONNX 模型与字典，识别精度对齐服务端。
 * 红线2 友好：图像/文字全程不出浏览器，仅识别后的文本可被上层选择外发。
 *
 * 管线：canvas → det 前处理(resize+归一化) → det 推理 → DB 后处理(文字框)
 *       → 按框透视裁剪 → rec 前处理(宽高比 padding，对齐服务端) → rec 推理 → CTC 解码 → 逐行文本。
 *
 * 内存说明：det 后处理与透视裁剪原为 opencv.js，但 opencv.js 体积大、初始化占内存数百 MB，
 * 与 onnxruntime/pdfjs 三个重 WASM 同开会把页面内存压爆（实测崩溃），故改纯 JS 实现。
 */

export interface OcrLine {
  text: string;
  conf: number;
  box: number[][]; // 4 点 [tl,tr,br,bl]
}

export interface OcrEngineOptions {
  detUrl: string;
  recUrl: string;
  dictUrl: string;
  onProgress?: (msg: string) => void;
}

// onnxruntime-web 全局（由 import 引入后挂在模块作用域）
import * as ort from "onnxruntime-web";
import { ocrAssetPath } from "./assetPaths";

// wasm 运行时文件放 public/ort-wasm（Vite dev/build 都能稳定解析，避免默认路径推断
// 在 dev server 把 .wasm 回退成 index.html → "expected magic word"）。
// 目录形式：onnxruntime 在该目录下找 .mjs 加载器 + .wasm。
ort.env.wasm.wasmPaths = ocrAssetPath("ort-wasm/");
// 只用纯 wasm 后端（CPU），禁用 jsep（WebGL/WebGPU）变体，避免额外 .jsep.mjs/.wasm 请求失败。
ort.env.wasm.proxy = false;

const DET_MEAN = [0.5, 0.5, 0.5], DET_STD = [0.5, 0.5, 0.5];
const REC_MEAN = [0.5, 0.5, 0.5], REC_STD = [0.5, 0.5, 0.5];
const REC_IMG_H = 48;
const REC_MAX_WH_RATIO = 25; // 对齐服务端 rec_image_shape 宽/高上限（48*25=1200 宽上限）

function clamp(v: number, a: number, b: number): number { return Math.min(Math.max(v, a), b); }
function dist(a: number[], b: number[]): number { return Math.hypot(a[0] - b[0], a[1] - b[1]); }
const sigmoid = (x: number) => 1 / (1 + Math.exp(-x));

// canvas → CHW float32
function canvasToTensor(canvas: HTMLCanvasElement, mean: number[], std: number[], tw: number, th: number): Float32Array {
  const { data } = canvas.getContext("2d")!.getImageData(0, 0, tw, th);
  const chw = new Float32Array(3 * th * tw);
  const plane = th * tw;
  for (let i = 0; i < plane; i++) {
    chw[i] = (data[i * 4] / 255 - mean[0]) / std[0];
    chw[plane + i] = (data[i * 4 + 1] / 255 - mean[1]) / std[1];
    chw[2 * plane + i] = (data[i * 4 + 2] / 255 - mean[2]) / std[2];
  }
  return chw;
}

function detTargetSize(w: number, h: number): [number, number] {
  let ratio = 1.0;
  const limit = 960, minWH = Math.min(w, h);
  if (minWH < limit) ratio = limit / minWH;
  const rw = Math.max(32, Math.round((w * ratio) / 32) * 32);
  const rh = Math.max(32, Math.round((h * ratio) / 32) * 32);
  return [rw, rh];
}

// ---------- 连通域标记（替代 cv.findContours）----------
function connectedComponents(binary: Uint8Array, W: number, H: number): number[][][] {
  const labels = new Int32Array(W * H).fill(-1);
  const parent: number[] = [];
  const find = (x: number): number => { while (parent[x] !== x) { parent[x] = parent[parent[x]]; x = parent[x]; } return x; };
  const union = (a: number, b: number) => { const ra = find(a), rb = find(b); if (ra !== rb) parent[rb] = ra; };

  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = y * W + x;
      if (!binary[i]) continue;
      const up = y > 0 && binary[i - W] ? labels[i - W] : -1;
      const left = x > 0 && binary[i - 1] ? labels[i - 1] : -1;
      if (up < 0 && left < 0) { labels[i] = parent.length; parent.push(parent.length); }
      else if (up >= 0 && left < 0) labels[i] = up;
      else if (up < 0 && left >= 0) labels[i] = left;
      else { labels[i] = Math.min(up, left); union(up, left); }
    }
  }
  const map = new Map<number, number[][]>();
  for (let i = 0; i < W * H; i++) {
    if (labels[i] < 0) continue;
    const root = find(labels[i]);
    if (!map.has(root)) map.set(root, []);
    map.get(root)!.push([i % W, Math.floor(i / W)]);
  }
  return [...map.values()];
}

// ---------- minAreaRect（旋转卡壳 + 凸包）----------
function convexHull(points: number[][]): number[][] {
  const pts = [...points].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const cross = (o: number[], a: number[], b: number[]) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const lower: number[][] = [];
  for (const p of pts) { while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) lower.pop(); lower.push(p); }
  const upper: number[][] = [];
  for (let i = pts.length - 1; i >= 0; i--) { const p = pts[i]; while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) upper.pop(); upper.push(p); }
  lower.pop(); upper.pop();
  return lower.concat(upper);
}

function minAreaRect(pixels: number[][]): number[][] {
  const hull = convexHull(pixels);
  if (hull.length < 3) {
    const xs = pixels.map(p => p[0]), ys = pixels.map(p => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
  }
  let best: number[][] = [], bestArea = Infinity;
  for (let i = 0; i < hull.length; i++) {
    const p1 = hull[i], p2 = hull[(i + 1) % hull.length];
    const angle = Math.atan2(p2[1] - p1[1], p2[0] - p1[0]);
    const cos = Math.cos(-angle), sin = Math.sin(-angle);
    const rot = hull.map(p => [p[0] * cos - p[1] * sin, p[0] * sin + p[1] * cos]);
    const xs = rot.map(p => p[0]), ys = rot.map(p => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const area = (x1 - x0) * (y1 - y0);
    if (area < bestArea) {
      bestArea = area;
      const cosB = Math.cos(angle), sinB = Math.sin(angle);
      best = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]].map(p => [p[0] * cosB - p[1] * sinB, p[0] * sinB + p[1] * cosB]);
    }
  }
  return best;
}

// ---------- DB 后处理 ----------
function dbPostProcess(pred: Float32Array, W: number, H: number, oriW: number, oriH: number): { box: number[][]; score: number }[] {
  const thresh = 0.3, boxThresh = 0.5, maxCand = 1000, unclipRatio = 1.6, minSize = 3;
  const binary = new Uint8Array(W * H);
  for (let i = 0; i < W * H; i++) binary[i] = pred[i] > thresh ? 1 : 0;

  const components = connectedComponents(binary, W, H);
  const boxes: { box: number[][]; score: number }[] = [];
  for (const pixels of components.slice(0, maxCand)) {
    if (pixels.length < minSize * minSize) continue;
    const rectPts = minAreaRect(pixels);
    const sside = Math.min(dist(rectPts[0], rectPts[1]), dist(rectPts[1], rectPts[2]));
    if (sside < minSize) continue;
    const score = boxScoreFast(pred, W, H, rectPts);
    if (score < boxThresh) continue;
    const pts = unclipSimple(rectPts, unclipRatio);
    const out = pts.map(p => [
      clamp(Math.round(p[0] / W * oriW), 0, oriW),
      clamp(Math.round(p[1] / H * oriH), 0, oriH),
    ]);
    const w = dist(out[0], out[1]), h = dist(out[0], out[3]);
    if (w > 3 && h > 3) boxes.push({ box: orderClockwise(out), score });
  }
  return boxes;
}

function boxScoreFast(pred: Float32Array, W: number, H: number, pts: number[][]): number {
  const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
  const xmin = clamp(Math.floor(Math.min(...xs)), 0, W - 1);
  const xmax = clamp(Math.ceil(Math.max(...xs)), 0, W - 1);
  const ymin = clamp(Math.floor(Math.min(...ys)), 0, H - 1);
  const ymax = clamp(Math.ceil(Math.max(...ys)), 0, H - 1);
  let sum = 0, cnt = 0;
  for (let y = ymin; y <= ymax; y++) for (let x = xmin; x <= xmax; x++) { sum += pred[y * W + x]; cnt++; }
  return cnt ? sum / cnt : 0;
}

function unclipSimple(pts: number[][], ratio: number): number[][] {
  const cx = pts.reduce((s, p) => s + p[0], 0) / pts.length;
  const cy = pts.reduce((s, p) => s + p[1], 0) / pts.length;
  const k = 1 + (ratio - 1) * 0.35;
  return pts.map(p => [cx + (p[0] - cx) * k, cy + (p[1] - cy) * k]);
}

function orderClockwise(pts: number[][]): number[][] {
  const byX = [...pts].sort((a, b) => a[0] - b[0]);
  const left = byX.slice(0, 2).sort((a, b) => a[1] - b[1]);
  const right = byX.slice(2).sort((a, b) => a[1] - b[1]);
  return [left[0], right[0], right[1], left[1]];
}

// ---------- 透视裁剪（双线性，近水平框够用）----------
function cropBox(srcCanvas: HTMLCanvasElement, box: number[][]): HTMLCanvasElement | null {
  const [tl, tr, br, bl] = box;
  const w = Math.max(Math.round(dist(tl, tr)), Math.round(dist(bl, br)));
  const h = Math.max(Math.round(dist(tl, bl)), Math.round(dist(tr, br)));
  if (w < 2 || h < 2) return null;
  const out = document.createElement("canvas");
  out.width = w; out.height = h;
  const octx = out.getContext("2d")!;
  const srcData = srcCanvas.getContext("2d")!.getImageData(0, 0, srcCanvas.width, srcCanvas.height).data;
  const outImg = octx.createImageData(w, h);
  const SW = srcCanvas.width, SH = srcCanvas.height;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const u = w > 1 ? x / (w - 1) : 0, v = h > 1 ? y / (h - 1) : 0;
      const sx = (1 - u) * (1 - v) * tl[0] + u * (1 - v) * tr[0] + u * v * br[0] + (1 - u) * v * bl[0];
      const sy = (1 - u) * (1 - v) * tl[1] + u * (1 - v) * tr[1] + u * v * br[1] + (1 - u) * v * bl[1];
      const ix = clamp(Math.round(sx), 0, SW - 1), iy = clamp(Math.round(sy), 0, SH - 1);
      const si = (iy * SW + ix) * 4, di = (y * w + x) * 4;
      outImg.data[di] = srcData[si]; outImg.data[di + 1] = srcData[si + 1];
      outImg.data[di + 2] = srcData[si + 2]; outImg.data[di + 3] = 255;
    }
  }
  octx.putImageData(outImg, 0, 0);
  return out;
}

// ---------- rec 前处理（对齐服务端 resize_norm_img：等比缩放到高 48、padding 到 max_wh_ratio 宽）----------
function recPreprocess(crop: HTMLCanvasElement): { canvas: HTMLCanvasElement; w: number } {
  const imgW = Math.ceil(REC_IMG_H * REC_MAX_WH_RATIO); // padding 目标宽
  const ratio = crop.width / crop.height;
  const resizedW = Math.ceil(REC_IMG_H * ratio) > imgW ? imgW : Math.ceil(REC_IMG_H * ratio);
  // 先等比缩放到 (resizedW, 48)，再贴到 (imgW, 48) 左侧 padding
  const padded = document.createElement("canvas");
  padded.width = imgW; padded.height = REC_IMG_H;
  const ctx = padded.getContext("2d")!;
  ctx.fillStyle = "#000"; ctx.fillRect(0, 0, imgW, REC_IMG_H); // 服务端 padding 用 0（归一化后 -1）
  ctx.drawImage(crop, 0, 0, resizedW, REC_IMG_H);
  return { canvas: padded, w: imgW };
}

// ---------- CTC 解码 ----------
function ctcDecode(probs: Float32Array, T: number, C: number, dict: string[]): { text: string; conf: number } {
  let prev = -1, text = "", confSum = 0, confCnt = 0;
  for (let t = 0; t < T; t++) {
    let maxIdx = 0, maxVal = -Infinity;
    const off = t * C;
    for (let c = 0; c < C; c++) { const v = probs[off + c]; if (v > maxVal) { maxVal = v; maxIdx = c; } }
    if (maxIdx !== 0 && maxIdx !== prev && maxIdx < dict.length) {
      text += dict[maxIdx]; confSum += sigmoid(maxVal); confCnt++;
    }
    prev = maxIdx;
  }
  return { text, conf: confCnt ? confSum / confCnt : 0 };
}

export class OcrEngine {
  private det: ort.InferenceSession;
  private rec: ort.InferenceSession;
  private dict: string[];

  constructor(det: ort.InferenceSession, rec: ort.InferenceSession, dict: string[]) {
    this.det = det; this.rec = rec; this.dict = dict;
  }

  static async load(opts: OcrEngineOptions): Promise<OcrEngine> {
    opts.onProgress?.("加载识别字典…");
    const dictResponse = await fetch(opts.dictUrl);
    if (!dictResponse.ok || dictResponse.headers.get("content-type")?.includes("text/html")) {
      throw new Error(`Browser OCR dictionary unavailable (HTTP ${dictResponse.status})`);
    }
    const dictText = await dictResponse.text();
    const dict = ["blank", ...dictText.split("\n").map(s => s.replace(/\r$/, "")).filter(s => s.length > 0), " "];
    opts.onProgress?.("加载检测模型…");
    const det = await ort.InferenceSession.create(opts.detUrl, { executionProviders: ["wasm"] });
    opts.onProgress?.("加载识别模型…");
    const rec = await ort.InferenceSession.create(opts.recUrl, { executionProviders: ["wasm"] });
    opts.onProgress?.("OCR 引擎就绪");
    return new OcrEngine(det, rec, dict);
  }

  async ocrPage(srcCanvas: HTMLCanvasElement): Promise<OcrLine[]> {
    const oriW = srcCanvas.width, oriH = srcCanvas.height;
    const [tw, th] = detTargetSize(oriW, oriH);
    const detCanvas = document.createElement("canvas");
    detCanvas.width = tw; detCanvas.height = th;
    detCanvas.getContext("2d")!.drawImage(srcCanvas, 0, 0, tw, th);
    const detData = canvasToTensor(detCanvas, DET_MEAN, DET_STD, tw, th);

    const detOut = await this.det.run({ x: new ort.Tensor("float32", detData, [1, 3, th, tw]) });
    const pred = detOut[this.det.outputNames[0]].data as Float32Array;

    const boxes = dbPostProcess(pred, tw, th, oriW, oriH);
    const results: OcrLine[] = [];
    for (const { box, score } of boxes) {
      const crop = cropBox(srcCanvas, box);
      if (!crop) continue;
      const { canvas: recCanvas, w } = recPreprocess(crop);
      const recData = canvasToTensor(recCanvas, REC_MEAN, REC_STD, w, REC_IMG_H);
      const recOut = await this.rec.run({ x: new ort.Tensor("float32", recData, [1, 3, REC_IMG_H, w]) });
      const recTensor = recOut[this.rec.outputNames[0]];
      const { text, conf } = ctcDecode(recTensor.data as Float32Array, recTensor.dims[1] as number, recTensor.dims[2] as number, this.dict);
      if (text.trim()) results.push({ text, conf: conf * score, box });
    }
    results.sort((a, b) => (a.box[0][1] - b.box[0][1]) || (a.box[0][0] - b.box[0][0]));
    return results;
  }
}
