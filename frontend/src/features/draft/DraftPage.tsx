import { tr } from "@/locale/language";
import { useEffect, useRef, useState, type ChangeEvent, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { Button } from "@/components/ui/Button";
import { toast, BusyTimer, EmptyState } from "@/components/ui/feedback";
import { Select } from "@/components/ui/Select";
import { api, ApiError } from "@/lib/api";
import { checkUploadSize } from "@/lib/upload";
import { AMBIGUOUS_TYPES, contractTypeItems, SENSITIVITIES } from "@/lib/contractTypes";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { DraftStance } from "@/lib/types";
import { useCopilotStore } from "@/store/copilotStore";
import { useDraftStore } from "@/store/draftStore";
interface DraftSel {
    text: string;
    start: number;
    end: number;
    x: number;
    y: number;
}
function readDraftSelection(root: HTMLElement): DraftSel | null {
    const selObj = window.getSelection();
    if (!selObj || selObj.rangeCount === 0)
        return null;
    const range = selObj.getRangeAt(0);
    if (range.collapsed)
        return null;
    if (!root.contains(range.startContainer) || !root.contains(range.endContainer))
        return null;
    const text = selObj.toString();
    if (!text.trim())
        return null;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let pos = 0;
    let start = -1;
    let end = -1;
    let node = walker.nextNode();
    while (node) {
        if (node === range.startContainer)
            start = pos + range.startOffset;
        if (node === range.endContainer)
            end = pos + range.endOffset;
        pos += node.textContent?.length ?? 0;
        node = walker.nextNode();
    }
    if (start < 0 || end < 0)
        return null;
    if (start > end)
        [start, end] = [end, start];
    const r = range.getBoundingClientRect();
    return { text, start, end, x: r.left + r.width / 2, y: r.top };
}
const STANCE_OPTS: {
    value: DraftStance;
    label: string;
}[] = [
    { value: "pro_us", label: "偏我方" },
    { value: "neutral", label: "中性" },
];
// 通用场景键。可选，须与部署方配置的谈判立场场景键相同。
const SCENARIOS = [
    "制造业", "原材料采购", "出口贸易", "技术合作", "技术服务",
    "设备采购", "人力资源",
];
const ROUTE_LABEL: Record<string, string> = { local: "本地（不出境）", domestic: "国产 API · 合规端点", frontier: "前沿 API" };
/* ── 三套设计系统条件映射：clauselens 分支 = 改造前原类名原值（像素级一致）；gemini/chatgpt 走各自圆角语言 ── */
const CARD_RADIUS: Record<DesignSystem, string> = { apple: "rounded-lg" };
const FIELD_RADIUS: Record<DesignSystem, string> = { apple: "rounded-md" };
const BTN_RADIUS: Record<DesignSystem, string> = { apple: "rounded-md" };
const BANNER_RADIUS: Record<DesignSystem, string> = { apple: "rounded-md" };
const SEG_RADIUS: Record<DesignSystem, string> = { apple: "rounded-lg" };
const SEG_ITEM_RADIUS: Record<DesignSystem, string> = { apple: "rounded-md" };
const MENU_RADIUS: Record<DesignSystem, string> = { apple: "rounded-lg" };
const MENU_ITEM_RADIUS: Record<DesignSystem, string> = { apple: "rounded-md" };
/* 悬浮菜单为反色（bg=text）面：clauselens 保留 white/10；新主题暗色下面面变亮，hover 随 --theme-bg 自适应 */
const MENU_ITEM_HOVER: Record<DesignSystem, string> = {
    apple: "hover:bg-white/10",
};
/* warning-700(#9C6C22) ≠ --theme-warning(#C58A2E)，clauselens 保留原色阶原值；新主题换桥接变量 */
const WARN_BOX: Record<DesignSystem, string> = {
    apple: "border-warning-200 bg-warning-50 text-warning-700",
};
const WARN_CHIP: Record<DesignSystem, string> = {
    apple: "bg-warning-50 text-warning-700 ring-1 ring-inset ring-warning-200",
};
const WARN_TEXT: Record<DesignSystem, string> = {
    apple: "text-warning-700",
};
const DANGER_CHIP: Record<DesignSystem, string> = {
    apple: "border-danger/40 bg-danger/10 text-danger",
};
// 粘贴 + 上传解析的输入块
function InputBlock(props: {
    label: string;
    hint?: string;
    value: string;
    rows: number;
    placeholder: string;
    onChange: (v: string) => void;
}) {
    const fileRef = useRef<HTMLInputElement>(null);
    const [parsing, setParsing] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const ds = useDesignSystem();
    async function onFile(e: ChangeEvent<HTMLInputElement>) {
        const file = e.target.files?.[0];
        e.target.value = "";
        if (!file)
            return;
        const tooBig = checkUploadSize(file);
        if (tooBig) {
            setErr(tooBig);
            return;
        }
        setParsing(true);
        setErr(null);
        try {
            const res = await api.parseFile(file);
            props.onChange(res.text);
        }
        catch (e2) {
            let detail = "";
            if (e2 instanceof ApiError) {
                try {
                    detail = String((JSON.parse(e2.message) as {
                        detail?: string;
                    })?.detail ?? "");
                }
                catch { /* 非 JSON */ }
            }
            setErr(e2 instanceof ApiError ? `解析失败（${e2.status}）${detail ? `：${detail}` : ""}` : "解析失败，请检查后端。");
        }
        finally {
            setParsing(false);
        }
    }
    return (<div className="mt-4">
      <div className="mb-1 flex items-center justify-between">
        <label className="text-xs text-text-2">{tr(props.label)}{props.hint && <span className="text-text-3"> · {tr(props.hint)}</span>}</label>
        <button type="button" disabled={parsing} onClick={() => fileRef.current?.click()} className={`${BTN_RADIUS[ds]} border border-border bg-surface px-2.5 py-1 text-[11px] text-text-2 hover:border-[var(--theme-text-3)] hover:text-text disabled:opacity-50`}>
          {parsing ? <>{"" + tr("解析中…") + " "}<BusyTimer busy={parsing} prefix="" className="tabular-nums"/></> : tr("上传文件解析")}
        </button>
        <input ref={fileRef} type="file" accept=".doc,.docx,.pdf,.txt,.md" className="hidden" onChange={onFile}/>
      </div>
      <textarea value={props.value} onChange={(e) => props.onChange(e.target.value)} rows={props.rows} placeholder={tr(props.placeholder)} className={`w-full resize-y ${FIELD_RADIUS[ds]} border border-border bg-paper px-3 py-2 text-sm leading-relaxed`}/>
      {err && <div className="mt-1 text-xs text-danger">{err}</div>}
    </div>);
}
function Segmented<T extends string>(props: {
    value: T;
    opts: {
        value: T;
        label: string;
    }[];
    onChange: (v: T) => void;
}) {
    const ds = useDesignSystem();
    return (<div className={`flex gap-1 ${SEG_RADIUS[ds]} border border-border bg-paper p-1`}>
      {props.opts.map((o) => (<button key={o.value} type="button" onClick={() => props.onChange(o.value)} className={`flex-1 ${SEG_ITEM_RADIUS[ds]} px-3 py-1.5 text-xs ${props.value === o.value ? "bg-[var(--theme-text)] font-medium text-[var(--theme-bg)]" : "text-text-2 hover:text-text"}`}>
          {tr(o.label)}
        </button>))}
    </div>);
}
export function DraftPage() {
    const s = useDraftStore();
    const ds = useDesignSystem();
    const ambiguous = AMBIGUOUS_TYPES.includes(s.ctype);
    return (<section className="mx-auto max-w-3xl pb-10">
      <div className="mb-1 font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("合同起草 · 修订") + ""}</div>
      <h1 className="font-serif text-2xl text-text">{"" + tr("先定红线，再上底稿") + ""}</h1>
      <p className="mt-2 text-sm text-text-2">{"" + tr("① 设定立场与类型 → ② 确认本次必须守住的红线（按类型从内规库自动带出）与签约注意点 → ③ 修订意见 → ④ 底稿（制式模板库 / 上传 / 粘贴），AI 综合内规合规与公司立场产出修订后的完整合同。") + "      "}</p>

      {/* ① 起草设定 */}
      <div className={`mt-6 ${CARD_RADIUS[ds]} border border-border-strong bg-surface p-5 shadow-[var(--theme-shadow-sm)]`}>
        <div className="mb-3 text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("① 起草设定") + ""}</div>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="col-span-1">
            <label className="mb-1 block text-xs text-text-2">{"" + tr("立场") + ""}</label>
            <Segmented value={s.stance} opts={STANCE_OPTS} onChange={s.setStance}/>
          </div>
          <div className="col-span-1">
            <label className="mb-1 block text-xs text-text-2">{"" + tr("合同类型（带出红线/内规）") + ""}</label>
            <Select value={s.ctype} onChange={s.setCtype} className={`w-full ${FIELD_RADIUS[ds]} border border-border bg-surface px-2.5 py-2 text-sm`} options={contractTypeItems("（不选则仅通用合规）")}/>
          </div>
          <div className="col-span-1">
            <label className="mb-1 block text-xs text-text-2">{"" + tr("业态场景（playbook 立场）") + ""}</label>
            <Select value={s.scenario} onChange={s.setScenario} className={`w-full ${FIELD_RADIUS[ds]} border border-border bg-surface px-2.5 py-2 text-sm`} options={[{ value: "", label: tr("（不选则通用立场）") }, ...SCENARIOS.map((x) => ({ value: x, label: tr(x) }))]}/>
          </div>
          <div className="col-span-1">
            <label className="mb-1 block text-xs text-text-2">{"" + tr("敏感度 · 路由") + ""}</label>
            <Select value={s.sensitivity} onChange={s.setSensitivity} className={`w-full ${FIELD_RADIUS[ds]} border border-border bg-surface px-2.5 py-2 text-sm`} options={SENSITIVITIES.map((x) => ({ value: x.value, label: x.label }))}/>
          </div>
        </div>

        {ambiguous && (<div className={`mt-3 ${BANNER_RADIUS[ds]} border ${WARN_BOX[ds]} px-3 py-2 text-xs`}>{"" + tr("「关联交易合同」归属二义性，请二选一：") + "            "}{(["采购", "销售"] as const).map((r) => (<label key={r} className="ml-3 cursor-pointer">
                <input type="radio" className="mr-1 align-middle" checked={s.relation === r} onChange={() => s.setRelation(r)}/>{"" + tr("关联") + ""}{r}
              </label>))}
          </div>)}
      </div>

      {/* ② 红线与注意点（一卡两 tab）+ 自定义要点 */}
      <RedlineCard />

      {/* ③ 修订意见 */}
      <div className={`mt-4 ${CARD_RADIUS[ds]} border border-border-strong bg-surface p-5 shadow-[var(--theme-shadow-sm)]`}>
        <div className="text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("③ 修订意见") + ""}</div>
        <InputBlock label={tr("修订意见")} hint={tr("含内规/常法审核意见、法务意见")} rows={5} value={s.revisions} onChange={s.setRevisions} placeholder={tr("贴入需要落实的修订意见 / 审核结论……（可从审查页复制）")}/>
        <div className="mt-4">
          <label className="mb-1 block text-xs text-text-2">{"" + tr("额外起草指令（可选）") + ""}</label>
          <input value={s.instructions} onChange={(e) => s.setInstructions(e.target.value)} placeholder={tr("如：保持原条款编号、语言更简洁……")} className={`w-full ${FIELD_RADIUS[ds]} border border-border bg-paper px-3 py-2 text-sm`}/>
        </div>
      </div>

      {/* ④ 底稿来源（默认制式模板库） */}
      <SourceCard />

      {s.err && <div className="mt-3 text-xs text-danger">{s.err}</div>}

      <div className="mt-4 flex items-center gap-3">
        <Button onClick={s.run} disabled={s.busy} className="!h-auto py-2.5 disabled:opacity-50">
          {s.busy ? tr("起草中…") : tr("起草合同")}
        </Button>
        {s.busy && <span className="text-xs text-text-2">{"" + tr("按分级路由调用模型 · 涉密走合规端点…") + " "}<BusyTimer busy={s.busy} className="text-faint"/></span>}
      </div>

      {!s.result && !s.busy && (<EmptyState kind="first" title={tr("起草结果会出现在这里")} hint={tr("确认红线、选好底稿来源后点「起草合同」；立场库缺失的维度会如实降级标注，不编造。")}/>)}

      {s.result && <DraftResult />}
    </section>);
}
/* ② 红线与注意点：选定合同类型后按规则库纯代码带出（高危=必须保住；中危=签署前核对），零 LLM 不编造。 */
function RedlineCard() {
    const s = useDraftStore();
    const ds = useDesignSystem();
    const [tab, setTab] = useState<"redlines" | "checkpoints">("redlines");
    if (!s.ctype) {
        return (<div className={`mt-4 ${CARD_RADIUS[ds]} border border-dashed border-border bg-surface p-5`}>
        <div className="text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("② 红线与注意点") + ""}</div>
        <p className="mt-2 text-xs text-text-3">{"" + tr("在 ① 选择合同类型后，自动带出该类型的内规红线（必须保住的核心条款）与签约注意点。") + ""}</p>
      </div>);
    }
    return (<div className={`mt-4 ${CARD_RADIUS[ds]} border border-border-strong bg-surface p-5 shadow-[var(--theme-shadow-sm)]`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("② 红线与注意点") + ""}</span>
        <div className={`ml-auto flex gap-1 ${SEG_RADIUS[ds]} border border-border bg-paper p-0.5`}>
          {([["redlines", `红线 ${s.selectedRedlines.length}/${s.redlines.length}`],
            ["checkpoints", `签约注意点 ${s.checkpoints.length}`]] as const).map(([v, label]) => (<button key={v} type="button" onClick={() => setTab(v)} className={`${SEG_ITEM_RADIUS[ds]} px-2.5 py-1 text-xs ${tab === v ? "bg-[var(--theme-text)] font-medium text-[var(--theme-bg)]" : "text-text-2 hover:text-text"}`}>
              {label}
            </button>))}
        </div>
      </div>

      {s.redlinesBusy && <div className="mt-3 text-xs text-text-3">{"" + tr("按合同类型聚合内规规则中…") + ""}</div>}
      {s.redlinesErr && <div className="mt-3 text-xs text-danger">{s.redlinesErr}</div>}

      {!s.redlinesBusy && !s.redlinesErr && tab === "redlines" && (<div className="mt-3">
          {s.redlines.length === 0 ? (<p className="text-xs text-text-3">{"" + tr("该类型未匹配到内规高危规则（或类型未建规则索引），按通用合规起草。") + ""}</p>) : (<>
              {s.positionsFilled === 0 && (<div className={`mb-2 ${BANNER_RADIUS[ds]} border ${WARN_BOX[ds]} px-3 py-2 text-xs`}>{"" + tr("playbook 立场库待法务填充：以下为该类型内规高危要求（事实清单），立场文字缺失不编造。") + "                "}</div>)}
              <div className="mb-1.5 flex items-center gap-3 text-xs text-text-3">{"" + tr("默认全选（高危=必须保住；显式取消才放松）") + "                "}<button type="button" className="text-clay hover:underline" onClick={() => s.setAllRedlines(true)}>{"" + tr("全选") + ""}</button>
                <button type="button" className="hover:text-text" onClick={() => s.setAllRedlines(false)}>{"" + tr("清空") + ""}</button>
              </div>
              <div className="space-y-1.5">
                {s.redlines.map((r) => (<label key={r.rule_id} className={`flex cursor-pointer items-start gap-2 ${FIELD_RADIUS[ds]} border border-border bg-paper px-3 py-2`}>
                    <input type="checkbox" className="mt-1" checked={s.selectedRedlines.includes(r.rule_id)} onChange={() => s.toggleRedline(r.rule_id)}/>
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className={`px-1.5 py-0.5 text-[10px] font-medium ${DANGER_CHIP[ds]} rounded`}>{"" + tr("高危 · 红线") + ""}</span>
                        <span className="text-sm font-medium text-text">{r.name}</span>
                        {r.owner_dept && <span className="text-[10px] text-text-3">{"" + tr("归口") + " "}{r.owner_dept}</span>}
                      </span>
                      <span className="mt-0.5 block text-xs leading-relaxed text-text-3">{r.condition}</span>
                      {r.position && <span className={`mt-0.5 block text-xs ${WARN_TEXT[ds]}`}>{"" + tr("公司立场：") + ""}{r.position}</span>}
                    </span>
                  </label>))}
              </div>
            </>)}
          <div className="mt-4">
            <label className="mb-1 block text-xs text-text-2">{"" + tr("自定义补充要点（可选）") + ""}</label>
            <textarea value={s.keyPoints} onChange={(e) => s.setKeyPoints(e.target.value)} rows={3} placeholder={tr("本次起草必须体现的关键点，如：付款货到 30 天、IP 归我方……")} className={`w-full resize-y ${FIELD_RADIUS[ds]} border border-border bg-paper px-3 py-2 text-sm leading-relaxed`}/>
          </div>
        </div>)}

      {!s.redlinesBusy && !s.redlinesErr && tab === "checkpoints" && (<div className="mt-3">
          {s.checkpoints.length === 0 ? (<p className="text-xs text-text-3">{"" + tr("该类型无中危规则提示。") + ""}</p>) : (<>
              <div className="mb-1.5 text-xs text-text-3">{"" + tr("签署前需逐条核对的点（该类型中危内规，纯代码带出）：") + ""}</div>
              <div className="space-y-1.5">
                {s.checkpoints.map((c) => (<div key={c.rule_id} className={`${FIELD_RADIUS[ds]} border border-border bg-paper px-3 py-2`}>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className={`px-1.5 py-0.5 text-[10px] font-medium ${WARN_CHIP[ds]} rounded`}>{"" + tr("注意") + ""}</span>
                      <span className="text-sm font-medium text-text">{c.name}</span>
                      {c.owner_dept && <span className="text-[10px] text-text-3">{"" + tr("归口") + " "}{c.owner_dept}</span>}
                    </div>
                    <div className="mt-0.5 text-xs leading-relaxed text-text-3">{c.note}</div>
                  </div>))}
              </div>
            </>)}
        </div>)}
    </div>);
}
/* ④ 底稿来源：默认制式模板库（产品决策拍板），上传/粘贴为备选；大段粘贴框不再占首屏。 */
function SourceCard() {
    const s = useDraftStore();
    const ds = useDesignSystem();
    const fileRef = useRef<HTMLInputElement>(null);
    const [templates, setTemplates] = useState<import("@/lib/types").ContractTemplate[]>([]);
    const [tplErr, setTplErr] = useState<string | null>(null);
    useEffect(() => {
        let alive = true;
        api.listTemplates({ active: true })
            .then((r) => { if (alive)
            setTemplates(r.items); })
            .catch(() => { if (alive)
            setTplErr("模板库加载失败"); });
        return () => { alive = false; };
    }, []);
    const visibleTemplates = s.ctype
        ? templates.filter((t) => t.ctype === s.ctype || t.ctype == null)
        : templates;
    const loaded = s.sourceLabel && s.template.trim();
    return (<div className={`mt-4 ${CARD_RADIUS[ds]} border border-border-strong bg-surface p-5 shadow-[var(--theme-shadow-sm)]`}>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("④ 底稿来源") + ""}</span>
        <div className="ml-auto w-72">
          <Segmented value={s.sourceMode} onChange={s.setSourceMode} opts={[{ value: "library", label: "制式模板库" }, { value: "upload", label: "上传文件" }, { value: "paste", label: "粘贴原文" }]}/>
        </div>
      </div>

      {s.sourceMode === "library" && (<div>
          <Select value={s.templateId ? String(s.templateId) : ""} disabled={s.sourceBusy} onChange={(v) => { const id = Number(v); if (id)
            void s.applyLibraryTemplate(id);
        else
            s.clearSource(); }} className={`w-full ${FIELD_RADIUS[ds]} border border-border bg-surface px-2.5 py-2 text-sm`} options={[
                { value: "", label: `（选择制式模板${s.ctype ? " · 已按合同类型过滤" : ""}）` },
                ...visibleTemplates.map((t) => ({ value: String(t.id), label: `${t.name}${t.version ? ` · v${t.version}` : ""}（${t.n_chars} 字）` })),
            ]}/>
          {tplErr && <div className="mt-1 text-xs text-danger">{tplErr}</div>}
          {!tplErr && templates.length > 0 && visibleTemplates.length === 0 && (<div className={`mt-2 ${BANNER_RADIUS[ds]} border ${WARN_BOX[ds]} px-3 py-2 text-xs`}>{"" + tr("模板库暂无「") + ""}{s.ctype}{"" + tr("」类型模板，可切换 上传文件 / 粘贴原文，或先到「制式模板」页维护。") + "            "}</div>)}
        </div>)}

      {s.sourceMode === "upload" && (<div>
          <button type="button" disabled={s.sourceBusy} onClick={() => fileRef.current?.click()} className={`${BTN_RADIUS[ds]} border border-border bg-surface px-3 py-2 text-sm text-text-2 hover:border-[var(--theme-text-3)] hover:text-text disabled:opacity-50`}>
            {s.sourceBusy ? <>{"" + tr("解析中…") + " "}<BusyTimer busy={s.sourceBusy} prefix="" className="tabular-nums"/></> : tr("选择文件（doc / docx / pdf / txt / md）")}
          </button>
          <input ref={fileRef} type="file" accept=".doc,.docx,.pdf,.txt,.md" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f)
            void s.applyUploadFile(f); }}/>
        </div>)}

      {s.sourceMode === "paste" && (<textarea value={s.template} onChange={(e) => s.setTemplate(e.target.value)} rows={8} placeholder={tr("贴入公司或对方的合同模板、或上一版合同正文……")} className={`w-full resize-y ${FIELD_RADIUS[ds]} border border-border bg-paper px-3 py-2 text-sm leading-relaxed`}/>)}

      {s.sourceErr && <div className="mt-2 text-xs text-danger">{s.sourceErr}</div>}

      {loaded && (<div className={`mt-3 ${FIELD_RADIUS[ds]} border border-border bg-paper px-3 py-2`}>
          <div className="flex items-center gap-2 text-xs">
            <span className="font-medium text-text">{"" + tr("已载入底稿：") + ""}{s.sourceLabel || `${s.template.length} 字`}</span>
            {s.sourceMode !== "paste" && (<button type="button" className="ml-auto text-text-3 hover:text-danger" onClick={s.clearSource}>{"" + tr("清除") + ""}</button>)}
          </div>
          <details className="mt-1">
            <summary className="cursor-pointer text-[12.5px] text-text-3 hover:text-text">{"" + tr("预览内容") + ""}</summary>
            <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap text-[13px] leading-relaxed text-text-3">
              {s.template.slice(0, 1500)}{s.template.length > 1500 ? tr("……（后略）") : ""}
            </pre>
          </details>
        </div>)}
    </div>);
}
function DraftResult() {
    const result = useDraftStore((st) => st.result)!;
    const editedDraft = useDraftStore((st) => st.editedDraft);
    const rewrite = useDraftStore((st) => st.rewrite);
    const lastApplied = useDraftStore((st) => st.lastApplied);
    const sensitivity = useDraftStore((st) => st.sensitivity);
    const requestRewrite = useDraftStore((st) => st.requestRewrite);
    const copilotRun = useCopilotStore((st) => st.run);
    const ds = useDesignSystem();
    const [copied, setCopied] = useState(false);
    const [showMissing, setShowMissing] = useState(false);
    const [sel, setSel] = useState<DraftSel | null>(null);
    const surfaceRef = useRef<HTMLDivElement>(null);
    const playbookEmpty = result.playbook_used.length === 0;
    const draftCtx = { contractId: null, matchedCategory: result.matched_category, fullText: editedDraft, sensitivity };
    async function copyDraft() {
        try {
            await navigator.clipboard.writeText(editedDraft);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
        }
        catch {
            setCopied(false);
        }
    }
    async function exportDocx() {
        try {
            await api.exportDraftDocx({
                draft_text: editedDraft,
                title: result.ctype ? `${result.ctype}（修订版）` : "合同（修订版）",
                changes: result.changes,
                open_items: result.open_items,
            });
        }
        catch {
            toast.danger("导出失败，请检查后端是否在线。");
        }
    }
    function onSurfaceMouseUp() {
        if (surfaceRef.current)
            setSel(readDraftSelection(surfaceRef.current));
    }
    // 右键提问（反馈 5）：右键点落在选区上时接管 contextmenu 出同一菜单；选区外放行原生菜单。
    function onSurfaceContextMenu(e: ReactMouseEvent<HTMLDivElement>) {
        const root = surfaceRef.current;
        if (!root)
            return;
        const s = window.getSelection();
        if (!s || s.rangeCount === 0 || !s.toString().trim())
            return;
        const r = s.getRangeAt(0).getBoundingClientRect();
        if (e.clientX < r.left - 8 || e.clientX > r.right + 8 || e.clientY < r.top - 8 || e.clientY > r.bottom + 8)
            return;
        e.preventDefault();
        setSel(readDraftSelection(root));
    }
    function runOther(action: string) {
        if (!sel)
            return;
        void copilotRun(action, sel.text, undefined, draftCtx);
        setSel(null);
    }
    if (result.ambiguous) {
        return (<div className={`mt-6 ${CARD_RADIUS[ds]} border ${WARN_BOX[ds]} p-5 text-sm`}>{"" + tr("合同类型「") + ""}{result.ctype}{"" + tr("」存在归属二义性，请在上方选择关联方向（采购 / 销售）后重新起草。") + "      "}</div>);
    }
    return (<div className="mt-6">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("起草结果") + ""}</span>
        <Badge>{ROUTE_LABEL[result.route ?? ""] ?? result.route ?? "—"}</Badge>
        {result.matched_category && <Badge>{"" + tr("规则集") + " "}{result.matched_category}</Badge>}
        <Badge>{STANCE_OPTS.find((x) => x.value === result.stance)?.label ?? result.stance}</Badge>
        {(result.redlines_applied?.length ?? 0) > 0 && (<span title={result.redlines_applied!.join("、")}>
            <Badge>{"" + tr("守住红线") + " "}{result.redlines_applied!.length}{" " + tr("条") + ""}</Badge>
          </span>)}
        {result.needs_human_review && (<span className={`rounded-full border px-2 py-0.5 text-xs font-medium ${DANGER_CHIP[ds]}`}>{"" + tr("需人工 / 外部律所复核") + "          "}</span>)}
      </div>

      <div className={`mt-3 ${BANNER_RADIUS[ds]} border px-3 py-2 text-xs ${playbookEmpty ? WARN_BOX[ds] : "border-[var(--theme-success)] text-success"}`}>
        {result.playbook_status}
      </div>

      {result.changes.length > 0 && (<ListCard title={tr("本次改动 / 落实")} tone="low" items={result.changes}/>)}
      {result.open_items.length > 0 && (<ListCard title={tr("未落实 / 需人工核实")} tone="med" items={result.open_items}/>)}

      {/* 完整初稿（可划选 → 副驾改写 → 确认应用） */}
      <div className={`mt-5 ${CARD_RADIUS[ds]} border border-border-strong bg-paper shadow-[var(--theme-shadow-sm)]`}>
        <div className="flex items-center justify-between border-b border-border px-4 py-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-xs uppercase tracking-widest text-text-3">{"" + tr("修订后完整合同") + ""}</span>
            <span className="font-mono text-[10px] uppercase tracking-widest text-clay">{"" + tr("划选可让副驾改写") + ""}</span>
          </div>
          <div className="flex gap-2">
            <Button onClick={exportDocx} variant="secondary" size="sm">{"" + tr("导出 Word") + "            "}</Button>
            <Button onClick={copyDraft} size="sm">
              {copied ? tr("已复制") : tr("复制全文")}
            </Button>
          </div>
        </div>
        <div ref={surfaceRef} onMouseUp={onSurfaceMouseUp} onContextMenu={onSurfaceContextMenu} className="max-h-[460px] cursor-text select-text overflow-auto whitespace-pre-wrap px-4 py-3 text-sm leading-relaxed text-text">
          {editedDraft
            ? <DraftBody text={editedDraft} applied={lastApplied}/>
            : <span className="text-text-3">{"" + tr("（未生成初稿，请重试或转人工）") + ""}</span>}
        </div>
      </div>

      {sel && !rewrite && (<div style={{ position: "fixed", left: sel.x, top: Math.max(8, sel.y - 44), transform: "translateX(-50%)", zIndex: 50 }} className={`flex gap-0.5 ${MENU_RADIUS[ds]} bg-[var(--theme-text)] p-1 shadow-[var(--theme-shadow-lg)]`} onMouseDown={(e) => e.preventDefault()}>
          <button onMouseDown={(e) => { e.preventDefault(); void navigator.clipboard.writeText(sel.text); setSel(null); }} className={`${MENU_ITEM_RADIUS[ds]} px-2.5 py-1 text-[11.5px] text-[var(--theme-bg)] ${MENU_ITEM_HOVER[ds]}`}>{"" + tr("复制") + ""}</button>
          <button onMouseDown={(e) => { e.preventDefault(); void requestRewrite(sel.text, sel.start, sel.end); setSel(null); }} className={`${MENU_ITEM_RADIUS[ds]} px-2.5 py-1 text-[11.5px] text-[var(--theme-bg)] ${MENU_ITEM_HOVER[ds]}`}>{"" + tr("改写并应用") + ""}</button>
          <button onMouseDown={(e) => { e.preventDefault(); runOther("explain"); }} className={`${MENU_ITEM_RADIUS[ds]} px-2.5 py-1 text-[11.5px] text-[var(--theme-bg)] ${MENU_ITEM_HOVER[ds]}`}>{"" + tr("解释") + ""}</button>
          <button onMouseDown={(e) => { e.preventDefault(); runOther("find_internal"); }} className={`${MENU_ITEM_RADIUS[ds]} px-2.5 py-1 text-[11.5px] text-[var(--theme-bg)] ${MENU_ITEM_HOVER[ds]}`}>{"" + tr("找内规") + ""}</button>
          <button onMouseDown={(e) => { e.preventDefault(); runOther("find_legal"); }} className={`${MENU_ITEM_RADIUS[ds]} px-2.5 py-1 text-[11.5px] text-[var(--theme-bg)] ${MENU_ITEM_HOVER[ds]}`}>{"" + tr("找常法") + ""}</button>
        </div>)}

      {rewrite && <RewritePreview />}

      {result.missing_positions.length > 0 && (<div className="mt-3">
          <button onClick={() => setShowMissing((v) => !v)} className="text-xs text-text-2 underline-offset-2 hover:underline">
            {showMissing ? tr("收起") : tr("展开")}{"" + tr("待 playbook 填充立场的内规维度（") + ""}{result.missing_positions.length}{" " + tr("项）") + "          "}</button>
          {showMissing && (<div className="mt-2 flex flex-wrap gap-1.5">
              {result.missing_positions.map((m, i) => (<span key={i} className={`${BANNER_RADIUS[ds]} px-2 py-0.5 text-xs ${WARN_CHIP[ds]}`}>{m}</span>))}
            </div>)}
        </div>)}

      {result.disclaimers.length > 0 && (<div className={`mt-4 ${BANNER_RADIUS[ds]} border border-border-strong bg-surface px-3 py-2 text-xs leading-relaxed text-text-3`}>
          {result.disclaimers.map((d, i) => <div key={i}>· {d}</div>)}
        </div>)}
    </div>);
}
function ListCard({ title, tone, items }: {
    title: string;
    tone: "low" | "med";
    items: string[];
}) {
    const ds = useDesignSystem();
    const cls = tone === "low" ? "border-[var(--theme-success)] text-success" : WARN_BOX[ds];
    const tcls = tone === "low" ? "text-success" : WARN_TEXT[ds];
    return (<div className={`mt-3 ${BANNER_RADIUS[ds]} border px-3.5 py-3 ${cls}`}>
      <div className={`mb-1 text-sm font-medium ${tcls}`}>{title}（{items.length}）</div>
      <ul className="space-y-1">
        {items.map((it, i) => <li key={i} className={`text-sm ${tcls}`}>· {it}</li>)}
      </ul>
    </div>);
}
function Badge(props: {
    children: ReactNode;
}) {
    return <span className="rounded-full border border-border-strong bg-surface px-2 py-0.5 font-mono text-xs text-text-2">{props.children}</span>;
}
function DraftBody({ text, applied }: {
    text: string;
    applied: {
        start: number;
        end: number;
    } | null;
}) {
    if (!applied || applied.start >= applied.end || applied.end > text.length) {
        return <>{text}</>;
    }
    return (<>
      {text.slice(0, applied.start)}
      <mark className="rounded bg-[var(--theme-success-bg)] px-0.5 text-success ring-1 ring-inset ring-[color:color-mix(in_srgb,var(--theme-success)_30%,transparent)]">{text.slice(applied.start, applied.end)}</mark>
      {text.slice(applied.end)}
    </>);
}
function RewritePreview() {
    const rewrite = useDraftStore((st) => st.rewrite)!;
    const applyRewrite = useDraftStore((st) => st.applyRewrite);
    const cancelRewrite = useDraftStore((st) => st.cancelRewrite);
    const ds = useDesignSystem();
    return (<div className={`mt-3 ${CARD_RADIUS[ds]} border border-[var(--theme-primary-soft)] bg-surface p-3 shadow-[var(--theme-shadow-sm)]`}>
      <div className="mb-2 flex items-center gap-2">
        <span className="font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("副驾改写 · 替换前确认") + ""}</span>
        <span className="idb cand text-clay">{"" + tr("AI 建议") + ""}</span>
      </div>
      {rewrite.busy && <div className="text-xs text-text-3">{"" + tr("副驾改写中…") + " "}<BusyTimer busy={rewrite.busy} className="text-faint"/></div>}
      {rewrite.error && <div className="text-xs text-danger">{rewrite.error}</div>}
      {!rewrite.busy && rewrite.revised && (<>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <div className="mb-1 flex items-center gap-1.5">
                <span className="rim-draft inline-block h-2 w-2 rounded-full"/>
                <span className="text-xs text-text-3">{"" + tr("原文（选区）") + ""}</span>
              </div>
              <div className={`whitespace-pre-wrap ${BANNER_RADIUS[ds]} border border-border-strong bg-surface px-2 py-1.5 text-sm text-text`}>{rewrite.selection}</div>
            </div>
            <div>
              <div className="mb-1 flex items-center justify-between">
                <div className="flex items-center gap-1.5">
                  <span className="rim-verified inline-block h-2 w-2 rounded-full"/>
                  <span className="text-xs text-text-3">{"" + tr("改写 · AI 建议") + ""}</span>
                </div>
                <span className="idb cand text-clay">AI draft</span>
              </div>
              <div className={`whitespace-pre-wrap ${BANNER_RADIUS[ds]} border border-border-strong bg-paper px-2 py-1.5 text-sm text-text ring-1 ring-inset ring-[color:color-mix(in_srgb,var(--theme-success)_20%,transparent)]`}>{rewrite.revised}</div>
            </div>
          </div>
          {rewrite.rationale && <div className="mt-1.5 text-xs text-text-2">{"" + tr("理由：") + ""}{rewrite.rationale}</div>}
        </>)}
      <div className="mt-2 flex items-center gap-2">
        <Button disabled={rewrite.busy || !rewrite.revised} onClick={applyRewrite} size="sm" className="disabled:opacity-50">{"" + tr("应用替换") + ""}</Button>
        <Button onClick={cancelRewrite} variant="secondary" size="sm">{"" + tr("取消") + ""}</Button>
        <span className="text-xs text-text-3">{"" + tr("应用属可见改动，替换前需确认，不会静默改原文。") + ""}</span>
      </div>
    </div>);
}
