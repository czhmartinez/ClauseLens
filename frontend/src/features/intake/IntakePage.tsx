import {tr, trf} from "@/locale/language";
import { useEffect, useRef, useState, type ChangeEvent, type ClipboardEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { api, ApiError } from "@/lib/api";
import { AMBIGUOUS_TYPES, COMMON_TYPES, contractTypeItems, SENSITIVITIES } from "@/lib/contractTypes";
import { importDocxHtml } from "@/lib/docx";
import { sanitizeHtml } from "@/lib/htmlSanitize";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { checkUploadSize } from "@/lib/upload";
import type { ContractOut, ContractTemplate, DuplicateHit, FactsSummary, KeyInfoResponse, ReviewResult, StandardSignals, TextRepair } from "@/lib/types";
import { CrossClauseHints } from "@/components/CrossClauseHints";
import { CtypeWarningBanner } from "@/components/CtypeWarningBanner";
import { DeviationBanner } from "@/components/DeviationBanner";
import { STAFF_ROLES } from "@/lib/features";
import { useAuthStore } from "@/store/authStore";
import { StepTip } from "@/components/help/StepTip";
import { StuckBanner } from "@/components/help/StuckBanner";
import { STEP_TIPS } from "@/content/help/stepTips";
import { StepFlow, type FlowStep } from "./StepFlow";
import { BusinessContextCard } from "@/features/review/components/BusinessContextCard";
import { AttachmentPanel } from "@/features/attachments/AttachmentPanel";
import { Button } from "@/components/ui/Button";
import { Dialog, DialogBody, DialogFooter, DialogHeader } from "@/components/ui/Dialog";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { fmtElapsedMs, toast } from "@/components/ui/feedback";
import { Hint } from "@/components/ui/Hint";
import { Select } from "@/components/ui/Select";
import { CompanyVerifyPanel } from "@/features/review/components/CompanyVerifyPanel";
import { scrollToText } from "@/features/review/components/jumpDoc";
import { FORM_CONSUMED, LANDING_CONSUMED, decideDeepLink, stripDeepLink } from "@/features/intake/deepLink";
import { useIntakeStore, type OneClickScope } from "@/store/intakeStore";
import { useKeyInfoStore } from "@/store/keyInfoStore";
import { useFeatureVisible } from "@/store/featureStore";
import { useOcrStore } from "@/store/ocrStore";
import { useReviewStore } from "@/store/reviewStore";
import { useRevisionStore } from "@/store/revisionStore";
function fmtMs(ms: number | null | undefined): string {
    if (ms === null || ms === undefined)
        return "—";
    return fmtElapsedMs(ms);
}
// 《数据处理与授权声明》全文查看（合规改造）：点击弹出声明全文（取自后端，保证与审计留痕同版本）。
function NoticeLink() {
    const [open, setOpen] = useState(false);
    const [notice, setNotice] = useState<{
        version: string;
        text: string;
    } | null>(null);
    useEffect(() => {
        if (!open || notice)
            return;
        api.getDataNotice().then(setNotice).catch(() => setNotice({ version: "", text: "声明加载失败，请稍后重试。" }));
    }, [open, notice]);
    return (<>
      <button type="button" className="mx-0.5 underline decoration-dotted underline-offset-2 hover:text-text-1" onClick={(e) => { e.preventDefault(); setOpen(true); }}>{"" + tr("《数据处理与授权声明》") + ""}</button>
      <Dialog open={open} onClose={() => setOpen(false)} className="max-w-lg">
        <DialogHeader>
          <span className="text-sm font-semibold text-text">{"" + tr("数据处理与授权声明") + ""}{notice?.version ? `（${notice.version}）` : ""}</span>
        </DialogHeader>
        <DialogBody className="max-h-[60vh] overflow-auto">
          <span className="block whitespace-pre-wrap text-sm leading-relaxed text-text-2">{notice?.text ?? "加载中…"}</span>
        </DialogBody>
        <DialogFooter className="flex justify-end">
          <Button variant="secondary" onClick={() => setOpen(false)}>{"" + tr("关闭") + ""}</Button>
        </DialogFooter>
      </Dialog>
    </>);
}
// ── 主题化映射（clauselens 分支 = 原类名原值，像素级不变）─────────────────────
// 表单控件圆角镜像 ui/Input；按钮圆角镜像 ui/Button。
const INPUT_R: Record<DesignSystem, string> = { apple: "rounded-md" };
const BTN_R: Record<DesignSystem, string> = { apple: "rounded-md" };
// 面板/内盒圆角走桥接变量（clauselens 值 == rounded-lg/rounded-md 的 8px/6px）。
const PANEL_R = "rounded-[var(--theme-radius-lg)]";
const BOX_R = "rounded-[var(--theme-radius-md)]";
// 面板阴影：桥接变量（clauselens 值 == tailwind shadow-sm；Gemini 弥散柔影、ChatGPT 描边式阴影）。
const PANEL_SHADOW = { boxShadow: "var(--theme-shadow-sm)" } as const;
// 浅底 40% 透明度：桥接变量 + color-mix（与 ClauseLens 原 rgba 完全等价，新主题跟随各自令牌）。
const SOFT_BG_40 = "bg-[color-mix(in_srgb,var(--theme-primary-soft)_40%,transparent)]";
const WARN_BG_40 = "bg-[color-mix(in_srgb,var(--theme-warning-bg)_40%,transparent)]";
// 次级按钮配色/hover：hover: 变体不在桥接覆写范围内，换桥接变量（clauselens 值相同）。
const BTN_2ND = "border border-border bg-surface text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)] disabled:opacity-50";
// warning 深文字：clauselens 保留 warning-700 原值（#9C6C22），新主题用桥接 warning 色。
const warnText = () => ("text-warning-700");
function escapeHtml(text: string): string {
    return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
// 原文预览：不受控 contenteditable（避免光标跳动），挂载时从 store 恢复，输入回写 store。
// 导入文件 / 重新接入时由父组件改 key 强制重挂以刷新内容。粘贴 Word 时走 onPaste sanitize：
// 白名单保留 table/tr/td/p/strong 等结构标签；剥 Word 的 mso-*、内联 border:none、外链资源——
// 避免内联 style 覆盖 CSS 边框（截图 5 现象的真因），同时落库的 HTML 也干净（防御 XSS 双保险）。
function RichOriginal({ onInput }: {
    onInput: (text: string, html: string) => void;
}) {
    const ds = useDesignSystem();
    const ref = useRef<HTMLDivElement>(null);
    useEffect(() => {
        const el = ref.current;
        if (!el)
            return;
        const s = useIntakeStore.getState();
        if (s.originalHtml)
            el.innerHTML = s.originalHtml;
        // PDF / 扫描件没有富文本，正文按行显示（textContent 在这个容器里会把换行压成空格，整份合同挤成一段）
        else if (s.text)
            el.innerHTML = escapeHtml(s.text).replace(/\r?\n/g, "<br>");
        else
            el.innerHTML = "";
    }, []);
    function onPaste(e: ClipboardEvent<HTMLDivElement>) {
        const dt = e.clipboardData;
        if (!dt)
            return;
        const html = dt.getData("text/html");
        const text = dt.getData("text/plain");
        // 优先 sanitize HTML 走 execCommand insertHTML（光标定位 / 撤销栈仍正常）。
        // sanitize 后为空时退到纯文本（同样保留浏览器原生光标行为）。
        if (html && html.trim()) {
            const clean = sanitizeHtml(html);
            if (clean) {
                e.preventDefault();
                document.execCommand("insertHTML", false, clean);
                const el = ref.current;
                if (el)
                    onInput(el.innerText, el.innerHTML);
                return;
            }
        }
        if (text) {
            e.preventDefault();
            // 纯文本里的换行用 <br> 还原（execCommand 'insertText' 在 contenteditable 兼容差）
            document.execCommand("insertHTML", false, escapeHtml(text).replace(/\r?\n/g, "<br>"));
            const el = ref.current;
            if (el)
                onInput(el.innerText, el.innerHTML);
        }
    }
    return (<div ref={ref} contentEditable suppressContentEditableWarning data-ph={tr("在此粘贴合同正文（支持从 Word 粘贴，保留表格）……或点上方「导入文档」")} onPaste={onPaste} onInput={() => { const el = ref.current; if (el)
        onInput(el.innerText, el.innerHTML); }} className={`rich-original min-h-0 w-full flex-1 overflow-auto ${INPUT_R[ds]} border border-border bg-paper px-3 py-2 text-sm leading-relaxed focus:outline-none focus:ring-1 focus:ring-[color-mix(in_srgb,var(--theme-primary)_40%,transparent)]`}/>);
}
function Row({ k, v }: {
    k: string;
    v: ReactNode;
}) {
    return (<div className="flex gap-2 text-sm">
      <span className="w-16 shrink-0 text-text-3">{k}</span>
      <span className="min-w-0 flex-1 text-text ink-fact">{v}</span>
    </div>);
}
const REPAIR_KIND_LABEL: Record<string, string> = {
    ocr_typo: "OCR 误识别", typo: "错别字", number: "数字", date: "日期", other: "其他",
};
// 文本修复（内容解析内涵扩充）：AI 结合上下文修复 OCR/错别字，逐点 exact 校验（编造自动丢弃）。
// 两档：已应用（进审查输入）/ 待确认（数字·日期类默认待确认——改错会污染价税勾稽输入，须人工采纳）。
// 保存 = 回传完整列表，服务端按同口径门控重建 cleaned_text（与解析落库同一 apply_repairs）。
function TextRepairSection({ repairs }: {
    repairs: TextRepair[];
}) {
    const ds = useDesignSystem();
    const saveTextRepairs = useIntakeStore((s) => s.saveTextRepairs);
    const [items, setItems] = useState<TextRepair[] | null>(null); // null=未改动，跟随服务端数据
    const [saving, setSaving] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const list = items ?? repairs;
    const applied = list.filter((r) => r.applied);
    const pending = list.filter((r) => !r.applied);
    const dirty = items !== null;
    const toggle = (original: string, applied: boolean) => setItems(list.map((r) => (r.original === original ? { ...r, applied } : r)));
    const row = (r: TextRepair, actions: ReactNode) => (<div key={r.original} className={`${BOX_R} border border-border-strong bg-surface-2 px-3 py-2 text-sm`}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-text-3 line-through decoration-danger/60">{r.original}</span>
        <span className="text-text-3">→</span>
        <span className="font-medium text-text">{r.corrected}</span>
        <span className={`${"rounded-md"} bg-[var(--theme-warning-bg)] px-1.5 py-0.5 text-[10px] font-medium ${warnText()}`}>
          {REPAIR_KIND_LABEL[r.kind] ?? r.kind}
        </span>
        {actions}
      </div>
      {r.reason && <div className="mt-0.5 text-xs text-text-3">{r.reason}</div>}
    </div>);
    return (<div>
      <div className="mb-1.5 flex items-center gap-2 text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("文本修复") + "        "}<span className="normal-case tracking-normal text-text-3">{"" + tr("已应用") + " "}{applied.length}{" " + tr("· 待确认") + " "}{pending.length}</span>
        <Hint text={tr("语言表述可能因 OCR 或错别字影响原意：AI 结合上下文推测正确表达并逐点列出，原文片段经 exact 校验（编造的自动丢弃）。数字/日期类默认待确认——改错会污染价税勾稽输入，须人工采纳后才进审查文本。")} termKey="文本修复" side="bottom"/>
      </div>
      <div className="space-y-1.5">
        {applied.map((r) => row(r, <button type="button" onClick={() => toggle(r.original, false)} className="ml-auto text-xs text-text-3 hover:text-danger">{"" + tr("驳回") + ""}</button>))}
        {pending.map((r) => row(r, <span className="ml-auto flex shrink-0 gap-2">
            <button type="button" onClick={() => toggle(r.original, true)} className="text-xs font-medium text-clay hover:underline">{"" + tr("采纳") + ""}</button>
            <button type="button" onClick={() => toggle(r.original, false)} className="text-xs text-text-3 hover:text-danger">{"" + tr("驳回") + ""}</button>
          </span>))}
      </div>
      <div className="mt-1.5 flex items-center gap-3">
        <button type="button" disabled={!dirty || saving} onClick={() => {
            setSaving(true);
            setErr(null);
            void saveTextRepairs(list)
                .then(() => setItems(null))
                .catch((e) => setErr(e instanceof ApiError ? `保存失败（${e.status}）` : "保存失败，请检查后端是否运行。"))
                .finally(() => setSaving(false));
        }} className={`${BTN_R[ds]} ${BTN_2ND} px-2.5 py-1 text-xs font-medium disabled:opacity-40`}>
          {saving ? tr("保存中…") : dirty ? tr("保存修改") : tr("已保存")}
        </button>
        <span className="text-xs leading-relaxed text-text-3">{"" + tr("采纳后进审查输入文本（cleaned）；判定逻辑不变（勾稽/阈值仍纯代码）。") + ""}</span>
      </div>
      {err && <div className="mt-1 text-xs text-danger">{err}</div>}
    </div>);
}
// 解析内容预览：内容解析后展示抽取要素（主体/价税/日期/份数/保证金 + 待核对说明）。
function FactsPreview({ out }: {
    out: ContractOut;
}) {
    const f: FactsSummary | null | undefined = out.facts;
    const a = f?.amounts;
    return (<div className="space-y-4">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-text-2">
        <span>{"" + tr("条款") + " "}<b className="text-text">{out.n_clauses}</b></span>
        <span>{"" + tr("主体") + " "}<b className="text-text">{out.n_parties}</b>{" " + tr("方") + ""}</span>
        <span>{out.has_amounts ? tr("含金额") : tr("未见金额")}</span>
      </div>

      {f?.parties && f.parties.length > 0 && (<div>
          <div className="mb-1.5 text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("主体") + ""}</div>
          <div className="space-y-2">
            {f.parties.map((p, i) => (<div key={i} className={`${BOX_R} border border-border-strong bg-surface-2 px-3 py-2 text-sm`}>
                <div className="font-medium text-text">{p.role ? `${p.role}：` : ""}{p.name || <span className="text-text-3">{"" + tr("（未抽到名称）") + ""}</span>}</div>
                <div className="mt-0.5 flex flex-wrap gap-x-4 text-xs text-text-3">
                  {p.tax_id && <span>{"" + tr("税号") + " "}{p.tax_id}</span>}
                  {p.legal_rep && <span>{"" + tr("法定代表人") + " "}{p.legal_rep}</span>}
                </div>
              </div>))}
          </div>
        </div>)}

      {a && (<div>
          <div className="mb-1.5 text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("价税") + ""}</div>
          <div className={`grid grid-cols-2 gap-x-4 gap-y-1 ${BOX_R} border border-border-strong bg-surface-2 px-3 py-2 tabular-nums`}>
            {a.unit_price != null && <Row k="含税单价" v={a.unit_price}/>}
            {a.qty != null && <Row k="数量" v={a.qty}/>}
            {a.net_amount != null && <Row k="未税金额" v={a.net_amount}/>}
            {a.tax_amount != null && <Row k="税额" v={a.tax_amount}/>}
            {a.gross_amount != null && <Row k="价税合计" v={a.gross_amount}/>}
            {a.tax_rate != null && <Row k="税率" v={`${(a.tax_rate * 100).toFixed(0)}%`}/>}
          </div>
        </div>)}

      {(f?.sign_date || f?.expire_date || f?.copies || f?.deposit_ratio != null) && (<div>
          <div className="mb-1.5 text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("其他要素") + ""}</div>
          <div className={`space-y-1 ${BOX_R} border border-border-strong bg-surface-2 px-3 py-2`}>
            {f?.sign_date && <Row k="签署日期" v={f.sign_date}/>}
            {f?.expire_date && <Row k="到期日期" v={f.expire_date}/>}
            {f?.copies?.total_copies != null && <Row k="份数" v={`${f.copies.total_copies} 份${f.copies.party_copies ? `（${f.copies.party_copies}）` : ""}`}/>}
            {f?.deposit_ratio != null && <Row k="保证金比例" v={`${(f.deposit_ratio * 100).toFixed(1)}%`}/>}
          </div>
        </div>)}

      {f?.ocr_truncated && (<div className="note warn" role="alert" style={{ borderColor: "var(--theme-warning)" }}>
          <span className="font-medium">{"" + tr("扫描件识别不完整 ·") + " "}</span>
          {f.ocr_total_pages != null
                ? trf("扫描件共 __0__ 页，仅识别前 __1__ 页，后续页请人工核对原件。", [f.ocr_total_pages, f.ocr_texts?.length ?? "若干"])
                : tr("扫描件页数超出识别上限，超出部分未识别，请人工核对原件。")}
        </div>)}

      {f?.ocr_texts && f.ocr_texts.length > 0 && (<div>
          <div className="mb-1.5 flex items-center gap-2 text-xs font-medium uppercase tracking-widest text-text-3">{"" + tr("图片 OCR") + "            "}<kbd className={`${"rounded-md"} bg-[var(--theme-warning-bg)] px-1.5 py-0.5 text-[10px] font-medium normal-case tracking-normal ${warnText()}`}>{"" + tr("待人工核对") + ""}</kbd>
          </div>
          <div className="space-y-1.5">
            {f.ocr_texts.map((t, i) => (<div key={i} className={`whitespace-pre-wrap ${BOX_R} border border-border-strong bg-surface-2 px-3 py-2 text-sm text-text-2`}>{tr(t)}</div>))}
          </div>
          <div className="mt-1 text-xs leading-relaxed text-text-3">{"" + tr("本地 OCR 识别（RapidOCR/PP-OCR · 图片不出境）；可能误识别，仅供核对，不参与确定性判定（价税勾稽等）。") + ""}</div>
        </div>)}

      {f?.text_repairs && f.text_repairs.length > 0 && (<TextRepairSection repairs={f.text_repairs}/>)}

      {out.suggested_ctype_warning && (<CtypeWarningBanner text={trf("AI 建议的类型「__0__」：__1__", [out.suggested_ctype ?? "", out.suggested_ctype_warning])} className="mb-2"/>)}

      {out.sensitivity_warning && (<div className="note warn" style={{ borderColor: "var(--theme-warning, #c58a2e)" }}>
          <span className="font-medium">{"" + tr("⚠️ 敏感度提示 · 请复核档位") + ""}</span>
          <div>{out.sensitivity_warning}</div>
        </div>)}

      {out.notes.length > 0 && (<div className="note warn">
          <span className="font-medium">{"" + tr("抽取说明 · 待人工核对") + ""}</span>
          <div>{out.notes.map((n, i) => <div key={i}>· {n}</div>)}</div>
        </div>)}
    </div>);
}
const DUP_TITLE: Record<DuplicateHit["kind"], string> = {
    same_version: "这份合同已审查过",
    same_content: "内容与已审查的合同一致",
    new_version: "同编号合同的新修订版",
};
/** 同一份合同识别结果：可复用 → 已自动载入原合同与其结论（重审走下方「复用已有结论」的重新执行）；
 *  不可复用或新修订版 → 已按本次内容新建，照常审查，附上次结果入口。 */
function DuplicateNotice({ dup, onView }: {
    dup: DuplicateHit;
    onView: (d: DuplicateHit) => void;
}) {
    const when = dup.reviewed_at ? new Date(dup.reviewed_at).toLocaleString("zh-CN") : "更早时间";
    const prev = `${dup.filename || `合同 #${dup.contract_id}`}${dup.biz_key ? `（编号 ${dup.biz_key}）` : ""}`;
    return (<div className={`mt-2.5 ${BOX_R} border px-3 py-2 text-xs ${dup.reusable
            ? "border-[var(--theme-primary)] bg-[var(--theme-primary-soft)]" : "border-border bg-surface-2"}`}>
      <div className="font-medium text-text">{DUP_TITLE[dup.kind]}</div>
      <div className="mt-0.5 text-text-2">
        {dup.kind === "new_version" ? tr("上一版") : tr("已有记录")}：{prev}，{when}{" " + tr("由") + " "}{dup.reviewed_by ?? "其他同事"}{" " + tr("审查") + "        "}{dup.gate_status ? trf("，门槛「__0__」", [dup.gate_status]) : ""}。
        {dup.matched_by === "content" && " 按原文内容精确识别（未填合同编号）。"}
        {dup.kind === "new_version" && " 内容与上一版不同，需按本次内容审查。"}
      </div>
      {dup.differences.length > 0 && (<div className="mt-1 text-text-2">{"" + tr("不建议复用：") + ""}{dup.differences.join("；")}。</div>)}
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        {dup.reusable ? (<span className="text-text-2">{"" + tr("已载入这份合同的已有审查结论，与其他审批环节看到的一致，未重复调用模型。") + ""}</span>) : (<button className="font-medium text-clay hover:underline" onClick={() => onView(dup)}>{"" + tr("查看") + ""}{dup.kind === "new_version" ? tr("上一版") : tr("上次")}{"" + tr("审查结果 →") + "          "}</button>)}
      </div>
    </div>);
}
// 友空间深链的两条提示。**最后一步永远是"选合同类型"**：不选就只按通用判断走，
// 内规那 17 集匹配不到对应类别，审出来会少。
const PICK_CTYPE_HINT = "请在上方选好「合同类型」。";
/** 改写地址栏 query（replace 不留历史）。 */
function replaceQuery(search: string) {
    const { pathname, hash } = window.location;
    window.history.replaceState(null, "", pathname + search + hash);
}
const NO_CONTRACT_HINT = "没取到合同附件。请回友空间点「保存表单」或「暂存」，再点击「AI审核」，然后在上方选好「合同类型」。";
// 一键审查范围：记住本人上次的选择（界面偏好，不含合同内容）
const SCOPE_KEY = "clauselens-oneclick-scope";
function loadScope(): OneClickScope {
    try {
        const v = window.localStorage.getItem(SCOPE_KEY);
        if (v === "keyinfo" || v === "internal" || v === "legal")
            return v;
    }
    catch { /* 浏览器禁用存储：用默认范围 */ }
    return "internal";
}
function saveScope(v: OneClickScope) {
    try {
        window.localStorage.setItem(SCOPE_KEY, v);
    }
    catch { /* 存不住只影响下次默认值 */ }
}
const OPINION_STATE: Record<string, {
    text: string;
    tone: "ok" | "warn" | "bad";
}> = {
    ready: { text: "财务意见已生成", tone: "ok" },
    needs_review: { text: "财务意见需核对", tone: "warn" },
    failed: { text: "财务意见生成失败", tone: "bad" },
    stale: { text: "财务意见待更新", tone: "warn" },
    not_generated: { text: "财务意见未生成", tone: "warn" },
};
function keyInfoSummary(r: KeyInfoResponse): {
    text: string;
    tone: "ok" | "warn" | "bad";
} {
    const found = r.fields.filter((f) => f.source !== "none").length;
    const fields = `识别 ${found}/${r.fields.length} 项`;
    const op = r.financial_opinion ? OPINION_STATE[r.financial_opinion.state] : undefined;
    return op ? { text: `${fields} · ${op.text}`, tone: op.tone } : { text: fields, tone: "ok" };
}
const SCOPE_OPTIONS: {
    value: OneClickScope;
    label: string;
    needsKeyInfo?: boolean;
}[] = [
    { value: "keyinfo", label: "关键信息", needsKeyInfo: true },
    { value: "internal", label: "内规审查" },
    { value: "legal", label: "常法审查" },
];
/* 制式认定：文件水印、表单「是否使用范本」、按正文自动选模板的结果与矛盾提示（内容解析后即显示）。 */
function StandardSignalsNote({ s }: {
    s: StandardSignals;
}) {
    const facts: string[] = [];
    if (s.watermark?.found)
        facts.push(`识别到制式水印「${s.watermark.reference}」（${s.watermark.method}）`);
    if (s.form_flag?.value === "是")
        facts.push(`友空间表单「${s.form_flag.field}」选了「是」`);
    const tpl = s.template_auto?.matched ? s.template_auto : null;
    if (!facts.length && !tpl && !s.notes.length)
        return null;
    return (<div className={`mt-2.5 ${BOX_R} border border-border bg-surface-2 px-3 py-1.5 text-xs text-text-2`}>
      <span className="font-medium text-text">{"" + tr("制式合同认定") + ""}</span>
      {facts.length > 0 && <>：{facts.join("；")}</>}
      {tpl && (<div className="mt-0.5">{"" + tr("已按正文选定模板：") + ""}{tpl.reason}{"" + tr("。内规审查时与模板逐条比对，只有填写内容时免模型审查。") + "        "}</div>)}
      {s.notes.map((n) => <div key={n} className={`mt-0.5 ${warnText()}`}>{n}</div>)}
    </div>);
}
export function IntakePage() {
    const navigate = useNavigate();
    const ds = useDesignSystem();
    const canKeyInfo = useFeatureVisible("feature_key_info");
    const canRevision = useFeatureVisible("feature_revision");
    // 重新审查只对内部岗开放：同一份合同多审批人应看到同一结论，重跑权收窄
    const role = useAuthStore((s) => s.user?.role);
    const canForceRerun = !!role && STAFF_ROLES.has(role);
    const depth = useReviewStore((s) => s.depth);
    const setResult = useReviewStore((s) => s.setResult);
    const loadRevision = useRevisionStore((s) => s.loadSource);
    const fileRef = useRef<HTMLInputElement>(null);
    const store = useIntakeStore();
    const { text, ctype, suggestedReason, relation, sensitivity, sourceLabel, file, staged, isStandard, templateId, templateLive, noticeAccepted, parseBusy, parseSince, parseMs, parseErr, ocrProgress, internalRes, legalRes, reviewId, stepBusy, stepSince, stepPct, legalPct, stepErr, internalMs, legalMs, keyInfoRes, keyInfoMs, } = store;
    // 关键信息页发起的提炼也算在跑（同一把合同锁，期间不能再起内规）
    const keyInfoTask = useKeyInfoStore((s) => (staged ? s.tasks[staged.id] : undefined));
    const keyInfoRunning = stepBusy === "keyinfo" || !!keyInfoTask;
    const [scopePref, setScopePref] = useState<OneClickScope>(loadScope);
    const scope: OneClickScope = !canKeyInfo && scopePref === "keyinfo" ? "internal" : scopePref;
    const oneClickChain = ["解析", ...(canKeyInfo ? ["关键信息"] : []),
        ...(scope !== "keyinfo" ? ["内规"] : []), ...(scope === "legal" ? ["常法"] : [])].join(" → ");
    // 友空间表单带来的合同：落地时只查到文件名，等用户选好合同类型再真正下载解析（点 ①）。
    // 数据处理告知同样要先勾选（表单附件也是要发往模型的合同内容）。
    const pendingForm = store.pendingForm;
    const canParse = (!!file || text.trim().length > 0 || !!pendingForm) && noticeAccepted;
    // 类型 chip（反馈 2）：常用 7 项 + AI 判定类型（不在常用清单时动态追加为首 chip，带 AI 徽标）。
    const aiSuggested = staged?.out?.suggested_ctype ?? null;
    const chipTypes = aiSuggested && !COMMON_TYPES.includes(aiSuggested)
        ? [aiSuggested, ...COMMON_TYPES]
        : COMMON_TYPES;
    // 「更多类型…」下拉的显隐（默认收起；当前类型不在 chip 清单时自动展开以便看见选中值）
    const [moreTypes, setMoreTypes] = useState(false);
    // 制式合同模板下拉（启用中的模板；按 ctype 过滤，通用模板(ctype=null)始终可见）
    const [templates, setTemplates] = useState<ContractTemplate[]>([]);
    const [templatesErr, setTemplatesErr] = useState<string | null>(null);
    useEffect(() => {
        let alive = true;
        api.listTemplates({ active: true })
            .then((r) => { if (alive)
            setTemplates(r.items); })
            .catch(() => { if (alive)
            setTemplatesErr("模板库加载失败"); });
        return () => { alive = false; };
    }, []);
    const visibleTemplates = ctype
        ? templates.filter((t) => t.ctype === ctype || t.ctype == null)
        : templates;
    const [editorKey, setEditorKey] = useState(0);
    // 原文预览是 contentEditable（非受控）：断点续审/导入后 store 才有内容，需重挂载一次让它读进来
    useEffect(() => {
        if (staged?.id != null)
            setEditorKey((k) => k + 1);
    }, [staged?.id]);
    const [importing, setImporting] = useState(false);
    const [importNote, setImportNote] = useState<string | null>(null); // 浏览器 OCR 进度提示
    const [err, setErr] = useState<string | null>(null);
    const [notice, setNotice] = useState<string | null>(null); // 顺利拿到合同时的下一步提示，不是错误，别标红
    // OCR 档位（本机）+ 扫描件按需下载确认条状态
    const ocrTier = useOcrStore((s) => s.tier);
    const setOcrTier = useOcrStore((s) => s.setTier);
    const [ocrConfirm, setOcrConfirm] = useState<{
        file: File;
        tier: "browser_small" | "browser_tiny";
    } | null>(null);
    const ambiguous = AMBIGUOUS_TYPES.includes(ctype);
    const busy = parseBusy || stepBusy !== null || keyInfoRunning || importing;
    // 卡住检测（反馈 6c）：保守阈值（宁可不弹不可误报）；零轮询——依赖变化即重置计时器。
    const [stuckStage, setStuckStage] = useState<"parse" | "internal" | null>(null);
    useEffect(() => {
        setStuckStage(null);
        if (busy)
            return; // 进行中不判卡住
        let t: number | undefined;
        if (!staged && canParse) {
            t = window.setTimeout(() => setStuckStage("parse"), 60000); // 有原文但 60s 未解析
        }
        else if (staged && !internalRes) {
            t = window.setTimeout(() => setStuckStage("internal"), 90000); // 解析完 90s 未跑内规
        }
        return () => { if (t)
            window.clearTimeout(t); };
    }, [staged, internalRes, canParse, busy]);
    // 友空间跳转带入合同，两条路，落点都是"载入 contract_id"：
    //   a) `contract=<id>`（可选 `autoreview=1`）—— 友空间后端先调 /integration/contracts/import
    //      拿到 id 再 302 过来；
    //   b) `pk_bo` + `pk_boins` —— 表单按钮直接跳进来，这边现调 /integration/forms/import
    //      把表单附件取下来导成待审合同，用户不用再上传一遍。
    // query 用完即清（sso_ticket 由 LoginGate 先消费）；b) 的"用完"是用户点了 ① 之后 ——
    // 表单档落地只查不导（只读、可重放），参数留着，页面重挂载（切页回来 / 会话过期重登）时
    // 这个 effect 能自己再跑一遍把状态补回来；提前清掉的话就只剩一个连按钮都没有的"当前文件"。
    useEffect(() => {
        const link = decideDeepLink(window.location.search); // 判定是纯函数，见 deepLink.ts（有单测）
        if (!link)
            return;
        replaceQuery(stripDeepLink(window.location.search, LANDING_CONSUMED));
        if (link.kind === "unsaved") {
            setErr(NO_CONTRACT_HINT);
            return;
        }
        const autoreview = link.autoreview;
        function load(cid: number) {
            const s = useIntakeStore.getState();
            if (s.staged?.id === cid)
                return; // 已是当前合同，不重复载入
            void s.resume(cid, null).then(() => {
                setNotice(PICK_CTYPE_HINT); // 合同进来了，剩下的一步是选类型（不选只按通用判断走）
                // autoreview=1：载入后自动触发内规审查（用当前审查档；导入若已 auto_review 出 reviewId 则 resume 已带入）。
                if (autoreview) {
                    const d = useReviewStore.getState().depth;
                    void useIntakeStore.getState().runInternal(d, null);
                }
            });
        }
        if (link.kind === "contract") {
            load(link.contractId);
            return;
        }
        // 参数留着 = 这个 effect 每次挂载都会跑；人已经自己接了合同（粘了正文 / 导了文件 / 已解析）
        // 就别再抢过去了 —— 那份表单附件让他自己点「重新接入」再取。
        const cur = useIntakeStore.getState();
        if (cur.pendingForm || cur.staged || cur.file || cur.text.trim())
            return;
        setImporting(true);
        setImportNote("正在从友空间取合同…");
        // 这一步只读表单（不下载、不解析）：把附件名显示出来。真正的下载+解析推迟到用户点 ① 内容解析。
        // 审批单模板在设置页配了对照类型就预选上（人仍可改）；没配才请人选。
        api.integrationFormQuery(link.pkBo, link.pkBoins)
            // contract_filename=null = 表单里没传合同：与"表单没保存"同样是"没拿到合同"，给同一条出路
            .then((r) => {
            if (!r.contract_filename) {
                setErr(NO_CONTRACT_HINT);
                return;
            }
            const s = useIntakeStore.getState();
            s.patch({ sourceLabel: r.contract_filename });
            s.patch({ pendingForm: { pkBo: link.pkBo, pkBoins: link.pkBoins, autoreview, companions: r.companion_filenames } });
            const mapped = r.form_ctype;
            if (mapped && !s.ctype)
                s.patch({ ctype: mapped.ctype, suggestedReason: null });
            // 按当前类型出提示（开发态 effect 会跑两遍，第二遍时类型已是预选值）
            setNotice(mapped && useIntakeStore.getState().ctype === mapped.ctype
                ? `已按友空间审批单「${mapped.form_name}」预选合同类型「${mapped.ctype}」，不符可在上方改选。`
                : PICK_CTYPE_HINT);
        })
            // 取不到就退回手动上传（页面本来就长这样），只是把原因说清楚
            .catch((e) => setErr(`从友空间取合同失败：${describeErr(e)}。请手动上传合同文件。`))
            .finally(() => { setImporting(false); setImportNote(null); });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    // 地址栏跟着"这一页现在在看哪份合同"走：① 解析完写上 ?contract=<id>，刷新/重挂载就能续上
    // （深链 contract 档本来就走 resume）；内容被换掉就摘掉，别让刷新恢复出另一份合同。
    // 首个 tick 不动手 —— 深链 ?contract= 刚落地、resume 还没跑完，别把人家的参数抢先删了。
    const landed = useRef(false);
    useEffect(() => {
        if (!landed.current) {
            landed.current = true;
            if (!staged)
                return;
        }
        const q = new URLSearchParams(window.location.search);
        if (staged)
            q.set("contract", String(staged.id));
        else
            q.delete("contract");
        replaceQuery(q.toString() ? `?${q}` : "");
    }, [staged]);
    function detailOf(e: ApiError): string {
        try {
            const j = JSON.parse(e.message);
            if (j && typeof j.detail === "string")
                return j.detail;
        }
        catch { /* 非 JSON */ }
        return e.message;
    }
    function describeErr(e: unknown): string {
        if (e instanceof ApiError) {
            if (e.status === 422)
                return `无法解析：${detailOf(e).slice(0, 300)}`;
            return `失败（${e.status}）：${detailOf(e).slice(0, 200)}`;
        }
        return "失败，请检查后端是否运行。";
    }
    // 粘贴/编辑原文：更新 store；若已解析则原文变更使旧结果作废（清下游）。
    function onEditorInput(t: string, html: string) {
        const s = useIntakeStore.getState();
        if (s.staged)
            s.setOriginal(t, html, s.sourceLabel);
        else
            s.patch({ text: t, originalHtml: html });
    }
    // 服务端 OCR：扫描件直接整文件上传，由后端本地 RapidOCR 兜底识别（图像不出境，红线2）。
    async function runServerOcr(f: File) {
        const r = await api.parseFile(f);
        store.setImportedFile(f, r.text, f.name);
        setEditorKey((k) => k + 1);
    }
    // 浏览器端 OCR：扫描件 PDF 在本机识别（图像不出浏览器），识别文本作正文、标注待核对。
    async function runBrowserOcr(f: File, tier: "browser_small" | "browser_tiny") {
        const { ocrScannedPdfInBrowser } = await import("@/lib/ocr");
        const ocr = await ocrScannedPdfInBrowser(f, { tier, onProgress: (m) => setImportNote(m) }).catch(() => null);
        // 走到这里模型必已被加载（getOcrEngine 内部 fetchCached 已写入 IndexedDB）→ 立即刷新档位缓存徽标，避免仍显示「未下载」。
        setBrowserCached((prev) => ({ ...prev, [tier]: true }));
        if (ocr && ocr.text.trim()) {
            setImportNote(null);
            // OCR 文本作为正文（不落 File，避免重复走服务端 OCR）；标注待核对。
            store.setImportedFile(null, ocr.text, `${f.name}（浏览器 OCR · 待核对）`);
            setImportNote(`浏览器本地 OCR 完成（${ocr.pages} 页 · ${(ocr.durationMs / 1000).toFixed(1)}s），结果待人工核对。`);
        }
        else {
            // 浏览器识别无字/失败 → 回退服务端
            setImportNote(null);
            await runServerOcr(f);
            return;
        }
        setEditorKey((k) => k + 1);
    }
    async function ingestFile(e: ChangeEvent<HTMLInputElement>) {
        const file = e.target.files?.[0];
        e.target.value = "";
        if (!file)
            return;
        const lower = file.name.toLowerCase();
        const tooBig = checkUploadSize(file);
        if (tooBig) {
            setErr(tooBig);
            return;
        }
        setImporting(true);
        setErr(null);
        setImportNote(null);
        try {
            if (lower.endsWith(".docx")) {
                // docx：客户端转富文本 HTML（保留表格/图片，跟粘贴一致）+ 服务端取规范纯文本（与后端抽取/批注锚点口径一致）。
                const [html, r] = await Promise.all([importDocxHtml(file), api.parseFile(file)]);
                store.setImportedFile(file, r.text, file.name, html);
                setEditorKey((k) => k + 1);
            }
            else if (lower.endsWith(".pdf")) {
                // PDF：先判扫描件（pdfjs，轻量，不加载 OCR 引擎）。
                // - 档=server → 直接服务端识别；
                // - 档=browser_* → 模型已缓存直接识别；未缓存**先弹确认条**（默认不下载，用户点「下载并识别」才下模型）。
                const { isScannedPdf } = await import("@/lib/ocr/pdf");
                const scanned = await isScannedPdf(await file.arrayBuffer()).catch(() => false);
                if (!scanned) {
                    await runServerOcr(file); // 带文字层：服务端直接读文本
                }
                else if (ocrTier === "server") {
                    await runServerOcr(file);
                }
                else {
                    const { isBrowserModelCached } = await import("@/lib/ocr/loader");
                    if (await isBrowserModelCached(ocrTier)) {
                        await runBrowserOcr(file, ocrTier); // 已缓存 → 直接识别
                    }
                    else {
                        setOcrConfirm({ file, tier: ocrTier }); // 未缓存 → 弹确认条，待用户点击
                    }
                }
            }
            else {
                const r = await api.parseFile(file); // txt/md：纯文本
                store.setImportedFile(file, r.text, file.name);
                setEditorKey((k) => k + 1);
            }
        }
        catch (e) {
            setErr(describeErr(e));
        }
        finally {
            setImporting(false);
        }
    }
    // ① 内容解析：常规路径交给 store.parse()；友空间表单则此刻才把附件下回来解析（类型已由用户选定）。
    // oneClick：由一键审查调用时，后续步骤按所选范围由一键流程接着跑，不再走表单自带的 autoreview。
    async function runParse(oneClick = false) {
        if (!pendingForm) {
            await store.parse();
            return;
        }
        const s = useIntakeStore.getState();
        if (s.isStandard && s.templateId == null) {
            s.patch({ parseErr: "已勾选制式合同：请选择对应的制式合同模板（精准匹配）。" });
            return;
        }
        s.patch({ parseBusy: true, parseErr: null, parseMs: null });
        setNotice(null);
        const t0 = performance.now();
        try {
            const r = await api.integrationFormImport(pendingForm.pkBo, pendingForm.pkBoins, {
                ctype: s.ctype || undefined,
                sensitivity: s.sensitivity,
                template_code: s.isStandard ? templates.find((t) => t.id === s.templateId)?.code : undefined,
            });
            if (!r.contract_id) {
                s.patch({ parseBusy: false, parseErr: NO_CONTRACT_HINT });
                return;
            }
            replaceQuery(stripDeepLink(window.location.search, FORM_CONSUMED)); // 到这儿表单参数才算用完
            // pendingForm 不用手动清：下面 resume 走 DOWNSTREAM_CLEARED 一起清
            await useIntakeStore.getState().resume(r.contract_id, null); // resume 末尾自己收 parseBusy
            if (r.attachments_import)
                setNotice(`已接入 ${r.attachments_import.count} 个附件，可在附件核对中查看。${r.attachments_import.warnings.join("；")}`);
            useIntakeStore.getState().patch({ parseMs: Math.max(0, Math.round(performance.now() - t0)) });
            if (pendingForm.autoreview && !oneClick) {
                void useIntakeStore.getState().runInternal(useReviewStore.getState().depth, null);
            }
        }
        catch (e) {
            s.patch({ parseBusy: false, parseErr: describeErr(e) });
        }
    }
    // 一键审查：解析后按所选范围依次跑 关键信息 → 内规 → 常法。
    // 友空间表单要先走 runParse 把附件下回来，再接后续步骤。
    async function runOneClick() {
        if (!pendingForm) {
            void store.runAll(depth, rel, scope, canKeyInfo);
            return;
        }
        await runParse(true);
        void useIntakeStore.getState().runAfterParse(depth, rel, scope, canKeyInfo);
    }
    function pickScope(v: OneClickScope) {
        setScopePref(v);
        saveScope(v);
    }
    async function rerunKeyInfo() {
        const hasManual = keyInfoRes?.fields.some((f) => f.source === "manual");
        if (hasManual && !(await confirmDialog("重新提炼会更新关键信息和适用的财务意见；已保存的人工修订字段将保留。继续？")))
            return;
        void store.runKeyInfo(true);
    }
    // 关键信息一步：解析完成即可提炼，不依赖内规；功能关闭时整步不出现
    const keyInfoStep: FlowStep | null = canKeyInfo ? {
        key: "keyinfo", label: "关键信息",
        state: keyInfoRunning ? "running" : keyInfoRes ? "done" : staged ? "ready" : "wait",
        // 关键信息页发起的任务按其真实起点换算到本页计时口径
        startAt: stepBusy === "keyinfo" ? stepSince
            : keyInfoTask ? performance.now() - (Date.now() - keyInfoTask.startedAt) : null,
        durationMs: keyInfoMs,
        hint: !staged ? "提炼审批填报字段" : undefined,
        onRun: () => void store.runKeyInfo(), onRerun: () => void rerunKeyInfo(), disabled: busy,
        summary: keyInfoRes ? keyInfoSummary(keyInfoRes) : undefined,
    } : null;
    function resetAll() {
        store.resetAll(); // pendingForm 一并清（DOWNSTREAM_CLEARED）
        replaceQuery(stripDeepLink(window.location.search));
        setErr(null);
        setEditorKey((k) => k + 1);
    }
    function buildResult(): ReviewResult | null {
        if (!staged || !internalRes)
            return null;
        return {
            review_id: reviewId ?? staged.id,
            matched_category: internalRes.matched_category,
            gate: internalRes.gate,
            internal: internalRes.internal,
            company_verify: internalRes.company_verify ?? null,
            context_applied: internalRes.context_applied ?? [], // 签约背景软化快照（实时路径，供审查页 chip）
            deviation: internalRes.deviation ?? null, // 制式合同偏离报告（实时带出，审查页同款横幅）
            ctype_warning: internalRes.ctype_warning ?? null,
            cross_clause_hints: internalRes.cross_clause_hints ?? [],
            legal: legalRes
                ? legalRes.legal
                : { overall_risk: "待审查", risks: [], foreign_law: false, abstained: false,
                    notes: ["常法审查尚未进行——请回接入页点 ③ 常法审查。"] },
            meta: { depth, sensitivity, route: legalRes?.meta.route ?? "—", exclude_dims: [], nonoverlap_warnings: [],
                adversarial_enabled: legalRes?.meta.adversarial_enabled === true },
        };
    }
    function viewResult() {
        const result = buildResult();
        if (!result || !staged)
            return;
        setResult(result, staged.fullText, staged.fullHtml, { sensitivity, contractId: staged.id });
        navigate(`/review/${result.review_id}`);
    }
    function goRevision() {
        const result = buildResult();
        if (!result || !staged)
            return;
        setResult(result, staged.fullText, staged.fullHtml, { sensitivity, contractId: staged.id });
        loadRevision(result, staged.fullText, sensitivity, staged.fullHtml);
        navigate("/revision");
    }
    const rel = ambiguous ? relation : null;
    const inputCls = `${INPUT_R[ds]} border border-border bg-surface px-3 py-1.5 text-sm`;
    // OCR 档位选择器元信息（浏览器档实时查 IndexedDB 缓存态，切档/确认条变化时刷新）
    const [tierMeta, setTierMeta] = useState<Record<string, {
        label: string;
        desc: string;
        bytes: number;
    }>>({});
    const [browserCached, setBrowserCached] = useState<Record<string, boolean>>({});
    useEffect(() => {
        let alive = true;
        import("@/lib/ocr/loader").then(async (m) => {
            if (!alive)
                return;
            setTierMeta(m.OCR_TIER_META as unknown as Record<string, {
                label: string;
                desc: string;
                bytes: number;
            }>);
            const [small, tiny] = await Promise.all([
                m.isBrowserModelCached("browser_small"),
                m.isBrowserModelCached("browser_tiny"),
            ]);
            if (alive)
                setBrowserCached({ browser_small: small, browser_tiny: tiny });
        }).catch(() => { });
        return () => { alive = false; };
    }, [ocrTier, ocrConfirm]);
    return (
    // 整页定高 + flex 纵向：控制条 / 流程卡取自然高度在上，两栏取剩余高度、各自内滚
    <section className="mx-auto flex h-full min-w-0 max-w-[1400px] flex-col [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <div className="flex items-baseline gap-2.5">
          <span className="font-mono text-xs uppercase tracking-widest text-clay">{"" + tr("合同接入") + ""}</span>
          <h1 className="font-serif text-xl text-text">{"" + tr("上传或粘贴一份合同") + ""}</h1>
        </div>
        <p className="text-xs text-text-3">{"" + tr("左侧粘贴 / 导入原文，右侧看解析要素。流程：内容解析 →") + " "}{canKeyInfo ? tr("关键信息 →") : ""}{"" + tr("内规审查 → 常法审查，每步显示用时。") + ""}</p>
      </div>

      {/* 控制条 */}
      <div className={`mt-2.5 flex flex-wrap items-end gap-x-3 gap-y-2 ${PANEL_R} border border-border-strong bg-surface px-3.5 py-2.5`} style={PANEL_SHADOW}>
        <div>
          <label className="mb-1 flex items-center gap-1 text-xs text-text-2">{"" + tr("合同类型") + "            "}<Hint text={tr("导入解析后按内容自动判定预填（AI 徽标项）；点 chip 可改。类型决定内规命中哪套规则集，拿不准看 AI 理由。")} termKey="合同类型" side="bottom" label={tr("合同类型说明")}/>
          </label>
          {/* 类型 chip 直选（反馈 2）：替代 54 项下拉；AI 判定预填带徽标，点选纠偏，「更多类型…」下拉兜底。 */}
          <div className="flex flex-wrap items-center gap-1.5">
            {chipTypes.map((t) => {
            const active = ctype === t;
            const isAi = t === aiSuggested && !!suggestedReason;
            return (<button key={tr(t)} type="button" disabled={busy} onClick={() => store.patch({ ctype: active ? "" : t, suggestedReason: active ? null : (isAi ? suggestedReason : null) })} title={isAi && suggestedReason ? trf("AI 判定理由：__0__", [suggestedReason]) : undefined} className={`${BTN_R[ds]} border px-2.5 py-1 text-xs transition-colors disabled:opacity-50 ${active
                    ? "border-[var(--theme-primary)] bg-[var(--theme-primary)] text-[var(--theme-text-on-primary)] font-medium"
                    : "border-border bg-surface text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)]"}`}>
                  {isAi && <span className={`mr-1 ${active ? "opacity-80" : "text-clay"}`}>AI</span>}
                  {tr(t)}
                </button>);
        })}
            <button type="button" disabled={busy} onClick={() => setMoreTypes((v) => !v)} className={`${BTN_R[ds]} border border-dashed border-border px-2.5 py-1 text-xs text-text-3 hover:text-[var(--theme-text)] disabled:opacity-50`}>{"" + tr("更多类型…") + "            "}</button>
          </div>
          {(moreTypes || (ctype && !chipTypes.includes(ctype))) && (<Select value={ctype} onChange={(v) => store.patch({ ctype: v, suggestedReason: null })} disabled={busy} className={`${inputCls} mt-1.5 w-full max-w-md`} options={contractTypeItems("（不选则仅按通用判断）")}/>)}
          {aiSuggested && suggestedReason && ctype === aiSuggested && (<div className="mt-1 text-xs text-text-3">{"" + tr("已按内容自动判定（") + ""}{suggestedReason}{"" + tr("），点选可改；改后重跑内规生效。") + ""}</div>)}
          {!ctype && staged && !aiSuggested && (<div className="mt-1 text-xs text-text-3">{"" + tr("未能判定类型，请点选；不选则内规仅按通用判断。") + ""}</div>)}
        </div>
        <div>
          <label className="mb-1 flex items-center gap-1 text-xs text-text-2">{"" + tr("敏感度 · 分级路由") + "            "}<Hint text={tr("敏感度决定 LLM 走哪个端点：涉密/海外敏感/含商业秘密只走合规端点或先脱敏，绝不裸发外部。拿不准就选更严的档。")} termKey="分级路由" side="bottom"/>
          </label>
          <Select value={sensitivity} onChange={(v) => store.patch({ sensitivity: v })} disabled={busy} className={inputCls} options={SENSITIVITIES.map((s) => ({ value: s.value, label: s.label }))}/>
        </div>
        <div>
          <label className="mb-1 flex items-center gap-1 text-xs text-text-2">{"" + tr("数据处理声明 · 必选项") + "            "}<Hint text={tr("合同含伙伴主体/价格/签章/经办人个人信息等第三方数据。确认即代表：你已获授权或属履约必要，知晓文本将按敏感度路由至 LLM 处理并留存。确认动作会留痕审计。")} termKey="数据合规" side="bottom"/>
          </label>
          <label className={`flex items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs leading-snug transition-colors ${noticeAccepted ? "border-[var(--theme-border-strong)] bg-[var(--theme-surface-2)] text-text-2" : "border-dashed border-[var(--theme-border)] text-text-3"}`}>
            <input type="checkbox" className="shrink-0" checked={noticeAccepted} disabled={busy} onChange={(e) => store.patch({ noticeAccepted: e.target.checked })}/>
            <span>{"" + tr("我已阅读并确认") + ""}<NoticeLink />{"" + tr("：第三方数据已获授权/属履约必要，同意按敏感度路由处理并留存。") + ""}</span>
          </label>
        </div>
        <div>
          <label className="mb-1 flex items-center gap-1 text-xs text-text-2">{"" + tr("制式合同") + "            "}<Hint text={tr("选模板后，与模板一致的预置内容免内规 LLM 审查（仅填空不算偏离）；填入的价税日期仍由确定性校验勾稽。")} termKey="制式模板" side="bottom"/>
          </label>
          <div className="flex items-center gap-2">
            <label className="flex items-center gap-1.5 text-sm text-text-2">
              <input type="checkbox" checked={isStandard} disabled={busy} onChange={(e) => store.patch({ isStandard: e.target.checked })}/>{"" + tr("是") + "            "}</label>
            <Select value={templateId ? String(templateId) : ""} disabled={busy || !isStandard} onChange={(v) => store.patch({ templateId: v ? Number(v) : null })} className={`${inputCls} max-w-64 ${!isStandard ? "opacity-50" : ""}`} options={[{ value: "", label: "选择制式模板…" }, ...visibleTemplates.map((t) => ({ value: String(t.id), label: `${t.name}（v${t.version}）` }))]}/>
          </div>
          {isStandard && (<div className="mt-1 text-xs text-text-3">
              {templatesErr
                ? <span className={warnText()}>{templatesErr}{"" + tr("，请先在「制式模板」页维护") + ""}</span>
                : visibleTemplates.length === 0
                    ? <span className={warnText()}>{"" + tr("无可用模板") + ""}{ctype ? tr("（当前类型下）") : ""}{"" + tr("，请先在「制式模板」页维护") + ""}</span>
                    : tr("与所选模板定向比对：预置内容免内规审查，实质偏离/删条款照常全审")}
            </div>)}
        </div>
        <div>
          <label className="mb-1 flex items-center gap-1 text-xs text-text-2">{"" + tr("合同编号") + "            "}<Hint text={tr("合同编号用于识别已审版本；不填写时以正文匹配。")} label={tr("合同编号说明")} side="bottom"/>
          </label>
          <input value={store.bizKey} disabled={busy} maxLength={128} placeholder={tr("如 DOC-2026-0123")} onChange={(e) => store.patch({ bizKey: e.target.value })} className={`${inputCls} w-48`}/>
        </div>
        <div>
          <label className="mb-1 flex items-center gap-1.5 text-xs text-text-2">{"" + tr("扫描件 OCR 档位") + " "}<span className="text-text-3">{"" + tr("（本机）") + ""}</span>
            {/* 缓存状态徽标：server 灰点零下载 / 已缓存绿点 / 未缓存黄点+体积 */}
            {ocrTier === "server" ? (<span className="ml-0.5 inline-flex items-center gap-1 text-[10px] text-text-3"><i className="h-1.5 w-1.5 rounded-full bg-[var(--theme-border-strong)] inline-block"/>{"" + tr("零下载") + ""}</span>) : browserCached[ocrTier] ? (<span className="ml-0.5 inline-flex items-center gap-1 text-[10px] text-success"><i className="h-1.5 w-1.5 rounded-full bg-success inline-block"/>{"" + tr("已就绪") + ""}</span>) : (<span className={`ml-0.5 inline-flex items-center gap-1 text-[10px] ${warnText()}`}><i className="h-1.5 w-1.5 rounded-full bg-warning inline-block"/>{"" + tr("未下载") + " "}{tierMeta[ocrTier] ? (tierMeta[ocrTier].bytes / 1e6).toFixed(1) : "?"}MB</span>)}
          </label>
          <Select value={ocrTier} onChange={(v) => setOcrTier(v as typeof ocrTier)} disabled={busy} title={tr(tierMeta[ocrTier]?.desc)} className={inputCls} options={(["server", "browser_small", "browser_tiny"] as const).map((t) => ({ value: t, label: tierMeta[t]?.label ?? t }))}/>
        </div>
        <div className="flex-1"/>
        <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className={`whitespace-nowrap shrink-0 ${BTN_R[ds]} ${BTN_2ND} px-3 py-1.5 text-sm font-medium`}>
          {importing ? tr("导入中…") : tr("导入文档（.doc / .docx / .pdf / .txt / .md）")}
        </button>
        <input ref={fileRef} type="file" accept=".doc,.docx,.pdf,.txt,.md" className="hidden" onChange={ingestFile}/>
        <button type="button" disabled={busy} onClick={resetAll} className={`whitespace-nowrap shrink-0 ${BTN_R[ds]} border border-border bg-surface px-3 py-1.5 text-sm text-text-3 hover:text-[var(--theme-text)] disabled:opacity-50`}>{"" + tr("重新接入") + "        "}</button>
      </div>

      {/* 当前文件反显：原来只写在下面"原文预览"的角落里，从友空间跳进来的人看不见带了什么。 */}
      {sourceLabel && (<div className="mt-2 text-xs text-text-2">{"" + tr("当前文件：") + ""}<b className="text-text">{sourceLabel}</b>
          {pendingForm && <span className="text-text-3">{"" + tr("（来自友空间表单 · 选好合同类型、勾选数据处理声明后点「① 内容解析」下载并解析）") + ""}</span>}
          {pendingForm && (<div className="mt-1">{"" + tr("随表单附件：") + "              "}{pendingForm.companions.length > 0
                    ? <><b className="text-text">{pendingForm.companions.length}{" " + tr("个") + ""}</b>（{pendingForm.companions.join("、")}{"" + tr("），解析时一并接入「附件核对」") + ""}</>
                    : tr("无，表单里只有这份合同")}
            </div>)}
        </div>)}

      {/* 扫描件 OCR 模型下载确认条：浏览器档未缓存模型时弹出，用户点了才下载（默认不下载） */}
      {ocrConfirm && (<div className={`mt-3 ${BOX_R} border border-[var(--theme-primary-soft)] ${SOFT_BG_40} px-3 py-2.5 text-xs text-text-2`}>
          <div className="flex flex-wrap items-center gap-3">
            <span>{"" + tr("这是扫描件 PDF（无文字层）。当前档位需在浏览器下载 OCR 模型") + "              "}<b className="text-text">（{tierMeta[ocrConfirm.tier] ? (tierMeta[ocrConfirm.tier].bytes / 1e6).toFixed(1) : "?"}MB）</b>{"" + tr("后本地识别，图像不出浏览器；也可改用服务端识别。") + "            "}</span>
            <span className="ml-auto flex shrink-0 gap-2">
              <button type="button" disabled={importing} onClick={() => {
                const { file, tier } = ocrConfirm;
                setOcrConfirm(null);
                setImporting(true);
                setErr(null);
                setImportNote(null);
                void runBrowserOcr(file, tier)
                    .catch((e) => setErr(describeErr(e)))
                    .finally(() => setImporting(false));
            }} className={`${BTN_R[ds]} bg-clay px-3 py-1.5 font-medium text-[var(--theme-text-on-primary)] hover:opacity-90 disabled:opacity-50`}>{"" + tr("下载并识别") + "              "}</button>
              <button type="button" disabled={importing} onClick={() => {
                const { file } = ocrConfirm;
                setOcrConfirm(null);
                setImporting(true);
                setErr(null);
                setImportNote(null);
                void runServerOcr(file)
                    .catch((e) => setErr(describeErr(e)))
                    .finally(() => setImporting(false));
            }} className={`${BTN_R[ds]} ${BTN_2ND} px-3 py-1.5`}>{"" + tr("改用服务端") + "              "}</button>
              <button type="button" onClick={() => setOcrConfirm(null)} className="px-2 py-1.5 text-text-3 hover:text-[var(--theme-text)]">{"" + tr("取消") + "              "}</button>
            </span>
          </div>
        </div>)}

      {/* 浏览器端 OCR 进度 / 结果提示（扫描件） */}
      {importNote && (<div className={`mt-3 ${BOX_R} border border-border bg-surface px-3 py-2 text-xs text-text-2`}>
          {importNote}
        </div>)}

      {/* 类型建议横幅已由 chip 上的 AI 徽标+理由取代（反馈 2：解析即自动预填，不再等人工多点一次） */}

      {/* 签约背景（反馈 4）：解析后即可填，内规/常法任一步运行前都可再追加，追加后提示"重跑生效"。 */}
      {staged && (<div className="mt-2">
          <BusinessContextCard contractId={staged.id} defaultCollapsed/>
        </div>)}

      {ambiguous && (<div className={`mt-2 ${BOX_R} border border-[var(--theme-primary-soft)] ${SOFT_BG_40} px-3 py-1.5 text-xs text-warning`}>{"" + tr("「关联交易合同」归属二义性，请二选一：") + "          "}{(["采购", "销售"] as const).map((r) => (<label key={r} className="ml-3 cursor-pointer">
              <input type="radio" className="mr-1 align-middle" checked={relation === r} onChange={() => store.patch({ relation: r })} disabled={busy}/>{"" + tr("关联") + ""}{r}（{r === "采购" ? tr("原辅料采购类") : tr("销售类")}）
            </label>))}
        </div>)}

      {/* 报错是一条醒目的警示条（大红、加粗、放大）——细字混在控件里，用户卡住了会以为页面没反应。 */}
      {(err || parseErr || stepErr) && (<div role="alert" className="mt-3 rounded-md border border-danger-line bg-danger-bg px-4 py-3 text-base font-semibold leading-relaxed text-danger">
          {err || parseErr || stepErr}
        </div>)}
      {notice && !err && (<div role="status" className="mt-3 rounded-md border border-warning-line bg-warning-bg px-4 py-3 text-base font-semibold leading-relaxed text-warning">
          {notice}
        </div>)}

      {/* 卡住救援（反馈 6c）：主漏斗停滞超阈值时醒目指引；保守触发 + 可永久关闭。 */}
      <StuckBanner show={stuckStage === "parse"} message={tr("还没开始？先粘贴或导入合同原文，再点「① 内容解析」启动审查。")} actionLabel="去点 ① 内容解析" onAction={() => { if (canParse && !busy)
        void runParse(); }}/>
      <StuckBanner show={stuckStage === "internal"} message={tr("解析已完成。下一步点「② 内规审查」逐条判定公司内规（真实进度，可中途离开）。")} actionLabel="去点 ② 内规审查" onAction={() => { if (staged && !busy)
        void store.runInternal(depth, rel); }}/>

      {/* 流程：内容解析 → 关键信息 → 内规审查 → 常法审查；一键审查按所选范围连跑，各步也可单独点 */}
      <div className={`mt-2.5 ${PANEL_R} border border-border-strong bg-surface px-4 py-2.5`} style={PANEL_SHADOW}>
        <StepFlow head={tr("审查流程")} action={<>
            <span className="flex items-center gap-1.5 text-xs text-text-2">{"" + tr("执行到") + "              "}<span role="radiogroup" aria-label={tr("一键审查执行范围")} className="inline-flex gap-1">
                {SCOPE_OPTIONS.filter((o) => canKeyInfo || !o.needsKeyInfo).map((o) => {
                const active = scope === o.value;
                return (<button key={o.value} type="button" role="radio" aria-checked={active} disabled={busy} onClick={() => pickScope(o.value)} className={`${BTN_R[ds]} border px-2.5 py-1 text-xs transition-colors disabled:opacity-50 ${active
                        ? "border-[var(--theme-primary)] bg-[var(--theme-primary)] font-medium text-[var(--theme-text-on-primary)]"
                        : "border-border bg-surface text-text-2 hover:border-[var(--theme-text-3)] hover:text-[var(--theme-text)]"}`}>
                      {tr(o.label)}
                    </button>);
            })}
              </span>
            </span>
            <Button variant="primary" disabled={busy || !canParse} onClick={() => void runOneClick()} title={tr("按所选范围自动连跑，每步显示真实进度与用时；未选的步骤可之后单独点开始")}>{trf("一键审查（__0__）", [oneClickChain.split(" → ").map(tr).join(" → ")])}
            </Button>
            <span className="text-[11px] text-text-3">{"" + tr("耗时随合同和模型响应变化，期间可切页，进度与计时不丢") + ""}</span>
          </>} steps={[
            {
                key: "parse", label: "内容解析", state: parseBusy ? "running" : staged ? "done" : canParse ? "ready" : "wait",
                pct: parseBusy && ocrProgress ? Math.round((ocrProgress.done / ocrProgress.total) * 100) : undefined,
                runningNote: parseBusy && ocrProgress
                    ? `OCR 第 ${ocrProgress.done}/${ocrProgress.total} 页${ocrProgress.totalPages != null && ocrProgress.totalPages > ocrProgress.total ? `（共 ${ocrProgress.totalPages} 页）` : ""}`
                    : undefined,
                startAt: parseSince, durationMs: parseMs,
                hint: staged ? undefined : "抽取主体/价税/日期",
                tip: <StepTip def={STEP_TIPS["intake-parse"]} active={canParse && !staged && !parseBusy}/>,
                onRun: () => void runParse(), onRerun: () => void runParse(), disabled: busy,
                summary: staged ? { text: `条款 ${staged.out.n_clauses} · 主体 ${staged.out.n_parties} 方`, tone: "ok" } : undefined,
            },
            ...(keyInfoStep ? [keyInfoStep] : []),
            {
                key: "internal", label: "内规审查", state: stepBusy === "internal" ? "running" : internalRes ? "done" : staged ? "ready" : "wait",
                pct: stepBusy === "internal" ? stepPct : undefined,
                startAt: stepBusy === "internal" ? stepSince : null, durationMs: internalMs,
                hint: !staged ? "逐条判定公司内规" : undefined,
                tip: <StepTip def={STEP_TIPS["intake-internal"]} active={!!staged && !internalRes && stepBusy === null}/>,
                onRun: () => void store.runInternal(depth, rel), onRerun: () => void store.runInternal(depth, rel), disabled: busy,
                summary: internalRes?.gate ? {
                    text: `门槛 ${internalRes.gate.status} · ${internalRes.internal.filter((r) => r.status === "违反").length} 项违反`,
                    tone: internalRes.gate.status === "未通过" ? "bad" : internalRes.gate.status === "通过但需确认" ? "warn" : "ok",
                } : undefined,
            },
            {
                key: "legal", label: "常法审查", state: stepBusy === "legal" ? "running" : legalRes ? "done" : internalRes ? "ready" : "wait",
                pct: stepBusy === "legal" ? (legalPct ?? undefined) : undefined,
                startAt: stepBusy === "legal" ? stepSince : null, durationMs: legalMs,
                hint: !internalRes ? "法律风险研判" : undefined,
                tip: <StepTip def={STEP_TIPS["intake-legal"]} active={!!internalRes && !legalRes && stepBusy === null}/>,
                onRun: () => void store.runLegal(depth, rel), onRerun: () => void store.runLegal(depth, rel), disabled: busy,
                summary: legalRes ? { text: `整体风险 ${legalRes.legal.overall_risk} · ${legalRes.legal.risks.length} 个风险点`, tone: legalRes.legal.overall_risk === "高" ? "bad" : "warn" } : undefined,
            },
        ]}/>

        {/* 类型方向提示紧跟流程轴、靠近类型选择：解析后即出现，内规跑完以其最新结果为准 */}
        {(internalRes?.ctype_warning ?? staged?.out.ctype_warning) && (<CtypeWarningBanner text={(internalRes?.ctype_warning ?? staged?.out.ctype_warning)!} className="mt-2.5"/>)}
        {staged?.out.standard_signals && <StandardSignalsNote s={staged.out.standard_signals}/>}

        {(store.dupLoaded ?? (internalRes ? null : staged?.out.duplicate)) && (<DuplicateNotice dup={(store.dupLoaded ?? staged?.out.duplicate)!} onView={(d) => navigate(`/review/${d.review_id}`)}/>)}

        {/* 结果详情区（轴下方，不占节点横条）：制式偏离/主体核验/查看入口 */}
        {(internalRes || legalRes) && (<div className="mt-2.5 space-y-2 border-t border-border pt-2.5">
            {internalRes?.reused && (<div className={`${BOX_R} border border-border bg-surface-2 px-3 py-1.5 text-xs text-text-2`}>
                <span className="font-medium text-text">{"" + tr("复用已有结论") + ""}</span>{"" + tr("：该合同已于") + ""}{" "}
                {internalRes.reused_from?.created_at
                    ? new Date(internalRes.reused_from.created_at).toLocaleString("zh-CN") : tr("更早时间")}{" " + tr("由") + ""}{" "}
                {internalRes.reused_from?.created_by ?? "其他同事"}{" " + tr("完成") + "                "}{internalRes.reused_from?.depth ? `（${internalRes.reused_from.depth}）` : ""}{"" + tr("审查。所有审批人看到的是同一份结果，本次未重复调用模型。") + "                "}{canForceRerun && (<button className="ml-2 font-medium text-clay hover:underline" onClick={async () => {
                        const ok = await confirmDialog({
                            title: "确认重新执行内规审查",
                            message: "重新审查会新建一条审查记录，并用本次结果作为该合同的最新结论。确定重跑？",
                            confirmLabel: "确定重跑",
                        });
                        if (ok) {
                            void store.runInternal(depth, rel, { force: true });
                        }
                    }}>{"" + tr("重新审查") + "                  "}</button>)}
              </div>)}
            {legalRes?.reused && (<div className={`${BOX_R} border border-border bg-surface-2 px-3 py-1.5 text-xs text-text-2`}>
                <span className="font-medium text-text">{"" + tr("复用已有结论") + ""}</span>{"" + tr("：该合同的常法结论来自") + "                "}{" "}{legalRes.reused_from?.created_by ?? "其他同事"}{" " + tr("的既有审查，审批人看到的是同一份。") + "                "}{canForceRerun && (<button className="ml-2 font-medium text-clay hover:underline" onClick={async () => {
                        const ok = await confirmDialog({
                            title: "确认重新执行常法审查",
                            message: "重新跑常法会在同一份审查记录上覆盖风险点。确定重跑？",
                            confirmLabel: "确定重跑",
                        });
                        if (ok) {
                            void store.runLegal(depth, rel, true);
                        }
                    }}>{"" + tr("重新审查") + "                  "}</button>)}
              </div>)}
            {internalRes?.deviation && <DeviationBanner data={internalRes.deviation} note={internalRes.template_note}/>}
            {!internalRes?.deviation && internalRes?.template_note && (<div className={`${BOX_R} border border-warning-line ${WARN_BG_40} px-3 py-1.5 text-xs ${warnText()}`}>{internalRes.template_note}</div>)}
            <CrossClauseHints hints={internalRes?.cross_clause_hints} onLocate={(text) => {
                // 接入页原文预览是可编辑富文本，没有批注锚点：按摘录文字定位并选中
                if (!scrollToText(document.querySelector<HTMLElement>(".rich-original"), text)) {
                    toast.info("未能在原文预览中定位这段摘录，请对照原件查找");
                }
            }}/>
            {legalRes && legalRes.legal.notes?.length > 0 && (<div className={`${BOX_R} border border-warning-line ${WARN_BG_40} px-3 py-1.5 text-xs ${warnText()}`}>
                {legalRes.legal.notes.map((n, i) => <div key={i}>{n}</div>)}
              </div>)}
            {internalRes?.company_verify && <CompanyVerifyPanel data={internalRes.company_verify}/>}
            <div className="flex flex-wrap items-center gap-3 text-xs">
              {internalRes && <button onClick={viewResult} className="font-medium text-clay hover:underline">{"" + tr("查看内规结果 →") + ""}</button>}
              {legalRes && <button onClick={viewResult} className="font-medium text-clay hover:underline">{"" + tr("查看常法结果 →") + ""}</button>}
            </div>
          </div>)}

        {/* 制式合同：SSE 先推的偏离摘要（结果到达前即时可见） */}
        {stepBusy === "internal" && templateLive && (<div className={`mt-2 ${BOX_R} border border-border bg-surface-2 px-3 py-1.5 text-xs text-text-2`}>{"" + tr("制式模板「") + ""}{templateLive.deviation.template?.name ?? "—"}{"" + tr("」比对：") + "            "}{templateLive.zero_deviation
                ? trf("零实质偏离（填空 __0__ 处）——预置内容免审，仅跑确定性校验", [templateLive.deviation.n_fill])
                : trf("实质偏离 __0__ 处——照常全量审查", [templateLive.deviation.n_modified + templateLive.deviation.n_added + templateLive.deviation.n_deleted])}
          </div>)}

        {/* 完成入口 + 存档 */}
        {(internalRes || reviewId || (keyInfoRes && canKeyInfo)) && (<div className="mt-2.5 flex flex-wrap items-center gap-3">
            {internalRes && (
            // 查看审查结论：统一 Button 组件（WS10 双轨收敛；clauselens=主色 md 圆角，新主题=药丸）
            <Button variant="primary" onClick={viewResult}>{"" + tr("查看审查结论 →") + "              "}</Button>)}
            {reviewId && (<span className="text-xs text-success">{"" + tr("已存档（审查记录 #") + ""}{reviewId}）·{" "}
                <button onClick={() => navigate("/history")} className="font-medium text-clay hover:underline">{"" + tr("查看历史记录 →") + ""}</button>
              </span>)}
            {keyInfoRes && canKeyInfo && (<button onClick={() => staged && navigate(`/key-info?contract=${staged.id}`)} className={`${BTN_R[ds]} ${BTN_2ND} px-3 py-1.5 text-sm font-medium`} title={tr("查看、修订审批关键信息，复制填报文本")}>{"" + tr("查看关键信息 →") + "              "}</button>)}
            {internalRes && legalRes && canRevision && (<button onClick={goRevision} className="text-xs text-text-3 hover:text-[var(--theme-text)]">{"" + tr("去生成修改建议稿 →") + "              "}</button>)}
          </div>)}
      </div>

      {/* 两栏并列：原文预览 | 解析内容预览 */}
      <div className="mt-3 grid min-h-[320px] flex-1 grid-cols-[minmax(0,1fr)] grid-rows-[minmax(300px,1fr)_minmax(300px,1fr)] items-stretch gap-4 lg:grid-cols-2 lg:grid-rows-[minmax(0,1fr)]">
        <div className={`${PANEL_R} flex min-h-0 min-w-0 flex-col border border-border-strong bg-surface p-4`} style={PANEL_SHADOW}>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-sm font-medium text-text-2">{"" + tr("原文预览") + ""}</span>
            <span className="text-xs text-text-3">{sourceLabel || tr("粘贴正文")} · {text.length}{" " + tr("字") + ""}</span>
          </div>
          <RichOriginal key={editorKey} onInput={onEditorInput}/>
        </div>

        <div className={`${PANEL_R} flex min-h-0 min-w-0 flex-col border border-border-strong bg-surface p-4`} style={PANEL_SHADOW}>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-sm font-medium text-text-2">{"" + tr("解析内容预览") + ""}</span>
            {staged && <span className="text-xs text-text-3">{"" + tr("已解析 · 用时") + " "}{fmtMs(parseMs)}</span>}
          </div>
          {parseBusy ? (<div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 text-sm text-text-3">
              <div className="h-1.5 w-40 overflow-hidden rounded-full bg-surface-2"><div className="h-full w-2/5 animate-pulse rounded-full bg-[var(--theme-primary)]"/></div>{"" + tr("解析合同 · 抽取要素中…") + "            "}</div>) : staged ? (<div className="min-h-0 flex-1 overflow-auto pr-1">
              <FactsPreview out={staged.out}/>
            </div>) : (<div className="flex min-h-0 flex-1 items-center justify-center px-6 text-center text-sm text-text-3">{"" + tr("粘贴或导入原文后，点上方「① 内容解析」，抽取的主体 / 价税 / 日期等要素会显示在这里。") + "            "}</div>)}
        </div>
      </div>

      {/* 附件核对：合同解析后才能上传（比对需要合同要素）；附件不进合同正文，内规/常法只审合同本体 */}
      {staged && <AttachmentPanel contractId={staged.id} className="mt-3 shrink-0"/>}
    </section>);
}
