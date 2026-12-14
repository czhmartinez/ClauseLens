import { useAuthStore } from "@/store/authStore";
import { tracedFetch } from "@/lib/tracing";
import type {
  AdversarialResult, AppSettings, AppSettingsPatch, FormCtypeRow,
  Category, ContractListResponse, ContractOut, CopilotReply, DashboardReadiness, DashboardStats, DashboardTodo, DraftReply, EvalRunResponse, GateStandard,
  InternalStepResult, LawChunkOut, LawLibraryResponse, LawListFilters, LawListResponse,
  LegalStepResult, ParseResult,
  ProviderInfo, ProviderPatch, ProviderTestResult, ReviewListFilters, ReviewListResponse,
  ReviewResult, RuleAdminOut, RuleChangeLogOut, UserAccount,
} from "@/lib/types";

// API 基址单一来源（LoginGate / intakeStore 等都从这里取，避免各自重定义不一致）。
// 生产填后端公网 URL（https://xxx.onrender.com）；若漏了 scheme 自动补 https://；本地默认 http://127.0.0.1:8008。
const RAW_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8008";
// 相对路径（如 /api，同域 Nginx 反代场景）原样保留；绝对地址缺 scheme 才补 https://
export const BASE = RAW_BASE.startsWith("/")
  ? RAW_BASE
  : /^https?:\/\//.test(RAW_BASE)
    ? RAW_BASE
    : `https://${RAW_BASE}`;

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

// 401 = 会话到点（JWT 8 小时）。踢回登录页的同时得说清楚怎么回来——友空间那批人手里
// 没有密码（SSO 自动建的号 password_hash 为空），干看着登录框是出不去的。
const SESSION_EXPIRED =
  "登录状态已过期。从友空间进来的同事请回友空间重新点一次「AI 审核」；用账号密码的请在下方重新登录。";

function detailFromBody(text: string): string {
  try {
    const j = JSON.parse(text);
    if (j && typeof j.detail === "string") return j.detail;
  } catch { /* 非 JSON */ }
  return text;
}

function onUnauthorized() {
  const s = useAuthStore.getState();
  s.logout(s.token ? SESSION_EXPIRED : undefined);   // 本来就没登录的（首次进站）不必弹这句
}

export async function apiFetch<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = useAuthStore.getState().token;
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await tracedFetch(`${BASE}${path}`, { ...options, headers });
  if (res.status === 401) onUnauthorized();
  if (!res.ok) throw new ApiError(res.status, detailFromBody(await res.text()));
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export interface HealthResponse { status: string; service: string; environment: string; }
export interface TokenResponse { access_token: string; token_type: string; role: string; }
export interface IntegrationExchangeResponse { access_token: string; token_type: string; role: string; name: string; }
export interface ContractDetail {
  id: number;
  filename?: string | null;
  full_text: string;
  original_html?: string | null;   // 粘贴 Word 的 sanitize 后 HTML：审查/修订页冷加载历史时复原表格视觉
  ctype: string | null;
  sensitivity: string;
  template_id?: number | null;     // 制式合同模板标记（None=非标）
  biz_key?: string | null;         // 合同编号 / 友空间单据号
  clauses?: unknown[] | null;
  extracted_facts?: Record<string, any> | null;   // 断点续审重建 staged 用（主体/价税/日期/份数/notes）
}

// 签约背景条目（反馈 4）：业务方声明的签约背景，注入 LLM 判定 prompt（确定性规则不受影响）。
export interface BizContextItem {
  id: number;
  text: string;
  created_by?: string;
  created_at?: string;
}

// 签约截止时间（反馈 2）：时效是输入项不是判定项——影响处理建议优先级，不影响风险是否成立。
export interface SigningDeadline {
  date: string;            // YYYY-MM-DD
  note?: string;
  days_left?: number;      // 后端计算；负数=已过截止
}

export const api = {
  healthz: () => apiFetch<HealthResponse>("/healthz"),
  login: (username: string, password: string) =>
    apiFetch<TokenResponse>("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  // 友空间跳转：URL 里的一次性 sso_ticket 换正式 token（票据一次性 + 短 TTL，二次/过期→401）。
  integrationExchange: (ticket: string, src: "wecom" | "yonyou" = "yonyou") =>
    apiFetch<IntegrationExchangeResponse>("/integration/exchange", { method: "POST", body: JSON.stringify({ ticket, src }) }),
  // 友空间表单按钮：只读取表单（不下载、不落库），先拿到合同附件名给人看。
  integrationFormQuery: (pk_bo: string, pk_boins: string) =>
    apiFetch<{ title?: string; contract_filename: string | null; companion_filenames: string[]; form_ctype: { ctype: string; form_name: string } | null }>(
      "/integration/forms/query", { method: "POST", body: JSON.stringify({ pk_bo, pk_boins }) }),
  // 友空间表单按钮：pk_bo + pk_boins → 后端取表单附件并下载、走导入管线，回 contract_id。
  // ctype/制式模板由用户在接入页选定后才发过来 —— 解析一次就带对类型，不必事后回补。
  integrationFormImport: (pk_bo: string, pk_boins: string,
                          opts: { ctype?: string; sensitivity?: string; template_code?: string } = {}) =>
    apiFetch<{ contract_id: number | null; title?: string; filename?: string | null; attachments_import?: { count: number; warnings: string[] } }>(
      "/integration/forms/import", { method: "POST", body: JSON.stringify({
        pk_bo, pk_boins, ...opts, is_standard: !!opts.template_code }) }),

  me: () => apiFetch<{ name: string; role: string }>("/auth/me"),
  // 功能可见性开关（登录即可读；只回状态，改由管理员在 /settings 改）
  getFeatures: () => apiFetch<import("@/lib/types").FeatureFlagsResponse>("/features"),
  categories: () => apiFetch<Category[]>("/rules/categories"),
  listRules: (category?: string) =>
    apiFetch<RuleAdminOut[]>(`/rules${category ? `?category=${encodeURIComponent(category)}` : ""}`),
  importRules: (mode: string, data: unknown) =>
    apiFetch<{ rules_added?: number; rules?: number; categories_added?: number; categories?: number }>(
      "/rules/import", { method: "POST", body: JSON.stringify({ mode, data }) }),
  importRuleTable: (mode: string, file: File) => {
    const body = new FormData();
    body.append("mode", mode);
    body.append("file", file);
    return apiFetch<{ rules_added?: number; rules?: number; categories_added?: number; categories?: number }>(
      "/rules/import-table", { method: "POST", body });
  },
  batchToggleRules: (rule_ids: string[], enabled: boolean, expected_versions: Record<string, string>) =>
    apiFetch<{ updated: number; enabled: boolean }>(
      "/rules/batch-toggle", { method: "POST", body: JSON.stringify({ rule_ids, enabled, expected_versions }) }),
  updateRule: (rule_id: string, patch: Record<string, unknown>) =>
    apiFetch<RuleAdminOut>(`/rules/${encodeURIComponent(rule_id)}`, { method: "PUT", body: JSON.stringify(patch) }),
  ruleChangelog: (rule_id: string) =>
    apiFetch<RuleChangeLogOut[]>(`/rules/${encodeURIComponent(rule_id)}/changelog`),

  // ---- 标准条款库（P2.1 / P-A）----
  listClauses: (filters: import("@/lib/types").ClauseListFilters = {}) => {
    const qs = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    });
    const s = qs.toString();
    return apiFetch<import("@/lib/types").ClauseListResponse>(`/clauses${s ? `?${s}` : ""}`);
  },
  createClause: (body: import("@/lib/types").ClauseIn) =>
    apiFetch<import("@/lib/types").ClauseOut>("/clauses", { method: "POST", body: JSON.stringify(body) }),
  updateClause: (id: number, patch: Partial<import("@/lib/types").ClauseIn>, expected_version: string) =>
    apiFetch<import("@/lib/types").ClauseOut>(`/clauses/${id}`, { method: "PUT", body: JSON.stringify({ ...patch, expected_version }) }),
  deleteClause: (id: number) =>
    apiFetch<{ deleted: number }>(`/clauses/${id}`, { method: "DELETE" }),

  // ---- 合同比对（P2.2）----
  compareText: (old_text: string, new_text: string) =>
    apiFetch<import("@/lib/types").CompareResult>("/compare/text", { method: "POST", body: JSON.stringify({ old_text, new_text }) }),
  compareFiles: (oldFile: File, newFile: File) => {
    const fd = new FormData();
    fd.append("old_file", oldFile);
    fd.append("new_file", newFile);
    return apiFetch<import("@/lib/types").CompareResult>("/compare/files", { method: "POST", body: fd });
  },

  // ---- 审查纠错（P2.4）----
  createFeedback: (body: import("@/lib/types").FeedbackIn) =>
    apiFetch<import("@/lib/types").FeedbackOut>("/feedback", { method: "POST", body: JSON.stringify(body) }),
  crystallizeFeedback: (id: number, body: { category_id?: string; rule_name?: string } = {}) =>
    apiFetch<{ crystallized: boolean; rule_id: string }>(`/feedback/${id}/crystallize`, { method: "POST", body: JSON.stringify(body) }),

  // ---- 修订决策留痕（采纳=正向纠错；null=重置）----
  saveDecision: (body: import("@/lib/types").DecisionIn) =>
    apiFetch<{ decision: string | null; removed: number }>("/feedback/decision", { method: "POST", body: JSON.stringify(body) }),
  listDecisions: (reviewId: number) =>
    apiFetch<{ items: import("@/lib/types").DecisionOut[] }>(`/feedback/decisions?review_id=${reviewId}`),

  // ---- 常法库管理 ----
  lawLibrary: () => apiFetch<LawLibraryResponse>("/laws/library"),
  listLaws: (filters: LawListFilters = {}) => {
    const qs = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    });
    const s = qs.toString();
    return apiFetch<LawListResponse>(`/laws${s ? `?${s}` : ""}`);
  },
  getLawChunk: (id: number) => apiFetch<LawChunkOut>(`/laws/${id}`),
  buildAllLaws: () => apiFetch<{ total_chunks: number; laws: any[] }>("/laws/build", { method: "POST" }),
  buildOneLaw: (fileStem: string) =>
    apiFetch<{ law_name: string; file: string; chunks: number; source?: string; version?: string }>(
      `/laws/build/${encodeURIComponent(fileStem)}`, { method: "POST" }),
  deleteLawChunks: (lawName: string) =>
    apiFetch<{ law_name: string; deleted: number; by: string }>(
      `/laws/by-law/${encodeURIComponent(lawName)}`, { method: "DELETE" }),
  createContract: (body: { text: string; filename?: string; ctype?: string; sensitivity: string; source_html?: string; template_id?: number; biz_key?: string; data_notice_accepted?: boolean }) =>
    apiFetch<ContractOut>("/contracts", { method: "POST", body: JSON.stringify(body) }),
  uploadContract: (file: File, opts: { ctype?: string; sensitivity: string; templateId?: number; bizKey?: string; dataNoticeAccepted?: boolean }) => {
    const form = new FormData();
    form.append("file", file);
    const qs = new URLSearchParams({ sensitivity: opts.sensitivity });
    if (opts.ctype) qs.set("ctype", opts.ctype);
    if (opts.templateId != null) qs.set("template_id", String(opts.templateId));
    if (opts.bizKey) qs.set("biz_key", opts.bizKey);
    if (opts.dataNoticeAccepted) qs.set("data_notice_accepted", "true");
    return apiFetch<ContractOut>(`/contracts/upload?${qs.toString()}`, { method: "POST", body: form });
  },
  getDataNotice: () =>
    apiFetch<{ version: string; text: string }>("/contracts/data-notice"),
  getContract: (id: number) => apiFetch<ContractDetail>(`/contracts/${id}`),
  // ---- 签约背景（反馈 4）----
  getContractContext: (id: number) =>
    apiFetch<{ contract_id: number; business_context: BizContextItem[]; signing_deadline: SigningDeadline | null }>(`/contracts/${id}/context`),
  addContractContext: (id: number, text: string) =>
    apiFetch<{ contract_id: number; item: BizContextItem }>(`/contracts/${id}/context`, {
      method: "PUT", body: JSON.stringify({ text }),
    }),
  deleteContractContext: (id: number, itemId: number) =>
    apiFetch<{ contract_id: number; deleted: number }>(`/contracts/${id}/context/${itemId}`, { method: "DELETE" }),
  // 签约截止时间（反馈 2）：date 空串=清除
  setContractDeadline: (id: number, body: { date: string; note?: string }) =>
    apiFetch<{ contract_id: number; signing_deadline: SigningDeadline | null }>(`/contracts/${id}/deadline`, {
      method: "PUT", body: JSON.stringify(body),
    }),
  // ---- 文本修复人工确认（内容解析扩充）：回传完整修复点列表（applied=采纳/驳回），服务端重建 cleaned_text ----
  updateTextRepairs: (id: number, repairs: import("@/lib/types").TextRepair[]) =>
    apiFetch<{ contract_id: number; text_repairs: import("@/lib/types").TextRepair[]; cleaned_text: string | null; dropped: number }>(
      `/contracts/${id}/text-repairs`, { method: "PUT", body: JSON.stringify({ repairs }) }),
  // ---- 按公司立场生成建议稿（反馈 8 步骤3，显式点击触发）----
  positionSuggest: (reviewId: number, body: { rule_id: string; contract_id: number }) =>
    apiFetch<{ rule_id: string; revised_text: string; rationale: string; stance: string; route: string }>(
      `/review/${reviewId}/position-suggest`, { method: "POST", body: JSON.stringify(body) }),
  // ---- 已知悉风险继续推进（反馈 1：合规不卡业务，必填理由+审计留痕）----
  proceedWithRisk: (contractId: number, body: { review_id: number; reason: string }) =>
    apiFetch<{ contract_id: number; review_id: number; recorded: boolean }>(
      `/contracts/${contractId}/proceed`, { method: "POST", body: JSON.stringify(body) }),
  // ---- 制式合同模板库 ----
  listTemplates: (params: { active?: boolean; ctype?: string; q?: string } = {}) => {
    const qs = new URLSearchParams();
    if (params.active !== undefined) qs.set("active", String(params.active));
    if (params.ctype) qs.set("ctype", params.ctype);
    if (params.q) qs.set("q", params.q);
    const s = qs.toString();
    return apiFetch<{ items: import("@/lib/types").ContractTemplate[]; total: number }>(
      `/templates${s ? `?${s}` : ""}`);
  },
  getTemplate: (id: number) => apiFetch<import("@/lib/types").ContractTemplate>(`/templates/${id}`),
  createTemplate: (body: { code: string; name: string; ctype?: string; version?: string; full_text: string }) =>
    apiFetch<import("@/lib/types").ContractTemplate>("/templates", { method: "POST", body: JSON.stringify(body) }),
  listWatermarks: () => apiFetch<import("@/lib/types").WatermarkRow[]>("/templates/watermarks"),
  addWatermark: (file: File, name: string) => {
    const form = new FormData();
    form.append("file", file);
    form.append("name", name);
    return apiFetch<import("@/lib/types").WatermarkRow[]>("/templates/watermarks", { method: "POST", body: form });
  },
  deleteWatermark: (id: number) =>
    apiFetch<import("@/lib/types").WatermarkRow[]>(`/templates/watermarks/${id}`, { method: "DELETE" }),
  uploadTemplate: (file: File, fields: { code: string; name: string; ctype?: string; version?: string }) => {
    const form = new FormData();
    form.append("file", file);
    form.append("code", fields.code);
    form.append("name", fields.name);
    if (fields.ctype) form.append("ctype", fields.ctype);
    if (fields.version) form.append("version", fields.version);
    return apiFetch<import("@/lib/types").ContractTemplate>("/templates/upload", { method: "POST", body: form });
  },
  updateTemplate: (id: number, body: { name?: string; ctype?: string | null; version?: string; full_text?: string }, expected_version: string) =>
    apiFetch<import("@/lib/types").ContractTemplate>(`/templates/${id}`, { method: "PUT", body: JSON.stringify({ ...body, expected_version }) }),
  toggleTemplate: (id: number, expected_version: string) =>
    apiFetch<{ id: number; is_active: boolean }>(`/templates/${id}/toggle`, { method: "POST", body: JSON.stringify({ expected_version }) }),
  deleteTemplate: (id: number) =>
    apiFetch<{ deleted: number }>(`/templates/${id}`, { method: "DELETE" }),
  // ---- 附件核对 ----
  listAttachments: (id: number) =>
    apiFetch<import("@/lib/types").AttachmentsResponse>(`/contracts/${id}/attachments`),
  uploadAttachment: (id: number, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return apiFetch<import("@/lib/types").AttachmentsResponse>(`/contracts/${id}/attachments`, { method: "POST", body: fd });
  },
  setAttachmentKind: (id: number, attachmentId: string, kind: string) =>
    apiFetch<import("@/lib/types").AttachmentsResponse>(`/contracts/${id}/attachments/${attachmentId}`, {
      method: "PATCH", body: JSON.stringify({ kind }),
    }),
  deleteAttachment: (id: number, attachmentId: string) =>
    apiFetch<import("@/lib/types").AttachmentsResponse>(`/contracts/${id}/attachments/${attachmentId}`, { method: "DELETE" }),
  // ---- 关键信息提炼（审批填报）----
  getKeyInfo: (id: number) =>
    apiFetch<import("@/lib/types").KeyInfoResponse>(`/contracts/${id}/key-info`),
  // ctype：接入页选定但尚未落库的合同类型，随提炼写回（类型变了后端会重算，不复用旧结果）
  computeKeyInfo: (id: number, refresh = false, ctype?: string) =>
    apiFetch<import("@/lib/types").KeyInfoResponse>(`/contracts/${id}/key-info/compute`, {
      method: "POST", body: JSON.stringify({ refresh, ...(ctype ? { ctype } : {}) }),
    }),
  updateKeyInfo: (id: number, fields: Record<string, string>, expected_version: number) =>
    apiFetch<import("@/lib/types").KeyInfoResponse>(`/contracts/${id}/key-info`, {
      method: "PUT", body: JSON.stringify({ fields, expected_version }),
    }),
  computeFinancialOpinion: (id: number, options?: import("@/lib/types").OpinionComputeOptions) =>
    apiFetch<NonNullable<import("@/lib/types").KeyInfoResponse["financial_opinion"]>>(`/contracts/${id}/financial-opinion/compute`, {
      method: "POST", body: JSON.stringify({ refresh: true, ...options }),
    }),
  getDeadlines: (id: number) =>
    apiFetch<import("@/lib/types").DeadlinesResponse>(`/contracts/${id}/deadlines`),
  listContracts: (incomplete = false) =>
    apiFetch<ContractListResponse>(`/contracts${incomplete ? "?incomplete=true" : ""}`),
  deleteContract: (contractId: number) =>
    apiFetch<{ deleted: number; deleted_review_records: number; deleted_rule_results: number; deleted_legal_risks: number }>(
      `/contracts/${contractId}`, { method: "DELETE" }),
  batchDeleteContracts: (contractIds: number[]) =>
    apiFetch<{ deleted: number[]; skipped: { contract_id: number; reason: string }[] }>(
      "/contracts/batch-delete", { method: "POST", body: JSON.stringify({ contract_ids: contractIds }) }),
  getReview: (id: number) => apiFetch<Record<string, any>>(`/review/${id}`),
  runReview: (contractId: number, body: { depth: string; relation?: string | null }) =>
    apiFetch<ReviewResult>(`/review/${contractId}`, { method: "POST", body: JSON.stringify(body) }),
  runReviewInternal: (id: number, body: { depth: string; relation?: string | null; ctype?: string | null; force?: boolean }) =>
    apiFetch<InternalStepResult>(`/review/${id}/internal`, { method: "POST", body: JSON.stringify(body) }),
  runReviewLegal: (id: number, body: { depth: string; relation?: string | null; review_id?: number | null; ctype?: string | null; force?: boolean }) =>
    apiFetch<LegalStepResult>(`/review/${id}/legal`, { method: "POST", body: JSON.stringify(body) }),
  // SPEC-19 对抗复核：对已完成常法步的审查记录跑 挑战者质疑+漏报猎人+代码仲裁（幂等，重跑覆盖旧裁决）。
  runAdversarial: (reviewId: number) =>
    apiFetch<AdversarialResult>(`/review/${reviewId}/adversarial`, { method: "POST", body: "{}" }),
  listReviews: (filters: ReviewListFilters = {}) => {
    const qs = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    });
    const s = qs.toString();
    return apiFetch<ReviewListResponse>(`/reviews${s ? `?${s}` : ""}`);
  },
  deleteReview: (reviewId: number) =>
    apiFetch<{ deleted: number; deleted_rule_results: number; deleted_legal_risks: number }>(
      `/reviews/${reviewId}`, { method: "DELETE" }),
  batchDeleteReviews: (reviewIds: number[]) =>
    apiFetch<{ deleted: number[]; skipped: { review_id: number; reason: string }[] }>(
      "/reviews/batch-delete", { method: "POST", body: JSON.stringify({ review_ids: reviewIds }) }),
  copilot: (body: Record<string, unknown>) =>
    apiFetch<CopilotReply>("/copilot", { method: "POST", body: JSON.stringify(body) }),
  draft: (body: Record<string, unknown>) =>
    apiFetch<DraftReply>("/draft", { method: "POST", body: JSON.stringify(body) }),
  // 起草页「红线与注意点」：按合同类型从规则库纯代码聚合（GET 只读、零 LLM）
  getDraftRedlines: (params: { ctype: string; relation?: string | null; scenario?: string | null }) => {
    const s = new URLSearchParams({ ctype: params.ctype });
    if (params.relation) s.set("relation", params.relation);
    if (params.scenario) s.set("scenario", params.scenario);
    return apiFetch<import("@/lib/types").DraftRedlinesResponse>(`/draft/redlines?${s}`);
  },
  parseFile: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<ParseResult>("/contracts/parse", { method: "POST", body: form });
  },
  gateStandard: () => apiFetch<GateStandard>("/eval/gate-standard"),
  runEval: (baselineRunId?: number) =>
    apiFetch<EvalRunResponse>(`/eval/run${baselineRunId ? `?baseline_run_id=${baselineRunId}` : ""}`, { method: "POST" }),
  // 系统设置只读（2026-09-02 起）：provider / 开关只认后端环境变量，改值走 deploy 仓 env-secret.yaml。
  getProviders: () => apiFetch<{ providers: ProviderInfo[] }>("/settings/providers"),
  testProvider: (tier: string) =>
    apiFetch<ProviderTestResult>(`/settings/providers/${tier}/test`, { method: "POST" }),
  // 覆盖一档：没送的字段不动，送 null 的清掉覆盖回落环境变量（api_key 因此可以安全省略）。
  patchProvider: (tier: string, patch: ProviderPatch, expected_version: number) =>
    apiFetch<ProviderInfo>(`/settings/providers/${tier}`, { method: "PATCH", body: JSON.stringify({ ...patch, expected_version }) }),
  getAppSettings: () => apiFetch<AppSettings>("/settings/app"),
  putAppSettings: (patch: AppSettingsPatch, expected_versions: Record<string, number>) =>
    apiFetch<AppSettings>("/settings/app", { method: "PUT", body: JSON.stringify({ ...patch, expected_versions }) }),
  // 友空间审批单模板 → 合同类型对照（管理员）；写操作都回最新全表。
  listFormCtypes: () => apiFetch<FormCtypeRow[]>("/settings/form-ctypes"),
  putFormCtype: (pk_bo: string, form_name: string, ctype: string) =>
    apiFetch<FormCtypeRow[]>(`/settings/form-ctypes/${encodeURIComponent(pk_bo)}`,
      { method: "PUT", body: JSON.stringify({ form_name, ctype }) }),
  deleteFormCtype: (pk_bo: string) =>
    apiFetch<FormCtypeRow[]>(`/settings/form-ctypes/${encodeURIComponent(pk_bo)}`, { method: "DELETE" }),
  listFormFields: () => apiFetch<import("@/lib/types").FormFieldView>("/settings/form-fields"),
  putFormField: (column_code: string, field_name: string, role: string, match_value?: string) =>
    apiFetch<import("@/lib/types").FormFieldView>(`/settings/form-fields/${encodeURIComponent(column_code)}`,
      { method: "PUT", body: JSON.stringify({ field_name, role, ...(match_value ? { match_value } : {}) }) }),
  deleteFormField: (column_code: string) =>
    apiFetch<import("@/lib/types").FormFieldView>(`/settings/form-fields/${encodeURIComponent(column_code)}`,
      { method: "DELETE" }),
  dashboardStats: (period: "month" | "quarter" | "year" = "month") =>
    apiFetch<DashboardStats>(`/dashboard/stats?period=${period}`),
  dashboardTodo: (limit = 8) => apiFetch<DashboardTodo>(`/dashboard/todo?limit=${limit}`),
  // 上线准备（决策层 only；业务角色 403，前端仅 isDecision 才调用）
  dashboardReadiness: () => apiFetch<DashboardReadiness>("/dashboard/readiness"),
  exportDraftDocx: async (body: { draft_text: string; title?: string; changes?: string[]; open_items?: string[] }) => {
    const token = useAuthStore.getState().token;
    const res = await tracedFetch(`${BASE}/draft/export.docx`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify(body),
    });
    if (res.status === 401) onUnauthorized();
    if (!res.ok) throw new ApiError(res.status, await res.text());
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") ?? "";
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    const fname = m ? decodeURIComponent(m[1]) : `${body.title || "合同修订版"}.docx`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = fname; document.body.appendChild(a); a.click(); a.remove();
    URL.revokeObjectURL(url);
  },
  downloadRedline: async (reviewId: number) => {
    const token = useAuthStore.getState().token;
    const res = await tracedFetch(`${BASE}/review/${reviewId}/export.docx`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (res.status === 401) onUnauthorized();
    if (!res.ok) throw new ApiError(res.status, await res.text());
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") ?? "";
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    const fname = m ? decodeURIComponent(m[1]) : `redline-${reviewId}.docx`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },
  downloadEvidencePack: async (reviewId: number) => {
    const token = useAuthStore.getState().token;
    const res = await tracedFetch(`${BASE}/reviews/${reviewId}/evidence-pack.docx`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (res.status === 401) onUnauthorized();
    if (!res.ok) throw new ApiError(res.status, await res.text());
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") ?? "";
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    const fname = m ? decodeURIComponent(m[1]) : `evidence-pack-${reviewId}.docx`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },
  downloadAuditLog: async () => {
    const token = useAuthStore.getState().token;
    const res = await tracedFetch(`${BASE}/audit/export.csv`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (res.status === 401) useAuthStore.getState().logout();
    if (!res.ok) throw new ApiError(res.status, await res.text());
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") ?? "";
    const m = /filename\*=UTF-8''([^;]+)/i.exec(cd);
    const fname = m ? decodeURIComponent(m[1]) : `audit-log.csv`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = fname; document.body.appendChild(a); a.click(); a.remove();
    URL.revokeObjectURL(url);
  },
  downloadDeadlinesIcs: async (contractId: number) => {
    const token = useAuthStore.getState().token;
    const res = await tracedFetch(`${BASE}/contracts/${contractId}/deadlines.ics`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (res.status === 401) onUnauthorized();
    if (!res.ok) throw new ApiError(res.status, await res.text());
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `deadlines-${contractId}.ics`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  /* ---- 账户管理（仅管理员；后端 require_role(ADMIN)，非管理员 403）---- */
  listUsers: () => apiFetch<UserAccount[]>("/users"),
  createUser: (body: { name: string; password: string; role: string }) =>
    apiFetch<UserAccount>("/users", { method: "POST", body: JSON.stringify(body) }),
  updateUser: (id: number, body: { role?: string; password?: string }) =>
    apiFetch<UserAccount>(`/users/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteUser: (id: number) => apiFetch<void>(`/users/${id}`, { method: "DELETE" }),
};
