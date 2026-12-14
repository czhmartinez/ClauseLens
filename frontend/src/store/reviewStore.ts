import { create } from "zustand";

import type { ReviewResult } from "@/lib/types";

interface ReviewMeta {
  sensitivity: string;
  contractId: number | null;
}

interface ReviewState {
  depth: "初筛" | "专家";
  sensitivity: string;
  contractId: number | null;
  result: ReviewResult | null;
  contractFullText: string;
  contractFullHtml: string;   // 原文 HTML（保留表格结构）；空串 → 审查页右栏走 fullText 兼容路径
  setResult: (r: ReviewResult, fullText: string, fullHtml: string, meta: ReviewMeta) => void;
  clear: () => void;
}

export const useReviewStore = create<ReviewState>((set) => ({
  // 档位固定为「专家」。原「业务初筛/法务专家」侧栏切换已废弃：实证表明整个双层审查里
  // 仅常法 LLM 的 depth_hint 一句措辞随档位变化，内规（287条）与确定性执行器（红线1）均不读
  // depth——切换对判定结果无实质影响，属空转 UI。后端 depth 参数保留（默认"专家"），DB 列不动，
  // 将来若要复活业务粗扫场景只改常法 prompt，无需动 schema。
  depth: "专家",
  sensitivity: "一般国内",
  contractId: null,
  result: null,
  contractFullText: "",
  contractFullHtml: "",
  setResult: (result, contractFullText, contractFullHtml, meta) =>
    set({ result, contractFullText, contractFullHtml, sensitivity: meta.sensitivity, contractId: meta.contractId }),
  clear: () => set({ result: null, contractFullText: "", contractFullHtml: "", contractId: null }),
}));
