import { tracedFetch } from "@/lib/tracing";
import { create } from "zustand";

import { toast } from "@/components/ui/feedback";
import { api, ApiError, BASE } from "@/lib/api";
import type { ContractOut, DeviationReport, FactsSummary, InternalStepResult, KeyInfoResponse, LegalStepResult, TextRepair, DuplicateHit } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
import { useKeyInfoStore } from "@/store/keyInfoStore";

// 一键审查跑到哪一步为止：解析之后按 关键信息 → 内规 → 常法 依次执行。
export type OneClickScope = "keyinfo" | "internal" | "legal";

export interface Staged {
  id: number;
  fullText: string;
  fullHtml: string;            // 粘贴/导入的原文 HTML（sanitize 后）；审查/修订页右栏渲染表格
  label: string;
  out: ContractOut;
}

// 接入 + 分步流程状态存全局 store：切页再回来不丢（第3 反馈）；async 在 action 内跑，切走仍推进。
// 流程：① 内容解析（createContract 抽要素）→ 关键信息提炼 → ② 内规审查（SSE 真实逐条）→ ③ 常法审查（单次）。
// 原文（text/originalHtml）与「内容解析」分离：粘贴/导入只填原文预览，点①才真正解析。
interface IntakeState {
  text: string;                  // 原文纯文本（抽取据此）
  originalHtml: string;          // 原文富文本（粘贴保留表格）；空则按 text 渲染
  sourceLabel: string;           // "粘贴正文" / 文件名
  file: File | null;             // 导入的原始文件：① 内容解析时上传 → 后端可解包图片 OCR（粘贴则为 null）
  ctype: string;
  suggestedReason: string | null;  // AI 自动判定类型的理由（suggested_ctype 预填时带出；手选后清空）
  sensitivity: string;
  noticeAccepted: boolean;       // 数据处理事先声明已确认（合规改造）：未勾选则 parse 拦截，确认随请求落审计留痕
  relation: "采购" | "销售";
  isStandard: boolean;         // 制式合同开关：开 → 必选模板，审查时与模板确定性 diff（预置内容免审）
  templateId: number | null;   // 定向选择的制式模板 id（精准匹配，不做模糊匹配）
  bizKey: string;              // 合同编号（选填）：识别同一份合同，未填按原文内容精确兜底
  dupLoaded: DuplicateHit | null;  // 本次接入命中已审过的同一份合同 → 已自动载入原合同与其审查结果
  templateLive: { zero_deviation: boolean; deviation: DeviationReport } | null;  // SSE 先推的偏离摘要（结果到达后清空）
  // 友空间表单直跳带进来的合同：落地只查到附件名，等用户选好类型点 ① 才真下载解析。
  // 放 store 不放组件 state —— 组件一重挂载（切页回来 / 会话过期重登）本地 state 就没了，
  // 人只剩一个连按钮都没有的"当前文件"。
  pendingForm: { pkBo: string; pkBoins: string; autoreview: boolean; companions: string[] } | null;
  staged: Staged | null;         // ① 内容解析后
  parseBusy: boolean;
  parseSince: number | null;     // ① 内容解析开始的 performance.now() 时刻（切页重挂载计时不归零）
  parseMs: number | null;        // ① 内容解析用时
  parseErr: string | null;
  ocrProgress: { done: number; total: number; totalPages?: number } | null;  // 扫描件 OCR 真实进度（done/total 页）；非 OCR 为 null
  internalRes: InternalStepResult | null;
  legalRes: LegalStepResult | null;
  reviewId: number | null;       // 内规落库 id（串常法 + 历史）
  keyInfoRes: KeyInfoResponse | null;  // 关键信息提炼结果（解析后即可提炼，不依赖内规）
  keyInfoMs: number | null;
  stepBusy: "keyinfo" | "internal" | "legal" | null;
  stepSince: number | null;      // 当前 stepBusy 步骤开始的 performance.now() 时刻（切页重挂载计时不归零）
  stepPct: number;               // 内规=逐条真实；常法=单次无中间态（不确定动画）
  legalPct: number | null;       // 常法 token 流近似进度（反馈·常法百分比，legal_progress；null=无流信号走不确定动画）
  stepErr: string | null;
  internalMs: number | null;     // ② 内规用时
  legalMs: number | null;        // ③ 常法用时

  patch: (p: Partial<IntakeState>) => void;
  saveTextRepairs: (repairs: TextRepair[]) => Promise<void>;
  setOriginal: (text: string, originalHtml: string, sourceLabel: string) => void;
  // file 可为 null：浏览器端 OCR 已经把扫描件识别成文本（无原始 File 需上传），后续内容解析走文本路径。
  setImportedFile: (file: File | null, text: string, sourceLabel: string, originalHtml?: string) => void;
  resetAll: () => void;
  parse: () => Promise<void>;
  runInternal: (depth: string, relation: string | null, opts?: { runLegal?: boolean; force?: boolean }) => Promise<void>;
  runLegal: (depth: string, relation: string | null, force?: boolean) => Promise<void>;
  runKeyInfo: (refresh?: boolean) => Promise<void>;
  // 一键审查：解析后按所选范围连跑；withKeyInfo=false（关键信息功能关闭）时跳过提炼。解析失败即停。
  runAll: (depth: string, relation: string | null, scope: OneClickScope, withKeyInfo: boolean) => Promise<void>;
  runAfterParse: (depth: string, relation: string | null, scope: OneClickScope, withKeyInfo: boolean) => Promise<void>;
  resume: (contractId: number, reviewId: number | null) => Promise<void>;  // 断点续审：从历史载入已完成阶段
}

const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());


// 扫描件流式上传（/contracts/upload/stream）：SSE 逐页上报 OCR 真实进度。
// onProgress({done,total}) 每页回调；最终返回 ContractOut。出错抛 ApiError（detail 供界面展示）。
async function _uploadContractStream(
  file: File, opts: { ctype?: string; sensitivity: string; templateId?: number; bizKey?: string; dataNoticeAccepted?: boolean },
  onProgress: (p: { done: number; total: number; totalPages?: number }) => void,
): Promise<ContractOut> {
  const form = new FormData();
  form.append("file", file);
  const qs = new URLSearchParams({ sensitivity: opts.sensitivity });
  if (opts.ctype) qs.set("ctype", opts.ctype);
  if (opts.templateId != null) qs.set("template_id", String(opts.templateId));
  if (opts.bizKey) qs.set("biz_key", opts.bizKey);
  if (opts.dataNoticeAccepted) qs.set("data_notice_accepted", "true");
  const token = useAuthStore.getState().token;
  const resp = await tracedFetch(`${BASE}/contracts/upload/stream?${qs}`, {
    method: "POST",
    headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: form,  // fetch 自动设 multipart boundary；勿手设 Content-Type
  });
  if (!resp.ok || !resp.body) throw new ApiError(resp.status, await resp.text().catch(() => ""));
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  let result: ContractOut | null = null;
  let errDetail: string | null = null;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const parts = buf.split("\n\n");
    buf = parts.pop() ?? "";
    for (const p of parts) {
      const line = p.split("\n").find((l) => l.startsWith("data:"));
      if (!line) continue;
      const msg = JSON.parse(line.slice(5).trim());
      if (msg.phase === "ocr") onProgress({ done: msg.done, total: msg.total, totalPages: typeof msg.total_pages === "number" ? msg.total_pages : undefined });
      else if (msg.phase === "error") errDetail = msg.detail ?? "上传失败";
      else if (msg.phase === "result") result = msg.contract;
    }
  }
  if (errDetail) throw new ApiError(resp.status, JSON.stringify({ detail: errDetail }));
  if (!result) throw new ApiError(resp.status, JSON.stringify({ detail: "上传未返回结果" }));
  return result;
}

function errMsg(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    try {
      const j = JSON.parse(e.message);
      if (j && typeof j.detail === "string") return `${fallback}（${e.status}）：${j.detail.slice(0, 200)}`;
    } catch { /* 非 JSON */ }
    return `${fallback}（${e.status}）`;
  }
  return `${fallback}，请检查后端是否运行。`;
}

const DOWNSTREAM_CLEARED = {
  // 人自己接了合同（粘正文 / 导文件 / 已 resume）就等于放弃那份表单附件，一并清掉。
  pendingForm: null as IntakeState["pendingForm"],
  staged: null, internalRes: null, legalRes: null, reviewId: null,
  keyInfoRes: null as KeyInfoResponse | null, keyInfoMs: null as number | null,
  parseMs: null, parseErr: null, internalMs: null, legalMs: null,
  stepBusy: null as IntakeState["stepBusy"], stepPct: 0, stepErr: null, legalPct: null as number | null,
  parseSince: null as number | null, stepSince: null as number | null,
  templateLive: null as IntakeState["templateLive"], ocrProgress: null as IntakeState["ocrProgress"],
  dupLoaded: null as DuplicateHit | null,
};

export const useIntakeStore = create<IntakeState>((set, get) => ({
  text: "",
  originalHtml: "",
  sourceLabel: "",
  file: null,
  ctype: "",
  suggestedReason: null,
  sensitivity: "一般国内",
  noticeAccepted: false,
  relation: "采购",
  isStandard: false,
  templateId: null,
  bizKey: "",
  dupLoaded: null,
  templateLive: null,
  pendingForm: null,
  staged: null,
  parseBusy: false,
  parseSince: null,
  parseMs: null,
  parseErr: null,
  ocrProgress: null,
  internalRes: null,
  legalRes: null,
  reviewId: null,
  keyInfoRes: null,
  keyInfoMs: null,
  stepBusy: null,
  stepSince: null,
  stepPct: 0,
  legalPct: null,
  stepErr: null,
  internalMs: null,
  legalMs: null,

  patch: (p) => set(p),

  // 文本修复人工确认（内容解析扩充）：回传完整修复点列表，服务端重建 cleaned_text 并落库；
  // 成功后回写 staged.out.facts（解析预览与后续审查链路同源）。审查已跑过时提示重跑（输入变了）。
  saveTextRepairs: async (repairs: TextRepair[]) => {
    const staged = get().staged;
    if (!staged) return;
    const r = await api.updateTextRepairs(staged.id, repairs);
    const factsPatch = { text_repairs: r.text_repairs, cleaned: r.cleaned_text != null };
    set({
      staged: {
        ...staged,
        out: {
          ...staged.out,
          facts: staged.out.facts
            ? { ...staged.out.facts, ...factsPatch }
            : factsPatch as FactsSummary,
        },
      },
    });
    if (get().internalRes) {
      toast.info("修复已保存。审查输入文本已变化，建议重跑 ② 内规审查 / ③ 常法审查 以应用修复后文本。");
    } else {
      toast.ok(`修复已保存：采纳 ${r.text_repairs.filter((x) => x.applied).length} 处${r.dropped ? `，驳回/丢弃 ${r.dropped} 处` : ""}。`);
    }
  },

  // 粘贴/编辑原文 → 清掉下游与 file（粘贴的不是文件，无图片可 OCR）。
  setOriginal: (text, originalHtml, sourceLabel) =>
    set({ text, originalHtml, sourceLabel, file: null, ...DOWNSTREAM_CLEARED }),

  // 导入文件 → 存 File（内容解析时上传供后端 OCR）。docx 传入 mammoth 转的富文本 HTML（保留表格/图片，
  // 匹配粘贴效果）；pdf/txt/md 无 HTML 则按纯文本渲染。File 仍是后端抽要素/图片 OCR 的来源（链路不变）。
  setImportedFile: (file, text, sourceLabel, originalHtml = "") =>
    set({ file, text, originalHtml, sourceLabel, ...DOWNSTREAM_CLEARED }),

  resetAll: () =>
    set({ text: "", originalHtml: "", sourceLabel: "", file: null, bizKey: "", parseBusy: false, ...DOWNSTREAM_CLEARED }),

  // ① 内容解析：解析 + 抽要素。导入文件走 uploadContract（后端可解包图片 OCR）；粘贴走 createContract。
  // 用时客户端实测（解析为毫秒级同步；含 OCR 时上传更久，仍是真实墙钟时间，诚实计时）。
  parse: async () => {
    const { text, ctype, sensitivity, sourceLabel, file, isStandard, templateId, noticeAccepted } = get();
    const bizKey = get().bizKey.trim() || undefined;
    if (!file && !text.trim()) { set({ parseErr: "请先粘贴或导入合同原文。" }); return; }
    // 已解析（含断点续审载入）且正文没改 → 不重复建合同：多审批人复用的是同一份合同，
    // 再建一条会把结论分叉。只有改了正文才重新解析。
    const cur = get().staged;
    if (cur && text.trim() && text === cur.fullText) return;
    if (isStandard && templateId == null) { set({ parseErr: "已勾选制式合同：请选择对应的制式合同模板（精准匹配）。" }); return; }
    if (!noticeAccepted) { set({ parseErr: "请先阅读并勾选《数据处理与授权声明》——合同含第三方主体/个人信息，需确认已获授权后方可审查。" }); return; }
    set({ parseBusy: true, parseSince: now(), parseErr: null, parseMs: null, staged: null,
          internalRes: null, legalRes: null, reviewId: null, internalMs: null, legalMs: null, stepPct: 0,
          keyInfoRes: null, keyInfoMs: null,
          templateLive: null, ocrProgress: null });
    const t0 = now();
    try {
      const html = get().originalHtml;
      const tid = isStandard ? (templateId ?? undefined) : undefined;
      const out = file
        ? await _uploadContractStream(file, { ctype: ctype || undefined, sensitivity, templateId: tid, bizKey, dataNoticeAccepted: noticeAccepted },
            (p) => set({ ocrProgress: p }))
        : await api.createContract({
            text, ctype: ctype || undefined, filename: sourceLabel || undefined, sensitivity,
            // 粘贴 HTML 走后端 sanitize + 表格还原 blocks（让正则吃到主体配对）+ 落 c.original_html
            source_html: html || undefined,
            template_id: tid,
            biz_key: bizKey,
            data_notice_accepted: noticeAccepted,
          });
      // 命中已审过、可复用的同一份合同：后端未新建、直接返回原合同 → 载入原合同与其审查结果，
      // 不同审批环节因此看到同一份结论（不重跑模型）。
      const dup = out.duplicate;
      if (dup?.reusable) {
        await get().resume(out.id, dup.review_id);
        set({ dupLoaded: dup, parseMs: Math.max(0, Math.round(now() - t0)) });
        return;
      }
      // 后端返回的 original_html 是 sanitize 之后的版本（与前端 sanitize 一致即可，统一以后端为准）
      const fullHtml = (out as any)?.original_html ?? html ?? "";
      // 上传后取回**后端持久化的正文**：它可能已被「正文重构」还原过顺序/断句，
      // 预览与后续审查要用同一份文本（本地解析出来的 PDF 文本是版式打散的，不能拿来展示）。
      let stagedText = text;
      if (file) {
        try {
          const saved = await api.getContract(out.id);
          stagedText = saved.full_text || text;
        } catch { /* 取回失败就用本地文本，不阻塞流程 */ }
      }
      // 类型自动判定预填（反馈 2）：用户未手选且后端建议非空 → 直接预填 ctype（AI 徽标+理由在 chip 上展示，
      // 一键可改；用户手选优先——body.ctype 非空时后端本就不调建议）。建议为空保持未选（降级语义不变）。
      const autoCtype = !get().ctype && out.suggested_ctype ? out.suggested_ctype : null;
      // 文件带制式水印等信号时后端按正文自动选了模板：同步到「制式合同」勾选与模板下拉，使用者可改
      const autoTemplate = !get().isStandard && out.template_id != null ? out.template_id : null;
      set({
        ...(autoTemplate != null ? { isStandard: true, templateId: autoTemplate } : {}),
        ...(file ? { text: stagedText } : {}),
        staged: { id: out.id, fullText: stagedText, fullHtml, label: sourceLabel || "粘贴正文", out },
        parseMs: Math.max(0, Math.round(now() - t0)),
        ocrProgress: null,
        ...(autoCtype ? { ctype: autoCtype, suggestedReason: out.suggested_ctype_reason ?? null } : { suggestedReason: null }),
      });
    } catch (e) {
      set({ parseErr: errMsg(e, "内容解析失败") });
    } finally {
      set({ parseBusy: false, parseSince: null });
    }
  },

  // ② 内规：SSE 流式逐条规则判定 → 真实进度（done/total）；末尾带 duration_ms。
  // opts.runLegal（一键审查）：同一 SSE 流尾部连跑常法（legal_start/legal_result/legal_error）。
  runInternal: async (depth, relation, opts) => {
    const staged = get().staged;
    if (!staged) return;
    const withLegal = opts?.runLegal === true;
    set({ stepBusy: "internal", stepSince: now(), stepPct: 0, stepErr: null, internalMs: null,
          ...(opts?.force ? { dupLoaded: null } : {}),   // 强制重审后结论已换新，不再是「已载入的旧结论」
          ...(withLegal ? { legalRes: null, legalMs: null } : {}) });
    try {
      const token = useAuthStore.getState().token;
      // ctype 透传（接入页下拉可改）：后端据此匹配规则类别并持久化，让"先解析后改类型"也生效
      const resp = await tracedFetch(`${BASE}/review/${staged.id}/internal/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        // review_id：重跑覆盖同一条审查记录（后端不新建）；force：跳过同一份合同的结论复用
        body: JSON.stringify({
          depth, relation, ctype: get().ctype || undefined,
          review_id: get().reviewId ?? undefined,
          run_legal: withLegal, force: opts?.force === true,
        }),
      });
      if (!resp.ok) {
        let msg = `内规审查失败（HTTP ${resp.status}）`;
        try {
          const j = await resp.json();
          if (typeof j?.detail === "string") msg = j.detail;
        } catch { /* 非 JSON */ }
        throw new Error(msg);
      }
      if (!resp.body) throw new Error("内规审查失败：响应为空");
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const parts = buf.split("\n\n");
        buf = parts.pop() ?? "";
        for (const p of parts) {
          const line = p.split("\n").find((l) => l.startsWith("data:"));
          if (!line) continue;
          const msg = JSON.parse(line.slice(5).trim());
          if (msg.phase === "rule") set({ stepPct: Math.round((msg.done / msg.total) * 100) });
          else if (msg.phase === "template") {
            // 制式合同：后端先推偏离摘要（零偏离→预置内容免审），即时展示不等逐条判定
            set({ templateLive: { zero_deviation: !!msg.zero_deviation, deviation: msg.deviation } });
          } else if (msg.phase === "result") {
            const data = msg.data as InternalStepResult;
            set({ internalRes: data, reviewId: data.review_id ?? null, stepPct: 100,
                  internalMs: data.duration_ms ?? null, templateLive: null });
            if (data.reused) {
              const who = data.reused_from?.created_by ?? "已有记录";
              const when = data.reused_from?.created_at
                ? new Date(data.reused_from.created_at).toLocaleString("zh-CN") : "";
              toast.info(`复用该合同已有审查结论（${who}${when ? " · " + when : ""}），未重复调用模型`);
            } else {
              toast.ok(`内规审查完成${data.duration_ms != null ? ` · 用时 ${(data.duration_ms / 1000).toFixed(1)}s` : ""}`);
            }
          } else if (msg.phase === "legal_start") {
            // 一键审查：内规完成 → 常法阶段（单次模型调用；有 token 流信号时转真实近似进度）
            set({ stepBusy: "legal", stepSince: now(), stepPct: 0, legalPct: null });
          } else if (msg.phase === "legal_progress") {
            // 常法 token 流近似进度（反馈·常法百分比）：口径=模型生成中，非精确完成度
            if (typeof msg.pct === "number") set({ legalPct: msg.pct });
          } else if (msg.phase === "legal_result") {
            const raw = msg.data as LegalStepResult;
            const risks = (raw.legal?.risks ?? []).map((r: any) => ({ ...r, web_citations: r.web_citations ?? [] }));
            const data: LegalStepResult = { ...raw, legal: { ...raw.legal, risks } };
            set({ legalRes: data, legalMs: data.duration_ms ?? null, reviewId: data.review_id ?? get().reviewId });
            toast.ok(`常法审查完成${data.duration_ms != null ? ` · 用时 ${(data.duration_ms / 1000).toFixed(1)}s` : ""}`);
          } else if (msg.phase === "legal_error") {
            set({ stepErr: typeof msg.detail === "string" ? msg.detail : "常法审查失败（可点 ③ 重试）" });
          }
        }
      }
    } catch (e) {
      set({ stepErr: e instanceof Error ? e.message : "内规审查失败" });
    } finally {
      set({ stepBusy: null, stepSince: null });
    }
  },

  // 关键信息提炼：解析完成即可跑。任务挂在关键信息 store（切到关键信息页看到的是同一个进行中任务）；
  // 后端对同一合同复用已有提炼结果，类型变了才重算。与内规共用合同锁，所以一键流程里两者串行。
  runKeyInfo: async (refresh = false) => {
    const staged = get().staged;
    if (!staged) return;
    set({ stepBusy: "keyinfo", stepSince: now(), stepErr: null });
    try {
      const res = await useKeyInfoStore.getState().compute(staged.id, refresh, get().ctype || undefined);
      if (get().staged?.id !== staged.id) return;   // 期间换了合同：结果不属于当前这份
      if (res) {
        set({ keyInfoRes: res, keyInfoMs: res.meta.workflow_duration_ms ?? res.meta.duration_ms ?? null });
      } else {
        set({ stepErr: "关键信息提炼未完成，可在「关键信息」一步重新执行" });
      }
    } finally {
      set({ stepBusy: null, stepSince: null });
    }
  },

  // 一键审查：① 内容解析 → 按所选范围依次跑 关键信息 → 内规 → 常法。
  runAll: async (depth, relation, scope, withKeyInfo) => {
    await get().parse();
    await get().runAfterParse(depth, relation, scope, withKeyInfo);
  },

  // 解析之后的连跑段（友空间表单在页面里先下载附件解析，再接这一段）。
  // 命中已审过的同一份合同时内规/常法结论已载入，只补跑缺的那步（后端同样先走复用判定）。
  runAfterParse: async (depth, relation, scope, withKeyInfo) => {
    if (!get().staged) return;
    if (withKeyInfo) await get().runKeyInfo();
    if (scope === "keyinfo") return;
    if (!get().internalRes) {
      await get().runInternal(depth, relation, { runLegal: scope === "legal" });
    } else if (scope === "legal" && !get().legalRes) {
      await get().runLegal(depth, relation);
    }
  },

  // ③ 常法：单次 LLM，无逐条中间态 → 不确定动画（不编造百分比）；回传内规 review_id 补到同一条；带 duration_ms。
  runLegal: async (depth, relation, force = false) => {
    const staged = get().staged;
    if (!staged) return;
    set({ stepBusy: "legal", stepSince: now(), stepPct: 0, legalPct: null, stepErr: null, legalMs: null });
    try {
      const raw = await api.runReviewLegal(staged.id, { depth, relation, review_id: get().reviewId,
                                                      ctype: get().ctype || undefined, force });
      const r: LegalStepResult = {
        ...raw,
        legal: {
          ...raw.legal,
          risks: (raw.legal?.risks ?? []).map((x: any) => ({ ...x, web_citations: x.web_citations ?? [] })),
        },
      };
      set({ legalRes: r, stepPct: 100, legalMs: r.duration_ms ?? null });
      if (r.reused) {
        toast.info("复用该合同已有常法结论，未重复调用模型");
      } else {
        toast.ok(`常法审查完成${r.duration_ms != null ? ` · 用时 ${(r.duration_ms / 1000).toFixed(1)}s` : ""}`);
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : "";
      set({ stepErr: msg || "常法审查失败（请检查模型端点 / 重试）" });
    } finally {
      set({ stepBusy: null, stepSince: null });
    }
  },

  // 断点续审：按 contract_id 拉回合同 → 重建 staged（解析已完成）；若已有 review_id 则拉回内规/常法结果，
  // 让接入页直接从下一步接着跑（不必重跑已完成的步骤）。用时未知 → 显示 —（历史记录不编造耗时）。
  resume: async (contractId, reviewId) => {
    set({ parseBusy: true, ...DOWNSTREAM_CLEARED });
    try {
      const c = await api.getContract(contractId);
      const ef = (c.extracted_facts || {}) as Record<string, any>;
      const facts: FactsSummary = {
        parties: Array.isArray(ef.parties)
          ? ef.parties.map((p: any) => ({ role: p?.role ?? null, name: p?.name ?? null, tax_id: p?.tax_id ?? null, legal_rep: p?.legal_rep ?? null }))
          : [],
        amounts: ef.amounts ?? null,
        sign_date: ef.sign_date ?? null,
        expire_date: ef.expire_date ?? null,
        copies: ef.copies ?? null,
        deposit_ratio: ef.deposit_ratio ?? null,
        ocr_texts: Array.isArray(ef.ocr_texts) ? ef.ocr_texts : [],
        // 文本修复（内容解析扩充）：断点续审也要带回，解析预览的修复确认区才能复现
        text_repairs: Array.isArray(ef.text_repairs) ? ef.text_repairs : [],
        cleaned: ef.cleaned_text != null,
      };
      const out: ContractOut = {
        id: c.id, filename: c.filename ?? null, ctype: c.ctype, sensitivity: c.sensitivity,
        n_clauses: Array.isArray(c.clauses) ? c.clauses.length : 0,
        n_parties: facts.parties.length, has_amounts: facts.amounts != null,
        notes: Array.isArray(ef.notes) ? ef.notes : [], facts,
        standard_signals: ef.standard_signals ?? null,
      };
      const fullHtml = c.original_html ?? "";
      set({
        text: c.full_text || "", originalHtml: fullHtml, sourceLabel: c.filename || "（历史合同）", file: null,
        ctype: c.ctype || "", suggestedReason: null, sensitivity: c.sensitivity || "一般国内",
        // 合同接入时已确认过《数据处理声明》并留痕（原上传人）；复审人不是数据提供方，不重复勾选
        noticeAccepted: true,
        isStandard: c.template_id != null, templateId: c.template_id ?? null, bizKey: c.biz_key ?? "",
        staged: { id: c.id, fullText: c.full_text || "", fullHtml, label: c.filename || "（历史合同）", out },
      });
      // 已提炼过的关键信息一并带回（只读缓存，不调模型）；功能关闭时接口 403，按未提炼显示
      try {
        const ki = await api.getKeyInfo(c.id);
        if (ki.computed) set({ keyInfoRes: ki, keyInfoMs: ki.meta.workflow_duration_ms ?? ki.meta.duration_ms ?? null });
      } catch { /* 未开放或读取失败：关键信息一步保持可执行 */ }
      if (reviewId) {
        const d = await api.getReview(reviewId);
        const internalArr: any[] = d.internal ?? d.internal_results ?? [];
        // gate 由后端统一序列化，与实时路径同口径
        const gate = d.gate ?? null;
        const reuseFrom = {
          review_id: reviewId,
          created_by: d.created_by ?? null,
          depth: d.depth ?? null,
          created_at: d.created_at ?? null,
        };
        set({ internalRes: { review_id: reviewId, matched_category: d.matched_category ?? null, gate,
                             internal: internalArr, duration_ms: d.duration_ms ?? null,
                             ctype_warning: d.ctype_warning ?? null, cross_clause_hints: d.cross_clause_hints ?? [],
                             reused: true, reused_from: reuseFrom }, reviewId });
        const rawLegal = d.legal ?? d.legal_risks ?? [];
        if (Array.isArray(rawLegal) && rawLegal.length > 0) {
          const risks = rawLegal.map((x: any) => ({ ...x, web_citations: x.web_citations ?? [] }));
          set({ legalRes: { legal: { overall_risk: d.legal_overall_risk ?? "低", risks, foreign_law: false, abstained: false, notes: [],
                                     grounding_mode: d.grounding_mode ?? undefined },
                            meta: { route: d.route ?? "" }, duration_ms: d.duration_ms ?? null,
                            reused: true, reused_from: reuseFrom } });
        }
      }
    } catch (e) {
      set({ parseErr: errMsg(e, "载入历史记录失败") });
    } finally {
      set({ parseBusy: false });
    }
  },
}));
