import {tr, trf} from "@/locale/language";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { confirmDialog } from "@/components/ui/ConfirmDialog";
import { EmptyState, Skeleton } from "@/components/ui/feedback";
import { FieldError } from "@/components/ui/FieldError";
import { Hint } from "@/components/ui/Hint";
import { api, ApiError } from "@/lib/api";
import { checkUploadSize } from "@/lib/upload";
import { useDesignSystem, type DesignSystem } from "@/lib/themes";
import type { ContractTemplate, WatermarkRow } from "@/lib/types";
import { useAuthStore } from "@/store/authStore";
/* 制式合同模板库管理页：模板预置内容免内规审查的来源，code 是友空间字典键（精准匹配）。
   复用 ClausesAdminPage 范式：筛选条 + 表格 + 编辑卡 + CAN_EDIT 角色门控。
   与条款库差异：全文很长（n_chars 提示）、新建支持「粘贴文本 / 上传 docx」两入口、
   内容变更未给新版本号时后端自动 bump 末位（编辑卡提示）。 */
const CAN_EDIT = new Set(["管理员", "法务"]); // 与后端 require_role(ADMIN, LEGAL) 对齐
const CAN_DELETE = new Set(["管理员"]); // 删除仅管理员（被合同引用时后端 409，建议停用）
/* 主题分轨映射：clauselens 分支 = 原类名原值（ClauseLens 亮/暗像素不变）；
   gemini/chatgpt 走桥接变量与各自圆角语言。桥接只覆写基类，hover:/file: 变体需分轨。 */
const R_PANEL: Record<DesignSystem, string> = { apple: "rounded-lg" };
const R_BTN: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_BTN_SM: Record<DesignSystem, string> = { apple: "rounded" };
const R_INPUT: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_SEG: Record<DesignSystem, string> = { apple: "rounded-md" };
const R_SEG_BTN: Record<DesignSystem, string> = { apple: "rounded" };
const CODE_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/; // 与后端一致
interface Draft {
    code: string;
    name: string;
    ctype: string;
    version: string;
    full_text: string; // 粘贴文本入口；上传入口时留空
}
const EMPTY: Draft = { code: "", name: "", ctype: "", version: "1.0", full_text: "" };
export function TemplatesAdminPage() {
    const ds = useDesignSystem();
    const role = useAuthStore((s) => s.user?.role ?? "");
    const canEdit = CAN_EDIT.has(role);
    const canDelete = CAN_DELETE.has(role);
    // 桥接未覆写的类按系统分轨（clauselens = 原类名原值；gemini/chatgpt = 桥接变量）
    const sun = true;
    const accentBd = sun ? "border-clay/40" : "border-[var(--theme-primary)]";
    const hovSurface2 = sun ? "hover:bg-surface-2" : "hover:bg-[var(--theme-surface-2)]";
    const hovText = sun ? "hover:text-text" : "hover:text-[var(--theme-text)]";
    const hovDanger = sun ? "hover:bg-danger-bg" : "hover:bg-[var(--theme-danger-bg)]";
    const outlineInk = sun ? "border-text" : "border-[var(--theme-border-strong)]";
    const fieldCls = `mt-1 w-full ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`;
    const [items, setItems] = useState<ContractTemplate[]>([]);
    const [ctypeFilter, setCtypeFilter] = useState("");
    const [showDisabled, setShowDisabled] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const [codeErr, setCodeErr] = useState<string | null>(null); // code 行内校验（blur 触发/change 清错）
    const [msg, setMsg] = useState<string | null>(null);
    const [busy, setBusy] = useState(false);
    const [loading, setLoading] = useState(true);
    const [editId, setEditId] = useState<number | null>(null); // null+draft=新建；否则编辑该 id
    const [editVersion, setEditVersion] = useState<string | null>(null);
    const [draft, setDraft] = useState<Draft | null>(null);
    const [createTab, setCreateTab] = useState<"paste" | "file">("paste");
    const [uploadFile, setUploadFile] = useState<File | null>(null);
    function reload() {
        setLoading(true);
        api.listTemplates({ active: showDisabled ? undefined : true, ctype: ctypeFilter || undefined })
            .then((r) => setItems(r.items))
            .catch(() => setErr("加载模板失败，请确认后端在运行。"))
            .finally(() => setLoading(false));
    }
    useEffect(reload, [showDisabled, ctypeFilter]); // eslint-disable-line react-hooks/exhaustive-deps
    function openNew() {
        setEditId(null);
        setEditVersion(null);
        setDraft({ ...EMPTY, ctype: ctypeFilter });
        setCreateTab("paste");
        setUploadFile(null);
        setErr(null);
        setMsg(null);
    }
    async function openEdit(t: ContractTemplate) {
        setErr(null);
        setMsg(null);
        try {
            const full = await api.getTemplate(t.id); // 列表不带全文，编辑需拉详情
            setEditId(t.id);
            setEditVersion(full.version);
            setDraft({ code: full.code, name: full.name, ctype: full.ctype ?? "", version: full.version, full_text: full.full_text ?? "" });
            setCreateTab("paste");
            setUploadFile(null);
        }
        catch {
            setErr("读取模板全文失败");
        }
    }
    async function save() {
        if (!draft)
            return;
        if (!draft.name.trim()) {
            setErr("模板名称为必填");
            return;
        }
        if (editId === null) {
            if (!CODE_RE.test(draft.code.trim())) {
                setErr("code 须为字母或数字开头，仅含字母/数字/中划线/下划线（≤64 位）——友空间字典键");
                return;
            }
            if (createTab === "paste" && !draft.full_text.trim()) {
                setErr("模板全文为必填（或切到「上传文件」传 doc/docx/pdf/txt）");
                return;
            }
            if (createTab === "file" && !uploadFile) {
                setErr("请选择模板文件（doc/docx/pdf/txt）");
                return;
            }
        }
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            if (editId === null) {
                if (createTab === "file" && uploadFile) {
                    await api.uploadTemplate(uploadFile, {
                        code: draft.code.trim(), name: draft.name.trim(),
                        ctype: draft.ctype.trim() || undefined, version: draft.version.trim() || undefined,
                    });
                }
                else {
                    await api.createTemplate({
                        code: draft.code.trim(), name: draft.name.trim(),
                        ctype: draft.ctype.trim() || undefined, version: draft.version.trim() || undefined,
                        full_text: draft.full_text,
                    });
                }
                setMsg("模板已创建，接入页勾选「制式合同」即可选用");
            }
            else {
                if (!editVersion)
                    throw new Error("模板版本缺失，请刷新后重试");
                const saved = await api.updateTemplate(editId, {
                    name: draft.name.trim(),
                    ctype: draft.ctype.trim() || null,
                    version: draft.version.trim() || undefined,
                    full_text: draft.full_text,
                }, editVersion);
                setMsg(`模板已保存（当前版本 v${saved.version}）`);
            }
            setDraft(null);
            setEditId(null);
            setEditVersion(null);
            setUploadFile(null);
            reload();
        }
        catch (e) {
            const detail = (() => {
                if (!(e instanceof ApiError))
                    return null;
                try {
                    const d = (JSON.parse(e.message) as {
                        detail?: string;
                    })?.detail;
                    return d ? String(d) : null;
                }
                catch {
                    return null;
                }
            })();
            if (e instanceof ApiError && e.status === 409) {
                setErr(detail ?? "模板已被其他管理员更新，请刷新后重试");
            }
            else if (e instanceof ApiError && e.status === 403) {
                setErr("保存失败（需管理员/法务权限）");
            }
            else {
                setErr(detail ? `保存失败：${detail}` : "保存失败，请检查内容后重试");
            }
        }
        finally {
            setBusy(false);
        }
    }
    async function toggle(t: ContractTemplate) {
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            await api.toggleTemplate(t.id, t.version);
            setMsg(`已${t.is_active ? "停用" : "启用"}「${t.name}」${t.is_active ? "（停用后新合同不可选用，已标记的按非标全量审查）" : ""}`);
            reload();
        }
        catch {
            setErr("启停失败（需管理员/法务权限）");
        }
        finally {
            setBusy(false);
        }
    }
    async function remove(t: ContractTemplate) {
        if (!(await confirmDialog(`确认删除模板「${t.name}」（${t.code}）？此操作不可撤销（删除留痕）。`)))
            return;
        setBusy(true);
        setErr(null);
        setMsg(null);
        try {
            await api.deleteTemplate(t.id);
            setMsg(`已删除「${t.name}」`);
            reload();
        }
        catch (e) {
            if (e instanceof ApiError && e.status === 409)
                setErr("该模板已被合同引用，不可删除——建议改为「停用」（停用后不可新选，历史记录仍可追溯快照）");
            else
                setErr("删除失败（仅管理员可删除）");
        }
        finally {
            setBusy(false);
        }
    }
    return (<section className="mx-auto max-w-5xl">
      <div className="mb-1 font-mono text-[12px] uppercase tracking-widest text-clay">{"" + tr("制式模板") + ""}</div>
      <h1 className="font-serif text-2xl text-text">{"" + tr("制式合同模板库") + ""}</h1>
      <p className="mt-2 text-sm text-text-2">{"" + tr("采购/法务维护制式合同模板。合同接入时勾选「制式合同」并选模板，或文件带下方登记的制式水印、友空间表单选了使用范本时， 系统按正文自动选最接近的模板并逐条比对：与模板一致的内容（含仅填空部分）免内规 LLM 审查， 填入的价税/日期/主体等仍由确定性校验勾稽；有实质偏离则全量审查并高亮。code 是友空间对接的字典键。") + "      "}</p>

      <div className={`mt-4 flex flex-wrap items-center gap-3 ${R_PANEL[ds]} border border-border-strong bg-surface px-4 py-3`}>
        <input value={ctypeFilter} onChange={(e) => setCtypeFilter(e.target.value)} placeholder={tr("按合同类型筛选…")} className={`w-48 ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`} aria-label={tr("按合同类型筛选")}/>
        <label className="flex items-center gap-1.5 text-xs text-text-2">
          <input type="checkbox" checked={showDisabled} onChange={(e) => setShowDisabled(e.target.checked)}/>{"" + tr("显示已停用") + "        "}</label>
        <div className="flex-1"/>
        {canEdit && (<button type="button" disabled={busy} onClick={openNew} className={`${R_BTN[ds]} border ${outlineInk} bg-surface px-3 py-1.5 text-sm font-medium text-text ${hovSurface2} disabled:opacity-50`}>{"" + tr("+ 新建模板") + "          "}</button>)}
      </div>

      {err && <div className="mt-3 text-xs text-danger">{err}</div>}
      {msg && <div className="mt-3 text-xs text-success">{msg}</div>}

      {draft && (<div className={`mt-4 ${R_PANEL[ds]} border ${accentBd} bg-surface px-4 py-3`}>
          <div className="mb-2 text-sm font-medium text-text">{editId === null ? tr("新建制式模板") : trf("编辑模板 · __0__（v__1__）", [draft.code, draft.version])}</div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <label className="text-xs text-text-2">{"" + tr("code（友空间字典键，创建后不可改）*") + "              "}<input value={draft.code} onChange={(e) => { setDraft({ ...draft, code: e.target.value }); setCodeErr(null); }} onBlur={() => {
                if (editId === null && draft.code.trim() && !CODE_RE.test(draft.code.trim())) {
                    setCodeErr("code 须为字母或数字开头，仅含字母/数字/中划线/下划线（≤64 位）");
                }
            }} disabled={editId !== null} className={`${fieldCls} font-mono disabled:opacity-60 ${codeErr ? "!border-[var(--theme-danger)]" : ""}`} placeholder={tr("如：CG-OEM-2026")}/>
              <FieldError message={codeErr}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("模板名称 *") + "              "}<input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} className={fieldCls} placeholder={tr("如：OEM 采购制式合同（2026 版）")}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("适用合同类型（留空 = 通用）") + "              "}<input value={draft.ctype} onChange={(e) => setDraft({ ...draft, ctype: e.target.value })} className={fieldCls} placeholder={tr("如：OEM采购合同")}/>
            </label>
            <label className="text-xs text-text-2">{"" + tr("版本号") + ""}{editId !== null ? tr("（改了内容未改版本号 → 自动 bump 末位）") : ""}
              <input value={draft.version} onChange={(e) => setDraft({ ...draft, version: e.target.value })} className={fieldCls} placeholder="1.0"/>
            </label>
          </div>

          {editId === null && (<div className={`mt-2.5 flex gap-1 ${R_SEG[ds]} border border-border bg-surface-2 p-0.5 text-xs`}>
              {([["paste", "粘贴文本"], ["file", "上传文件"]] as const).map(([k, label]) => (<button key={k} type="button" onClick={() => setCreateTab(k)} className={`${R_SEG_BTN[ds]} px-2.5 py-1 ${createTab === k ? "bg-surface font-medium text-text" : `text-text-3 ${hovText}`}`}>
                  {label}
                </button>))}
            </div>)}

          {createTab === "paste" || editId !== null ? (<label className="mt-2.5 block text-xs text-text-2">{"" + tr("模板全文 *（占位符写法：【 】、____、×××、〈 〉等；审查时填入值不算偏离）") + "              "}<textarea value={draft.full_text} onChange={(e) => setDraft({ ...draft, full_text: e.target.value })} rows={10} className={`mt-1 w-full ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-2 font-mono text-[13px] leading-relaxed text-text`}/>
            </label>) : (<div className="mt-2.5">
              <input type="file" accept=".doc,.docx,.pdf,.txt" onChange={(e) => {
                    const f2 = e.target.files?.[0] ?? null;
                    const tooBig = f2 ? checkUploadSize(f2) : null;
                    if (tooBig) {
                        setErr(tooBig);
                        return;
                    }
                    setUploadFile(f2);
                }} className={sun
                    ? "block w-full text-sm text-text-2 file:mr-3 file:rounded-md file:border file:border-border file:bg-surface file:px-3 file:py-1.5 file:text-sm file:text-text-2 hover:file:bg-surface-2"
                    : "block w-full text-sm text-[var(--theme-text-2)] file:mr-3 file:rounded-full file:border file:border-[var(--theme-border)] file:bg-[var(--theme-surface)] file:px-3 file:py-1.5 file:text-sm file:text-[var(--theme-text-2)] hover:file:bg-[var(--theme-surface-2)]"}/>
              <div className="mt-1 text-xs text-text-3">{"" + tr("支持 .doc / .docx / .pdf / .txt 自动抽取文本（扫描件 PDF 自动本地 OCR）。") + ""}</div>
            </div>)}

          <div className="mt-3 flex items-center gap-2">
            <button type="button" disabled={busy} onClick={save} className={`${R_BTN[ds]} border ${outlineInk} bg-surface px-3 py-1.5 text-sm font-medium text-text ${hovSurface2} disabled:opacity-50`}>{"" + tr("保存") + ""}</button>
            <button type="button" disabled={busy} onClick={() => { setDraft(null); setEditId(null); setUploadFile(null); }} className={`rounded-md px-3 py-1.5 text-sm text-text-3 ${hovText}`}>{"" + tr("取消") + ""}</button>
          </div>
        </div>)}

      <div className={`mt-5 overflow-hidden ${R_PANEL[ds]} border border-border-strong bg-surface`}>
        <table className="w-full text-[14.5px]">
          <thead>
            <tr className="border-b border-border-strong bg-surface-2 text-text-3">
              <td className="px-3 py-2">
                <span className="inline-flex items-center gap-1">code
                  <Hint text={tr("code 是友空间对接的字典键，全局唯一、创建后不可改——对接系统按它引用模板。")} termKey="制式模板" side="bottom" label={tr("code 说明")}/>
                </span>
              </td>
              <td className="px-3 py-2">{"" + tr("名称") + ""}</td>
              <td className="px-3 py-2">{"" + tr("适用类型") + ""}</td>
              <td className="px-3 py-2">{"" + tr("版本") + ""}</td>
              <td className="px-3 py-2">{"" + tr("全文长度") + ""}</td>
              <td className="px-3 py-2">{"" + tr("状态") + ""}</td>
              {canEdit && <td className="px-3 py-2">{"" + tr("操作") + ""}</td>}
            </tr>
          </thead>
          <tbody>
            {loading && (<tr><td colSpan={7} className="px-3 py-6"><Skeleton lines={4}/></td></tr>)}
            {!loading && items.length === 0 && (<tr><td colSpan={7} className="px-3 py-4">
                {ctypeFilter || showDisabled
                ? <EmptyState kind="no-result" hint={tr("调整类型筛选或关闭「显示停用」再试。")}/>
                : <EmptyState kind="first" title={tr("模板库为空")} hint={tr("录入制式合同模板后，接入页选模板可免审预置内容（零偏离由条款 diff 判定）。")} action={canEdit
                        ? <Button variant="secondary" size="sm" onClick={openNew}>{"" + tr("新建模板") + ""}</Button>
                        : undefined}/>}
              </td></tr>)}
            {items.map((t) => (<tr key={t.id} className="border-b border-border-strong last:border-0">
                <td className="px-3 py-2 font-mono text-[13px] text-text-2">{t.code}</td>
                <td className="px-3 py-2 text-text">
                  {t.name}
                  {t.preview && <div className="mt-0.5 max-w-md truncate text-[12px] text-text-3" title={t.preview}>{t.preview}</div>}
                </td>
                <td className="px-3 py-2 text-text-2">{t.ctype ?? "通用"}</td>
                <td className="px-3 py-2 text-text-2">v{t.version}</td>
                <td className="px-3 py-2 text-text-2">{t.n_chars.toLocaleString()}{" " + tr("字") + ""}</td>
                <td className="px-3 py-2">{t.is_active ? <span className="text-success">{"" + tr("启用") + ""}</span> : <span className="text-text-3">{"" + tr("停用") + ""}</span>}</td>
                {canEdit && (<td className="px-3 py-2">
                    <div className="flex items-center gap-1.5">
                      <button type="button" disabled={busy} onClick={() => openEdit(t)} className={`${R_BTN_SM[ds]} border border-border bg-surface px-2 py-0.5 text-[12px] text-text-2 ${hovSurface2} disabled:opacity-50`}>{"" + tr("编辑") + ""}</button>
                      <button type="button" disabled={busy} onClick={() => toggle(t)} className={`${R_BTN_SM[ds]} border border-border bg-surface px-2 py-0.5 text-[12px] text-text-2 ${hovSurface2} disabled:opacity-50`}>
                        {t.is_active ? tr("停用") : tr("启用")}
                      </button>
                      {canDelete && (<button type="button" disabled={busy} onClick={() => remove(t)} className={`${R_BTN_SM[ds]} border border-danger-line bg-surface px-2 py-0.5 text-[12px] text-danger ${hovDanger} disabled:opacity-50`}>{"" + tr("删除") + ""}</button>)}
                    </div>
                  </td>)}
              </tr>))}
          </tbody>
        </table>
      </div>

      <WatermarkSection canEdit={canEdit}/>
    </section>);
}
/* 制式水印图案：合同文件（Word、PDF、.doc、扫描件、图片）里识别到其中任一图案，即按正文自动选模板比对。
   登记时可直接传带水印的 Word / PDF 样例，系统取出其中的水印图。 */
function WatermarkSection({ canEdit }: {
    canEdit: boolean;
}) {
    const ds = useDesignSystem();
    const [rows, setRows] = useState<WatermarkRow[] | null>(null);
    const [name, setName] = useState("");
    const [file, setFile] = useState<File | null>(null);
    const [busy, setBusy] = useState(false);
    const [err, setErr] = useState<string | null>(null);
    const inputRef = useRef<HTMLInputElement>(null);
    useEffect(() => {
        if (!canEdit)
            return;
        api.listWatermarks().then(setRows).catch((e) => setErr(e instanceof ApiError ? errDetail(e) : String(e)));
    }, [canEdit]);
    if (!canEdit)
        return null;
    async function add() {
        if (!name.trim() || !file) {
            setErr("请填写名称并选择水印图片或带水印的样例文件");
            return;
        }
        setBusy(true);
        setErr(null);
        try {
            setRows(await api.addWatermark(file, name.trim()));
            setName("");
            setFile(null);
            if (inputRef.current)
                inputRef.current.value = "";
        }
        catch (e) {
            setErr(e instanceof ApiError ? errDetail(e) : String(e));
        }
        finally {
            setBusy(false);
        }
    }
    async function remove(r: WatermarkRow) {
        const ok = await confirmDialog({ title: "删除水印图案", message: `删除「${r.name}」后，带这个水印的合同不再自动按制式比对（已接入的合同不变）。`, confirmLabel: "删除", danger: true });
        if (!ok)
            return;
        setBusy(true);
        try {
            setRows(await api.deleteWatermark(r.id));
        }
        catch (e) {
            setErr(e instanceof ApiError ? errDetail(e) : String(e));
        }
        finally {
            setBusy(false);
        }
    }
    return (<div className={`mt-6 ${R_PANEL[ds]} border border-border-strong bg-surface px-4 py-3`}>
      <div className="text-sm font-medium text-text">{"" + tr("制式水印图案") + ""}</div>
      <p className="mt-1 text-xs text-text-2">{"" + tr("合同文件带下列任一水印时，接入时自动按正文选最接近的模板比对，免不免审仍由比对结果决定。 支持识别 Word（.docx、.doc）、PDF、扫描件和图片；扫描后水印很淡时可能识别不到，可在接入页手动勾选制式合同。") + "      "}</p>
      {err && <div className="mt-2 text-xs text-danger">{err}</div>}
      {rows === null && !err && <Skeleton lines={2}/>}
      {rows && rows.length === 0 && <div className="mt-2 text-xs text-text-3">{"" + tr("未登记水印图案，接入时不做水印识别。") + ""}</div>}
      {rows && rows.length > 0 && (<div className="mt-3 flex flex-wrap gap-3">
          {rows.map((r) => (<div key={r.id} className={`w-56 ${R_INPUT[ds]} border border-border bg-surface p-2`}>
              <img src={r.preview} alt={trf("__0__ 图案", [r.name])} className="h-16 w-full object-contain"/>
              <div className="mt-1.5 flex items-center justify-between gap-2">
                <span className="truncate text-sm text-text" title={r.name}>{r.name}</span>
                <button type="button" disabled={busy} onClick={() => void remove(r)} className="shrink-0 text-xs text-text-3 hover:text-danger disabled:opacity-50">{"" + tr("删除") + ""}</button>
              </div>
              <div className="text-[11px] text-text-3">{r.created_by === "migration" ? tr("系统预置") : trf("__0__ 登记", [r.created_by ?? "—"])}</div>
            </div>))}
        </div>)}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <input value={name} onChange={(e) => { setName(e.target.value); setErr(null); }} disabled={busy} placeholder={tr("名称，如：模板参考水印")} aria-label={tr("水印名称")} className={`w-60 ${R_INPUT[ds]} border border-border bg-surface px-2.5 py-1.5 text-sm`}/>
        <input ref={inputRef} type="file" className="hidden" accept=".png,.jpg,.jpeg,.docx,.doc,.pdf" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setErr(null); }}/>
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => inputRef.current?.click()}>
          {file ? file.name : tr("选择图片或样例文件")}
        </Button>
        <Button size="sm" variant="primary" disabled={busy} onClick={() => void add()}>{busy ? tr("处理中…") : tr("登记")}</Button>
      </div>
    </div>);
}
function errDetail(e: ApiError): string {
    try {
        return String((JSON.parse(e.message) as {
            detail?: string;
        })?.detail ?? e.message);
    }
    catch {
        return e.message;
    }
}
