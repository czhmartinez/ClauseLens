/* OCR 引擎多档注册表 + 懒加载 + IndexedDB 模型缓存管理器。
 *
 * 三档（红线2 全满足：浏览器档图像不出浏览器、服务端档本地推理不出境）：
 *   - server        服务端 RapidOCR（PP-OCRv6 small，随后端包装，零浏览器下载）
 *   - browser_small 浏览器端 PP-OCRv6 small（det 9.9MB + rec 21.2MB ≈ 31MB，精度对齐服务端）
 *   - browser_tiny  浏览器端 PP-OCRv6 tiny（det 1.8MB + rec 4.5MB ≈ 6.3MB，快/小、精度略低）
 *
 * 字典必须与 rec 模型类别数匹配：small rec 输出 18710 类 → ppocrv6_dict.txt(18708 行)；
 * tiny rec 输出 6906 类 → ppocrv6_tiny_dict.txt(6904 行)。配错字典 CTC 解码全错位 → 中文乱码。
 * （引擎 dict 构建时再 + "blank" 前缀 + " " 后缀，故 18708+2=18710、6904+2=6906。）
 *
 * **默认不下载任何模型**：仅在用户显式触发（上传扫描件后点「下载并识别」）时才 fetch；
 * 模型下载后存 IndexedDB，之后加载零网络。引擎仅在真正需要 OCR 时才初始化，不阻塞首屏。
 */
import { OcrEngine } from "./engine";
import { ocrAssetPath } from "./assetPaths";
import type { OcrEngineOptions } from "./engine";

const DB_NAME = "clauselens-ocr";
const STORE = "models";

/** OCR 档位。server 不走本模块（由 IntakePage 直接 parseFile 上服务端）。 */
export type OcrTier = "server" | "browser_small" | "browser_tiny";
export type BrowserOcrTier = Exclude<OcrTier, "server">;

export interface OcrTierMeta {
  label: string;     // 短名（选择器用）
  desc: string;      // 一句话说明（体积/精度/隐私）
  bytes: number;     // det+rec 总体积（用于"未下载 X MB"提示；字典 KB 级忽略）
}

/** 浏览器档模型资产注册表（URL + 体积 + 说明）。 */
export const OCR_BROWSER_TIERS: Record<BrowserOcrTier, { det: string; rec: string; dict: string } & OcrTierMeta> = {
  browser_small: {
    label: "浏览器 · 高精度",
    desc: "PP-OCRv6 small，约 31MB，精度对齐服务端；图像不出浏览器",
    det: ocrAssetPath("ocr-models/PP-OCRv6_det_small.onnx"),
    rec: ocrAssetPath("ocr-models/PP-OCRv6_rec_small.onnx"),
    dict: ocrAssetPath("ocr-models/ppocrv6_dict.txt"),
    bytes: 9929594 + 21234383,
  },
  browser_tiny: {
    label: "浏览器 · 轻量",
    desc: "PP-OCRv6 tiny，约 6.3MB，更快更小、精度略低；图像不出浏览器",
    det: ocrAssetPath("ocr-models/PP-OCRv6_det_tiny.onnx"),
    rec: ocrAssetPath("ocr-models/PP-OCRv6_rec_tiny.onnx"),
    dict: ocrAssetPath("ocr-models/ppocrv6_tiny_dict.txt"),
    bytes: 1829618 + 4489813,
  },
};

/** 三档完整元信息（含 server，供档位选择器渲染）。 */
export const OCR_TIER_META: Record<OcrTier, OcrTierMeta> = {
  server: {
    label: "服务端识别",
    desc: "PP-OCRv6 small，随服务端安装、零下载；文件上传服务端本地识别（不出境）",
    bytes: 0,
  },
  browser_small: OCR_BROWSER_TIERS.browser_small,
  browser_tiny: OCR_BROWSER_TIERS.browser_tiny,
};

export function fmtMb(bytes: number): string {
  return `${(bytes / 1e6).toFixed(1)}MB`;
}

// 引擎 promise 按档缓存（切档 → 新 key → 重新构建对应档引擎）。
const enginePromises = new Map<BrowserOcrTier, Promise<OcrEngine>>();

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idbGet(db: IDBDatabase, key: string): Promise<ArrayBuffer | null> {
  return new Promise((resolve) => {
    const tx = db.transaction(STORE, "readonly");
    const req = tx.objectStore(STORE).get(key);
    req.onsuccess = () => resolve(req.result ?? null);
    req.onerror = () => resolve(null);
  });
}

async function idbPut(db: IDBDatabase, key: string, value: ArrayBuffer): Promise<void> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, "readwrite");
    tx.objectStore(STORE).put(value, key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

/** 拉模型（带 IndexedDB 缓存），返回可直接喂 InferenceSession 的 ArrayBuffer。 */
async function fetchCached(url: string, onProgress?: (m: string) => void): Promise<ArrayBuffer> {
  const db = await openDb().catch(() => null);
  try {
    const cached = db ? await idbGet(db, url).catch(() => null) : null;
    if (cached && cached.byteLength > 0) return cached;
    onProgress?.(`下载模型 ${url.split("/").pop()}…`);
    const response = await fetch(url);
    if (!response.ok || response.headers.get("content-type")?.includes("text/html")) {
      throw new Error(`Browser OCR model asset unavailable (HTTP ${response.status})`);
    }
    const buffer = await response.arrayBuffer();
    if (!buffer.byteLength) throw new Error("Browser OCR received an empty model asset");
    if (db) await idbPut(db, url, buffer).catch(() => {});
    return buffer;
  } finally {
    db?.close();
  }
}

/**
 * 取（或惰性初始化）指定档的浏览器 OCR 引擎。同档多次调用共享同一实例；切档各自缓存。
 * 仅在用户显式触发时调用——首次需下载对应档模型（之后 IndexedDB 命中零网络）。
 */
export function getOcrEngine(tier: BrowserOcrTier, onProgress?: (m: string) => void): Promise<OcrEngine> {
  let p = enginePromises.get(tier);
  if (!p) {
    const assets = OCR_BROWSER_TIERS[tier];
    p = (async () => {
      // 模型经 IndexedDB 缓存喂 InferenceSession（避免每次下载）。字典小，直接 fetch。
      const [detBuf, recBuf] = await Promise.all([
        fetchCached(assets.det, onProgress),
        fetchCached(assets.rec, onProgress),
      ]);
      const opts: OcrEngineOptions = {
        detUrl: URL.createObjectURL(new Blob([detBuf])),
        recUrl: URL.createObjectURL(new Blob([recBuf])),
        dictUrl: assets.dict,
        onProgress,
      };
      return OcrEngine.load(opts);
    })();
    // 失败时清空该档 promise，允许下次重试
    p.catch(() => { enginePromises.delete(tier); });
    enginePromises.set(tier, p);
  }
  return p;
}

/** 指定浏览器档模型是否已缓存进 IndexedDB（det+rec 都在才算就绪）。 */
export async function isBrowserModelCached(tier: BrowserOcrTier): Promise<boolean> {
  if (!ocrSupported()) return false;
  if (enginePromises.has(tier)) return true; // 已加载/加载中 → 视为就绪
  const assets = OCR_BROWSER_TIERS[tier];
  try {
    const db = await openDb();
    const [det, rec] = await Promise.all([idbGet(db, assets.det), idbGet(db, assets.rec)]);
    return !!(det && det.byteLength > 0 && rec && rec.byteLength > 0);
  } catch {
    return false;
  }
}

/** 浏览器是否支持浏览器端 OCR（wasm + indexedDB + canvas）。 */
export function ocrSupported(): boolean {
  return typeof WebAssembly !== "undefined" && typeof indexedDB !== "undefined" && typeof document !== "undefined";
}
