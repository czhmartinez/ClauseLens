import { tr } from "@/locale/language";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { toast, BusyTimer, EmptyState } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import { checkUploadSize } from "@/lib/upload";
import { diffTokens } from "@/lib/redlineDiff";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
/* P2.2 合同比对页：上传两份文件（跨格式）或粘贴两段文本 → 条款级差异。
   修改条款用 redlineDiff.diffTokens 做行内增删染色；新增/删除整条款标记。对标法狗狗比对。 */
interface DiffRow {
    kind: string;
    old_text: string;
    new_text: string;
    similarity: number;
}
interface CompareOut {
    added: number;
    deleted: number;
    modified: number;
    unchanged: number;
    old_count: number;
    new_count: number;
    diffs: DiffRow[];
    old_label?: string | null;
    new_label?: string | null;
    old_ocr?: boolean;
    new_ocr?: boolean;
}
const KIND_META: Record<string, {
    label: string;
    cls: string;
}> = {
    added: { label: "新增", cls: "border-success-line bg-success-bg text-success" },
    deleted: { label: "删除", cls: "border-danger-line bg-danger-bg text-danger" },
    modified: { label: "修改", cls: "border-warning-line bg-warning-bg text-warning" },
    same: { label: "未变", cls: "border-border-strong bg-surface-2 text-text-3" },
};
/* 形状/阴影按设计系统分化；clauselens 分支 = 改造前原类名原值（像素级一致）。 */
const CARD_R: Record<DesignSystem, string> = { apple: "rounded-lg" };
const PANEL_R: Record<DesignSystem, string> = { apple: "rounded-md" };
const BTN_R: Record<DesignSystem, string> = { apple: "rounded-md" };
const CHIP_R: Record<DesignSystem, string> = { apple: "rounded" };
const DIFF_R: Record<DesignSystem, string> = { apple: "rounded" };
/* 斜杠透明度类（border-danger-line/50、bg-danger-bg/25）是构建期静态色值，桥接层无法覆写；
   改 color-mix 桥接变量——ClauseLens 下同色值同 alpha，渲染等价。 */
const DEL_PANEL = "border-[color:color-mix(in_srgb,var(--theme-danger-line)_50%,transparent)] bg-[color:color-mix(in_srgb,var(--theme-danger-bg)_25%,transparent)]";
const INS_PANEL = "border-[color:color-mix(in_srgb,var(--theme-success-line)_50%,transparent)] bg-[color:color-mix(in_srgb,var(--theme-success-bg)_25%,transparent)]";
function InlineDiff({ oldText, newText }: {
    oldText: string;
    newText: string;
}) {
    const ds = useDesignSystem();
    const toks = diffTokens(oldText, newText);
    return (<div className="grid grid-cols-1 gap-2 md:grid-cols-2">
      <div className={`${DIFF_R[ds]} border ${DEL_PANEL} px-2.5 py-2`}>
        <div className="eyebrow mb-1 text-danger">{"" + tr("旧") + ""}</div>
        <div className="whitespace-pre-wrap text-[13px] leading-relaxed">
          {toks.map((t, i) => t.type === "ins" ? null
            : t.type === "del" ? <mark key={i} className="rounded bg-danger-bg px-0.5 text-danger line-through">{t.text}</mark>
                : <span key={i} className="text-text-2">{t.text}</span>)}
        </div>
      </div>
      <div className={`${DIFF_R[ds]} border ${INS_PANEL} px-2.5 py-2`}>
        <div className="eyebrow mb-1 text-success">{"" + tr("新") + ""}</div>
        <div className="whitespace-pre-wrap text-[13px] leading-relaxed">
          {toks.map((t, i) => t.type === "del" ? null
            : t.type === "ins" ? <mark key={i} className="rounded bg-success-bg px-0.5 font-medium text-success">{t.text}</mark>
                : <span key={i} className="text-text-2">{t.text}</span>)}
        </div>
      </div>
    </div>);
}
export function ComparePage() {
    const ds = useDesignSystem();
    const [mode, setMode] = useState<"files" | "text">("files");
    const [oldText, setOldText] = useState("");
    const [newText, setNewText] = useState("");
    const [busy, setBusy] = useState(false);
    const [result, setResult] = useState<CompareOut | null>(null);
    const [showSame, setShowSame] = useState(false);
    const oldRef = useRef<HTMLInputElement>(null);
    const newRef = useRef<HTMLInputElement>(null);
    const [oldFile, setOldFile] = useState<File | null>(null);
    const [newFile, setNewFile] = useState<File | null>(null);
    async function runCompare() {
        setBusy(true);
        setResult(null);
        try {
            let out: CompareOut;
            if (mode === "text") {
                if (!oldText.trim() || !newText.trim()) {
                    toast.danger("两段文本都要填");
                    setBusy(false);
                    return;
                }
                out = await api.compareText(oldText, newText);
            }
            else {
                if (!oldFile || !newFile) {
                    toast.danger("请上传两份文件");
                    setBusy(false);
                    return;
                }
                out = await api.compareFiles(oldFile, newFile);
            }
            setResult(out);
        }
        catch {
            toast.danger("比对失败，请检查文件格式或后端是否在线。");
        }
        finally {
            setBusy(false);
        }
    }
    const visible = result?.diffs.filter((d) => showSame || d.kind !== "same") ?? [];
    return (<section className="mx-auto max-w-6xl">
      <div className="mb-1 font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("合同比对") + ""}</div>
      <h1 className="font-serif text-2xl text-text">{"" + tr("多版本 / 跨格式 比对") + ""}</h1>
      <p className="mt-2 text-sm text-text-2">{"" + tr("上传两份合同（Word/PDF/扫描件）或粘贴两段文本，逐条款看新增、删除、修改。") + ""}</p>

      <div className={`mt-4 border border-border-strong bg-surface p-4 ${CARD_R[ds]}`}>
        <div className={`mb-3 flex gap-1 ${""}`}>
          {(["files", "text"] as const).map((m) => (<button key={m} onClick={() => setMode(m)} className={`${BTN_R[ds]} px-3 py-1.5 text-sm ${mode === m ? "bg-clay-tint font-medium text-text" : "text-text-3 hover:text-[var(--theme-text-2)]"}`}>
              {m === "files" ? tr("上传文件") : tr("粘贴文本")}
            </button>))}
        </div>

        {mode === "files" ? (<div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {([["旧版（我方/对方改前）", oldFile, oldRef, setOldFile], ["新版（对方改后）", newFile, newRef, setNewFile]] as const).map(([label, f, ref, setter]) => (<div key={label} className={`${PANEL_R[ds]} border border-dashed border-border-strong px-3 py-3`}>
                <div className="mb-2 text-xs font-medium text-text-2">{tr(label)}</div>
                <button type="button" onClick={() => ref.current?.click()} className={`${BTN_R[ds]} border border-[var(--theme-text)] bg-surface px-3 py-1.5 text-sm text-text hover:bg-[var(--theme-surface-2)]`}>
                  {f ? f.name : tr("选择文件（doc/docx/pdf/txt）")}
                </button>
                <input ref={ref} type="file" accept=".doc,.docx,.pdf,.txt" className="hidden" onChange={(e) => {
                    const f2 = e.target.files?.[0] ?? null;
                    e.target.value = "";
                    const tooBig = f2 ? checkUploadSize(f2) : null;
                    if (tooBig) {
                        toast.danger(tooBig);
                        return;
                    }
                    setter(f2);
                }}/>
              </div>))}
          </div>) : (<div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <textarea value={oldText} onChange={(e) => setOldText(e.target.value)} rows={7} placeholder={tr("旧版合同文本…")} className={`${PANEL_R[ds]} border border-border bg-surface px-3 py-2 font-mono text-[13px] text-text`}/>
            <textarea value={newText} onChange={(e) => setNewText(e.target.value)} rows={7} placeholder={tr("新版合同文本…")} className={`${PANEL_R[ds]} border border-border bg-surface px-3 py-2 font-mono text-[13px] text-text`}/>
          </div>)}

        <div className="mt-3 flex items-center gap-3">
          <Button onClick={() => void runCompare()} disabled={busy}>
            {busy ? tr("比对中…") : tr("开始比对")}
          </Button>
          <BusyTimer busy={busy} className="text-xs text-faint"/>
          <span className="text-xs text-text-3">{"" + tr("扫描件自动本地 OCR（待核对）；比对为纯代码确定性、不调模型。") + ""}</span>
        </div>
      </div>

      {!result && !busy && (<div className="mt-4">
          <EmptyState kind="first" title={tr("条款级差异比对")} hint={tr("左右各贴一段文本或各传一份文件，条款自动对齐，增/删/改/未变染色呈现。")}/>
        </div>)}

      {result && (<div className="mt-4">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium text-text">{"" + tr("比对结果") + ""}</span>
            <span className="text-xs text-text-3">{result.old_label ?? "旧"} vs {result.new_label ?? "新"} · {result.old_count}→{result.new_count}{" " + tr("条款") + ""}</span>
            {(result.old_ocr || result.new_ocr) && <span className={`${CHIP_R[ds]} bg-warning-bg px-1.5 text-xs text-warning`}>{"" + tr("含 OCR 待核对") + ""}</span>}
            <span className={`${CHIP_R[ds]} bg-success-bg px-2 py-0.5 text-xs text-success`}>+{result.added}</span>
            <span className={`${CHIP_R[ds]} bg-danger-bg px-2 py-0.5 text-xs text-danger`}>-{result.deleted}</span>
            <span className={`${CHIP_R[ds]} bg-warning-bg px-2 py-0.5 text-xs text-warning`}>~{result.modified}</span>
            <span className={`${CHIP_R[ds]} bg-surface-2 px-2 py-0.5 text-xs text-text-3`}>={result.unchanged}</span>
            <label className="ml-auto flex items-center gap-1.5 text-xs text-text-3">
              <input type="checkbox" checked={showSame} onChange={(e) => setShowSame(e.target.checked)}/>{" " + tr("显示未变条款") + "            "}</label>
          </div>
          <div className="space-y-2">
            {visible.length === 0 && <EmptyState kind="done" title={tr("无差异条款")} hint={tr("两份文本的条款完全一致；可勾选「显示未变条款」核对。")}/>}
            {visible.map((d, i) => {
                const meta = KIND_META[d.kind] ?? KIND_META.same;
                return (<div key={i} className={`${PANEL_R[ds]} border border-border-strong bg-surface px-3.5 py-3`}>
                  <div className="mb-1.5 flex items-center gap-2">
                    <span className={`${CHIP_R[ds]} border px-1.5 py-0.5 text-xs font-medium ${meta.cls}`}>{tr(meta.label)}</span>
                    {d.kind === "modified" && <span className="font-mono text-xs text-text-3">{"" + tr("相似度") + " "}{(d.similarity * 100).toFixed(0)}%</span>}
                  </div>
                  {d.kind === "modified" ? <InlineDiff oldText={d.old_text} newText={d.new_text}/>
                        : d.kind === "added" ? <div className={`${DIFF_R[ds]} border ${INS_PANEL} whitespace-pre-wrap px-2.5 py-2 text-[13px] text-success`}>{d.new_text}</div>
                            : d.kind === "deleted" ? <div className={`${DIFF_R[ds]} border ${DEL_PANEL} whitespace-pre-wrap px-2.5 py-2 text-[13px] text-danger line-through`}>{d.old_text}</div>
                                : <div className="whitespace-pre-wrap text-[13px] text-text-3">{d.old_text}</div>}
                </div>);
            })}
          </div>
        </div>)}
    </section>);
}
