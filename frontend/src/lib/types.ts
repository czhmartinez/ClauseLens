export type RuleStatus = "通过" | "违反" | "需确认" | "不适用";

export interface CheckRow {
  项: string;
  左值: number;
  右值: number;
  差额: number;
  通过: boolean;
}

export interface InternalRule {
  rule_id: string;
  name: string;
  status: RuleStatus;
  severity: string;
  judge_method: string;
  evidence?: string | null;
  reason?: string | null;
  remediation?: string | null;
  detail?: { checks?: CheckRow[]; missing?: Record<string, string[]>; [k: string]: unknown } | null;
  condition?: string | null;     // 规则原文（rule.condition）：用于"内规依据：XXX 第N条 — 原文…"展示
  has_position?: boolean;        // 立场标记（反馈 8 步骤3）：standard_position 非空 → 可「按公司立场生成建议稿」
}

export interface GateItemRef {
  rule_id: string;
  rule_name?: string;
  severity?: string;
  reason?: string | null;
}

export interface GateDict {
  status: string;
  blocking: boolean;
  violations: (string | GateItemRef)[];
  confirms: (string | GateItemRef)[];
  high_violations: (string | GateItemRef)[];
}

export interface LawCitation {
  url: string;
  title?: string | null;
}

// 参考判例（元典检索，附加信息）。**非 grounding 依据**——法条才是；仅帮法务理解司法实践倾向。
export interface RefCase {
  case_number: string;
  title?: string;
  court?: string;
  case_category?: string;       // 案件类别
  cause?: string;               // 案由
  doc_type?: string;            // 文书种类
  judgment_date?: string;       // 裁判日期
  summary?: string;             // 摘要/裁判要旨
  source_url?: string;
  authoritative?: boolean;      // 是否权威案例库（典型/参考案例）
}

export interface LegalRisk {
  level: string;
  category?: string;                // 风险分类六维度（2.2）：liability|termination|payment|ip|governing_law|other
  clause_ref?: string | null;
  problematic_text?: string | null;
  issue?: string | null;
  legal_basis?: string | null;
  basis_chunk_id?: number | null;
  basis_source?: string | null;
  web_citations?: LawCitation[];        // 联网检索到的法条官方来源（每条 risk 独立引用）
  suggestion?: string | null;
  revised_text?: string | null;
  confidence?: number | null;
  grounded: boolean;
  needs_human_review: boolean;
  basis_origin?: "model" | "derived" | null;   // 依据来源：模型自选 / 系统按议题匹配（须法务复核）
  // 对抗复核（SPEC-19）：挑战者裁决（confirmed|downgraded|refuted|disputed）+ 理由 + 来源。
  // 裁决只标注不删除；disputed=高危被质疑待法务裁决；adv_origin="hunter"=漏报猎人补漏发现。
  adv_verdict?: "confirmed" | "downgraded" | "refuted" | "disputed" | null;
  adv_reason?: string | null;
  adv_origin?: string | null;
}

export type GroundingMode = "library_hit" | "web_search" | "ungrounded" | "blocked";

// SPEC-19 对抗复核响应（POST /review/{id}/adversarial）。
// risks 来自落库行（同冷加载口径，grounded/needs_human_review 由前端按 grounding 字段反推补齐）。
export interface AdversarialResult {
  review_id: number;
  legal: { overall_risk: string; risks: LegalRisk[] };
  adv: {
    challenged: number;      // 本轮挑战的条数（高>中>低优先，封顶 adversarial_max_findings）
    confirmed: number;       // 对抗确认
    downgraded: number;      // 对抗降级（中/低危实降，原级别记 adv_reason）
    refuted: number;         // 对抗驳回（中/低危，折叠保留可查）
    disputed: number;        // 有争议·待法务裁决（高危被质疑，不降级不隐藏）
    hunter_added: number;    // 漏报猎人补漏条数
    degraded: number;        // 挑战者调用失败条数（这些发现保持原样）
    unchallenged: number;    // 超出封顶未挑战的条数
    hetero: boolean;         // 是否异构执行（挑战者/猎人与主审不同源）；false=同构回退
    hetero_model?: string | null;  // 异构端点标识（档位/模型）；同构为 null
    note?: string | null;    // 同构回退等原因说明（如涉密+外部异构被红线2 拦下）
    duration_ms: number;
  };
  duration_ms: number;
}

// 跨条款对账提示（纯代码、不计入门槛）：数量 / 生效 / 附件口径前后不一致的线索，evidences 为原文摘录
export interface CrossClauseEvidence { text: string; start: number; end: number }
export interface CrossClauseHint {
  kind: "quantity" | "effective" | "attachment";
  title: string;
  detail: string;
  evidences: CrossClauseEvidence[];
}

export interface LegalResult {
  overall_risk: string;
  risks: LegalRisk[];
  foreign_law: boolean;
  abstained: boolean;
  notes: string[];
  grounding_mode?: GroundingMode;       // 整次常法审查的依据来源（库内/联网/未引用/红线2 阻断）
  legal_reviewed?: boolean;             // 冷加载诚实信号：常法是否已审（false=显示「待常法审查」）
  ref_cases?: RefCase[];                // 参考判例（附加信息，非 grounding 依据）
}

export interface ReviewResult {
  review_id: number;
  matched_category: string | null;
  gate: GateDict | null;
  internal: InternalRule[];
  legal: LegalResult;
  company_verify?: CompanyVerifyResult | null;  // 主体真实性核验（顾问层；仅本次审查实时带出，历史冷加载不 Persist）
  // 签约背景软化快照（反馈 4，实时路径）：当次因背景降级的条目；软化不落库，冷加载无此数据。
  context_applied?: { rule_id: string | null; name: string; from: string; to: string; context_text: string }[];
  deviation?: DeviationReport | null;          // 制式合同偏离报告（实时路径带出；非标 null）
  ctype_warning?: string | null;               // 合同类型与我方买卖方向冲突 / 集团内部关联交易提示（只提示不改类型）
  cross_clause_hints?: CrossClauseHint[];      // 跨条款对账提示（不计门槛）
  template_snapshot?: TemplateSnapshot | null; // 历史冷加载的偏离快照（normalize 自 ReviewRecord）
  meta: {
    depth: string;
    sensitivity: string;
    route: string;
    exclude_dims: string[];
    nonoverlap_warnings: string[];
    adversarial_enabled?: boolean;   // SPEC-19：对抗复核开关（后端透出，控制「对抗复核」入口显隐）
  };
}

// ---- 主体真实性核验（顾问层，天眼查工商信息；不参与判定/不影响 gate）----
export interface CompanyVerifyInfo {
  queried: boolean;                    // 是否真正发起了工商查询
  verified: boolean;                   // 主体信息一致、登记状态正常且相关查询完整
  company_name: string | null;         // 工商登记公司名
  credit_code: string | null;          // 工商登记信用代码
  legal_person: string | null;         // 工商登记法人
  registration_status: string | null;  // 登记状态原文（存续/注销/吊销…）
  abnormal_list: string[];             // 经营异常名录
  warnings: string[];                  // 核验警示（状态异常/法人不一致/异常名录）
  note: string;                        // 状态说明（未配置/查询失败/查无结果）
}

export interface CompanyVerifyResult {
  enabled: boolean;
  note: string;
  roles: string[];                     // parties[i] 对应主体角色（甲方/乙方…）
  parties: CompanyVerifyInfo[];
}

export interface ReuseMeta {
  review_id: number;
  created_by: string | null;   // 原审查发起人
  depth: string | null;        // 原审查深度（初筛/专家）
  created_at: string | null;
  duration_ms?: number | null;
}

export interface InternalStepResult {
  review_id?: number;          // 分步内规已落库返回的记录 id（串到常法步 + 历史）
  matched_category: string | null;
  gate: GateDict | null;
  internal: InternalRule[];
  company_verify?: CompanyVerifyResult | null;  // 主体真实性核验（顾问层；开关关→null/undefined）
  duration_ms?: number;        // 内规审查用时（接入页流程「用时」展示）
  // 签约背景软化快照（反馈 4）：当次因背景降级的条目（软化不落库，冷加载显示原始判定）。
  context_applied?: { rule_id: string | null; name: string; from: string; to: string; context_text: string }[];
  deviation?: DeviationReport | null;   // 制式合同偏离报告（None=非标）
  template_note?: string | null;        // 模板停用/不存在时的诚实提示（按非标全量审查）
  ctype_warning?: string | null;        // 合同类型与我方买卖方向冲突 / 集团内部关联交易提示（只提示不改类型）
  cross_clause_hints?: CrossClauseHint[];  // 跨条款对账提示（不计门槛）
  // 复用：该合同已有结论且输入未变，本次未重跑（多审批人看到同一份结果）
  reused?: boolean;
  reused_from?: ReuseMeta;
}

// ---- 制式合同模板库 ----
export interface ContractTemplate {
  id: number;
  code: string;                // 友空间字典键（精准匹配用）
  name: string;
  ctype: string | null;
  version: string;
  is_active: boolean;
  created_by: string | null;
  n_chars: number;
  preview: string;
  full_text?: string;          // 详情接口才带
}

// 制式合同偏离报告（后端 template_deviation.to_dict + template 标识）
export interface DeviationReport {
  n_same: number;              // 未变条款（预置内容，免审）
  n_fill: number;              // 填空条款（占位符被填值，免审；值由确定性执行器勾稽）
  n_modified: number;          // 实质修改（已全量审查）
  n_added: number;             // 新增条款（已全量审查）
  n_deleted: number;           // 删除模板条款（告警）
  consistency_ratio: number;
  zero_substantive: boolean;   // 零实质偏离 → 预置内容免审
  low_consistency: boolean;    // 声明模板与内容明显不符（已全量审查）
  fill_items: { template: string; contract: string }[];
  deviation_clauses: { kind: string; template: string; contract: string }[];
  deleted_clauses: string[];
  template?: { code: string; name: string; version: string } | null;
}

// ReviewRecord.template_snapshot（历史冷加载：只统计+模板标识，无条款列表）
export interface TemplateSnapshot {
  code: string; name: string; version: string;
  n_same: number; n_fill: number; n_modified: number; n_added: number; n_deleted: number;
  consistency_ratio: number; zero_substantive: boolean; low_consistency: boolean;
  deleted_clauses?: string[];    // 2026-11-20 起随审查记录保存；更早的记录没有
}

// ---- 审查历史（§7 持久化 / GET /reviews）----
export interface ReviewListItem {
  review_id: number;
  contract_id: number;
  filename: string | null;
  ctype: string | null;
  sensitivity: string;
  depth: string;
  gate_status: string | null;
  route: string | null;          // 审查走的分级路由（合规证据：涉密→合规端点）
  amount: number | null;         // 价税合计（extracted_facts.amounts.gross_amount，未识别=null）
  created_by: string | null;
  created_at: string | null;
}

export interface ReviewListResponse {
  items: ReviewListItem[];
  total: number;
  page: number;
  size: number;
}

// ---- 合同会话列表（断点续审 / GET /contracts）----
export interface ContractSession {
  contract_id: number;
  filename: string | null;
  ctype: string | null;
  sensitivity: string;
  stage: "解析" | "内规" | "常法";   // 已完成的阶段
  review_id: number | null;           // 已有 ReviewRecord 时（内规/常法阶段）
  created_at: string | null;
}

export interface ContractListResponse {
  items: ContractSession[];
}

export interface ReviewListFilters {
  page?: number;
  size?: number;
  ctype?: string;
  gate?: string;
  sensitivity?: string;
  q?: string;
  date_from?: string;
  date_to?: string;
}

export interface LegalStepResult {
  review_id?: number | null;   // /legal 回传内规落库 id；一键审查 legal_result 同字段（类型未匹配时为 null）
  legal: LegalResult;
  meta: { route: string; adversarial_enabled?: boolean };   // SPEC-19：对抗复核开关透出
  duration_ms?: number;        // 常法审查用时（接入页流程「用时」展示）
  reused?: boolean;            // 复用已有常法结论（未重跑）
  reused_from?: ReuseMeta;
}

export interface FactsParty {
  role: string | null;
  name: string | null;
  tax_id: string | null;
  legal_rep: string | null;
}

export interface FactsAmounts {
  unit_price: number | null;
  qty: number | null;
  net_amount: number | null;
  tax_amount: number | null;
  gross_amount: number | null;
  tax_rate: number | null;
  has_rate_adjust_clause?: boolean;
  source?: string | null;
}

export interface FactsCopies {
  total_copies: number | null;
  party_copies: string | null;
  has_signature_clause?: boolean;
  has_supplement_clause?: boolean;
}

export interface TextRepair {
  original: string;            // 原文连续片段（exact 出自全文）
  corrected: string;           // 修复后片段
  reason?: string | null;
  kind: string;                // ocr_typo | typo | number | date | other
  applied: boolean;            // true=已应用进 cleaned_text；false=待确认/驳回
}

export interface FactsSummary {
  parties: FactsParty[];
  amounts: FactsAmounts | null;
  sign_date: string | null;
  expire_date: string | null;
  copies: FactsCopies | null;
  deposit_ratio: number | null;
  ocr_texts?: string[];            // 导入 docx 图片 OCR 文本（RapidOCR/PP-OCR 本地）·仅供人工核对（红线1 不参与判定）
  text_repairs?: TextRepair[];     // 文本修复（AI 修复 OCR/错别字）：数字/日期类默认待确认，人工采纳后才应用
  cleaned?: boolean;               // 修复后全文是否已生效（全文太大摘要不带，审查链路服务端自取）
  ocr_truncated?: boolean;         // 扫描件页数超出 OCR 上限：只识别了前若干页，后续页需人工核对原件
  ocr_total_pages?: number | null; // 扫描件总页数（ocr_truncated 为 true 时用于告警文案）
}

/** 制式认定信号：任一信号只触发与范本比对，免不免审仍由比对结果决定。 */
export interface StandardSignals {
  watermark: {
    checked: boolean; found: boolean; reference: string | null; score: number;
    method: string | null; has_watermark_object: boolean; note: string | null;
  } | null;
  form_flag: { value: "是" | "否"; field: string } | null;
  manual: boolean;
  template_auto: { matched: boolean; by: string | null; reason: string; template?: { code: string; name: string } } | null;
  notes: string[];
}

/** /templates/watermarks —— 登记的制式水印图案。 */
export interface WatermarkRow {
  id: number;
  name: string;
  created_by: string | null;
  created_at: string | null;
  preview: string;     // data:image/png;base64,…（图案形状画在白底上）
}

export interface ContractOut {
  id: number;
  filename: string | null;
  ctype: string | null;
  sensitivity: string;
  n_clauses: number;
  n_parties: number;
  has_amounts: boolean;
  notes: string[];
  facts?: FactsSummary | null;     // 解析内容预览的要素摘要（主体/价税/日期/份数/保证金）
  original_html?: string | null;   // 粘贴 Word 的 sanitize 后 HTML（保留表格结构）；审查/修订页右栏渲染
  suggested_ctype?: string | null;         // 方案A：未指定类型时 LLM 推荐的类型（供确认，不替人拍板）
  suggested_ctype_reason?: string | null;  // 推荐理由
  template_id?: number | null;             // 制式合同模板标记（None=非标）
  standard_signals?: StandardSignals | null; // 制式认定信号（水印、表单「是否使用范本」、自动选范本）
  ctype_warning?: string | null;           // 当前合同类型与我方买卖方向冲突 / 集团内部关联交易提示（只提示不改类型）
  suggested_ctype_warning?: string | null; // AI 建议类型与我方买卖方向冲突的提示
  sensitivity_warning?: string | null;     // 敏感度误标兜底提示（密级信号强于所选档位时后端给出）
  biz_key?: string | null;                 // 合同编号 / 友空间单据号（识别同一份合同）
  duplicate?: DuplicateHit | null;         // 已审查过的同一份合同（未命中为 null）
}

// 同一份合同识别结果（backend services/contract_dedupe）
export interface DuplicateHit {
  kind: "same_version" | "new_version" | "same_content";  // 同编号同内容 / 同编号新修订版 / 无编号但内容一致
  matched_by: "biz_key" | "content";
  contract_id: number;
  filename: string | null;
  biz_key: string | null;
  review_id: number;
  reviewed_at: string | null;
  reviewed_by: string | null;
  gate_status: string | null;
  differences: string[];   // 不建议复用的原因（敏感度/类型/模板不同、规则库已更新）
  reusable: boolean;
}

export interface Category {
  id: string;
  name: string;
  enabled: boolean;
  version: string;
}

export interface CopilotCitation {
  kind: string;          // rule | law
  ref: string;
  name?: string | null;
  detail?: string | null;
}

export interface CopilotReply {
  session_id?: number;
  action: string;
  content: string;
  citations: CopilotCitation[];
  disclaimers: string[];
  needs_human_review: boolean;
  revised?: string | null;      // 改写后的条款文本（用于「应用到起草」精确替换）
  rationale?: string | null;    // 改写理由
  model?: string | null;
  route?: string | null;
}

// ---- 常法库管理（E.2 产品决策 2026-06-27）----
export interface LawLibraryItem {
  file: string;                    // 文件名
  law_name: string;                // META.law_name 或文件 stem
  article_count: number;           // 切分出的条数
  effective?: string | null;       // META.effective（施行日期）
  source?: string | null;          // META.source（官方来源）
  version?: string | null;         // META.version（版本标签）
  status?: string | null;          // META.status（如"待法务核校"）
  imported: boolean;               // 是否已入库
  imported_chunks: number;         // 已入库 chunk 数
}

export interface LawLibraryResponse {
  items: LawLibraryItem[];
  stats: { total_files: number; imported_files: number; pending_files: number };
  laws_dir: string;
}

export interface LawChunkOut {
  id: number;
  law_name: string;
  article_no: string | null;
  text: string;
  source?: string | null;
  version?: string | null;
}

export interface LawListFilters {
  law_name?: string;
  q?: string;
  page?: number;
  size?: number;
}

export interface LawListResponse {
  items: LawChunkOut[];
  total: number;
  page: number;
  size: number;
}

export interface RuleAdminOut {
  id: string;
  category_id: string;
  seq: number;
  name: string;
  judge_method: string;
  severity: string;
  owner_dept?: string | null;
  evidence_required: boolean;
  is_spine: boolean;
  needs_review: boolean;
  enabled: boolean;
  version: string;
  updated_at?: string | null;
  condition: string;
  remediation?: string | null;
  standard_position?: Record<string, unknown> | null;   // playbook 立场（P0.3）：法务归口填可协商项立场，起草贴立场
  screening_explanation?: string | null;
  legal_basis_refs?: unknown[] | null;                  // 关联法条引用（内规 → 常法依据线索）
  check_params?: Record<string, unknown> | null;
}

// 规则修改留痕（GET /rules/{rule_id}/changelog）
export interface RuleChangeLogOut {
  id: number;
  action: string;
  before?: Record<string, unknown> | null;
  after?: Record<string, unknown> | null;
  operator?: string | null;
  at: string;
}

// ---- 标准条款库（P2.1 / P-A 前端管理页）----
export interface ClauseOut {
  id: number;
  ctype?: string | null;           // 适用合同类型（null = 通用）
  category: string;
  title: string;
  body: string;
  risk_tags: string[];             // 风险标签：审查问题点命中即推荐
  source?: string | null;          // 条款来源（法务录入，红线3 不编造）
  owner_dept?: string | null;
  enabled: boolean;
  version: string;
}

export interface ClauseIn {
  ctype?: string | null;
  category: string;
  title: string;
  body: string;
  risk_tags?: string[];
  source?: string | null;
  owner_dept?: string | null;
  enabled?: boolean;
}

export interface ClauseListFilters {
  ctype?: string;
  category?: string;
  q?: string;
  enabled_only?: boolean;
  page?: number;
  size?: number;
}

export interface ClauseListResponse {
  items: ClauseOut[];
  page: number;
  size: number;
}

// ---- 合同比对（P2.2）----
export interface CompareDiff {
  kind: "added" | "deleted" | "modified" | "same" | string;
  old_text: string;
  new_text: string;
  similarity: number;
}
export interface CompareResult {
  added: number; deleted: number; modified: number; unchanged: number;
  old_count: number; new_count: number;
  diffs: CompareDiff[];
  old_label?: string | null; new_label?: string | null;
  old_ocr?: boolean; new_ocr?: boolean;
}

// ---- 审查纠错（P2.4 纠错晶体化）----
export type FeedbackKind = "false_positive" | "missed" | "wrong_fix";
export interface FeedbackIn {
  review_id: number;
  target_type: "internal_rule" | "legal_risk";
  target_key: string;
  target_name?: string | null;
  kind: FeedbackKind;
  system_output?: string | null;
  correction: string;
  comment?: string | null;
}
export interface FeedbackOut extends FeedbackIn {
  id: number;
  crystallized: boolean;
  crystallized_to?: Record<string, unknown> | null;
  created_by?: string | null;
  created_at?: string | null;
}

// ---- 修订决策留痕（修改建议页逐条采纳/驳回；采纳=正向纠错）----
export type DecisionValue = "adopt" | "reject";
export interface DecisionIn {
  review_id: number;
  target_type: "internal_rule" | "legal_risk";
  target_key: string;
  target_name?: string | null;
  decision: DecisionValue | null;   // null=重置为待定（删除留痕行）
  system_output?: string | null;
}
export interface DecisionOut {
  target_type: "internal_rule" | "legal_risk";
  target_key: string;
  decision: DecisionValue;
}

// ---- 合同起草（重构：模板+修订意见+要点 → 修订起草）----
export type DraftStance = "pro_us" | "neutral";

export interface DraftReply {
  ctype: string;
  stance: string;
  matched_category: string | null;
  draft_text: string;
  changes: string[];
  open_items: string[];
  playbook_status: string;
  playbook_used: string[];
  missing_positions: string[];
  compliance_points: string[];
  redlines_applied?: string[];
  disclaimers: string[];
  needs_human_review: boolean;
  ambiguous: boolean;
  candidates?: Record<string, string> | null;
  model?: string | null;
  route?: string | null;
}

// ---- 起草页「红线与注意点」（GET /draft/redlines：按类型从规则库纯代码聚合）----
export interface DraftRedline {
  rule_id: string;
  name: string;
  condition: string;
  severity: string;
  owner_dept: string | null;
  position: string | null;      // playbook 立场（JSON 文本）；null=立场库未填（如实标注）
  has_position: boolean;
}

export interface DraftCheckpoint {
  rule_id: string;
  name: string;
  note: string;                 // 整改/核对提示（remediation 优先，否则条件摘要）
  owner_dept: string | null;
}

export interface DraftRedlinesResponse {
  ctype: string;
  matched_category: string | null;
  ambiguous: boolean;
  candidates?: Record<string, string>;
  reason?: string;
  redlines: DraftRedline[];
  checkpoints: DraftCheckpoint[];
  positions_filled: number;
}

export interface ParseResult {
  filename: string;
  text: string;
}

// ---- 质量门槛 go/no-go（T9.4 / 看板）----
export interface GateStandardMetric {
  key: string;
  name: string;
  op: string;
  threshold: number;
  kind: "hard" | "target";
  scope?: string | null;
  rationale?: string | null;
}

export interface GateStandard {
  standard: string;
  version: string;
  decided_by?: string;
  decision_note?: string;
  grounding_refs?: string[];
  metrics: GateStandardMetric[];
}

export interface GateItem {
  key: string;
  name: string;
  op: string;
  threshold: number;
  kind: string;
  scope?: string | null;
  value: number | null;
  pass: boolean | null;       // true 达标 / false 未达 / null 待数据
  baseline: number | null;
  regressed: boolean;
  rationale?: string | null;
}

export interface GateResult {
  standard?: string | null;
  standard_version?: string | null;
  verdict: "go" | "no-go";
  reason: string;
  hard_fail: string[];
  hard_missing: string[];
  target_fail: string[];
  regressions: string[];
  items: GateItem[];
}

export interface QualityReport {
  overall: GateResult;
  by_ctype: Record<string, GateResult>;
  releasable_ctypes: string[];
  blocked_ctypes: string[];
}

export interface EvalRunResponse {
  eval_run_id: number;
  metrics: Record<string, unknown>;
  gate: unknown;
  report: QualityReport | null;
}

// ---- 系统设置 · LLM provider（只读 + 探活；值只来自后端环境变量，2026-09-02 起无页面热改）----
export interface ProviderInfo {
  tier: string;            // local | domestic | frontier
  label: string;
  name: string;
  base_url: string;
  model: string;
  api_style: string;       // chat | responses
  is_external: boolean;
  enabled: boolean;        // 停用某档（一般国内降级/敏感档报错）
  timeout_seconds: number;
  max_retries: number;
  has_key: boolean;
  key_hint: string;        // 脱敏（如 ****ab12）
  no_cache: boolean;       // 经网关时绕开响应缓存
  use_gateway_key: boolean;  // key 按登录用户从 AI 网关取，配置里那把不参与
  overridden: string[];    // 哪几项来自覆盖表（其余仍是环境变量）
  locked_external: boolean;  // local 档 is_external 锁死（红线2）
  version: number;
}

/** 覆盖一档：没送的字段不动，送 null 的字段清掉覆盖、回落环境变量。 */
export interface ProviderPatch {
  base_url?: string | null;
  model?: string | null;
  api_key?: string | null;
  api_style?: string | null;
  timeout_seconds?: number | null;
  max_retries?: number | null;
  no_cache?: boolean | null;
  enabled?: boolean | null;
  use_gateway_key?: boolean | null;
}

export interface ProviderTestResult {
  ok: boolean;
  tier: string;
  model?: string;
  base_url?: string;
  api_style?: string;
  how?: string;        // 用什么探的（GET /models；只有没有目录口的端点才退回一条极短 chat）
  detail: string;
}

export interface AgentCircuit {
  state: string;                 // closed | open | half_open
  window_calls: number;
  window_failures: number;
  consecutive_failures: number;
  trip_total: number;
  thresholds: { consecutive_failures: number; failure_rate: number; min_calls: number; recovery_seconds: number };
}

export interface AppSettings {   // 环境变量是默认值，管理员在本页改的存 app_setting 表
  legacy_upstream_adapter_enabled?: boolean;
  overridden?: string[];         // 哪几个键是界面上改过的（其余来自环境变量）
  overridable?: string[];        // 后端认可改的键（compliant_tier 不在其中——红线2 信任锚）
  versions: Record<string, number>;
  // 红线2 的那颗螺丝：涉密/海外敏感/含商业秘密发去哪一档，只由 COMPLIANT_TIER 决定
  compliant_tier?: string;                    // local | domestic | frontier
  compliant_endpoint?: {
    name: string; base_url: string; model: string;
    is_external: boolean; enabled: boolean; has_key: boolean;
  };
  agent_mode: string;            // off | openai_sdk | claude_sdk
  agent_internal?: boolean;      // 内规 LLM 判定走 agent 编排（默认关=直连，无工具编排纯增延迟）
  agent_legal?: boolean;         // 常法 LLM 判定走 agent 编排（默认关=直连，工具引用无法并入 grounding 纯增延迟）
  law_search_enabled: boolean;
  pkulaw_enabled?: boolean;      // 北大法宝 MCP（法规语义检索+判例检索；经 AI 网关调用）
  pkulaw_via_gateway?: boolean;  // 是否有档位勾了「经 AI 网关取 key」（只读，前端据此提示）
  ocr_enabled: boolean;          // 导入 docx 图片 OCR（RapidOCR/PP-OCR 本地）
  text_repair_enabled?: boolean;  // 文本修复（内容解析扩充：AI 修复 OCR/错别字；数字/日期类默认待人工确认）
  text_restructure_enabled?: boolean;  // 正文重构（PDF 版式打散 → LLM 还原顺序/断句，不改字）
  case_search_enabled: boolean;  // 判例检索（元典，参考判例·非 grounding 依据）
  agent_circuit?: AgentCircuit | null;   // P-B：agent 熔断状态（off 时为 null）
  adversarial_review?: boolean;   // 多智能体对抗复核（SPEC-19，默认关）
  company_verify_enabled?: boolean;  // 主体真实性核验（顾问层）
  multimodal_enabled?: boolean;      // 扫描件版式 VLM 理解（默认关）
  semantic_gate_enabled?: boolean;  // L2 语义闸（接入时灰色地带本地嵌入判别，仅升档提示不改判）
  ner_enabled?: boolean;          // L1 本地 NER（all_external 脱敏档补裸实体召回：人名/机构/地名）
  ner_model_download?: boolean;   // L1 NER 模型下载（默认关=只用已缓存不下载，开才首次下载）
  group_entity_keywords?: string[];  // 集团主体名录：主体名含任一关键字即视为我方集团主体
  // 功能可见性三档开关（all=全员 / staff=仅内部岗 / off=关闭）
  features?: Record<string, { state: "all" | "staff" | "off"; label: string; desc: string }>;
  feature_states?: string[];
  feature_state_label?: Record<string, string>;
  agent_modes: string[];
  agent_mode_label: Record<string, string>;
}

/** GET/PUT/DELETE /settings/form-ctypes —— 友空间审批单模板 → 合同类型对照。 */
export interface FormCtypeRow {
  pk_bo: string;
  form_name: string;
  ctype: string;
  updated_by: string | null;
  updated_at: string | null;
}

/** GET/PUT/DELETE /settings/form-fields —— 友空间表单字段编码 → 三方对齐用途。 */
export interface FormFieldRow {
  column_code: string;
  field_name: string;
  role: string;
  match_value: string | null;   // 是否类用途：表示「是」的存储值（下拉框存选项编码）
  updated_by: string | null;
  updated_at: string | null;
}
export interface FormFieldView {
  roles: { key: string; rule: string; label: string; flag: boolean }[];   // flag=是否类用途，需填「是」的取值
  items: FormFieldRow[];
}

/** PUT /settings/app —— 只送要改的键（未送的不动）。 */
export interface AppSettingsPatch {
  agent_mode?: string;
  agent_internal?: boolean;
  agent_legal?: boolean;
  law_search_enabled?: boolean;
  pkulaw_enabled?: boolean;
  ocr_enabled?: boolean;
  text_repair_enabled?: boolean;
  text_restructure_enabled?: boolean;
  case_search_enabled?: boolean;
  adversarial_review?: boolean;
  company_verify_enabled?: boolean;
  multimodal_enabled?: boolean;
  semantic_gate_enabled?: boolean;
  ner_enabled?: boolean;
  ner_model_download?: boolean;
  group_entity_keywords?: string[];
  feature_draft?: "all" | "staff" | "off";
  feature_compare?: "all" | "staff" | "off";
  feature_key_info?: "all" | "staff" | "off";
  feature_revision?: "all" | "staff" | "off";
  feature_copilot?: "all" | "staff" | "off";
}

/** GET /features：功能可见性开关（登录即可读）。 */
export interface FeatureFlagsResponse {
  features: Record<string, "all" | "staff" | "off">;
}

// ---- 首页驾驶舱（GET /dashboard/stats · /dashboard/todo）----
export interface DashboardKpi {
  total_all: number;
  period_total: number;
  high_risk_intercepted: number;
  high_risk_rate: number | null;
  avg_duration_ms: number | null;
  classified_total: number;
  classified_local: number;
  classified_local_rate: number | null;
  period_amount_sum: number | null;   // 期间已审查合同价税合计（gross_amount 聚合）
  period_amount_count: number;        // 期间有金额识别的合同数
}

export interface DashboardStats {
  scope: "global" | "self";
  period: "month" | "quarter" | "year";
  kpi: DashboardKpi;
  trend: { week: string; count: number }[];
  risk_levels: { 高: number; 中: number; 低: number };
  gate: { 通过: number; 通过但需确认: number; 未通过: number };
  dept_violations: { owner_dept: string; count: number }[];
}

export interface DashboardBrief {
  review_id: number;
  contract_id: number;
  filename: string | null;
  ctype: string | null;
  sensitivity: string;
  gate_status: string | null;
  high_count: number;
  created_at: string | null;
}

export interface DashboardTodo {
  scope: "global" | "self";
  todo: DashboardBrief[];
  recent_high: DashboardBrief[];
}

// ---- 关键信息提炼（审批填报 / GET·PUT /contracts/{id}/key-info）----
export type KeyInfoSource = "regex" | "llm" | "manual" | "none";

export interface KeyInfoField {
  key: string;
  label: string;
  value: string;
  source: KeyInfoSource;   // regex=系统抽取 · llm=AI 补抽·待核对 · manual=人工修订 · none=未识别
  missing: boolean;
}

export interface KeyInfoMeta {
  ctype: string | null;
  family?: string;
  llm_used: boolean;
  note: string;
  duration_ms?: number | null;   // 上次提炼真实用时（持久化在后端 key_info_meta）
  workflow_duration_ms?: number | null;
  version: number;
}

// ---- 附件核对（合同 vs 结算单/价格清单，纯代码比对）----
export type AttachmentCheckStatus = "一致" | "不一致" | "需确认";
export type AttachmentStatus = "核对一致" | "存在不一致" | "需人工确认" | "仅存档" | "解析失败";

export interface AttachmentCheck {
  key: string;
  label: string;
  contract: string | null;
  attachment: string | null;
  status: AttachmentCheckStatus;
  detail: string;
  evidence?: string;
  sources?: [string, string][];            // 原文出处：[出处（合同 / 附件）, 位置]
  subject?: string;                        // 定标物料名称：同一物料的名称、规格、数量、单价归为一项
  line_no?: string;                        // 合同标的物第几项：这条属于「标的物核对」里的那一项
}

export interface AwardPlace {
  attachment_id: string | null;
  filename: string;
  row: string;                             // 定标单自己的行号（「行号 7」），没有行号列时是表格位置
}

/* 多份结算单累计对合同总额。 */
export interface SettlementCheck {
  status: AttachmentCheckStatus;
  basis: string;                           // 金额口径：含税金额 / 不含税金额
  total: AttachmentCheck;
  files: { attachment_id: string | null; filename: string; amount: string | null }[];
}

/* 合同标的物对全部定标单：以合同标的物为主逐项列出，每项带对应的附件位置。 */
export interface AwardCheck {
  status: AttachmentCheckStatus;
  notice: string | null;                   // 合同没有可核对的标的物明细
  lines: {
    no: string;                            // 合同标的物序号
    subject: string;
    quantity: string | null;               // 合同的数量（带单位）
    unit_price: string | null;             // 合同的含税单价
    status: AttachmentCheckStatus;
    places: AwardPlace[];                  // 空 = 哪份定标单都没有；多个 = 同名多行分不出对应关系
    checks: AttachmentCheck[];
  }[];
  unlisted: (AttachmentCheck & { place: AwardPlace })[];   // 属于本合同买卖双方、合同标的物未列明的定标行
  total: AttachmentCheck;                  // 各定标单属于本合同的行合计，对合同含税总额
  files: { attachment_id: string | null; filename: string; amount: string | null }[];
}

export interface AttachmentItem {
  id: string;
  filename: string;
  size: number | null;
  kind: string;
  kind_label: string;
  reviewed: boolean;                       // false = 仅存档，不参与比对
  kind_source: "filename" | "content" | "manual" | "none" | null;
  kind_reason: string | null;
  uploaded_by: string | null;
  uploaded_at: string | null;
  parse: {
    status: "ok" | "failed";
    error?: string | null;
    source?: string;
    pages?: number | null;
    parsed_pages?: number | null;
    truncated?: boolean;
    ocr?: boolean;
    chars?: number;
  };
  facts: {
    gross_amount: number | null;
    net_amount: number | null;
    tax_amount: number | null;
    tax_rate: number | null;
    unit_price: number | null;
    qty: number | null;
    currency: string | null;
    detail: { column: string; detail_sum: number; total: number; rows: number } | null;
  };
  checks: AttachmentCheck[];
  status: AttachmentStatus;
  excerpt: string;
}

/** 表单 · 合同 · 附件三方对齐（对比规则 ①②④⑤⑥）：每条规则各方取值并排，value=null 表示该方未取到。 */
export interface FormAlignmentParty {
  side: "表单" | "合同" | "附件";
  source: string;
  value: string | null;
}
export interface FormAlignmentRow {
  rule: string;
  key: string;
  label: string;
  parties: FormAlignmentParty[];
  status: AttachmentCheck["status"];
  detail: string;
}
export interface FormAlignment {
  status: AttachmentCheck["status"];
  rows: FormAlignmentRow[];
}

export interface AttachmentsResponse {
  contract_id: number;
  import_warnings?: string[];
  items: AttachmentItem[];
  summary: Record<AttachmentStatus, number>;
  award_check: AwardCheck | null;          // 没有解析成功的定标单时为 null
  settlement_check: SettlementCheck | null; // 结算单少于两份时为 null
  form_alignment: FormAlignment | null;     // 不是从友空间表单接入的合同为 null
  kinds: { key: string; label: string; review: boolean }[];
  limits: { max_files: number; max_mb: number; max_pages: number; ocr_max_pages: number; formats: string[] };
}

export interface KeyInfoResponse {
  contract_id: number;
  filename: string | null;
  ctype: string | null;
  sensitivity: string;
  created_at: string | null;
  computed: boolean;           // false=尚未提炼（fields 空，需点「开始提炼」POST compute）
  fields: KeyInfoField[];
  summary: string;
  meta: KeyInfoMeta;
  approval_text: string;   // 同一保存版本的字段、摘要与适用的财务意见；更新中为空
  processing: { kind: "compute" | "save" | "financial"; stage: "key_info" | "financial_opinion"; started_at: string } | null;
  financial_opinion: {
    mode: "prepaid" | "postpaid" | "other" | "template";
    label: string;
    status: "可复制" | "需确认";
    text: string;
    missing: string[];
    evidence: string[];
    state: "not_generated" | "stale" | "ready" | "needs_review" | "failed";
    model?: string | null;
    generated_at?: string | null;
    duration_ms?: number;
    checks: { rule_id: string; name: string; status: string; reason?: string | null; evidence?: string | null }[];
    template?: OpinionTemplate & { subtype_name: string; condition: string };
    values?: { key: string; label: string; value: string; extracted_value: string; source: string; evidence: string[]; status: string; reason: string }[];
    matches?: { subtype_id: number; status: string; reason: string; evidence: string[] }[];
  } | null;
}

export interface OpinionField {
  key: string; label: string;
  type: "text" | "number" | "amount" | "percent" | "date" | "duration" | "choice";
  source: string; hint: string; unit: string; include_unit: boolean;
  decimals: number | null; choices: string[]; on_missing: "confirm" | "omit_paragraph";
}
export interface OpinionContent { name: string; body: string; fields: OpinionField[]; requirements: string; }
export interface OpinionSubtype { id: number; category_id: string; name: string; condition: string; enabled: boolean; version: number; }
export interface OpinionTemplate extends OpinionContent {
  id: number; subtype_id: number; version: number; published_version: number | null; enabled: boolean; is_default: boolean;
}
export interface OpinionCatalog {
  category_id: string | null; subtypes: OpinionSubtype[]; templates: OpinionTemplate[];
  selection: { template_id?: number | null; overrides?: Record<string, string> };
}
export interface OpinionComputeOptions { template_id?: number | null; overrides?: Record<string, string>; expected_version?: number; }

// ---- 关键日期推导（1.4）----
export interface DeadlineItem {
  label: string;             // 「到期前 60 天」
  absolute_date: string;     // ISO 日期
  anchor: string;            // 锚点日期（如到期日）
  direction: "before" | "after";
  offset: number;
  unit: "days" | "business_days" | "weeks" | "months" | "years";
  quote: string;             // 原文片段（供人工核对）
}

export interface DeadlinesResponse {
  contract_id: number;
  deadlines: DeadlineItem[];
}

// ---- 上线就绪度（GET /dashboard/readiness，决策层 only）----
export type ReadinessStatus = "not-started" | "in-progress" | "ready";
export interface ReadinessItem {
  key: string;
  label: string;
  status: ReadinessStatus;
  current: number;
  target: number;
  display: string;
  link: string;
  hint: string;
}
export interface DashboardReadiness {
  scope: string;
  ready: number;
  total: number;
  items: ReadinessItem[];
}

// ---- 账户管理（GET/POST/PATCH/DELETE /users，仅管理员）----
export interface UserAccount {
  id: number;
  name: string;
  role: string;
  external_user_id: string | null;
  created_at: string;
}
