import { create } from "zustand";

import { api } from "@/lib/api";
import type { CopilotCitation } from "@/lib/types";
import { useReviewStore } from "@/store/reviewStore";

export interface CopilotMsg {
  role: "user" | "assistant";
  action?: string;
  selection?: string;
  content: string;
  citations?: CopilotCitation[];
  disclaimers?: string[];
  needsReview?: boolean;
}

const ACTION_LABEL: Record<string, string> = {
  rewrite: "改写", find_internal: "找内规", find_legal: "找常法", explain: "解释", ask: "提问",
};

// 上下文覆盖：起草态等非审查页可显式传入，缺省则取 reviewStore（向后兼容）。
export interface CopilotCtxOverride {
  contractId?: number | null;
  matchedCategory?: string | null;
  fullText?: string;
  sensitivity?: string;
}

interface CopilotState {
  open: boolean;
  busy: boolean;
  messages: CopilotMsg[];
  setOpen: (o: boolean) => void;
  toggle: () => void;
  clear: () => void;
  run: (action: string, selection?: string, userPrompt?: string, ctx?: CopilotCtxOverride) => Promise<void>;
}

export const useCopilotStore = create<CopilotState>((set) => ({
  open: false,
  busy: false,
  messages: [],
  setOpen: (open) => set({ open }),
  toggle: () => set((s) => ({ open: !s.open })),
  clear: () => set({ messages: [] }),
  run: async (action, selection, userPrompt, ctx) => {
    const rv = useReviewStore.getState();
    const contractId = ctx?.contractId !== undefined ? ctx.contractId : rv.contractId;
    const matchedCategory = ctx?.matchedCategory !== undefined ? ctx.matchedCategory : rv.result?.matched_category ?? null;
    const fullText = ctx?.fullText !== undefined ? ctx.fullText : rv.contractFullText;
    const sensitivity = ctx?.sensitivity ?? rv.sensitivity ?? "一般国内";
    const shown = userPrompt ?? selection ?? "";
    set((s) => ({
      open: true,
      busy: true,
      messages: [...s.messages, { role: "user", action, selection, content: `【${ACTION_LABEL[action] ?? action}】${shown}` }],
    }));
    try {
      const reply = await api.copilot({
        action,
        selection: selection ?? null,
        scope: action === "ask" && !selection ? "contract" : "selection",
        user_prompt: userPrompt ?? null,
        context: {
          contract_id: contractId,
          matched_category: matchedCategory,
          full_text: fullText,
        },
        sensitivity: sensitivity || "一般国内",
      });
      set((s) => ({
        busy: false,
        messages: [...s.messages, {
          role: "assistant", action: reply.action, content: reply.content,
          citations: reply.citations, disclaimers: reply.disclaimers, needsReview: reply.needs_human_review,
        }],
      }));
    } catch (e) {
      const msg = e instanceof Error ? e.message.slice(0, 180) : "未知错误";
      set((s) => ({ busy: false, messages: [...s.messages, { role: "assistant", content: `副驾调用失败：${msg}` }] }));
    }
  },
}));
