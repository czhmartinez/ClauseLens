import {tr, trf} from "@/locale/language";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { ClipboardCopy, Download, RefreshCw, Save, Sparkles } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState, ErrorState, SkeletonCard, toast, BusyTimer } from "@/components/ui/feedback";
import { Hint } from "@/components/ui/Hint";
import { Select } from "@/components/ui/Select";
import { api, ApiError } from "@/lib/api";
import { formatBeijingTime } from "@/lib/time";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { ContractSession, DeadlineItem, KeyInfoField, KeyInfoResponse, OpinionComputeOptions } from "@/lib/types";
import { ContractOpinionFields } from "@/features/opinion-templates/ContractOpinionFields";
import { CheckList, checkSummary, Fold, IssueCallout, OpinionText, Quote, reviewIssues, SectionTitle } from "./OpinionParts";
import { useKeyInfoStore } from "@/store/keyInfoStore";
/* 关键信息提炼页（审批填报场景）：选合同 → 只读探测（已提炼直接展示）→ 未提炼显式「开始提炼」
   按钮触发（对齐分步审查口径：按钮触发 + 真实用时，不跳转即自动烧 LLM）→ 左「审批关键信息表」
   可编辑 + 右「审批摘要卡」；下载填报文本后贴进友空间/OA 审批单。
   来源徽标：绿=系统抽取（确定性要素，权威）· 黄=AI 补抽·待核对 · 蓝=人工修订 · 红边=未识别待人工填。 */
// 来源徽标色调 → Badge 组件 tone。manual 须保持蓝色（页面说明文案引用「蓝色=人工修订」语义），
// 而 Badge 无 info tone 且 ui/ 组件不可改 → 按 Badge 同形（h-5 pill）本地实现 info 款，色取桥接变量。
const SOURCE_BADGE: Record<KeyInfoField["source"], {
    text: string;
    tone: "success" | "warning" | "neutral" | "info";
    title: string;
}> = {
    regex: { text: "系统抽取", tone: "success", title: "来自确定性要素抽取（权威值）" },
    llm: { text: "AI 补抽·待核对", tone: "warning", title: "AI 从原文补抽，提交前请人工核对" },
    manual: { text: "人工修订", tone: "info", title: "人工确认值（重新提炼时保留）" },
    none: { text: "未识别", tone: "neutral", title: "系统与 AI 均未识别到，请人工填写" },
};
// 形状按设计系统分档（clauselens 分支 = 改造前原值；档值与 Card/Input 组件一致）
const CARD_RADIUS: Record<DesignSystem, string> = { apple: "rounded-lg" };
const INPUT_RADIUS: Record<DesignSystem, string> = { apple: "rounded-md" };
function SourceBadge({ source }: {
    source: KeyInfoField["source"];
}) {
    const b = SOURCE_BADGE[source];
    if (b.tone === "info") {
        return (<span title={tr(b.title)} className="inline-flex h-5 items-center rounded-full bg-[var(--theme-info-bg)] px-2 text-[11px] font-semibold text-[var(--theme-info)]">
        {tr(b.text)}
      </span>);
    }
    return <span title={tr(b.title)} className="inline-flex"><Badge tone={b.tone}>{tr(b.text)}</Badge></span>;
}
// 值较长的字段用 textarea，其余单行 input
const TEXTAREA_KEYS = new Set(["payment_terms", "liability_brief", "dispute_resolution",
    "performance_period", "payment_collection", "acceptance_standard", "quality_standard"]);
const FAMILY_LABEL: Record<string, string> = {
    procurement: "采购族字段", sales: "销售族字段", export: "出口族字段", general: "通用字段",
};
function fmtDuration(ms: number | null | undefined): string {
    if (ms == null)
        return "—";
    return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
}
function descErr(e: unknown): string {
    if (e instanceof ApiError) {
        try {
            const j = JSON.parse(e.message);
            if (j?.detail)
                return String(j.detail);
        }
        catch { /* 非 JSON */ }
        return e.message || `请求失败（${e.status}）`;
    }
    return "请求失败，请确认后端在运行。";
}
export function KeyInfoPage() {
    const [params, setParams] = useSearchParams();
    const navigate = useNavigate();
    const ds = useDesignSystem();
    const urlContract = Number(params.get("contract") ?? "") || null;
    const [contracts, setContracts] = useState<ContractSession[]>([]);
    const [listErr, setListErr] = useState<string | null>(null);
    // 选中合同挪进全局 store（切页/重挂载不丢——SPA 导航后 URL ?contract 参数被清，本地 state 会悬空）。
    const contractId = useKeyInfoStore((s) => s.contractId);
    const setContractStore = useKeyInfoStore((s) => s.setContract);
    const [data, setData] = useState<KeyInfoResponse | null>(null);
    const [pending, setPending] = useState<KeyInfoResponse | null>(null); // 已选合同但尚未提炼（占位响应）
    const [edits, setEdits] = useState<Record<string, string>>({});
    const [opinionDirty, setOpinionDirty] = useState(false);
    const [loading, setLoading] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const task = useKeyInfoStore((s) => contractId ? s.tasks[contractId] : undefined);
    const completion = useKeyInfoStore((s) => contractId ? s.completions[contractId] : undefined);
    const taskCompute = useKeyInfoStore((s) => s.compute);
    const taskSave = useKeyInfoStore((s) => s.save);
    const taskFinancial = useKeyInfoStore((s) => s.generateFinancial);
    const processing = (data ?? pending)?.processing;
    const busy = Boolean(task || processing);
    const kind = task?.kind ?? processing?.kind;
    const computing = busy && kind === "compute";
    const saving = busy && kind === "save";
    const taskBusySince = task ? performance.now() - (Date.now() - task.startedAt) : processing
        ? performance.now() - (Date.now() - Date.parse(processing.started_at)) : undefined;
    const progress = processing?.stage === "financial_opinion" || kind === "financial"
        ? "正在更新财务意见（全文语义分析与规则审核）" : "正在提炼关键信息";
    // 深链/冷启动同步：URL ?contract=<id> 优先（审查页/历史页直达），写入 store；
    // store 已有选中（SPA 切页回来）时以 store 为准并补回 URL。
    useEffect(() => {
        if (urlContract && urlContract !== contractId)
            setContractStore(urlContract);
        else if (!urlContract && contractId)
            setParams({ contract: String(contractId) }, { replace: true });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [urlContract]);
    // 合同下拉（最近合同，复用断点续审列表）
    useEffect(() => {
        api.listContracts()
            .then((r) => setContracts(r.items))
            .catch((e) => setListErr(descErr(e)));
    }, []);
    const loadedRef = useRef<number | null>(null);
    const requestSeq = useRef(0);
    const load = useCallback((id: number, preserveEdits = false, quiet = false) => {
        const sequence = ++requestSeq.current;
        if (!quiet)
            setLoading(true);
        setErr(null);
        api.getKeyInfo(id)
            .then((d) => {
            if (loadedRef.current !== id || sequence !== requestSeq.current)
                return;
            if (d.computed) {
                setData(d);
                setPending(null);
            }
            else {
                setData(null);
                setPending(d);
            }
            if (!preserveEdits)
                setEdits({});
        })
            .catch((e) => { if (loadedRef.current === id && sequence === requestSeq.current)
            setErr(descErr(e)); })
            .finally(() => { if (loadedRef.current === id && sequence === requestSeq.current)
            setLoading(false); });
    }, []);
    useEffect(() => {
        if (!contractId)
            return;
        if (loadedRef.current === contractId)
            return;
        loadedRef.current = contractId;
        setData(null);
        setPending(null);
        setEdits({});
        setOpinionDirty(false);
        load(contractId);
    }, [contractId, load]);
    useEffect(() => {
        if (!completion || !contractId)
            return;
        if (completion.succeeded && completion.kind !== "financial")
            setEdits({});
        load(contractId, true, true);
    }, [completion, contractId, load]);
    // 服务端进度支持刷新页面后恢复；GET 轮询不调用模型。
    useEffect(() => {
        if (!busy || !contractId)
            return;
        const timer = window.setInterval(() => load(contractId, true, true), 2000);
        return () => window.clearInterval(timer);
    }, [busy, contractId, load]);
    async function pick(id: number | null) {
        if (id === contractId) {
            // 重复选择当前合同：下拉选择不会对已选项再发 change，仅程序化/合成事件会到这。
            // 状态完好则无操作；若处于"已选但无内容"的悬空态（初始加载响应被竞态丢弃），补一次加载。
            if (id && !data && !pending && !loading && !err) {
                loadedRef.current = id;
                load(id);
            }
            return;
        }
        if ((Object.keys(edits).length || opinionDirty) && !(await confirmDialog("当前有未保存的修订，切换合同将丢弃这些编辑。继续？")))
            return;
        loadedRef.current = null;
        setContractStore(id);
        setData(null);
        setPending(null);
        setEdits({});
        setOpinionDirty(false);
        setErr(null);
        if (id)
            setParams({ contract: String(id) }, { replace: true });
        else
            setParams({}, { replace: true });
    }
    const dirty = Object.keys(edits).length > 0;
    const fields = useMemo(() => data?.fields ?? [], [data]);
    const currentValue = (f: KeyInfoField) => (f.key in edits ? edits[f.key] : f.value);
    async function compute(refresh: boolean) {
        if (!contractId || busy)
            return;
        if (refresh) {
            const hasManual = fields.some((f) => f.source === "manual") || dirty;
            if (hasManual && !(await confirmDialog("重新提炼会更新关键信息和适用的财务意见；已保存的人工修订字段将保留，未保存的编辑会丢失。继续？")))
                return;
        }
        setErr(null);
        setEdits({});
        void taskCompute(contractId, refresh); // fire-and-forget：async 在 store action 内，组件卸载不中断
    }
    async function save() {
        if (!data || !contractId || !dirty || busy)
            return;
        void taskSave(contractId, edits, data.meta.version);
    }
    function downloadApprovalText() {
        if (!data || !contractId || dirty || opinionDirty || busy)
            return;
        const url = URL.createObjectURL(new Blob([data.approval_text], { type: "text/plain;charset=utf-8" }));
        const a = document.createElement("a");
        a.href = url;
        a.download = `审批填报-${contractId}.txt`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        toast.ok("填报文本已下载，可打开后复制到审批单");
    }
    // 单独复制摘要（审批单里通常只要这一段）
    async function copySummary() {
        if (!data?.summary || dirty || busy)
            return;
        try {
            await navigator.clipboard.writeText(data.summary);
            toast.ok("审批摘要已复制");
        }
        catch {
            toast.danger("复制失败（浏览器剪贴板权限被拒）");
        }
    }
    return (<section className="mx-auto max-w-6xl">
      <div className="mb-1 font-mono text-[12px] uppercase tracking-widest text-clay">{"" + tr("关键信息提炼") + ""}</div>
      <h1 className="flex items-center gap-1.5 font-serif text-2xl text-text">{"" + tr("审批关键信息") + "        "}<Hint text={tr("绿色=系统抽取的权威值（代码层强制不被 AI 覆盖）；黄色=AI 补抽，提交前请人工核对；蓝色=人工修订，重新提炼时保留。")} termKey="关键信息提炼" label={tr("字段三色说明")}/>
      </h1>
      <p className="mt-2 text-sm text-text-2">{"" + tr("选择合同后点「开始提炼」，生成关键信息；采购合同同时生成财务审批意见。重新提炼或保存修订时，财务意见也会更新。 系统抽取为权威值（绿）、AI 补抽待核对（黄）、人工修订优先保留（蓝）。下载填报文本后，可粘贴进友空间 / OA 审批单。") + "      "}</p>

      {/* 合同选择器 + 操作条 */}
      <div className={`mt-4 flex flex-wrap items-center gap-3 border border-border-strong bg-surface px-4 py-3 ${CARD_RADIUS[ds]}`}>
        <Select value={contractId ? String(contractId) : ""} onChange={(v) => pick(v ? Number(v) : null)} className={`w-full min-w-0 border sm:w-72 border-border bg-surface px-2.5 py-1.5 text-sm ${INPUT_RADIUS[ds]}`} aria-label={tr("选择合同")} options={[
            { value: "", label: "选择合同…" },
            ...contracts.map((c) => ({
                value: String(c.contract_id),
                label: `#${c.contract_id} ${c.filename ?? tr("未命名")}${c.ctype ? ` · ${tr(c.ctype)}` : ""}`,
            })),
        ]}/>
        {contractId && pending && (<Button type="button" variant="accent" size="sm" onClick={() => compute(false)} disabled={busy}>
            <Sparkles size={14} aria-hidden/>
            {computing ? <>{"" + tr("提炼中…") + " "}<BusyTimer busy={computing} prefix="" className="tabular-nums" startAt={taskBusySince ?? undefined}/></> : tr("开始提炼")}
          </Button>)}
        {contractId && data && (<>
            <Button type="button" variant="accent" size="sm" onClick={downloadApprovalText} disabled={dirty || opinionDirty || busy || loading || !!err}>
              <Download size={14} aria-hidden/>{" " + tr("下载填报文本") + "            "}</Button>
            <Button type="button" variant="secondary" size="sm" onClick={save} disabled={!dirty || busy || loading || !!err}>
              <Save size={14} aria-hidden/> {saving ? tr("保存中…") : dirty ? trf("保存修订（__0__）", [Object.keys(edits).length]) : tr("保存修订")}
            </Button>
            <Button type="button" variant="secondary" size="sm" onClick={() => compute(true)} disabled={opinionDirty || busy || loading || !!err} title={tr("更新关键信息及适用的财务意见；已保存的人工修订字段保留")}>
              <RefreshCw size={14} aria-hidden className={computing ? "animate-spin" : ""}/>
              {computing ? <>{"" + tr("重新提炼中…") + " "}<BusyTimer busy={computing} prefix="" className="tabular-nums" startAt={taskBusySince}/></> : tr("重新提炼")}
            </Button>
          </>)}
        <div className="flex-1"/>
        {contractId && (<button type="button" onClick={() => navigate(`/intake?contract=${contractId}`)} className="text-xs text-text-3 hover:text-[var(--theme-text)]">{"" + tr("去合同接入看原文 →") + "          "}</button>)}
      </div>
      {listErr && <div className="mt-3 text-xs text-danger">{listErr}</div>}
      {dirty && !busy && <p className="mt-3 text-xs text-warning">{"" + tr("修订尚未保存，摘要与财务意见待更新；保存完成后可复制或下载。") + ""}</p>}
      {contractId && !loading && !err && (data ?? pending)?.financial_opinion && (<FinancialOpinionCard key={contractId} opinion={(data ?? pending)!.financial_opinion!} disabled={dirty} busy={busy} startedAt={taskBusySince} contractId={contractId} onDirtyChange={setOpinionDirty} onGenerate={(options) => void taskFinancial(contractId, { ...options, expected_version: (data ?? pending)!.meta.version })}/>)}

      {/* 主体区 */}
      {!contractId ? (<EmptyState kind="first" title={tr("先选择一份合同")} hint={contracts.length ? tr("从上方下拉选择最近接入的合同；也可在合同接入页解析完成后直接提炼，或在审查结果页点「关键信息提炼 →」直达。") : tr("暂无合同：先到「合同接入」上传或粘贴一份合同。")}/>) : loading || busy ? (<div className="mt-5">
          <div className="mb-3 text-xs text-text-3">
            {busy ? <>{progress}… <BusyTimer busy prefix="" className="tabular-nums" startAt={taskBusySince}/></> : tr("读取中…")}
          </div>
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            <div className="lg:col-span-7"><SkeletonCard /><SkeletonCard className="mt-4"/></div>
            <div className="lg:col-span-5"><SkeletonCard /></div>
          </div>
        </div>) : err ? (<div className="mt-5"><ErrorState title={tr("关键信息读取失败")} message={tr(err)} onRetry={() => contractId && load(contractId)}/></div>) : pending ? (<div className={`mt-5 border border-border-strong bg-surface px-6 py-12 text-center ${CARD_RADIUS[ds]}`}>
          <Sparkles size={28} aria-hidden className="mx-auto text-clay"/>
          <h2 className="mt-3 font-serif text-lg text-text">{"" + tr("该合同尚未提炼关键信息") + ""}</h2>
          <p className="mx-auto mt-2 max-w-md text-sm text-text-2">
            {pending.filename ?? "未命名"}{pending.ctype ? `（${pending.ctype}）` : ""}
            · {tr(FAMILY_LABEL[pending.meta.family ?? "general"] ?? "通用字段")}
          </p>
          <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-text-3">{"" + tr("点「开始提炼」显式触发：先做确定性要素抽取（权威值），缺失字段再由 AI 从原文补抽（需等待，完成后显示真实用时）。 采购合同同时完成财务语义与规则审核。提炼结果会缓存，再次进入直接展示不重复计算。") + "          "}</p>
          <Button type="button" variant="accent" size="md" className="mt-5" onClick={() => compute(false)} disabled={busy}>
            <Sparkles size={15} aria-hidden/>{" " + tr("开始提炼") + "          "}</Button>
        </div>) : data ? (<div className="mt-5 grid grid-cols-[minmax(0,1fr)] items-start gap-5 lg:grid-cols-12">
          {/* 左：审批关键信息表（可编辑） */}
          <div className={`min-w-0 lg:col-span-7 overflow-hidden border border-border-strong bg-surface ${CARD_RADIUS[ds]}`}>
            <div className="flex flex-wrap items-center gap-2 border-b border-border-strong bg-surface-2 px-4 py-2.5">
              <span className="text-sm font-medium text-text">{"" + tr("审批关键信息表") + ""}</span>
              <span className="text-[11px] text-text-3">
                {tr(FAMILY_LABEL[data.meta.family ?? ""] ?? "通用字段")}
                {data.meta.llm_used ? tr("· 含 AI 补抽") : ""}
              </span>
              <span className="ml-auto text-[11px] tabular-nums text-text-3" title={tr("上次完整更新用时（包含适用的财务审核）")}>{"" + tr("用时") + " "}{fmtDuration(data.meta.workflow_duration_ms ?? data.meta.duration_ms)}
              </span>
            </div>
            {data.meta.note && (<div className="border-b border-border bg-[color-mix(in_srgb,var(--theme-warning-bg)_50%,transparent)] px-4 py-2 text-xs text-text-2" role="note">
                {tr(data.meta.note)}
              </div>)}
            <ul className="divide-y divide-[var(--theme-border)]">
              {fields.map((f) => {
                const badgeSource = f.key in edits ? "manual" : f.source;
                const value = currentValue(f);
                const missing = !value.trim();
                return (<li key={f.key} className="px-4 py-2.5">
                    <div className="mb-1 flex flex-wrap items-center gap-2">
                      <label htmlFor={`ki-${f.key}`} className="text-xs font-medium text-text-2">{tr(f.label)}</label>
                      <SourceBadge source={badgeSource}/>
                      {missing && <span className="text-[10px] text-danger">{"" + tr("待人工填写") + ""}</span>}
                    </div>
                    {TEXTAREA_KEYS.has(f.key) ? (<textarea id={`ki-${f.key}`} rows={2} value={value} onChange={(e) => setEdits((m) => ({ ...m, [f.key]: e.target.value }))} className={`w-full border bg-surface px-2.5 py-1.5 text-sm text-text ${INPUT_RADIUS[ds]} ${missing ? "border-danger-line" : "border-border"}`}/>) : (<input id={`ki-${f.key}`} value={value} onChange={(e) => setEdits((m) => ({ ...m, [f.key]: e.target.value }))} className={`w-full border bg-surface px-2.5 py-1.5 text-sm text-text ${INPUT_RADIUS[ds]} ${missing ? "border-danger-line" : "border-border"}`}/>)}
                  </li>);
            })}
            </ul>
          </div>

          {/* 右：审批摘要卡 + 合同基本信息 */}
          <div className="min-w-0 lg:col-span-5 space-y-4">
            <div className={`overflow-hidden border border-border-strong bg-surface ${CARD_RADIUS[ds]}`}>
              <div className="flex flex-wrap items-center gap-2 border-b border-border-strong bg-surface-2 px-4 py-2.5">
                <span className="text-sm font-medium text-text">{"" + tr("审批摘要") + ""}</span>
                {data.summary && (<Button type="button" variant="secondary" size="sm" className="ml-auto" onClick={copySummary} disabled={dirty || busy} title={tr("只复制已保存的摘要")}>
                    <ClipboardCopy size={13} aria-hidden/>{" " + tr("复制摘要") + "                  "}</Button>)}
              </div>
              {data.summary ? (<div className="space-y-3 px-4 py-3 text-sm leading-relaxed text-text-2 [overflow-wrap:anywhere]" data-testid="approval-summary">
                  {data.summary.split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean).map((paragraph, i) => {
                    const entry = paragraph.match(/^([^：\n]{1,12})：([\s\S]+)$/);
                    return entry ? <div key={i}>
                      <p className="mb-1 text-xs font-medium text-text-3">{tr(entry[1])}</p>
                      <p>{entry[2]}</p>
                    </div> : <p key={i} className="font-medium text-text">{paragraph}</p>;
                })}
                </div>) : (<p className="px-4 py-3 text-sm text-text-3">{"" + tr("（无摘要：先点「开始提炼」或在左侧补齐关键字段）") + ""}</p>)}
            </div>
            <div className={`overflow-hidden border border-border-strong bg-surface ${CARD_RADIUS[ds]}`}>
              <div className="border-b border-border-strong bg-surface-2 px-4 py-2.5 text-sm font-medium text-text">{"" + tr("合同信息") + ""}</div>
              <dl className="grid grid-cols-[minmax(5.5rem,1fr)_minmax(0,2fr)] gap-x-3 gap-y-2 px-4 py-3 text-sm">
                <dt className="text-text-3">{"" + tr("合同 ID") + ""}</dt><dd className="text-text">#{data.contract_id}</dd>
                <dt className="text-text-3">{"" + tr("文件名") + ""}</dt><dd className="break-all text-text">{data.filename ?? "—"}</dd>
                <dt className="text-text-3">{"" + tr("合同类型") + ""}</dt><dd className="text-text">{tr(data.ctype ?? "未指定")}</dd>
                <dt className="text-text-3">{"" + tr("敏感度") + ""}</dt>
                <dd className="text-text">
                  {tr(data.sensitivity)}
                  {data.sensitivity !== "一般国内" && (<span className="ml-1.5 rounded bg-warning-bg px-1.5 py-0.5 text-[10px] text-warning" title={tr("LLM 调用经分级路由走合规端点（红线2）")}>{"" + tr("分级路由") + ""}</span>)}
                </dd>
                <dt className="min-w-0 text-text-3">{"" + tr("上传时间（北京时间）") + ""}</dt>
                <dd className="break-words text-text">{formatBeijingTime(data.created_at, true)}</dd>
              </dl>
            </div>
            <div className={`border border-border bg-surface-2 px-4 py-3 text-xs leading-relaxed text-text-3 ${CARD_RADIUS[ds]}`}>{"" + tr("填报口径：绿色字段来自确定性要素抽取（权威值，可信）；黄色字段为 AI 补抽，提交审批前请逐项核对； 修改任意字段后点「保存修订」会更新摘要及适用的财务意见；「重新提炼」保留已保存的人工修订值。") + "            "}</div>
            <DeadlinesCard contractId={data.contract_id}/>
          </div>
        </div>) : null}
    </section>);
}
export function FinancialOpinionCard({ opinion, disabled = false, busy = false, startedAt, onGenerate, contractId, onDirtyChange }: {
    opinion: NonNullable<KeyInfoResponse["financial_opinion"]>;
    disabled?: boolean;
    busy?: boolean;
    startedAt?: number;
    onGenerate: (options?: OpinionComputeOptions) => void;
    contractId?: number;
    onDirtyChange?: (dirty: boolean) => void;
}) {
    const ds = useDesignSystem();
    const generated = ["ready", "needs_review", "failed"].includes(opinion.state);
    const blocked = busy || disabled;
    const [options, setOptions] = useState<OpinionComputeOptions>();
    const changed = useCallback((value?: OpinionComputeOptions) => { setOptions(value); onDirtyChange?.(!!value); }, [onDirtyChange]);
    const outputBlocked = blocked || !!options || (opinion.mode === "template" && opinion.state === "stale");
    async function copy() {
        if (outputBlocked || !opinion.text)
            return;
        try {
            await navigator.clipboard.writeText(opinion.text);
            toast.ok("财务意见已复制");
        }
        catch {
            toast.danger("复制失败，请选择意见文本后复制");
        }
    }
    const issues = reviewIssues(opinion);
    const showText = !options && !!opinion.text;
    const unsettled = opinion.checks.some((c) => c.status !== "通过" && c.status !== "不适用");
    const calloutTitle = opinion.state === "failed" ? "生成失败"
        : !opinion.text && generated ? "未生成意见正文" : `提交前请核对（${issues.length} 项）`;
    const chooseFirst = !blocked && !opinion.text && opinion.mode === "template";
    const templateFields = contractId && <ContractOpinionFields contractId={contractId} opinion={opinion} disabled={blocked} onChange={changed}/>;
    return (<section className={`mt-5 overflow-hidden border border-border-strong bg-surface ${CARD_RADIUS[ds]}`} aria-label={tr("财务审批意见")}>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border-strong bg-surface-2 px-5 py-3">
        <h2 className="text-base font-semibold text-text">{"" + tr("财务审批意见") + ""}</h2>
        <Badge tone={!outputBlocked && opinion.status === "可复制" ? "success" : opinion.state === "failed" ? "danger" : "warning"}>
          {busy ? tr("更新中") : disabled || options ? tr("待更新") : opinion.state === "failed" ? tr("生成失败") : tr(opinion.status)}
        </Badge>
        {!blocked && <span className="text-xs text-text-3">{tr(opinion.label)}</span>}
        <div className="ml-auto flex flex-wrap gap-2">
          <Button size="sm" variant="primary" disabled={blocked} onClick={() => onGenerate(options)}>
            <Sparkles size={14} aria-hidden/>{busy ? tr("正在更新") : generated ? tr("重新生成财务意见") : tr("生成财务意见")}
          </Button>
          <Button size="sm" variant="secondary" disabled={!opinion.text || outputBlocked} onClick={copy}>
            <ClipboardCopy size={14} aria-hidden/>{blocked || opinion.status === "可复制" ? tr("复制财务意见")
            : opinion.state === "failed" ? tr("暂无可复制意见") : generated ? tr("复制待复核意见") : opinion.mode === "template" ? tr("待重新生成") : tr("复制原文摘录")}
          </Button>
        </div>
      </header>
      <div className="space-y-5 px-5 py-4">
        {disabled && !busy && <p className="text-sm text-text-2">{"" + tr("保存修订后将自动更新财务意见。") + ""}</p>}
        {busy && <BusyTimer busy startAt={startedAt} prefix="关键信息与财务意见更新中 " className="text-sm text-text-2"/>}
        {!blocked && <>
          {showText && <div className="space-y-2">
            <SectionTitle extra={opinion.template && `${opinion.template.name} · 第 ${opinion.template.published_version} 版`}>{"" + tr("意见正文") + ""}</SectionTitle>
            <OpinionText opinion={opinion}/>
          </div>}
          {(issues.length > 0 || (!opinion.text && generated)) && !options &&
                <IssueCallout title={calloutTitle} issues={issues} tone={opinion.state === "failed" ? "danger" : "warning"}/>}
          {/* 待选择模板时下一步就是选模板，模板区紧跟原因；出了正文再放到核对资料之后 */}
          {chooseFirst && templateFields}
          {opinion.checks.length > 0 && <Fold title={tr("财务规则审核")} extra={checkSummary(opinion.checks)} defaultOpen={unsettled}>
            <CheckList checks={opinion.checks}/>
          </Fold>}
          {opinion.evidence.length > 0 && <Fold title={tr("合同原文依据")} extra={`${opinion.evidence.length} 处`}>
            <div className="space-y-2">{opinion.evidence.map((q, i) => <Quote key={i}>{q}</Quote>)}</div>
          </Fold>}
        </>}
        {!chooseFirst && templateFields}
        {!blocked && opinion.model && <p className="border-t border-border pt-3 text-cap text-text-3">{"" + tr("模型：") + ""}{opinion.model}
          {opinion.generated_at && <>{" " + tr("· 生成于") + " "}{formatBeijingTime(opinion.generated_at, true)}</>}
          {" · "}{"" + tr("用时") + " "}{fmtDuration(opinion.duration_ms)}{" " + tr("· 财务意见不代表合同整体审查通过") + ""}</p>}
      </div>
    </section>);
}
// ---- 关键日期卡片（1.4）：「到期前 N 天/个月」条款推导出的绝对日期 + .ics 日历导出 ----
function DeadlinesCard({ contractId }: {
    contractId: number;
}) {
    const ds = useDesignSystem();
    const [items, setItems] = useState<DeadlineItem[]>([]);
    const [loaded, setLoaded] = useState(false);
    const [downloading, setDownloading] = useState(false);
    useEffect(() => {
        let stale = false;
        setLoaded(false);
        api.getDeadlines(contractId)
            .then((r) => { if (!stale) {
            setItems(r.deadlines);
            setLoaded(true);
        } })
            .catch(() => { if (!stale) {
            setItems([]);
            setLoaded(true);
        } });
        return () => { stale = true; };
    }, [contractId]);
    async function download() {
        setDownloading(true);
        try {
            await api.downloadDeadlinesIcs(contractId);
        }
        catch {
            toast.danger("日历导出失败（无可推导日期或后端离线）。");
        }
        finally {
            setDownloading(false);
        }
    }
    if (!loaded || items.length === 0)
        return null;
    return (<div className={`overflow-hidden border border-border-strong bg-surface ${CARD_RADIUS[ds]}`}>
      <div className="flex items-center border-b border-border-strong bg-surface-2 px-4 py-2.5">
        <span className="text-sm font-medium text-text">{"" + tr("关键日期") + ""}</span>
        <Button type="button" variant="accent" size="sm" onClick={download} disabled={downloading} title={tr("导出 .ics 日历文件（可导入 Outlook/系统日历，当日提醒）")} className="ml-auto">
          {downloading ? <>{"" + tr("导出中…") + " "}<BusyTimer busy={downloading} prefix="" className="tabular-nums"/></> : tr("导出日历 .ics")}
        </Button>
      </div>
      <ul className="divide-y divide-[var(--theme-border)] px-4 py-1">
        {items.map((d, i) => (<li key={i} className="py-2.5">
            <div className="flex items-baseline gap-2">
              <span className="font-mono text-sm font-semibold text-clay">{d.absolute_date}</span>
              <span className="text-sm text-text">{tr(d.label)}</span>
            </div>
            <div className="mt-0.5 text-xs text-text-3" title={d.quote}>{"" + tr("锚点") + " "}{d.anchor} · {d.direction === "before" ? tr("提前") : tr("延后")} {d.offset} {UNIT_LABEL[d.unit] ?? d.unit}
              {d.unit === "business_days" && "（按自然日近似折算）"}
            </div>
          </li>))}
      </ul>
      <div className="border-t border-border px-4 py-2 text-xs leading-relaxed text-text-3">{"" + tr("由「到期/期满 前·后 N 天/月」条款纯日历算术推导（确定性，未经 LLM）；请以原文表述为准。") + "      "}</div>
    </div>);
}
const UNIT_LABEL: Record<string, string> = {
    days: "天", business_days: "个工作日", weeks: "周", months: "个月", years: "年",
};
