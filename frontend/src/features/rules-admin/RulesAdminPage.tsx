import { tr, trf, getLocale } from "@/locale/language";
import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { api, ApiError } from "@/lib/api";
import { formatBeijingTime } from "@/lib/time";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import { useAuthStore } from "@/store/authStore";
import type { Category, RuleAdminOut, RuleChangeLogOut } from "@/lib/types";
import { toast, EmptyState, Skeleton } from "@/components/ui/feedback";
import { FieldError } from "@/components/ui/FieldError";
import { Hint } from "@/components/ui/Hint";
import { Select } from "@/components/ui/Select";
const CAN_EDIT = new Set(["管理员", "法务", "财务"]); // Role enum 取值为中文
/* 主题分轨映射：clauselens 分支 = 原类名原值（ClauseLens 亮/暗像素不变）；
   gemini/chatgpt 走桥接变量与各自圆角语言（Gemini 胶囊/卡片 24px，ChatGPT 999px/12px）。
   桥接层只覆写基类，hover:/opacity 变体与深阶色（*-700）需在此分轨。 */
const R_PANEL: Record<DesignSystem, string> = { apple: "rounded-lg" };
const R_BTN: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_BTN_SM: Record<DesignSystem, string> = { apple: "rounded" };
const R_INPUT: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_ITEM: Record<DesignSystem, string> = { apple: "rounded-md" };
// ---- 展示助手 ----
const FIELD_LABEL: Record<string, string> = {
    enabled: "启停", name: "名称", condition: "规则原文", severity: "严重度",
    remediation: "整改建议", check_params: "判定参数", standard_position: "立场",
    judge_method: "判定方式", owner_dept: "归口", evidence_required: "需证据",
    screening_explanation: "初筛说明", needs_review: "待确认", legal_basis_refs: "关联法条",
};
const IMPORT_ERRORS: Record<string, string> = {
    unsupported_format: "请选择 JSON、Excel（.xlsx）或 CSV 文件。",
    sheet_too_large: "表格超过限制：最多 2 MB、2,000 条规则。",
    invalid_csv: "CSV 无法读取。请用 UTF-8（推荐）或 GB18030 保存逗号分隔的 CSV。",
    invalid_xlsx: "Excel 无法读取。请保存为未加密的 .xlsx 文件。",
    empty_sheet: "表格没有规则数据。",
    invalid_headers: "表头含重复列或无法识别的列，请使用模板。",
    missing_column: "缺少必填列",
    extra_cells: "有数据超出表头范围",
    invalid_cell: "必填值为空或格式不正确",
    unsupported_cell: "Excel 含公式或错误单元格，请粘贴为值后再导入",
    duplicate_rule: "文件内规则编号重复",
    category_name_conflict: "同一分类编码对应了不同分类名称",
    invalid_choice: "字段值不在支持范围内",
    invalid_json_cell: "单元格中的 JSON 无效",
};
function importError(error: unknown, json: boolean): string {
    if (error instanceof ApiError && error.status === 403) return tr("没有规则导入权限。");
    if (error instanceof ApiError) {
        try {
            const detail = JSON.parse(error.message)?.detail;
            if (detail && Object.prototype.hasOwnProperty.call(IMPORT_ERRORS, detail.code)) {
                const reason = tr(IMPORT_ERRORS[detail.code]);
                const field = typeof detail.field === "string" ? ` (${detail.field})` : "";
                return typeof detail.row === "number" ? trf("第 __0__ 行：__1__", [detail.row, reason + field]) : reason + field;
            }
        } catch { /* non-structured API error */ }
    }
    return json ? tr("导入失败：JSON 格式错误，或后端拒绝（需 categories 字段、管理员权限）。")
        : tr("表格导入失败，请检查文件后重试。");
}
function fmtVal(v: unknown): string {
    if (v === null || v === undefined)
        return "—";
    if (typeof v === "boolean")
        return v ? tr("是") : tr("否");
    if (typeof v === "object") {
        const s = JSON.stringify(v);
        return s.length > 40 ? s.slice(0, 40) + "…" : s;
    }
    const s = tr(String(v));
    return s.length > 40 ? s.slice(0, 40) + "…" : s;
}
function Field({ label, children }: {
    label: string;
    children: React.ReactNode;
}) {
    return (<div>
      <div className="text-[13px] text-text-3">{label}</div>
      <div className="mt-0.5 text-[14px] text-text">{children}</div>
    </div>);
}
function JsonView({ v }: {
    v: unknown;
}) {
    if (v === null || v === undefined)
        return <span className="text-text-3">—</span>;
    return (<pre className="max-h-48 overflow-auto rounded-md border border-border bg-surface-2 px-2.5 py-2 font-mono text-xs leading-relaxed text-text-2">
      {JSON.stringify(v, null, 2)}
    </pre>);
}
// ---- 编辑草稿（表单态）----
interface Draft {
    name: string;
    condition: string;
    remediation: string;
    severity: string;
    owner_dept: string;
    evidence_required: boolean;
    screening_explanation: string;
    check_params: string;
    legal_basis_refs: string;
    judge_method: string;
    needs_review: boolean;
}
/** JSON 字段 blur 校验：空=合法（留空=null）；格式错误带 parse 位置；形状不符单独提示。 */
function jsonShapeErr(text: string, shape: "object" | "array"): string | null {
    const t = text.trim();
    if (!t)
        return null;
    try {
        const v = JSON.parse(t);
        if (shape === "object" && (typeof v !== "object" || v === null || Array.isArray(v)))
            return tr("需为 JSON 对象（{…}），当前是其他类型");
        if (shape === "array" && !Array.isArray(v))
            return tr("需为 JSON 数组（[…]），当前是其他类型");
        return null;
    }
    catch (e) {
        return trf("JSON 格式错误：__0__", [e instanceof Error ? e.message : String(e)]);
    }
}
function toDraft(r: RuleAdminOut): Draft {
    return {
        name: r.name, condition: r.condition, remediation: r.remediation ?? "",
        severity: r.severity, owner_dept: r.owner_dept ?? "",
        evidence_required: r.evidence_required, screening_explanation: r.screening_explanation ?? "",
        check_params: r.check_params ? JSON.stringify(r.check_params, null, 2) : "",
        legal_basis_refs: r.legal_basis_refs ? JSON.stringify(r.legal_basis_refs, null, 2) : "",
        judge_method: r.judge_method, needs_review: r.needs_review,
    };
}
export function RulesAdminPage() {
    const ds = useDesignSystem();
    const role = useAuthStore((s) => s.user?.role ?? "");
    const canEdit = CAN_EDIT.has(role);
    const isAdmin = role === "管理员";
    const [cats, setCats] = useState<Category[]>([]);
    const [sel, setSel] = useState("");
    const [rules, setRules] = useState<RuleAdminOut[]>([]);
    const [err, setErr] = useState<string | null>(null);
    const [msg, setMsg] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);
    const [checked, setChecked] = useState<Set<string>>(new Set());
    // 只看待确认：新增的规则草案（默认停用）与改过判定方式的规则都带「待确认」，便于归口部门集中审定
    const [onlyPending, setOnlyPending] = useState(false);
    const [importMode, setImportMode] = useState<"incremental" | "overwrite">("incremental");
    // 详情卡 + 编辑态 + 留痕
    const [detailId, setDetailId] = useState<string | null>(null);
    const [editing, setEditing] = useState(false);
    const [draft, setDraft] = useState<Draft | null>(null);
    const [jsonErr, setJsonErr] = useState<{
        check_params: string | null;
        legal_basis_refs: string | null;
    }>({ check_params: null, legal_basis_refs: null });
    const [logs, setLogs] = useState<RuleChangeLogOut[] | null>(null);
    const fileRef = useRef<HTMLInputElement>(null);
    function loadCats() {
        api.categories()
            .then((cs) => { setCats(cs); if (cs[0] && !sel)
            setSel(cs[0].id); })
            .catch(() => setErr("加载规则集失败，请确认后端在运行并已导入规则。"));
    }
    useEffect(loadCats, []); // eslint-disable-line react-hooks/exhaustive-deps
    function reload() {
        if (!sel)
            return;
        api.listRules(sel).then((rs) => { setRules(rs); setChecked(new Set()); }).catch(() => setErr("加载规则失败"));
    }
    useEffect(reload, [sel]); // eslint-disable-line react-hooks/exhaustive-deps
    // 留痕：详情打开即拉，保存后刷新
    useEffect(() => {
        if (!detailId) {
            setLogs(null);
            return;
        }
        api.ruleChangelog(detailId).then((ls) => setLogs(ls.slice(0, 20))).catch(() => setLogs([]));
    }, [detailId]);
    const selName = cats.find((c) => c.id === sel)?.name ?? "";
    const detail = rules.find((r) => r.id === detailId) ?? null;
    const allChecked = rules.length > 0 && checked.size === rules.length;
    function toggleOne(id: string) {
        setChecked((c) => { const n = new Set(c); n.has(id) ? n.delete(id) : n.add(id); return n; });
    }
    function toggleAll() {
        setChecked(allChecked ? new Set() : new Set(rules.map((r) => r.id)));
    }
    function openDetail(id: string) {
        setDetailId((cur) => (cur === id ? null : id));
        setEditing(false);
        setDraft(null);
        setErr(null);
        setMsg(null);
    }
    async function batchToggle(enabled: boolean) {
        if (checked.size === 0)
            return;
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            const expectedVersions: Record<string, string> = {};
            for (const id of checked) {
                const rule = rules.find((item) => item.id === id);
                if (rule)
                    expectedVersions[id] = rule.version;
            }
            const r = await api.batchToggleRules([...checked], enabled, expectedVersions);
            setMsg(`已${enabled ? "启用" : "停用"} ${r.updated} 条规则`);
            reload();
        }
        catch {
            setErr("批量启停失败（需管理员/法务/财务权限）");
        }
        finally {
            setBusy(false);
        }
    }
    async function onImport(e: ChangeEvent<HTMLInputElement>) {
        const file = e.target.files?.[0];
        e.target.value = "";
        if (!file)
            return;
        setBusy(true);
        setErr(null);
        setMsg(null);
        const json = /\.json$/i.test(file.name);
        const mode = importMode;
        try {
            const r = json ? await api.importRules(mode, JSON.parse(await file.text()))
                : await api.importRuleTable(mode, file);
            const n = r.rules_added ?? r.rules ?? 0;
            const nc = r.categories_added ?? r.categories ?? 0;
            setMsg(trf(mode === "overwrite" ? "覆盖导入完成：__0__ 条规则，__1__ 个分类。"
                : "增量导入完成：新增 __0__ 条规则、__1__ 个分类。", [n, nc]));
            loadCats();
            reload();
        }
        catch (error) {
            setErr(importError(error, json));
        }
        finally {
            setBusy(false);
        }
    }
    // ---- 编辑保存：组装 patch → updateRule（400/403 透传后端 detail）----
    async function saveEdit() {
        if (!detail || !draft)
            return;
        setErr(null);
        const patch: Record<string, unknown> = {};
        if (draft.name.trim() !== detail.name)
            patch.name = draft.name.trim();
        if (draft.condition.trim() !== detail.condition)
            patch.condition = draft.condition.trim();
        if ((draft.remediation.trim() || null) !== (detail.remediation ?? null))
            patch.remediation = draft.remediation.trim() || null;
        if (draft.severity !== detail.severity)
            patch.severity = draft.severity;
        if ((draft.owner_dept.trim() || null) !== (detail.owner_dept ?? null))
            patch.owner_dept = draft.owner_dept.trim() || null;
        if (draft.evidence_required !== detail.evidence_required)
            patch.evidence_required = draft.evidence_required;
        if ((draft.screening_explanation.trim() || null) !== (detail.screening_explanation ?? null))
            patch.screening_explanation = draft.screening_explanation.trim() || null;
        if (draft.needs_review !== detail.needs_review)
            patch.needs_review = draft.needs_review;
        if (isAdmin && draft.judge_method !== detail.judge_method)
            patch.judge_method = draft.judge_method;
        const cpText = draft.check_params.trim();
        if (cpText !== (detail.check_params ? JSON.stringify(detail.check_params, null, 2) : "")) {
            if (!cpText)
                patch.check_params = null;
            else {
                try {
                    const p = JSON.parse(cpText);
                    if (typeof p !== "object" || p === null || Array.isArray(p)) {
                        setErr("判定参数需为 JSON 对象");
                        return;
                    }
                    patch.check_params = p;
                }
                catch {
                    setErr(tr("判定参数 JSON 格式错误"));
                    return;
                }
            }
        }
        const lbText = draft.legal_basis_refs.trim();
        if (lbText !== (detail.legal_basis_refs ? JSON.stringify(detail.legal_basis_refs, null, 2) : "")) {
            if (!lbText)
                patch.legal_basis_refs = null;
            else {
                try {
                    const p = JSON.parse(lbText);
                    if (!Array.isArray(p)) {
                        setErr("关联法条需为 JSON 数组");
                        return;
                    }
                    patch.legal_basis_refs = p;
                }
                catch {
                    setErr(tr("关联法条 JSON 格式错误"));
                    return;
                }
            }
        }
        if (Object.keys(patch).length === 0) {
            setEditing(false);
            setDraft(null);
            return;
        }
        setBusy(true);
        try {
            await api.updateRule(detail.id, { ...patch, expected_version: detail.version });
            toast.ok("已保存（留痕已记）");
            setEditing(false);
            setDraft(null);
            reload();
            api.ruleChangelog(detail.id).then((ls) => setLogs(ls.slice(0, 20))).catch(() => { });
        }
        catch (e) {
            let m = "保存失败（需管理员/法务/财务权限）";
            if (e instanceof ApiError) {
                try {
                    const j = JSON.parse(e.message);
                    if (typeof j.detail === "string")
                        m = j.detail;
                }
                catch { /* 非 JSON 错误体，用默认提示 */ }
            }
            setErr(m);
        }
        finally {
            setBusy(false);
        }
    }
    const inputCls = `w-full ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-[14px] text-text ${"focus:border-clay"} focus:outline-none`;
    // 桥接未覆写的类按系统分轨（clauselens = 原类名原值；gemini/chatgpt = 桥接变量）
    const sun = true;
    const JM_CLASS: Record<string, string> = {
        "确定性": `bg-success-bg ${sun ? "text-success-700" : "text-[var(--theme-success)]"}`,
        "混合": `bg-warning-bg ${sun ? "text-warning-700" : "text-[var(--theme-warning)]"}`,
        "LLM": "bg-surface-2 text-text-2",
    };
    const warnDeep = sun ? "text-warning-700" : "text-[var(--theme-warning)]";
    const claySoft = sun ? "bg-clay/15 text-clay" : "bg-[var(--theme-primary-soft)] text-[var(--theme-primary)]";
    const rowHov = sun ? "hover:bg-clay/[0.04]" : "hover:bg-[var(--theme-primary-soft)]";
    const rowSel = sun ? "bg-clay/[0.06]" : "bg-[var(--theme-primary-soft)]";
    const accentBd = sun ? "border-clay/40" : "border-[var(--theme-primary)]";
    const hovSurface2 = sun ? "hover:bg-surface-2" : "hover:bg-[var(--theme-surface-2)]";
    const hovText = sun ? "hover:text-text" : "hover:text-[var(--theme-text)]";
    const outlineInk = sun ? "border-text" : "border-[var(--theme-border-strong)]";
    return (<section className="mx-auto max-w-5xl">
      <div className="mb-1 font-mono text-[12px] uppercase tracking-widest text-clay">{"" + tr("规则后台") + ""}</div>
      <h1 className="font-serif text-2xl text-text">{"" + tr("组织规则库") + ""}</h1>
      <p className="mt-2 text-sm text-text-2">{"" + tr("按规则集浏览判定方式 / 严重度 / 归口 / 启停；点行查看详情与修改留痕") + ""}{canEdit ? tr("，可编辑规则字段") : ""}{"" + tr("；支持导入规则与批量启停（管理员 / 法务 / 财务）。") + ""}</p>

      {canEdit && (<div className={`mt-4 flex flex-wrap items-center gap-3 ${R_PANEL[ds]} border border-border-strong bg-surface px-4 py-3`}>
          <span className="text-sm font-medium text-text">{"" + tr("导入规则") + ""}</span>
          <Select value={importMode} onChange={(v) => setImportMode(v as "incremental" | "overwrite")} className={`${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`} options={[
                { value: "incremental", label: "增量（只补新条目，不动已有）" },
                { value: "overwrite", label: "覆盖（同 id 刷新，新增缺失）" },
            ]}/>
          <button type="button" disabled={busy} onClick={() => fileRef.current?.click()} className={`${R_BTN[ds]} border ${outlineInk} bg-surface px-3 py-1.5 text-sm font-medium text-text ${hovSurface2} disabled:opacity-50`}>{"" + tr("选择 Excel、CSV 或 JSON 文件") + "          "}</button>
          <input ref={fileRef} type="file" accept=".xlsx,.csv,.json" className="hidden" onChange={onImport}/>
          <div className="basis-full flex flex-wrap gap-x-4 gap-y-1 text-xs text-text-3">
            <span>{tr("表格第一行是列名；Excel 读取第一个工作表。")}</span>
            <a download className="text-clay underline underline-offset-4" href={`${import.meta.env.BASE_URL}rule-import-template.xlsx`}>{tr("Excel 模板")}</a>
            <a download className="text-clay underline underline-offset-4" href={`${import.meta.env.BASE_URL}rule-import-template.csv`}>{tr("CSV 模板")}</a>
          </div>
        </div>)}

      {err && <div className="mt-3 text-xs text-danger">{err}</div>}
      {msg && <div className="mt-3 text-xs text-success">{msg}</div>}

      <div className="mt-5 flex min-w-0 flex-col gap-5 lg:flex-row">
        <aside className="grid min-w-0 grid-cols-2 gap-x-2 lg:block lg:w-56 lg:shrink-0">
          {cats.map((c) => (<button key={c.id} onClick={() => { setSel(c.id); setDetailId(null); setEditing(false); }} className={`mb-1 block w-full ${R_ITEM[ds]} px-3 py-2 text-left text-[15px] ${sel === c.id
                ? `${sun ? "bg-clay/15" : "bg-[var(--theme-primary-soft)]"} font-medium text-text`
                : `text-text-2 ${sun ? "hover:bg-black/5" : "hover:bg-[var(--theme-surface-2)]"}`}`}>
              {tr(c.name)}
            </button>))}
        </aside>

        <div className="min-w-0 flex-1">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-3">
              <div className="text-sm font-medium text-text">{tr(selName)} · {getLocale() === "en" ? `${rules.length} ${rules.length === 1 ? "rule" : "rules"}` : `${rules.length} 条`}</div>
              <label className="flex items-center gap-1.5 text-xs text-text-2">
                <input type="checkbox" checked={onlyPending} onChange={(e) => setOnlyPending(e.target.checked)}/>{trf("只看待确认（__0__）", [rules.filter((r) => r.needs_review).length])}
              </label>
            </div>
            {canEdit && checked.size > 0 && (<div className="flex items-center gap-2">
                <span className="text-xs text-text-2">{"" + tr("已选") + " "}{checked.size}{" " + tr("条") + ""}</span>
                <button disabled={busy} onClick={() => batchToggle(true)} className={`${R_BTN[ds]} border border-success-line bg-success-bg px-2.5 py-1 text-xs text-success disabled:opacity-50`}>{"" + tr("批量启用") + ""}</button>
                <button disabled={busy} onClick={() => batchToggle(false)} className={`${R_BTN[ds]} border border-border bg-surface px-2.5 py-1 text-xs text-text-2 disabled:opacity-50`}>{"" + tr("批量停用") + ""}</button>
              </div>)}
          </div>
          <div className={`max-w-full overflow-x-auto ${R_PANEL[ds]} border border-border-strong bg-surface`}>
            <table className="w-full text-[14.5px]">
              <thead>
                <tr className="border-b border-border-strong bg-surface-2 text-text-3">
                  {canEdit && (<td className="w-9 px-3 py-2">
                      <input type="checkbox" checked={allChecked} onChange={toggleAll} aria-label={tr("全选")}/>
                    </td>)}
                  <td className="w-10 px-3 py-2">#</td>
                  <td className="px-3 py-2">{"" + tr("规则名称") + ""}</td>
                  <td className="px-3 py-2">
                    <span className="inline-flex items-center gap-1">{"" + tr("判定方式") + "                      "}<Hint text={tr("确定性=纯代码计算必可信；混合=代码判定+模型解释；LLM=模型判断需人核。只有管理员能改，改后自动置「待确认」。")} termKey="混合判定" label={tr("判定方式说明")}/>
                    </span>
                  </td>
                  <td className="px-3 py-2">{"" + tr("严重度") + ""}</td>
                  <td className="px-3 py-2">{"" + tr("归口") + ""}</td>
                  <td className="px-3 py-2">{"" + tr("状态") + ""}</td>
                  <td className="w-14 px-3 py-2">{"" + tr("详情") + ""}</td>
                </tr>
              </thead>
              <tbody>
                {(onlyPending ? rules.filter((r) => r.needs_review) : rules).map((r) => (<tr key={r.id} onClick={() => openDetail(r.id)} className={`cursor-pointer border-b border-border-strong last:border-0 ${rowHov} ${detailId === r.id ? rowSel : ""}`}>
                    {canEdit && (<td className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" checked={checked.has(r.id)} onChange={() => toggleOne(r.id)} aria-label={tr(r.name)}/>
                      </td>)}
                    <td className="px-3 py-2 font-mono text-text-3">{r.seq}</td>
                    <td className="px-3 py-2 text-text">
                      {tr(r.name)}
                      {r.is_spine && <span className="ml-1 font-mono text-[12px] text-clay">{"" + tr("脊柱") + ""}</span>}
                      {r.needs_review && <span className={`ml-1 rounded bg-warning-bg px-1 text-[12px] ${warnDeep}`}>{"" + tr("待确认") + ""}</span>}
                      {r.standard_position && <span className={`ml-1 rounded px-1 text-[12px] ${claySoft}`} title={JSON.stringify(r.standard_position)}>{"" + tr("有立场") + ""}</span>}
                    </td>
                    <td className="px-3 py-2">
                      <span className={`rounded px-1.5 py-0.5 text-[12.5px] ${JM_CLASS[r.judge_method] ?? ""}`}>{tr(r.judge_method)}</span>
                    </td>
                    <td className="px-3 py-2 text-text-2">{tr(r.severity)}</td>
                    <td className="px-3 py-2 text-text-2">{r.owner_dept ?? "—"}</td>
                    <td className="px-3 py-2">{r.enabled ? <span className="text-success">{"" + tr("启用") + ""}</span> : <span className="text-text-3">{"" + tr("停用") + ""}</span>}</td>
                    <td className="px-3 py-2">
                      <button type="button" onClick={(e) => { e.stopPropagation(); openDetail(r.id); }} className={`${R_BTN_SM[ds]} border border-border bg-surface px-2 py-0.5 text-[12px] text-text-2 ${hovSurface2}`}>{"" + tr("详情") + "                      "}</button>
                    </td>
                  </tr>))}
                {rules.length === 0 && (<tr><td colSpan={canEdit ? 8 : 7} className="px-3 py-4">
                    <EmptyState kind="first" title={tr("该类目下暂无规则")} hint={tr("可通过顶部「导入规则」批量录入规则库 JSON，或换左侧类目查看。")}/>
                  </td></tr>)}
              </tbody>
            </table>
          </div>

          {/* ---- 详情卡（页面内展开，与全页风格一致）---- */}
          {detail && (<div className={`mt-3 ${R_PANEL[ds]} border ${accentBd} bg-surface px-5 py-4`}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-[12px] text-clay">{detail.id}</span>
                <span className="text-[15px] font-medium text-text">{tr(detail.name)}</span>
                {detail.is_spine && <span className="font-mono text-[12px] text-clay">{"" + tr("脊柱") + ""}</span>}
                {detail.needs_review && <span className={`rounded bg-warning-bg px-1.5 py-0.5 text-[12px] ${warnDeep}`}>{"" + tr("待确认") + ""}</span>}
                <span className={`rounded px-1.5 py-0.5 text-[12.5px] ${JM_CLASS[detail.judge_method] ?? ""}`}>{tr(detail.judge_method)}</span>
                <div className="ml-auto flex items-center gap-2">
                  {canEdit && !editing && (<button type="button" onClick={() => { setEditing(true); setDraft(toDraft(detail)); setErr(null); }} className={`${R_BTN[ds]} border ${outlineInk} bg-surface px-3 py-1 text-sm font-medium text-text ${hovSurface2}`}>{"" + tr("编辑") + "                    "}</button>)}
                  <button type="button" onClick={() => { setDetailId(null); setEditing(false); setDraft(null); }} className={`text-xs text-text-3 ${hovText}`}>{"" + tr("收起") + ""}</button>
                </div>
              </div>

              {!editing ? (<>
                  {/* 只读视图：基本信息 / 判定 / 原文 / 整改 / 初筛 / 法条 / 参数 / 立场 */}
                  <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2.5 md:grid-cols-4">
                    <Field label={tr("规则集")}>{detail.category_id} · {tr(selName)}</Field>
                    <Field label={tr("序号")}>{detail.seq}</Field>
                    <Field label={tr("版本")}>{detail.version}</Field>
                    <Field label={tr("更新于（北京时间）")}>{formatBeijingTime(detail.updated_at, true)}</Field>
                    <Field label={tr("启停")}>{detail.enabled ? <span className="text-success">{"" + tr("启用") + ""}</span> : tr("停用")}</Field>
                    <Field label={tr("严重度")}>{tr(detail.severity)}</Field>
                    <Field label={tr("归口")}>{detail.owner_dept ?? "—"}</Field>
                    <Field label={tr("需证据")}>{detail.evidence_required ? tr("是") : tr("否")}</Field>
                  </div>
                  <div className="mt-3 space-y-3">
                    <Field label={tr("规则原文")}>
                      <div className="whitespace-pre-wrap rounded-md border border-border bg-surface-2 px-2.5 py-2 text-[13.5px] leading-relaxed text-text-2">{tr(detail.condition)}</div>
                    </Field>
                    <Field label={tr("整改建议")}>
                      {detail.remediation
                    ? <div className="whitespace-pre-wrap text-[13.5px] text-text-2">{tr(detail.remediation)}</div>
                    : <span className="text-text-3">—</span>}
                    </Field>
                    {detail.screening_explanation && <Field label={tr("初筛说明")}>{tr(detail.screening_explanation)}</Field>}
                    <Field label={tr("关联法条")}>
                      {detail.legal_basis_refs?.length ? <JsonView v={detail.legal_basis_refs}/> : <span className="text-text-3">—</span>}
                    </Field>
                    <Field label={tr("判定参数")}><JsonView v={detail.check_params}/></Field>
                    <Field label={tr("playbook 立场 standard_position")}>
                      <JsonView v={detail.standard_position}/>
                      {!detail.standard_position && (<div className="mt-1 text-[13px] text-text-3">{"" + tr("立场库为空时起草按「缺失立场」降级标注，勿编造（红线3）。") + ""}</div>)}
                    </Field>
                  </div>
                </>) : (draft && (
            /* ---- 编辑态 ---- */
            <div className="mt-3 space-y-3">
                    <p className="text-[13px] text-text-3">{tr("规则文本按原始语言编辑；切换界面语言不会改写规则内容。")}</p>
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      <div>
                        <label className="text-[13px] text-text-3">{"" + tr("规则名称") + ""}</label>
                        <input className={inputCls} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })}/>
                      </div>
                      <div className="grid grid-cols-3 gap-2">
                        <div>
                          <label className="text-[13px] text-text-3">{"" + tr("严重度") + ""}</label>
                          <Select className={inputCls} value={draft.severity} onChange={(v) => setDraft({ ...draft, severity: v })} options={[{ value: "高", label: tr("高") }, { value: "中", label: tr("中") }, { value: "低", label: tr("低") }]}/>
                        </div>
                        <div>
                          <label className="text-[13px] text-text-3">{"" + tr("归口") + ""}</label>
                          <input className={inputCls} value={draft.owner_dept} onChange={(e) => setDraft({ ...draft, owner_dept: e.target.value })} placeholder={tr("法务 / 财务…")}/>
                        </div>
                        <div className="flex items-end pb-1.5">
                          <label className="flex items-center gap-1.5 text-[13px] text-text-2">
                            <input type="checkbox" checked={draft.evidence_required} onChange={(e) => setDraft({ ...draft, evidence_required: e.target.checked })}/>{"" + tr("需证据") + "                          "}</label>
                        </div>
                      </div>
                    </div>
                    <div>
                      <label className="text-[13px] text-text-3">{"" + tr("规则原文 condition") + ""}</label>
                      <textarea rows={4} className={`${inputCls} font-mono text-[13px]`} value={draft.condition} onChange={(e) => setDraft({ ...draft, condition: e.target.value })}/>
                    </div>
                    <div>
                      <label className="text-[13px] text-text-3">{"" + tr("整改建议 remediation") + ""}</label>
                      <textarea rows={2} className={inputCls} value={draft.remediation} onChange={(e) => setDraft({ ...draft, remediation: e.target.value })}/>
                    </div>
                    <div>
                      <label className="text-[13px] text-text-3">{"" + tr("初筛说明 screening_explanation") + ""}</label>
                      <textarea rows={2} className={inputCls} value={draft.screening_explanation} onChange={(e) => setDraft({ ...draft, screening_explanation: e.target.value })}/>
                    </div>
                    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                      <div>
                        <label className="text-[13px] text-text-3">{"" + tr("判定参数 check_params（JSON 对象，留空=null）") + ""}</label>
                        <textarea rows={4} className={`${inputCls} font-mono text-[12.5px]`} value={draft.check_params} onChange={(e) => { setDraft({ ...draft, check_params: e.target.value }); setJsonErr((p) => ({ ...p, check_params: null })); }} onBlur={() => setJsonErr((p) => ({ ...p, check_params: jsonShapeErr(draft.check_params, "object") }))} placeholder='{"deposit_max_ratio":0.1}'/>
                        <FieldError message={jsonErr.check_params}/>
                      </div>
                      <div>
                        <label className="text-[13px] text-text-3">{"" + tr("关联法条 legal_basis_refs（JSON 数组，留空=null）") + ""}</label>
                        <textarea rows={4} className={`${inputCls} font-mono text-[12.5px]`} value={draft.legal_basis_refs} onChange={(e) => { setDraft({ ...draft, legal_basis_refs: e.target.value }); setJsonErr((p) => ({ ...p, legal_basis_refs: null })); }} onBlur={() => setJsonErr((p) => ({ ...p, legal_basis_refs: jsonShapeErr(draft.legal_basis_refs, "array") }))} placeholder={tr("[{\"law\":\"民法典\",\"article\":\"第585条\"}]")}/>
                        <FieldError message={jsonErr.legal_basis_refs}/>
                      </div>
                    </div>
                    {isAdmin && (<div className={`rounded-md border border-warning-line ${sun ? "bg-warning-bg/50" : "bg-[var(--theme-warning-bg)]"} px-3 py-2`}>
                        <label className="text-[13px] text-text-3">{"" + tr("判定方式 judge_method（仅管理员）") + ""}</label>
                        <Select className={`${inputCls} mt-1 max-w-52`} value={draft.judge_method} onChange={(v) => setDraft({ ...draft, judge_method: v })} options={[{ value: "确定性", label: tr("确定性") }, { value: "混合", label: tr("混合") }, { value: "LLM", label: "LLM" }]}/>
                        <p className={`mt-1 text-[13px] ${warnDeep}`}>{"" + tr("改判定方式影响执行器路由（施工锁定）。未同时勾「已人工确认」时，保存后自动挂回「待确认」，须人工确认闭环。") + "                        "}</p>
                      </div>)}
                    <label className="flex items-center gap-1.5 text-[13px] text-text-2">
                      <input type="checkbox" checked={!draft.needs_review} onChange={(e) => setDraft({ ...draft, needs_review: !e.target.checked })}/>{"" + tr("已人工确认（解除「待确认」标）") + "                    "}</label>
                    <div className="flex items-center gap-2 border-t border-border pt-3">
                      <button type="button" disabled={busy} onClick={saveEdit} className={`${R_BTN[ds]} border ${outlineInk} bg-surface px-3 py-1.5 text-sm font-medium text-text ${hovSurface2} disabled:opacity-50`}>
                        {busy ? tr("保存中…") : tr("保存")}
                      </button>
                      <button type="button" disabled={busy} onClick={() => { setEditing(false); setDraft(null); setErr(null); }} className={`rounded-md px-3 py-1.5 text-sm text-text-3 ${hovText}`}>{"" + tr("取消") + ""}</button>
                      <span className="text-[13px] text-text-3">{"" + tr("保存即记修改留痕（before/after 快照 + 操作人），并递增版本号。") + ""}</span>
                    </div>
                  </div>))}

              {/* ---- 修改留痕 ---- */}
              <div className="mt-4 border-t border-border pt-3">
                <div className="mb-2 text-[13px] font-medium text-text-2">{"" + tr("修改留痕（最近 20 条）") + ""}</div>
                {logs === null ? (<Skeleton lines={3}/>) : logs.length === 0 ? (<EmptyState kind="cleared" title={tr("暂无修改记录")} hint={tr("规则的每次修改都会在这里留痕（谁、何时、改了什么）。")}/>) : (<ul className="space-y-1.5">
                    {logs.map((l) => {
                    const changed = l.before && l.after
                        ? Object.keys(l.after).filter((k) => JSON.stringify(l.before?.[k]) !== JSON.stringify(l.after?.[k]))
                        : [];
                    return (<li key={l.id} className="rounded-md border border-border bg-surface-2 px-2.5 py-1.5 text-xs">
                          <span className="font-mono text-text-3">{formatBeijingTime(l.at, true)}</span>
                          <span className="mx-1.5 text-text-3">·</span>
                          <span className="text-text">{l.operator ?? "—"}</span>
                          <span className={`mx-1.5 rounded px-1 font-mono text-[11.5px] ${claySoft}`}>{l.action}</span>
                          {changed.length > 0 && (<span className="text-text-3">
                              {changed.map((k) => (<span key={k} className="mr-2">
                                  {tr(FIELD_LABEL[k] ?? k)}: <s className="text-text-3">{fmtVal(l.before?.[k])}</s> → <span className="text-text-2">{fmtVal(l.after?.[k])}</span>
                                </span>))}
                            </span>)}
                        </li>);
                })}
                  </ul>)}
              </div>
            </div>)}
        </div>
      </div>
    </section>);
}
