import { create } from "zustand";

import { toast } from "@/components/ui/feedback";
import { api, ApiError } from "@/lib/api";
import { assembleRevisions, REDLINE_STYLE } from "@/lib/revision";
import type { DiffStatus } from "@/lib/redlineDiff";
import type { DraftReply, ReviewResult } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";

// 修改建议稿独立页状态（点6 解耦 + 暂存）。
// 暂存=内存级 zustand：切页不丢、刷新丢——合同内容不落浏览器存储（守「敏感不落存储」红线）。
// 逐条采纳/驳回决策另落库留痕（/feedback/decision，采纳=正向纠错），重新载入时水合。

// 决策留痕权限（对齐后端 /feedback/decision 端点：管理员/法务/财务）。
// 无权限角色：本地决策仍生效（驱动 AI 生成），仅不落库。
const CAN_PERSIST = new Set(["管理员", "法务", "财务"]);

interface DecisionTarget {
  targetType: "internal_rule" | "legal_risk";
  targetKey: string;
  targetName?: string;
  systemOutput?: string;
}

interface RevisionState {
  // 来源：某次审查结果的快照（result + 原文 + 敏感度 + 原文 HTML）
  result: ReviewResult | null;
  fullText: string;
  fullHtml: string;             // 原文 HTML（保留表格结构），DiffTab 右栏渲染；空串走 fullText 兼容
  sensitivity: string;
  // 生成态（暂存目标）
  redline: DraftReply | null;
  generating: boolean;
  genErr: string | null;
  // 逐条采纳/驳回决策（跨 tab 不丢；键与 buildDiffItems 的 id 一致：int-{rule_id} / leg-{i}）
  decisions: Record<string, DiffStatus>;

  loadSource: (result: ReviewResult, fullText: string, sensitivity: string, fullHtml?: string) => void;
  setDecision: (id: string, target: DecisionTarget, status: DiffStatus) => void;
  setAllDecisions: (entries: { id: string; target: DecisionTarget; status: DiffStatus }[]) => void;
  generate: () => Promise<void>;
  clearRedline: () => void;
  reset: () => void;
}

// 决策落库：pending=重置（后端删除留痕行）。fire-and-forget，失败只提示不打断本地决策。
function persistDecision(reviewId: number, e: { target: DecisionTarget; status: DiffStatus }) {
  if (!CAN_PERSIST.has(useAuthStore.getState().user?.role ?? "")) return;
  void api.saveDecision({
    review_id: reviewId,
    target_type: e.target.targetType,
    target_key: e.target.targetKey,
    target_name: e.target.targetName ?? null,
    decision: e.status === "pending" ? null : e.status === "accepted" ? "adopt" : "reject",
    system_output: e.target.systemOutput ?? null,
  }).catch(() => toast.danger("决策留痕失败（需法务/财务/管理员权限；本地决策仍生效）"));
}

export const useRevisionStore = create<RevisionState>((set, get) => ({
  result: null,
  fullText: "",
  fullHtml: "",
  sensitivity: "一般国内",
  redline: null,
  generating: false,
  genErr: null,
  decisions: {},

  // 载入来源：换了另一份审查（review_id 不同）→ 旧 redline/决策作废并水合该审查的落库决策；
  // 同一份则保留已生成的（暂存）。
  loadSource: (result, fullText, sensitivity, fullHtml = "") => {
    const cur = get().result;
    const same = cur != null && cur.review_id === result.review_id;
    set({
      result, fullText, fullHtml, sensitivity,
      ...(same ? {} : { redline: null, genErr: null, decisions: {} }),
    });
    if (!same) {
      // 水合后端落库的决策（异步；期间本地拍板以本地为准）
      void api.listDecisions(result.review_id).then(({ items }) => {
        if (get().result?.review_id !== result.review_id) return;  // 已切走，丢弃
        set((s) => {
          const d = { ...s.decisions };
          for (const it of items) {
            const id = it.target_type === "internal_rule"
              ? `int-${it.target_key}`
              : `leg-${it.target_key.slice("legal-".length)}`;
            d[id] = it.decision === "adopt" ? "accepted" : "rejected";
          }
          return { decisions: d };
        });
      }).catch(() => { /* 水合失败静默：本地决策仍可用 */ });
    }
  },

  setDecision: (id, target, status) => {
    const { result } = get();
    if (!result) return;
    set((s) => ({ decisions: { ...s.decisions, [id]: status } }));
    persistDecision(result.review_id, { target, status });
  },

  setAllDecisions: (entries) => {
    const { result } = get();
    if (!result) return;
    set((s) => {
      const d = { ...s.decisions };
      for (const e of entries) d[e.id] = e.status;
      return { decisions: d };
    });
    for (const e of entries) persistDecision(result.review_id, { target: e.target, status: e.status });
  },

  generate: async () => {
    const { result, fullText, sensitivity, decisions } = get();
    if (!result) return;
    if (!fullText.trim()) { set({ genErr: "合同全文未加载，请从审查结果页进入后再生成。" }); return; }
    set({ generating: true, genErr: null });
    try {
      const r = await api.draft({
        template: fullText,
        revisions: assembleRevisions(result, decisions),
        key_points: "",
        ctype: result.matched_category ?? "",
        stance: "pro_us",
        instructions: REDLINE_STYLE,
        sensitivity: sensitivity || "一般国内",
      });
      set({ redline: r });
    } catch (e) {
      set({ genErr: e instanceof ApiError ? `生成失败（${e.status}）：${e.message.slice(0, 160)}` : "生成失败，请检查后端 / 模型是否可用。" });
    } finally {
      set({ generating: false });
    }
  },

  clearRedline: () => set({ redline: null, genErr: null }),
  reset: () => set({ result: null, fullText: "", fullHtml: "", redline: null, genErr: null, decisions: {} }),
}));
