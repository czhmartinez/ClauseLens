import { create } from "zustand";

import { api, ApiError } from "@/lib/api";
import type { DraftCheckpoint, DraftRedline, DraftReply, DraftStance } from "@/lib/types";

// 副驾「应用到起草」改写态（FR-4.10-12）：预览确认后才替换，不静默改原文。
export interface RewriteState {
  selection: string;
  start: number;
  end: number;
  busy: boolean;
  revised: string | null;
  rationale: string | null;
  error: string | null;
}

// 底稿来源（产品决策拍板 2026-09-16）：默认制式模板库；大段粘贴框下沉为可选项。
export type DraftSourceMode = "library" | "upload" | "paste";

interface DraftState {
  // 输入
  template: string;        // 合同模板/原文（三种来源之一载入后的最终文本）
  revisions: string;       // 修订意见（含内规/常法审核意见、法务意见）
  keyPoints: string;       // 关键核心要点
  ctype: string;           // 可选：注入内规合规/立场
  scenario: string;        // 可选：业态场景（playbook 立场按场景取用）
  stance: DraftStance;
  sensitivity: string;
  relation: "采购" | "销售";
  instructions: string;

  // 底稿来源（④卡）
  sourceMode: DraftSourceMode;
  sourceLabel: string;     // 已载入来源说明（模板名/文件名）；空=未载入
  templateId: number | null;
  sourceBusy: boolean;
  sourceErr: string | null;

  // 红线与注意点（②卡，选定合同类型后自动带出）
  redlines: DraftRedline[];
  checkpoints: DraftCheckpoint[];
  positionsFilled: number;
  redlinesBusy: boolean;
  redlinesErr: string | null;
  selectedRedlines: string[];   // 勾选的红线 rule_id（默认全选）

  busy: boolean;
  err: string | null;
  result: DraftReply | null;

  // 起草态副驾改写/应用
  editedDraft: string;
  rewrite: RewriteState | null;
  lastApplied: { start: number; end: number } | null;

  setTemplate: (v: string) => void;
  setRevisions: (v: string) => void;
  setKeyPoints: (v: string) => void;
  setCtype: (v: string) => void;
  setScenario: (v: string) => void;
  setStance: (v: DraftStance) => void;
  setSensitivity: (v: string) => void;
  setRelation: (v: "采购" | "销售") => void;
  setInstructions: (v: string) => void;

  setSourceMode: (m: DraftSourceMode) => void;
  applyLibraryTemplate: (id: number) => Promise<void>;
  applyUploadFile: (file: File) => Promise<void>;
  clearSource: () => void;

  loadRedlines: () => Promise<void>;
  toggleRedline: (ruleId: string) => void;
  setAllRedlines: (on: boolean) => void;

  run: () => Promise<void>;
  reset: () => void;

  requestRewrite: (selection: string, start: number, end: number, userPrompt?: string) => Promise<void>;
  applyRewrite: () => void;
  cancelRewrite: () => void;
  clearLastApplied: () => void;
}

export const useDraftStore = create<DraftState>((set, get) => ({
  template: "",
  revisions: "",
  keyPoints: "",
  ctype: "",
  scenario: "",
  stance: "pro_us",
  sensitivity: "一般国内",
  relation: "采购",
  instructions: "",

  sourceMode: "library",
  sourceLabel: "",
  templateId: null,
  sourceBusy: false,
  sourceErr: null,

  redlines: [],
  checkpoints: [],
  positionsFilled: 0,
  redlinesBusy: false,
  redlinesErr: null,
  selectedRedlines: [],

  busy: false,
  err: null,
  result: null,

  editedDraft: "",
  rewrite: null,
  lastApplied: null,

  setTemplate: (template) => set({ template }),
  setRevisions: (revisions) => set({ revisions }),
  setKeyPoints: (keyPoints) => set({ keyPoints }),
  // 合同类型/方向/场景变化 → 重新聚合红线与注意点（选定后默认全选红线）
  setCtype: (ctype) => { set({ ctype }); void get().loadRedlines(); },
  setScenario: (scenario) => { set({ scenario }); void get().loadRedlines(); },
  setStance: (stance) => set({ stance }),
  setSensitivity: (sensitivity) => set({ sensitivity }),
  setRelation: (relation) => { set({ relation }); void get().loadRedlines(); },
  setInstructions: (instructions) => set({ instructions }),

  setSourceMode: (sourceMode) => set({ sourceMode, sourceErr: null }),

  // 制式模板库（默认来源）：拉全文载入 template；模板内容即底稿。
  applyLibraryTemplate: async (id) => {
    set({ sourceBusy: true, sourceErr: null });
    try {
      const t = await api.getTemplate(id);
      set({
        template: t.full_text ?? "", templateId: id, sourceBusy: false,
        sourceLabel: `《${t.name}》${t.version ? ` v${t.version}` : ""} · ${t.full_text?.length ?? 0} 字`,
      });
    } catch (e) {
      set({ sourceBusy: false, sourceErr: e instanceof ApiError ? `模板载入失败（${e.status}）` : "模板载入失败，请检查后端。" });
    }
  },

  // 上传文件：走 /contracts/parse 取文本（不落库），载入 template。
  applyUploadFile: async (file) => {
    set({ sourceBusy: true, sourceErr: null });
    try {
      const r = await api.parseFile(file);
      set({ template: r.text, templateId: null, sourceBusy: false,
            sourceLabel: `${r.filename} · ${r.text.length} 字` });
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : "";
      let detail = "";
      try { detail = JSON.parse(msg)?.detail ?? ""; } catch { /* 非 JSON */ }
      set({ sourceBusy: false, sourceErr: `文件解析失败${detail ? `：${String(detail).slice(0, 120)}` : "（请检查格式：doc/docx/pdf/txt/md）"}` });
    }
  },

  clearSource: () => set({ template: "", templateId: null, sourceLabel: "", sourceErr: null }),

  loadRedlines: async () => {
    const { ctype, relation, scenario } = get();
    if (!ctype) {
      set({ redlines: [], checkpoints: [], positionsFilled: 0, selectedRedlines: [], redlinesErr: null });
      return;
    }
    set({ redlinesBusy: true, redlinesErr: null });
    try {
      const r = await api.getDraftRedlines({
        ctype, relation: ctype === "关联交易合同" ? relation : null, scenario: scenario || null,
      });
      // 类型切换后旧选择全部失效：按新清单默认全选（高危=必须保住，默认守住，用户显式取消才放松）
      set({
        redlines: r.redlines, checkpoints: r.checkpoints, positionsFilled: r.positions_filled ?? 0,
        selectedRedlines: r.redlines.map((x) => x.rule_id), redlinesBusy: false,
      });
    } catch {
      set({ redlinesBusy: false, redlinesErr: "红线清单加载失败（不影响起草，可重试切换类型）。" });
    }
  },

  toggleRedline: (ruleId) =>
    set((st) => ({
      selectedRedlines: st.selectedRedlines.includes(ruleId)
        ? st.selectedRedlines.filter((x) => x !== ruleId)
        : [...st.selectedRedlines, ruleId],
    })),

  setAllRedlines: (on) => set((st) => ({ selectedRedlines: on ? st.redlines.map((x) => x.rule_id) : [] })),

  run: async () => {
    const s = get();
    if (!s.template.trim()) {
      set({ err: s.sourceMode === "library" ? "请从制式模板库选择模板（或切换 上传/粘贴 来源）。"
                                          : "请上传或粘贴合同模板/原文。" });
      return;
    }
    const ambiguous = s.ctype === "关联交易合同";
    set({ busy: true, err: null });
    try {
      const result = await api.draft({
        template: s.template,
        revisions: s.revisions,
        key_points: s.keyPoints,
        ctype: s.ctype || "",
        scenario: s.scenario || null,
        stance: s.stance,
        relation: ambiguous ? s.relation : null,
        instructions: s.instructions.trim() || null,
        sensitivity: s.sensitivity,
        redline_rule_ids: s.selectedRedlines,
      });
      set({ busy: false, result, editedDraft: result.draft_text, rewrite: null, lastApplied: null });
    } catch (e) {
      const msg =
        e instanceof ApiError ? `失败（${e.status}）：${e.message.slice(0, 200)}` : "失败，请检查后端是否运行。";
      set({ busy: false, err: msg });
    }
  },

  reset: () => set({ result: null, err: null, editedDraft: "", rewrite: null, lastApplied: null }),

  requestRewrite: async (selection, start, end, userPrompt) => {
    const s = get();
    set({ rewrite: { selection, start, end, busy: true, revised: null, rationale: null, error: null } });
    try {
      const reply = await api.copilot({
        action: "rewrite",
        selection,
        scope: "selection",
        user_prompt: userPrompt ?? null,
        context: {
          contract_id: null,
          ctype: s.result?.ctype ?? s.ctype,
          matched_category: s.result?.matched_category ?? null,
          full_text: s.editedDraft,
        },
        sensitivity: s.sensitivity || "一般国内",
      });
      const revised = reply.revised ?? null;
      set((st) => ({
        rewrite: st.rewrite && {
          ...st.rewrite,
          busy: false,
          revised,
          rationale: reply.rationale ?? null,
          error: revised ? null : "改写未返回可用文本（模型异常或转人工）。",
        },
      }));
    } catch (e) {
      const msg = e instanceof ApiError ? `改写失败（${e.status}）` : "改写失败，请检查后端。";
      set((st) => ({ rewrite: st.rewrite && { ...st.rewrite, busy: false, error: msg } }));
    }
  },

  applyRewrite: () => {
    const s = get();
    const rw = s.rewrite;
    if (!rw || !rw.revised) return;
    const next = s.editedDraft.slice(0, rw.start) + rw.revised + s.editedDraft.slice(rw.end);
    set({
      editedDraft: next,
      rewrite: null,
      lastApplied: { start: rw.start, end: rw.start + rw.revised.length },
    });
  },

  cancelRewrite: () => set({ rewrite: null }),
  clearLastApplied: () => set({ lastApplied: null }),
}));
