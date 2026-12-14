/* 本机 OCR 档位选择（纯前端，localStorage 持久化，不落后端）。
 *
 * 作用域 = 每用户本机：浏览器端模型本就下载到本机 IndexedDB，档位跟着本机走最贴合语义，
 * 也避免占用 admin-only 的全局设置通道（后端环境变量 OCR_ENABLED）。后端全局仅有 `ocr_enabled` 开关
 * （是否允许服务端 OCR），与本机档位正交。
 *
 * 默认 "server"：走后端 RapidOCR（PP-OCRv6 small 随后端包装），零浏览器下载、零体积膨胀。
 * 浏览器档（browser_small / browser_tiny）是用户主动选择的隐私/速度优化，首次需下载模型。
 */
import { create } from "zustand";

import type { OcrTier } from "@/lib/ocr/loader";

const STORAGE_KEY = "clauselens-ocr-tier";
const DEFAULT_TIER: OcrTier = "server";
const VALID: readonly OcrTier[] = ["server", "browser_small", "browser_tiny"];

function readInitial(): OcrTier {
  try {
    const v = window.localStorage.getItem(STORAGE_KEY);
    return VALID.includes(v as OcrTier) ? (v as OcrTier) : DEFAULT_TIER;
  } catch {
    return DEFAULT_TIER;
  }
}

interface OcrState {
  tier: OcrTier;
  setTier: (t: OcrTier) => void;
}

export const useOcrStore = create<OcrState>((set) => ({
  tier: readInitial(),
  setTier: (t) => {
    try {
      window.localStorage.setItem(STORAGE_KEY, t);
    } catch {
      /* localStorage 不可用（隐私模式）→ 仅内存态 */
    }
    set({ tier: t });
  },
}));
