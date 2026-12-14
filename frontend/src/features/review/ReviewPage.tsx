import { tr } from "@/locale/language";
import { ChevronDown, ChevronUp } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast, BusyTimer, EmptyState, ErrorState, SkeletonCard } from "@/components/ui/feedback";
import { Button } from "@/components/ui/Button";
import { useNavigate, useParams } from "react-router-dom";
import { SelectionMenu } from "@/features/copilot/SelectionMenu";
import { useSelectionMenu } from "@/features/copilot/useSelectionMenu";
import { api, apiFetch, ApiError, type BizContextItem } from "@/lib/api";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { ReviewResult } from "@/lib/types";
import { useReviewStore } from "@/store/reviewStore";
import { useRevisionStore } from "@/store/revisionStore";
import { useFeatureVisible } from "@/store/featureStore";
import { AnnotatedDoc, type HighlightMode } from "./components/AnnotatedDoc";
import { buildAnnots, collectAnnots, type AnnotMatchLevel } from "./components/annotate";
import { BusinessContextCard } from "./components/BusinessContextCard";
import { StepTip } from "@/components/help/StepTip";
import { STEP_TIPS } from "@/content/help/stepTips";
import { CompanyVerifyPanel } from "./components/CompanyVerifyPanel";
import { InternalPanel } from "./components/InternalPanel";
import { AttachmentPanel } from "@/features/attachments/AttachmentPanel";
import { REVEAL_CARD_EVENT, REVEAL_DOC_EVENT, scrollToCard } from "./components/jumpDoc";
import { LegalPanel } from "./components/LegalPanel";
import { Stepper } from "./components/Stepper";
import { VerdictBanner } from "./components/VerdictBanner";
// 头部动作按钮形状：Gemini/ChatGPT 胶囊（两体系按钮均 999px），ClauseLens 原值 6px。
const BTN_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
// 提示条圆角：Gemini 16px，ChatGPT 12px，ClauseLens 原值。
const STRIP_RADIUS: Record<DesignSystem, string> = {
    apple: "rounded-md",
};
// 冷加载归一化：gate / grounded / needs_human_review / 整体风险全部由后端统一序列化给出（口径与实时路径一致），
// 这里只做形状映射。仅当旧后端缺字段时才用最小兜底（见 legacyGate），避免新旧字段并存时前端自己再算一遍。
function legacyGate(d: Record<string, any>, internalArr: Array<Record<string, any>>) {
    const ids = (status: string) => internalArr.filter((r) => r.status === status).map((r) => String(r.rule_id ?? ""));
    const highs = internalArr.filter((r) => r.status === "违反" && r.severity === "高").map((r) => String(r.rule_id ?? ""));
    return { status: d.gate_status, blocking: highs.length > 0, violations: ids("违反"), confirms: ids("需确认"), high_violations: highs };
}
export function normalize(d: Record<string, any>): ReviewResult {
    const internalArr = (d.internal ?? d.internal_results ?? []) as Array<Record<string, any>>;
    const risks = (d.legal ?? []).map((x: Record<string, any>) => ({
        ...x,
        grounded: x.grounded ?? false,
        needs_human_review: x.needs_human_review ?? false,
        web_citations: x.web_citations ?? [],
    }));
    // 冷加载诚实性：常法是否已审由后端 grounding_mode 判据（非空=已落库），
    // 未审时整体风险必须显式「待常法审查」，不得推成「低」误导决策。
    const reviewed = d.legal_reviewed === true || d.grounding_mode != null;
    return {
        review_id: d.review_id,
        matched_category: d.matched_category ?? null,
        gate: d.gate ?? (d.gate_status ? legacyGate(d, internalArr) : null),
        internal: internalArr as any,
        legal: {
            overall_risk: reviewed ? (d.legal_overall_risk ?? "低") : "待常法审查",
            risks, foreign_law: false, abstained: d.legal_overall_risk === "需人工复核", notes: [], grounding_mode: d.grounding_mode ?? "ungrounded",
            legal_reviewed: reviewed,
        },
        meta: { depth: d.depth ?? "专家", sensitivity: d.sensitivity ?? "", route: d.route ?? "", exclude_dims: [], nonoverlap_warnings: [],
            adversarial_enabled: d.adversarial_enabled === true },
        template_snapshot: d.template_snapshot ?? null, // 制式合同偏离快照（历史冷加载）
        ctype_warning: d.ctype_warning ?? null, // 类型方向提示（后端按合同现算，不落库）
        cross_clause_hints: d.cross_clause_hints ?? [], // 跨条款对账提示（同上）
    };
}
export function ReviewPage() {
    const ds = useDesignSystem();
    const { reviewId } = useParams();
    const navigate = useNavigate();
    const stored = useReviewStore((s) => s.result);
    const storedText = useReviewStore((s) => s.contractFullText);
    const storedHtml = useReviewStore((s) => s.contractFullHtml);
    const sensitivity = useReviewStore((s) => s.sensitivity);
    const storeContractId = useReviewStore((s) => s.contractId);
    const loadRevision = useRevisionStore((s) => s.loadSource);
    const [result, setResult] = useState<ReviewResult | null>(stored && (!reviewId || String(stored.review_id) === reviewId) ? stored : null);
    // 从历史冷加载（无对应 store 结果）时，store 里的原文是上一份合同的，需按 contract_id 重新拉取。
    const [coldText, setColdText] = useState("");
    const [coldHtml, setColdHtml] = useState("");
    const [coldContractId, setColdContractId] = useState<number | null>(null);
    const [ocrTexts, setOcrTexts] = useState<string[]>([]);
    const [coldBusinessContext, setColdBusinessContext] = useState<BizContextItem[] | undefined>(undefined);
    const fromStore = !!stored && (!reviewId || String(stored.review_id) === reviewId);
    const fullText = fromStore ? storedText : coldText;
    const fullHtml = fromStore ? storedHtml : coldHtml;
    // 关键信息提炼深链目标：store 路径用 store.contractId，历史冷加载用 review 详情的 contract_id
    const contractId = fromStore ? storeContractId : coldContractId;
    const [step, setStep] = useState<"internal" | "legal">("internal");
    // 窄屏页签（主区 < 760px 时问题列表 / 原文二选一）；宽屏两栏并排，此状态无影响
    const [pane, setPane] = useState<"issues" | "doc">("issues");
    useEffect(() => {
        const toDoc = () => setPane("doc");
        const toIssues = () => setPane("issues");
        document.addEventListener(REVEAL_DOC_EVENT, toDoc);
        document.addEventListener(REVEAL_CARD_EVENT, toIssues);
        return () => { document.removeEventListener(REVEAL_DOC_EVENT, toDoc); document.removeEventListener(REVEAL_CARD_EVENT, toIssues); };
    }, []);
    // 结论头折叠偏好（每人每浏览器）：收起后问题列表多出 3-4 行可视高度
    const [headCollapsed, setHeadCollapsed] = useState(() => {
        try {
            return window.localStorage.getItem("st-review-head-collapsed") === "1";
        }
        catch {
            return false;
        }
    });
    function toggleHead() {
        setHeadCollapsed((c) => {
            try {
                window.localStorage.setItem("st-review-head-collapsed", c ? "0" : "1");
            }
            catch { /* 无存储时仅本次生效 */ }
            return !c;
        });
    }
    const [exporting, setExporting] = useState(false);
    const [exportingEvidence, setExportingEvidence] = useState(false);
    const [loading, setLoading] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [reloadTick, setReloadTick] = useState(0);
    const surfaceRef = useRef<HTMLDivElement>(null);
    const { sel, clear } = useSelectionMenu(surfaceRef);
    // 功能开关：下游入口（关键信息/修改建议/划选即问）随开关显隐，防点了撞 403
    const canKeyInfo = useFeatureVisible("feature_key_info");
    const canRevision = useFeatureVisible("feature_revision");
    const canCopilot = useFeatureVisible("feature_copilot");
    // 原文高亮模式：点选定位（默认，原文干净、点哪个问题亮哪处）/ 全文标注（所有问题处高亮、
    // 点高亮回跳问题卡）。用户偏好持久化到 localStorage（仅 UI 偏好，非合同内容）。
    const HIGHLIGHT_MODE_KEY = "review.highlightMode";
    const [highlightMode, setHighlightMode] = useState<HighlightMode>(() => {
        try {
            const saved = localStorage.getItem(HIGHLIGHT_MODE_KEY);
            if (saved === "spotlight" || saved === "map")
                return saved;
        }
        catch { /* localStorage 不可用（隐私模式等）走默认 */ }
        return "spotlight";
    });
    const switchHighlightMode = (m: HighlightMode) => {
        setHighlightMode(m);
        try {
            localStorage.setItem(HIGHLIGHT_MODE_KEY, m);
        }
        catch { /* 忽略 */ }
    };
    // 重试：reloadTick 变更触发 effect 重跑 + 清 loadedIdRef 强制重拉（A3 错误态死胡同修复）
    const loadedIdRef = useRef<string | null>(null);
    const reloadRef = useRef(0);
    if (reloadTick !== reloadRef.current) {
        reloadRef.current = reloadTick;
        loadedIdRef.current = null;
    }
    const retry = () => setReloadTick((t) => t + 1);
    // URL 切换 review_id（如 /review/5 → /review/6）必须重拉，避免显示旧 result 但 URL 指新记录。
    // 仅当 reviewId 变化时跑（不依赖 result），用 ref 把"已加载的 id"跨 render 持久——React StrictMode
    // 下 effect 双跑也只触发一次 fetch，避免 cancelled flag 把 setState 全拦死。
    useEffect(() => {
        if (!reviewId)
            return;
        const wantedId = String(reviewId);
        // 已被命中（store 复用 / 同 id 重跑）则不重拉
        if (loadedIdRef.current === wantedId)
            return;
        if (result && String(result.review_id) === wantedId) {
            loadedIdRef.current = wantedId;
            return;
        }
        loadedIdRef.current = wantedId;
        setResult(null);
        setColdText("");
        setColdHtml("");
        setColdContractId(null);
        setColdBusinessContext(undefined);
        setOcrTexts([]);
        setErr(null);
        setLoading(true);
        apiFetch<Record<string, any>>(`/review/${reviewId}`)
            .then(async (d) => {
            // 防止"快速切回"导致老 fetch 结果覆盖新 id；用 ref 校验
            if (loadedIdRef.current !== wantedId)
                return;
            setResult(normalize(d));
            if (d.contract_id != null) {
                setColdContractId(d.contract_id);
                try {
                    const c = await api.getContract(d.contract_id);
                    if (loadedIdRef.current === wantedId) {
                        setColdText(c.full_text ?? "");
                        setColdHtml(c.original_html ?? "");
                        const rawCtx = (c as Record<string, any>).business_context ?? (c.extracted_facts as Record<string, any> | undefined)?.business_context;
                        if (Array.isArray(rawCtx))
                            setColdBusinessContext(rawCtx);
                        const rawOcr = (c.extracted_facts as Record<string, any> | undefined)?.ocr_texts;
                        if (Array.isArray(rawOcr))
                            setOcrTexts(rawOcr.filter((t: unknown): t is string => typeof t === "string"));
                    }
                }
                catch { /* 原文拉取失败：右栏留空，结论仍可看 */ }
            }
        })
            .catch((e) => {
            if (loadedIdRef.current === wantedId) {
                // 404 含「无此记录」与「无权查看」两种（后端不区分，避免按 ID 探测他人记录）
                setErr(e instanceof ApiError
                    ? (e.status === 404 ? "记录不存在，或当前账号无权查看该审查记录" : `读取失败（${e.status}）`)
                    : "读取失败");
            }
        })
            .finally(() => {
            if (loadedIdRef.current === wantedId)
                setLoading(false);
        });
    }, [reviewId, reloadTick]); // reloadTick：错误态重试强制重拉
    // 实时路径（store 带来结果）没有合同详情，按 contractId 补拉一次以显示内嵌图片的 OCR 文字
    useEffect(() => {
        if (!fromStore || contractId == null)
            return;
        let alive = true;
        api.getContract(contractId).then((c) => {
            const raw = (c.extracted_facts as Record<string, any> | undefined)?.ocr_texts;
            if (alive && Array.isArray(raw))
                setOcrTexts(raw.filter((t: unknown): t is string => typeof t === "string"));
        }).catch(() => { });
        return () => { alive = false; };
    }, [fromStore, contractId]);
    // G11：单点真相计算 ordinal map → 左右两侧共享同一序号，避免三个组件各算导致漂移
    // 升级2：levelMap 同源——卡片侧按定位等级显示诚实标签（推断就是推断，不装精确）
    const { ordMap, levelMap } = useMemo(() => {
        if (!result)
            return { ordMap: new Map<string, number>(), levelMap: new Map<string, AnnotMatchLevel>() };
        const b = buildAnnots(fullText, collectAnnots(result, true));
        return { ordMap: b.ordMap, levelMap: b.levelMap };
    }, [result, fullText]);
    // 原文高亮 → 跳转到左栏对应结论卡（次要方向：定位内规 / 常法档位、滚动并边框强调）。
    function onJump(key: string) {
        setStep(key.startsWith("legal-") ? "legal" : "internal");
        window.setTimeout(() => scrollToCard(key), 60); // 切档后卡片重渲染，延一帧再滚 + 闪
    }
    // SPEC-19 对抗复核：显式触发（不自动跑、不隐式烧 token）；裁决只标注不删除，失败整体报错不静默。
    const [advRunning, setAdvRunning] = useState(false);
    async function onRunAdversarial() {
        if (!result || advRunning)
            return;
        setAdvRunning(true);
        try {
            const r = await api.runAdversarial(result.review_id);
            // 对抗复核响应行来自落库行，不带 grounded / needs_human_review：沿用本页已有同一条发现的值
            // （同 clause_ref+issue 配对），补漏猎人新增条目按「有依据即 grounded、均须复核」保守取值
            const prev = new Map(result.legal.risks.map((x) => [`${x.clause_ref ?? ""}|${x.issue ?? ""}`, x]));
            const risks = r.legal.risks.map((x) => {
                const old = prev.get(`${x.clause_ref ?? ""}|${x.issue ?? ""}`);
                return {
                    ...x,
                    grounded: x.grounded ?? old?.grounded ?? Boolean(x.basis_chunk_id || (x.web_citations?.length ?? 0) > 0),
                    needs_human_review: x.needs_human_review ?? old?.needs_human_review ?? true,
                    web_citations: x.web_citations ?? [],
                };
            });
            const updated: ReviewResult = {
                ...result,
                legal: { ...result.legal, overall_risk: r.legal.overall_risk, risks },
            };
            setResult(updated);
            if (fromStore) {
                useReviewStore.getState().setResult(updated, fullText, fullHtml, { sensitivity, contractId });
            }
            const s = r.adv;
            const heteroTag = s.hetero ? ` · 异构 ${s.hetero_model}` : (s.note ? ` · 同构回退` : "");
            toast.ok(`对抗复核完成（${(r.duration_ms / 1000).toFixed(1)}s）：确认 ${s.confirmed} · 降级 ${s.downgraded} · 驳回 ${s.refuted} · 待裁决 ${s.disputed} · 补漏 ${s.hunter_added}${s.degraded ? ` · ${s.degraded} 条失败保持原样` : ""}${heteroTag}`);
            if (!s.hetero && s.note)
                toast.info(s.note);
        }
        catch (e) {
            toast.danger(e instanceof ApiError ? e.message : "对抗复核失败，请稍后重试");
        }
        finally {
            setAdvRunning(false);
        }
    }
    // 解耦：到独立的「修改建议」页生成修订稿（带本次审查上下文）。
    function goRevision() {
        if (!result)
            return;
        loadRevision(result, fullText, sensitivity, fullHtml);
        navigate("/revision");
    }
    async function handleExport() {
        if (!result)
            return;
        setExporting(true);
        try {
            await api.downloadRedline(result.review_id);
        }
        catch {
            toast.danger("导出失败，请稍后重试或检查后端是否在线。");
        }
        finally {
            setExporting(false);
        }
    }
    async function handleExportEvidence() {
        if (!result)
            return;
        setExportingEvidence(true);
        try {
            await api.downloadEvidencePack(result.review_id);
        }
        catch {
            toast.danger("证据包导出失败，请稍后重试或检查后端是否在线。");
        }
        finally {
            setExportingEvidence(false);
        }
    }
    if (loading)
        return <div className="mx-auto max-w-xl pt-2"><SkeletonCard /><div className="mt-3"><SkeletonCard /></div></div>;
    if (err)
        return (<div className="mx-auto max-w-md pt-16">
      <ErrorState title={tr("读取审查结果失败")} message={err} onRetry={retry}/>
    </div>);
    if (!result) {
        return (<div className="mx-auto max-w-xl pt-8">
        <EmptyState kind="first" title={tr("还没有审查结果")} hint={tr("审查结果会在内规/常法两步跑完后出现在这里，含问题卡与原文批注联动。")} action={<Button variant="secondary" size="sm" onClick={() => navigate("/intake")}>{"" + tr("前往合同接入") + ""}</Button>}/>
      </div>);
    }
    return (<>
      {/* 产品决策 #3 + #4：整页定高（继承父 main 的高度），不带整页滚动条；
            顶部"审查结果"标题行 sticky；左右两栏在各自 box 内滚动（图例栏 sticky 在每栏顶部）。 */}
      <div ref={surfaceRef} className="@container mx-auto flex h-full min-w-0 max-w-[1440px] flex-col">
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-3 gap-y-2 pb-3">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <h1 className="whitespace-nowrap shrink-0 text-xl font-semibold text-text">{"" + tr("审查结果") + ""}</h1>
            {result.matched_category && <span className="min-w-0 break-words text-xs text-text-3">{"" + tr("规则集") + " "}{tr(result.matched_category)}</span>}
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-2 sm:ml-auto">
            {canKeyInfo && contractId != null && (<button onClick={() => navigate(`/key-info?contract=${contractId}`)} title={tr("提炼审批关键信息（可编辑/下载填报文本）")} className={`whitespace-nowrap shrink-0 border border-border bg-surface px-3 py-1.5 text-sm font-medium text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)] ${BTN_RADIUS[ds]}`}>{"" + tr("关键信息提炼 →") + "              "}</button>)}
            {canRevision && (<button onClick={goRevision} className={`whitespace-nowrap shrink-0 border border-border bg-surface px-3 py-1.5 text-sm font-medium text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)] ${BTN_RADIUS[ds]}`}>{"" + tr("生成修改建议稿 →") + "              "}</button>)}
            <button onClick={handleExport} disabled={exporting} className={`whitespace-nowrap shrink-0 border border-[color-mix(in_srgb,var(--theme-primary)_40%,transparent)] bg-clay-tint px-3 py-1.5 text-sm font-medium text-clay hover:bg-[color-mix(in_srgb,var(--theme-primary)_10%,transparent)] disabled:opacity-50 ${BTN_RADIUS[ds]}`}>
              {exporting ? <>{"" + tr("导出中…") + " "}<BusyTimer busy={exporting} prefix="" className="tabular-nums"/></> : tr("导出红线 Word")}
            </button>
            <button onClick={handleExportEvidence} disabled={exportingEvidence} title={tr("导出审查证据包（高风险条款原文+法条依据+修改建议，高风险在前）")} className={`whitespace-nowrap shrink-0 border border-border bg-surface px-3 py-1.5 text-sm font-medium text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)] disabled:opacity-50 ${BTN_RADIUS[ds]}`}>
              {exportingEvidence ? <>{"" + tr("导出中…") + " "}<BusyTimer busy={exportingEvidence} prefix="" className="tabular-nums"/></> : tr("导出证据包")}
            </button>
          </div>
        </div>

        {/* 窄屏（主区 < 760px）问题列表 / 原文改页签切换：双栏最小宽度之和 720px+间距放不下时挤压会让两栏同时不可读 */}
        <div className="mb-2 flex shrink-0 gap-1 border-b border-border-strong @[760px]:hidden" role="tablist" aria-label={tr("审查页视图")}>
          {([["issues", "审查结论"], ["doc", "原文批注"]] as const).map(([k, label]) => (<button key={k} type="button" role="tab" aria-selected={pane === k} onClick={() => setPane(k)} className={`px-3 py-1.5 text-sm ${pane === k ? "border-b-2 border-[var(--theme-primary)] font-medium text-text" : "text-text-3"}`}>
              {tr(label)}
            </button>))}
        </div>

        {/* 左右对照：两栏共用两行网格（第一行=左「结论头」与右图例条，第二行=各自滚动区），
            分隔线天然对齐；列宽由主区容器宽度决定（容器查询），与窗口宽度、导航/副驾开合无关。 */}
        <div data-pane={pane} className="grid min-h-0 min-w-0 flex-1 grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)] gap-x-5 @[760px]:grid-cols-[minmax(340px,5fr)_minmax(380px,7fr)]">
          <div className="col-start-1 row-span-2 grid min-h-0 min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-subgrid [overflow-wrap:anywhere] review-pane-issues">
            <div className="flex min-w-0 flex-col justify-end">
              <VerdictBanner result={result} contractId={contractId} compact={headCollapsed}/>
              <div className="flex items-end">
                <div className="min-w-0 flex-1">
                  <Stepper active={step} onSwitch={setStep} gate={result.gate}/>
                </div>
                <button type="button" onClick={toggleHead} aria-expanded={!headCollapsed} title={headCollapsed ? tr("展开结论依据") : tr("收起结论依据，给问题列表让出空间")} className="mb-px ml-2 shrink-0 border-b border-border-strong px-2 py-2 text-text-3 hover:text-[var(--theme-text)]">
                  {headCollapsed ? <ChevronDown size={14} aria-hidden/> : <ChevronUp size={14} aria-hidden/>}
                  <span className="sr-only">{headCollapsed ? tr("展开结论依据") : tr("收起结论依据")}</span>
                </button>
              </div>
            </div>
            <div className="min-h-0 min-w-0 overflow-y-auto pr-1 pt-2">
              {/* 到步提示（反馈 6b）：首访审查页自动展开一次「问题↔原文联动」。 */}
              <StepTip def={STEP_TIPS["review-jump"]} active={!!result}/>
              {/* 签约背景（反馈 4）：审查中随时追加，追加后引导重新执行对应步骤。 */}
              {contractId != null && (<div className="mb-2">
                  <BusinessContextCard contractId={contractId} businessContext={coldBusinessContext} onUpdated={setColdBusinessContext} defaultCollapsed/>
                </div>)}
              {step === "legal" && result.meta.nonoverlap_warnings.length > 0 && (<div className={`mb-2 border border-border-strong bg-surface-2 px-3 py-1.5 text-xs text-text-3 ${STRIP_RADIUS[ds]}`}>{"" + tr("内部一致性提示：") + ""}{result.meta.nonoverlap_warnings.join("；")}
                </div>)}
              {step === "internal" ? (<div>
                  {result.company_verify && (<div className="mb-2"><CompanyVerifyPanel data={result.company_verify}/></div>)}
                  <InternalPanel gate={result.gate} rules={result.internal} category={result.matched_category} onGoLegal={() => setStep("legal")} ordMap={ordMap} levelMap={levelMap} reviewId={result.review_id} deviation={result.deviation ?? null} templateSnapshot={result.template_snapshot ?? null} contextApplied={result.context_applied ?? []} ctypeWarning={result.ctype_warning ?? null} crossClauseHints={result.cross_clause_hints ?? []}/>
                  {/* 附件核对：审批人在审查页直接看合同与结算单/价格清单的比对结果 */}
                  {contractId != null && <AttachmentPanel contractId={contractId} className="mt-3"/>}
                </div>) : (<LegalPanel legal={result.legal} gate={result.gate} onGoInternal={() => setStep("internal")} ordMap={ordMap} levelMap={levelMap} reviewId={result.review_id} advEnabled={result.meta.adversarial_enabled === true} advRunning={advRunning} onRunAdversarial={onRunAdversarial}/>)}
            </div>
          </div>

          <AnnotatedDoc result={result} fullText={fullText} fullHtml={fullHtml} onJump={onJump} mode={highlightMode} onModeChange={switchHighlightMode} subgrid ocrTexts={ocrTexts} className="col-start-1 @[760px]:col-start-2 review-pane-doc"/>
        </div>
      </div>
      {canCopilot && sel && <SelectionMenu sel={sel} onClose={clear}/>}
    </>);
}
